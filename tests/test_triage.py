"""Alerta de incidente a partir de eventos sintéticos (provider fake)."""

import json
import random
from datetime import UTC, datetime

import pytest

from app.api.routes_seguranca import eventos_sinteticos
from app.llm.base import resultado_de_texto
from app.llm.fake_provider import FakeLLM
from app.observability.triage import triar
from app.schemas import AlertaIncidente


def test_eventos_sinteticos_geram_alerta_valido(settings):
    eventos = eventos_sinteticos(settings, random.Random(7))
    alerta = triar(eventos, FakeLLM(), simulado=True)
    AlertaIncidente.model_validate(alerta.model_dump())
    assert alerta.simulado
    assert alerta.severidade in ("media", "alta", "critica")
    assert alerta.o_que_aconteceu and alerta.acao_imediata and alerta.evidencias


def test_llm_falhando_usa_regras(settings):
    alerta = triar(eventos_sinteticos(settings, random.Random(1)), FakeLLM(falhar=True), simulado=True)
    assert alerta.gerado_por == "regras"


def test_simulacao_pela_api(client):
    r = client.post("/api/v1/seguranca/simulacao")
    assert r.status_code == 200
    alerta = r.json()["alerta"]
    assert alerta["simulado"] is True
    assert client.get("/api/v1/seguranca/alertas").json()["alertas"][0]["id"] == alerta["id"]


@pytest.mark.parametrize("modo", ["valido", "nao_observado", "hora_inventada", "campos_extras", "timeout"])
def test_modelo_so_pode_destacar_um_tipo_observado(settings, modo):
    enviados = []

    class ProvedorTeste:
        nome = "teste"

        def gerar_json(self, sistema, mensagens, schema, **kwargs):
            enviados.append(mensagens[0].conteudo)
            if modo == "timeout":
                raise TimeoutError()
            saida = {
                "valido": {"tipo": "rate_limit"},
                "nao_observado": {"tipo": "forca_bruta"},
                "hora_inventada": {"tipo": "ontem às oito, por 12 horas"},
                "campos_extras": {"tipo": "rate_limit", "titulo": "às 23:59", "resumo": "por 12 horas"},
            }[modo]
            return resultado_de_texto(json.dumps(saida), schema, 10, 10, 1)

    evento = eventos_sinteticos(settings, random.Random(3))[0]
    evento.tipo = "rate_limit"
    evento.status_http = 429
    evento.rota = evento.ip_hash = evento.detalhe = "dado-privado"
    inicio = datetime(2026, 12, 2, 23, 59, 59, 750000, tzinfo=UTC)
    fim = datetime.fromisoformat("2026-12-02T21:00:02-03:00")
    eventos = [evento.model_copy(update={"ts": ts}) for ts in (fim, inicio)]
    alerta = triar(eventos, ProvedorTeste(), simulado=True)
    assert len(enviados) == 1 and "dado-privado" not in enviados[0]
    assert "dado-privado" not in alerta.model_dump_json()
    assert alerta.gerado_por == ("llm" if modo == "valido" else "regras")
    assert set(json.loads(enviados[0])) == {"eventos", "status_http", "severidade", "simulado"}
    assert alerta.simulado and alerta.periodo_inicio == inicio and alerta.periodo_fim == fim
    assert alerta.evidencias == ["rate_limit: 2"]
    assert "2026-12-02 23:59:59.750000+00:00 a 2026-12-03 00:00:02+00:00 (2,25 s)" in alerta.resumo
    regras = triar(eventos, None, simulado=True)
    assert alerta.resumo == regras.resumo
    assert alerta.titulo == (
        "Destaque: respostas 429 por limite de requisições" if modo == "valido" else regras.titulo
    )


def test_janela_com_um_evento_e_sem_eventos(settings):
    evento = eventos_sinteticos(settings, random.Random(3))[0]
    unico = triar([evento], None, simulado=True)
    assert unico.periodo_inicio == unico.periodo_fim == evento.ts
    assert "(0 s)" in unico.resumo
    vazio = triar([], None, simulado=True, agora=evento.ts)
    assert vazio.periodo_inicio == vazio.periodo_fim == evento.ts
    assert "Não houve eventos" in vazio.resumo


@pytest.mark.parametrize("cenario", ["rate_limit", "varredura", "forca_bruta", "todos"])
def test_simulador_local(cenario):
    from scripts.simulate_attack import simular

    alerta = simular(cenario)
    esperado = (
        {"rate_limit": 1, "varredura": 1, "forca_bruta": 1, "bloqueio_ip": 2}
        if cenario == "todos"
        else {cenario: 1}
    )
    if cenario in ("varredura", "forca_bruta"):
        esperado["bloqueio_ip"] = 1
    assert set(alerta.evidencias) == {f"{tipo}: {n}" for tipo, n in esperado.items()}
    assert alerta.simulado and alerta.gerado_por == "regras"
