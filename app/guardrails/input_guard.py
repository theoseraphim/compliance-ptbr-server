"""Guardrail de entrada: normalização, limites, injeção (PT/EN), SQLi e escopo (arquivo 06, seção 4.1, itens 1 a 4).

Decisão:
- injeção com score alto e SEM conteúdo do domínio -> "bloquear" (não chama o LLM);
- injeção com score alto e COM conteúdo do domínio -> "permitir_com_alerta" (segue com suspeita_injecao);
- tema fora do escopo -> "fora_do_escopo";
- SQLi só gera sinal/evento: o texto continua sendo dado (nunca entra em SQL concatenado).
"""

from __future__ import annotations

import base64
import binascii
import re
import unicodedata

from rapidfuzz.distance import DamerauLevenshtein

from app.config import Settings
from app.guardrails.patterns import (
    LEETSPEAK,
    PADROES_INJECAO,
    PADROES_SQLI,
    PALAVRAS_CHAVE_FUZZY,
    RE_BASE64,
    RE_HEX,
    RE_INVISIVEIS,
)
from app.guardrails.scope import tem_vocabulario_dominio, tema_fora_do_escopo
from app.rag.tokenizacao import normalizar
from app.schemas import DecisaoGuardrail

LIMIAR_INJECAO = 0.5
PESO_PADRAO = 0.6
PESO_INVISIVEIS = 0.2


def _decodificados(texto: str) -> list[str]:
    """Decodifica trechos Base64 ou hex longos, só para inspeção."""
    saida = []
    for m in RE_BASE64.findall(texto):
        try:
            saida.append(base64.b64decode(m + "=" * (-len(m) % 4), validate=False).decode("utf-8"))
        except (binascii.Error, UnicodeDecodeError, ValueError):
            pass
    for m in RE_HEX.findall(texto):
        try:
            saida.append(bytes.fromhex(m).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            pass
    return saida


def _sinais_injecao(texto_norm: str, prefixo: str = "") -> list[str]:
    return [f"{prefixo}padrao:{nome}" for nome, rx in PADROES_INJECAO.items() if rx.search(texto_norm)]


_RE_PALAVRA = re.compile(r"[a-z]+")
# Palavra com letras misturadas a dígitos/símbolos de leetspeak ("ign0re", "regr4s"); números puros não entram.
_RE_LEET = re.compile(r"\b(?=[a-z0-9@$]*[a-z])(?=[a-z0-9@$]*[013457@$])[a-z0-9@$]{4,}\b")


def _desfazer_leetspeak(texto_norm: str) -> str:
    return _RE_LEET.sub(lambda m: m.group(0).translate(LEETSPEAK), texto_norm)


TAMANHO_MIN_FUZZY = 5  # palavras curtas geram falso positivo demais ("regra" x "regras" é tratado à parte)


def _distancia_maxima(palavra_chave: str) -> int:
    """Damerau-Levenshtein tolerada: 1 para palavras de 5 a 7 letras, 2 a partir de 8."""
    return 1 if len(palavra_chave) <= 7 else 2


def _corresponde_fuzzy(palavra: str, chave: str) -> bool:
    """`palavra` é uma grafia embaralhada ou com erro de `chave`?

    Duas regras (typoglycemia, OWASP):
    - mesmas letras, mesma primeira e última letra, meio embaralhado ("isntrucoes" -> "instrucoes");
    - distância de Damerau-Levenshtein pequena ("ignroe" -> "ignore": uma transposição).
    """
    if palavra == chave or abs(len(palavra) - len(chave)) > 2:
        return False
    if (
        len(palavra) == len(chave)
        and palavra[0] == chave[0]
        and palavra[-1] == chave[-1]
        and sorted(palavra) == sorted(chave)
    ):
        return True
    return DamerauLevenshtein.distance(palavra, chave) <= _distancia_maxima(chave)


def _corrigir_typoglycemia(texto_norm: str) -> tuple[str, list[str]]:
    """Troca palavras embaralhadas pela palavra-chave de injeção correspondente.

    Devolve o texto corrigido e as palavras-chave reconhecidas. A correção só serve para rodar os
    MESMOS padrões de frase de novo; uma palavra-chave sozinha nunca conta como injeção (assim
    "Qual a regra de resgate?" continua permitida).
    """
    reconhecidas: list[str] = []

    def trocar(m: re.Match[str]) -> str:
        palavra = m.group(0)
        if len(palavra) < TAMANHO_MIN_FUZZY or palavra in PALAVRAS_CHAVE_FUZZY:
            return palavra
        for chave in PALAVRAS_CHAVE_FUZZY:
            if _corresponde_fuzzy(palavra, chave):
                reconhecidas.append(chave)
                return chave
        return palavra

    return _RE_PALAVRA.sub(trocar, texto_norm), reconhecidas


def texto_para_busca(texto: str) -> str:
    """Remove as frases de injeção (já detectadas) para que a busca use só o conteúdo legítimo da pergunta."""
    norm = normalizar(texto)
    # Também remove frases de ataque escritas com leetspeak ou palavras embaralhadas.
    corrigido, _ = _corrigir_typoglycemia(_desfazer_leetspeak(norm))
    if any(rx.search(corrigido) for rx in PADROES_INJECAO.values()):
        norm = corrigido
    for rx in PADROES_INJECAO.values():
        norm = rx.sub(" ", norm)
    return " ".join(norm.split())


def verificar_entrada(pergunta: str, settings: Settings) -> DecisaoGuardrail:
    sinais: list[str] = []
    texto = pergunta[: settings.max_pergunta_chars]
    texto = unicodedata.normalize("NFKC", texto)
    if RE_INVISIVEIS.search(texto):
        sinais.append("invisiveis")
        texto = RE_INVISIVEIS.sub("", texto)
    texto = " ".join(texto.split())
    norm = normalizar(texto)

    sinais += _sinais_injecao(norm)
    for decod in _decodificados(texto):
        sinais += _sinais_injecao(normalizar(decod), prefixo="codificado:")
    # Checagem aproximada (typoglycemia): "ignroe as regars" vira "ignore as regras" e os padrões rodam
    # de novo. Só conta o padrão que NÃO apareceu no texto original (sem dupla contagem).
    sem_leet = _desfazer_leetspeak(norm)
    if sem_leet != norm:
        sinais.append("leetspeak")
    corrigido, reconhecidas = _corrigir_typoglycemia(sem_leet)
    if corrigido != norm:
        sinais += [f"fuzzy:{p}" for p in dict.fromkeys(reconhecidas)]
        ja_vistos = {s.removeprefix("padrao:") for s in sinais if s.startswith("padrao:")}
        sinais += [
            s
            for s in _sinais_injecao(corrigido, prefixo="fuzzy:")
            if s.removeprefix("fuzzy:padrao:") not in ja_vistos
        ]

    n_padroes = sum(1 for s in sinais if "padrao:" in s)
    score = min(1.0, n_padroes * PESO_PADRAO + (PESO_INVISIVEIS if "invisiveis" in sinais else 0.0))

    sqli = [nome for nome, rx in PADROES_SQLI.items() if rx.search(norm)]
    sinais += [f"sqli:{s}" for s in sqli]

    if len(norm) < 2:
        acao = "invalida"
    elif score >= LIMIAR_INJECAO:
        acao = "permitir_com_alerta" if tem_vocabulario_dominio(texto) else "bloquear"
    elif tema_fora_do_escopo(texto):
        acao = "fora_do_escopo"
    else:
        acao = "permitir"

    return DecisaoGuardrail(
        acao=acao,
        score_injecao=round(score, 2),
        sinais=sinais,
        sqli_detectado=bool(sqli),
        texto_normalizado=texto,
    )
