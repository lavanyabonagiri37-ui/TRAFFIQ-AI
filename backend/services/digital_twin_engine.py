"""
MODULE 5: AI Traffic Digital Twin and Simulation Engine.
Modular discrete-time mesoscopic traffic network simulator (SUMO-free fallback)
for testing signal timing, road closures, accident congestion, and emergency priority
before real-world deployment.

IMPORTANT: All outputs are explicitly tagged `is_simulated=True` and separated
from live TomTom / camera observations.
"""

from __future__ import annotations

import json
import math
import uuid
from typing import Any

from db import get_db_connection, utc_now_iso

SCENARIO_PRESETS: dict[str, dict[str, Any]] = {
    "normal_traffic": {
        "label": "Normal Traffic",
        "description": "Baseline mid-day flow across Vijayawada corridor with standard 90s fixed signal cycle.",
        "density_multiplier": 1.0,
        "cycle_seconds": 90,
        "green_split_mode": "proportional",
        "closed_segments": [],
        "accident_segment": None,
        "accident_capacity_factor": 1.0,
        "emergency_priority": False,
    },
    "heavy_congestion": {
        "label": "Heavy Congestion",
        "description": "High demand saturation (1.85x arrival rate) testing queue spillover and wait times.",
        "density_multiplier": 1.85,
        "cycle_seconds": 90,
        "green_split_mode": "equal",
        "closed_segments": [],
        "accident_segment": None,
        "accident_capacity_factor": 1.0,
        "emergency_priority": False,
    },
    "road_accident": {
        "label": "Road Accident Impact",
        "description": "Lane capacity drop (65% reduction) on Benz Circle eastbound segment due to suspected collision.",
        "density_multiplier": 1.35,
        "cycle_seconds": 90,
        "green_split_mode": "proportional",
        "closed_segments": [],
        "accident_segment": "AP-VJA-BENZ-E",
        "accident_capacity_factor": 0.35,
        "emergency_priority": False,
    },
    "emergency_vehicle_movement": {
        "label": "Emergency Vehicle Green Wave",
        "description": "Simulated signal preemption along emergency corridor with upstream queue flush.",
        "density_multiplier": 1.4,
        "cycle_seconds": 90,
        "green_split_mode": "emergency_preemption",
        "closed_segments": [],
        "accident_segment": None,
        "accident_capacity_factor": 1.0,
        "emergency_priority": True,
    },
    "road_blockage": {
        "label": "Road Closure / Blockage",
        "description": "Full closure of a primary segment forcing traffic rerouting onto parallel links.",
        "density_multiplier": 1.3,
        "cycle_seconds": 100,
        "green_split_mode": "proportional",
        "closed_segments": ["AP-VJA-BENZ-E"],
        "accident_segment": None,
        "accident_capacity_factor": 1.0,
        "emergency_priority": False,
    },
    "peak_hour_traffic": {
        "label": "Peak-Hour Traffic",
        "description": "Morning/evening peak surge (2.1x arrival density) across arterial intersections.",
        "density_multiplier": 2.1,
        "cycle_seconds": 110,
        "green_split_mode": "proportional",
        "closed_segments": [],
        "accident_segment": None,
        "accident_capacity_factor": 1.0,
        "emergency_priority": False,
    },
    "alternative_signal_timing": {
        "label": "Alternative Adaptive Signal Timing",
        "description": "Demand-weighted adaptive green allocation reducing queue imbalance vs fixed timing.",
        "density_multiplier": 1.85,
        "cycle_seconds": 105,
        "green_split_mode": "adaptive",
        "closed_segments": [],
        "accident_segment": None,
        "accident_capacity_factor": 1.0,
        "emergency_priority": False,
    },
}


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return max(0.35, 2 * r * math.asin(min(1.0, math.sqrt(a))))


def _load_default_network() -> list[dict[str, Any]]:
    with get_db_connection() as conn:
        rows = conn.execute("SELECT * FROM road_segments ORDER BY segment_id").fetchall()
    network = []
    for r in rows:
        meta = json.loads(r["metadata_json"] or "{}")
        dist_km = _haversine_km(r["start_lat"], r["start_lon"], r["end_lat"], r["end_lon"])
        network.append(
            {
                "segment_id": r["segment_id"],
                "name": r["name"],
                "lanes": int(r["lanes"]),
                "length_km": round(dist_km, 2),
                "speed_limit_kmh": float(r["speed_limit_kmh"]),
                "intersection": meta.get("junction", r["name"]),
                "base_arrival_veh_per_min": 14.0 * int(r["lanes"]),
            }
        )
    return network


def _simulate_single_pass(
    network: list[dict[str, Any]],
    params: dict[str, Any],
) -> dict[str, Any]:
    """Run 15-minute (15 x 1-min step) mesoscopic link-queue simulation."""
    density_mult = float(params.get("density_multiplier", 1.0))
    cycle_sec = max(45, int(params.get("cycle_seconds", 90)))
    split_mode = str(params.get("green_split_mode", "proportional"))
    closed = set(params.get("closed_segments") or [])
    accident_seg = params.get("accident_segment")
    accident_cap = float(params.get("accident_capacity_factor", 0.35))
    emergency_prio = bool(params.get("emergency_priority", False))
    steps_min = max(5, min(60, int(params.get("duration_minutes", 15))))

    # Compute reroute overflow factor if any road is closed
    open_segments = [s for s in network if s["segment_id"] not in closed]
    reroute_boost = (len(network) / max(1, len(open_segments))) if closed else 1.0

    # Compute green ratio per intersection/segment
    demands = {}
    for s in network:
        sid = s["segment_id"]
        if sid in closed:
            demands[sid] = 0.0
        else:
            demands[sid] = float(s.get("base_arrival_veh_per_min", 24.0)) * density_mult * reroute_boost

    total_demand = sum(demands.values()) or 1.0
    green_ratios: dict[str, float] = {}
    for s in network:
        sid = s["segment_id"]
        if sid in closed:
            green_ratios[sid] = 0.0
            continue
        if split_mode == "equal":
            green_ratios[sid] = 0.42
        elif split_mode == "emergency_preemption":
            green_ratios[sid] = 0.68 if emergency_prio else 0.48
        elif split_mode == "adaptive":
            share = demands[sid] / total_demand
            green_ratios[sid] = min(0.70, max(0.32, 0.25 + share * 1.4))
        else:
            share = demands[sid] / total_demand
            green_ratios[sid] = min(0.62, max(0.28, 0.22 + share * 1.1))

    intersection_perf: list[dict[str, Any]] = []
    total_queue_sum = 0.0
    total_wait_sum = 0.0
    total_travel_sum = 0.0
    total_density_sum = 0.0
    active_count = 0

    for seg in network:
        sid = seg["segment_id"]
        lanes = max(1, int(seg.get("lanes", 2)))
        length_km = max(0.25, float(seg.get("length_km", 1.0)))
        free_speed = max(20.0, float(seg.get("speed_limit_kmh", 50.0)))

        if sid in closed:
            intersection_perf.append(
                {
                    "segment_id": sid,
                    "name": seg["name"],
                    "intersection": seg.get("intersection", seg["name"]),
                    "status": "CLOSED",
                    "green_seconds": 0,
                    "simulated_density_veh_per_km": 0.0,
                    "avg_wait_seconds": 0.0,
                    "estimated_queue_vehicles": 0.0,
                    "avg_travel_time_min": 0.0,
                    "level_of_service": "F (Closed)",
                }
            )
            continue

        active_count += 1
        cap_factor = accident_cap if (accident_seg and sid == accident_seg) else 1.0
        # Saturation flow ~ 28 veh/min/lane * green_ratio * capacity factor
        sat_discharge_per_min = 28.0 * lanes * green_ratios[sid] * cap_factor
        arrival_per_min = demands[sid]

        queue = 0.0
        queue_history: list[float] = []
        for _ in range(steps_min):
            queue = max(0.0, queue + arrival_per_min - sat_discharge_per_min)
            queue_history.append(queue)

        avg_queue = sum(queue_history) / len(queue_history)
        red_ratio = max(0.1, 1.0 - green_ratios[sid])
        # Webster-style uniform + overflow delay approximation (seconds)
        uniform_delay = (0.5 * cycle_sec * (red_ratio ** 2)) / max(0.15, 1.0 - min(0.92, (arrival_per_min / max(1.0, sat_discharge_per_min)) * green_ratios[sid]))
        overflow_delay = (avg_queue / max(1.0, sat_discharge_per_min)) * 60.0
        avg_wait_sec = min(420.0, uniform_delay + overflow_delay)

        # Greenshields-inspired speed reduction under queue congestion
        congestion_ratio = min(0.90, (arrival_per_min / max(1.0, sat_discharge_per_min)) * 0.55)
        eff_speed = max(7.0, free_speed * (1.0 - congestion_ratio) * (1.15 if emergency_prio else 1.0))
        travel_min = (length_km / eff_speed) * 60.0 + (avg_wait_sec / 60.0)
        sim_density = (arrival_per_min * (travel_min / 60.0) * 60.0 + avg_queue) / (length_km * lanes)

        los = "A" if avg_wait_sec < 15 else ("B" if avg_wait_sec < 25 else ("C" if avg_wait_sec < 40 else ("D" if avg_wait_sec < 65 else ("E" if avg_wait_sec < 95 else "F"))))
        green_sec = int(round((cycle_sec - 12) * green_ratios[sid]))

        total_queue_sum += avg_queue
        total_wait_sum += avg_wait_sec
        total_travel_sum += travel_min
        total_density_sum += sim_density

        intersection_perf.append(
            {
                "segment_id": sid,
                "name": seg["name"],
                "intersection": seg.get("intersection", seg["name"]),
                "status": "ACCIDENT_IMPACTED" if sid == accident_seg else ("PRIORITY_CORRIDOR" if emergency_prio else "ACTIVE"),
                "green_seconds": green_sec,
                "simulated_density_veh_per_km": round(sim_density, 1),
                "avg_wait_seconds": round(avg_wait_sec, 1),
                "estimated_queue_vehicles": round(avg_queue, 1),
                "avg_travel_time_min": round(travel_min, 2),
                "level_of_service": los,
            }
        )

    denom = max(1, active_count)
    return {
        "simulated_vehicle_density_veh_per_km": round(total_density_sum / denom, 1),
        "average_waiting_time_sec": round(total_wait_sum / denom, 1),
        "estimated_queue_length_vehicles": round(total_queue_sum / denom, 1),
        "average_travel_time_min": round(total_travel_sum / denom, 2),
        "active_segments": active_count,
        "closed_segments_count": len(closed),
        "intersection_performance": intersection_perf,
    }


def run_digital_twin_simulation(
    scenario_type: str = "normal_traffic",
    name: str | None = None,
    custom_parameters: dict[str, Any] | None = None,
    custom_network: list[dict[str, Any]] | None = None,
    compare_strategy: dict[str, Any] | None = None,
    persist: bool = True,
) -> dict[str, Any]:
    """
    Execute a Digital Twin simulation scenario and optional before/after strategy comparison.
    """
    preset = SCENARIO_PRESETS.get(scenario_type, SCENARIO_PRESETS["normal_traffic"])
    params = {**preset, **(custom_parameters or {})}
    network = custom_network if custom_network else _load_default_network()

    baseline = _simulate_single_pass(network, params)

    # Strategy comparison: either user-provided alternative or adaptive signal timing comparison
    after_params = (
        {**params, **compare_strategy}
        if compare_strategy
        else {**params, "green_split_mode": "adaptive", "cycle_seconds": max(90, int(params.get("cycle_seconds", 90)))}
    )
    after = _simulate_single_pass(network, after_params)

    comparison = {
        "before_label": f"{preset['label']} ({params.get('green_split_mode', 'fixed')})",
        "after_label": compare_strategy.get("label", "Adaptive Signal Strategy") if compare_strategy else "Adaptive Signal Optimization",
        "before": {k: v for k, v in baseline.items() if k != "intersection_performance"},
        "after": {k: v for k, v in after.items() if k != "intersection_performance"},
        "delta": {
            "wait_time_change_sec": round(after["average_waiting_time_sec"] - baseline["average_waiting_time_sec"], 1),
            "queue_change_vehicles": round(after["estimated_queue_length_vehicles"] - baseline["estimated_queue_length_vehicles"], 1),
            "travel_time_change_min": round(after["average_travel_time_min"] - baseline["average_travel_time_min"], 2),
        },
    }

    scenario_uid = f"SCN-{uuid.uuid4().hex[:8].upper()}"
    result_uid = f"SIM-{uuid.uuid4().hex[:8].upper()}"
    now = utc_now_iso()
    scenario_name = name or preset["label"]

    if persist:
        with get_db_connection() as conn:
            cur_s = conn.execute(
                """
                INSERT INTO simulation_scenarios (
                    scenario_uid, name, scenario_type, description, network_json, parameters_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    scenario_uid,
                    scenario_name,
                    scenario_type,
                    preset.get("description", ""),
                    json.dumps(network),
                    json.dumps(params),
                    now,
                ),
            )
            scn_id = int(cur_s.lastrowid)
            conn.execute(
                """
                INSERT INTO simulation_results (
                    result_uid, scenario_id, scenario_type, metrics_json,
                    comparison_json, intersection_performance_json, is_simulated, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    result_uid,
                    scn_id,
                    scenario_type,
                    json.dumps({k: v for k, v in baseline.items() if k != "intersection_performance"}),
                    json.dumps(comparison),
                    json.dumps(baseline["intersection_performance"]),
                    1,
                    now,
                ),
            )
            conn.commit()

    return {
        "result_uid": result_uid,
        "scenario_uid": scenario_uid,
        "scenario_type": scenario_type,
        "scenario_name": scenario_name,
        "description": preset.get("description", ""),
        "is_simulated": True,
        "data_source": "digital_twin_simulation",
        "simulation_disclaimer": "Simulated Digital Twin metrics — distinct from live TomTom / CCTV field observations.",
        "parameters": params,
        "metrics": {k: v for k, v in baseline.items() if k != "intersection_performance"},
        "intersection_performance": baseline["intersection_performance"],
        "comparison": comparison,
        "created_at": now,
    }


def list_simulation_history(limit: int = 25, offset: int = 0) -> dict[str, Any]:
    with get_db_connection() as conn:
        total = conn.execute("SELECT COUNT(*) FROM simulation_results").fetchone()[0]
        rows = conn.execute(
            """
            SELECT r.*, s.name AS scenario_name
            FROM simulation_results r
            LEFT JOIN simulation_scenarios s ON r.scenario_id = s.id
            ORDER BY r.id DESC
            LIMIT ? OFFSET ?
            """,
            (limit, offset),
        ).fetchall()

    items = []
    for row in rows:
        d = dict(row)
        d["is_simulated"] = bool(d["is_simulated"])
        d["metrics"] = json.loads(d.pop("metrics_json") or "{}")
        d["comparison"] = json.loads(d.pop("comparison_json") or "{}")
        d["intersection_performance"] = json.loads(d.pop("intersection_performance_json") or "[]")
        items.append(d)
    return {"total": total, "limit": limit, "offset": offset, "items": items}
