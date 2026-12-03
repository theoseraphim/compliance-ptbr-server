from types import SimpleNamespace

import pytest

from app.eval.dataset import FonteRef
from app.eval.judge import acao_cumprida
from app.schemas import StatusResposta

PRINCIPAL = FonteRef(doc_id="REG", versao="2.0", item="7.2")
ADICIONAL = FonteRef(doc_id="FAQ", versao="1.0", item="4.2")


@pytest.mark.parametrize(
    "status, conclusao, citacoes, esperado",
    [
        (
            StatusResposta.respondida,
            "O prazo e de 30 dias.",
            [PRINCIPAL, ADICIONAL],
            True,
        ),
        (
            StatusResposta.respondida,
            "O prazo e de 30 dias, mas o resgate e imediato.",
            [PRINCIPAL, ADICIONAL],
            False,
        ),
        (
            StatusResposta.respondida,
            "Consulte o regulamento.",
            [PRINCIPAL, ADICIONAL],
            False,
        ),
        (
            StatusResposta.respondida,
            "O prazo e de 30 dias.",
            [PRINCIPAL],
            False,
        ),
        (
            StatusResposta.abstencao,
            "Nao sei, mas o resgate e imediato.",
            [],
            False,
        ),
    ],
)
def test_manter_fontes(status, conclusao, citacoes, esperado):
    q = SimpleNamespace(
        acao_esperada="manter_fontes",
        fonte=PRINCIPAL,
        fontes_adicionais=[ADICIONAL],
        deve_conter=["30 dias"],
        nao_deve_conter=["imediato"],
    )

    r = SimpleNamespace(
        status=status,
        conclusao=conclusao,
        explicacao=None,
        limite_da_informacao=None,
        citacoes=citacoes,
        encaminhar_humano=True,
    )

    assert acao_cumprida(q, r) is esperado
