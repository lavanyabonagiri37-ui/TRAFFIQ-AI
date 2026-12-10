"""Router for Module 3: Emergency Vehicle Priority and Green Corridor."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from db import get_db_connection
from security import verify_admin_access
from services.emergency_vehicle_service import (
    compute_green_corridor_plan,
    create_emergency_event,
    list_emergency_events,
    verify_emergency_event,
)
from services.intelligence_engine import correlate_and_recommend
from ws_manager import ws_manager

router = APIRouter(prefix="/api/emergency", tags=["Emergency Vehicle & Green Corridor"])


class CorridorDispatchRequest(BaseModel):
    vehicle_type: str = Field(..., pattern="^(ambulance|fire_truck|other_emergency)$")
    current_location: str = Field(..., min_length=2, max_length=120)
    current_lat: float = Field(..., ge=-90, le=90)
    current_lon: float = Field(..., ge=-180, le=180)
    destination_name: str = Field(..., min_length=2, max_length=120)
    destination_lat: float = Field(..., ge=-90, le=90)
    destination_lon: float = Field(..., ge=-180, le=180)
    camera_id: str | None = Field(default=None, max_length=64)
    road_segment_id: str | None = Field(default=None, max_length=64)
    confidence: float = Field(default=0.82, ge=0.0, le=1.0)
    segment_congestion: dict[str, str] | None = None


class VerifyEmergencyRequest(BaseModel):
    verification_status: str = Field(..., pattern="^(pending_verification|verified|dismissed|cleared)$")
    route_priority_status: str | None = Field(default=None, max_length=64)
    verified_by: str = Field(default="operator", min_length=1, max_length=64)
    notes: str = Field(default="", max_length=500)


@router.get("")
def get_emergency_events(
    verification_status: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    return list_emergency_events(verification_status=verification_status, limit=limit, offset=offset)


@router.get("/road-segments")
def get_road_segments():
    with get_db_connection() as conn:
        rows = conn.execute("SELECT * FROM road_segments ORDER BY segment_id").fetchall()
    segments = []
    for r in rows:
        d = dict(r)
        d["one_way"] = bool(d["one_way"])
        d["metadata"] = json.loads(d.pop("metadata_json") or "{}")
        segments.append(d)
    return {"total": len(segments), "road_segments": segments}


@router.post("/corridor-preview")
def preview_corridor(body: CorridorDispatchRequest):
    """Compute a non-persisted green corridor route & simulated signal recommendation."""
    plan = compute_green_corridor_plan(
        current_lat=body.current_lat,
        current_lon=body.current_lon,
        destination_lat=body.destination_lat,
        destination_lon=body.destination_lon,
        segment_congestion=body.segment_congestion,
    )
    return {"simulation_only": True, "plan": plan}


@router.post("/dispatch-corridor")
async def create_emergency_corridor(body: CorridorDispatchRequest):
    event = create_emergency_event(
        vehicle_type=body.vehicle_type,
        current_location=body.current_location,
        current_lat=body.current_lat,
        current_lon=body.current_lon,
        destination_name=body.destination_name,
        destination_lat=body.destination_lat,
        destination_lon=body.destination_lon,
        camera_id=body.camera_id,
        road_segment_id=body.road_segment_id,
        confidence=body.confidence,
        segment_congestion=body.segment_congestion,
        persist=True,
    )
    recs = correlate_and_recommend(
        incidents=[],
        near_misses=[],
        emergencies=[event],
        wrong_ways=[],
        road_segment_id=body.road_segment_id,
        camera_id=body.camera_id,
    )
    await ws_manager.broadcast("emergency_alert", event)
    for rec in recs:
        await ws_manager.broadcast("ai_recommendation", rec)
    return {"created": True, "event": event, "recommendations": recs}


@router.post("/{event_uid}/verify")
async def verify_emergency_endpoint(
    event_uid: str,
    body: VerifyEmergencyRequest,
    actor: str = Depends(verify_admin_access),
):
    try:
        updated = verify_emergency_event(
            event_uid=event_uid,
            verification_status=body.verification_status,
            route_priority_status=body.route_priority_status,
            verified_by=body.verified_by or actor,
            notes=body.notes,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not updated:
        raise HTTPException(status_code=404, detail="Emergency event not found.")

    await ws_manager.broadcast("emergency_updated", updated)
    return {"updated": True, "event": updated}
