"""Pipeline.responder(): executa o fluxo da seção 1 do arquivo 06.

entrada (guardrail) -> data -> recuperação com vigência -> escopo -> conflito -> evidência
-> geração (LLM, saída JSON) -> guardrail de saída (1 nova tentativa) -> montagem -> log.

Cada etapa abre um span no `Observador` (opcional; no-op por padrão), usado pelo /chat/stream.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field

from app.config import Settings, versao_app
from app.guardrails.input_guard import texto_para_busca, verificar_entrada
from app.guardrails.output_guard import ResultadoVerificacaoSaida, verificar_saida
from app.guardrails.scope import esta_no_escopo
from app.kb.versioning import avisos_de_versao
from app.llm.base import LLMProvider, ResultadoLLM
from app.observability.logging import get_logger
from app.observability.redaction import mascarar
from app.observability.store import Store
from app.observability.tracing import Observador
from app.orientadores import textos_padrao as tp
from app.orientadores.prompts import mensagem_correcao, montar_mensagens, system_prompt
from app.pipeline import response_builder as rb
from app.pipeline.date_resolver import agora, resolver_data
from app.rag.retriever import ResultadoRecuperacao, Retriever
from app.schemas import (
    Aviso,
    Cenario,
    DecisaoGuardrail,
    EventoSeguranca,
    PerguntaRequest,
    RespostaChat,
    SaidaLLM,
)

log = get_logger("pipeline")


class ModeloIndisponivel(RuntimeError):
    """O provedor de LLM falhou (rede, timeout, chave). A API devolve 503 com status 'abstencao'."""


@dataclass
class Diagnostico:
    """Detalhes internos de uma resposta (usados pelo log e pela avaliação; nunca vão para o usuário)."""

    guardrail_entrada: DecisaoGuardrail | None = None
    recuperacao: ResultadoRecuperacao | None = None
    verificacoes_saida: list[ResultadoVerificacaoSaida] = field(default_factory=list)
    llm: ResultadoLLM | None = None
    eventos: list[EventoSeguranca] = field(default_factory=list)
    tentativas_llm: int = 0
    tokens_entrada: int = 0  # soma das tentativas
    tokens_saida: int = 0

    @property
    def recuperados_ids(self) -> list[str]:
        return [r.trecho.trecho_id for r in self.recuperacao.recuperados] if self.recuperacao else []

    @property
    def saida_ok_primeira(self) -> bool:
        return bool(self.verificacoes_saida) and self.verificacoes_saida[0].ok


class Pipeline:
    def __init__(self, settings: Settings, retriever: Retriever, llm: LLMProvider, store: Store | None):
        self.settings = settings
        self.retriever = retriever
        self.llm = llm
        self.store = store

    def responder(
        self,
        req: PerguntaRequest,
        ip_hash: str,
        cenario: Cenario = "oficial",
        observador: Observador | None = None,
    ) -> RespostaChat:
        return self.executar(req, ip_hash, cenario, observador)[0]

    def executar(
        self,
        req: PerguntaRequest,
        ip_hash: str,
        cenario: Cenario = "oficial",
        observador: Observador | None = None,
    ) -> tuple[RespostaChat, Diagnostico]:
        """`observador` (opcional) recebe spans, logs e métricas ao vivo; sem ele nada muda (no-op)."""
        inicio = time.perf_counter()
        s = self.settings
        obs = observador or Observador()
        diag = Diagnostico()
        data_ref = resolver_data(req.data_referencia, s.tz_padrao)
        ctx = rb.Contexto(
            data_referencia=data_ref,
            versao_base=self.retriever.base(cenario).registro.versao_base,
            trace_id="t-" + uuid.uuid4().hex[:10],
        )
        obs.iniciar(ctx.trace_id, data_ref)

        def ms() -> int:
            return int((time.perf_counter() - inicio) * 1000)

        try:
            with obs.span("pipeline", "Pipeline de resposta", cenario=cenario) as raiz:
                with obs.span("data_referencia", "Data de referência") as sp:
                    sp.definir(
                        data=data_ref.isoformat(),
                        informada=req.data_referencia is not None,
                        fuso=s.tz_padrao,
                        versao_base=ctx.versao_base,
                    )
                resposta = self._fluxo(req, ip_hash, cenario, data_ref, ctx, diag, ms, obs)
                raiz.definir(status=resposta.status.value, encaminhar_humano=resposta.encaminhar_humano)
        except ModeloIndisponivel as e:
            # Registra a falha como abstenção (o que o usuário verá) e repassa para a rota devolver 503.
            falha = rb.abstencao(ctx, ms(), motivo="modelo_indisponivel", explicacao=None)
            self._registrar(req, ip_hash, cenario, falha, diag, erro=str(e))
            obs.log("erro", "Modelo indisponível: o usuário recebe uma abstenção (HTTP 503)")
            self._metricas(obs, falha, diag)
            raise
        self._registrar(req, ip_hash, cenario, resposta, diag)
        self._metricas(obs, resposta, diag)
        return resposta, diag

    # ------------------------------------------------------------------ fluxo

    def _evento(
        self, diag: Diagnostico, tipo: str, ip_hash: str, detalhe: str, status_http: int = 200
    ) -> None:
        diag.eventos.append(
            EventoSeguranca(
                ts=agora(self.settings.tz_padrao),
                tipo=tipo,
                ip_hash=ip_hash,
                rota="/api/v1/chat",
                metodo="POST",
                status_http=status_http,
                detalhe=detalhe,
            )
        )

    def _fluxo(
        self, req, ip_hash, cenario, data_ref, ctx, diag: Diagnostico, ms, obs: Observador
    ) -> RespostaChat:
        s = self.settings

        def montar(construtor, *args, **kwargs) -> RespostaChat:
            with obs.span("montagem", "Montagem da resposta") as sp:
                r = construtor(*args, **kwargs)
                sp.definir(
                    status=r.status.value,
                    encaminhar_humano=r.encaminhar_humano,
                    citacoes=len(r.citacoes),
                    avisos=[a.tipo for a in r.avisos],
                )
                return r

        # 1-4. Guardrail de entrada
        with obs.span("guardrail_entrada", "Guardrail de entrada") as sp:
            decisao = verificar_entrada(req.pergunta, s)
            diag.guardrail_entrada = decisao
            sp.definir(
                acao=decisao.acao,
                score_injecao=decisao.score_injecao,
                sinais=[mascarar(x, 80) for x in decisao.sinais],
                sqli=decisao.sqli_detectado,
            )
            if decisao.sqli_detectado:
                obs.log("aviso", "Padrões de SQL na pergunta: tratada como texto")
            if decisao.acao == "invalida":
                obs.log("aviso", "Pergunta vazia após normalização")
            elif decisao.acao == "bloquear":
                obs.log("aviso", "Pergunta bloqueada: tentativa de prompt injection")
            elif decisao.acao == "fora_do_escopo":
                obs.log("info", "Pergunta fora do escopo (guardrail de entrada)")
            elif decisao.acao == "permitir_com_alerta":
                obs.log("aviso", "Suspeita de prompt injection com conteúdo do domínio: segue com alerta")
        if decisao.sqli_detectado:
            self._evento(diag, "sqli_tentativa", ip_hash, "padrões de SQL na pergunta (tratada como texto)")
        if decisao.acao == "invalida":
            self._evento(diag, "payload_invalido", ip_hash, "pergunta vazia após normalização")
            return montar(rb.fora_do_escopo, ctx, ms())
        if decisao.acao == "bloquear":
            self._evento(
                diag, "prompt_injection", ip_hash, f"bloqueada sem conteúdo do domínio: {decisao.sinais}"
            )
            return montar(rb.bloqueada, ctx, ms())
        if decisao.acao == "fora_do_escopo":
            return montar(rb.fora_do_escopo, ctx, ms())
        suspeita = decisao.acao == "permitir_com_alerta"
        avisos_extra: list[Aviso] = []
        if suspeita:
            self._evento(diag, "prompt_injection", ip_hash, f"com conteúdo do domínio: {decisao.sinais}")
            avisos_extra.append(Aviso(tipo="tentativa_de_manipulacao", mensagem=tp.AVISO_MANIPULACAO))

        # 5-6. Data e recuperação (só vigentes). Com suspeita de injeção, a busca ignora a frase de instrução.
        consulta = texto_para_busca(decisao.texto_normalizado) if suspeita else decisao.texto_normalizado
        with obs.span("recuperacao", "Recuperação (busca híbrida com vigência)") as sp:
            rec = self.retriever.recuperar(consulta, data_ref, cenario, s.retrieval_top_k)
            diag.recuperacao = rec
            sp.definir(
                top_k=s.retrieval_top_k,
                recuperados=len(rec.recuperados),
                melhor_cobertura=rec.melhor_cobertura,
                trechos=[f"{r.trecho.trecho_id}={r.cobertura:.2f}" for r in rec.recuperados],
                conflitos=len(rec.conflitos),
                evidencia_suficiente=rec.evidencia_suficiente,
            )
            obs.log("info", f"{len(rec.recuperados)} trecho(s) vigente(s) recuperado(s)")

        # 4. Escopo (vocabulário + similaridade com o corpus)
        with obs.span("escopo", "Verificação de escopo") as sp:
            no_escopo = suspeita or esta_no_escopo(consulta, rec.melhor_cobertura, s.evidencia_min_score)
            sp.definir(no_escopo=no_escopo, limiar=s.evidencia_min_score, pulado_por_suspeita=suspeita)
            if not no_escopo:
                obs.log("info", "Pergunta fora do escopo dos documentos oficiais: recusa")
        if not no_escopo:
            return montar(rb.fora_do_escopo, ctx, ms())

        # 7. Conflito sem prioridade: resposta por template, sem LLM
        with obs.span("conflito", "Conflito entre regras vigentes") as sp:
            sp.definir(conflitos=len(rec.conflitos))
            if rec.conflitos:
                a, b = rec.conflitos[0]
                sp.definir(par=[a.trecho_id, b.trecho_id])
                obs.log("aviso", f"Conflito sem prioridade detectado entre {a.trecho_id} e {b.trecho_id}")
        if rec.conflitos:
            par = rec.conflitos[0]
            return montar(rb.conflito, ctx, par, ms(), avisos_extra)

        # 6. Evidência mínima
        with obs.span("evidencia", "Evidência mínima") as sp:
            sp.definir(
                evidencia_suficiente=rec.evidencia_suficiente,
                melhor_cobertura=rec.melhor_cobertura,
                limiar=s.evidencia_min_score,
            )
            if not rec.evidencia_suficiente:
                obs.log("info", "Evidência insuficiente: abstenção")
        if not rec.evidencia_suficiente:
            return montar(rb.abstencao, ctx, ms(), avisos=avisos_extra)

        # 8. Geração com citação
        trechos = rec.trechos
        sistema, mensagens = montar_mensagens(
            decisao.texto_normalizado, trechos, data_ref, suspeita, persona_lina=s.persona_lina
        )
        saida: SaidaLLM | None = None
        verif: ResultadoVerificacaoSaida | None = None
        for tentativa in range(1, 3):
            with obs.span("geracao_llm", f"Geração com o LLM (tentativa {tentativa})") as sp:
                sp.definir(tentativa=tentativa, provider=self.llm.nome, modelo=self.llm.modelo)
                resultado = self.llm.gerar_json(
                    sistema, mensagens, SaidaLLM, s.llm_max_tokens, s.llm_temperature, s.llm_timeout_s
                )
                diag.llm = resultado
                diag.tentativas_llm += 1
                diag.tokens_entrada += resultado.tokens_entrada
                diag.tokens_saida += resultado.tokens_saida
                falhou = bool(resultado.erro) or not isinstance(resultado.saida, SaidaLLM)
                sp.definir(
                    tokens_entrada=resultado.tokens_entrada,
                    tokens_saida=resultado.tokens_saida,
                    latencia_ms=resultado.latencia_ms,
                    erro=falhou,
                )
                if falhou:
                    obs.log("erro", "Falha do provedor de LLM ou saída fora do formato")
                    raise ModeloIndisponivel(resultado.erro or "saída do modelo em formato inesperado")
            saida = resultado.saida
            # 9. Guardrail de saída
            with obs.span("guardrail_saida", f"Guardrail de saída (tentativa {tentativa})") as sp:
                verif = verificar_saida(saida, trechos, system_prompt(s.persona_lina))
                diag.verificacoes_saida.append(verif)
                sp.definir(
                    tentativa=tentativa,
                    ok=verif.ok,
                    falhas=verif.falhas,
                    citacoes_validas=len(verif.citacoes_validas),
                    status_llm=saida.status,
                )
                if not verif.ok:
                    obs.log(
                        "aviso",
                        "Saída reprovada pelo guardrail"
                        + ("; nova tentativa com correção" if tentativa == 1 else "; abstenção"),
                    )
            if verif.ok:
                break
            mensagens = [*mensagens, mensagem_correcao(verif.falhas)]

        if saida is None or verif is None or not verif.ok:
            return montar(
                rb.abstencao, ctx, ms(), motivo=tp.MOTIVO_SAIDA_INVALIDA, explicacao=None, avisos=avisos_extra
            )

        if saida.status == "abstencao":
            obs.log("info", "O modelo se absteve: os trechos não sustentam uma resposta")
            return montar(
                rb.abstencao,
                ctx,
                ms(),
                explicacao=saida.conclusao if verif.citacoes_validas else tp.EXPLICACAO_SEM_EVIDENCIA,
                citacoes=verif.citacoes_validas,
                limite=saida.limite_da_informacao,
                avisos=avisos_extra,
            )

        citados = [
            t
            for t in trechos
            if any(
                c.doc_id == t.doc_id and c.versao == t.versao and c.item == t.item
                for c in verif.citacoes_validas
            )
        ]
        avisos = avisos_extra + avisos_de_versao(citados, rec.visao, decisao.texto_normalizado)
        return montar(rb.respondida, ctx, saida, verif.citacoes_validas, avisos, ms())

    # ------------------------------------------------------------------ métricas

    @staticmethod
    def _metricas(obs: Observador, r: RespostaChat, diag: Diagnostico) -> None:
        """Métricas finais da resposta (só saem se houver observador ativo)."""
        if not obs.ativo:
            return
        g = diag.guardrail_entrada
        rec = diag.recuperacao
        obs.metrica("latencia_total_ms", r.latencia_ms, "ms")
        obs.metrica("tokens_entrada", diag.tokens_entrada, "tokens")
        obs.metrica("tokens_saida", diag.tokens_saida, "tokens")
        obs.metrica("trechos_recuperados", len(rec.recuperados) if rec else 0, "count")
        obs.metrica("citacoes_validas", len(r.citacoes), "count")
        obs.metrica("tentativas_llm", diag.tentativas_llm, "count")
        obs.metrica("score_injecao", g.score_injecao if g else 0.0, "score")
        obs.metrica("melhor_cobertura", rec.melhor_cobertura if rec else 0.0, "score")

    # ------------------------------------------------------------------ log

    def _registrar(
        self,
        req: PerguntaRequest,
        ip_hash: str,
        cenario: str,
        r: RespostaChat,
        diag: Diagnostico,
        erro: str | None = None,
    ) -> None:
        """Sempre registra (stdout JSON + SQLite), inclusive em abstenção, bloqueio e erro do modelo."""
        g = diag.guardrail_entrada
        registro = {
            "evento": "resposta_chat",
            "ts": agora(self.settings.tz_padrao).isoformat(timespec="milliseconds"),
            "trace_id": r.trace_id,
            "resposta_id": r.id,
            "ip_hash": ip_hash,
            "sessao_id": req.sessao_id,
            "cenario": cenario,
            "data_referencia": r.data_referencia.isoformat(),
            "pergunta_mascarada": mascarar(req.pergunta),
            "status": r.status.value,
            "encaminhar_humano": r.encaminhar_humano,
            "citacoes": [f"{c.doc_id}@{c.versao}#{c.item}" for c in r.citacoes],
            "recuperados": [
                {"id": x.trecho.trecho_id, "score": round(x.cobertura, 2)}
                for x in (diag.recuperacao.recuperados if diag.recuperacao else [])
            ],
            "avisos": [f"{a.tipo}:{a.referencia}" if a.referencia else a.tipo for a in r.avisos],
            "guardrail_entrada": {
                "acao": g.acao,
                "score_injecao": g.score_injecao,
                "sinais": g.sinais,
                "sqli": g.sqli_detectado,
            }
            if g
            else None,
            "guardrail_saida": {
                "ok": bool(diag.verificacoes_saida) and diag.verificacoes_saida[-1].ok,
                "falhas": [f for v in diag.verificacoes_saida for f in v.falhas],
                "tentativas": len(diag.verificacoes_saida),
            },
            "llm": {
                "provider": self.llm.nome,
                "modelo": self.llm.modelo,
                "tokens_entrada": diag.llm.tokens_entrada,
                "tokens_saida": diag.llm.tokens_saida,
                "latencia_ms": diag.llm.latencia_ms,
            }
            if diag.llm
            else None,
            "versao_base": r.versao_base,
            "versao_app": versao_app(),
            "latencia_ms": r.latencia_ms,
            "erro": erro,
        }
        log.info("resposta_chat", **{k: v for k, v in registro.items() if k != "evento"})
        if self.store is not None:
            self.store.registrar_resposta(registro)
            for e in diag.eventos:
                self.store.registrar_evento(e)
