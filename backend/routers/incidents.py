"""Router for Module 1: AI Accident and Incident Intelligence."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from db import get_db_connection
from security import verify_admin_access
from services.accident_intelligence import (
    detect_incidents_from_trajectories,
    list_incidents,
    verify_incident,
)
from services.cv_trajectory_analyzer import build_trajectories_from_observations
from services.intelligence_engine import correlate_and_recommend
from ws_manager import ws_manager

router = APIRouter(prefix="/api/incidents", tags=["Incident Intelligence"])


class VerifyIncidentRequest(BaseModel):
    status: str = Field(..., pattern="^(suspected|verified|dismissed|resolved)$")
    verified_by: str = Field(default="operator", min_length=1, max_length=64)
    notes: str = Field(default="", max_length=500)


class TrackAnalyzeRequest(BaseModel):
    camera_id: str = Field(default="CAM-VJA-01", max_length=64)
    road_segment_id: str | None = Field(default="AP-VJA-BENZ-E", max_length=64)
    location_name: str = Field(default="Benz Circle Corridor", max_length=120)
    latitude: float | None = Field(default=16.4974, ge=-90, le=90)
    longitude: float | None = Field(default=80.6540, ge=-180, le=180)
    observations: list[dict[str, Any]] = Field(..., min_length=1)


@router.get("")
def get_incidents(
    status: str | None = Query(default=None),
    severity: str | None = Query(default=None),
    category: str | None = Query(default=None),
    camera_id: str | None = Query(default=None),
    search: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    return list_incidents(
        status=status,
        severity=severity,
        category=category,
        camera_id=camera_id,
        search=search,
        limit=limit,
        offset=offset,
    )


@router.get("/{incident_uid}")
def get_incident_detail(incident_uid: str):
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT * FROM incidents WHERE incident_uid = ?",
            (incident_uid,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Incident not found.")
        verifications = conn.execute(
            """
            SELECT * FROM verification_records
            WHERE entity_type = 'incident' AND entity_id = ?
            ORDER BY id DESC
            """,
            (incident_uid,),
        ).fetchall()

    d = dict(row)
    d["evidence_summary"] = json.loads(d.pop("evidence_summary_json") or "{}")
    d["pre_event_summary"] = json.loads(d.pop("pre_event_summary_json") or "{}")
    d["post_event_summary"] = json.loads(d.pop("post_event_summary_json") or "{}")
    d["verification_history"] = [dict(v) for v in verifications]
    return d


@router.post("/{incident_uid}/verify")
async def verify_incident_endpoint(
    incident_uid: str,
    body: VerifyIncidentRequest,
    actor: str = Depends(verify_admin_access),
):
    try:
        updated = verify_incident(
            incident_uid=incident_uid,
            new_status=body.status,
            verified_by=body.verified_by or actor,
            notes=body.notes,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not updated:
        raise HTTPException(status_code=404, detail="Incident not found.")

    await ws_manager.broadcast("incident_updated", updated)
    return {"updated": True, "incident": updated}


@router.post("/analyze-tracks")
async def analyze_incident_tracks(body: TrackAnalyzeRequest):
    traj = build_trajectories_from_observations(body.observations, video_name="api_track_stream")
    incidents = detect_incidents_from_trajectories(
        traj=traj,
        camera_id=body.camera_id,
        road_segment_id=body.road_segment_id,
        location_name=body.location_name,
        latitude=body.latitude,
        longitude=body.longitude,
        persist=True,
    )
    recs = correlate_and_recommend(
        incidents=incidents,
        near_misses=[],
        emergencies=[],
        wrong_ways=[],
        road_segment_id=body.road_segment_id,
        camera_id=body.camera_id,
    )
    for inc in incidents:
        await ws_manager.broadcast("incident_alert", inc)
    for rec in recs:
        await ws_manager.broadcast("ai_recommendation", rec)
    return {"incidents_detected": len(incidents), "incidents": incidents, "recommendations": recs}
