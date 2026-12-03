"""POST /api/v1/chat: pergunta -> resposta com citação, abstenção, conflito, recusa ou bloqueio.

Quando a resposta encaminha para um humano, um atendimento é aberto e o id volta em `atendimento_id`.

POST /api/v1/chat/stream: a mesma pipeline, em SSE, mostrando ao vivo spans, logs e métricas
(observabilidade) antes da resposta final.
"""

from __future__ import annotations

import json
import queue
import threading
from collections.abc import Iterator
from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

from app.api.deps import get_pipeline, get_settings_app, get_store
from app.config import Settings
from app.observability.logging import get_logger
from app.observability.redaction import mascarar
from app.observability.store import Store
from app.observability.tracing import Observador
from app.pipeline.date_resolver import agora
from app.pipeline.orchestrator import ModeloIndisponivel, Pipeline
from app.schemas import Erro, ErroLimite, ErroModelo, PerguntaRequest, RespostaChat
from app.security.client_ip import ip_hash_da_requisicao
from app.security.rate_limit import limite_chat, limiter

router = APIRouter(prefix="/api/v1", tags=["chat"])
log = get_logger("chat")

MOTIVOS_LEGIVEIS = {
    "sem_evidencia": "os documentos oficiais não trazem essa regra",
    "conflito_sem_prioridade": "duas regras vigentes se contradizem e não há regra de prioridade",
}


def abrir_atendimento(store: Store, settings: Settings, req: PerguntaRequest, r: RespostaChat) -> str:
    motivo = r.motivo_encaminhamento or "encaminhado"
    pergunta = mascarar(req.pergunta, 1000)
    return store.criar_atendimento(
        agora=agora(settings.tz_padrao),
        origem="chat",
        sessao_id=req.sessao_id,
        assunto=pergunta[:120],
        pergunta=pergunta,
        resposta_id=r.id,
        resposta_assistente=r.conclusao,
        motivo=motivo,
        data_referencia=r.data_referencia.isoformat(),
        citacoes=[f"{c.doc_id}@{c.versao}#{c.item}" for c in r.citacoes],
        mensagem_inicial=(
            "sistema",
            f"Encaminhado automaticamente pelo assistente: {MOTIVOS_LEGIVEIS.get(motivo, motivo)}.",
        ),
    )


RESPOSTAS_BORDA: dict[int | str, dict[str, Any]] = {
    403: {
        "model": Erro,
        "description": "Endereço bloqueado temporariamente por varredura ou força bruta",
    },
    429: {"model": ErroLimite, "description": "Limite de requisições excedido (10/min e 60/h por IP)"},
}


@router.post(
    "/chat",
    response_model=RespostaChat,
    summary="Perguntar ao assistente",
    responses={
        **RESPOSTAS_BORDA,
        503: {"model": ErroModelo, "description": "Modelo indisponível; o web mostra uma abstenção amigável"},
    },
)
@limiter.limit(limite_chat)
def chat(
    request: Request,
    response: Response,
    body: PerguntaRequest,
    pipeline: Pipeline = Depends(get_pipeline),
    store: Store = Depends(get_store),
    settings: Settings = Depends(get_settings_app),
) -> RespostaChat | JSONResponse:
    try:
        resposta = pipeline.responder(body, ip_hash_da_requisicao(request), "oficial")
    except ModeloIndisponivel:
        return JSONResponse({"detail": "modelo indisponível", "status": "abstencao"}, status_code=503)
    if resposta.encaminhar_humano:
        resposta = resposta.model_copy(
            update={"atendimento_id": abrir_atendimento(store, settings, body, resposta)}
        )
    return resposta


# --------------------------------------------------------------------------- streaming (SSE)

DESCRICAO_SSE = """Fluxo `text/event-stream`. Cada evento é `event: <tipo>` + `data: <json>` + linha em branco.

- `inicio`: {"trace_id", "data_referencia"} (primeiro evento)
- `span`: {"id", "pai", "nome", "rotulo", "fase": "inicio"|"fim", "t_ms", "duracao_ms", "status": "ok"|"erro"|null,
  "atributos"} (cada etapa gera um par inicio/fim; `pai` monta a árvore)
- `log`: {"t_ms", "nivel": "debug"|"info"|"aviso"|"erro", "mensagem", "span_id"}
- `metrica`: {"nome", "valor", "unidade": "ms"|"tokens"|"count"|"score"}
- `resposta`: o mesmo JSON de RespostaChat do /api/v1/chat (com `atendimento_id` se encaminhar para humano)
- `erro`: {"status", "detail"}; 503 "modelo indisponível" (o web mostra uma abstenção amigável), 500 ou 504
- `fim`: {"trace_id", "latencia_ms"} (último evento)

Nunca traz prompt de sistema, texto dos trechos, IP ou segredos; mensagens de log são mascaradas."""

SENTINELA = object()
ESPERA_MAXIMA_S = 180  # nenhum evento nesse tempo: encerra o stream com erro


def _sse(tipo: str, dados: dict[str, Any]) -> str:
    return f"event: {tipo}\ndata: {json.dumps(dados, ensure_ascii=False)}\n\n"


@router.post(
    "/chat/stream",
    response_class=StreamingResponse,
    response_model=None,
    summary="Perguntar ao assistente com streaming de observabilidade (SSE)",
    description=(
        "Mesma pipeline e mesmo corpo do /api/v1/chat, mas em Server-Sent Events: mostra ao vivo as etapas "
        "(spans), os logs de decisão e as métricas da resposta, e termina com o evento `resposta` (ou `erro`) "
        "e o evento `fim`."
    ),
    responses={
        200: {
            "description": "Eventos SSE: spans, logs e métricas da pipeline e, por fim, a resposta",
            "content": {"text/event-stream": {"schema": {"type": "string", "description": DESCRICAO_SSE}}},
        },
        **RESPOSTAS_BORDA,
    },
)
@limiter.limit(limite_chat)
def chat_stream(
    request: Request,
    response: Response,
    body: PerguntaRequest,
    pipeline: Pipeline = Depends(get_pipeline),
    store: Store = Depends(get_store),
    settings: Settings = Depends(get_settings_app),
) -> StreamingResponse:
    """A pipeline (síncrona) roda numa thread e alimenta uma fila; o gerador manda cada evento assim que
    chega, então os spans aparecem aos poucos (a chamada ao LLM é a parte lenta). A pipeline continua
    registrando no Store como no /chat."""
    ip_hash = ip_hash_da_requisicao(request)
    fila: queue.Queue = queue.Queue()
    obs = Observador(emitir=lambda tipo, dados: fila.put((tipo, dados)))

    def trabalhar() -> None:
        try:
            resposta = pipeline.responder(body, ip_hash, "oficial", observador=obs)
            if resposta.encaminhar_humano:
                resposta = resposta.model_copy(
                    update={"atendimento_id": abrir_atendimento(store, settings, body, resposta)}
                )
            fila.put(("resposta", resposta.model_dump(mode="json")))
        except ModeloIndisponivel:
            fila.put(("erro", {"status": 503, "detail": "modelo indisponível"}))
        except Exception:  # noqa: BLE001 - o stream precisa terminar com um evento, nunca pendurado
            log.exception("erro_no_stream", trace_id=obs.trace_id)
            fila.put(("erro", {"status": 500, "detail": "erro interno"}))
        finally:
            fila.put(("fim", {"trace_id": obs.trace_id, "latencia_ms": obs.t_ms()}))
            fila.put(SENTINELA)

    def eventos() -> Iterator[str]:
        threading.Thread(target=trabalhar, name="chat-stream", daemon=True).start()
        while True:
            try:
                item = fila.get(timeout=ESPERA_MAXIMA_S)
            except queue.Empty:
                yield _sse("erro", {"status": 504, "detail": "tempo esgotado"})
                return
            if item is SENTINELA:
                return
            yield _sse(*item)

    return StreamingResponse(
        eventos(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
