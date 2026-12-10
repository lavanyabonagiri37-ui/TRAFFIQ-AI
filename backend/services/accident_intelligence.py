"""
MODULE 1: AI Accident and Incident Intelligence Service.
Detects suspected collisions, unexpected stops, unusual movements,
possible overturned vehicles, and road obstructions using temporal track analysis.
All automated detections start with status='suspected' until human verification.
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

DEFAULT_INCIDENT_RULES: dict[str, Any] = {
    "min_prior_speed_px_s": 35.0,
    "stop_speed_px_s": 8.0,
    "unexpected_stop_min_frames": 4,
    "collision_iou_threshold": 0.12,
    "collision_speed_drop_ratio": 0.45,
    "unusual_heading_jitter_deg": 45.0,
    "overturned_aspect_ratio_jump": 1.65,
    "obstruction_stationary_ratio": 0.85,
    "congestion_slow_fraction_threshold": 0.65,
}


def _box_iou(a: TrackObservation, b: TrackObservation) -> float:
    x1 = max(a.x1, b.x1)
    y1 = max(a.y1, b.y1)
    x2 = min(a.x2, b.x2)
    y2 = min(a.y2, b.y2)
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    if inter <= 0:
        return 0.0
    area_a = max(1.0, a.width * a.height)
    area_b = max(1.0, b.width * b.height)
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


def _summarize_window(obs_list: list[TrackObservation]) -> dict[str, Any]:
    if not obs_list:
        return {"frames": 0, "avg_speed_px_s": 0.0, "max_speed_px_s": 0.0, "headings": []}
    speeds = [round(o.speed_px_s, 2) for o in obs_list]
    headings = [round(o.heading_deg, 1) for o in obs_list if o.heading_deg is not None]
    return {
        "frames": len(obs_list),
        "time_start_sec": round(obs_list[0].time_sec, 2),
        "time_end_sec": round(obs_list[-1].time_sec, 2),
        "avg_speed_px_s": round(sum(speeds) / len(speeds), 2),
        "max_speed_px_s": round(max(speeds), 2),
        "headings": headings[:12],
    }


def _recommended_response(category: str, severity: str) -> str:
    if category == "potential_collision":
        return "Dispatch traffic response & ambulance standby; verify CCTV frame immediately and prepare lane diversion."
    if category == "overturned_vehicle_suspected":
        return "Priority human verification required; alert emergency medical & recovery crane if confirmed."
    if category == "road_obstruction":
        return "Inspect live feed for stalled object/debris; dispatch highway patrol clearance unit if verified."
    if category == "unexpected_stop":
        return "Verify whether vehicle is broken down in active lane; issue upstream congestion advisory."
    if severity in ("High", "Critical"):
        return "High-priority operator review required; monitor adjacent approaches for secondary collisions."
    return "Review evidence clip and confirm or dismiss suspected anomaly."


def _is_general_congestion_frame(
    frame_obs: list[TrackObservation],
    rules: dict[str, Any],
) -> bool:
    """Distinguish normal queue/congestion (most vehicles moving slowly) from isolated unexpected stops."""
    if len(frame_obs) < 3:
        return False
    slow = sum(1 for o in frame_obs if o.speed_px_s <= rules["stop_speed_px_s"] * 1.5)
    return (slow / len(frame_obs)) >= rules["congestion_slow_fraction_threshold"]


def detect_incidents_from_trajectories(
    traj: ExtractedTrajectories,
    camera_id: str = "CAM-VJA-01",
    road_segment_id: str | None = "AP-VJA-BENZ-E",
    location_name: str = "Benz Circle Corridor",
    latitude: float | None = 16.4974,
    longitude: float | None = 80.6540,
    rules_override: dict[str, Any] | None = None,
    analysis_id: int | None = None,
    persist: bool = True,
) -> list[dict[str, Any]]:
    """
    Analyze extracted vehicle tracks for collision patterns, unexpected stops,
    unusual maneuvers, overturned heuristics, and road obstructions.
    """
    rules = {**DEFAULT_INCIDENT_RULES, **(rules_override or {})}
    candidates: list[dict[str, Any]] = []
    seen_dedupe: set[str] = set()

    # Track moving vs stopped context per frame
    moving_tracks_present = any(
        o.speed_px_s >= rules["min_prior_speed_px_s"]
        for obs_list in traj.tracks.values()
        for o in obs_list
    )

    # 1. Potential vehicle collisions (pairwise IoU overlap + sharp post-overlap speed drop)
    sorted_frames = sorted(traj.frames_by_idx.keys())
    for f_idx in sorted_frames:
        obs_list = traj.frames_by_idx[f_idx]
        for i in range(len(obs_list)):
            for j in range(i + 1, len(obs_list)):
                a = obs_list[i]
                b = obs_list[j]
                if a.track_id == b.track_id:
                    continue
                iou = _box_iou(a, b)
                if iou < rules["collision_iou_threshold"]:
                    continue

                track_a = traj.tracks.get(a.track_id, [])
                track_b = traj.tracks.get(b.track_id, [])
                pre_a = [o for o in track_a if o.frame_idx <= f_idx]
                post_a = [o for o in track_a if o.frame_idx > f_idx]
                pre_b = [o for o in track_b if o.frame_idx <= f_idx]
                post_b = [o for o in track_b if o.frame_idx > f_idx]

                pre_speed_a = max((o.speed_px_s for o in pre_a[-4:]), default=0.0)
                pre_speed_b = max((o.speed_px_s for o in pre_b[-4:]), default=0.0)
                post_speed_a = min((o.speed_px_s for o in post_a[:3]), default=a.speed_px_s)
                post_speed_b = min((o.speed_px_s for o in post_b[:3]), default=b.speed_px_s)

                drop_a = (pre_speed_a - post_speed_a) / max(1.0, pre_speed_a) if pre_speed_a > 15 else 0.0
                drop_b = (pre_speed_b - post_speed_b) / max(1.0, pre_speed_b) if pre_speed_b > 15 else 0.0
                max_drop = max(drop_a, drop_b)

                if max(pre_speed_a, pre_speed_b) >= rules["min_prior_speed_px_s"] and max_drop >= rules["collision_speed_drop_ratio"]:
                    pair_low, pair_high = sorted([a.track_id, b.track_id])
                    dedupe_key = f"collision:{camera_id}:{traj.video_name}:{pair_low}-{pair_high}"
                    if dedupe_key in seen_dedupe:
                        continue
                    seen_dedupe.add(dedupe_key)

                    conf = min(0.95, round(0.55 + iou * 0.6 + max_drop * 0.25, 2))
                    severity = "Critical" if (iou >= 0.22 and max_drop >= 0.70) else "High"
                    uid = f"INC-{uuid.uuid4().hex[:8].upper()}"
                    ev_path = save_evidence_snapshot(
                        traj.saved_frames.get(f_idx),
                        "incident",
                        uid,
                        [
                            (a.x1, a.y1, a.x2, a.y2, f"#{a.track_id} {a.label}"),
                            (b.x1, b.y1, b.x2, b.y2, f"#{b.track_id} {b.label}"),
                        ],
                    )
                    candidates.append(
                        {
                            "incident_uid": uid,
                            "dedupe_key": dedupe_key,
                            "category": "potential_collision",
                            "title": f"Suspected collision between #{a.track_id} ({a.label}) and #{b.track_id} ({b.label})",
                            "description": (
                                f"Bounding box overlap IoU={iou:.2f} at frame {f_idx} followed by "
                                f"{int(max_drop * 100)}% deceleration drop."
                            ),
                            "camera_id": camera_id,
                            "road_segment_id": road_segment_id,
                            "location_name": location_name,
                            "latitude": latitude,
                            "longitude": longitude,
                            "severity": severity,
                            "confidence": conf,
                            "status": "suspected",
                            "evidence_path": ev_path,
                            "evidence_summary": {
                                "frame_idx": f_idx,
                                "time_sec": a.time_sec,
                                "iou": round(iou, 3),
                                "speed_drop_ratio": round(max_drop, 3),
                                "track_ids": [a.track_id, b.track_id],
                            },
                            "pre_event_summary": {"vehicle_a": _summarize_window(pre_a[-5:]), "vehicle_b": _summarize_window(pre_b[-5:])},
                            "post_event_summary": {"vehicle_a": _summarize_window(post_a[:5]), "vehicle_b": _summarize_window(post_b[:5])},
                            "recommended_response": _recommended_response("potential_collision", severity),
                            "analysis_id": analysis_id,
                        }
                    )

    # 2. Per-track temporal analysis: unexpected stop, unusual movement, overturned heuristic, road obstruction
    for tid, obs_list in traj.tracks.items():
        if len(obs_list) < 4:
            continue

        speeds = [o.speed_px_s for o in obs_list]
        moving_samples = [o for o in obs_list if o.speed_px_s >= rules["min_prior_speed_px_s"]]
        stopped_samples = [o for o in obs_list[1:] if o.speed_px_s <= rules["stop_speed_px_s"]]

        # 2a. Unexpected stop (moved fast earlier, then stopped abruptly while road is NOT congested)
        if moving_samples and len(stopped_samples) >= rules["unexpected_stop_min_frames"]:
            first_stop_idx = next(
                (idx for idx, o in enumerate(obs_list) if idx > 0 and o.speed_px_s <= rules["stop_speed_px_s"]),
                None,
            )
            if first_stop_idx is not None and any(o.speed_px_s >= rules["min_prior_speed_px_s"] for o in obs_list[:first_stop_idx]):
                stop_obs = obs_list[first_stop_idx]
                frame_peers = traj.frames_by_idx.get(stop_obs.frame_idx, [])
                if not _is_general_congestion_frame(frame_peers, rules):
                    dedupe_key = f"stop:{camera_id}:{traj.video_name}:{tid}"
                    if dedupe_key not in seen_dedupe:
                        seen_dedupe.add(dedupe_key)
                        uid = f"INC-{uuid.uuid4().hex[:8].upper()}"
                        severity = "Medium" if len(stopped_samples) < 8 else "High"
                        conf = round(min(0.88, 0.50 + 0.04 * len(stopped_samples)), 2)
                        ev_path = save_evidence_snapshot(
                            traj.saved_frames.get(stop_obs.frame_idx),
                            "incident",
                            uid,
                            [(stop_obs.x1, stop_obs.y1, stop_obs.x2, stop_obs.y2, f"STOP #{tid} {stop_obs.label}")],
                        )
                        candidates.append(
                            {
                                "incident_uid": uid,
                                "dedupe_key": dedupe_key,
                                "category": "unexpected_stop",
                                "title": f"Vehicle #{tid} ({obs_list[0].label}) stopped unexpectedly",
                                "description": (
                                    f"Track #{tid} decelerated from {max(speeds[:first_stop_idx]):.1f} px/s to "
                                    f"<= {rules['stop_speed_px_s']} px/s for {len(stopped_samples)} sampled frames outside queue congestion."
                                ),
                                "camera_id": camera_id,
                                "road_segment_id": road_segment_id,
                                "location_name": location_name,
                                "latitude": latitude,
                                "longitude": longitude,
                                "severity": severity,
                                "confidence": conf,
                                "status": "suspected",
                                "evidence_path": ev_path,
                                "evidence_summary": {
                                    "frame_idx": stop_obs.frame_idx,
                                    "stopped_frames": len(stopped_samples),
                                    "track_id": tid,
                                },
                                "pre_event_summary": _summarize_window(obs_list[:first_stop_idx]),
                                "post_event_summary": _summarize_window(obs_list[first_stop_idx:]),
                                "recommended_response": _recommended_response("unexpected_stop", severity),
                                "analysis_id": analysis_id,
                            }
                        )

        # 2b. Overturned vehicle visual heuristic (aspect ratio widens significantly + abrupt stop)
        ratios = [o.aspect_ratio for o in obs_list]
        if min(ratios) > 0 and (max(ratios) / min(ratios)) >= rules["overturned_aspect_ratio_jump"] and stopped_samples:
            peak_obs = max(obs_list, key=lambda o: o.aspect_ratio)
            dedupe_key = f"overturn:{camera_id}:{traj.video_name}:{tid}"
            if dedupe_key not in seen_dedupe:
                seen_dedupe.add(dedupe_key)
                uid = f"INC-{uuid.uuid4().hex[:8].upper()}"
                ev_path = save_evidence_snapshot(
                    traj.saved_frames.get(peak_obs.frame_idx),
                    "incident",
                    uid,
                    [(peak_obs.x1, peak_obs.y1, peak_obs.x2, peak_obs.y2, f"OVERTURN? #{tid}")],
                )
                candidates.append(
                    {
                        "incident_uid": uid,
                        "dedupe_key": dedupe_key,
                        "category": "overturned_vehicle_suspected",
                        "title": f"Possible overturned vehicle #{tid} ({peak_obs.label})",
                        "description": (
                            f"Bounding-box aspect ratio shifted from {min(ratios):.2f} to {max(ratios):.2f} "
                            f"accompanied by stationary state (visual heuristic — requires verification)."
                        ),
                        "camera_id": camera_id,
                        "road_segment_id": road_segment_id,
                        "location_name": location_name,
                        "latitude": latitude,
                        "longitude": longitude,
                        "severity": "Critical",
                        "confidence": 0.62,
                        "status": "suspected",
                        "evidence_path": ev_path,
                        "evidence_summary": {
                            "frame_idx": peak_obs.frame_idx,
                            "aspect_ratio_min": round(min(ratios), 2),
                            "aspect_ratio_max": round(max(ratios), 2),
                            "track_id": tid,
                        },
                        "pre_event_summary": _summarize_window(obs_list[: len(obs_list) // 2]),
                        "post_event_summary": _summarize_window(obs_list[len(obs_list) // 2 :]),
                        "recommended_response": _recommended_response("overturned_vehicle_suspected", "Critical"),
                        "analysis_id": analysis_id,
                    }
                )

        # 2c. Unusual / erratic vehicle movement (repeated sharp heading swings)
        sharp_turns = [o for o in obs_list if o.heading_change_deg >= rules["unusual_heading_jitter_deg"] and o.speed_px_s >= 15.0]
        if len(sharp_turns) >= 2:
            pivot = sharp_turns[0]
            dedupe_key = f"unusual:{camera_id}:{traj.video_name}:{tid}"
            if dedupe_key not in seen_dedupe:
                seen_dedupe.add(dedupe_key)
                uid = f"INC-{uuid.uuid4().hex[:8].upper()}"
                ev_path = save_evidence_snapshot(
                    traj.saved_frames.get(pivot.frame_idx),
                    "incident",
                    uid,
                    [(pivot.x1, pivot.y1, pivot.x2, pivot.y2, f"SWERVE #{tid}")],
                )
                candidates.append(
                    {
                        "incident_uid": uid,
                        "dedupe_key": dedupe_key,
                        "category": "unusual_movement",
                        "title": f"Erratic movement / swerving detected on #{tid} ({pivot.label})",
                        "description": (
                            f"Track #{tid} exhibited {len(sharp_turns)} abrupt directional changes >= "
                            f"{rules['unusual_heading_jitter_deg']}° while moving."
                        ),
                        "camera_id": camera_id,
                        "road_segment_id": road_segment_id,
                        "location_name": location_name,
                        "latitude": latitude,
                        "longitude": longitude,
                        "severity": "Medium",
                        "confidence": round(min(0.85, 0.52 + 0.08 * len(sharp_turns)), 2),
                        "status": "suspected",
                        "evidence_path": ev_path,
                        "evidence_summary": {
                            "frame_idx": pivot.frame_idx,
                            "sharp_turn_events": len(sharp_turns),
                            "max_heading_delta_deg": round(max(o.heading_change_deg for o in sharp_turns), 1),
                            "track_id": tid,
                        },
                        "pre_event_summary": _summarize_window(obs_list[:3]),
                        "post_event_summary": _summarize_window(obs_list[-3:]),
                        "recommended_response": _recommended_response("unusual_movement", "Medium"),
                        "analysis_id": analysis_id,
                    }
                )

        # 2d. Road obstruction (stationary for >= 85% of observations while other vehicles move)
        stationary_ratio = len(stopped_samples) / max(1, len(obs_list) - 1)
        if not moving_samples and len(obs_list) >= 6:
            # No moving vehicles in whole clip -> likely congestion or parked lot, skip obstruction alert
            continue
        if moving_tracks_present and not moving_samples and len(obs_list) >= 6 and stationary_ratio >= rules["obstruction_stationary_ratio"]:
            first_o = obs_list[0]
            dedupe_key = f"obstruction:{camera_id}:{traj.video_name}:{tid}"
            if dedupe_key not in seen_dedupe:
                seen_dedupe.add(dedupe_key)
                uid = f"INC-{uuid.uuid4().hex[:8].upper()}"
                ev_path = save_evidence_snapshot(
                    traj.saved_frames.get(first_o.frame_idx),
                    "incident",
                    uid,
                    [(first_o.x1, first_o.y1, first_o.x2, first_o.y2, f"OBSTRUCTION #{tid}")],
                )
                candidates.append(
                    {
                        "incident_uid": uid,
                        "dedupe_key": dedupe_key,
                        "category": "road_obstruction",
                        "title": f"Stationary road obstruction #{tid} ({first_o.label}) with active surrounding flow",
                        "description": (
                            f"Object #{tid} remained stationary ({int(stationary_ratio * 100)}% of frames) "
                            f"while surrounding traffic moved actively."
                        ),
                        "camera_id": camera_id,
                        "road_segment_id": road_segment_id,
                        "location_name": location_name,
                        "latitude": latitude,
                        "longitude": longitude,
                        "severity": "Medium",
                        "confidence": 0.72,
                        "status": "suspected",
                        "evidence_path": ev_path,
                        "evidence_summary": {
                            "frame_idx": first_o.frame_idx,
                            "stationary_ratio": round(stationary_ratio, 2),
                            "track_id": tid,
                        },
                        "pre_event_summary": _summarize_window(obs_list[:3]),
                        "post_event_summary": _summarize_window(obs_list[-3:]),
                        "recommended_response": _recommended_response("road_obstruction", "Medium"),
                        "analysis_id": analysis_id,
                    }
                )

    if persist and candidates:
        now = utc_now_iso()
        persisted: list[dict[str, Any]] = []
        with get_db_connection() as conn:
            for item in candidates:
                existing = conn.execute(
                    "SELECT id, incident_uid, status FROM incidents WHERE dedupe_key = ?",
                    (item["dedupe_key"],),
                ).fetchone()
                if existing:
                    item["id"] = existing["id"]
                    item["incident_uid"] = existing["incident_uid"]
                    item["status"] = existing["status"]
                    item["detected_at"] = now
                    persisted.append(item)
                    continue

                cur = conn.execute(
                    """
                    INSERT INTO incidents (
                        incident_uid, dedupe_key, category, title, description,
                        camera_id, road_segment_id, location_name, latitude, longitude,
                        severity, confidence, status, evidence_path,
                        evidence_summary_json, pre_event_summary_json, post_event_summary_json,
                        recommended_response, detected_at, updated_at, analysis_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item["incident_uid"],
                        item["dedupe_key"],
                        item["category"],
                        item["title"],
                        item["description"],
                        item["camera_id"],
                        item["road_segment_id"],
                        item["location_name"],
                        item["latitude"],
                        item["longitude"],
                        item["severity"],
                        item["confidence"],
                        item["status"],
                        item["evidence_path"],
                        json.dumps(item["evidence_summary"]),
                        json.dumps(item["pre_event_summary"]),
                        json.dumps(item["post_event_summary"]),
                        item["recommended_response"],
                        now,
                        now,
                        item["analysis_id"],
                    ),
                )
                item["id"] = int(cur.lastrowid)
                item["detected_at"] = now
                persisted.append(item)
            conn.commit()
        return persisted

    return candidates


def list_incidents(
    status: str | None = None,
    severity: str | None = None,
    category: str | None = None,
    camera_id: str | None = None,
    search: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    clauses: list[str] = []
    params: list[Any] = []
    if status:
        clauses.append("status = ?")
        params.append(status)
    if severity:
        clauses.append("severity = ?")
        params.append(severity)
    if category:
        clauses.append("category = ?")
        params.append(category)
    if camera_id:
        clauses.append("camera_id = ?")
        params.append(camera_id)
    if search:
        clauses.append("(title LIKE ? OR description LIKE ? OR location_name LIKE ? OR incident_uid LIKE ?)")
        like = f"%{search}%"
        params.extend([like, like, like, like])

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with get_db_connection() as conn:
        total = conn.execute(f"SELECT COUNT(*) FROM incidents {where_sql}", params).fetchone()[0]
        rows = conn.execute(
            f"""
            SELECT * FROM incidents {where_sql}
            ORDER BY id DESC
            LIMIT ? OFFSET ?
            """,
            [*params, limit, offset],
        ).fetchall()

    items = []
    for row in rows:
        d = dict(row)
        d["evidence_summary"] = json.loads(d.pop("evidence_summary_json") or "{}")
        d["pre_event_summary"] = json.loads(d.pop("pre_event_summary_json") or "{}")
        d["post_event_summary"] = json.loads(d.pop("post_event_summary_json") or "{}")
        items.append(d)

    return {"total": total, "limit": limit, "offset": offset, "items": items}


def verify_incident(
    incident_uid: str,
    new_status: str,
    verified_by: str = "operator",
    notes: str = "",
) -> dict[str, Any] | None:
    allowed = {"suspected", "verified", "dismissed", "resolved"}
    if new_status not in allowed:
        raise ValueError(f"Invalid verification status '{new_status}'. Allowed: {sorted(allowed)}")

    now = utc_now_iso()
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT * FROM incidents WHERE incident_uid = ?",
            (incident_uid,),
        ).fetchone()
        if not row:
            return None

        prev_status = row["status"]
        conn.execute(
            "UPDATE incidents SET status = ?, updated_at = ? WHERE incident_uid = ?",
            (new_status, now, incident_uid),
        )
        conn.execute(
            """
            INSERT INTO verification_records (
                entity_type, entity_id, previous_status, new_status, verified_by, notes, verified_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            ("incident", incident_uid, prev_status, new_status, verified_by, notes, now),
        )
        conn.commit()
        updated = conn.execute(
            "SELECT * FROM incidents WHERE incident_uid = ?",
            (incident_uid,),
        ).fetchone()

    d = dict(updated)
    d["evidence_summary"] = json.loads(d.pop("evidence_summary_json") or "{}")
    d["pre_event_summary"] = json.loads(d.pop("pre_event_summary_json") or "{}")
    d["post_event_summary"] = json.loads(d.pop("post_event_summary_json") or "{}")
    return d
