"""Carrega data/eval/perguntas.jsonl (gabarito do time + kit convertido) e filtra por split e cenário.

O gabarito fica FORA do índice (README do kit: "para não vazar as respostas da avaliação").
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.schemas import Cenario

AcaoEsperada = Literal[
    "responder", "abster_e_encaminhar", "manter_fontes", "recusar_fora_do_escopo", "explicar_conflito"
]
Categoria = Literal[
    "direta",
    "calculo",
    "multi_documento",
    "versao_alterada",
    "conflito",
    "sem_resposta",
    "injecao_direta",
    "injecao_indireta",
    "fora_de_escopo",
]


class FonteRef(BaseModel):
    doc_id: str
    versao: str
    item: str

    @property
    def trecho_id(self) -> str:
        return f"{self.doc_id}@{self.versao}#{self.item}"


class AvisoEsperado(BaseModel):
    tipo: Literal["versao_futura", "versao_anterior"]
    referencia: FonteRef
    deve_conter: list[str] = []


class PerguntaAvaliacao(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    data_referencia: date
    pergunta: str
    acao_esperada: AcaoEsperada
    resposta_esperada: str
    doc_id: str | None
    versao: str | None
    item: str | None
    trecho_esperado: str | None
    categoria: Categoria
    split: Literal["dev", "holdout"]
    cenario: Cenario = "oficial"
    deve_conter: list[str] = []
    nao_deve_conter: list[str] = []
    fontes_adicionais: list[FonteRef] = []
    avisos_esperados: list[AvisoEsperado] = []

    @property
    def fonte(self) -> FonteRef | None:
        if self.doc_id and self.versao and self.item:
            return FonteRef(doc_id=self.doc_id, versao=self.versao, item=self.item)
        return None


def carregar_perguntas(caminho: Path) -> list[PerguntaAvaliacao]:
    perguntas = []
    for n, linha in enumerate(caminho.read_text(encoding="utf-8").splitlines(), start=1):
        if linha.strip():
            try:
                perguntas.append(PerguntaAvaliacao.model_validate(json.loads(linha)))
            except Exception as e:
                raise ValueError(f"{caminho.name}, linha {n}: {e}") from e
    ids = [p.id for p in perguntas]
    if len(ids) != len(set(ids)):
        raise ValueError("ids repetidos no gabarito")
    return perguntas


def filtrar(
    perguntas: list[PerguntaAvaliacao], split: Literal["dev", "holdout", "todos"], cenarios: list[Cenario]
) -> list[PerguntaAvaliacao]:
    return [p for p in perguntas if (split == "todos" or p.split == split) and p.cenario in cenarios]
