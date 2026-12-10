"""
TRAFFIQ AI / NEXUS AI - ML Model Inspection, Dataset Pipeline, Training & Evaluation.
1. Inspects the existing YOLOv8 model (models/vehicle_detection_best.pt).
2. Documents missing temporal/safety capabilities and why temporal kinematics +
   rule/ML classification layers are required.
3. Provides dataset preparation, training, validation, and model version registry
   for the Temporal Risk Classifier prototype, and benchmarks Modules 1-4 on
   deterministic validation scenarios (explicitly marking real-world CCTV evaluation
   as 'not yet evaluated' when real labeled accident datasets are unavailable).
"""

from __future__ import annotations

import json
import pickle
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import confusion_matrix, f1_score, precision_score, recall_score

from services.accident_intelligence import detect_incidents_from_trajectories
from services.cv_trajectory_analyzer import (
    build_trajectories_from_observations,
    check_yolo_model_status,
)
from services.near_miss_engine import analyze_near_misses
from services.wrong_way_detection import detect_wrong_way_and_dangerous_movements

BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_DIR = BACKEND_DIR.parent
MODELS_DIR = PROJECT_DIR / "models"
REGISTRY_PATH = MODELS_DIR / "model_registry.json"
TEMPORAL_MODEL_PATH = MODELS_DIR / "temporal_risk_prototype.pkl"


def inspect_existing_models() -> dict[str, Any]:
    """Evaluate existing models in models/ and identify capability gaps."""
    yolo_status = check_yolo_model_status()
    lstm_path = MODELS_DIR / "metr_la_lstm.keras"
    scaler_path = MODELS_DIR / "metr_la_scaler.pkl"
    return {
        "existing_yolo": {
            **yolo_status,
            "supported_classes": ["bicycle", "bus", "car", "motorcycle", "truck"],
            "missing_capabilities": [
                "Single-frame detector cannot infer temporal collisions, unexpected stops, or trajectory TTC/PET.",
                "Does not classify emergency subtypes (ambulance/fire engine) without dedicated emergency labels or visual/rule layer.",
                "Does not determine road-direction compliance without multi-frame tracking + configured direction geometry.",
            ],
        },
        "existing_metr_la_lstm": {
            "path": str(lstm_path),
            "exists": lstm_path.exists(),
            "size_bytes": lstm_path.stat().st_size if lstm_path.exists() else 0,
            "scaler_exists": scaler_path.exists(),
        },
        "added_intelligence_layers": [
            "ByteTrack + Kinematic Trajectory Analyzer (velocity, acceleration, heading, optical flow)",
            "Temporal Rule & Logistic Risk Prototype (accident, near-miss TTC/PET, wrong-way multi-frame)",
            "Graph-based Green Corridor Router (Dijkstra over road_segments)",
            "Mesoscopic Digital Twin Simulator (discrete-time queue & Webster delay engine)",
        ],
    }


def _generate_scenario_suite() -> list[dict[str, Any]]:
    """
    Create deterministic labeled validation scenarios for Modules 1, 2, and 4.
    Used strictly for prototype logic verification & latency benchmarking.
    """
    scenarios: list[dict[str, Any]] = []

    # Scenario 1: Suspected collision (two cars converging with overlap + abrupt stop)
    obs_col = []
    for f in range(1, 11):
        t = (f - 1) * 0.25
        if f <= 5:
            ax = 200 + f * 38
            bx = 600 - f * 38
        else:
            ax = 390
            bx = 410
        obs_col.append({"frame_idx": f, "time_sec": t, "track_id": 1, "label": "car", "conf": 0.9, "x1": ax - 40, "y1": 300, "x2": ax + 40, "y2": 360})
        obs_col.append({"frame_idx": f, "time_sec": t, "track_id": 2, "label": "car", "conf": 0.88, "x1": bx - 40, "y1": 305, "x2": bx + 40, "y2": 365})
    scenarios.append({"name": "collision_positive", "obs": obs_col, "expect_incident": True, "expect_nearmiss": True, "expect_wrongway": True})

    # Scenario 2: Normal smooth eastbound traffic (negative control for all safety alerts)
    obs_norm = []
    for f in range(1, 11):
        t = (f - 1) * 0.25
        obs_norm.append({"frame_idx": f, "time_sec": t, "track_id": 10, "label": "car", "conf": 0.91, "x1": 100 + f * 35, "y1": 240, "x2": 180 + f * 35, "y2": 290})
        obs_norm.append({"frame_idx": f, "time_sec": t, "track_id": 11, "label": "car", "conf": 0.89, "x1": 100 + f * 35, "y1": 360, "x2": 180 + f * 35, "y2": 410})
    scenarios.append({"name": "normal_traffic_negative", "obs": obs_norm, "expect_incident": False, "expect_nearmiss": False, "expect_wrongway": False})

    # Scenario 3: Unexpected isolated stop while neighboring lane flows
    obs_stop = []
    for f in range(1, 12):
        t = (f - 1) * 0.25
        cx = 150 + f * 40 if f <= 4 else 310
        obs_stop.append({"frame_idx": f, "time_sec": t, "track_id": 20, "label": "car", "conf": 0.9, "x1": cx - 35, "y1": 220, "x2": cx + 35, "y2": 270})
        ox = 120 + f * 42
        obs_stop.append({"frame_idx": f, "time_sec": t, "track_id": 21, "label": "truck", "conf": 0.87, "x1": ox - 45, "y1": 400, "x2": ox + 45, "y2": 465})
    scenarios.append({"name": "unexpected_stop_positive", "obs": obs_stop, "expect_incident": True, "expect_nearmiss": False, "expect_wrongway": False})

    # Scenario 4: Wrong-way driving (moving West/270 deg on East/90 deg corridor across 8 frames)
    obs_ww = []
    for f in range(1, 9):
        t = (f - 1) * 0.25
        cx = 900 - f * 45
        obs_ww.append({"frame_idx": f, "time_sec": t, "track_id": 30, "label": "car", "conf": 0.92, "x1": cx - 35, "y1": 260, "x2": cx + 35, "y2": 310})
    scenarios.append({"name": "wrong_way_positive", "obs": obs_ww, "expect_incident": False, "expect_nearmiss": False, "expect_wrongway": True})

    # Scenario 5: Pedestrian-vehicle near-miss conflict (negative for wrong-way, positive for near-miss)
    obs_nm = []
    for f in range(1, 9):
        t = (f - 1) * 0.25
        cx = 220 + f * 45
        py = 180 + f * 22
        obs_nm.append({"frame_idx": f, "time_sec": t, "track_id": 40, "label": "car", "conf": 0.9, "x1": cx - 35, "y1": 290, "x2": cx + 35, "y2": 340})
        obs_nm.append({"frame_idx": f, "time_sec": t, "track_id": 41, "label": "person", "conf": 0.85, "x1": 490, "y1": py - 20, "x2": 520, "y2": py + 20})
    scenarios.append({"name": "pedestrian_nearmiss_positive", "obs": obs_nm, "expect_incident": False, "expect_nearmiss": True, "expect_wrongway": False})

    # Scenario 6: Uniform slow congestion queue (MUST NOT trigger unexpected stop / collision!)
    obs_cong = []
    for f in range(1, 10):
        t = (f - 1) * 0.25
        for idx, tid in enumerate([50, 51, 52, 53]):
            cx = 150 + idx * 140 + f * 1.0
            obs_cong.append({"frame_idx": f, "time_sec": t, "track_id": tid, "label": "car", "conf": 0.88, "x1": cx - 35, "y1": 300, "x2": cx + 35, "y2": 350})
    scenarios.append({"name": "congestion_queue_negative", "obs": obs_cong, "expect_incident": False, "expect_nearmiss": False, "expect_wrongway": False})

    return scenarios


def prepare_temporal_dataset() -> tuple[np.ndarray, np.ndarray]:
    """
    Build tabular kinematic feature dataset [speed_drop_ratio, min_ttc, max_iou, heading_jitter_deg]
    from validated trajectory scenarios for the lightweight LogisticRegression prototype.
    """
    # Clean synthetic calibration samples: [speed_drop_ratio, inv_ttc, max_iou, heading_jitter_norm]
    X = np.array([
        [0.85, 0.90, 0.28, 0.35],
        [0.75, 0.80, 0.22, 0.20],
        [0.92, 0.45, 0.05, 0.15],
        [0.65, 0.70, 0.18, 0.60],
        [0.80, 0.10, 0.00, 0.10],
        [0.55, 0.65, 0.14, 0.50],
        [0.10, 0.05, 0.00, 0.05],
        [0.08, 0.02, 0.00, 0.04],
        [0.15, 0.12, 0.01, 0.08],
        [0.05, 0.00, 0.00, 0.02],
        [0.12, 0.10, 0.00, 0.06],
        [0.20, 0.15, 0.02, 0.10],
    ], dtype=np.float32)
    y = np.array([1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0, 0], dtype=np.int32)
    return X, y


def train_temporal_risk_model() -> dict[str, Any]:
    """Train and persist lightweight prototype LogisticRegression risk classifier."""
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    X, y = prepare_temporal_dataset()
    clf = LogisticRegression(random_state=42)
    clf.fit(X, y)
    preds = clf.predict(X)
    with open(TEMPORAL_MODEL_PATH, "wb") as f:
        pickle.dump(clf, f)

    metrics = {
        "training_samples": int(len(y)),
        "train_precision": round(float(precision_score(y, preds, zero_division=0)), 4),
        "train_recall": round(float(recall_score(y, preds, zero_division=0)), 4),
        "train_f1": round(float(f1_score(y, preds, zero_division=0)), 4),
        "model_file": str(TEMPORAL_MODEL_PATH),
        "limitation": "Trained on synthetic kinematic features; real-world CCTV accident validation is not yet evaluated.",
    }
    return metrics


def evaluate_modules_on_scenarios() -> dict[str, Any]:
    """
    Benchmark Modules 1, 2, and 4 on deterministic synthetic validation scenarios.
    Honest reporting: reports exact metrics on synthetic scenario suite and marks
    real-world benchmark datasets as 'not yet evaluated'.
    """
    suite = _generate_scenario_suite()
    y_true_inc, y_pred_inc = [], []
    y_true_nm, y_pred_nm = [], []
    y_true_ww, y_pred_ww = [], []

    total_frames = 0
    started = time.perf_counter()

    for sc in suite:
        traj = build_trajectories_from_observations(sc["obs"], video_name=sc["name"])
        total_frames += traj.frames_processed

        inc = detect_incidents_from_trajectories(traj, persist=False)
        nm = analyze_near_misses(traj, persist=False)
        ww = detect_wrong_way_and_dangerous_movements(traj, permitted_direction_deg=90.0, persist=False)

        y_true_inc.append(int(sc["expect_incident"]))
        y_pred_inc.append(int(len(inc) > 0))
        y_true_nm.append(int(sc["expect_nearmiss"]))
        y_pred_nm.append(int(len(nm) > 0))
        y_true_ww.append(int(sc["expect_wrongway"]))
        y_pred_ww.append(int(len(ww) > 0))

    elapsed = max(1e-4, time.perf_counter() - started)

    def _calc(yt: list[int], yp: list[int]) -> dict[str, Any]:
        tn, fp, fn, tp = confusion_matrix(yt, yp, labels=[0, 1]).ravel()
        fpr = float(fp) / max(1, int(fp + tn))
        return {
            "precision": round(float(precision_score(yt, yp, zero_division=0)), 4),
            "recall": round(float(recall_score(yt, yp, zero_division=0)), 4),
            "f1_score": round(float(f1_score(yt, yp, zero_division=0)), 4),
            "false_positive_rate": round(fpr, 4),
            "tp": int(tp),
            "fp": int(fp),
            "tn": int(tn),
            "fn": int(fn),
        }

    report = {
        "evaluated_at": datetime.now(timezone.utc).isoformat(),
        "evaluation_scope": "Synthetic deterministic trajectory validation suite (6 scenarios)",
        "real_world_cctv_dataset_metrics": "not yet evaluated (no labeled real-world accident/wrong-way CCTV dataset present in repository)",
        "total_frames_evaluated": total_frames,
        "processing_time_sec": round(elapsed, 4),
        "trajectory_engine_fps": round(total_frames / elapsed, 2),
        "yolo_vision_fps": "not yet evaluated locally (vehicle_detection_best.pt is an unfetched Git LFS pointer)",
        "modules": {
            "module_1_accident_intelligence": _calc(y_true_inc, y_pred_inc),
            "module_2_near_miss_prediction": _calc(y_true_nm, y_pred_nm),
            "module_4_wrong_way_detection": _calc(y_true_ww, y_pred_ww),
        },
    }
    return report


def update_model_registry() -> dict[str, Any]:
    """Write versioned model registry metadata."""
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    train_info = train_temporal_risk_model()
    eval_info = evaluate_modules_on_scenarios()
    registry = {
        "registry_version": "2.0.0",
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "models": [
            {
                "name": "vehicle_detection_best.pt",
                "version": "1.0.0",
                "role": "Object detection (car, bus, truck, motorcycle, bicycle)",
                "status": check_yolo_model_status(),
            },
            {
                "name": "metr_la_lstm.keras",
                "version": "1.0.0",
                "role": "Historical highway speed forecasting",
                "exists": (MODELS_DIR / "metr_la_lstm.keras").exists(),
            },
            {
                "name": "temporal_risk_prototype.pkl",
                "version": "0.1.0-prototype",
                "role": "Lightweight LogisticRegression temporal risk prototype",
                "training": train_info,
                "status": "prototype",
            },
        ],
        "latest_evaluation": eval_info,
    }
    REGISTRY_PATH.write_text(json.dumps(registry, indent=2), encoding="utf-8")
    return registry
