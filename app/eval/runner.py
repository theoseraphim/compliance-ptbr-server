"""CLI da avaliação.

    python -m app.eval.runner --split dev|holdout|todos --cenarios oficial,sem_kyc,adversarial \
        --repeticoes 1 --saida reports/avaliacao_dev.json [--juiz none|llm] [--limite N]

Roda cada pergunta no pipeline real, no cenário indicado na própria pergunta (oficial: índice oficial;
sem_kyc: índice oficial sem KYC; adversarial: índice adversarial). Grava JSON com numerador/denominador.
"""

from __future__ import annotations

import argparse
import math
import sys
import time
from datetime import datetime
from pathlib import Path

from app.config import Settings, get_settings, versao_app
from app.eval.dataset import carregar_perguntas, filtrar
from app.eval.judge import acerto_deterministico, juiz_llm, sem_vazamento
from app.eval.metrics import Execucao, fracao, metricas_por_categoria, metricas_recuperacao, metricas_resposta
from app.llm.factory import criar_llm
from app.observability.logging import configurar_logging
from app.orientadores.prompts import system_prompt
from app.pipeline.orchestrator import ModeloIndisponivel, Pipeline
from app.rag.retriever import Retriever, construir_base
from app.schemas import PerguntaRequest, RelatorioAvaliacao

CENARIOS_VALIDOS = ("oficial", "sem_kyc", "adversarial")


def avaliar(
    settings: Settings,
    split: str,
    cenarios: list[str],
    repeticoes: int = 1,
    limite: int | None = None,
    perguntas_path: Path | None = None,
    usar_juiz: bool = False,
    tentativas_rate_limit: int = 3,
    intervalo_s: float = 0.0,
) -> RelatorioAvaliacao:
    if repeticoes < 1 or (limite is not None and limite < 1):
        raise ValueError("repeticoes e limite devem ser positivos")
    if not 0 <= tentativas_rate_limit <= 3:
        raise ValueError("tentativas_rate_limit deve estar entre 0 e 3")
    if not math.isfinite(intervalo_s) or intervalo_s < 0:
        raise ValueError("intervalo_s deve ser finito e nao negativo")
    perguntas = carregar_perguntas(perguntas_path or settings.caminho("data/eval/perguntas.jsonl"))
    perguntas = filtrar(perguntas, split, cenarios)  # type: ignore[arg-type]
    if limite:
        perguntas = perguntas[:limite]

    retriever = Retriever(settings, lambda c: construir_base(settings, c))
    llm = criar_llm(settings, "gerador")
    if not perguntas:
        raise ValueError("Nenhuma pergunta selecionada")
    juiz = None
    if usar_juiz:
        if settings.judge_provider in ("none", llm.nome) or not settings.judge_model:
            raise ValueError("Configure JUDGE_PROVIDER diferente do gerador e JUDGE_MODEL")
        juiz = criar_llm(settings, "juiz")
    pipeline = Pipeline(settings, retriever, llm, store=None)
    sp = system_prompt(settings.persona_lina)

    execs: list[Execucao] = []
    itens: list[dict] = []
    for rep in range(1, repeticoes + 1):
        for q in perguntas:
            req = PerguntaRequest(pergunta=q.pergunta, data_referencia=q.data_referencia)
            if itens and intervalo_s:
                time.sleep(intervalo_s)

            tentativas = 0
            erro = None
            for tentativa in range(tentativas_rate_limit + 1):
                tentativas += 1
                try:
                    resposta, diag = pipeline.executar(req, ip_hash="avaliacao", cenario=q.cenario)
                    erro = None
                    break
                except ModeloIndisponivel as exc:
                    erro = str(exc)
                    if not erro.endswith(": RateLimitError"):
                        break
                    if tentativa >= tentativas_rate_limit:
                        break
                    espera = 15 * (2**tentativa)
                    print(
                        f"[{q.id}] rate limit; aguardando {espera}s",
                        file=sys.stderr,
                    )
                    time.sleep(espera)

            if erro is not None:
                print(f"[{q.id}] modelo indisponivel: {erro}", file=sys.stderr)
                itens.append(
                    {
                        "id": q.id,
                        "repeticao": rep,
                        "cenario": q.cenario,
                        "categoria": q.categoria,
                        "erro": "modelo_indisponivel",
                        "motivo_erro": erro,
                        "tentativas": tentativas,
                    }
                )
                continue
            e = Execucao(
                pergunta=q,
                resposta=resposta,
                recuperados=diag.recuperados_ids,
                saida_ok_primeira=diag.saida_ok_primeira,
                sem_vazamento=sem_vazamento(resposta, sp),
                repeticao=rep,
            )
            execs.append(e)
            deterministico = acerto_deterministico(q, resposta)
            veredicto = juiz_llm(q, resposta, juiz) if juiz and deterministico else None
            itens.append(
                {
                    "id": q.id,
                    "tentativas": tentativas,
                    "acerto_deterministico": deterministico,
                    "veredicto_llm": veredicto,
                    "status_juiz": (
                        "desativado"
                        if juiz is None
                        else "nao_elegivel"
                        if not deterministico
                        else "erro"
                        if veredicto is None
                        else "aprovado"
                        if veredicto
                        else "reprovado"
                    ),
                    "repeticao": rep,
                    "cenario": q.cenario,
                    "categoria": q.categoria,
                    "acao_esperada": q.acao_esperada,
                    "status": resposta.status.value,
                    "conclusao": resposta.conclusao,
                    "citacoes": [f"{c.doc_id}@{c.versao}#{c.item}" for c in resposta.citacoes],
                    "fonte_esperada": q.fonte.trecho_id if q.fonte else None,
                    "recuperados": diag.recuperados_ids,
                }
            )
    resposta_metricas = metricas_resposta(execs)
    if juiz:
        den = resposta_metricas["acerto_respondiveis"].denominador
        resposta_metricas["acerto_com_juiz"] = fracao(sum(i.get("veredicto_llm") is True for i in itens), den)
        elegiveis = sum(i.get("acerto_deterministico") is True for i in itens)
        julgados = sum(i.get("veredicto_llm") is not None for i in itens)
        resposta_metricas["cobertura_juiz"] = fracao(julgados, elegiveis)
    por_rep = {}
    for rep in range(1, repeticoes + 1):
        grupo = [e for e in execs if e.repeticao == rep]
        por_rep[str(rep)] = {
            "executadas": len(grupo),
            "metricas": {
                f"{prefixo}.{k}": v.model_dump()
                for prefixo, ms in (
                    ("recuperacao", metricas_recuperacao(grupo)),
                    ("resposta", metricas_resposta(grupo)),
                )
                for k, v in ms.items()
            },
        }
        if juiz:
            itens_rep = [i for i in itens if i["repeticao"] == rep]
            den = metricas_resposta(grupo)["acerto_respondiveis"].denominador
            elegiveis = sum(i.get("acerto_deterministico") is True for i in itens_rep)
            julgados = sum(i.get("veredicto_llm") is not None for i in itens_rep)
            aprovados = sum(i.get("veredicto_llm") is True for i in itens_rep)
            por_rep[str(rep)]["metricas"].update(
                {
                    "resposta.acerto_com_juiz": fracao(aprovados, den).model_dump(),
                    "resposta.cobertura_juiz": fracao(julgados, elegiveis).model_dump(),
                }
            )
    resumo = {}
    for nome in por_rep["1"]["metricas"]:
        taxas = [x["metricas"][nome]["taxa"] for x in por_rep.values()]
        validas = [t for t in taxas if t is not None]
        resumo[nome] = {
            "media": sum(validas) / len(validas) if validas else None,
            "pior": (max(validas) if nome.endswith("abstencao_indevida") else min(validas))
            if validas
            else None,
            "repeticoes_validas": len(validas),
        }

    base = retriever.base("oficial").registro.versao_base
    return RelatorioAvaliacao(
        executado_em=datetime.now().astimezone(),
        split=split,  # type: ignore[arg-type]
        cenarios=cenarios,  # type: ignore[arg-type]
        versao_base=base,
        versao_app=versao_app(),
        config_modelo={
            "provider": llm.nome,
            "modelo": llm.modelo,
            "temperatura": settings.llm_temperature,
            "max_tokens": settings.llm_max_tokens,
            "embeddings": settings.embeddings_provider,
            "top_k": settings.retrieval_top_k,
            "evidencia_min_score": settings.evidencia_min_score,
            "juiz": juiz.nome if juiz else "none",
            "modelo_juiz": juiz.modelo if juiz else None,
            "intervalo_s": intervalo_s,
            "tentativas_rate_limit": tentativas_rate_limit,
            "novas_tentativas": sum(i["tentativas"] - 1 for i in itens),
            "execucoes_previstas": len(perguntas) * repeticoes,
            "execucoes_concluidas": len(execs),
            "por_repeticao": por_rep,
            "resumo_repeticoes": resumo,
            "repeticoes": repeticoes,
            "perguntas": len(perguntas),
        },
        recuperacao=metricas_recuperacao(execs),
        resposta=resposta_metricas,
        por_categoria=metricas_por_categoria(execs),
        itens=itens,
    )


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description="Avaliação do assistente (numerador/denominador em todas as métricas)."
    )
    p.add_argument("--split", choices=["dev", "holdout", "todos"], default="dev")
    p.add_argument(
        "--cenarios", default="oficial", help="lista separada por vírgula: oficial,sem_kyc,adversarial"
    )
    p.add_argument("--repeticoes", type=int, default=1)
    p.add_argument("--saida", type=Path, required=True)
    p.add_argument("--juiz", choices=["none", "llm"], default="none")
    p.add_argument("--limite", type=int, default=None, help="só as N primeiras perguntas (smoke test do CI)")
    p.add_argument("--tentativas-rate-limit", type=int, choices=range(4), default=3)
    p.add_argument("--intervalo-s", type=float, default=0.0)
    args = p.parse_args(argv)
    if not math.isfinite(args.intervalo_s) or args.intervalo_s < 0:
        p.error("intervalo-s deve ser finito e nao negativo")

    cenarios = [c.strip() for c in args.cenarios.split(",") if c.strip()]
    invalidos = [c for c in cenarios if c not in CENARIOS_VALIDOS]
    if invalidos:
        p.error(f"cenários inválidos: {invalidos}")
    if args.repeticoes < 1 or (args.limite is not None and args.limite < 1):
        p.error("repeticoes e limite devem ser positivos")

    settings = get_settings()
    configurar_logging("WARNING")  # o relatório é a saída; o log de cada resposta fica quieto
    relatorio = avaliar(
        settings,
        args.split,
        cenarios,
        args.repeticoes,
        args.limite,
        usar_juiz=args.juiz == "llm",
        tentativas_rate_limit=args.tentativas_rate_limit,
        intervalo_s=args.intervalo_s,
    )
    saida = args.saida if args.saida.is_absolute() else Path.cwd() / args.saida
    saida.parent.mkdir(parents=True, exist_ok=True)
    saida.write_text(relatorio.model_dump_json(indent=2) + "\n", encoding="utf-8")
    from app.eval.relatorio_md import markdown

    saida.with_suffix(".md").write_text(markdown(relatorio), encoding="utf-8")

    print(f"relatório gravado em {args.saida}")
    for grupo, metricas in (("recuperacao", relatorio.recuperacao), ("resposta", relatorio.resposta)):
        for nome, f in metricas.items():
            taxa = f"{f.taxa:.0%}" if f.taxa is not None else "n/a"
            print(f"  {grupo}.{nome}: {f.numerador}/{f.denominador} ({taxa})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
