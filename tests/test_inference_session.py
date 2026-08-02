# -*- coding: utf-8 -*-
"""Testes da filtragem de caixas e da agregacao da sessao de inferencia.

Correm sem picamera2/ultralytics/cv2: a camara e o modelo entram por injeccao.
"""

import json

import pytest

import inference_session as isession


MANIFEST = {
    "model_id": "yolo_vine",
    "version": "1.0.0",
    "weights_path": "weights/model_ncnn_model",
    "input_size": [640, 640],
    "camera_resolution": [640, 480],
    "confidence_default": 0.5,
    "iou_default": 0.45,
}

LABELS = {"0": "leaf", "1": "symptom"}

CONFIG = {
    "camera": {"resolution": [640, 480], "format": "RGB888"},
    "inference": {"conf": 0.8, "iou": 0.45, "imgsz": 640},
}


class FakeBox:
    """Imita o suficiente de um box do ultralytics (xyxy/conf/cls)."""

    class _Scalar:
        def __init__(self, value):
            self._value = value

        def item(self):
            return self._value

    class _Coords:
        def __init__(self, coords):
            self._coords = coords

        def tolist(self):
            return [list(self._coords)]

    def __init__(self, xyxy, conf, cls_id):
        self.xyxy = self._Coords(xyxy)
        self.conf = self._Scalar(conf)
        self.cls = self._Scalar(cls_id)


class FakeResult:
    def __init__(self, boxes):
        self.boxes = boxes


class FakeCamera:
    def __init__(self, frames=100):
        self.frames = frames
        self.captured = 0
        self.stopped = False

    def capture_array(self):
        self.captured += 1
        return f"frame-{self.captured}"

    def stop(self):
        self.stopped = True


def make_model(results_per_frame):
    calls = []

    def model(frame, **kwargs):
        calls.append((frame, kwargs))
        index = min(len(calls) - 1, len(results_per_frame) - 1)
        return [FakeResult(results_per_frame[index])]

    model.calls = calls
    return model


def test_caixa_valida_e_aceite():
    assert isession.is_valid_box(0, 0, 100, 100) is True


@pytest.mark.parametrize(
    "box",
    [
        (0, 0, 5, 100),      # largura < 10
        (0, 0, 100, 5),      # altura < 10
        (0, 0, 15, 15),      # area 225 < 400
        (10, 10, 10, 10),    # caixa degenerada
    ],
)
def test_caixas_pequenas_ou_degeneradas_sao_rejeitadas(box):
    assert isession.is_valid_box(*box) is False


def test_filtragem_mantem_apenas_caixas_validas_e_mapeia_classes():
    label_map = isession.build_label_map(LABELS)
    boxes = [
        FakeBox((0, 0, 100, 100), 0.95, 0),     # valida
        FakeBox((0, 0, 5, 200), 0.99, 1),       # largura pequena
        FakeBox((0, 0, 200, 4), 0.99, 1),       # altura pequena
        FakeBox((0, 0, 19, 20), 0.99, 0),       # area 380 < 400
        FakeBox((10, 10, 60, 60), 0.70, 1),     # valida
    ]

    detections = isession.filter_detections(boxes, label_map, frame_index=3)

    assert len(detections) == 2
    assert [d["class"] for d in detections] == ["leaf", "symptom"]
    assert detections[0]["bbox"] == [0.0, 0.0, 100.0, 100.0]
    assert detections[0]["frame"] == 3
    assert detections[0]["conf"] == pytest.approx(0.95)


def test_filtragem_no_limite_exacto_da_area():
    label_map = isession.build_label_map(LABELS)
    # 20x20 = 400 e aceite; 20x19 = 380 nao.
    aceite = isession.filter_detections([FakeBox((0, 0, 20, 20), 0.9, 0)], label_map)
    rejeitada = isession.filter_detections([FakeBox((0, 0, 20, 19), 0.9, 0)], label_map)

    assert len(aceite) == 1
    assert rejeitada == []


def test_classe_desconhecida_usa_o_id():
    detections = isession.filter_detections([FakeBox((0, 0, 50, 50), 0.9, 7)], {0: "leaf"})
    assert detections[0]["class"] == "7"


def test_agregacao_conta_por_classe():
    detections = [
        {"class": "leaf"},
        {"class": "leaf"},
        {"class": "symptom"},
    ]
    assert isession.aggregate(detections) == {"leaf": 2, "symptom": 1}


def test_agregacao_sem_deteccoes():
    assert isession.aggregate([]) == {}


def test_resolve_settings_prefere_imgsz_do_export():
    manifest = dict(MANIFEST, input_size=[320, 320])
    settings = isession.resolve_settings(manifest, CONFIG)

    assert settings["imgsz"] == (320, 320)
    assert settings["conf"] == 0.8
    assert settings["camera_width"] == 640


def test_resolve_settings_corrige_iou_invalido():
    config = {"inference": {"conf": 0.5, "iou": 5.0}}
    assert isession.resolve_settings(MANIFEST, config)["iou"] == 0.45


def test_run_session_respeita_max_frames_e_escreve_ficheiros(tmp_path):
    camera = FakeCamera()
    model = make_model([[FakeBox((0, 0, 100, 100), 0.9, 1), FakeBox((0, 0, 2, 2), 0.9, 0)]])

    result = isession.run_session(
        model_root=tmp_path / "modelo",
        manifest=MANIFEST,
        labels=LABELS,
        config=CONFIG,
        max_frames=3,
        camera_factory=lambda w, h, f: camera,
        model_factory=lambda weights: model,
        runs_dir=tmp_path / "runs",
        log_message=lambda msg: None,
    )

    assert result["frames"] == 3
    assert result["stop_reason"] == "max_frames"
    # 1 caixa valida por frame (a segunda e ruido de 2x2).
    assert result["detections_total"] == 3
    assert result["detections_by_class"] == {"symptom": 3}
    assert result["model_id"] == "yolo_vine"
    assert result["version"] == "1.0.0"
    assert result["fps"] > 0
    assert camera.stopped is True

    run_dir = tmp_path / "runs" / result["run_id"]
    summary = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))
    detections = json.loads((run_dir / "detections.json").read_text(encoding="utf-8"))

    assert summary["frames"] == 3
    assert "detections" not in summary
    assert len(detections["detections"]) == 3
    assert detections["detections"][0]["class"] == "symptom"


def test_run_session_passa_parametros_de_inferencia_ao_modelo(tmp_path):
    model = make_model([[]])

    isession.run_session(
        model_root=tmp_path / "modelo",
        manifest=MANIFEST,
        labels=LABELS,
        config=CONFIG,
        max_frames=1,
        camera_factory=lambda w, h, f: FakeCamera(),
        model_factory=lambda weights: model,
        runs_dir=tmp_path / "runs",
        log_message=lambda msg: None,
    )

    _, kwargs = model.calls[0]
    assert kwargs["conf"] == 0.8
    assert kwargs["iou"] == 0.45
    assert kwargs["imgsz"] == (640, 640)


def test_run_session_para_quando_o_callback_devolve_false(tmp_path):
    camera = FakeCamera()

    result = isession.run_session(
        model_root=tmp_path / "modelo",
        manifest=MANIFEST,
        labels=LABELS,
        config=CONFIG,
        camera_factory=lambda w, h, f: camera,
        model_factory=lambda weights: make_model([[]]),
        runs_dir=tmp_path / "runs",
        frame_callback=lambda frame, result, dets: False,
        log_message=lambda msg: None,
    )

    assert result["frames"] == 1
    assert result["stop_reason"] == "callback"


def test_run_session_guarda_resultados_apos_ctrl_c(tmp_path):
    class InterruptingCamera(FakeCamera):
        def capture_array(self):
            if self.captured >= 2:
                raise KeyboardInterrupt
            return super().capture_array()

    camera = InterruptingCamera()

    result = isession.run_session(
        model_root=tmp_path / "modelo",
        manifest=MANIFEST,
        labels=LABELS,
        config=CONFIG,
        camera_factory=lambda w, h, f: camera,
        model_factory=lambda weights: make_model([[FakeBox((0, 0, 50, 50), 0.9, 0)]]),
        runs_dir=tmp_path / "runs",
        log_message=lambda msg: None,
    )

    assert result["stop_reason"] == "interrupted"
    assert result["frames"] == 2
    assert camera.stopped is True
    assert (tmp_path / "runs" / result["run_id"] / "summary.json").exists()


def test_run_session_termina_por_duracao(tmp_path):
    result = isession.run_session(
        model_root=tmp_path / "modelo",
        manifest=MANIFEST,
        labels=LABELS,
        config=CONFIG,
        duration_seconds=0,
        camera_factory=lambda w, h, f: FakeCamera(),
        model_factory=lambda weights: make_model([[]]),
        runs_dir=tmp_path / "runs",
        log_message=lambda msg: None,
    )

    assert result["frames"] == 0
    assert result["stop_reason"] == "duration"
