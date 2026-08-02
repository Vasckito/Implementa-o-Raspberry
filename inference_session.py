# -*- coding: utf-8 -*-
"""
Sessao de inferencia reutilizavel.

Concentra o ciclo de captura/inferencia que antes estava duplicado em
run_model.py e run_current_model.py. O hardware (camara e modelo) entra por
injeccao de dependencias, o que permite testar a filtragem e a agregacao de
deteccoes sem ter picamera2/ultralytics/cv2 instalados.
"""

import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent

# Limites herdados do run_current_model.py original: caixas degeneradas ou
# demasiado pequenas sao ruido do detector e nao devem contar como deteccoes.
MIN_BOX_WIDTH = 10
MIN_BOX_HEIGHT = 10
MIN_BOX_AREA = 400


def load_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def build_label_map(labels):
    """Converte labels.json ({"0": "leaf"}) num mapa {int: str}."""
    if isinstance(labels, dict):
        return {int(k): v for k, v in labels.items()}
    return {i: name for i, name in enumerate(labels)}


def resolve_settings(manifest, config):
    """Deriva os parametros efectivos de camara e inferencia.

    O imgsz do export tem prioridade sobre o do config: usar um imgsz
    diferente do usado na exportacao NCNN gera deteccoes fantasma.
    """
    camera_cfg = config.get("camera", {})
    width, height = camera_cfg.get(
        "resolution",
        manifest.get("camera_resolution", [640, 480])
    )

    inference_cfg = config.get("inference", {})
    conf = inference_cfg.get("conf", manifest.get("confidence_default", 0.5))
    iou = inference_cfg.get("iou", manifest.get("iou_default", 0.45))

    export_input_size = manifest.get("input_size", [640, 640])
    if isinstance(export_input_size, int):
        export_input_size = [export_input_size, export_input_size]
    export_imgsz = (int(export_input_size[0]), int(export_input_size[-1]))

    configured_imgsz = inference_cfg.get("imgsz")
    if configured_imgsz is not None:
        cfg_imgsz = (
            (int(configured_imgsz), int(configured_imgsz))
            if isinstance(configured_imgsz, (int, float))
            else tuple(int(v) for v in configured_imgsz)
        )
        if cfg_imgsz != export_imgsz:
            logging.warning(
                "config.json define imgsz=%s mas o modelo foi exportado com "
                "imgsz=%s. A usar o valor do export para evitar deteccoes fantasma.",
                cfg_imgsz, export_imgsz
            )

    if not (0.1 <= float(iou) <= 0.8):
        logging.warning("iou=%s fora do intervalo esperado, a usar 0.45", iou)
        iou = 0.45

    return {
        "camera_width": int(width),
        "camera_height": int(height),
        "camera_format": camera_cfg.get("format", "RGB888"),
        "conf": float(conf),
        "iou": float(iou),
        "imgsz": export_imgsz if export_imgsz[0] == export_imgsz[1] else list(export_imgsz),
    }


def _unpack_box(box):
    """Normaliza uma caixa para (x1, y1, x2, y2, conf, cls_id).

    Aceita objectos do ultralytics (tensores) e estruturas simples usadas
    nos testes: dicionarios ou sequencias.
    """
    if isinstance(box, dict):
        x1, y1, x2, y2 = box["xyxy"]
        return float(x1), float(y1), float(x2), float(y2), float(box["conf"]), int(box["cls"])

    if hasattr(box, "xyxy"):
        coords = box.xyxy
        if hasattr(coords, "tolist"):
            coords = coords.tolist()
            if coords and isinstance(coords[0], (list, tuple)):
                coords = coords[0]
        x1, y1, x2, y2 = coords
        conf = box.conf
        cls_id = box.cls
        conf = conf.item() if hasattr(conf, "item") else conf
        cls_id = cls_id.item() if hasattr(cls_id, "item") else cls_id
        return float(x1), float(y1), float(x2), float(y2), float(conf), int(cls_id)

    x1, y1, x2, y2, conf, cls_id = box
    return float(x1), float(y1), float(x2), float(y2), float(conf), int(cls_id)


def is_valid_box(x1, y1, x2, y2):
    """Rejeita caixas degeneradas ou de area residual."""
    width = x2 - x1
    height = y2 - y1
    if width < MIN_BOX_WIDTH or height < MIN_BOX_HEIGHT:
        return False
    if width * height < MIN_BOX_AREA:
        return False
    return True


def filter_detections(boxes, label_map, frame_index=0, timestamp=None):
    """Aplica os limites minimos e devolve as deteccoes ja serializaveis."""
    timestamp = timestamp or _now_iso()
    detections = []

    for box in boxes or []:
        x1, y1, x2, y2, conf, cls_id = _unpack_box(box)
        if not is_valid_box(x1, y1, x2, y2):
            continue

        detections.append({
            "timestamp": timestamp,
            "frame": frame_index,
            "class_id": cls_id,
            "class": label_map.get(cls_id, str(cls_id)),
            "conf": round(conf, 4),
            "bbox": [round(x1, 1), round(y1, 1), round(x2, 1), round(y2, 1)],
        })

    return detections


def boxes_from_result(result):
    """Extrai a lista de caixas de um resultado do ultralytics (ou fake)."""
    if result is None:
        return []
    boxes = getattr(result, "boxes", None)
    if boxes is None:
        return []
    return list(boxes)


def format_detection(detection):
    x1, y1, x2, y2 = detection["bbox"]
    return (
        f"{detection['class']} conf={detection['conf']:.3f} "
        f"box=({x1:.1f},{y1:.1f},{x2:.1f},{y2:.1f})"
    )


def aggregate(detections):
    """Contagem de deteccoes por classe (para o resumo enviado ao servidor)."""
    counts = {}
    for detection in detections:
        counts[detection["class"]] = counts.get(detection["class"], 0) + 1
    return counts


def default_camera_factory(width, height, image_format):
    """Camara real (Picamera2). Importada aqui para nao ser precisa nos testes."""
    from picamera2 import Picamera2

    picam2 = Picamera2()
    picam2.preview_configuration.main.size = (width, height)
    picam2.preview_configuration.main.format = image_format
    picam2.preview_configuration.align()
    picam2.configure("preview")
    picam2.start()
    return picam2


def default_model_factory(weights_path):
    """Modelo real (Ultralytics/NCNN)."""
    from ultralytics import YOLO

    return YOLO(str(weights_path), task="detect")


def _stop_camera(camera):
    for method in ("stop", "close"):
        func = getattr(camera, method, None)
        if callable(func):
            try:
                func()
            except Exception as exc:  # pragma: no cover - depende do hardware
                logging.warning("Falha a fechar a camara (%s): %s", method, exc)


def run_session(
    model_root,
    manifest,
    labels,
    config,
    duration_seconds=None,
    max_frames=None,
    camera_factory=None,
    model_factory=None,
    runs_dir=None,
    frame_callback=None,
    log_message=None,
):
    """Corre uma sessao de inferencia e devolve o respectivo resumo.

    duration_seconds/max_frames a None significam sessao sem limite (parada
    por Ctrl+C ou pelo frame_callback devolver False). O frame_callback e
    usado pelo modo manual para desenhar a pre-visualizacao.
    """
    model_root = Path(model_root)
    camera_factory = camera_factory or default_camera_factory
    model_factory = model_factory or default_model_factory
    log = log_message or logging.info

    label_map = build_label_map(labels)
    settings = resolve_settings(manifest, config)

    weights_path = model_root / manifest["weights_path"]
    model_id = manifest.get("model_id", model_root.name)
    version = manifest.get("version", "unknown")

    started = datetime.now(timezone.utc)
    run_id = started.strftime("%Y%m%dT%H%M%SZ")
    runs_root = Path(runs_dir or config.get("runs_dir") or (PROJECT_ROOT / "runs"))
    run_dir = runs_root / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    log(f"Sessao {run_id} | modelo={model_id} v{version} | pesos={weights_path}")
    log(
        f"imgsz={settings['imgsz']} conf={settings['conf']} iou={settings['iou']} "
        f"limites: duracao={duration_seconds}s frames={max_frames}"
    )

    camera = camera_factory(
        settings["camera_width"],
        settings["camera_height"],
        settings["camera_format"],
    )
    model = model_factory(weights_path)

    detections = []
    frame_count = 0
    stop_reason = "completed"
    start_time = time.time()

    try:
        while True:
            if max_frames is not None and frame_count >= max_frames:
                stop_reason = "max_frames"
                break
            if duration_seconds is not None and (time.time() - start_time) >= duration_seconds:
                stop_reason = "duration"
                break

            frame = camera.capture_array()
            results = model(
                frame,
                conf=settings["conf"],
                iou=settings["iou"],
                imgsz=settings["imgsz"],
                verbose=False,
            )
            result = results[0] if results else None

            frame_detections = filter_detections(
                boxes_from_result(result),
                label_map,
                frame_index=frame_count + 1,
            )
            detections.extend(frame_detections)

            frame_count += 1
            elapsed = time.time() - start_time
            fps = frame_count / elapsed if elapsed > 0 else 0.0

            message = (
                f"frame={frame_count} detections={len(frame_detections)} fps={fps:.2f}"
            )
            if frame_detections:
                message += " | " + " ; ".join(format_detection(d) for d in frame_detections)
            log(message)

            if frame_callback is not None and frame_callback(frame, result, frame_detections) is False:
                stop_reason = "callback"
                break

    except KeyboardInterrupt:
        stop_reason = "interrupted"
        log("Sessao interrompida pelo utilizador (Ctrl+C)")
    finally:
        _stop_camera(camera)

    duration = time.time() - start_time
    finished = datetime.now(timezone.utc)

    summary = {
        "run_id": run_id,
        "model_id": model_id,
        "version": version,
        "model_dir": str(model_root),
        "started_at": started.isoformat(),
        "finished_at": finished.isoformat(),
        "duration_seconds": round(duration, 3),
        "frames": frame_count,
        "detections_total": len(detections),
        "detections_by_class": aggregate(detections),
        "fps": round(frame_count / duration, 3) if duration > 0 else 0.0,
        "stop_reason": stop_reason,
        "settings": settings,
    }

    summary_path = run_dir / "summary.json"
    detections_path = run_dir / "detections.json"

    with open(summary_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, ensure_ascii=False)

    with open(detections_path, "w", encoding="utf-8") as f:
        json.dump({"run_id": run_id, "detections": detections}, f, indent=2, ensure_ascii=False)

    log(
        f"Sessao {run_id} terminada: frames={frame_count} "
        f"deteccoes={len(detections)} fps={summary['fps']} motivo={stop_reason}"
    )

    result_payload = dict(summary)
    result_payload["detections"] = detections
    result_payload["run_dir"] = str(run_dir)
    result_payload["summary_path"] = str(summary_path)
    result_payload["detections_path"] = str(detections_path)
    return result_payload
