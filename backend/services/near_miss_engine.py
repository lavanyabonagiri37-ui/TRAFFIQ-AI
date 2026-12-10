"""
MODULE 2: Near-Miss Accident Prediction Engine.
Computes Time to Collision (TTC), Post-Encroachment Time (PET), relative velocity,
trajectory overlap, sudden braking, abrupt turns, and composite risk score.
Clearly tags uncalibrated metrics when camera calibration is absent.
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
    save_evidence_snapshot,
)


def classify_risk_category(score: float) -> str:
    if score >= 80.0:
        return "Critical Risk"
    if score >= 60.0:
        return "High Risk"
    if score >= 35.0:
        return "Moderate Risk"
    return "Low Risk"


def _segments_intersect(
    p1: tuple[float, float],
    p2: tuple[float, float],
    q1: tuple[float, float],
    q2: tuple[float, float],
) -> tuple[float, float] | None:
    """Return intersection point of 2D line segments p1-p2 and q1-q2 if they cross."""
    x1, y1 = p1
    x2, y2 = p2
    x3, y3 = q1
    x4, y4 = q2
    denom = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
    if abs(denom) < 1e-6:
        return None
    t = ((x1 - x3) * (y3 - y4) - (y1 - y3) * (x3 - x4)) / denom
    u = -((x1 - x2) * (y1 - y3) - (y1 - y2) * (x1 - x3)) / denom
    if 0.0 <= t <= 1.0 and 0.0 <= u <= 1.0:
        return (x1 + t * (x2 - x1), y1 + t * (y2 - y1))
    return None


def _estimate_pet(track_a: list[TrackObservation], track_b: list[TrackObservation]) -> tuple[float | None, float]:
    """
    Estimate Post-Encroachment Time (PET) and trajectory overlap score [0, 1]
    by checking crossing or near-overlapping trajectory segments.
    """
    best_pet: float | None = None
    overlap_hits = 0
    total_checks = 0

    for i in range(1, len(track_a)):
        p1 = (track_a[i - 1].cx, track_a[i - 1].cy)
        p2 = (track_a[i].cx, track_a[i].cy)
        for j in range(1, len(track_b)):
            q1 = (track_b[j - 1].cx, track_b[j - 1].cy)
            q2 = (track_b[j].cx, track_b[j].cy)
            total_checks += 1
            cross = _segments_intersect(p1, p2, q1, q2)
            if cross is not None:
                overlap_hits += 1
                pet = abs(track_a[i].time_sec - track_b[j].time_sec)
                if best_pet is None or pet < best_pet:
                    best_pet = pet
            else:
                dist = math.hypot(track_a[i].cx - track_b[j].cx, track_a[i].cy - track_b[j].cy)
                avg_dim = 0.5 * (track_a[i].width + track_b[j].width)
                if dist <= max(28.0, avg_dim * 0.75):
                    overlap_hits += 1
                    pet = abs(track_a[i].time_sec - track_b[j].time_sec)
                    if best_pet is None or pet < best_pet:
                        best_pet = pet

    overlap_ratio = min(1.0, overlap_hits / max(1, min(len(track_a), len(track_b))))
    return (round(best_pet, 2) if best_pet is not None else None), round(overlap_ratio, 3)


def analyze_near_misses(
    traj: ExtractedTrajectories,
    camera_id: str = "CAM-VJA-01",
    road_segment_id: str | None = "AP-VJA-BENZ-E",
    location_name: str = "Benz Circle Corridor",
    latitude: float | None = 16.4974,
    longitude: float | None = 80.6540,
    calibration_px_per_meter: float | None = None,
    analysis_id: int | None = None,
    persist: bool = True,
) -> list[dict[str, Any]]:
    """
    Evaluate pairwise vehicle-vehicle and pedestrian-vehicle interactions for near-miss risks.
    """
    calibrated = calibration_px_per_meter is not None and calibration_px_per_meter > 0
    events: list[dict[str, Any]] = []
    evaluated_pairs: set[tuple[int, int]] = set()

    # Pre-check per-track sudden braking / abrupt turn indicators
    braking_tracks: set[int] = set()
    abrupt_turn_tracks: set[int] = set()
    for tid, obs_list in traj.tracks.items():
        if any(o.accel_px_s2 <= -45.0 for o in obs_list):
            braking_tracks.add(tid)
        if any(o.heading_change_deg >= 40.0 and o.speed_px_s >= 15.0 for o in obs_list):
            abrupt_turn_tracks.add(tid)

    for f_idx in sorted(traj.frames_by_idx.keys()):
        obs_list = traj.frames_by_idx[f_idx]
        for i in range(len(obs_list)):
            for j in range(i + 1, len(obs_list)):
                a = obs_list[i]
                b = obs_list[j]
                if a.track_id == b.track_id:
                    continue
                pair_key = tuple(sorted((a.track_id, b.track_id)))
                if pair_key in evaluated_pairs:
                    continue

                dx = b.cx - a.cx
                dy = b.cy - a.cy
                center_dist = math.hypot(dx, dy)
                proximity_limit = max(140.0, 1.8 * (a.width + b.width))
                if center_dist > proximity_limit:
                    continue

                # Relative velocity along line of sight (closing speed)
                rvx = a.vx_px_s - b.vx_px_s
                rvy = a.vy_px_s - b.vy_px_s
                rel_speed_px_s = math.hypot(rvx, rvy)
                ux, uy = (dx / center_dist, dy / center_dist) if center_dist > 1e-3 else (0.0, 0.0)
                closing_speed = rvx * ux + rvy * uy

                if closing_speed <= 10.0 and center_dist > 0.85 * (a.width + b.width):
                    continue

                # Edge-to-edge gap approximation for TTC
                effective_gap = max(1.0, center_dist - 0.35 * (a.width + b.width))
                ttc = round(effective_gap / closing_speed, 2) if closing_speed > 5.0 else None
                if ttc is not None and ttc > 8.0:
                    continue

                track_a = traj.tracks.get(a.track_id, [])
                track_b = traj.tracks.get(b.track_id, [])
                pet, overlap_score = _estimate_pet(track_a, track_b)

                is_ped_conflict = "person" in (a.label, b.label) or "pedestrian" in (a.label, b.label)
                interaction_type = "pedestrian_vehicle_conflict" if is_ped_conflict else "vehicle_vehicle_conflict"
                sudden_braking = int(a.track_id in braking_tracks or b.track_id in braking_tracks)
                abrupt_turn = int(a.track_id in abrupt_turn_tracks or b.track_id in abrupt_turn_tracks)

                # Composite risk score [0, 100]
                score = 20.0
                if ttc is not None:
                    score += max(0.0, (4.0 - min(ttc, 4.0)) * 14.0)
                if pet is not None:
                    score += max(0.0, (2.5 - min(pet, 2.5)) * 10.0)
                score += min(18.0, overlap_score * 25.0)
                score += 10.0 if sudden_braking else 0.0
                score += 8.0 if abrupt_turn else 0.0
                score += 12.0 if is_ped_conflict else 0.0
                score = round(min(99.0, max(5.0, score)), 1)

                if score < 30.0:
                    continue

                evaluated_pairs.add(pair_key)
                risk_cat = classify_risk_category(score)
                rel_vel_kmh = (
                    round((rel_speed_px_s / calibration_px_per_meter) * 3.6, 2)
                    if calibrated
                    else None
                )

                uid = f"NM-{uuid.uuid4().hex[:8].upper()}"
                dedupe_key = f"nearmiss:{camera_id}:{traj.video_name}:{pair_key[0]}-{pair_key[1]}"
                ev_path = save_evidence_snapshot(
                    traj.saved_frames.get(f_idx),
                    "nearmiss",
                    uid,
                    [
                        (a.x1, a.y1, a.x2, a.y2, f"#{a.track_id} {a.label}"),
                        (b.x1, b.y1, b.x2, b.y2, f"#{b.track_id} {b.label} TTC={ttc if ttc is not None else 'n/a'}s"),
                    ],
                )
                trajectory_payload = {
                    "frame_idx": f_idx,
                    "calibrated": calibrated,
                    "measurement_note": (
                        "Calibrated speed/TTC using camera px/m scale."
                        if calibrated
                        else "Uncalibrated image-space estimate (px/s & approximate TTC; requires camera homography calibration for physical km/h)."
                    ),
                    "track_a_points": [[round(o.cx, 1), round(o.cy, 1), o.time_sec] for o in track_a[-12:]],
                    "track_b_points": [[round(o.cx, 1), round(o.cy, 1), o.time_sec] for o in track_b[-12:]],
                }
                events.append(
                    {
                        "event_uid": uid,
                        "dedupe_key": dedupe_key,
                        "camera_id": camera_id,
                        "road_segment_id": road_segment_id,
                        "location_name": location_name,
                        "latitude": latitude,
                        "longitude": longitude,
                        "track_id_a": a.track_id,
                        "track_id_b": b.track_id,
                        "object_type_a": a.label,
                        "object_type_b": b.label,
                        "interaction_type": interaction_type,
                        "ttc_seconds": ttc,
                        "pet_seconds": pet,
                        "relative_velocity_px_s": round(rel_speed_px_s, 2),
                        "relative_velocity_kmh": rel_vel_kmh,
                        "trajectory_overlap": overlap_score,
                        "sudden_braking_detected": bool(sudden_braking),
                        "abrupt_turn_detected": bool(abrupt_turn),
                        "risk_score": score,
                        "risk_category": risk_cat,
                        "calibrated": calibrated,
                        "evidence_path": ev_path,
                        "trajectory": trajectory_payload,
                        "analysis_id": analysis_id,
                    }
                )

    if persist and events:
        now = utc_now_iso()
        persisted: list[dict[str, Any]] = []
        with get_db_connection() as conn:
            for item in events:
                existing = conn.execute(
                    "SELECT id, event_uid FROM near_miss_events WHERE dedupe_key = ?",
                    (item["dedupe_key"],),
                ).fetchone()
                if existing:
                    item["id"] = existing["id"]
                    item["event_uid"] = existing["event_uid"]
                    item["detected_at"] = now
                    persisted.append(item)
                    continue
                cur = conn.execute(
                    """
                    INSERT INTO near_miss_events (
                        event_uid, dedupe_key, camera_id, road_segment_id, location_name,
                        latitude, longitude, track_id_a, track_id_b, object_type_a, object_type_b,
                        interaction_type, ttc_seconds, pet_seconds, relative_velocity_px_s,
                        relative_velocity_kmh, trajectory_overlap, sudden_braking_detected,
                        abrupt_turn_detected, risk_score, risk_category, calibrated,
                        evidence_path, trajectory_json, detected_at, analysis_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item["event_uid"],
                        item["dedupe_key"],
                        item["camera_id"],
                        item["road_segment_id"],
                        item["location_name"],
                        item["latitude"],
                        item["longitude"],
                        item["track_id_a"],
                        item["track_id_b"],
                        item["object_type_a"],
                        item["object_type_b"],
                        item["interaction_type"],
                        item["ttc_seconds"],
                        item["pet_seconds"],
                        item["relative_velocity_px_s"],
                        item["relative_velocity_kmh"],
                        item["trajectory_overlap"],
                        int(item["sudden_braking_detected"]),
                        int(item["abrupt_turn_detected"]),
                        item["risk_score"],
                        item["risk_category"],
                        int(item["calibrated"]),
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


def list_near_misses(
    risk_category: str | None = None,
    interaction_type: str | None = None,
    road_segment_id: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    clauses: list[str] = []
    params: list[Any] = []
    if risk_category:
        clauses.append("risk_category = ?")
        params.append(risk_category)
    if interaction_type:
        clauses.append("interaction_type = ?")
        params.append(interaction_type)
    if road_segment_id:
        clauses.append("road_segment_id = ?")
        params.append(road_segment_id)

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with get_db_connection() as conn:
        total = conn.execute(f"SELECT COUNT(*) FROM near_miss_events {where_sql}", params).fetchone()[0]
        rows = conn.execute(
            f"""
            SELECT * FROM near_miss_events {where_sql}
            ORDER BY risk_score DESC, id DESC
            LIMIT ? OFFSET ?
            """,
            [*params, limit, offset],
        ).fetchall()

        dist_rows = conn.execute(
            """
            SELECT risk_category, COUNT(*) AS count
            FROM near_miss_events
            GROUP BY risk_category
            """
        ).fetchall()

        hotspot_rows = conn.execute(
            """
            SELECT road_segment_id, location_name, COUNT(*) AS event_count,
                   ROUND(AVG(risk_score), 1) AS avg_risk_score,
                   MAX(risk_score) AS max_risk_score
            FROM near_miss_events
            GROUP BY road_segment_id, location_name
            ORDER BY avg_risk_score DESC, event_count DESC
            LIMIT 10
            """
        ).fetchall()

    items = []
    for row in rows:
        d = dict(row)
        d["calibrated"] = bool(d["calibrated"])
        d["sudden_braking_detected"] = bool(d["sudden_braking_detected"])
        d["abrupt_turn_detected"] = bool(d["abrupt_turn_detected"])
        d["trajectory"] = json.loads(d.pop("trajectory_json") or "{}")
        items.append(d)

    distribution = {r["risk_category"]: r["count"] for r in dist_rows}
    hotspots = [dict(r) for r in hotspot_rows]
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": items,
        "risk_distribution": distribution,
        "high_risk_locations": hotspots,
    }
