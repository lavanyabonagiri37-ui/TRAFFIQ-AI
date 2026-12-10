"""
TRAFFIQ AI / NEXUS AI - Idempotent Sample Data Seeder.
Populates realistic Vijayawada demonstration scenarios across all 5 intelligence
modules and the Central AI Recommendation Engine ONLY when each table is empty,
so every dashboard tab displays rich, interactive data out of the box without
overwriting any real user analyses or live records.
"""

from __future__ import annotations

import cv2
import numpy as np

from db import EVIDENCE_DIR, get_db_connection
from services.accident_intelligence import detect_incidents_from_trajectories, verify_incident
from services.cv_trajectory_analyzer import build_trajectories_from_observations
from services.digital_twin_engine import run_digital_twin_simulation
from services.emergency_vehicle_service import create_emergency_event
from services.intelligence_engine import correlate_and_recommend
from services.near_miss_engine import analyze_near_misses
from services.wrong_way_detection import detect_wrong_way_and_dangerous_movements


def _make_sample_road_frame(title: str, boxes: list[tuple[int, int, int, int, tuple[int, int, int], str]]) -> np.ndarray:
    """Render a clean annotated road-scene schematic frame for sample evidence snapshots."""
    frame = np.full((360, 640, 3), (26, 18, 12), dtype=np.uint8)
    # Road surface & lane markings
    cv2.rectangle(frame, (0, 80), (640, 310), (48, 42, 36), -1)
    cv2.line(frame, (0, 80), (640, 80), (200, 190, 120), 2)
    cv2.line(frame, (0, 310), (640, 310), (200, 190, 120), 2)
    for x in range(20, 620, 60):
        cv2.line(frame, (x, 195), (x + 30, 195), (210, 210, 210), 2)

    for x1, y1, x2, y2, color, label in boxes:
        cv2.rectangle(frame, (x1, y1), (x2, y2), color, -1)
        cv2.rectangle(frame, (x1, y1), (x2, y2), (240, 248, 255), 2)
        cv2.putText(frame, label, (x1, max(22, y1 - 8)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 235, 160), 1, cv2.LINE_AA)

    cv2.rectangle(frame, (8, 8), (632, 38), (15, 27, 45), -1)
    cv2.putText(frame, f"TRAFFIQ AI SAMPLE EVIDENCE | {title}", (14, 29), cv2.FONT_HERSHEY_SIMPLEX, 0.52, (232, 197, 54), 1, cv2.LINE_AA)
    return frame


def seed_default_sample_data() -> dict[str, int]:
    """Seed each intelligence table ONLY if currently empty."""
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    counts = {
        "incidents": 0,
        "near_miss_events": 0,
        "emergency_events": 0,
        "wrong_way_events": 0,
        "simulation_results": 0,
        "ai_recommendations": 0,
    }

    with get_db_connection() as conn:
        existing = {
            tbl: conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
            for tbl in counts
        }

    created_incidents = []
    created_nearmisses = []
    created_emergencies = []
    created_wrongways = []

    # 1. Sample Incidents (Module 1): Collision + Unexpected Stop + Obstruction
    if existing["incidents"] == 0:
        # 1a. Potential collision at Benz Circle
        obs_col = []
        for f in range(1, 10):
            t = (f - 1) * 0.25
            ax = 160 + f * 38 if f <= 5 else 350
            bx = 520 - f * 34 if f <= 5 else 365
            obs_col.append({"frame_idx": f, "time_sec": t, "track_id": 101, "label": "car", "conf": 0.91, "x1": ax - 38, "y1": 120, "x2": ax + 38, "y2": 175})
            obs_col.append({"frame_idx": f, "time_sec": t, "track_id": 102, "label": "car", "conf": 0.89, "x1": bx - 38, "y1": 128, "x2": bx + 38, "y2": 182})
        traj_col = build_trajectories_from_observations(obs_col, video_name="sample_benz_collision")
        traj_col.saved_frames[5] = _make_sample_road_frame(
            "CAM-VJA-01 Benz Circle Collision",
            [(220, 118, 330, 175, (210, 110, 45), "#101 Car"), (305, 126, 415, 182, (80, 90, 235), "#102 Car")],
        )
        inc_col = detect_incidents_from_trajectories(
            traj_col,
            camera_id="CAM-VJA-01",
            road_segment_id="AP-VJA-BENZ-E",
            location_name="Benz Circle Eastbound (Sample)",
            latitude=16.4974,
            longitude=80.6540,
            persist=True,
        )
        created_incidents.extend(inc_col)

        # 1b. Unexpected isolated stop on NH-16 Ramavarappadu (verified sample)
        obs_stop = []
        for f in range(1, 11):
            t = (f - 1) * 0.25
            cx = 110 + f * 40 if f <= 4 else 270
            obs_stop.append({"frame_idx": f, "time_sec": t, "track_id": 205, "label": "truck", "conf": 0.88, "x1": cx - 45, "y1": 215, "x2": cx + 45, "y2": 280})
            ox = 90 + f * 45
            obs_stop.append({"frame_idx": f, "time_sec": t, "track_id": 206, "label": "car", "conf": 0.90, "x1": ox - 34, "y1": 105, "x2": ox + 34, "y2": 155})
        traj_stop = build_trajectories_from_observations(obs_stop, video_name="sample_nh16_stop")
        traj_stop.saved_frames[5] = _make_sample_road_frame(
            "CAM-VJA-02 NH-16 Unexpected Stop",
            [(225, 215, 315, 280, (60, 150, 240), "#205 Truck (Stopped)"), (310, 105, 378, 155, (70, 200, 110), "#206 Car (Flowing)")],
        )
        inc_stop = detect_incidents_from_trajectories(
            traj_stop,
            camera_id="CAM-VJA-02",
            road_segment_id="AP-VJA-NH16-N",
            location_name="NH-16 Ramavarappadu Flyover (Sample)",
            latitude=16.5060,
            longitude=80.6650,
            persist=True,
        )
        if inc_stop:
            verify_incident(inc_stop[0]["incident_uid"], "verified", verified_by="sample_operator", notes="Sample verified lane stall")
            inc_stop[0]["status"] = "verified"
        created_incidents.extend(inc_stop)

        # 1c. Stationary road obstruction on Bandar Road
        obs_obs = []
        for f in range(1, 9):
            t = (f - 1) * 0.25
            obs_obs.append({"frame_idx": f, "time_sec": t, "track_id": 301, "label": "bus", "conf": 0.86, "x1": 280, "y1": 210, "x2": 390, "y2": 285})
            cx = 90 + f * 52
            obs_obs.append({"frame_idx": f, "time_sec": t, "track_id": 302, "label": "car", "conf": 0.92, "x1": cx - 32, "y1": 105, "x2": cx + 32, "y2": 152})
        traj_obs = build_trajectories_from_observations(obs_obs, video_name="sample_bandar_obstruction")
        traj_obs.saved_frames[1] = _make_sample_road_frame(
            "Bandar Rd Stationary Obstruction",
            [(280, 210, 390, 285, (180, 110, 230), "#301 Disabled Bus"), (180, 105, 245, 152, (70, 200, 110), "#302 Car")],
        )
        inc_obs = detect_incidents_from_trajectories(
            traj_obs,
            camera_id="CAM-VJA-01",
            road_segment_id="AP-VJA-BANDAR-S",
            location_name="Bandar Road - Patamata (Sample)",
            latitude=16.4895,
            longitude=80.6645,
            persist=True,
        )
        created_incidents.extend(inc_obs)
        counts["incidents"] = len(created_incidents)

    # 2. Sample Near-Miss Events (Module 2): Pedestrian conflict + High-risk + Moderate-risk vehicle conflicts
    if existing["near_miss_events"] == 0:
        # 2a. Pedestrian-Vehicle Critical/High conflict
        obs_ped = []
        for f in range(1, 9):
            t = (f - 1) * 0.25
            cx = 160 + f * 48
            py = 110 + f * 22
            obs_ped.append({"frame_idx": f, "time_sec": t, "track_id": 401, "label": "car", "conf": 0.92, "x1": cx - 35, "y1": 210, "x2": cx + 35, "y2": 260})
            obs_ped.append({"frame_idx": f, "time_sec": t, "track_id": 402, "label": "person", "conf": 0.87, "x1": 455, "y1": py - 18, "x2": 485, "y2": py + 18})
        traj_ped = build_trajectories_from_observations(obs_ped, video_name="sample_ped_conflict")
        traj_ped.saved_frames[6] = _make_sample_road_frame(
            "Pedestrian-Vehicle Near-Miss",
            [(410, 210, 480, 260, (220, 130, 50), "#401 Car"), (455, 222, 485, 258, (70, 90, 240), "#402 Pedestrian")],
        )
        created_nearmisses.extend(
            analyze_near_misses(
                traj_ped,
                camera_id="CAM-VJA-01",
                road_segment_id="AP-VJA-BENZ-E",
                location_name="Benz Circle Crossing (Sample)",
                latitude=16.4974,
                longitude=80.6540,
                persist=True,
            )
        )

        # 2b. Vehicle-Vehicle cut-in conflict on Eluru Rd
        obs_cut = []
        for f in range(1, 9):
            t = (f - 1) * 0.25
            ax = 140 + f * 44
            bx = 220 + f * 30
            by = 115 + f * 18
            obs_cut.append({"frame_idx": f, "time_sec": t, "track_id": 501, "label": "bus", "conf": 0.89, "x1": ax - 48, "y1": 215, "x2": ax + 48, "y2": 275})
            obs_cut.append({"frame_idx": f, "time_sec": t, "track_id": 502, "label": "motorcycle", "conf": 0.84, "x1": bx - 22, "y1": by, "x2": bx + 22, "y2": by + 34})
        traj_cut = build_trajectories_from_observations(obs_cut, video_name="sample_eluru_cutin")
        traj_cut.saved_frames[6] = _make_sample_road_frame(
            "Eluru Rd Cut-In Near-Miss",
            [(356, 215, 452, 275, (200, 170, 50), "#501 Bus"), (378, 205, 422, 239, (60, 130, 245), "#502 Motorcycle")],
        )
        created_nearmisses.extend(
            analyze_near_misses(
                traj_cut,
                camera_id="CAM-VJA-02",
                road_segment_id="AP-VJA-ELURU-NE",
                location_name="Eluru Road - Gunadala (Sample)",
                latitude=16.5138,
                longitude=80.6520,
                persist=True,
            )
        )
        counts["near_miss_events"] = len(created_nearmisses)

    # 3. Sample Emergency Vehicle Corridors (Module 3)
    if existing["emergency_events"] == 0:
        emg1 = create_emergency_event(
            vehicle_type="ambulance",
            current_location="Benz Circle Eastbound (Sample)",
            current_lat=16.4970,
            current_lon=80.6562,
            destination_name="GGH Vijayawada Trauma Center",
            destination_lat=16.5125,
            destination_lon=80.6358,
            camera_id="CAM-VJA-01",
            road_segment_id="AP-VJA-BENZ-E",
            confidence=0.89,
            segment_congestion={"AP-VJA-BENZ-E": "High", "AP-VJA-BRTS-N": "Moderate"},
            persist=True,
        )
        emg2 = create_emergency_event(
            vehicle_type="fire_truck",
            current_location="Patamata Bandar Rd (Sample)",
            current_lat=16.4835,
            current_lon=80.6708,
            destination_name="Ramavarappadu Ring Junction",
            destination_lat=16.5162,
            destination_lon=80.6745,
            camera_id="CAM-VJA-02",
            road_segment_id="AP-VJA-INNER-N",
            confidence=0.84,
            segment_congestion={"AP-VJA-INNER-N": "Moderate"},
            persist=True,
        )
        created_emergencies.extend([emg1, emg2])
        counts["emergency_events"] = len(created_emergencies)

    # 4. Sample Wrong-Way & Stop-Line Violations (Module 4)
    if existing["wrong_way_events"] == 0:
        obs_ww = [
            {"frame_idx": f, "time_sec": (f - 1) * 0.25, "track_id": 601, "label": "car", "conf": 0.93, "x1": 600 - f * 48, "y1": 125, "x2": 668 - f * 48, "y2": 175}
            for f in range(1, 9)
        ]
        traj_ww = build_trajectories_from_observations(obs_ww, video_name="sample_benz_wrongway")
        traj_ww.saved_frames[7] = _make_sample_road_frame(
            "CAM-VJA-01 Wrong-Way Eastbound Lane",
            [(216, 125, 284, 175, (60, 60, 235), "#601 Wrong-Way Car (270 deg)")],
        )
        ww_events = detect_wrong_way_and_dangerous_movements(
            traj_ww,
            camera_id="CAM-VJA-01",
            road_segment_id="AP-VJA-BENZ-E",
            location_name="Benz Circle Eastbound (Sample)",
            latitude=16.4974,
            longitude=80.6540,
            permitted_direction_deg=90.0,
            direction_tolerance_deg=110.0,
            min_consistent_frames=4,
            stop_line_norm=[[0.5, 0.0], [0.5, 1.0]],
            persist=True,
        )
        created_wrongways.extend(ww_events)
        counts["wrong_way_events"] = len(created_wrongways)

    # 5. Sample Digital Twin Simulations (Module 5)
    if existing["simulation_results"] == 0:
        for sc in ("normal_traffic", "road_accident", "peak_hour_traffic"):
            run_digital_twin_simulation(scenario_type=sc, persist=True)
        counts["simulation_results"] = 3

    # 6. Central AI Recommendations (correlate seeded events)
    if existing["ai_recommendations"] == 0 and (created_incidents or created_nearmisses or created_emergencies or created_wrongways):
        recs = correlate_and_recommend(
            incidents=created_incidents,
            near_misses=created_nearmisses,
            emergencies=created_emergencies,
            wrong_ways=created_wrongways,
            road_segment_id="AP-VJA-BENZ-E",
            camera_id="CAM-VJA-01",
        )
        counts["ai_recommendations"] = len(recs)

    return counts
