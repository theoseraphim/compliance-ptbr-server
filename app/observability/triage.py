"""Triagem por IA: eventos de segurança -> AlertaIncidente legível; fallback determinístico por regras.

O provedor escolhe um tipo de evento observado para destacar. A aplicação escreve os fatos do alerta.
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from collections import Counter
from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict

from app.llm.base import LLMProvider, Mensagem
from app.schemas import AlertaIncidente, EventoSeguranca

ROTULOS = {
    "varredura": "respostas 404/405 (varredura de rotas)",
    "caminho_isca": "acessos a caminhos-isca (ex.: /.env, /wp-admin)",
    "forca_bruta": "tentativas de token admin inválido",
    "prompt_injection": "tentativas de prompt injection no chat",
    "sqli_tentativa": "tentativas de SQL injection (tratadas como texto)",
    "rate_limit": "respostas 429 por limite de requisições",
    "bloqueio_ip": "bloqueios temporários de endereço",
    "payload_invalido": "payloads inválidos",
}


class Destaque(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tipo: str


ROTAS_CONHECIDAS = {"/api/v1/chat", "/api/v1/admin/eventos", "/api/v1/admin/triagem", "/health"}


def _instante(ts: datetime) -> datetime:
    return ts.astimezone(UTC) if ts.tzinfo is not None else ts


def agregar_eventos(eventos: list[EventoSeguranca]) -> dict:
    if not eventos:
        return {"total": 0, "por_tipo": {}, "por_ip": {}, "por_rota": {}, "inicio": None, "fim": None}
    return {
        "total": len(eventos),
        "por_tipo": dict(Counter(e.tipo for e in eventos).most_common()),
        "por_ip": dict(
            Counter(
                e.ip_hash if re.fullmatch(r"[0-9a-f]{6}", e.ip_hash) else "outros" for e in eventos
            ).most_common(5)
        ),
        "por_rota": dict(
            Counter(e.rota if e.rota in ROTAS_CONHECIDAS else "outras" for e in eventos).most_common(5)
        ),
        "inicio": min((e.ts for e in eventos), key=_instante),
        "fim": max((e.ts for e in eventos), key=_instante),
    }


def _severidade(por_tipo: dict[str, int]) -> str:
    if por_tipo.get("forca_bruta", 0) >= 5 or por_tipo.get("bloqueio_ip", 0) >= 3:
        return "critica" if por_tipo.get("prompt_injection", 0) else "alta"
    if (
        por_tipo.get("varredura", 0)
        or por_tipo.get("caminho_isca", 0)
        or por_tipo.get("prompt_injection", 0) >= 3
    ):
        return "alta" if por_tipo.get("prompt_injection", 0) else "media"
    return "baixa" if sum(por_tipo.values()) < 10 else "media"


def alerta_por_regras(eventos: list[EventoSeguranca], simulado: bool, agora: datetime) -> AlertaIncidente:
    ag = agregar_eventos(eventos)
    por_tipo: dict[str, int] = ag["por_tipo"]
    inicio = ag["inicio"] or agora
    fim = ag["fim"] or agora
    ip_principal = next(iter(ag["por_ip"]), "-")
    rota_principal = next(iter(ag["por_rota"]), "-")
    if not eventos:
        titulo = "Nenhum evento de segurança no período"
        resumo = "Não houve eventos de segurança na janela analisada. Nenhuma ação é necessária."
    else:
        intervalo = _instante(fim) - _instante(inicio)
        segundos = str(intervalo.days * 86400 + intervalo.seconds)
        if intervalo.microseconds:
            segundos += f",{intervalo.microseconds:06d}".rstrip("0")
        fim_local = fim.astimezone(inicio.tzinfo) if inicio.tzinfo is not None else fim
        janela = f"{inicio.isoformat(sep=' ')} a {fim_local.isoformat(sep=' ')}"
        principais = ", ".join(f"{n} {ROTULOS.get(t, t)}" for t, n in list(por_tipo.items())[:3])
        titulo = "Atividade suspeita: " + ", ".join(list(por_tipo)[:2]).replace("_", " ")
        resumo = (
            f"Janela dos eventos: {janela} ({segundos} s). "
            f"Eventos de segurança registrados: {ag['total']} ({principais}). "
            f"O endereço mais ativo (ip_hash {ip_principal}) concentrou {ag['por_ip'][ip_principal]} eventos."
        )
    return AlertaIncidente(
        id="a-" + uuid.uuid4().hex[:8],
        gerado_em=agora,
        severidade=_severidade(por_tipo),
        titulo=titulo,
        resumo=resumo,
        o_que_aconteceu=[f"{n} {ROTULOS.get(t, t)}" for t, n in por_tipo.items()],
        onde_olhar=[
            f"tabela eventos_seguranca, ip_hash {ip_principal}, de {janela}",
            f"rota {rota_principal}",
            "log de respostas com status bloqueada_seguranca",
        ]
        if eventos
        else ["tabela eventos_seguranca"],
        acao_imediata=[
            "Verificar se houve bloqueio temporário na janela",
            "Conferir se alguma resposta do período saiu com status respondida e sem citação",
            "Se repetir, reduzir o limite de /api/v1/chat",
        ]
        if eventos
        else ["Nenhuma"],
        evidencias=[f"{t}: {n}" for t, n in por_tipo.items()],
        periodo_inicio=inicio,
        periodo_fim=fim,
        gerado_por="regras",
        simulado=simulado,
    )


def triar(
    eventos: list[EventoSeguranca], llm: LLMProvider | None, simulado: bool, agora: datetime | None = None
) -> AlertaIncidente:
    """O modelo escolhe o destaque entre os eventos registrados. Uma falha conserva o alerta por regras."""
    agora = agora or datetime.now().astimezone()
    alerta = alerta_por_regras(eventos, simulado, agora)
    if not eventos or llm is None or llm.nome == "fake":
        return alerta
    dados = {
        "eventos": dict(Counter(e.tipo for e in eventos)),
        "status_http": dict(Counter(e.status_http for e in eventos)),
        "severidade": alerta.severidade,
        "simulado": simulado,
    }
    try:
        resposta = llm.gerar_json(
            sistema=(
                "Escolha o tipo de evento que a equipe deve conferir primeiro. "
                "Responda com um único objeto JSON contendo somente o campo tipo, "
                'por exemplo {"tipo":"rate_limit"} se rate_limit estiver presente. '
                "O valor deve ser uma chave do objeto eventos recebido."
            ),
            mensagens=[Mensagem(papel="user", conteudo=json.dumps(dados))],
            schema=Destaque,
            max_tokens=80,
            temperatura=0,
            timeout_s=8,
        )
        if not resposta.erro and isinstance(resposta.saida, Destaque):
            tipo = resposta.saida.tipo
            if tipo in dados["eventos"]:
                return alerta.model_copy(update={"titulo": f"Destaque: {ROTULOS[tipo]}", "gerado_por": "llm"})
    except Exception:
        # Exceções de SDKs podem conter o corpo da requisição ou credenciais.
        logging.getLogger(__name__).warning("triagem_llm_indisponivel")
        return alerta
    logging.getLogger(__name__).warning("triagem_llm_saida_invalida")
    return alerta
