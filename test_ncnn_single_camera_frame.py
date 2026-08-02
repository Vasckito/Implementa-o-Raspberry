import cv2
from picamera2 import Picamera2
from ultralytics import YOLO

MODEL_PATH = "/home/vasco/tese/modelo1/models/yolo_vine_v1/weights/model_ncnn_model"
OUT_IMG = "/home/vasco/tese/modelo1/single_camera_frame.jpg"

picam2 = Picamera2()
picam2.preview_configuration.main.size = (640, 480)
picam2.preview_configuration.main.format = "RGB888"
picam2.preview_configuration.align()
picam2.configure("preview")
picam2.start()

frame = picam2.capture_array()
picam2.stop()

print("frame shape:", frame.shape, "dtype:", frame.dtype)

cv2.imwrite(OUT_IMG, cv2.cvtColor(frame, cv2.COLOR_RGB2BGR))
print("saved:", OUT_IMG)

model = YOLO(MODEL_PATH, task="detect")
results = model(frame, conf=0.80, iou=0.45, imgsz=640, verbose=False)

result = results[0]
n = 0 if result.boxes is None else len(result.boxes)
print("detections:", n)

if result.boxes is not None:
    for box in result.boxes[:20]:
        x1, y1, x2, y2 = box.xyxy.tolist()[0]
        conf = float(box.conf.item())
        cls_id = int(box.cls.item())
        print(cls_id, conf, (x1, y1, x2, y2))