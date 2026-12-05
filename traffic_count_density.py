
from pathlib import Path
import csv
import cv2
from ultralytics import YOLO

PROJECT = Path(__file__).resolve().parent

MODEL_PATH = PROJECT / "models" / "vehicle_detection_best.pt"
VIDEO_PATH = (
    PROJECT / "results" / "vehicle_tracking"
    / "19166359-uhd_3840_2160_24fps.avi"
)
OUTPUT_PATH = PROJECT / "results" / "traffic_count_density.csv"

if not MODEL_PATH.exists():
    raise FileNotFoundError(f"Model not found: {MODEL_PATH}")

if not VIDEO_PATH.exists():
    raise FileNotFoundError(f"Video not found: {VIDEO_PATH}")

model = YOLO(str(MODEL_PATH))

cap = cv2.VideoCapture(str(VIDEO_PATH))
fps = cap.get(cv2.CAP_PROP_FPS) or 24
cap.release()

rows = []
frame_number = 0
all_track_ids = set()

print("Starting vehicle counting...")

for result in model.track(
    source=str(VIDEO_PATH),
    tracker="bytetrack.yaml",
    stream=True,
    persist=True,
    conf=0.25,
    imgsz=1280,
    verbose=False
):
    frame_number += 1

    boxes = result.boxes
    vehicle_count = len(boxes) if boxes is not None else 0

    frame_ids = []
    if boxes is not None and boxes.id is not None:
        frame_ids = boxes.id.int().cpu().tolist()
        all_track_ids.update(frame_ids)

    # Demo thresholds; calibrate for the selected road later.
    if vehicle_count <= 5:
        density = "Low"
    elif vehicle_count <= 15:
        density = "Medium"
    else:
        density = "High"

    rows.append({
        "frame": frame_number,
        "time_seconds": round((frame_number - 1) / fps, 2),
        "vehicle_count": vehicle_count,
        "density": density,
        "tracked_ids_in_frame": len(set(frame_ids))
    })

    if frame_number % 50 == 0:
        print(f"Processed {frame_number} frames")

OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)

with open(OUTPUT_PATH, "w", newline="", encoding="utf-8") as file:
    writer = csv.DictWriter(file, fieldnames=rows[0].keys())
    writer.writeheader()
    writer.writerows(rows)

print("\nVEHICLE COUNTING COMPLETED")
print("Frames analyzed:", frame_number)
print("Unique tracked vehicles:", len(all_track_ids))
print("CSV saved:", OUTPUT_PATH)
