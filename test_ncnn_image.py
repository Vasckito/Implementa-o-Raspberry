from ultralytics import YOLO
import cv2
from pathlib import Path

image_path = Path("/home/vasco/tese/modelo1/image.jpg")
model_path = "/home/vasco/tese/modelo1/models/yolo_vine_v1/weights/model_ncnn_model"

print("image exists:", image_path.exists())
img = cv2.imread(str(image_path))
print (type(img))
print("img is None:", img is None)

if img is None:
    raise FileNotFoundError(f"Could not read image: {image_path}")

model = YOLO(model_path, task="detect")

results = model(
    img,
    conf=0.80,
    iou=0.45,
    imgsz=640,
    verbose=False
)

result = results[0]
print("detections:", len(result.boxes) if result.boxes is not None else 0)

if result.boxes is not None:
    for box in result.boxes[:10]:
        x1, y1, x2, y2 = box.xyxy.tolist()[0]
        conf = float(box.conf.item())
        cls_id = int(box.cls.item())
        print(cls_id, conf, (x1, y1, x2, y2))
