# -*- coding: utf-8 -*-
"""
Ferramenta manual/de desenvolvimento.

Corre o modelo activo com pre-visualizacao ao vivo e para com 'q' na janela ou
Ctrl+C. O ciclo de inferencia em si vive em inference_session.py, para nao
existir logica duplicada entre o modo manual e o ciclo autonomo (run_cycle.py).
"""

import argparse
import json
import logging
import sys
from pathlib import Path

import inference_session
from model_manager import ModelManager

PROJECT_ROOT = Path(__file__).resolve().parent
DEVICE_CONFIG_PATH = PROJECT_ROOT / "device_config.json"


def load_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def setup_logging(model_config):
    save_logs = model_config.get("save_logs", True)
    log_path = Path(model_config.get("log_path", PROJECT_ROOT / "logs" / "inference.log"))
    log_path.parent.mkdir(parents=True, exist_ok=True)

    if save_logs:
        logging.basicConfig(
            filename=str(log_path),
            level=logging.INFO,
            format="%(asctime)s | %(levelname)s | %(message)s",
            filemode="a",
        )
    else:
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s | %(levelname)s | %(message)s",
        )


def log_message(message):
    print(message)
    logging.info(message)


def make_preview_callback():
    """Mostra as caixas reais desenhadas pelo ultralytics; 'q' termina."""
    import cv2

    def callback(frame, result, detections):
        annotated = result.plot() if result is not None else frame
        cv2.imshow("YOLO NCNN", annotated)
        if (cv2.waitKey(1) & 0xFF) == ord("q"):
            log_message("Terminado pelo utilizador com a tecla q")
            return False
        return True

    return callback


def main(argv=None):
    parser = argparse.ArgumentParser(description="Execucao manual do modelo activo")
    parser.add_argument("--config", default=str(DEVICE_CONFIG_PATH))
    parser.add_argument("--duration", type=float, default=None, help="Duracao em segundos")
    parser.add_argument("--max-frames", type=int, default=None, help="Numero maximo de frames")
    parser.add_argument("--no-preview", action="store_true", help="Nao abrir a janela de video")
    args = parser.parse_args(argv)

    device_cfg = load_json(Path(args.config))

    manager = ModelManager(
        models_dir=device_cfg["model_storage_dir"],
        active_model_file=device_cfg["active_model_file"],
    )
    active = manager.get_active_paths()

    model_config = load_json(active["config_path"])
    manifest = load_json(active["manifest_path"])
    labels = load_json(active["labels_path"])

    setup_logging(model_config)
    log_message("Modo manual iniciado (Ctrl+C ou tecla 'q' para terminar)")

    show_preview = model_config.get("show_preview", True) and not args.no_preview
    frame_callback = make_preview_callback() if show_preview else None

    try:
        result = inference_session.run_session(
            model_root=Path(active["model_dir"]),
            manifest=manifest,
            labels=labels,
            config=model_config,
            duration_seconds=args.duration,
            max_frames=args.max_frames,
            runs_dir=device_cfg.get("runs_dir"),
            frame_callback=frame_callback,
            log_message=log_message,
        )
    finally:
        if show_preview:
            import cv2

            cv2.destroyAllWindows()

    log_message(f"Resultados guardados em: {result['run_dir']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
