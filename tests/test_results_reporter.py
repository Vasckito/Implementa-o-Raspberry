# -*- coding: utf-8 -*-
"""Testes do envio de resultados: sucesso, fila offline e reenvio ordenado."""

import json

import pytest

import results_reporter
from results_reporter import ResultsReporter


class FakeResponse:
    def __init__(self, status_code=201):
        self.status_code = status_code


class FakeRequests:
    """Substitui o modulo requests. Cada entrada de `behaviour` e um resultado."""

    def __init__(self, behaviour=None):
        self.behaviour = list(behaviour or [])
        self.calls = []

    def post(self, url, headers=None, json=None, timeout=None):
        self.calls.append({"url": url, "headers": headers, "json": json, "timeout": timeout})
        outcome = self.behaviour.pop(0) if self.behaviour else FakeResponse(201)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


@pytest.fixture
def config(tmp_path):
    return {
        "device_id": "dev123",
        "api_key": "chave",
        "server_url": "http://servidor:8000/api/v3/secure",
        "pending_uploads_dir": str(tmp_path / "pending_uploads"),
        "upload_timeout_seconds": 5,
    }


@pytest.fixture
def session_result():
    return {
        "run_id": "20260731T101500Z",
        "model_id": "yolo_vine",
        "version": "1.0.0",
        "frames": 10,
        "detections_total": 1,
        "fps": 1.2,
        "run_dir": "/tmp/runs/x",
        "summary_path": "/tmp/runs/x/summary.json",
        "detections_path": "/tmp/runs/x/detections.json",
        "detections": [{"class": "symptom", "conf": 0.9, "bbox": [1, 2, 3, 4]}],
    }


def install_fake_requests(monkeypatch, behaviour=None):
    fake = FakeRequests(behaviour)
    monkeypatch.setattr(results_reporter, "requests", fake)
    return fake


def test_endpoint_derivado_do_server_url(config):
    reporter = ResultsReporter(config, log_message=lambda m: None)
    assert reporter.endpoint == "http://servidor:8000/api/v3/secure/devices/dev123/results"


def test_endpoint_explicito_tem_prioridade(config):
    config["results_endpoint"] = "http://outro/resultados"
    reporter = ResultsReporter(config, log_message=lambda m: None)
    assert reporter.endpoint == "http://outro/resultados"


def test_envio_com_sucesso_nao_deixa_fila(monkeypatch, config, session_result):
    fake = install_fake_requests(monkeypatch)
    reporter = ResultsReporter(config, log_message=lambda m: None)

    outcome = reporter.report(session_result)

    assert outcome["status"] == "sent"
    assert reporter.pending_files() == []

    call = fake.calls[0]
    assert call["headers"]["X-API-Key"] == "chave"
    assert call["timeout"] == 5
    assert call["json"]["device_id"] == "dev123"
    assert call["json"]["summary"]["frames"] == 10
    # Os caminhos locais do Pi nao interessam ao servidor.
    assert "run_dir" not in call["json"]["summary"]
    assert len(call["json"]["detections"]) == 1


def test_falha_de_rede_coloca_em_fila_sem_levantar(monkeypatch, config, session_result):
    install_fake_requests(monkeypatch, [ConnectionError("sem rede")])
    reporter = ResultsReporter(config, log_message=lambda m: None)

    outcome = reporter.report(session_result)

    assert outcome["status"] == "queued"
    pending = reporter.pending_files()
    assert len(pending) == 1

    payload = json.loads(pending[0].read_text(encoding="utf-8"))
    assert payload["run_id"] == "20260731T101500Z"
    assert payload["detections"][0]["class"] == "symptom"


def test_timeout_tambem_coloca_em_fila(monkeypatch, config, session_result):
    install_fake_requests(monkeypatch, [TimeoutError("demorou demais")])
    reporter = ResultsReporter(config, log_message=lambda m: None)

    assert reporter.report(session_result)["status"] == "queued"
    assert len(reporter.pending_files()) == 1


def test_erro_http_do_servidor_coloca_em_fila(monkeypatch, config, session_result):
    install_fake_requests(monkeypatch, [FakeResponse(500)])
    reporter = ResultsReporter(config, log_message=lambda m: None)

    assert reporter.report(session_result)["status"] == "queued"
    assert len(reporter.pending_files()) == 1


def test_flush_reenvia_do_mais_antigo_para_o_mais_recente(monkeypatch, config):
    reporter = ResultsReporter(config, log_message=lambda m: None)

    for index, run_id in enumerate(["run_c", "run_a", "run_b"]):
        path = reporter.queue({"device_id": "dev123", "run_id": run_id, "detections": []})
        # mtimes crescentes por ordem de criacao
        import os

        os.utime(path, (1000 + index, 1000 + index))

    fake = install_fake_requests(monkeypatch)
    outcome = reporter.flush_pending()

    assert outcome == {"sent": 3, "failed": 0, "pending": 0}
    assert [call["json"]["run_id"] for call in fake.calls] == ["run_c", "run_a", "run_b"]
    assert reporter.pending_files() == []


def test_flush_para_no_primeiro_erro_e_mantem_os_restantes(monkeypatch, config):
    reporter = ResultsReporter(config, log_message=lambda m: None)

    import os

    for index, run_id in enumerate(["run_1", "run_2", "run_3"]):
        path = reporter.queue({"device_id": "dev123", "run_id": run_id, "detections": []})
        os.utime(path, (2000 + index, 2000 + index))

    fake = install_fake_requests(monkeypatch, [FakeResponse(201), ConnectionError("caiu")])
    outcome = reporter.flush_pending()

    assert outcome["sent"] == 1
    assert outcome["failed"] == 1
    assert outcome["pending"] == 2
    assert len(fake.calls) == 2
    assert [p.stem for p in reporter.pending_files()] == ["run_2", "run_3"]


def test_flush_sem_fila_nao_faz_pedidos(monkeypatch, config):
    fake = install_fake_requests(monkeypatch)
    reporter = ResultsReporter(config, log_message=lambda m: None)

    assert reporter.flush_pending() == {"sent": 0, "failed": 0, "pending": 0}
    assert fake.calls == []


def test_flush_descarta_ficheiro_corrompido(monkeypatch, config):
    reporter = ResultsReporter(config, log_message=lambda m: None)
    (reporter.pending_dir / "lixo.json").write_text("{isto nao e json", encoding="utf-8")

    fake = install_fake_requests(monkeypatch)
    outcome = reporter.flush_pending()

    assert outcome["pending"] == 0
    assert fake.calls == []


def test_relatorio_offline_e_reenviado_no_ciclo_seguinte(monkeypatch, config, session_result):
    """Cenario real: sessao sem rede, ciclo seguinte com rede."""
    install_fake_requests(monkeypatch, [ConnectionError("sem rede")])
    reporter = ResultsReporter(config, log_message=lambda m: None)
    reporter.report(session_result)
    assert len(reporter.pending_files()) == 1

    fake = install_fake_requests(monkeypatch)
    outcome = reporter.flush_pending()

    assert outcome["sent"] == 1
    assert fake.calls[0]["json"]["run_id"] == "20260731T101500Z"
    assert reporter.pending_files() == []
