import pytest

from app.eval import runner


@pytest.mark.parametrize(
    "erros,retries,esperas,concluidas,tentativas",
    [
        (["groq: RateLimitError"], 3, [15], 1, 2),
        (["groq: RateLimitError"] * 4, 3, [15, 30, 60], 0, 4),
        (["groq: BadRequestError"], 3, [], 0, 1),
        (["groq: RateLimitError"], 0, [], 0, 1),
    ],
)
def test_rate_limit(settings, monkeypatch, erros, retries, esperas, concluidas, tentativas):
    pendentes = iter(erros)
    pausas = []
    original = runner.Pipeline.executar

    def executar(self, *args, **kwargs):
        erro = next(pendentes, None)
        if erro:
            raise runner.ModeloIndisponivel(erro)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(runner.Pipeline, "executar", executar)
    monkeypatch.setattr(runner.time, "sleep", pausas.append)

    rel = runner.avaliar(
        settings,
        "dev",
        ["oficial"],
        limite=1,
        tentativas_rate_limit=retries,
    )

    assert pausas == esperas
    assert rel.config_modelo["execucoes_previstas"] == 1
    assert rel.config_modelo["execucoes_concluidas"] == concluidas
    assert rel.config_modelo["novas_tentativas"] == tentativas - 1
    assert len(rel.itens) == 1
    assert rel.itens[0]["tentativas"] == tentativas

    if not concluidas:
        assert rel.itens[0]["erro"] == "modelo_indisponivel"
        assert rel.itens[0]["motivo_erro"] == erros[-1]
    else:
        assert "erro" not in rel.itens[0]


def test_intervalo_entre_perguntas(settings, monkeypatch):
    pausas = []
    monkeypatch.setattr(runner.time, "sleep", pausas.append)

    rel = runner.avaliar(
        settings,
        "dev",
        ["oficial"],
        limite=3,
        intervalo_s=5,
    )

    assert pausas == [5, 5]
    assert rel.config_modelo["execucoes_concluidas"] == 3
    assert rel.config_modelo["novas_tentativas"] == 0
