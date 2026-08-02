import json
import time
import logging
from pathlib import Path

import cv2
from picamera2 import Picamera2
from ultralytics import YOLO

from model_manager import ModelManager


PROJECT_ROOT = Path("/home/vasco/tese/modelo1")
DEVICE_CONFIG_PATH = PROJECT_ROOT / "device_config.json"

def load_json(path: Path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)

device_cfg = load_json(DEVICE_CONFIG_PATH)

manager = ModelManager(
    models_dir=device_cfg["model_storage_dir"],
    active_model_file=device_cfg["active_model_file"]
)

active = manager.get_active_paths()

model_root = Path(active["model_dir"])
config = load_json(active["config_path"])
manifest = load_json(active["manifest_path"])
labels = load_json(active["labels_path"])
label_map = {int(k): v for k, v in labels.items()}

weights_path = model_root / manifest["weights_path"]

camera_cfg = config.get("camera", {})
camera_width, camera_height = camera_cfg.get(
    "resolution",
    manifest.get("camera_resolution", [640, 480])
)
camera_format = "RGB888"
show_preview = False

inference_cfg = config.get("inference", {})
conf_default = inference_cfg.get("conf", manifest.get("confidence_default", 0.5))
iou_default = inference_cfg.get("iou", manifest.get("iou_default", 0.45))

export_input_size = manifest.get("input_size", [640, 640])
if isinstance(export_input_size, int):
    export_input_size = [export_input_size, export_input_size]
export_imgsz = (int(export_input_size[0]), int(export_input_size[-1]))  # (h, w)

configured_imgsz = inference_cfg.get("imgsz")
if configured_imgsz is not None:
    cfg_imgsz = (
        (int(configured_imgsz), int(configured_imgsz))
        if isinstance(configured_imgsz, (int, float))
        else tuple(int(v) for v in configured_imgsz)
    )
    if cfg_imgsz != export_imgsz:
        logging.warning(
            "device_config.json define imgsz=%s mas o modelo foi exportado com "
            "imgsz=%s. A usar o valor do export para evitar detecoes fantasma.",
            cfg_imgsz, export_imgsz
        )

imgsz = export_imgsz if export_imgsz[0] == export_imgsz[1] else list(export_imgsz)


if not (0.1 <= iou_default <= 0.8):
    logging.warning("iou_default=%s fora do intervalo esperado, a usar 0.45", iou_default)
    iou_default = 0.45

save_logs = config.get("save_logs", True)

log_path = Path(
    config.get(
        "log_path",
        manifest.get("log_path", str(PROJECT_ROOT / "logs" / "inference.log"))
    )
)

log_path.parent.mkdir(parents=True, exist_ok=True)

if save_logs:
    logging.basicConfig(
        filename=str(log_path),
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s",
        filemode="a"
    )
else:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s"
    )

def log_message(message: str):
    print(message)
    logging.info(message)


log_message("Application started")
log_message(f"Active model folder: {model_root}")
log_message(f"Selected weights: {weights_path}")
log_message(f"Using imgsz={imgsz} (exportado com {export_imgsz}), iou={iou_default}, conf={conf_default}")

picam2 = Picamera2()
picam2.preview_configuration.main.size = (camera_width, camera_height)
picam2.preview_configuration.main.format = camera_format
picam2.preview_configuration.align()
picam2.configure("preview")
picam2.start()

model = YOLO(str(weights_path), task="detect")

log_message("Model loaded successfully")

frame_count = 0
start_time = time.time()

try:
    while True:
        frame = picam2.capture_array()

        if frame_count == 0:
            cv2.imwrite("/home/vasco/tese/modelo1/debug_camera_frame.jpg", frame)
            log_message("Saved first camera frame to /home/vasco/tese/modelo1/debug_camera_frame.jpg")


        results = model(
            frame,
            conf=conf_default,
            iou=iou_default,
            imgsz=imgsz,
            verbose=False
        )
        
        result = results[0]

        detections_summary = []
        valid_boxes = 0

        if result.boxes is not None:
            for box in result.boxes:
                x1, y1, x2, y2 = box.xyxy.tolist()[0]
                conf = float(box.conf.item())
                cls_id = int(box.cls.item())

                width = x2 - x1
                height = y2 - y1
                area = width * height

                # Ignorar caixas degeneradas ou demasiado pequenas
                if width < 10 or height < 10:
                    continue

                # Ignorar caixas com area muito pequena
                if area < 400:
                    continue

                class_name = label_map.get(cls_id, str(cls_id))
                valid_boxes += 1

                detections_summary.append(
                    f"{class_name} conf={conf:.3f} box=({x1:.1f},{y1:.1f},{x2:.1f},{y2:.1f})"
                )
                
        detection_count = valid_boxes

        frame_count += 1
        elapsed = time.time() - start_time
        fps = frame_count / elapsed if elapsed > 0 else 0.0

        message = f"frame={frame_count} detections={detection_count} fps={fps:.2f}"
        if detections_summary:
            message += " | " + " ; ".join(detections_summary)

        log_message(message)

        if show_preview:
            # FIX: antes desenhava-se sobre uma copia da frame sem qualquer
            # anotacao. result.plot() desenha as caixas e labels reais.
            annotated_frame = result.plot()
            cv2.imshow("YOLO NCNN", annotated_frame)
            key = cv2.waitKey(1) & 0xFF
            if key == ord("q"):
                log_message("Stopped by user with key q")
                break

except Exception as e:
    logging.exception(f"Inference error: {e}")
    raise

finally:
    picam2.stop()
    cv2.destroyAllWindows()
    log_message("Application finished")

