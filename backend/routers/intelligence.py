"""Router for Central AI Intelligence Engine, Unified Video Intelligence, ML Status, and Evidence."""

from __future__ import annotations

import json
import shutil
import tempfile
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from db import EVIDENCE_DIR, get_db_connection
from ml.pipeline import evaluate_modules_on_scenarios, inspect_existing_models, update_model_registry
from nexus_ai_pipeline import parse_positive_int_env
from services.accident_intelligence import detect_incidents_from_trajectories
from services.cv_trajectory_analyzer import (
    build_trajectories_from_observations,
    check_yolo_model_status,
    extract_video_trajectories,
)
from services.emergency_vehicle_service import detect_emergency_vehicles_from_trajectories
from services.intelligence_engine import correlate_and_recommend, get_intelligence_summary
from services.near_miss_engine import analyze_near_misses
from services.wrong_way_detection import detect_wrong_way_and_dangerous_movements
from vehicle_analysis_api import ALLOWED_VIDEO_EXTENSIONS, get_yolo_model
from ws_manager import ws_manager

router = APIRouter(prefix="/api/intelligence", tags=["Central AI Intelligence"])


class TelemetryBatchRequest(BaseModel):
    camera_id: str = Field(default="CAM-VJA-01", max_length=64)
    stream_name: str = Field(default="telemetry_batch", max_length=120)
    observations: list[dict[str, Any]] = Field(..., min_length=1)


def _load_camera_context(camera_id: str) -> dict[str, Any]:
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT * FROM camera_configurations WHERE camera_id = ?",
            (camera_id,),
        ).fetchone()
    if not row:
        return {
            "camera_id": camera_id,
            "name": camera_id,
            "road_segment_id": "AP-VJA-BENZ-E",
            "latitude": 16.4974,
            "longitude": 80.6540,
            "calibration_px_per_meter": None,
            "permitted_direction_deg": 90.0,
            "direction_tolerance_deg": 110.0,
            "stop_line": [],
            "lanes": [],
            "rules": {},
        }
    d = dict(row)
    d["stop_line"] = json.loads(d.pop("stop_line_json") or "[]")
    d["lanes"] = json.loads(d.pop("lane_polygons_json") or "[]")
    d["rules"] = json.loads(d.pop("rules_json") or "{}")
    return d


def _run_all_modules_on_trajectories(traj, cam_ctx: dict[str, Any]) -> dict[str, Any]:
    rules = cam_ctx.get("rules") or {}
    incidents = detect_incidents_from_trajectories(
        traj,
        camera_id=cam_ctx["camera_id"],
        road_segment_id=cam_ctx.get("road_segment_id"),
        location_name=cam_ctx.get("name", cam_ctx["camera_id"]),
        latitude=cam_ctx.get("latitude"),
        longitude=cam_ctx.get("longitude"),
        rules_override=rules,
        persist=True,
    )
    near_misses = analyze_near_misses(
        traj,
        camera_id=cam_ctx["camera_id"],
        road_segment_id=cam_ctx.get("road_segment_id"),
        location_name=cam_ctx.get("name", cam_ctx["camera_id"]),
        latitude=cam_ctx.get("latitude"),
        longitude=cam_ctx.get("longitude"),
        calibration_px_per_meter=cam_ctx.get("calibration_px_per_meter"),
        persist=True,
    )
    emergencies = detect_emergency_vehicles_from_trajectories(
        traj,
        camera_id=cam_ctx["camera_id"],
        road_segment_id=cam_ctx.get("road_segment_id"),
        current_location=cam_ctx.get("name", cam_ctx["camera_id"]),
        current_lat=float(cam_ctx.get("latitude") or 16.4974),
        current_lon=float(cam_ctx.get("longitude") or 80.6540),
        persist=True,
    )
    wrong_ways = detect_wrong_way_and_dangerous_movements(
        traj,
        camera_id=cam_ctx["camera_id"],
        road_segment_id=cam_ctx.get("road_segment_id"),
        location_name=cam_ctx.get("name", cam_ctx["camera_id"]),
        latitude=cam_ctx.get("latitude"),
        longitude=cam_ctx.get("longitude"),
        permitted_direction_deg=float(cam_ctx.get("permitted_direction_deg", 90.0)),
        direction_tolerance_deg=float(cam_ctx.get("direction_tolerance_deg", 110.0)),
        min_consistent_frames=int(rules.get("wrong_way_min_frames", 4)),
        min_displacement_px=float(rules.get("wrong_way_min_displacement_px", 22.0)),
        stop_line_norm=cam_ctx.get("stop_line"),
        lane_polygons_norm=cam_ctx.get("lanes"),
        persist=True,
    )
    recommendations = correlate_and_recommend(
        incidents=incidents,
        near_misses=near_misses,
        emergencies=emergencies,
        wrong_ways=wrong_ways,
        road_segment_id=cam_ctx.get("road_segment_id"),
        camera_id=cam_ctx["camera_id"],
    )

    for inc in incidents:
        ws_manager.broadcast_threadsafe("incident_alert", inc)
    for nm in near_misses:
        if nm.get("risk_score", 0) >= 60:
            ws_manager.broadcast_threadsafe("near_miss_alert", nm)
    for emg in emergencies:
        ws_manager.broadcast_threadsafe("emergency_alert", emg)
    for ww in wrong_ways:
        ws_manager.broadcast_threadsafe("wrong_way_alert", ww)
    for rec in recommendations:
        ws_manager.broadcast_threadsafe("ai_recommendation", rec)

    return {
        "video_name": traj.video_name,
        "frames_processed": traj.frames_processed,
        "tracks_observed": len(traj.tracks),
        "processing_seconds": traj.processing_seconds,
        "effective_fps": traj.effective_fps,
        "optical_flow_spikes": traj.optical_flow_spikes,
        "warnings": traj.warnings,
        "incidents": incidents,
        "near_misses": near_misses,
        "emergencies": emergencies,
        "wrong_ways": wrong_ways,
        "recommendations": recommendations,
    }


@router.get("/overview")
def intelligence_overview():
    summary = get_intelligence_summary()
    summary["model_status"] = check_yolo_model_status()
    summary["websocket_clients"] = ws_manager.active_count
    return summary


@router.post("/analyze-telemetry")
async def analyze_telemetry_batch(body: TelemetryBatchRequest):
    cam_ctx = _load_camera_context(body.camera_id)
    traj = build_trajectories_from_observations(body.observations, video_name=body.stream_name)
    result = await run_in_threadpool(_run_all_modules_on_trajectories, traj, cam_ctx)
    return result


@router.post("/analyze-video")
async def analyze_video_intelligence(
    file: UploadFile = File(...),
    camera_id: str = Form(default="CAM-VJA-01"),
):
    """Run all 4 CV intelligence modules + central correlation on an uploaded road video."""
    model_status = check_yolo_model_status()
    if not model_status["ready"]:
        raise HTTPException(
            status_code=503,
            detail=f"YOLO weights unavailable for live video inference: {model_status['note']}",
        )

    original_name = Path(file.filename or "uploaded_video.mp4").name
    suffix = Path(original_name).suffix.lower()
    if suffix not in ALLOWED_VIDEO_EXTENSIONS:
        raise HTTPException(status_code=400, detail=f"Unsupported video format '{suffix}'.")

    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            temp_path = Path(tmp.name)
            shutil.copyfileobj(file.file, tmp)
    finally:
        await file.close()

    cam_ctx = _load_camera_context(camera_id)
    try:
        max_frames = parse_positive_int_env("YOLO_MAX_SAMPLED_FRAMES", 40, minimum=1)
        model = await run_in_threadpool(get_yolo_model)
        traj = await run_in_threadpool(
            extract_video_trajectories,
            temp_path,
            model,
            original_name,
            max_frames,
            True,
        )
        result = await run_in_threadpool(_run_all_modules_on_trajectories, traj, cam_ctx)
        return result
    except FileNotFoundError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    finally:
        if temp_path is not None and temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                pass


@router.get("/recommendations")
def list_recommendations(
    risk_level: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    clauses = []
    params: list[Any] = []
    if risk_level:
        clauses.append("risk_level = ?")
        params.append(risk_level)
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with get_db_connection() as conn:
        total = conn.execute(f"SELECT COUNT(*) FROM ai_recommendations {where_sql}", params).fetchone()[0]
        rows = conn.execute(
            f"SELECT * FROM ai_recommendations {where_sql} ORDER BY priority_score DESC, id DESC LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()
    items = []
    for row in rows:
        d = dict(row)
        d["supporting_evidence"] = json.loads(d.pop("supporting_evidence_json") or "[]")
        items.append(d)
    return {"total": total, "limit": limit, "offset": offset, "items": items}


@router.get("/ml/status")
def get_ml_status():
    return inspect_existing_models()


@router.post("/ml/evaluate")
def run_ml_evaluation():
    registry = update_model_registry()
    return registry


@router.get("/evidence/{filename}")
def get_evidence_snapshot(filename: str):
    safe_name = Path(filename).name
    if safe_name != filename or not safe_name.lower().endswith((".jpg", ".jpeg", ".png")):
        raise HTTPException(status_code=400, detail="Invalid evidence filename.")
    target = EVIDENCE_DIR / safe_name
    if not target.exists():
        raise HTTPException(status_code=404, detail="Evidence snapshot not found.")
    return FileResponse(path=target, media_type="image/jpeg")
