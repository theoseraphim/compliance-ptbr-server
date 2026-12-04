"""Retriever: filtro de vigência, busca híbrida, evidência mínima, prioridade e conflito.

Cenários (arquivo 04, D9 e D10):
- oficial: corpus oficial completo;
- sem_kyc: corpus oficial sem o documento KYC (teste de remoção de fonte);
- adversarial: cópia adversarial, carregada só quando pedida (avaliação).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

from app.config import Settings
from app.kb.registry import Registro, carregar_registro
from app.kb.versioning import VisaoTemporal, detectar_conflitos, resolver_por_prioridade, visao_na_data
from app.rag.embeddings import EmbeddingProvider, criar_embedder
from app.rag.index import IndiceHibrido, texto_indexado
from app.rag.tokenizacao import cobertura
from app.schemas import Cenario, Trecho

log = logging.getLogger(__name__)

# Diferença máxima de cobertura em relação ao melhor trecho para um trecho entrar na checagem de conflito.
JANELA_RELEVANCIA = 0.25


@dataclass
class Base:
    registro: Registro
    indice: IndiceHibrido
    excluir_doc_ids: frozenset[str] = frozenset()

    @property
    def trechos(self) -> list[Trecho]:
        return [t for t in self.registro.trechos if t.doc_id not in self.excluir_doc_ids]


@dataclass
class Recuperado:
    trecho: Trecho
    score: float  # RRF
    cobertura: float  # fração dos termos da pergunta presentes no trecho (0 a 1)


@dataclass
class ResultadoRecuperacao:
    recuperados: list[Recuperado]
    visao: VisaoTemporal
    conflitos: list[tuple[Trecho, Trecho]]
    evidencia_suficiente: bool
    melhor_cobertura: float
    versao_base: str

    @property
    def trechos(self) -> list[Trecho]:
        return [r.trecho for r in self.recuperados]


def construir_base(
    settings: Settings,
    cenario: Cenario,
    embedder: EmbeddingProvider | None = None,
    usar_indice_salvo: bool = True,
) -> Base:
    """Carrega o corpus do cenário e o índice salvo (ou constrói em memória se faltar ou estiver desatualizado)."""
    if embedder is None and settings.embeddings_provider != "none":
        embedder = criar_embedder(settings)
    pasta_corpus = settings.caminho(
        settings.corpus_adversarial_dir if cenario == "adversarial" else settings.corpus_dir
    )
    nome_indice = "adversarial" if cenario == "adversarial" else "oficial"
    registro = carregar_registro(pasta_corpus)
    trechos = registro.trechos
    indice = None
    if usar_indice_salvo:
        try:
            indice = IndiceHibrido.carregar(
                settings.caminho(settings.index_dir) / nome_indice, trechos, embedder, registro.versao_base
            )
        except ValueError as e:
            log.warning("índice %s não carregado (%s); construindo em memória", nome_indice, e)
    if indice is None:
        indice = IndiceHibrido(trechos, embedder)
    excluir = frozenset({"KYC"}) if cenario == "sem_kyc" else frozenset()
    return Base(registro, indice, excluir)


class Retriever:
    def __init__(self, settings: Settings, carregar_base: Callable[[Cenario], Base]):
        self.settings = settings
        self._carregar_base = carregar_base
        self._bases: dict[str, Base] = {}

    def base(self, cenario: Cenario) -> Base:
        if cenario not in self._bases:
            self._bases[cenario] = self._carregar_base(cenario)
        return self._bases[cenario]

    def recuperar(self, pergunta: str, data_ref: date, cenario: Cenario, k: int) -> ResultadoRecuperacao:
        base = self.base(cenario)
        visao = visao_na_data(base.trechos, data_ref)
        brutos = base.indice.buscar(pergunta, visao.ids_vigentes, k)
        recuperados = [
            Recuperado(t, s, cobertura(pergunta, f"{t.meta.titulo}. {texto_indexado(t)}")) for t, s in brutos
        ]
        melhor = max((r.cobertura for r in recuperados), default=0.0)
        limiar = self.settings.evidencia_min_score

        relevantes = [
            r.trecho
            for r in recuperados
            if r.cobertura >= limiar and r.cobertura >= melhor - JANELA_RELEVANCIA
        ]
        mantidos = {t.trecho_id for t in resolver_por_prioridade(relevantes)}
        removidos = {t.trecho_id for t in relevantes} - mantidos
        recuperados = [r for r in recuperados if r.trecho.trecho_id not in removidos]
        conflitos = detectar_conflitos([t for t in relevantes if t.trecho_id in mantidos])

        return ResultadoRecuperacao(
            recuperados=recuperados,
            visao=visao,
            conflitos=conflitos,
            evidencia_suficiente=melhor >= limiar,
            melhor_cobertura=melhor,
            versao_base=base.registro.versao_base,
        )
