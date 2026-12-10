"""
MODULE 4: Wrong-Way Driving and Dangerous Movement Detection.
Uses multi-frame ByteTrack trajectories against configurable permitted road directions.
Requires consistent evidence across multiple frames (NEVER classifies on a single frame).
Supports stop-line crossing, lane geometry checks, abrupt dangerous turns, and hotspot aggregation.
"""

from __future__ import annotations

import json
import math
import uuid
from typing import Any

from db import get_db_connection, utc_now_iso
from services.cv_trajectory_analyzer import (
    ExtractedTrajectories,
    TrackObservation,
    compute_heading_deg,
    save_evidence_snapshot,
    smallest_angle_diff,
)


def _segments_cross(p1: tuple[float, float], p2: tuple[float, float], q1: tuple[float, float], q2: tuple[float, float]) -> bool:
    x1, y1 = p1
    x2, y2 = p2
    x3, y3 = q1
    x4, y4 = q2
    denom = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
    if abs(denom) < 1e-6:
        return False
    t = ((x1 - x3) * (y3 - y4) - (y1 - y3) * (x3 - x4)) / denom
    u = -((x1 - x2) * (y1 - y3) - (y1 - y2) * (x1 - x3)) / denom
    return 0.0 <= t <= 1.0 and 0.0 <= u <= 1.0


def _point_in_norm_polygon(x: float, y: float, w: int, h: int, poly_norm: list[list[float]]) -> bool:
    if len(poly_norm) < 3 or w <= 0 or h <= 0:
        return False
    nx, ny = x / w, y / h
    inside = False
    j = len(poly_norm) - 1
    for i in range(len(poly_norm)):
        xi, yi = poly_norm[i]
        xj, yj = poly_norm[j]
        intersect = ((yi > ny) != (yj > ny)) and (nx < (xj - xi) * (ny - yi) / ((yj - yi) or 1e-9) + xi)
        if intersect:
            inside = not inside
        j = i
    return inside


def detect_wrong_way_and_dangerous_movements(
    traj: ExtractedTrajectories,
    camera_id: str = "CAM-VJA-01",
    road_segment_id: str | None = "AP-VJA-BENZ-E",
    location_name: str = "Benz Circle Corridor",
    latitude: float | None = 16.4974,
    longitude: float | None = 80.6540,
    permitted_direction_deg: float = 90.0,
    direction_tolerance_deg: float = 110.0,
    min_consistent_frames: int = 4,
    min_displacement_px: float = 22.0,
    stop_line_norm: list[list[float]] | None = None,
    lane_polygons_norm: list[dict[str, Any]] | None = None,
    analysis_id: int | None = None,
    persist: bool = True,
) -> list[dict[str, Any]]:
    """
    Compare multi-frame trajectories against permitted direction and lane/stop-line geometry.
    Enforces min_consistent_frames >= 2 (default 4) to prevent single-frame noise false positives.
    """
    required_frames = max(2, int(min_consistent_frames))
    events: list[dict[str, Any]] = []
    seen_dedupe: set[str] = set()

    for tid, obs_list in traj.tracks.items():
        if len(obs_list) < required_frames:
            continue

        # 1. Wrong-way movement check across consecutive displacement steps
        against_steps: list[tuple[TrackObservation, float, float]] = []
        for idx in range(1, len(obs_list)):
            prev, cur = obs_list[idx - 1], obs_list[idx]
            step_dist = math.hypot(cur.cx - prev.cx, cur.cy - prev.cy)
            if step_dist < 2.5 or cur.heading_deg is None:
                continue
            dev = smallest_angle_diff(cur.heading_deg, permitted_direction_deg)
            if dev >= direction_tolerance_deg:
                against_steps.append((cur, cur.heading_deg, dev))

        net_dx = obs_list[-1].cx - obs_list[0].cx
        net_dy = obs_list[-1].cy - obs_list[0].cy
        net_disp = math.hypot(net_dx, net_dy)
        net_heading = compute_heading_deg(net_dx, net_dy)
        net_dev = smallest_angle_diff(net_heading, permitted_direction_deg) if net_heading is not None else 0.0

        if len(against_steps) >= (required_frames - 1) and net_disp >= min_displacement_px and net_dev >= direction_tolerance_deg:
            dedupe_key = f"wrong_way:{camera_id}:{traj.video_name}:{tid}"
            if dedupe_key not in seen_dedupe:
                seen_dedupe.add(dedupe_key)
                pivot = against_steps[-1][0]
                uid = f"WW-{uuid.uuid4().hex[:8].upper()}"
                conf = round(min(0.96, 0.62 + 0.05 * len(against_steps)), 2)
                sev = "Critical" if net_dev >= 145.0 else "High"
                ev_path = save_evidence_snapshot(
                    traj.saved_frames.get(pivot.frame_idx),
                    "wrongway",
                    uid,
                    [(pivot.x1, pivot.y1, pivot.x2, pivot.y2, f"WRONG-WAY #{tid} {int(net_heading or 0)}deg")],
                )
                events.append(
                    {
                        "event_uid": uid,
                        "dedupe_key": dedupe_key,
                        "track_id": tid,
                        "camera_id": camera_id,
                        "road_segment_id": road_segment_id,
                        "location_name": location_name,
                        "latitude": latitude,
                        "longitude": longitude,
                        "violation_type": "wrong_way_driving",
                        "permitted_direction_deg": permitted_direction_deg,
                        "observed_direction_deg": round(net_heading, 1) if net_heading is not None else None,
                        "angular_deviation_deg": round(net_dev, 1),
                        "consistent_frames": len(against_steps) + 1,
                        "confidence": conf,
                        "severity": sev,
                        "status": "suspected",
                        "evidence_path": ev_path,
                        "trajectory": {
                            "points": [[round(o.cx, 1), round(o.cy, 1), o.frame_idx] for o in obs_list[-15:]],
                            "net_displacement_px": round(net_disp, 1),
                        },
                        "analysis_id": analysis_id,
                    }
                )

        # 2. Stop-line crossing check (if stop_line_norm has 2 points [[x1,y1],[x2,y2]])
        if stop_line_norm and len(stop_line_norm) == 2:
            s1 = (stop_line_norm[0][0] * traj.width, stop_line_norm[0][1] * traj.height)
            s2 = (stop_line_norm[1][0] * traj.width, stop_line_norm[1][1] * traj.height)
            for idx in range(1, len(obs_list)):
                p1 = (obs_list[idx - 1].cx, obs_list[idx - 1].cy)
                p2 = (obs_list[idx].cx, obs_list[idx].cy)
                if _segments_cross(p1, p2, s1, s2):
                    dedupe_key = f"stopline:{camera_id}:{traj.video_name}:{tid}"
                    if dedupe_key not in seen_dedupe:
                        seen_dedupe.add(dedupe_key)
                        cur = obs_list[idx]
                        uid = f"WW-{uuid.uuid4().hex[:8].upper()}"
                        ev_path = save_evidence_snapshot(
                            traj.saved_frames.get(cur.frame_idx),
                            "stopline",
                            uid,
                            [(cur.x1, cur.y1, cur.x2, cur.y2, f"STOP-LINE #{tid}")],
                        )
                        events.append(
                            {
                                "event_uid": uid,
                                "dedupe_key": dedupe_key,
                                "track_id": tid,
                                "camera_id": camera_id,
                                "road_segment_id": road_segment_id,
                                "location_name": location_name,
                                "latitude": latitude,
                                "longitude": longitude,
                                "violation_type": "stop_line_crossing",
                                "permitted_direction_deg": permitted_direction_deg,
                                "observed_direction_deg": round(cur.heading_deg, 1) if cur.heading_deg is not None else None,
                                "angular_deviation_deg": None,
                                "consistent_frames": 2,
                                "confidence": 0.74,
                                "severity": "Medium",
                                "status": "suspected",
                                "evidence_path": ev_path,
                                "trajectory": {"frame_idx": cur.frame_idx, "stop_line": stop_line_norm},
                                "analysis_id": analysis_id,
                            }
                        )
                    break

        # 3. Illegal lane movement (when lane_polygons_norm is provided with lane direction)
        if lane_polygons_norm:
            for lane in lane_polygons_norm:
                poly = lane.get("polygon", [])
                lane_dir = lane.get("direction_deg")
                if lane_dir is None or len(poly) < 3:
                    continue
                in_lane_wrong = [
                    o for o in obs_list
                    if _point_in_norm_polygon(o.cx, o.cy, traj.width, traj.height, poly)
                    and o.heading_deg is not None
                    and smallest_angle_diff(o.heading_deg, float(lane_dir)) >= direction_tolerance_deg
                ]
                if len(in_lane_wrong) >= required_frames:
                    dedupe_key = f"lane:{camera_id}:{traj.video_name}:{tid}:{lane.get('name', 'lane')}"
                    if dedupe_key not in seen_dedupe:
                        seen_dedupe.add(dedupe_key)
                        pivot = in_lane_wrong[-1]
                        uid = f"WW-{uuid.uuid4().hex[:8].upper()}"
                        events.append(
                            {
                                "event_uid": uid,
                                "dedupe_key": dedupe_key,
                                "track_id": tid,
                                "camera_id": camera_id,
                                "road_segment_id": road_segment_id,
                                "location_name": location_name,
                                "latitude": latitude,
                                "longitude": longitude,
                                "violation_type": "illegal_lane_movement",
                                "permitted_direction_deg": float(lane_dir),
                                "observed_direction_deg": round(pivot.heading_deg, 1) if pivot.heading_deg is not None else None,
                                "angular_deviation_deg": round(smallest_angle_diff(pivot.heading_deg or 0.0, float(lane_dir)), 1),
                                "consistent_frames": len(in_lane_wrong),
                                "confidence": 0.78,
                                "severity": "High",
                                "status": "suspected",
                                "evidence_path": save_evidence_snapshot(
                                    traj.saved_frames.get(pivot.frame_idx),
                                    "lane",
                                    uid,
                                    [(pivot.x1, pivot.y1, pivot.x2, pivot.y2, f"LANE VIOLATION #{tid}")],
                                ),
                                "trajectory": {"lane": lane.get("name", "configured_lane")},
                                "analysis_id": analysis_id,
                            }
                        )

        # 4. Sudden dangerous directional change (high-speed sharp reversal >= 75 deg)
        sharp_moves = [o for o in obs_list if o.heading_change_deg >= 75.0 and o.speed_px_s >= 25.0]
        if len(sharp_moves) >= 2:
            dedupe_key = f"dangerous_turn:{camera_id}:{traj.video_name}:{tid}"
            if dedupe_key not in seen_dedupe:
                seen_dedupe.add(dedupe_key)
                pivot = sharp_moves[0]
                uid = f"WW-{uuid.uuid4().hex[:8].upper()}"
                events.append(
                    {
                        "event_uid": uid,
                        "dedupe_key": dedupe_key,
                        "track_id": tid,
                        "camera_id": camera_id,
                        "road_segment_id": road_segment_id,
                        "location_name": location_name,
                        "latitude": latitude,
                        "longitude": longitude,
                        "violation_type": "dangerous_directional_change",
                        "permitted_direction_deg": permitted_direction_deg,
                        "observed_direction_deg": round(pivot.heading_deg, 1) if pivot.heading_deg is not None else None,
                        "angular_deviation_deg": round(pivot.heading_change_deg, 1),
                        "consistent_frames": len(sharp_moves),
                        "confidence": 0.72,
                        "severity": "High",
                        "status": "suspected",
                        "evidence_path": save_evidence_snapshot(
                            traj.saved_frames.get(pivot.frame_idx),
                            "maneuver",
                            uid,
                            [(pivot.x1, pivot.y1, pivot.x2, pivot.y2, f"DANGEROUS TURN #{tid}")],
                        ),
                        "trajectory": {"sharp_turn_count": len(sharp_moves)},
                        "analysis_id": analysis_id,
                    }
                )

    if persist and events:
        now = utc_now_iso()
        persisted: list[dict[str, Any]] = []
        with get_db_connection() as conn:
            for item in events:
                existing = conn.execute(
                    "SELECT id, event_uid, status FROM wrong_way_events WHERE dedupe_key = ?",
                    (item["dedupe_key"],),
                ).fetchone()
                if existing:
                    item["id"] = existing["id"]
                    item["event_uid"] = existing["event_uid"]
                    item["status"] = existing["status"]
                    item["detected_at"] = now
                    persisted.append(item)
                    continue
                cur = conn.execute(
                    """
                    INSERT INTO wrong_way_events (
                        event_uid, dedupe_key, track_id, camera_id, road_segment_id,
                        location_name, latitude, longitude, violation_type,
                        permitted_direction_deg, observed_direction_deg, angular_deviation_deg,
                        consistent_frames, confidence, severity, status, evidence_path,
                        trajectory_json, detected_at, analysis_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item["event_uid"],
                        item["dedupe_key"],
                        item["track_id"],
                        item["camera_id"],
                        item["road_segment_id"],
                        item["location_name"],
                        item["latitude"],
                        item["longitude"],
                        item["violation_type"],
                        item["permitted_direction_deg"],
                        item["observed_direction_deg"],
                        item["angular_deviation_deg"],
                        item["consistent_frames"],
                        item["confidence"],
                        item["severity"],
                        item["status"],
                        item["evidence_path"],
                        json.dumps(item["trajectory"]),
                        now,
                        item["analysis_id"],
                    ),
                )
                item["id"] = int(cur.lastrowid)
                item["detected_at"] = now
                persisted.append(item)
            conn.commit()
        return persisted

    return events


def list_wrong_way_events(
    violation_type: str | None = None,
    road_segment_id: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    clauses: list[str] = []
    params: list[Any] = []
    if violation_type:
        clauses.append("violation_type = ?")
        params.append(violation_type)
    if road_segment_id:
        clauses.append("road_segment_id = ?")
        params.append(road_segment_id)
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""

    with get_db_connection() as conn:
        total = conn.execute(f"SELECT COUNT(*) FROM wrong_way_events {where_sql}", params).fetchone()[0]
        rows = conn.execute(
            f"SELECT * FROM wrong_way_events {where_sql} ORDER BY id DESC LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()
        repeat_rows = conn.execute(
            """
            SELECT road_segment_id, location_name, violation_type, COUNT(*) AS incident_count
            FROM wrong_way_events
            GROUP BY road_segment_id, location_name, violation_type
            ORDER BY incident_count DESC
            LIMIT 10
            """
        ).fetchall()

    items = []
    for row in rows:
        d = dict(row)
        d["trajectory"] = json.loads(d.pop("trajectory_json") or "{}")
        items.append(d)

    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": items,
        "repeated_hotspots": [dict(r) for r in repeat_rows],
    }
