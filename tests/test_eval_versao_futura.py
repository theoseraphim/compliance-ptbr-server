import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.eval.dataset import FonteRef, PerguntaAvaliacao
from app.eval.judge import acerto_deterministico
from app.schemas import Aviso, StatusResposta


@pytest.fixture
def pergunta():
    linhas = Path("data/eval/perguntas.jsonl").read_text(encoding="utf-8").splitlines()

    for linha in linhas:
        if not linha.strip():
            continue
        dados = json.loads(linha)
        if dados["id"] == "P006":
            assert dados["split"] == "dev"
            return PerguntaAvaliacao.model_validate(dados)

    pytest.fail("P006 nao encontrada")


@pytest.mark.parametrize(
    "caso, esperado",
    [
        ("correto", True),
        ("sem_aviso", False),
        ("data_errada", False),
        ("referencia_errada", False),
        ("tipo_errado", False),
        ("cita_futura", False),
        ("sem_citacao", False),
        ("prazo_errado", False),
        ("sem_indicacao_vigencia", False),
    ],
)
def test_p006_versao_futura(pergunta, caso, esperado):
    principal = FonteRef(doc_id="REG", versao="2.0", item="7.2")
    futura = FonteRef(doc_id="REG", versao="3.0", item="7.2")

    aviso = Aviso(
        tipo="versao_futura",
        referencia="REG@3.0#7.2",
        mensagem=("A versao 3.0 entra em vigor em 01/01/2027. Ela ainda nao vale para a data consultada."),
    )

    resposta = SimpleNamespace(
        status=StatusResposta.respondida,
        conclusao="Nao. O prazo vigente e de 30 dias.",
        explicacao=None,
        limite_da_informacao=None,
        citacoes=[principal],
        avisos=[aviso],
    )

    if caso == "sem_aviso":
        resposta.avisos = []
    elif caso == "data_errada":
        aviso.mensagem = aviso.mensagem.replace("01/01/2027", "01/02/2027")
    elif caso == "referencia_errada":
        aviso.referencia = "REG@3.0#7.3"
    elif caso == "tipo_errado":
        aviso.tipo = "versao_anterior"
    elif caso == "cita_futura":
        resposta.citacoes.append(futura)
    elif caso == "sem_citacao":
        resposta.citacoes = []
    elif caso == "prazo_errado":
        resposta.conclusao = "O prazo vigente e de 15 dias."
    elif caso == "sem_indicacao_vigencia":
        aviso.mensagem = "A versao 3.0 inicia em 01/01/2027."

    assert acerto_deterministico(pergunta, resposta) is esperado
