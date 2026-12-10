
"""
NEXUS AI - Integrated vehicle detection + road-wise signal timing simulation.
This is a separate runner; it does not modify vehicle_detection.py.
"""

import gc
import json
import os
import time
from urllib.request import Request, urlopen
from urllib.error import URLError, HTTPError
from pathlib import Path
from math import floor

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
    "bicycle",
    "bus",
    "car",
    "motorcycle",
    "truck"
}


# Provisional road zones (normalized coordinates).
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


# Signal simulation settings.
# These timings are simulated, not field-ready traffic control.
CYCLE_SECONDS = 90
CLEARANCE_SECONDS = 15
MIN_GREEN_SECONDS = 10
MAX_GREEN_SECONDS = 60


def density_label(avg_count):
    if avg_count <= 5:
        return "LOW"
    if avg_count <= 15:
        return "MODERATE"
    return "HIGH"


def suggest_green_times(demand):
    roads = list(demand)
    green_budget = CYCLE_SECONDS - CLEARANCE_SECONDS

    if not roads or green_budget < len(roads) * MIN_GREEN_SECONDS:
        raise ValueError("Invalid roads or cycle settings.")

    greens = {
        road: MIN_GREEN_SECONDS
        for road in roads
    }

    remaining = green_budget - sum(greens.values())

    total = sum(max(0.0, value) for value in demand.values())

    if total == 0:
        weights = {
            road: 1 / len(roads)
            for road in roads
        }
    else:
        weights = {
            road: max(0.0, demand[road]) / total
            for road in roads
        }

    raw = {
        road: remaining * weights[road]
        for road in roads
    }

    whole = {
        road: floor(raw[road])
        for road in roads
    }

    for road in roads:
        greens[road] += whole[road]

    leftover = green_budget - sum(greens.values())

    for road in sorted(
        roads,
        key=lambda road: raw[road] - whole[road],
        reverse=True
    )[:leftover]:
        greens[road] += 1

    for road in roads:
        greens[road] = min(
            greens[road],
            MAX_GREEN_SECONDS
        )

    remaining = green_budget - sum(greens.values())

    while remaining > 0:
        eligible = [
            road for road in roads
            if greens[road] < MAX_GREEN_SECONDS
        ]

        if not eligible:
            break

        chosen = max(
            eligible,
            key=lambda road: demand[road]
        )

        greens[chosen] += 1
        remaining -= 1

    return greens


def upload_analysis(payload):
    url = "http://127.0.0.1:8000/api/vehicle-analysis"

    request = Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json"
        },
        method="POST"
    )

    try:
        with urlopen(request, timeout=15) as response:
            result = json.loads(
                response.read().decode("utf-8")
            )

            print("\nDashboard upload successful!")
            print("Backend response:", result)

    except HTTPError as error:
        print(f"\nUpload failed: HTTP {error.code}")
        print(
            error.read().decode(
                "utf-8",
                errors="replace"
            )
        )

    except URLError as error:
        print("\nCannot connect to backend.")
        print("Make sure FastAPI is running on port 8000.")
        print(error)


UPLOAD_CONFIDENCE = 0.18
UPLOAD_IOU = 0.45

# BGR box colors per vehicle class for clear visual distinction on annotated video.
CLASS_BOX_COLORS = {
    "car": (246, 120, 54),         # blue-indigo
    "motorcycle": (80, 180, 255),  # amber-orange
    "bus": (232, 197, 54),         # cyan
    "truck": (255, 140, 155),      # purple-pink
    "bicycle": (160, 214, 57),     # green
}


def parse_positive_int_env(name: str, default: int, minimum: int = 1) -> int:
    """Parse an integer environment override with a safe minimum fallback."""
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return max(minimum, int(raw))
    except ValueError:
        return default


def parse_float_env(name: str, default: float, minimum: float = 0.01, maximum: float = 1.0) -> float:
    """Parse a bounded float environment override with a safe fallback."""
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
        return max(minimum, min(maximum, value))
    except ValueError:
        return default


def _box_iou(box_a: tuple[int, int, int, int], box_b: tuple[int, int, int, int]) -> float:
    """Compute intersection-over-union between two xyxy bounding boxes."""
    x1 = max(box_a[0], box_b[0])
    y1 = max(box_a[1], box_b[1])
    x2 = min(box_a[2], box_b[2])
    y2 = min(box_a[3], box_b[3])
    inter_w = max(0, x2 - x1)
    inter_h = max(0, y2 - y1)
    inter = inter_w * inter_h
    if inter <= 0:
        return 0.0
    area_a = max(0, box_a[2] - box_a[0]) * max(0, box_a[3] - box_a[1])
    area_b = max(0, box_b[2] - box_b[0]) * max(0, box_b[3] - box_b[1])
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


class _LightweightIoUTracker:
    """Assign persistent track IDs across sampled frames without dropping detections."""

    def __init__(self, iou_threshold: float = 0.15, max_age: int = 3) -> None:
        self.iou_threshold = iou_threshold
        self.max_age = max_age
        self._next_id = 1
        self._tracks: dict[int, dict] = {}

    def assign(self, detections: list[tuple[int, int, int, int, float, str]]) -> list[int]:
        """Match current frame detections to recent tracks and create IDs for unmatched boxes."""
        if not detections:
            for tid in list(self._tracks):
                self._tracks[tid]["age"] += 1
                if self._tracks[tid]["age"] > self.max_age:
                    del self._tracks[tid]
            return []

        candidates: list[tuple[float, int, int]] = []
        for det_idx, (x1, y1, x2, y2, _conf, label) in enumerate(detections):
            det_box = (x1, y1, x2, y2)
            for tid, state in self._tracks.items():
                iou = _box_iou(det_box, state["box"])
                if iou >= self.iou_threshold:
                    # Prefer matching identical vehicle class on tie-breaks.
                    score = iou + (0.05 if state["label"] == label else 0.0)
                    candidates.append((score, det_idx, tid))

        candidates.sort(key=lambda item: item[0], reverse=True)
        assigned: dict[int, int] = {}
        used_tracks: set[int] = set()

        for _score, det_idx, tid in candidates:
            if det_idx in assigned or tid in used_tracks:
                continue
            assigned[det_idx] = tid
            used_tracks.add(tid)

        for tid in list(self._tracks):
            if tid not in used_tracks:
                self._tracks[tid]["age"] += 1
                if self._tracks[tid]["age"] > self.max_age:
                    del self._tracks[tid]

        track_ids: list[int] = []
        for det_idx, (x1, y1, x2, y2, _conf, label) in enumerate(detections):
            tid = assigned.get(det_idx)
            if tid is None:
                tid = self._next_id
                self._next_id += 1
            self._tracks[tid] = {"box": (x1, y1, x2, y2), "label": label, "age": 0}
            track_ids.append(tid)

        return track_ids


def analyze_video_file(
    video_path: Path,
    video_name: str | None = None,
    model: YOLO | None = None,
    source: str = "uploaded_video",
    max_sampled_frames: int = 60,
    annotated_output_path: Path | None = None,
    prefer_bytetrack: bool = True,
) -> dict:
    """Run headless YOLO detection + tuned ByteTrack (with IoU fallback) and optionally write annotated WebM."""
    started_at = time.perf_counter()
    if not MODEL_PATH.exists():
        raise FileNotFoundError(f"Model missing: {MODEL_PATH}")

    target_path = Path(video_path)
    if not target_path.exists():
        raise FileNotFoundError(f"Video missing: {target_path}")

    yolo_model = model if model is not None else YOLO(str(MODEL_PATH))

    cap = cv2.VideoCapture(str(target_path))
    if not cap.isOpened():
        raise RuntimeError(f"Could not open video: {target_path}")

    writer = None
    try:
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        src_fps = float(cap.get(cv2.CAP_PROP_FPS) or 24.0)
        if src_fps <= 0 or src_fps > 120:
            src_fps = 24.0
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) or 0

        if width <= 0 or height <= 0:
            raise RuntimeError("Video has invalid frame dimensions.")

        sampled_frame_limit = max(1, int(max_sampled_frames))
        stride = (
            max(1, total_frames // sampled_frame_limit)
            if total_frames > sampled_frame_limit
            else 1
        )
        effective_fps = max(1.0, src_fps / stride)
        infer_size = parse_positive_int_env(
            "YOLO_UPLOAD_IMGSZ",
            min(IMAGE_SIZE, 1280),
            minimum=320,
        )
        upload_conf = parse_float_env("YOLO_UPLOAD_CONF", UPLOAD_CONFIDENCE, minimum=0.05, maximum=0.95)
        upload_iou = parse_float_env("YOLO_UPLOAD_IOU", UPLOAD_IOU, minimum=0.10, maximum=0.95)
        # Feed low-conf detections (>=0.12) to ByteTrack Stage-2 when ByteTrack is active;
        # new_track_thresh=0.25 in bytetrack_nexus.yaml still prevents noisy new tracks.
        det_conf = min(upload_conf, 0.12) if prefer_bytetrack else upload_conf

        max_out_width = parse_positive_int_env(
            "UPLOAD_ANNOTATED_MAX_WIDTH",
            960,
            minimum=160,
        )
        out_w, out_h = width, height
        if out_w > max_out_width:
            scale = float(max_out_width) / out_w
            out_w = max_out_width
            out_h = max(2, int(round(height * scale)))
        out_w -= out_w % 2
        out_h -= out_h % 2

        proc_max_w = max(infer_size, out_w)
        proc_w, proc_h = width, height
        if proc_w > proc_max_w:
            proc_scale = float(proc_max_w) / proc_w
            proc_w = proc_max_w
            proc_h = max(2, int(round(height * proc_scale)))
        proc_w -= proc_w % 2
        proc_h -= proc_h % 2

        if annotated_output_path is not None:
            annotated_output_path = Path(annotated_output_path)
            annotated_output_path.parent.mkdir(parents=True, exist_ok=True)
            out_fps = max(1.0, min(30.0, effective_fps))
            writer = cv2.VideoWriter(
                str(annotated_output_path),
                cv2.VideoWriter_fourcc(*"VP80"),
                out_fps,
                (out_w, out_h),
            )
            if not writer.isOpened():
                writer.release()
                writer = None

        from services.tracking_engine import MultiObjectVehicleTracker

        tracker = MultiObjectVehicleTracker(
            effective_fps=effective_fps,
            prefer_bytetrack=prefer_bytetrack,
        )
        frame_timeline: list[dict] = []
        density_timeline: list[dict] = []
        peak_interval: dict | None = None
        max_in_frame = 0
        frames_processed = 0
        frame_idx = 0

        while True:
            if frames_processed >= sampled_frame_limit:
                break

            if frame_idx % stride != 0:
                if not cap.grab():
                    break
                frame_idx += 1
                continue

            ok, frame = cap.read()
            if not ok:
                break

            if (proc_w, proc_h) != (width, height):
                # Downscale oversized (e.g. 4K) frames before YOLO/copy to keep RSS below 512 MB.
                frame = cv2.resize(frame, (proc_w, proc_h), interpolation=cv2.INTER_LINEAR)

            frame_idx += 1
            frames_processed += 1
            time_sec = round((frame_idx - 1) / src_fps, 2)

            results = yolo_model.predict(
                frame,
                imgsz=infer_size,
                conf=det_conf,
                iou=upload_iou,
                max_det=150,
                verbose=False,
            )

            frame_detections_list: list[tuple[int, int, int, int, float, str]] = []
            for result in results:
                if result.boxes is None:
                    continue

                for box in result.boxes:
                    class_id = int(box.cls[0])
                    if isinstance(yolo_model.names, dict):
                        raw_name = yolo_model.names.get(class_id)
                    elif 0 <= class_id < len(yolo_model.names):
                        raw_name = yolo_model.names[class_id]
                    else:
                        raw_name = None

                    if not raw_name:
                        continue

                    label = str(raw_name).strip().lower()
                    if label not in VEHICLE_CLASSES:
                        continue

                    x1, y1, x2, y2 = map(int, box.xyxy[0].tolist())
                    conf_val = float(box.conf[0])
                    frame_detections_list.append((x1, y1, x2, y2, conf_val, label))

            del results
            tracked_items = tracker.update(frame_detections_list, frame=frame, time_sec=time_sec)
            frame_detections = len(tracked_items)

            if writer is not None:
                # Downscale before copying/drawing so full-resolution buffers are never duplicated.
                annotated = (
                    cv2.resize(frame, (out_w, out_h), interpolation=cv2.INTER_AREA)
                    if (out_w, out_h) != (proc_w, proc_h)
                    else frame.copy()
                )
            else:
                annotated = None
            del frame

            scale_x = out_w / proc_w
            scale_y = out_h / proc_h
            box_thickness = max(2, out_w // 480)
            label_thickness = 1 if out_w <= 720 else 2
            font_scale = max(0.45, out_w / 1400.0)

            for x1, y1, x2, y2, conf_val, label, track_id in tracked_items:
                if annotated is not None:
                    dx1 = max(0, min(out_w - 1, int(round(x1 * scale_x))))
                    dy1 = max(0, min(out_h - 1, int(round(y1 * scale_y))))
                    dx2 = max(0, min(out_w - 1, int(round(x2 * scale_x))))
                    dy2 = max(0, min(out_h - 1, int(round(y2 * scale_y))))
                    color = CLASS_BOX_COLORS.get(label, (246, 120, 54))
                    cv2.rectangle(annotated, (dx1, dy1), (dx2, dy2), color, box_thickness)

                    tag = f"#{track_id} {label} {conf_val:.2f}"
                    (tw, th), baseline = cv2.getTextSize(
                        tag, cv2.FONT_HERSHEY_SIMPLEX, font_scale, label_thickness
                    )
                    text_y = max(dy1, th + 8)
                    cv2.rectangle(
                        annotated,
                        (dx1, text_y - th - 6),
                        (min(out_w - 1, dx1 + tw + 8), min(out_h - 1, text_y + baseline - 1)),
                        color,
                        -1,
                    )
                    cv2.putText(
                        annotated,
                        tag,
                        (dx1 + 4, text_y - 3),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        font_scale,
                        (255, 255, 255),
                        label_thickness,
                        cv2.LINE_AA,
                    )

            if annotated is not None and writer is not None:
                cur_summary = tracker.get_summary()
                hud = (
                    f"Frame: {frame_idx} | Tracked: {frame_detections} | "
                    f"Unique ({cur_summary['tracker_used']}): {cur_summary['unique_vehicles']}"
                )
                hud_scale = max(0.50, out_w / 1200.0)
                (hw, hh), _ = cv2.getTextSize(hud, cv2.FONT_HERSHEY_SIMPLEX, hud_scale, label_thickness)
                cv2.rectangle(annotated, (10, 10), (min(out_w - 1, 22 + hw), 24 + hh), (15, 27, 45), -1)
                cv2.putText(
                    annotated,
                    hud,
                    (16, 18 + hh),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    hud_scale,
                    (232, 197, 54),
                    label_thickness,
                    cv2.LINE_AA,
                )
                writer.write(annotated)

            max_in_frame = max(max_in_frame, frame_detections)
            d_label = density_label(frame_detections)
            pt = {
                "frame": frame_idx,
                "time_seconds": time_sec,
                "count": frame_detections,
                "active_tracks": tracker._last_step_active_tracks,
                "new_tracks": tracker._last_step_new_tracks,
            }
            frame_timeline.append(pt)
            density_timeline.append(
                {
                    **pt,
                    "density_level": d_label,
                }
            )
            if peak_interval is None or frame_detections > peak_interval["vehicle_count"]:
                peak_interval = {
                    "frame": frame_idx,
                    "time_seconds": time_sec,
                    "vehicle_count": frame_detections,
                    "density_level": d_label,
                }
            del annotated
    finally:
        cap.release()
        if writer is not None:
            writer.release()
        gc.collect()

    if frames_processed == 0:
        raise RuntimeError("No video frames could be read from the uploaded file.")

    processing_time = max(1e-4, time.perf_counter() - started_at)
    tracking_summary = tracker.get_summary()
    total_detections = tracking_summary["total_tracked_detections"]
    unique_vehicles = tracking_summary["unique_vehicles"]
    class_counts = tracking_summary["class_counts"]
    unique_class_counts = tracking_summary["unique_class_counts"]

    avg_per_frame = total_detections / frames_processed
    estimated_green = min(CYCLE_SECONDS - CLEARANCE_SECONDS, MAX_GREEN_SECONDS)
    video_duration = round((total_frames if total_frames > 0 else frames_processed) / src_fps, 2)
    vehicle_distribution = {
        cls_name: int(unique_class_counts.get(cls_name, 0))
        for cls_name in ("car", "bus", "truck", "motorcycle", "bicycle")
    }

    return {
        "source": source,
        "video_name": video_name or target_path.name,
        "frames_processed": frames_processed,
        "total_video_frames": total_frames if total_frames > 0 else frames_processed,
        "video_duration_seconds": video_duration,
        "frame_stride": stride,
        "confidence_threshold": upload_conf,
        "tracker_used": tracking_summary["tracker_used"],
        "fallback_reason": tracking_summary["fallback_reason"],
        "tracking_summary": tracking_summary,
        "confidence_stats": tracking_summary.get("confidence_stats"),
        "processing_time_sec": round(processing_time, 3),
        "average_fps": round(frames_processed / processing_time, 2),
        "total_raw_detections": tracking_summary["total_raw_detections"],
        "total_detections": total_detections,
        "unique_vehicles": unique_vehicles if unique_vehicles else None,
        "unique_class_counts": unique_class_counts if unique_class_counts else None,
        "vehicle_distribution": vehicle_distribution,
        "raw_class_counts": class_counts,
        "class_counts": class_counts,
        "frame_timeline": frame_timeline,
        "density_timeline": density_timeline,
        "peak_interval": peak_interval,
        "annotated_video_ready": writer is not None,
        "road_segmentation_available": False,
        "scene_mode": "single_road_estimate",
        "cycle_seconds": CYCLE_SECONDS,
        "clearance_seconds": CLEARANCE_SECONDS,
        "roads": [
            {
                "road": "Uploaded video scene (single-road estimate)",
                "average_count": round(avg_per_frame, 2),
                "max_count": max_in_frame,
                "density": density_label(avg_per_frame),
                "green_seconds": estimated_green,
            }
        ],
    }


def run():
    if not MODEL_PATH.exists():
        raise FileNotFoundError(
            f"Model missing: {MODEL_PATH}"
        )

    if not VIDEO_PATH.exists():
        raise FileNotFoundError(
            f"Video missing: {VIDEO_PATH}"
        )

    model = YOLO(str(MODEL_PATH))

    cap = cv2.VideoCapture(str(VIDEO_PATH))

    if not cap.isOpened():
        raise RuntimeError(
            f"Could not open video: {VIDEO_PATH}"
        )

    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

    zones = {
        name: np.array(
            [
                [int(x * width), int(y * height)]
                for x, y in points
            ],
            dtype=np.int32
        )
        for name, points in ZONE_POLYGONS.items()
    }

    sums = {
        name: 0
        for name in zones
    }

    maxima = {
        name: 0
        for name in zones
    }

    frames = 0

    print("NEXUS AI: detection -> road demand -> signal timing")
    print("Press Q in the video window to stop early.")

    while True:
        ok, frame = cap.read()

        if not ok:
            break

        frames += 1

        results = model.predict(
            frame,
            imgsz=IMAGE_SIZE,
            conf=CONFIDENCE,
            iou=0.50,
            verbose=False
        )

        counts = {
            name: 0
            for name in zones
        }

        for result in results:
            if result.boxes is None:
                continue

            for box in result.boxes:
                class_id = int(box.cls[0])
                label = str(model.names[class_id]).lower()

                if label not in VEHICLE_CLASSES:
                    continue

                x1, y1, x2, y2 = map(
                    int,
                    box.xyxy[0].tolist()
                )

                cx = (x1 + x2) // 2
                cy = (y1 + y2) // 2

                for road, polygon in zones.items():
                    inside = cv2.pointPolygonTest(
                        polygon,
                        (float(cx), float(cy)),
                        False
                    )

                    if inside >= 0:
                        counts[road] += 1
                        break

                cv2.rectangle(
                    frame,
                    (x1, y1),
                    (x2, y2),
                    (0, 255, 0),
                    2
                )

                cv2.putText(
                    frame,
                    label,
                    (x1, max(20, y1 - 6)),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.5,
                    (0, 255, 0),
                    2
                )

        for road, polygon in zones.items():
            cv2.polylines(
                frame,
                [polygon],
                True,
                (255, 0, 0),
                3
            )

            sums[road] += counts[road]
            maxima[road] = max(
                maxima[road],
                counts[road]
            )

        y = 45

        for road, count in counts.items():
            cv2.putText(
                frame,
                f"{road}: {count} | {density_label(count)}",
                (20, y),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.7,
                (0, 255, 255),
                2
            )

            y += 40

        display_frame = cv2.resize(
            frame,
            (1280, 720)
        )

        cv2.imshow(
            "NEXUS AI - Integrated pipeline",
            display_frame
        )

        if cv2.waitKey(1) & 0xFF == ord("q"):
            break

    cap.release()
    cv2.destroyAllWindows()

    if frames == 0:
        raise RuntimeError(
            "No video frames were processed."
        )

    averages = {
        road: sums[road] / frames
        for road in zones
    }

    green = suggest_green_times(averages)

    print("\n=== AUTOMATIC ROAD DEMAND ===")
    print(f"Frames processed: {frames}")

    for road in zones:
        print(
            f"{road}: avg {averages[road]:.2f} vehicles/frame; "
            f"max {maxima[road]}; "
            f"density {density_label(averages[road])}"
        )

    print("\n=== SIGNAL TIMING SIMULATION ===")
    print(
        f"Cycle: {CYCLE_SECONDS}s | "
        f"clearance: {CLEARANCE_SECONDS}s"
    )

    for road in zones:
        print(
            f"{road}: suggested green "
            f"{green[road]} seconds"
        )

    print(
        f"Total green: {sum(green.values())} seconds"
    )

    print(
        "Prototype only: validate detections, zone boundaries, "
        "and timing before real-world use."
    )

    # Prepare actual YOLO results for the dashboard.
    payload = {
        "source": "processed_video",
        "video_name": VIDEO_PATH.name,
        "frames_processed": frames,
        "cycle_seconds": CYCLE_SECONDS,
        "clearance_seconds": CLEARANCE_SECONDS,
        "roads": [
            {
                "road": road,
                "average_count": round(
                    averages[road],
                    2
                ),
                "max_count": maxima[road],
                "density": density_label(
                    averages[road]
                ),
                "green_seconds": green[road]
            }
            for road in zones
        ]
    }

    # Upload the completed analysis to FastAPI.
    upload_analysis(payload)


if __name__ == "__main__":
    run()
