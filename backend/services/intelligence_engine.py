"""
Central AI Intelligence Engine.
Connects Modules 1-4 (Incident, Near-Miss, Emergency, Wrong-Way),
deduplicates alerts, correlates cross-module spatial/temporal patterns,
ranks risk priority, identifies recurring dangerous road segments,
and produces explainable AI recommendations.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from db import get_db_connection, utc_now_iso


def _save_recommendation(rec: dict[str, Any]) -> dict[str, Any]:
    now = utc_now_iso()
    with get_db_connection() as conn:
        existing = conn.execute(
            "SELECT * FROM ai_recommendations WHERE dedupe_key = ?",
            (rec["dedupe_key"],),
        ).fetchone()
        if existing:
            d = dict(existing)
            d["supporting_evidence"] = json.loads(d.pop("supporting_evidence_json") or "[]")
            return d

        cur = conn.execute(
            """
            INSERT INTO ai_recommendations (
                rec_uid, dedupe_key, source_module, source_event_id, road_segment_id,
                priority_score, risk_level, what_detected, why_detected,
                supporting_evidence_json, estimated_risk, recommended_action,
                status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                rec["rec_uid"],
                rec["dedupe_key"],
                rec["source_module"],
                rec["source_event_id"],
                rec.get("road_segment_id"),
                rec["priority_score"],
                rec["risk_level"],
                rec["what_detected"],
                rec["why_detected"],
                json.dumps(rec["supporting_evidence"]),
                rec["estimated_risk"],
                rec["recommended_action"],
                "active",
                now,
            ),
        )
        conn.commit()
        rec["id"] = int(cur.lastrowid)
        rec["status"] = "active"
        rec["created_at"] = now
    return rec


def correlate_and_recommend(
    incidents: list[dict[str, Any]],
    near_misses: list[dict[str, Any]],
    emergencies: list[dict[str, Any]],
    wrong_ways: list[dict[str, Any]],
    road_segment_id: str | None = None,
    camera_id: str | None = None,
) -> list[dict[str, Any]]:
    """
    Correlate real detection outputs across modules and generate explainable recommendations.
    Never invents detections: only processes actual passed events.
    """
    recommendations: list[dict[str, Any]] = []

    # 1. Cross-module correlation: unexpected stop + unusual movement / high near-miss on same segment
    stop_events = [i for i in incidents if i.get("category") == "unexpected_stop"]
    erratic_events = [i for i in incidents if i.get("category") == "unusual_movement"]
    high_nearmiss = [n for n in near_misses if n.get("risk_score", 0) >= 60.0]

    if stop_events and (erratic_events or high_nearmiss):
        ev_refs = [s["incident_uid"] for s in stop_events] + [e["incident_uid"] for e in erratic_events] + [n["event_uid"] for n in high_nearmiss]
        rec = _save_recommendation(
            {
                "rec_uid": f"REC-{uuid.uuid4().hex[:8].upper()}",
                "dedupe_key": f"corr:stop_erratic:{road_segment_id or camera_id}:{'-'.join(sorted(ev_refs)[:3])}",
                "source_module": "cross_module_correlation",
                "source_event_id": ev_refs[0],
                "road_segment_id": road_segment_id,
                "priority_score": 91.0,
                "risk_level": "Critical",
                "what_detected": "Correlated unexpected vehicle stop alongside erratic surrounding trajectories / high-risk near-miss conflict.",
                "why_detected": (
                    f"Detected {len(stop_events)} unexpected stop(s) co-occurring with "
                    f"{len(erratic_events)} erratic movement(s) and {len(high_nearmiss)} high/critical near-miss interaction(s)."
                ),
                "supporting_evidence": [
                    {"event_id": s["incident_uid"], "type": s["category"], "confidence": s["confidence"]} for s in stop_events
                ] + [
                    {"event_id": n["event_uid"], "type": "near_miss", "risk_score": n["risk_score"], "ttc": n.get("ttc_seconds")} for n in high_nearmiss
                ],
                "estimated_risk": "Critical (91/100) — pattern consistent with unverified collision or active lane hazard.",
                "recommended_action": "Immediately verify camera feed, dispatch traffic response if confirmed, and run Digital Twin accident diversion scenario.",
            }
        )
        recommendations.append(rec)

    # 2. Individual high-severity incident explanations
    for inc in incidents:
        if inc.get("severity") in ("High", "Critical") or inc.get("category") == "potential_collision":
            score = 88.0 if inc.get("severity") == "Critical" else 76.0
            rec = _save_recommendation(
                {
                    "rec_uid": f"REC-{uuid.uuid4().hex[:8].upper()}",
                    "dedupe_key": f"inc:{inc['incident_uid']}",
                    "source_module": "accident_intelligence",
                    "source_event_id": inc["incident_uid"],
                    "road_segment_id": inc.get("road_segment_id"),
                    "priority_score": score,
                    "risk_level": inc["severity"],
                    "what_detected": inc["title"],
                    "why_detected": inc["description"],
                    "supporting_evidence": [
                        {
                            "incident_uid": inc["incident_uid"],
                            "confidence": inc["confidence"],
                            "status": inc["status"],
                            "evidence_path": inc.get("evidence_path"),
                            "summary": inc.get("evidence_summary", {}),
                        }
                    ],
                    "estimated_risk": f"{inc['severity']} ({score:.0f}/100) — suspected until human verification.",
                    "recommended_action": inc["recommended_response"],
                }
            )
            recommendations.append(rec)

    # 3. Critical/High Near-Miss explanations
    for nm in near_misses:
        if nm.get("risk_score", 0) >= 60.0:
            rec = _save_recommendation(
                {
                    "rec_uid": f"REC-{uuid.uuid4().hex[:8].upper()}",
                    "dedupe_key": f"nm:{nm['event_uid']}",
                    "source_module": "near_miss_engine",
                    "source_event_id": nm["event_uid"],
                    "road_segment_id": nm.get("road_segment_id"),
                    "priority_score": float(nm["risk_score"]),
                    "risk_level": nm["risk_category"],
                    "what_detected": f"{nm['interaction_type'].replace('_', ' ').title()} between #{nm['track_id_a']} ({nm['object_type_a']}) and #{nm['track_id_b']} ({nm['object_type_b']})",
                    "why_detected": (
                        f"TTC={nm.get('ttc_seconds') if nm.get('ttc_seconds') is not None else 'n/a'}s, "
                        f"PET={nm.get('pet_seconds') if nm.get('pet_seconds') is not None else 'n/a'}s, "
                        f"trajectory overlap={nm.get('trajectory_overlap', 0):.2f} "
                        f"({'calibrated' if nm.get('calibrated') else 'uncalibrated image-space estimate'})."
                    ),
                    "supporting_evidence": [
                        {
                            "event_uid": nm["event_uid"],
                            "ttc_seconds": nm.get("ttc_seconds"),
                            "pet_seconds": nm.get("pet_seconds"),
                            "risk_score": nm["risk_score"],
                            "evidence_path": nm.get("evidence_path"),
                        }
                    ],
                    "estimated_risk": f"{nm['risk_category']} ({nm['risk_score']}/100).",
                    "recommended_action": "Review near-miss trajectory snapshot and evaluate signal phase / signage intervention in Digital Twin.",
                }
            )
            recommendations.append(rec)

    # 4. Emergency vehicle corridor recommendations
    for emg in emergencies:
        rec = _save_recommendation(
            {
                "rec_uid": f"REC-{uuid.uuid4().hex[:8].upper()}",
                "dedupe_key": f"emg:{emg['event_uid']}",
                "source_module": "emergency_vehicle_service",
                "source_event_id": emg["event_uid"],
                "road_segment_id": emg.get("road_segment_id"),
                "priority_score": 89.0,
                "risk_level": "High",
                "what_detected": f"Potential {emg['vehicle_type']} detected at {emg['current_location']}",
                "why_detected": f"Visual/rule classification confidence {emg['confidence']} heading toward {emg['destination_name']}.",
                "supporting_evidence": [
                    {
                        "event_uid": emg["event_uid"],
                        "baseline_eta_min": emg["baseline_eta_min"],
                        "priority_eta_min": emg["priority_eta_min"],
                        "time_saved_min": emg["time_saved_min"],
                    }
                ],
                "estimated_risk": f"Time-critical response — estimated {emg['time_saved_min']} min saved via green corridor simulation.",
                "recommended_action": "Verify emergency vehicle classification first, then activate simulated corridor guidance (no live light control).",
            }
        )
        recommendations.append(rec)

    # 5. Wrong-way movement explanations
    for ww in wrong_ways:
        rec = _save_recommendation(
            {
                "rec_uid": f"REC-{uuid.uuid4().hex[:8].upper()}",
                "dedupe_key": f"ww:{ww['event_uid']}",
                "source_module": "wrong_way_detection",
                "source_event_id": ww["event_uid"],
                "road_segment_id": ww.get("road_segment_id"),
                "priority_score": 84.0 if ww["severity"] in ("High", "Critical") else 62.0,
                "risk_level": ww["severity"],
                "what_detected": f"{ww['violation_type'].replace('_', ' ').title()} by track #{ww['track_id']}",
                "why_detected": (
                    f"Consistent across {ww['consistent_frames']} frames "
                    f"(observed {ww.get('observed_direction_deg')}° vs permitted {ww.get('permitted_direction_deg')}°)."
                ),
                "supporting_evidence": [
                    {
                        "event_uid": ww["event_uid"],
                        "consistent_frames": ww["consistent_frames"],
                        "angular_deviation_deg": ww.get("angular_deviation_deg"),
                        "evidence_path": ww.get("evidence_path"),
                    }
                ],
                "estimated_risk": f"{ww['severity']} head-on or conflict risk on {ww['location_name']}.",
                "recommended_action": "Verify snapshot and dispatch enforcement / variable message sign warning for wrong-way driver.",
            }
        )
        recommendations.append(rec)

    return recommendations


def get_intelligence_summary() -> dict[str, Any]:
    """Aggregate real-time counts, recurring dangerous road segments, and active recommendations."""
    with get_db_connection() as conn:
        inc_counts = conn.execute(
            "SELECT status, COUNT(*) AS cnt FROM incidents GROUP BY status"
        ).fetchall()
        nm_counts = conn.execute(
            "SELECT risk_category, COUNT(*) AS cnt FROM near_miss_events GROUP BY risk_category"
        ).fetchall()
        emg_counts = conn.execute(
            "SELECT verification_status, COUNT(*) AS cnt FROM emergency_events GROUP BY verification_status"
        ).fetchall()
        ww_count = conn.execute("SELECT COUNT(*) FROM wrong_way_events").fetchone()[0]
        sim_count = conn.execute("SELECT COUNT(*) FROM simulation_results").fetchone()[0]

        rec_rows = conn.execute(
            """
            SELECT * FROM ai_recommendations
            ORDER BY priority_score DESC, id DESC
            LIMIT 40
            """
        ).fetchall()

        # Recurring dangerous road segments across incidents + near-miss + wrong-way
        seg_rows = conn.execute(
            """
            SELECT s.segment_id, s.name, s.road_code,
                   (SELECT COUNT(*) FROM incidents i WHERE i.road_segment_id = s.segment_id) AS incidents_count,
                   (SELECT COUNT(*) FROM near_miss_events n WHERE n.road_segment_id = s.segment_id) AS near_miss_count,
                   (SELECT COUNT(*) FROM wrong_way_events w WHERE w.road_segment_id = s.segment_id) AS wrong_way_count
            FROM road_segments s
            """
        ).fetchall()

    recommendations = []
    for row in rec_rows:
        d = dict(row)
        d["supporting_evidence"] = json.loads(d.pop("supporting_evidence_json") or "[]")
        recommendations.append(d)

    dangerous_segments = []
    for s in seg_rows:
        sd = dict(s)
        total_events = sd["incidents_count"] + sd["near_miss_count"] + sd["wrong_way_count"]
        sd["total_safety_events"] = total_events
        sd["composite_risk_index"] = round(
            sd["incidents_count"] * 25 + sd["near_miss_count"] * 12 + sd["wrong_way_count"] * 18,
            1,
        )
        dangerous_segments.append(sd)
    dangerous_segments.sort(key=lambda x: x["composite_risk_index"], reverse=True)

    return {
        "incidents_by_status": {r["status"]: r["cnt"] for r in inc_counts},
        "near_misses_by_risk": {r["risk_category"]: r["cnt"] for r in nm_counts},
        "emergencies_by_status": {r["verification_status"]: r["cnt"] for r in emg_counts},
        "wrong_way_total": ww_count,
        "simulations_run": sim_count,
        "recommendations": recommendations,
        "recurring_dangerous_segments": dangerous_segments,
    }
