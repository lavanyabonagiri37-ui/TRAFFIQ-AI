"""Router for Modules 2 & 4: Near-Miss Prediction, Wrong-Way Detection, Camera Config, Safety Analytics."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from db import get_db_connection, utc_now_iso
from security import verify_admin_access
from services.near_miss_engine import list_near_misses
from services.wrong_way_detection import list_wrong_way_events
from ws_manager import ws_manager

router = APIRouter(prefix="/api/safety", tags=["Road Safety & Wrong-Way Intelligence"])


class CameraConfigUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    road_segment_id: str | None = Field(default=None, max_length=64)
    fps: float | None = Field(default=None, gt=0, le=120)
    calibration_px_per_meter: float | None = Field(default=None, gt=0)
    calibrated: bool | None = None
    permitted_direction_deg: float | None = Field(default=None, ge=0, lt=360)
    direction_tolerance_deg: float | None = Field(default=None, ge=20, le=175)
    stop_line: list[list[float]] | None = None
    lanes: list[dict[str, Any]] | None = None
    rules: dict[str, Any] | None = None


class VerifyWrongWayRequest(BaseModel):
    status: str = Field(..., pattern="^(suspected|verified|dismissed)$")
    verified_by: str = Field(default="operator", min_length=1, max_length=64)
    notes: str = Field(default="", max_length=500)


@router.get("/near-misses")
def get_near_misses(
    risk_category: str | None = Query(default=None),
    interaction_type: str | None = Query(default=None),
    road_segment_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    return list_near_misses(
        risk_category=risk_category,
        interaction_type=interaction_type,
        road_segment_id=road_segment_id,
        limit=limit,
        offset=offset,
    )


@router.get("/wrong-way")
def get_wrong_way_events(
    violation_type: str | None = Query(default=None),
    road_segment_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    return list_wrong_way_events(
        violation_type=violation_type,
        road_segment_id=road_segment_id,
        limit=limit,
        offset=offset,
    )


@router.post("/wrong-way/{event_uid}/verify")
async def verify_wrong_way_event(
    event_uid: str,
    body: VerifyWrongWayRequest,
    actor: str = Depends(verify_admin_access),
):
    now = utc_now_iso()
    with get_db_connection() as conn:
        row = conn.execute("SELECT * FROM wrong_way_events WHERE event_uid = ?", (event_uid,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Wrong-way event not found.")
        prev = row["status"]
        conn.execute("UPDATE wrong_way_events SET status = ? WHERE event_uid = ?", (body.status, event_uid))
        conn.execute(
            """
            INSERT INTO verification_records (entity_type, entity_id, previous_status, new_status, verified_by, notes, verified_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            ("wrong_way_event", event_uid, prev, body.status, body.verified_by or actor, body.notes, now),
        )
        conn.commit()
        updated = dict(conn.execute("SELECT * FROM wrong_way_events WHERE event_uid = ?", (event_uid,)).fetchone())
    updated["trajectory"] = json.loads(updated.pop("trajectory_json") or "{}")
    await ws_manager.broadcast("wrong_way_updated", updated)
    return {"updated": True, "event": updated}


@router.get("/cameras")
def list_camera_configurations():
    with get_db_connection() as conn:
        rows = conn.execute("SELECT * FROM camera_configurations ORDER BY camera_id").fetchall()
    items = []
    for r in rows:
        d = dict(r)
        d["calibrated"] = bool(d["calibrated"])
        d["stop_line"] = json.loads(d.pop("stop_line_json") or "[]")
        d["lanes"] = json.loads(d.pop("lane_polygons_json") or "[]")
        d["rules"] = json.loads(d.pop("rules_json") or "{}")
        items.append(d)
    return {"total": len(items), "cameras": items}


@router.put("/cameras/{camera_id}")
def update_camera_configuration(
    camera_id: str,
    body: CameraConfigUpdate,
    actor: str = Depends(verify_admin_access),
):
    now = utc_now_iso()
    with get_db_connection() as conn:
        row = conn.execute("SELECT * FROM camera_configurations WHERE camera_id = ?", (camera_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Camera '{camera_id}' not found.")

        updates: dict[str, Any] = {"updated_at": now}
        if body.name is not None:
            updates["name"] = body.name
        if body.road_segment_id is not None:
            updates["road_segment_id"] = body.road_segment_id
        if body.fps is not None:
            updates["fps"] = body.fps
        if body.calibration_px_per_meter is not None:
            updates["calibration_px_per_meter"] = body.calibration_px_per_meter
            updates["calibrated"] = 1 if body.calibrated is None else int(body.calibrated)
        elif body.calibrated is not None:
            updates["calibrated"] = int(body.calibrated)
        if body.permitted_direction_deg is not None:
            updates["permitted_direction_deg"] = body.permitted_direction_deg
        if body.direction_tolerance_deg is not None:
            updates["direction_tolerance_deg"] = body.direction_tolerance_deg
        if body.stop_line is not None:
            updates["stop_line_json"] = json.dumps(body.stop_line)
        if body.lanes is not None:
            updates["lane_polygons_json"] = json.dumps(body.lanes)
        if body.rules is not None:
            existing_rules = json.loads(row["rules_json"] or "{}")
            existing_rules.update(body.rules)
            updates["rules_json"] = json.dumps(existing_rules)

        set_clause = ", ".join(f"{k} = ?" for k in updates.keys())
        conn.execute(
            f"UPDATE camera_configurations SET {set_clause} WHERE camera_id = ?",
            [*updates.values(), camera_id],
        )
        conn.commit()
        updated = dict(conn.execute("SELECT * FROM camera_configurations WHERE camera_id = ?", (camera_id,)).fetchone())

    updated["calibrated"] = bool(updated["calibrated"])
    updated["stop_line"] = json.loads(updated.pop("stop_line_json") or "[]")
    updated["lanes"] = json.loads(updated.pop("lane_polygons_json") or "[]")
    updated["rules"] = json.loads(updated.pop("rules_json") or "{}")
    return {"updated": True, "updated_by": actor, "camera": updated}


@router.get("/analytics")
def get_road_safety_analytics():
    with get_db_connection() as conn:
        inc_cat = conn.execute("SELECT category, COUNT(*) AS count FROM incidents GROUP BY category").fetchall()
        inc_sev = conn.execute("SELECT severity, COUNT(*) AS count FROM incidents GROUP BY severity").fetchall()
        nm_risk = conn.execute("SELECT risk_category, COUNT(*) AS count FROM near_miss_events GROUP BY risk_category").fetchall()
        ww_type = conn.execute("SELECT violation_type, COUNT(*) AS count FROM wrong_way_events GROUP BY violation_type").fetchall()
        seg_summary = conn.execute(
            """
            SELECT s.segment_id, s.name, s.road_code, s.permitted_direction_deg, s.speed_limit_kmh,
                   (SELECT COUNT(*) FROM incidents i WHERE i.road_segment_id = s.segment_id) AS incidents,
                   (SELECT COUNT(*) FROM near_miss_events n WHERE n.road_segment_id = s.segment_id) AS near_misses,
                   (SELECT COUNT(*) FROM wrong_way_events w WHERE w.road_segment_id = s.segment_id) AS wrong_way
            FROM road_segments s
            """
        ).fetchall()

    return {
        "incidents_by_category": {r["category"]: r["count"] for r in inc_cat},
        "incidents_by_severity": {r["severity"]: r["count"] for r in inc_sev},
        "near_miss_by_risk": {r["risk_category"]: r["count"] for r in nm_risk},
        "wrong_way_by_type": {r["violation_type"]: r["count"] for r in ww_type},
        "road_segment_safety": [dict(r) for r in seg_summary],
    }
