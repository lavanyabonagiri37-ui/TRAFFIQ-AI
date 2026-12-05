from pathlib import Path
import cv2
import numpy as np
from ultralytics import YOLO

BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_DIR = BACKEND_DIR.parent

MODEL_PATH = PROJECT_DIR / "models" / "vehicle_detection_best.pt"
VIDEO_PATH = (
    PROJECT_DIR / "results" / "vehicle_tracking"
    / "19166359-uhd_3840_2160_24fps.avi"
)

CONFIDENCE = 0.15
IMAGE_SIZE = 1920

VEHICLE_CLASSES = {
    "bicycle", "bus", "car", "motorcycle", "truck"
}

# Provisional prototype thresholds: based on detected vehicles per road zone.
# Calibrate these later using manual counts and more videos.
LOW_MAX = 5
MODERATE_MAX = 15

# Road zones estimated from the uploaded junction video.
# Normalized coordinates: x and y range from 0.0 to 1.0.
ZONE_POLYGONS = {
    "Road A - Left approach": [
        (0.00, 0.47), (0.18, 0.51), (0.40, 0.57),
        (0.62, 0.63), (0.76, 0.66), (0.79, 0.71),
        (0.63, 0.69), (0.40, 0.63), (0.18, 0.58),
        (0.00, 0.55),
    ],
    "Road B - Right approach": [
        (0.78, 0.66), (0.84, 0.68), (1.00, 0.73),
        (1.00, 0.84), (0.86, 0.78), (0.76, 0.73),
    ],
    "Road C - North approach": [
        (0.77, 0.00), (0.86, 0.00), (0.84, 0.36),
        (0.83, 0.49), (0.82, 0.58), (0.78, 0.65),
        (0.74, 0.63), (0.77, 0.54), (0.78, 0.40),
    ],
}


def classify_density(vehicle_count):
    if vehicle_count <= LOW_MAX:
        return "LOW"
    if vehicle_count <= MODERATE_MAX:
        return "MODERATE"
    return "HIGH"


def build_zones(width, height):
    return {
        name: np.array(
            [[int(x * width), int(y * height)] for x, y in points],
            dtype=np.int32,
        )
        for name, points in ZONE_POLYGONS.items()
    }


def detect_vehicles(video_path):
    if not MODEL_PATH.exists():
        raise FileNotFoundError(f"YOLO model not found: {MODEL_PATH}")
    if not video_path.exists():
        raise FileNotFoundError(f"Video not found: {video_path}")

    model = YOLO(str(MODEL_PATH))
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise RuntimeError(f"Could not open video: {video_path}")

    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    zones = build_zones(width, height)

    frame_number = 0
    zone_sum = {name: 0 for name in zones}
    zone_max = {name: 0 for name in zones}

    print("NEXUS AI: road-wise vehicle detection + density")
    print(f"Frame size: {width} x {height}")
    print(f"Confidence: {CONFIDENCE} | inference size: {IMAGE_SIZE}")
    print("Density thresholds are provisional. Press Q to stop.")

    while True:
        success, frame = cap.read()
        if not success:
            break
        frame_number += 1

        results = model.predict(
            frame,
            imgsz=IMAGE_SIZE,
            conf=CONFIDENCE,
            iou=0.50,
            verbose=False,
        )

        counts = {name: 0 for name in zones}

        for result in results:
            if result.boxes is None:
                continue

            for box in result.boxes:
                class_id = int(box.cls[0])
                class_name = str(model.names[class_id]).lower()
                if class_name not in VEHICLE_CLASSES:
                    continue

                x1, y1, x2, y2 = map(int, box.xyxy[0].tolist())
                cx = (x1 + x2) // 2
                cy = (y1 + y2) // 2

                # Assign each detected vehicle to the first zone containing its center.
                for zone_name, polygon in zones.items():
                    if cv2.pointPolygonTest(
                        polygon, (float(cx), float(cy)), False
                    ) >= 0:
                        counts[zone_name] += 1
                        break

                confidence = float(box.conf[0])
                cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 255, 0), 2)
                cv2.putText(
                    frame,
                    f"{class_name} {confidence:.2f}",
                    (x1, max(y1 - 8, 20)),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.55,
                    (0, 255, 0),
                    2,
                )

        for name, polygon in zones.items():
            cv2.polylines(frame, [polygon], True, (255, 0, 0), 4)

        y_text = 55
        for name, count in counts.items():
            zone_sum[name] += count
            zone_max[name] = max(zone_max[name], count)
            density = classify_density(count)
            cv2.putText(
                frame,
                f"{name}: {count} vehicles | {density}",
                (25, y_text),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.78,
                (0, 255, 255),
                2,
            )
            y_text += 45

        display = cv2.resize(frame, (1280, 720))
        cv2.imshow("NEXUS AI - Road-wise density", display)
        if cv2.waitKey(1) & 0xFF == ord("q"):
            break

    cap.release()
    cv2.destroyAllWindows()

    print("\n--- NEXUS AI ROAD-WISE DENSITY RESULT ---")
    print(f"Frames processed: {frame_number}")

    for name in zones:
        avg = zone_sum[name] / frame_number if frame_number else 0
        density = classify_density(avg)
        print(f"\n{name}")
        print(f"Average detected vehicles per frame: {avg:.2f}")
        print(f"Maximum detected vehicles in one frame: {zone_max[name]}")
        print(f"Estimated density: {density}")

    print("\nNote: Density thresholds are provisional and require validation.")
    return {
        name: classify_density(zone_sum[name] / frame_number if frame_number else 0)
        for name in zones
    }


if __name__ == "__main__":
    detect_vehicles(VIDEO_PATH)
