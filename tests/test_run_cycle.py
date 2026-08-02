# -*- coding: utf-8 -*-
"""Teste de integracao do ciclo completo, sem hardware nem rede.

O ponto critico e a garantia de que o proximo despertar e sempre planeado,
mesmo quando a sincronizacao ou a inferencia falham.
"""

import json

import pytest

import results_reporter
import run_cycle
import sync_manager
from tests.test_inference_session import FakeBox, FakeCamera, make_model
from tests.test_results_reporter import FakeRequests


@pytest.fixture(autouse=True)
def servidor_inacessivel(monkeypatch):
    """Nenhum teste toca na rede: o GET da sincronizacao falha sempre."""

    class SemRede:
        def get(self, *args, **kwargs):
            raise ConnectionError("servidor inacessivel")

    monkeypatch.setattr(sync_manager, "requests", SemRede())


MANIFEST = {
    "model_id": "yolo_vine",
    "version": "1.0.0",
    "weights_path": "weights/model_ncnn_model",
    "input_size": [640, 640],
    "camera_resolution": [640, 480],
    "confidence_default": 0.5,
    "iou_default": 0.45,
}


@pytest.fixture
def device_config_path(tmp_path):
    model_dir = tmp_path / "models" / "yolo_vine_v1"
    (model_dir / "weights").mkdir(parents=True)
    (model_dir / "manifest.json").write_text(json.dumps(MANIFEST), encoding="utf-8")
    (model_dir / "labels.json").write_text(json.dumps({"0": "leaf", "1": "symptom"}), encoding="utf-8")
    (model_dir / "config.json").write_text(
        json.dumps({"camera": {"resolution": [640, 480]}, "inference": {"conf": 0.5, "iou": 0.45}}),
        encoding="utf-8",
    )

    active_model_file = tmp_path / "active_model.json"
    active_model_file.write_text(
        json.dumps({"active_model": "yolo_vine_v1", "version": "1.0.0"}), encoding="utf-8"
    )

    config = {
        "device_id": "dev123",
        "api_key": "chave",
        "server_url": "http://servidor:8000/api/v3/secure",
        "assigned_task": "obdetection",
        "model_storage_dir": str(tmp_path / "models"),
        "active_model_file": str(active_model_file),
        "log_path": str(tmp_path / "logs" / "sync.log"),
        "cycle_log_path": str(tmp_path / "logs" / "cycle.log"),
        "runs_dir": str(tmp_path / "runs"),
        "pending_uploads_dir": str(tmp_path / "pending_uploads"),
        "session": {"duration_seconds": None, "max_frames": 2},
        "power": {"mode": "shutdown_only", "enabled": False, "dry_run": True, "interval_minutes": 30},
    }

    config_path = tmp_path / "device_config.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    return config_path


def test_ciclo_completo_sem_servidor(monkeypatch, device_config_path, tmp_path):
    """Servidor inacessivel: o ciclo corre na mesma e o relatorio fica em fila."""
    monkeypatch.setattr(results_reporter, "requests", FakeRequests([ConnectionError("offline")] * 5))

    outcome = run_cycle.run_cycle(
        device_config_path,
        camera_factory=lambda w, h, f: FakeCamera(),
        model_factory=lambda weights: make_model([[FakeBox((0, 0, 100, 100), 0.9, 1)]]),
    )

    assert "error" not in outcome
    assert outcome["sync"]["status"] == "error"          # sem servidor, engolido
    assert outcome["session"]["frames"] == 2
    assert outcome["session"]["detections_total"] == 2
    assert outcome["report"]["status"] == "queued"
    assert outcome["power"]["executed"] is False         # dry-run
    assert outcome["power"]["next_wake"]

    assert list((tmp_path / "pending_uploads").glob("*.json"))
    run_dir = tmp_path / "runs" / outcome["session"]["run_id"]
    assert (run_dir / "summary.json").exists()
    assert (run_dir / "detections.json").exists()


def test_proximo_despertar_e_planeado_mesmo_com_falha_na_inferencia(
    monkeypatch, device_config_path
):
    monkeypatch.setattr(results_reporter, "requests", FakeRequests())

    def camera_avariada(*args, **kwargs):
        raise RuntimeError("camara nao detectada")

    outcome = run_cycle.run_cycle(device_config_path, camera_factory=camera_avariada)

    assert "camara nao detectada" in outcome["error"]
    assert outcome["session"] is None
    assert outcome["power"]["next_wake"]
    assert outcome["power"]["mode"] == "shutdown_only"


def test_ciclo_envia_resultados_quando_ha_rede(monkeypatch, device_config_path):
    fake = FakeRequests()
    monkeypatch.setattr(results_reporter, "requests", fake)

    outcome = run_cycle.run_cycle(
        device_config_path,
        camera_factory=lambda w, h, f: FakeCamera(),
        model_factory=lambda weights: make_model([[]]),
    )

    assert outcome["report"]["status"] == "sent"
    assert fake.calls[0]["url"].endswith("/devices/dev123/results")
    assert fake.calls[0]["headers"]["X-API-Key"] == "chave"
