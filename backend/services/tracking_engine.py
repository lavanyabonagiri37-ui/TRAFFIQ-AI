"""
TRAFFIQ AI / NEXUS AI - Tuned ByteTrack & Multi-Object Tracking Engine.
Provides:
1. Genuine Ultralytics BYTETracker wrapper with tuned vehicle-confidence config
   (backend/trackers/bytetrack_nexus.yaml) and stride-aware track buffer.
2. Safe fallback to LightweightIoUTracker if ByteTrack initialization/update fails,
   explicitly reporting which tracker produced the result (`bytetrack` vs `iou_fallback`).
3. Confidence-weighted per-track class stabilization and comprehensive tracking metrics
   (fragmentation, lost tracks, average duration, detections per track).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import yaml

BACKEND_DIR = Path(__file__).resolve().parent.parent
BYTETRACK_CONFIG_PATH = BACKEND_DIR / "trackers" / "bytetrack_nexus.yaml"

DEFAULT_BYTETRACK_CFG: dict[str, Any] = {
    "tracker_type": "bytetrack",
    "track_high_thresh": 0.25,
    "track_low_thresh": 0.10,
    "new_track_thresh": 0.25,
    "track_buffer": 30,
    "match_thresh": 0.85,
    "fuse_score": False,
}


def box_iou_xyxy(box_a: tuple[int | float, ...], box_b: tuple[int | float, ...]) -> float:
    """Compute intersection-over-union between two xyxy bounding boxes."""
    x1 = max(box_a[0], box_b[0])
    y1 = max(box_a[1], box_b[1])
    x2 = min(box_a[2], box_b[2])
    y2 = min(box_a[3], box_b[3])
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    if inter <= 0:
        return 0.0
    area_a = max(0.0, box_a[2] - box_a[0]) * max(0.0, box_a[3] - box_a[1])
    area_b = max(0.0, box_b[2] - box_b[0]) * max(0.0, box_b[3] - box_b[1])
    union = area_a + area_b - inter
    return float(inter / union) if union > 0 else 0.0


class _NumpyDetections:
    """Minimal Ultralytics Boxes-compatible container for BYTETracker.update()."""

    def __init__(
        self,
        xyxy: np.ndarray,
        conf: np.ndarray,
        cls: np.ndarray,
    ) -> None:
        self.xyxy = xyxy.astype(np.float32, copy=False)
        self.conf = conf.astype(np.float32, copy=False)
        self.cls = cls.astype(np.float32, copy=False)
        if len(self.xyxy):
            w = np.maximum(1.0, self.xyxy[:, 2] - self.xyxy[:, 0])
            h = np.maximum(1.0, self.xyxy[:, 3] - self.xyxy[:, 1])
            cx = self.xyxy[:, 0] + 0.5 * w
            cy = self.xyxy[:, 1] + 0.5 * h
            self.xywh = np.stack([cx, cy, w, h], axis=1).astype(np.float32)
        else:
            self.xywh = np.zeros((0, 4), dtype=np.float32)

    def __len__(self) -> int:
        return int(len(self.conf))

    def __getitem__(self, mask: Any) -> "_NumpyDetections":
        return _NumpyDetections(
            self.xyxy[mask],
            self.conf[mask],
            self.cls[mask],
        )


class LightweightIoUTracker:
    """Fallback IoU tracker when ByteTrack is unavailable or fails."""

    def __init__(self, iou_threshold: float = 0.15, max_age: int = 3) -> None:
        self.iou_threshold = iou_threshold
        self.max_age = max_age
        self._next_id = 1
        self._tracks: dict[int, dict[str, Any]] = {}
        self.lost_count = 0

    def assign(self, detections: list[tuple[int, int, int, int, float, str]]) -> list[int]:
        if not detections:
            for tid in list(self._tracks):
                self._tracks[tid]["age"] += 1
                if self._tracks[tid]["age"] > self.max_age:
                    del self._tracks[tid]
                    self.lost_count += 1
            return []

        candidates: list[tuple[float, int, int]] = []
        for det_idx, (x1, y1, x2, y2, _conf, label) in enumerate(detections):
            det_box = (x1, y1, x2, y2)
            for tid, state in self._tracks.items():
                iou = box_iou_xyxy(det_box, state["box"])
                if iou >= self.iou_threshold:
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
                    self.lost_count += 1

        track_ids: list[int] = []
        for det_idx, (x1, y1, x2, y2, _conf, label) in enumerate(detections):
            tid = assigned.get(det_idx)
            if tid is None:
                tid = self._next_id
                self._next_id += 1
            self._tracks[tid] = {"box": (x1, y1, x2, y2), "label": label, "age": 0}
            track_ids.append(tid)
        return track_ids


def load_bytetrack_config(
    effective_fps: float = 12.0,
    config_path: Path | None = None,
) -> dict[str, Any]:
    """Load tuned ByteTrack YAML and adapt track_buffer to effective sampled FPS."""
    cfg = dict(DEFAULT_BYTETRACK_CFG)
    target = config_path or BYTETRACK_CONFIG_PATH
    if target.exists():
        loaded = yaml.safe_load(target.read_text(encoding="utf-8")) or {}
        if isinstance(loaded, dict):
            cfg.update(loaded)
    # Keep lost tracks alive ~2.0 seconds of video time across strided/low-FPS clips
    cfg["track_buffer"] = max(8, min(60, int(round(2.0 * max(1.0, effective_fps)))))
    return cfg


class MultiObjectVehicleTracker:
    """
    Unified tracker orchestrating genuine Ultralytics BYTETracker with safe
    IoU fallback, class-vote stabilization, and tracking quality metrics.
    """

    def __init__(
        self,
        effective_fps: float = 12.0,
        prefer_bytetrack: bool = True,
        config_path: Path | None = None,
        label_to_id: dict[str, int] | None = None,
    ) -> None:
        self.effective_fps = effective_fps
        self.prefer_bytetrack = prefer_bytetrack
        self.config = load_bytetrack_config(effective_fps=effective_fps, config_path=config_path)
        self.label_to_id = label_to_id or {
            "bicycle": 0,
            "bus": 1,
            "car": 2,
            "motorcycle": 3,
            "truck": 4,
        }
        self.id_to_label = {v: k for k, v in self.label_to_id.items()}

        self.tracker_used = "iou_fallback"
        self.fallback_reason: str | None = None
        self._bytetrack = None
        self._iou_fallback = LightweightIoUTracker(iou_threshold=0.15, max_age=3)

        if prefer_bytetrack:
            try:
                from ultralytics.trackers.byte_tracker import BYTETracker
                from ultralytics.utils import IterableSimpleNamespace

                args = IterableSimpleNamespace(**self.config)
                self._bytetrack = BYTETracker(args)
                self.tracker_used = "bytetrack"
            except Exception as exc:
                self.tracker_used = "iou_fallback"
                self.fallback_reason = f"ByteTrack init failed: {type(exc).__name__}: {exc}"
        else:
            self.tracker_used = "iou_legacy"

        # Metrics & class-vote history
        self._processed_step = 0
        self._total_raw_detections = 0
        self._total_tracked_detections = 0
        self._raw_class_counts: dict[str, int] = {}
        self._confidences: list[float] = []
        self._seen_track_ids: set[int] = set()
        self._last_step_new_tracks = 0
        self._last_step_active_tracks = 0
        self._track_class_votes: dict[int, dict[str, float]] = {}
        self._track_steps: dict[int, list[int]] = {}
        self._track_times: dict[int, list[float]] = {}

    def update(
        self,
        detections: list[tuple[int, int, int, int, float, str]],
        frame: np.ndarray | None = None,
        time_sec: float = 0.0,
    ) -> list[tuple[int, int, int, int, float, str, int]]:
        """
        Update active tracks for the current processed frame.
        Returns tracked tuples: (x1, y1, x2, y2, conf, stabilized_label, track_id).
        """
        self._processed_step += 1
        self._total_raw_detections += len(detections)
        self._last_step_new_tracks = 0
        self._last_step_active_tracks = 0

        if self._bytetrack is not None and self.tracker_used == "bytetrack":
            try:
                if not detections:
                    empty = _NumpyDetections(
                        np.zeros((0, 4), dtype=np.float32),
                        np.zeros((0,), dtype=np.float32),
                        np.zeros((0,), dtype=np.float32),
                    )
                    self._bytetrack.update(empty, frame)
                    return []

                xyxy = np.array([[d[0], d[1], d[2], d[3]] for d in detections], dtype=np.float32)
                conf = np.array([d[4] for d in detections], dtype=np.float32)
                cls_ids = np.array([self.label_to_id.get(d[5], 2) for d in detections], dtype=np.float32)
                det_wrap = _NumpyDetections(xyxy=xyxy, conf=conf, cls=cls_ids)
                tracked_arr = self._bytetrack.update(det_wrap, frame)

                output: list[tuple[int, int, int, int, float, str, int]] = []
                if tracked_arr is not None and len(tracked_arr):
                    for row in tracked_arr:
                        # Row: [x1, y1, x2, y2, track_id, score, cls, idx]
                        x1, y1, x2, y2 = int(round(row[0])), int(round(row[1])), int(round(row[2])), int(round(row[3]))
                        tid = int(row[4])
                        score = float(row[5])
                        det_idx = int(row[7]) if len(row) > 7 else -1
                        raw_label = (
                            detections[det_idx][5]
                            if 0 <= det_idx < len(detections)
                            else self.id_to_label.get(int(row[6]), "car")
                        )
                        stable_label = self._record_track_observation(tid, raw_label, score, time_sec)
                        output.append((x1, y1, x2, y2, score, stable_label, tid))
                return output
            except Exception as exc:
                # Safe fallback mid-stream without crashing pipeline
                self.tracker_used = "iou_fallback"
                self.fallback_reason = f"ByteTrack runtime fallback: {type(exc).__name__}: {exc}"
                self._bytetrack = None

        # Fallback / Legacy IoU path
        track_ids = self._iou_fallback.assign(detections)
        output = []
        for (x1, y1, x2, y2, conf_val, raw_label), tid in zip(detections, track_ids):
            stable_label = self._record_track_observation(tid, raw_label, conf_val, time_sec)
            output.append((x1, y1, x2, y2, conf_val, stable_label, tid))
        return output

    def _record_track_observation(
        self,
        tid: int,
        raw_label: str,
        conf_val: float,
        time_sec: float,
    ) -> str:
        self._total_tracked_detections += 1
        self._last_step_active_tracks += 1
        if tid not in self._seen_track_ids:
            self._seen_track_ids.add(tid)
            self._last_step_new_tracks += 1
        self._confidences.append(float(conf_val))
        votes = self._track_class_votes.setdefault(tid, {})
        votes[raw_label] = votes.get(raw_label, 0.0) + max(0.05, float(conf_val))
        stable_label = max(votes.items(), key=lambda kv: kv[1])[0]

        self._raw_class_counts[stable_label] = self._raw_class_counts.get(stable_label, 0) + 1
        self._track_steps.setdefault(tid, []).append(self._processed_step)
        self._track_times.setdefault(tid, []).append(float(time_sec))
        return stable_label

    def get_summary(self) -> dict[str, Any]:
        """Compute exact tracking quality metrics from observed tracks."""
        unique_ids = len(self._track_steps)
        unique_class_counts: dict[str, int] = {}
        fragmented_tracks = 0
        durations: list[float] = []
        det_counts: list[int] = []

        for tid, steps in self._track_steps.items():
            votes = self._track_class_votes.get(tid, {})
            if votes:
                lbl = max(votes.items(), key=lambda kv: kv[1])[0]
                unique_class_counts[lbl] = unique_class_counts.get(lbl, 0) + 1

            det_counts.append(len(steps))
            has_gap = any((steps[i] - steps[i - 1]) > 1 for i in range(1, len(steps)))
            if has_gap:
                fragmented_tracks += 1

            times = self._track_times.get(tid, [])
            if len(times) >= 2:
                durations.append(max(0.0, times[-1] - times[0]))
            else:
                durations.append(0.0)

        lost_tracks = 0
        if self._bytetrack is not None:
            lost_tracks = len(getattr(self._bytetrack, "lost_stracks", [])) + len(
                getattr(self._bytetrack, "removed_stracks", [])
            )
        else:
            lost_tracks = self._iou_fallback.lost_count

        avg_duration = round(sum(durations) / len(durations), 2) if durations else 0.0
        avg_dets = round(sum(det_counts) / len(det_counts), 2) if det_counts else 0.0

        conf_stats = None
        if self._confidences:
            arr = np.array(self._confidences, dtype=np.float32)
            conf_stats = {
                "min": round(float(np.min(arr)), 3),
                "max": round(float(np.max(arr)), 3),
                "mean": round(float(np.mean(arr)), 3),
                "median": round(float(np.median(arr)), 3),
            }

        return {
            "tracker_used": self.tracker_used,
            "fallback_reason": self.fallback_reason,
            "bytetrack_config": self.config if self.tracker_used == "bytetrack" else None,
            "total_raw_detections": self._total_raw_detections,
            "total_tracked_detections": self._total_tracked_detections,
            "unique_vehicles": unique_ids,
            "unique_class_counts": unique_class_counts,
            "class_counts": dict(self._raw_class_counts),
            "confidence_stats": conf_stats,
            "track_fragmentation": fragmented_tracks,
            "lost_tracks": lost_tracks,
            "average_track_duration_sec": avg_duration,
            "average_detections_per_track": avg_dets,
            "class_consistency_mode": "confidence_weighted_majority_vote",
            "mot_metrics_status": "not evaluated (no ground-truth MOT annotations available)",
        }
