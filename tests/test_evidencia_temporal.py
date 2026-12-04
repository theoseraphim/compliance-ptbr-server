from datetime import date

from app.eval.dataset import carregar_perguntas


def test_evidencia_considera_titulo_documento(settings, retriever_sessao):
    perguntas = carregar_perguntas(settings.caminho("data/eval/perguntas.jsonl"))
    q = next(p for p in perguntas if p.id == "P006")

    rec = retriever_sessao.recuperar(q.pergunta, date(2026, 12, 2), "oficial", 6)

    ids = [t.trecho_id for t in rec.trechos]

    assert rec.evidencia_suficiente
    assert "REG@2.0#7.2" in ids
    assert "REG@3.0#7.2" not in ids
