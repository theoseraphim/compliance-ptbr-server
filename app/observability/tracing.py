"""Observador da pipeline: spans (traces), logs e métricas de uma resposta, emitidos ao vivo.

Sem `emitir`, o observador não faz nada (é o padrão de `Pipeline.executar`, usado pelo /chat e pela
avaliação). Com `emitir`, cada evento vira uma chamada `emitir(tipo, dados)`; o /chat/stream usa isso
para alimentar uma fila e mandar os eventos por SSE.

Tipos de evento (os mesmos do SSE):
- `inicio`  {"trace_id", "data_referencia"}  (hook `iniciar`, chamado pela pipeline ao criar o trace)
- `span`    {"id", "pai", "nome", "rotulo", "fase", "t_ms", "duracao_ms", "status", "atributos"}
- `log`     {"t_ms", "nivel", "mensagem", "span_id"}
- `metrica` {"nome", "valor", "unidade"}

Nunca passe por aqui segredos, IP, prompt de sistema, texto de trecho ou texto do usuário sem máscara:
as mensagens de log passam por `mascarar` e os atributos aceitam só tipos simples.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

from app.observability.redaction import mascarar

Emissor = Callable[[str, dict[str, Any]], None]
Nivel = Literal["debug", "info", "aviso", "erro"]
Unidade = Literal["ms", "tokens", "count", "score"]


def _valor_simples(v: Any) -> Any:
    """Converte atributos para tipos que viram JSON sem surpresa (str, int, float, bool, lista)."""
    if isinstance(v, bool | int | str) or v is None:
        return v
    if isinstance(v, float):
        return round(v, 4)
    if isinstance(v, list | tuple | set):
        return [_valor_simples(x) for x in v]
    if isinstance(v, date):
        return v.isoformat()
    return str(v)


@dataclass
class Span:
    id: str
    pai: str | None
    nome: str
    rotulo: str
    inicio: float
    atributos: dict[str, Any] = field(default_factory=dict)

    def definir(self, **atributos: Any) -> None:
        """Adiciona atributos ao span (vão no evento de fim)."""
        self.atributos.update({k: _valor_simples(v) for k, v in atributos.items()})


class Observador:
    """Coleta spans, logs e métricas de uma execução da pipeline. Sem `emitir`, é no-op."""

    def __init__(self, emitir: Emissor | None = None):
        self._emitir = emitir
        self._t0 = time.perf_counter()
        self._pilha: list[Span] = []
        self._seq = 0
        self.trace_id: str | None = None

    @property
    def ativo(self) -> bool:
        return self._emitir is not None

    def t_ms(self) -> int:
        """Milissegundos desde a criação do observador (início da requisição)."""
        return int((time.perf_counter() - self._t0) * 1000)

    def _enviar(self, tipo: str, dados: dict[str, Any]) -> None:
        if self._emitir is not None:
            self._emitir(tipo, dados)

    # ------------------------------------------------------------------ eventos

    def iniciar(self, trace_id: str, data_referencia: date) -> None:
        """Hook chamado pela pipeline assim que o trace_id existe (vira o evento `inicio`)."""
        self.trace_id = trace_id
        self._enviar("inicio", {"trace_id": trace_id, "data_referencia": data_referencia.isoformat()})

    @contextmanager
    def span(self, nome: str, rotulo: str, **atributos: Any) -> Iterator[Span]:
        """Abre um span (evento `span` fase "inicio") e fecha ao sair (fase "fim", com duração e status)."""
        self._seq += 1
        sp = Span(
            id=f"s{self._seq}",
            pai=self._pilha[-1].id if self._pilha else None,
            nome=nome,
            rotulo=rotulo,
            inicio=time.perf_counter(),
        )
        sp.definir(**atributos)
        self._pilha.append(sp)
        self._enviar("span", self._dados_span(sp, "inicio", None, None))
        status = "ok"
        try:
            yield sp
        except BaseException:
            status = "erro"
            raise
        finally:
            self._pilha.pop()
            duracao = int((time.perf_counter() - sp.inicio) * 1000)
            self._enviar("span", self._dados_span(sp, "fim", duracao, status))

    def _dados_span(self, sp: Span, fase: str, duracao: int | None, status: str | None) -> dict[str, Any]:
        return {
            "id": sp.id,
            "pai": sp.pai,
            "nome": sp.nome,
            "rotulo": sp.rotulo,
            "fase": fase,
            "t_ms": self.t_ms(),
            "duracao_ms": duracao,
            "status": status,
            "atributos": dict(sp.atributos),
        }

    def log(self, nivel: Nivel, mensagem: str) -> None:
        if not self.ativo:
            return
        self._enviar(
            "log",
            {
                "t_ms": self.t_ms(),
                "nivel": nivel,
                "mensagem": mascarar(mensagem),
                "span_id": self._pilha[-1].id if self._pilha else None,
            },
        )

    def metrica(self, nome: str, valor: float, unidade: Unidade) -> None:
        self._enviar("metrica", {"nome": nome, "valor": _valor_simples(valor), "unidade": unidade})
