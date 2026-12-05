from pathlib import Path
import cv2
from ultralytics import YOLO

# Automatically locate the correct NEXUS_AI project folder
script_folder = Path(__file__).resolve().parent

if (script_folder / "models" / "vehicle_detection_best.pt").exists():
    project = script_folder
elif (script_folder / "NEXUS_AI" / "models" / "vehicle_detection_best.pt").exists():
    project = script_folder / "NEXUS_AI"
else:
    raise FileNotFoundError("NEXUS_AI model folder not found")

model_path = project / "models" / "vehicle_detection_best.pt"

# Locate the original AVI video
video_folder = project / "results" / "vehicle_tracking"
videos = list(video_folder.glob("*.avi"))

if not videos:
    videos = list(project.rglob("*.avi"))

if not videos:
    raise FileNotFoundError(
        f"No AVI input video found inside {project}"
    )

video_path = videos[0]
output_path = project / "results" / "vehicle_detection_clean.mp4"

print("Project:", project)
print("Model:", model_path)
print("Input video:", video_path)

model = YOLO(str(model_path))

cap = cv2.VideoCapture(str(video_path))

if not cap.isOpened():
    raise RuntimeError("Could not open input video")

fps = cap.get(cv2.CAP_PROP_FPS) or 24
width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

writer = cv2.VideoWriter(
    str(output_path),
    cv2.VideoWriter_fourcc(*"mp4v"),
    fps,
    (width, height)
)

frame_count = 0

while True:
    success, frame = cap.read()

    if not success:
        break

    result = model.predict(
        frame,
        imgsz=1280,
        conf=0.35,
        iou=0.45,
        max_det=100,
        verbose=False
    )[0]

    annotated = result.plot(
        labels=True,
        conf=True,
        line_width=2,
        font_size=10
    )

    count = len(result.boxes)

    cv2.putText(
        annotated,
        f"Vehicles detected: {count}",
        (25, 45),
        cv2.FONT_HERSHEY_SIMPLEX,
        1,
        (0, 255, 0),
        2
    )

    writer.write(annotated)
    frame_count += 1

    if frame_count % 50 == 0:
        print(f"Processed {frame_count} frames")

cap.release()
writer.release()

print("\nCLEAN DETECTION COMPLETED")
print("Frames processed:", frame_count)
print("Output saved:", output_path)