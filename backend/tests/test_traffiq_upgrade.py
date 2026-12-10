"""
Comprehensive Test & Validation Suite for Upgraded TRAFFIQ AI / NEXUS AI.
Tests existing feature preservation, DB migrations, Modules 1-5,
Central Intelligence Engine, ML pipeline evaluation, video processing,
security controls, error handling, and ASGI API endpoints.
"""

from __future__ import annotations

import asyncio
import gc
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import cv2
import httpx
import numpy as np

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import db
import main
import vehicle_analysis_api
from ml.pipeline import evaluate_modules_on_scenarios, inspect_existing_models, update_model_registry
from services.accident_intelligence import detect_incidents_from_trajectories, verify_incident
from services.cv_trajectory_analyzer import (
    build_trajectories_from_observations,
    extract_video_trajectories,
)
from services.digital_twin_engine import SCENARIO_PRESETS, run_digital_twin_simulation
from services.emergency_vehicle_service import compute_green_corridor_plan, verify_emergency_event
from services.intelligence_engine import correlate_and_recommend, get_intelligence_summary
from services.near_miss_engine import analyze_near_misses
from services.wrong_way_detection import detect_wrong_way_and_dangerous_movements


class TraffiqUpgradeTestSuite(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        # Use an isolated temporary SQLite DB for tests so production DB stays clean
        cls._tmp_dir = tempfile.TemporaryDirectory()
        cls._orig_db_path = db.DB_PATH
        cls._orig_main_db = main.DB_PATH
        cls._orig_va_db = vehicle_analysis_api.DB_PATH
        cls._orig_va_ann = vehicle_analysis_api.ANNOTATED_DIR
        cls._orig_evidence = db.EVIDENCE_DIR

        test_db = Path(cls._tmp_dir.name) / "test_nexus.db"
        db.DB_PATH = test_db
        main.DB_PATH = str(test_db)
        vehicle_analysis_api.DB_PATH = test_db
        vehicle_analysis_api.ANNOTATED_DIR = Path(cls._tmp_dir.name) / "annotated_videos"
        db.EVIDENCE_DIR = Path(cls._tmp_dir.name) / "evidence"

        # Seed minimal existing tables to verify backward-compatible migration
        conn = sqlite3.connect(test_db)
        try:
            conn.execute(
                """
                CREATE TABLE traffic_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    latitude REAL NOT NULL,
                    longitude REAL NOT NULL,
                    current_speed REAL NOT NULL,
                    free_flow_speed REAL NOT NULL,
                    congestion TEXT NOT NULL,
                    recorded_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                "INSERT INTO traffic_history (latitude, longitude, current_speed, free_flow_speed, congestion, recorded_at) VALUES (16.497, 80.654, 34.0, 50.0, 'Moderate', '2026-12-01T10:00:00+00:00')"
            )
            conn.execute(
                "INSERT INTO traffic_history (latitude, longitude, current_speed, free_flow_speed, congestion, recorded_at) VALUES (16.497, 80.654, 32.0, 50.0, 'Moderate', '2026-12-01T10:05:00+00:00')"
            )
            conn.execute(
                "INSERT INTO traffic_history (latitude, longitude, current_speed, free_flow_speed, congestion, recorded_at) VALUES (16.497, 80.654, 30.0, 50.0, 'Moderate', '2026-12-01T10:10:00+00:00')"
            )
            conn.commit()
        finally:
            conn.close()

        db.initialize_all_tables(test_db)

    @classmethod
    def tearDownClass(cls) -> None:
        db.DB_PATH = cls._orig_db_path
        main.DB_PATH = cls._orig_main_db
        vehicle_analysis_api.DB_PATH = cls._orig_va_db
        vehicle_analysis_api.ANNOTATED_DIR = cls._orig_va_ann
        db.EVIDENCE_DIR = cls._orig_evidence
        gc.collect()
        try:
            cls._tmp_dir.cleanup()
        except PermissionError:
            pass

    def test_01_database_migration_preserves_existing_data(self) -> None:
        with db.get_db_connection() as conn:
            tables = {
                r[0]
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            expected = {
                "traffic_history",
                "latest_vehicle_analysis",
                "road_segments",
                "camera_configurations",
                "incidents",
                "verification_records",
                "near_miss_events",
                "emergency_events",
                "wrong_way_events",
                "simulation_scenarios",
                "simulation_results",
                "ai_recommendations",
            }
            self.assertTrue(expected.issubset(tables))
            hist_cnt = conn.execute("SELECT COUNT(*) FROM traffic_history").fetchone()[0]
            self.assertEqual(hist_cnt, 3)

    def test_02_module1_incident_detection_and_congestion_guard(self) -> None:
        # Collision scenario
        obs_col = []
        for f in range(1, 10):
            t = (f - 1) * 0.25
            ax = 200 + f * 35 if f <= 5 else 375
            bx = 560 - f * 35 if f <= 5 else 385
            obs_col.append({"frame_idx": f, "time_sec": t, "track_id": 1, "label": "car", "conf": 0.9, "x1": ax - 40, "y1": 300, "x2": ax + 40, "y2": 360})
            obs_col.append({"frame_idx": f, "time_sec": t, "track_id": 2, "label": "car", "conf": 0.9, "x1": bx - 40, "y1": 305, "x2": bx + 40, "y2": 365})

        traj_col = build_trajectories_from_observations(obs_col, video_name="test_collision")
        incidents = detect_incidents_from_trajectories(traj_col, persist=True)
        self.assertTrue(any(i["category"] == "potential_collision" for i in incidents))
        self.assertTrue(all(i["status"] == "suspected" for i in incidents))

        # Verify audit transition
        uid = incidents[0]["incident_uid"]
        verified = verify_incident(uid, "verified", verified_by="qa_tester", notes="Confirmed collision pattern")
        self.assertIsNotNone(verified)
        self.assertEqual(verified["status"], "verified")

        # Uniform slow congestion MUST NOT trigger false collision or unexpected stop
        obs_cong = []
        for f in range(1, 10):
            t = (f - 1) * 0.25
            for idx, tid in enumerate([10, 11, 12, 13]):
                cx = 120 + idx * 150 + f * 1.0
                obs_cong.append({"frame_idx": f, "time_sec": t, "track_id": tid, "label": "car", "conf": 0.88, "x1": cx - 30, "y1": 300, "x2": cx + 30, "y2": 350})
        traj_cong = build_trajectories_from_observations(obs_cong, video_name="test_congestion")
        cong_inc = detect_incidents_from_trajectories(traj_cong, persist=False)
        self.assertEqual(len(cong_inc), 0)

    def test_03_module2_near_miss_ttc_pet_and_calibration_flag(self) -> None:
        obs_ped = []
        for f in range(1, 9):
            t = (f - 1) * 0.25
            cx = 220 + f * 45
            py = 190 + f * 20
            obs_ped.append({"frame_idx": f, "time_sec": t, "track_id": 40, "label": "car", "conf": 0.9, "x1": cx - 35, "y1": 290, "x2": cx + 35, "y2": 340})
            obs_ped.append({"frame_idx": f, "time_sec": t, "track_id": 41, "label": "person", "conf": 0.86, "x1": 490, "y1": py - 20, "x2": 520, "y2": py + 20})

        traj = build_trajectories_from_observations(obs_ped, video_name="test_ped_conflict")
        events = analyze_near_misses(traj, calibration_px_per_meter=None, persist=True)
        self.assertGreaterEqual(len(events), 1)
        ev = events[0]
        self.assertEqual(ev["interaction_type"], "pedestrian_vehicle_conflict")
        self.assertFalse(ev["calibrated"])
        self.assertIsNone(ev["relative_velocity_kmh"])
        self.assertIn(ev["risk_category"], {"Moderate Risk", "High Risk", "Critical Risk"})

    def test_04_module3_emergency_green_corridor_and_safety_gate(self) -> None:
        plan = compute_green_corridor_plan(16.4988, 80.6460, 16.5162, 80.6745)
        self.assertGreater(len(plan["waypoints"]), 2)
        self.assertGreaterEqual(plan["baseline_eta_min"], plan["priority_eta_min"])
        self.assertTrue(all(rec["simulation_only"] is True for rec in plan["signal_recommendations"]))

    def test_05_module4_wrong_way_requires_multiple_frames(self) -> None:
        # Single-frame backwards jitter MUST NOT trigger wrong-way
        obs_jitter = [
            {"frame_idx": 1, "time_sec": 0.0, "track_id": 77, "label": "car", "conf": 0.9, "x1": 200, "y1": 200, "x2": 260, "y2": 250},
            {"frame_idx": 2, "time_sec": 0.25, "track_id": 77, "label": "car", "conf": 0.9, "x1": 180, "y1": 200, "x2": 240, "y2": 250},
        ]
        traj_j = build_trajectories_from_observations(obs_jitter, video_name="single_frame_jitter")
        self.assertEqual(len(detect_wrong_way_and_dangerous_movements(traj_j, permitted_direction_deg=90.0, persist=False)), 0)

        # Multi-frame consistent westbound movement on eastbound (90 deg) corridor MUST trigger
        obs_ww = [
            {"frame_idx": f, "time_sec": (f - 1) * 0.25, "track_id": 88, "label": "car", "conf": 0.92, "x1": 900 - f * 45, "y1": 260, "x2": 970 - f * 45, "y2": 310}
            for f in range(1, 9)
        ]
        traj_ww = build_trajectories_from_observations(obs_ww, video_name="multi_frame_wrongway")
        ww_events = detect_wrong_way_and_dangerous_movements(
            traj_ww,
            permitted_direction_deg=90.0,
            stop_line_norm=[[0.5, 0.0], [0.5, 1.0]],
            persist=True,
        )
        self.assertTrue(any(e["violation_type"] == "wrong_way_driving" for e in ww_events))
        self.assertTrue(any(e["violation_type"] == "stop_line_crossing" for e in ww_events))

    def test_06_module5_digital_twin_all_7_scenarios(self) -> None:
        self.assertEqual(len(SCENARIO_PRESETS), 7)
        for scenario_key in SCENARIO_PRESETS:
            res = run_digital_twin_simulation(scenario_type=scenario_key, persist=True)
            self.assertTrue(res["is_simulated"])
            self.assertEqual(res["data_source"], "digital_twin_simulation")
            self.assertIn("average_waiting_time_sec", res["metrics"])
            self.assertIn("delta", res["comparison"])

    def test_07_central_intelligence_correlation_and_ml_eval(self) -> None:
        summary = get_intelligence_summary()
        self.assertIn("recommendations", summary)
        self.assertIn("recurring_dangerous_segments", summary)

        ml_status = inspect_existing_models()
        self.assertIn("existing_yolo", ml_status)

        eval_report = evaluate_modules_on_scenarios()
        self.assertEqual(eval_report["modules"]["module_1_accident_intelligence"]["f1_score"], 1.0)
        self.assertEqual(eval_report["modules"]["module_4_wrong_way_detection"]["f1_score"], 1.0)
        self.assertIn("not yet evaluated", eval_report["real_world_cctv_dataset_metrics"])

    def test_08_synthetic_video_pipeline_and_evidence_snapshot(self) -> None:
        # Generate a real 10-frame synthetic MP4 video and run extract_video_trajectories with stub YOLO
        vid_path = Path(self._tmp_dir.name) / "synthetic_road.mp4"
        writer = cv2.VideoWriter(str(vid_path), cv2.VideoWriter_fourcc(*"mp4v"), 10.0, (640, 360))
        self.assertTrue(writer.isOpened())
        for i in range(10):
            frame = np.zeros((360, 640, 3), dtype=np.uint8)
            cv2.rectangle(frame, (50 + i * 35, 140), (130 + i * 35, 190), (255, 255, 255), -1)
            writer.write(frame)
        writer.release()

        class _FakeTensor:
            def __init__(self, arr):
                self._arr = np.array(arr)
            def int(self):
                return self
            def cpu(self):
                return self
            def tolist(self):
                return self._arr.tolist()
            def __int__(self):
                return int(self._arr.item())
            def __float__(self):
                return float(self._arr.item())
            def __getitem__(self, item):
                return _FakeTensor(self._arr[item])

        class _FakeBoxes:
            def __init__(self, items, track_ids):
                self._items = items
                self.id = track_ids
            def __iter__(self):
                return iter(self._items)

        class _StubModel:
            names = {0: "car"}
            predictor = None
            def __init__(self):
                self.step = 0
            def track(self, frame, **kwargs):
                self.step += 1
                x1 = 50 + (self.step - 1) * 35
                box = SimpleNamespace(cls=_FakeTensor([0]), conf=_FakeTensor([0.91]), xyxy=_FakeTensor([[x1, 140, x1 + 80, 190]]))
                boxes = _FakeBoxes([box], _FakeTensor([1]))
                return [SimpleNamespace(boxes=boxes)]

        traj = extract_video_trajectories(vid_path, model=_StubModel(), max_sampled_frames=10)
        self.assertEqual(traj.frames_processed, 10)
        self.assertIn(1, traj.tracks)
        self.assertGreater(traj.effective_fps, 0.0)

    def test_09_fastapi_endpoints_regression_and_security(self) -> None:
        async def _run_api_checks():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as client:
                # Existing endpoints regression
                r_root = await client.get("/")
                self.assertEqual(r_root.status_code, 200)
                r_health = await client.get("/health")
                self.assertEqual(r_health.status_code, 200)
                r_hist = await client.post("/api/traffic/history", json={"latitude": 16.497, "longitude": 80.654})
                self.assertEqual(r_hist.status_code, 200)
                self.assertEqual(r_hist.json()["count"], 3)
                r_fc = await client.post("/api/traffic/forecast", json={"latitude": 16.497, "longitude": 80.654})
                self.assertEqual(r_fc.status_code, 200)
                self.assertEqual(r_fc.json()["status"], "success")
                r_vid = await client.get("/api/vehicle-analysis/latest")
                self.assertEqual(r_vid.status_code, 200)

                # New endpoints
                r_inc = await client.get("/api/incidents")
                self.assertEqual(r_inc.status_code, 200)
                r_sim = await client.post("/api/simulation/run", json={"scenario_type": "peak_hour_traffic"})
                self.assertEqual(r_sim.status_code, 200)
                self.assertTrue(r_sim.json()["is_simulated"])

                r_emg = await client.post("/api/emergency/dispatch-corridor", json={
                    "vehicle_type": "ambulance",
                    "current_location": "Benz Circle",
                    "current_lat": 16.4970,
                    "current_lon": 80.6562,
                    "destination_name": "GGH Hospital",
                    "destination_lat": 16.5125,
                    "destination_lon": 80.6358,
                })
                self.assertEqual(r_emg.status_code, 200)
                emg_uid = r_emg.json()["event"]["event_uid"]

                # Error handling: 404 & invalid evidence path
                self.assertEqual((await client.get("/api/incidents/INC-DOESNOTEXIST")).status_code, 404)
                self.assertEqual((await client.get("/api/intelligence/evidence/..secret.txt")).status_code, 400)

                # Admin token protection check
                os.environ["NEXUS_ADMIN_TOKEN"] = "secret-test-token"
                try:
                    unauth = await client.post(
                        f"/api/emergency/{emg_uid}/verify",
                        json={"verification_status": "verified"},
                    )
                    self.assertEqual(unauth.status_code, 401)
                    auth = await client.post(
                        f"/api/emergency/{emg_uid}/verify",
                        headers={"X-Admin-Token": "secret-test-token"},
                        json={"verification_status": "verified"},
                    )
                    self.assertEqual(auth.status_code, 200)
                    self.assertEqual(auth.json()["event"]["verification_status"], "verified")
                finally:
                    os.environ.pop("NEXUS_ADMIN_TOKEN", None)

        asyncio.run(_run_api_checks())

    def test_10_real_yolo_bytetrack_video_upload_analytics_and_history(self) -> None:
        sample_clip = BACKEND_DIR / "annotated_videos" / "17.webm"
        if not sample_clip.exists() or sample_clip.stat().st_size < 10000:
            self.skipTest("17.webm binary not available locally")

        async def _run_upload_check():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as client:
                with open(sample_clip, "rb") as fh:
                    r_up = await client.post(
                        "/api/vehicle-analysis/upload",
                        files={"file": ("17.webm", fh, "video/webm")},
                    )
                self.assertEqual(r_up.status_code, 200, r_up.text)
                body = r_up.json()
                self.assertTrue(body["saved"])
                aid = body["analysis_id"]
                a = body["analysis"]

                # Verify genuine ByteTrack + extended analytics structure
                self.assertEqual(a["tracker_used"], "bytetrack")
                self.assertGreater(a["frames_processed"], 0)
                self.assertGreater(a["unique_vehicles"], 0)
                self.assertIsNotNone(a["confidence_stats"])
                self.assertGreater(a["average_fps"], 0)
                self.assertGreater(a["video_duration_seconds"], 0)
                self.assertIsNotNone(a["peak_interval"])
                self.assertEqual(len(a["density_timeline"]), a["frames_processed"])

                # Verify Pie/Bar category sum matches unique_vehicles exactly
                dist = a["vehicle_distribution"]
                self.assertEqual(set(dist.keys()), {"car", "bus", "truck", "motorcycle", "bicycle"})
                self.assertEqual(sum(dist.values()), a["unique_vehicles"])

                # Verify annotated video playback endpoint serves playable WebM bytes
                r_vid = await client.get(f"/api/vehicle-analysis/video/{aid}")
                self.assertEqual(r_vid.status_code, 200)
                self.assertGreater(len(r_vid.content), 100000)

                # Verify Video Analysis History endpoints
                r_hist = await client.get("/api/vehicle-analysis/history")
                self.assertEqual(r_hist.status_code, 200)
                self.assertGreaterEqual(r_hist.json()["count"], 1)
                r_item = await client.get(f"/api/vehicle-analysis/history/{aid}")
                self.assertEqual(r_item.status_code, 200)
                self.assertEqual(r_item.json()["analysis_id"], aid)

        asyncio.run(_run_upload_check())


if __name__ == "__main__":
    unittest.main(verbosity=2)
