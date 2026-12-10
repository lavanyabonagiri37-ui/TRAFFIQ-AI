"""
MODULE 3: Emergency Vehicle Priority and Green Corridor Service.
Identifies emergency vehicles (ambulance, fire engine, other emergency response),
computes congestion-aware alternative routes via Dijkstra over road segments,
estimates travel-time differences, and produces SIMULATED signal-priority recommendations.

SAFETY NOTICE:
- Does NOT control real traffic signals.
- All signal-priority outputs are simulations/recommendations only.
- Requires human verification (`verification_status='verified'`) before operational action.
"""

from __future__ import annotations

import heapq
import json
import math
import uuid
from typing import Any

import cv2
import numpy as np

from db import get_db_connection, utc_now_iso
from services.cv_trajectory_analyzer import ExtractedTrajectories, TrackObservation, save_evidence_snapshot

DIRECT_EMERGENCY_LABELS = {
    "ambulance": "ambulance",
    "fire_truck": "fire_truck",
    "fire engine": "fire_truck",
    "emergency": "other_emergency",
    "police": "other_emergency",
}

CONGESTION_SPEED_FACTOR = {
    "Low": 1.0,
    "Moderate": 0.68,
    "High": 0.40,
}


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def _emergency_visual_heuristic(frame: np.ndarray | None, obs: TrackObservation) -> tuple[str | None, float, str]:
    """
    Evaluate whether a tracked vehicle matches emergency visual cues:
    1) Direct YOLO emergency class label (if model supports it).
    2) Configurable HSV beacon/body color heuristic on large vehicles (van/bus/truck)
       for red/white/blue high-saturation beacon regions (prototype heuristic).
    """
    if obs.label in DIRECT_EMERGENCY_LABELS:
        return DIRECT_EMERGENCY_LABELS[obs.label], min(0.95, obs.conf), "yolo_class"

    if frame is None or obs.label not in {"truck", "bus", "van"}:
        return None, 0.0, "none"

    h_img, w_img = frame.shape[:2]
    x1 = max(0, int(obs.x1))
    y1 = max(0, int(obs.y1))
    x2 = min(w_img, int(obs.x2))
    y2 = min(h_img, int(obs.y2))
    if (x2 - x1) < 28 or (y2 - y1) < 20:
        return None, 0.0, "none"

    roi = frame[y1:y2, x1:x2]
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    # Check top 30% of vehicle crop for emergency beacon / high-contrast red/blue light bar
    top_hsv = hsv[: max(4, int(roi.shape[0] * 0.3)), :]
    red_mask_1 = cv2.inRange(top_hsv, (0, 140, 140), (10, 255, 255))
    red_mask_2 = cv2.inRange(top_hsv, (170, 140, 140), (180, 255, 255))
    blue_mask = cv2.inRange(top_hsv, (95, 140, 140), (130, 255, 255))
    white_body = cv2.inRange(hsv, (0, 0, 195), (180, 45, 255))

    red_ratio = float(np.count_nonzero(red_mask_1 | red_mask_2)) / max(1, top_hsv.shape[0] * top_hsv.shape[1])
    blue_ratio = float(np.count_nonzero(blue_mask)) / max(1, top_hsv.shape[0] * top_hsv.shape[1])
    white_ratio = float(np.count_nonzero(white_body)) / max(1, roi.shape[0] * roi.shape[1])

    if red_ratio >= 0.08 and white_ratio >= 0.35:
        return "ambulance", 0.58, "hsv_beacon_white_body_heuristic"
    if red_ratio >= 0.22 and obs.label == "truck":
        return "fire_truck", 0.56, "hsv_red_truck_heuristic"
    if (red_ratio + blue_ratio) >= 0.14:
        return "other_emergency", 0.54, "hsv_beacon_heuristic"
    return None, 0.0, "none"


def _load_road_graph(segment_congestion: dict[str, str] | None = None) -> tuple[dict[str, dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    """Build directed/undirected road graph from road_segments table."""
    cong_map = segment_congestion or {}
    nodes: dict[str, dict[str, Any]] = {}
    adj: dict[str, list[dict[str, Any]]] = {}

    with get_db_connection() as conn:
        rows = conn.execute("SELECT * FROM road_segments").fetchall()

    for r in rows:
        meta = json.loads(r["metadata_json"] or "{}")
        n_from = meta.get("node_from") or f"{r['segment_id']}_START"
        n_to = meta.get("node_to") or f"{r['segment_id']}_END"
        nodes[n_from] = {"node": n_from, "lat": r["start_lat"], "lon": r["start_lon"], "label": meta.get("junction", r["name"])}
        nodes[n_to] = {"node": n_to, "lat": r["end_lat"], "lon": r["end_lon"], "label": r["name"]}

        dist_km = max(0.3, _haversine_km(r["start_lat"], r["start_lon"], r["end_lat"], r["end_lon"]))
        cong = cong_map.get(r["segment_id"], "Moderate")
        speed_factor = CONGESTION_SPEED_FACTOR.get(cong, 0.7)
        eff_speed = max(10.0, float(r["speed_limit_kmh"]) * speed_factor)
        baseline_min = (dist_km / eff_speed) * 60.0
        priority_min = (dist_km / max(eff_speed, float(r["speed_limit_kmh"]) * 0.92)) * 60.0

        edge = {
            "segment_id": r["segment_id"],
            "name": r["name"],
            "road_code": r["road_code"],
            "from_node": n_from,
            "to_node": n_to,
            "start_lat": r["start_lat"],
            "start_lon": r["start_lon"],
            "end_lat": r["end_lat"],
            "end_lon": r["end_lon"],
            "distance_km": round(dist_km, 2),
            "congestion_level": cong,
            "baseline_min": round(baseline_min, 2),
            "priority_min": round(priority_min, 2),
            "speed_limit_kmh": r["speed_limit_kmh"],
        }
        adj.setdefault(n_from, []).append(edge)
        if not r["one_way"]:
            rev = dict(edge)
            rev["from_node"] = n_to
            rev["to_node"] = n_from
            rev["start_lat"], rev["start_lon"], rev["end_lat"], rev["end_lon"] = (
                edge["end_lat"],
                edge["end_lon"],
                edge["start_lat"],
                edge["start_lon"],
            )
            adj.setdefault(n_to, []).append(rev)

    return nodes, adj


def _nearest_node(nodes: dict[str, dict[str, Any]], lat: float, lon: float) -> str | None:
    if not nodes:
        return None
    return min(nodes.keys(), key=lambda nid: _haversine_km(lat, lon, nodes[nid]["lat"], nodes[nid]["lon"]))


def _dijkstra_path(
    adj: dict[str, list[dict[str, Any]]],
    start_node: str,
    end_node: str,
    weight_key: str = "priority_min",
) -> list[dict[str, Any]]:
    if start_node == end_node:
        return []
    pq: list[tuple[float, str, list[dict[str, Any]]]] = [(0.0, start_node, [])]
    best: dict[str, float] = {start_node: 0.0}
    while pq:
        cost, cur, path = heapq.heappop(pq)
        if cur == end_node:
            return path
        if cost > best.get(cur, float("inf")):
            continue
        for edge in adj.get(cur, []):
            nxt = edge["to_node"]
            ncost = cost + float(edge[weight_key])
            if ncost < best.get(nxt, float("inf")):
                best[nxt] = ncost
                heapq.heappush(pq, (ncost, nxt, [*path, edge]))
    return []


def compute_green_corridor_plan(
    current_lat: float,
    current_lon: float,
    destination_lat: float,
    destination_lon: float,
    segment_congestion: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Calculate congestion-aware corridor route, alternative route, ETA delta, and simulated signal recs."""
    nodes, adj = _load_road_graph(segment_congestion)
    start_node = _nearest_node(nodes, current_lat, current_lon)
    end_node = _nearest_node(nodes, destination_lat, destination_lon)

    edges: list[dict[str, Any]] = []
    if start_node and end_node:
        edges = _dijkstra_path(adj, start_node, end_node, weight_key="priority_min")

    if not edges:
        dist_km = max(0.5, _haversine_km(current_lat, current_lon, destination_lat, destination_lon))
        baseline_min = round((dist_km / 24.0) * 60.0, 2)
        priority_min = round((dist_km / 42.0) * 60.0, 2)
        waypoints = [[current_lat, current_lon], [destination_lat, destination_lon]]
        signal_recs = [
            {
                "intersection": "Primary Corridor Junction",
                "action": "SIMULATED_PREEMPTION_RECOMMENDATION",
                "recommended_green_extension_sec": 20,
                "simulation_only": True,
                "note": "Recommendation only — requires operator verification and authorized signal controller integration.",
            }
        ]
        return {
            "route_segments": [],
            "waypoints": waypoints,
            "congestion_level": "Moderate",
            "baseline_eta_min": baseline_min,
            "priority_eta_min": priority_min,
            "time_saved_min": round(max(0.0, baseline_min - priority_min), 2),
            "signal_recommendations": signal_recs,
            "alternative_route": None,
        }

    baseline_eta = round(sum(e["baseline_min"] for e in edges), 2)
    priority_eta = round(sum(e["priority_min"] for e in edges), 2)
    time_saved = round(max(0.0, baseline_eta - priority_eta), 2)
    waypoints = [[current_lat, current_lon]]
    for e in edges:
        waypoints.append([e["start_lat"], e["start_lon"]])
        waypoints.append([e["end_lat"], e["end_lon"]])
    waypoints.append([destination_lat, destination_lon])

    congs = [e["congestion_level"] for e in edges]
    overall_cong = "High" if "High" in congs else ("Moderate" if "Moderate" in congs else "Low")

    signal_recs = [
        {
            "segment_id": e["segment_id"],
            "intersection": e["name"],
            "action": "SIMULATED_GREEN_CORRIDOR_HOLD",
            "recommended_green_extension_sec": 25 if e["congestion_level"] == "High" else 15,
            "simulation_only": True,
            "note": "Simulated recommendation only — live traffic lights are NOT modified.",
        }
        for e in edges
    ]

    # Compute an alternative route by penalizing first edge if possible
    alt_edges = []
    if len(edges) >= 1:
        penalized_adj = {k: [dict(edge) for edge in v] for k, v in adj.items()}
        first_seg = edges[0]["segment_id"]
        for elist in penalized_adj.values():
            for e in elist:
                if e["segment_id"] == first_seg:
                    e["priority_min"] *= 3.5
        alt_edges = _dijkstra_path(penalized_adj, start_node, end_node, weight_key="priority_min")

    alternative = None
    if alt_edges and [e["segment_id"] for e in alt_edges] != [e["segment_id"] for e in edges]:
        alternative = {
            "segment_ids": [e["segment_id"] for e in alt_edges],
            "names": [e["name"] for e in alt_edges],
            "estimated_eta_min": round(sum(e["priority_min"] for e in alt_edges), 2),
        }

    return {
        "route_segments": [
            {
                "segment_id": e["segment_id"],
                "name": e["name"],
                "road_code": e["road_code"],
                "distance_km": e["distance_km"],
                "congestion_level": e["congestion_level"],
                "baseline_min": e["baseline_min"],
                "priority_min": e["priority_min"],
            }
            for e in edges
        ],
        "waypoints": waypoints,
        "congestion_level": overall_cong,
        "baseline_eta_min": baseline_eta,
        "priority_eta_min": priority_eta,
        "time_saved_min": time_saved,
        "signal_recommendations": signal_recs,
        "alternative_route": alternative,
    }


def detect_emergency_vehicles_from_trajectories(
    traj: ExtractedTrajectories,
    camera_id: str = "CAM-VJA-01",
    road_segment_id: str | None = "AP-VJA-BENZ-E",
    current_location: str = "Benz Circle Corridor",
    current_lat: float = 16.4974,
    current_lon: float = 80.6540,
    destination_name: str = "GGH Vijayawada Emergency Trauma Center",
    destination_lat: float = 16.5125,
    destination_lon: float = 80.6358,
    segment_congestion: dict[str, str] | None = None,
    persist: bool = True,
) -> list[dict[str, Any]]:
    """Scan tracked vehicles for emergency vehicle visual signatures and generate corridor plans."""
    detected: list[dict[str, Any]] = []
    for tid, obs_list in traj.tracks.items():
        best_match: tuple[str, float, str, TrackObservation] | None = None
        for obs in obs_list:
            frame = traj.saved_frames.get(obs.frame_idx)
            vtype, conf, method = _emergency_visual_heuristic(frame, obs)
            if vtype and (best_match is None or conf > best_match[1]):
                best_match = (vtype, conf, method, obs)
        if not best_match:
            continue

        vtype, conf, method, peak_obs = best_match
        heading = next((o.heading_deg for o in reversed(obs_list) if o.heading_deg is not None), None)
        plan = compute_green_corridor_plan(
            current_lat, current_lon, destination_lat, destination_lon, segment_congestion
        )
        uid = f"EMG-{uuid.uuid4().hex[:8].upper()}"
        ev_path = save_evidence_snapshot(
            traj.saved_frames.get(peak_obs.frame_idx),
            "emergency",
            uid,
            [(peak_obs.x1, peak_obs.y1, peak_obs.x2, peak_obs.y2, f"{vtype.upper()} #{tid} ({method})")],
        )
        record = create_emergency_event(
            vehicle_type=vtype,
            current_location=current_location,
            current_lat=current_lat,
            current_lon=current_lon,
            destination_name=destination_name,
            destination_lat=destination_lat,
            destination_lon=destination_lon,
            camera_id=camera_id,
            road_segment_id=road_segment_id,
            track_id=tid,
            heading_deg=heading,
            confidence=round(conf, 2),
            evidence_path=ev_path,
            corridor_plan=plan,
            event_uid=uid,
            persist=persist,
        )
        record["detection_method"] = method
        detected.append(record)
    return detected


def create_emergency_event(
    vehicle_type: str,
    current_location: str,
    current_lat: float,
    current_lon: float,
    destination_name: str,
    destination_lat: float,
    destination_lon: float,
    camera_id: str | None = None,
    road_segment_id: str | None = None,
    track_id: int | None = None,
    heading_deg: float | None = None,
    confidence: float = 0.75,
    evidence_path: str | None = None,
    corridor_plan: dict[str, Any] | None = None,
    segment_congestion: dict[str, str] | None = None,
    event_uid: str | None = None,
    persist: bool = True,
) -> dict[str, Any]:
    plan = corridor_plan or compute_green_corridor_plan(
        current_lat, current_lon, destination_lat, destination_lon, segment_congestion
    )
    uid = event_uid or f"EMG-{uuid.uuid4().hex[:8].upper()}"
    now = utc_now_iso()
    record = {
        "event_uid": uid,
        "vehicle_type": vehicle_type,
        "track_id": track_id,
        "camera_id": camera_id,
        "road_segment_id": road_segment_id,
        "current_location": current_location,
        "current_lat": current_lat,
        "current_lon": current_lon,
        "destination_name": destination_name,
        "destination_lat": destination_lat,
        "destination_lon": destination_lon,
        "heading_deg": round(heading_deg, 1) if heading_deg is not None else None,
        "confidence": round(confidence, 2),
        "verification_status": "pending_verification",
        "route_priority_status": "recommended_awaiting_verification",
        "congestion_level": plan["congestion_level"],
        "baseline_eta_min": plan["baseline_eta_min"],
        "priority_eta_min": plan["priority_eta_min"],
        "time_saved_min": plan["time_saved_min"],
        "suggested_route": plan,
        "signal_recommendations": plan["signal_recommendations"],
        "evidence_path": evidence_path,
        "detected_at": now,
        "updated_at": now,
        "simulation_only": True,
    }
    if persist:
        with get_db_connection() as conn:
            cur = conn.execute(
                """
                INSERT INTO emergency_events (
                    event_uid, vehicle_type, track_id, camera_id, road_segment_id,
                    current_location, current_lat, current_lon,
                    destination_name, destination_lat, destination_lon,
                    heading_deg, confidence, verification_status, route_priority_status,
                    congestion_level, baseline_eta_min, priority_eta_min, time_saved_min,
                    suggested_route_json, signal_recommendations_json, evidence_path,
                    detected_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    uid,
                    vehicle_type,
                    track_id,
                    camera_id,
                    road_segment_id,
                    current_location,
                    current_lat,
                    current_lon,
                    destination_name,
                    destination_lat,
                    destination_lon,
                    record["heading_deg"],
                    record["confidence"],
                    record["verification_status"],
                    record["route_priority_status"],
                    record["congestion_level"],
                    record["baseline_eta_min"],
                    record["priority_eta_min"],
                    record["time_saved_min"],
                    json.dumps(plan),
                    json.dumps(plan["signal_recommendations"]),
                    evidence_path,
                    now,
                    now,
                ),
            )
            record["id"] = int(cur.lastrowid)
            conn.commit()
    return record


def list_emergency_events(
    verification_status: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    clauses: list[str] = []
    params: list[Any] = []
    if verification_status:
        clauses.append("verification_status = ?")
        params.append(verification_status)
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with get_db_connection() as conn:
        total = conn.execute(f"SELECT COUNT(*) FROM emergency_events {where_sql}", params).fetchone()[0]
        rows = conn.execute(
            f"SELECT * FROM emergency_events {where_sql} ORDER BY id DESC LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()
    items = []
    for row in rows:
        d = dict(row)
        d["suggested_route"] = json.loads(d.pop("suggested_route_json") or "{}")
        d["signal_recommendations"] = json.loads(d.pop("signal_recommendations_json") or "[]")
        d["simulation_only"] = True
        items.append(d)
    return {"total": total, "limit": limit, "offset": offset, "items": items}


def verify_emergency_event(
    event_uid: str,
    verification_status: str,
    route_priority_status: str | None = None,
    verified_by: str = "operator",
    notes: str = "",
) -> dict[str, Any] | None:
    allowed = {"pending_verification", "verified", "dismissed", "cleared"}
    if verification_status not in allowed:
        raise ValueError(f"Invalid verification status '{verification_status}'.")
    now = utc_now_iso()
    with get_db_connection() as conn:
        row = conn.execute("SELECT * FROM emergency_events WHERE event_uid = ?", (event_uid,)).fetchone()
        if not row:
            return None
        prev_status = row["verification_status"]
        new_priority = route_priority_status or (
            "simulated_green_corridor_active" if verification_status == "verified" else "cancelled"
        )
        conn.execute(
            """
            UPDATE emergency_events
            SET verification_status = ?, route_priority_status = ?, updated_at = ?
            WHERE event_uid = ?
            """,
            (verification_status, new_priority, now, event_uid),
        )
        conn.execute(
            """
            INSERT INTO verification_records (
                entity_type, entity_id, previous_status, new_status, verified_by, notes, verified_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            ("emergency_event", event_uid, prev_status, verification_status, verified_by, notes, now),
        )
        conn.commit()
        updated = conn.execute("SELECT * FROM emergency_events WHERE event_uid = ?", (event_uid,)).fetchone()
    d = dict(updated)
    d["suggested_route"] = json.loads(d.pop("suggested_route_json") or "{}")
    d["signal_recommendations"] = json.loads(d.pop("signal_recommendations_json") or "[]")
    d["simulation_only"] = True
    return d
