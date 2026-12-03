"""Cria o FastAPI, registra middlewares (CORS, cabeçalhos, detector de abuso, rate limit), rotas e componentes."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware

from app.api import (
    routes_admin,
    routes_atendimento,
    routes_avaliacao,
    routes_chat,
    routes_documentos,
    routes_health,
    routes_seguranca,
)
from app.config import Settings, definir_settings_ativas, get_settings
from app.llm.factory import criar_llm
from app.observability.logging import configurar_logging, get_logger
from app.observability.store import Store
from app.pipeline.date_resolver import agora
from app.pipeline.orchestrator import Pipeline
from app.rag.retriever import Retriever, construir_base
from app.schemas import EventoSeguranca
from app.security.abuse_detector import DetectorAbuso
from app.security.client_ip import ip_hash_da_requisicao
from app.security.headers import configurar_seguranca_http
from app.security.rate_limit import limiter, tratar_limite_excedido

DESCRICAO = (
    "API do assistente de compliance da Estrutura Horizonte, cenário 100% FICTÍCIO do Hacklab Glina 2026 "
    "(Desafio 7). Responde só com base nos documentos oficiais do cenário, sempre com a fonte; na dúvida, "
    "encaminha para um humano."
)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    definir_settings_ativas(settings)
    configurar_logging(settings.log_level)
    log = get_logger("app")

    store = Store(settings.caminho_db)
    store.aplicar_retencao(settings.retencao_log_dias, agora(settings.tz_padrao))
    retriever = Retriever(settings, lambda cenario: construir_base(settings, cenario))
    retriever.base("oficial")  # carrega o corpus e o índice no startup (falha cedo se o corpus for inválido)
    llm = criar_llm(settings, "gerador")
    try:
        llm_triagem = criar_llm(settings, "triagem")
    except ValueError:
        llm_triagem = None
    pipeline = Pipeline(settings, retriever, llm, store)
    detector = DetectorAbuso(
        settings.abuso_janela_s,
        settings.abuso_limite_404,
        settings.abuso_limite_401,
        settings.abuso_bloqueio_s,
        store,
    )

    app = FastAPI(
        title="THJK Compliance (server)",
        version=settings.app_version,
        description=DESCRICAO,
        docs_url="/docs" if settings.expor_docs else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.expor_docs else None,
        separate_input_output_schemas=False,
        license_info={"name": "MIT"},
    )
    app.state.settings = settings
    app.state.store = store
    app.state.retriever = retriever
    app.state.pipeline = pipeline
    app.state.llm_triagem = llm_triagem
    app.state.detector = detector
    app.state.limiter = limiter

    def limite_excedido(request: Request, exc: RateLimitExceeded) -> JSONResponse:
        store.registrar_evento(
            EventoSeguranca(
                ts=agora(settings.tz_padrao),
                tipo="rate_limit",
                ip_hash=ip_hash_da_requisicao(request),
                rota=request.url.path[:200],
                metodo=request.method,
                status_http=429,
                detalhe=f"limite excedido: {exc.detail}",
            )
        )
        return tratar_limite_excedido(request, exc)

    app.add_exception_handler(RateLimitExceeded, limite_excedido)
    app.add_middleware(SlowAPIMiddleware)

    @app.middleware("http")
    async def detector_de_abuso(request: Request, call_next):
        ip_hash = ip_hash_da_requisicao(request)
        if detector.bloqueado(ip_hash):
            return JSONResponse({"detail": "acesso temporariamente bloqueado"}, status_code=403)
        resposta = await call_next(request)
        detector.observar(ip_hash, request.url.path, request.method, resposta.status_code)
        return resposta

    configurar_seguranca_http(app, settings)  # cabeçalhos + CORS (o mais externo)

    app.include_router(routes_health.router)
    app.include_router(routes_chat.router)
    app.include_router(routes_documentos.router)
    app.include_router(routes_avaliacao.router)
    app.include_router(routes_seguranca.router)
    app.include_router(routes_atendimento.router)
    app.include_router(routes_admin.router)

    log.info(
        "app_iniciada",
        ambiente=settings.app_env,
        llm=llm.nome,
        embeddings=settings.embeddings_provider,
        versao_base=retriever.base("oficial").registro.versao_base,
    )
    return app


app = create_app()
