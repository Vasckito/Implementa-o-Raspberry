# -*- coding: utf-8 -*-
"""
Created on Sun Mar 23 23:38:05 2025

@author: admin
"""

import cv2
from picamera2 import Picamera2
from ultralytics import YOLO

def main():
    model = YOLO("model.pt")

    picam2 = Picamera2()
    picam2.preview_configuration.main.size = (1280, 720)
    picam2.preview_configuration.main.format = "RGB888"
    picam2.preview_configuration.align()
    picam2.configure("preview")
    picam2.start()

    while True:
        frame = picam2.capture_array()
        results = model(frame, conf=0.50)
        annotated_frame = results[0].plot(labels=False)

        cv2.imshow("Deteccao", annotated_frame)

        if cv2.waitKey(1) & 0xFF == ord("q"):
            break

    cv2.destroyAllWindows()

if __name__ == "__main__":
    main()
