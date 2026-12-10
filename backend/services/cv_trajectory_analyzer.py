"""
Shared Computer Vision Trajectory & Kinematics Extraction Engine.
Reuses the existing YOLOv8 vehicle detection model and ByteTrack / IoU tracking
to produce per-object trajectories, velocities, optical-flow cues, and evidence snapshots.
"""

from __future__ import annotations

import gc
import math
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from db import EVIDENCE_DIR
from nexus_ai_pipeline import MODEL_PATH, parse_float_env, parse_positive_int_env

ROAD_OBJECT_CLASSES = {
    "bicycle",
    "bus",
    "car",
    "motorcycle",
    "truck",
    "person",
    "pedestrian",
    "ambulance",
    "fire_truck",
    "fire engine",
    "emergency",
    "van",
}


def is_git_lfs_pointer(file_path: Path) -> bool:
    """Detect whether a model/video file is an unfetched Git LFS pointer."""
    if not file_path.exists() or not file_path.is_file():
        return False
    if file_path.stat().st_size > 1024:
        return False
    try:
        head = file_path.read_text(encoding="utf-8", errors="ignore")
        return head.startswith("version https://git-lfs.github.com/spec/v1")
    except OSError:
        return False


def check_yolo_model_status() -> dict[str, Any]:
    """Inspect existing YOLO weights without loading unnecessary memory."""
    exists = MODEL_PATH.exists()
    lfs_pointer = is_git_lfs_pointer(MODEL_PATH) if exists else False
    size_bytes = MODEL_PATH.stat().st_size if exists else 0
    return {
        "model_path": str(MODEL_PATH),
        "exists": exists,
        "is_lfs_pointer": lfs_pointer,
        "size_bytes": size_bytes,
        "ready": exists and not lfs_pointer and size_bytes > 1024,
        "note": (
            "Model file is an unfetched Git LFS pointer. Run `git lfs pull` to download binary weights."
            if lfs_pointer
            else ("Trained YOLOv8 weights available." if exists else "Model weights file missing.")
        ),
    }


@dataclass
class TrackObservation:
    """Single tracked detection at one sampled frame."""

    frame_idx: int
    time_sec: float
    track_id: int
    label: str
    conf: float
    x1: float
    y1: float
    x2: float
    y2: float
    cx: float
    cy: float
    width: float
    height: float
    aspect_ratio: float
    vx_px_s: float = 0.0
    vy_px_s: float = 0.0
    speed_px_s: float = 0.0
    heading_deg: float | None = None
    accel_px_s2: float = 0.0
    heading_change_deg: float = 0.0


@dataclass
class ExtractedTrajectories:
    """Structured output of CV trajectory extraction on a video or frame stream."""

    video_name: str
    width: int
    height: int
    fps: float
    frames_processed: int
    processing_seconds: float
    effective_fps: float
    tracks: dict[int, list[TrackObservation]] = field(default_factory=dict)
    frames_by_idx: dict[int, list[TrackObservation]] = field(default_factory=dict)
    optical_flow_spikes: list[dict[str, Any]] = field(default_factory=list)
    saved_frames: dict[int, np.ndarray] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def compute_heading_deg(dx: float, dy: float) -> float | None:
    """Compute compass-style image heading in degrees [0, 360): 0=Up/North, 90=Right/East."""
    if math.hypot(dx, dy) < 1e-3:
        return None
    angle = math.degrees(math.atan2(dx, -dy))
    return (angle + 360.0) % 360.0


def smallest_angle_diff(deg_a: float, deg_b: float) -> float:
    """Return smallest unsigned angular difference [0, 180] between two bearings."""
    diff = abs((deg_a - deg_b + 180.0) % 360.0 - 180.0)
    return float(diff)


def enrich_track_kinematics(tracks: dict[int, list[TrackObservation]]) -> None:
    """Compute velocity, speed, heading, acceleration, and turn rate per track."""
    for obs_list in tracks.values():
        obs_list.sort(key=lambda o: o.frame_idx)
        prev_speed = 0.0
        prev_heading: float | None = None
        for idx, obs in enumerate(obs_list):
            if idx == 0:
                continue
            prev = obs_list[idx - 1]
            dt = max(1e-3, obs.time_sec - prev.time_sec)
            dx = obs.cx - prev.cx
            dy = obs.cy - prev.cy
            obs.vx_px_s = dx / dt
            obs.vy_px_s = dy / dt
            obs.speed_px_s = math.hypot(obs.vx_px_s, obs.vy_px_s)
            obs.accel_px_s2 = (obs.speed_px_s - prev_speed) / dt
            heading = compute_heading_deg(dx, dy) if math.hypot(dx, dy) >= 2.0 else prev_heading
            obs.heading_deg = heading
            if heading is not None and prev_heading is not None:
                obs.heading_change_deg = smallest_angle_diff(heading, prev_heading)
            prev_speed = obs.speed_px_s
            if heading is not None:
                prev_heading = heading


def build_trajectories_from_observations(
    observations: list[dict[str, Any]],
    video_name: str = "telemetry_stream",
    width: int = 1280,
    height: int = 720,
    fps: float = 24.0,
) -> ExtractedTrajectories:
    """Convert raw structured track observation dicts into enriched trajectories."""
    started = time.perf_counter()
    tracks: dict[int, list[TrackObservation]] = {}
    frames_by_idx: dict[int, list[TrackObservation]] = {}

    for item in observations:
        frame_idx = int(item["frame_idx"])
        time_sec = float(item.get("time_sec", (frame_idx - 1) / max(1.0, fps)))
        track_id = int(item["track_id"])
        x1 = float(item["x1"])
        y1 = float(item["y1"])
        x2 = float(item["x2"])
        y2 = float(item["y2"])
        w = max(1.0, x2 - x1)
        h = max(1.0, y2 - y1)
        obs = TrackObservation(
            frame_idx=frame_idx,
            time_sec=time_sec,
            track_id=track_id,
            label=str(item.get("label", "car")).strip().lower(),
            conf=float(item.get("conf", 0.85)),
            x1=x1,
            y1=y1,
            x2=x2,
            y2=y2,
            cx=(x1 + x2) / 2.0,
            cy=(y1 + y2) / 2.0,
            width=w,
            height=h,
            aspect_ratio=w / h,
        )
        tracks.setdefault(track_id, []).append(obs)
        frames_by_idx.setdefault(frame_idx, []).append(obs)

    enrich_track_kinematics(tracks)
    elapsed = max(1e-4, time.perf_counter() - started)
    frames_count = len(frames_by_idx)
    return ExtractedTrajectories(
        video_name=video_name,
        width=width,
        height=height,
        fps=fps,
        frames_processed=frames_count,
        processing_seconds=round(elapsed, 4),
        effective_fps=round(frames_count / elapsed, 2) if frames_count else 0.0,
        tracks=tracks,
        frames_by_idx=frames_by_idx,
    )


def save_evidence_snapshot(
    frame: np.ndarray | None,
    prefix: str,
    event_uid: str,
    highlights: list[tuple[float, float, float, float, str]] | None = None,
) -> str | None:
    """Save an annotated JPEG snapshot under backend/evidence and return filename."""
    if frame is None:
        return None
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    canvas = frame.copy()
    if highlights:
        for x1, y1, x2, y2, label in highlights:
            pt1 = (max(0, int(x1)), max(0, int(y1)))
            pt2 = (min(canvas.shape[1] - 1, int(x2)), min(canvas.shape[0] - 1, int(y2)))
            cv2.rectangle(canvas, pt1, pt2, (40, 80, 245), 2)
            cv2.putText(
                canvas,
                label[:48],
                (pt1[0], max(18, pt1[1] - 6)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.55,
                (40, 220, 255),
                2,
                cv2.LINE_AA,
            )
    filename = f"{prefix}_{event_uid}.jpg"
    out_path = EVIDENCE_DIR / filename
    ok = cv2.imwrite(str(out_path), canvas, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
    return f"/api/intelligence/evidence/{filename}" if ok else None


def extract_video_trajectories(
    video_path: Path,
    model: Any,
    video_name: str | None = None,
    max_sampled_frames: int | None = None,
    keep_key_frames: bool = True,
) -> ExtractedTrajectories:
    """
    Run existing YOLO model + ByteTrack tracking on sampled video frames
    with CPU-friendly memory bounds and optional Farneback optical flow cues.
    """
    started = time.perf_counter()
    status = check_yolo_model_status()
    if not status["ready"] and model is None:
        raise FileNotFoundError(status["note"])

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise RuntimeError(f"Could not open video file: {video_path}")

    if max_sampled_frames is None:
        max_sampled_frames = parse_positive_int_env("YOLO_MAX_SAMPLED_FRAMES", 40, minimum=1)
    infer_size = parse_positive_int_env("YOLO_UPLOAD_IMGSZ", 640, minimum=320)
    conf_thresh = parse_float_env("YOLO_UPLOAD_CONF", 0.18, minimum=0.05, maximum=0.95)
    iou_thresh = parse_float_env("YOLO_UPLOAD_IOU", 0.45, minimum=0.10, maximum=0.95)

    tracks: dict[int, list[TrackObservation]] = {}
    frames_by_idx: dict[int, list[TrackObservation]] = {}
    saved_frames: dict[int, np.ndarray] = {}
    optical_flow_spikes: list[dict[str, Any]] = []
    warnings: list[str] = []

    try:
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        src_fps = float(cap.get(cv2.CAP_PROP_FPS) or 24.0)
        if src_fps <= 0 or src_fps > 120:
            src_fps = 24.0
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) or 0
        if width <= 0 or height <= 0:
            raise RuntimeError("Invalid video frame dimensions.")

        stride = max(1, total_frames // max_sampled_frames) if total_frames > max_sampled_frames else 1
        proc_w, proc_h = width, height
        if proc_w > infer_size:
            scale = float(infer_size) / proc_w
            proc_w = infer_size
            proc_h = max(2, int(round(height * scale)))
        proc_w -= proc_w % 2
        proc_h -= proc_h % 2

        # Reset tracker predictor cleanly so IDs start fresh per video
        if hasattr(model, "predictor"):
            model.predictor = None

        prev_gray: np.ndarray | None = None
        frame_idx = 0
        frames_processed = 0
        fallback_track_id = 9000

        while frames_processed < max_sampled_frames:
            if frame_idx % stride != 0:
                if not cap.grab():
                    break
                frame_idx += 1
                continue

            ok, frame = cap.read()
            if not ok:
                break

            if (proc_w, proc_h) != (width, height):
                frame = cv2.resize(frame, (proc_w, proc_h), interpolation=cv2.INTER_LINEAR)

            frame_idx += 1
            frames_processed += 1
            time_sec = (frame_idx - 1) / src_fps

            # Lightweight optical flow magnitude check on 160px thumbnail
            small_gray = cv2.cvtColor(cv2.resize(frame, (160, 90)), cv2.COLOR_BGR2GRAY)
            if prev_gray is not None:
                flow = cv2.calcOpticalFlowFarneback(
                    prev_gray, small_gray, None, 0.5, 2, 11, 2, 5, 1.1, 0
                )
                mag = np.hypot(flow[..., 0], flow[..., 1])
                mean_mag = float(np.mean(mag))
                p95_mag = float(np.percentile(mag, 95))
                if p95_mag > 6.5 and mean_mag > 1.0:
                    optical_flow_spikes.append(
                        {
                            "frame_idx": frame_idx,
                            "time_sec": round(time_sec, 2),
                            "mean_flow": round(mean_mag, 3),
                            "p95_flow": round(p95_mag, 3),
                        }
                    )
            prev_gray = small_gray

            # Use tuned ByteTrack config via model.track when available
            from services.tracking_engine import BYTETRACK_CONFIG_PATH

            tracker_cfg = str(BYTETRACK_CONFIG_PATH) if BYTETRACK_CONFIG_PATH.exists() else "bytetrack.yaml"
            try:
                results = model.track(
                    frame,
                    persist=True,
                    tracker=tracker_cfg,
                    imgsz=infer_size,
                    conf=conf_thresh,
                    iou=iou_thresh,
                    max_det=150,
                    verbose=False,
                )
            except Exception as exc:
                if not warnings:
                    warnings.append(f"ByteTrack fallback to predict ({exc})")
                results = model.predict(
                    frame,
                    imgsz=infer_size,
                    conf=conf_thresh,
                    iou=iou_thresh,
                    max_det=150,
                    verbose=False,
                )

            frame_obs: list[TrackObservation] = []
            for res in results:
                if res.boxes is None:
                    continue
                boxes = res.boxes
                ids = boxes.id.int().cpu().tolist() if getattr(boxes, "id", None) is not None else None
                for idx_b, box in enumerate(boxes):
                    cls_id = int(box.cls[0])
                    names = model.names
                    raw_name = names.get(cls_id) if isinstance(names, dict) else (names[cls_id] if 0 <= cls_id < len(names) else None)
                    if not raw_name:
                        continue
                    label = str(raw_name).strip().lower()
                    if label not in ROAD_OBJECT_CLASSES:
                        continue
                    x1, y1, x2, y2 = map(float, box.xyxy[0].tolist())
                    conf_val = float(box.conf[0])
                    if ids is not None and idx_b < len(ids):
                        tid = int(ids[idx_b])
                    else:
                        fallback_track_id += 1
                        tid = fallback_track_id
                    w = max(1.0, x2 - x1)
                    h = max(1.0, y2 - y1)
                    obs = TrackObservation(
                        frame_idx=frame_idx,
                        time_sec=round(time_sec, 3),
                        track_id=tid,
                        label=label,
                        conf=conf_val,
                        x1=x1,
                        y1=y1,
                        x2=x2,
                        y2=y2,
                        cx=(x1 + x2) / 2.0,
                        cy=(y1 + y2) / 2.0,
                        width=w,
                        height=h,
                        aspect_ratio=w / h,
                    )
                    tracks.setdefault(tid, []).append(obs)
                    frame_obs.append(obs)

            frames_by_idx[frame_idx] = frame_obs
            if keep_key_frames and len(saved_frames) < 20:
                saved_frames[frame_idx] = frame
            del results
    finally:
        cap.release()
        gc.collect()

    enrich_track_kinematics(tracks)
    elapsed = max(1e-4, time.perf_counter() - started)
    return ExtractedTrajectories(
        video_name=video_name or video_path.name,
        width=proc_w,
        height=proc_h,
        fps=src_fps,
        frames_processed=frames_processed,
        processing_seconds=round(elapsed, 4),
        effective_fps=round(frames_processed / elapsed, 2) if frames_processed else 0.0,
        tracks=tracks,
        frames_by_idx=frames_by_idx,
        optical_flow_spikes=optical_flow_spikes,
        saved_frames=saved_frames,
        warnings=warnings,
    )
