"""
NEXUS AI / TRAFFIQ AI - Backward-Compatible Database Manager & Migrations.
Extends nexus_traffic_history.db without altering existing traffic_history
or latest_vehicle_analysis tables.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "nexus_traffic_history.db"
EVIDENCE_DIR = BASE_DIR / "evidence"


def utc_now_iso() -> str:
    """Return consistent UTC ISO-8601 timestamp."""
    return datetime.now(timezone.utc).isoformat()


class _AutoCloseConnection(sqlite3.Connection):
    """SQLite connection that commits/rolls back AND closes on context-manager exit."""

    def __exit__(self, exc_type, exc_val, exc_tb):
        try:
            return super().__exit__(exc_type, exc_val, exc_tb)
        finally:
            self.close()


def get_db_connection(db_path: Path | None = None) -> sqlite3.Connection:
    """Open SQLite connection with row_factory and foreign keys enabled."""
    target = Path(db_path) if db_path else DB_PATH
    conn = sqlite3.connect(
        target,
        timeout=15.0,
        check_same_thread=False,
        factory=_AutoCloseConnection,
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn


SCHEMA_STATEMENTS: list[str] = [
    # Preserve existing core tables defensively
    """
    CREATE TABLE IF NOT EXISTS traffic_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        latitude REAL NOT NULL,
        longitude REAL NOT NULL,
        current_speed REAL NOT NULL,
        free_flow_speed REAL NOT NULL,
        congestion TEXT NOT NULL,
        recorded_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS latest_vehicle_analysis (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL,
        payload TEXT NOT NULL
    )
    """,
    # Schema migration tracking
    """
    CREATE TABLE IF NOT EXISTS schema_migrations (
        version TEXT PRIMARY KEY,
        applied_at TEXT NOT NULL,
        description TEXT NOT NULL
    )
    """,
    # 1. Road segments (configurable road network & direction metadata)
    """
    CREATE TABLE IF NOT EXISTS road_segments (
        segment_id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        road_code TEXT NOT NULL,
        start_lat REAL NOT NULL,
        start_lon REAL NOT NULL,
        end_lat REAL NOT NULL,
        end_lon REAL NOT NULL,
        lanes INTEGER NOT NULL DEFAULT 2,
        permitted_direction_deg REAL NOT NULL DEFAULT 90.0,
        speed_limit_kmh REAL NOT NULL DEFAULT 50.0,
        one_way INTEGER NOT NULL DEFAULT 0,
        metadata_json TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL
    )
    """,
    # 2. Camera configurations (calibration, direction, rules, stop-lines)
    """
    CREATE TABLE IF NOT EXISTS camera_configurations (
        camera_id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        road_segment_id TEXT,
        latitude REAL NOT NULL,
        longitude REAL NOT NULL,
        fps REAL NOT NULL DEFAULT 24.0,
        calibration_px_per_meter REAL,
        calibrated INTEGER NOT NULL DEFAULT 0,
        permitted_direction_deg REAL NOT NULL DEFAULT 90.0,
        direction_tolerance_deg REAL NOT NULL DEFAULT 110.0,
        stop_line_json TEXT NOT NULL DEFAULT '[]',
        lane_polygons_json TEXT NOT NULL DEFAULT '[]',
        rules_json TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        FOREIGN KEY (road_segment_id) REFERENCES road_segments(segment_id) ON DELETE SET NULL
    )
    """,
    # 3. Incidents (Module 1: AI Accident & Incident Intelligence)
    """
    CREATE TABLE IF NOT EXISTS incidents (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        incident_uid TEXT NOT NULL UNIQUE,
        dedupe_key TEXT NOT NULL UNIQUE,
        category TEXT NOT NULL,
        title TEXT NOT NULL,
        description TEXT NOT NULL,
        camera_id TEXT,
        road_segment_id TEXT,
        location_name TEXT NOT NULL,
        latitude REAL,
        longitude REAL,
        severity TEXT NOT NULL,
        confidence REAL NOT NULL,
        status TEXT NOT NULL DEFAULT 'suspected',
        evidence_path TEXT,
        evidence_summary_json TEXT NOT NULL DEFAULT '{}',
        pre_event_summary_json TEXT NOT NULL DEFAULT '{}',
        post_event_summary_json TEXT NOT NULL DEFAULT '{}',
        recommended_response TEXT NOT NULL,
        detected_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        analysis_id INTEGER
    )
    """,
    # 4. Verification records (Audit log for human verification)
    """
    CREATE TABLE IF NOT EXISTS verification_records (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        entity_type TEXT NOT NULL,
        entity_id TEXT NOT NULL,
        previous_status TEXT NOT NULL,
        new_status TEXT NOT NULL,
        verified_by TEXT NOT NULL,
        notes TEXT NOT NULL DEFAULT '',
        verified_at TEXT NOT NULL
    )
    """,
    # 5. Near-miss events (Module 2: Predictive Road Safety)
    """
    CREATE TABLE IF NOT EXISTS near_miss_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        event_uid TEXT NOT NULL UNIQUE,
        dedupe_key TEXT NOT NULL UNIQUE,
        camera_id TEXT,
        road_segment_id TEXT,
        location_name TEXT NOT NULL DEFAULT 'Unassigned camera',
        latitude REAL,
        longitude REAL,
        track_id_a INTEGER NOT NULL,
        track_id_b INTEGER NOT NULL,
        object_type_a TEXT NOT NULL,
        object_type_b TEXT NOT NULL,
        interaction_type TEXT NOT NULL,
        ttc_seconds REAL,
        pet_seconds REAL,
        relative_velocity_px_s REAL NOT NULL,
        relative_velocity_kmh REAL,
        trajectory_overlap REAL NOT NULL DEFAULT 0.0,
        sudden_braking_detected INTEGER NOT NULL DEFAULT 0,
        abrupt_turn_detected INTEGER NOT NULL DEFAULT 0,
        risk_score REAL NOT NULL,
        risk_category TEXT NOT NULL,
        calibrated INTEGER NOT NULL DEFAULT 0,
        evidence_path TEXT,
        trajectory_json TEXT NOT NULL DEFAULT '{}',
        detected_at TEXT NOT NULL,
        analysis_id INTEGER
    )
    """,
    # 6. Emergency vehicle events (Module 3: Green Corridor & Priority)
    """
    CREATE TABLE IF NOT EXISTS emergency_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        event_uid TEXT NOT NULL UNIQUE,
        vehicle_type TEXT NOT NULL,
        track_id INTEGER,
        camera_id TEXT,
        road_segment_id TEXT,
        current_location TEXT NOT NULL,
        current_lat REAL NOT NULL,
        current_lon REAL NOT NULL,
        destination_name TEXT NOT NULL,
        destination_lat REAL NOT NULL,
        destination_lon REAL NOT NULL,
        heading_deg REAL,
        confidence REAL NOT NULL,
        verification_status TEXT NOT NULL DEFAULT 'pending_verification',
        route_priority_status TEXT NOT NULL DEFAULT 'recommended',
        congestion_level TEXT NOT NULL DEFAULT 'Moderate',
        baseline_eta_min REAL NOT NULL,
        priority_eta_min REAL NOT NULL,
        time_saved_min REAL NOT NULL,
        suggested_route_json TEXT NOT NULL DEFAULT '[]',
        signal_recommendations_json TEXT NOT NULL DEFAULT '[]',
        evidence_path TEXT,
        detected_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    # 7. Wrong-way & dangerous movement events (Module 4)
    """
    CREATE TABLE IF NOT EXISTS wrong_way_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        event_uid TEXT NOT NULL UNIQUE,
        dedupe_key TEXT NOT NULL UNIQUE,
        track_id INTEGER NOT NULL,
        camera_id TEXT,
        road_segment_id TEXT,
        location_name TEXT NOT NULL DEFAULT 'Configured corridor',
        latitude REAL,
        longitude REAL,
        violation_type TEXT NOT NULL,
        permitted_direction_deg REAL,
        observed_direction_deg REAL,
        angular_deviation_deg REAL,
        consistent_frames INTEGER NOT NULL DEFAULT 0,
        confidence REAL NOT NULL,
        severity TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'suspected',
        evidence_path TEXT,
        trajectory_json TEXT NOT NULL DEFAULT '{}',
        detected_at TEXT NOT NULL,
        analysis_id INTEGER
    )
    """,
    # 8. Digital Twin scenarios (Module 5)
    """
    CREATE TABLE IF NOT EXISTS simulation_scenarios (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        scenario_uid TEXT NOT NULL UNIQUE,
        name TEXT NOT NULL,
        scenario_type TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        network_json TEXT NOT NULL,
        parameters_json TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    # 9. Digital Twin simulation results (Module 5)
    """
    CREATE TABLE IF NOT EXISTS simulation_results (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        result_uid TEXT NOT NULL UNIQUE,
        scenario_id INTEGER,
        scenario_type TEXT NOT NULL,
        metrics_json TEXT NOT NULL,
        comparison_json TEXT NOT NULL DEFAULT '{}',
        intersection_performance_json TEXT NOT NULL DEFAULT '[]',
        is_simulated INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL,
        FOREIGN KEY (scenario_id) REFERENCES simulation_scenarios(id) ON DELETE SET NULL
    )
    """,
    # 10. Central AI recommendations & correlation engine
    """
    CREATE TABLE IF NOT EXISTS ai_recommendations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        rec_uid TEXT NOT NULL UNIQUE,
        dedupe_key TEXT NOT NULL UNIQUE,
        source_module TEXT NOT NULL,
        source_event_id TEXT NOT NULL,
        road_segment_id TEXT,
        priority_score REAL NOT NULL,
        risk_level TEXT NOT NULL,
        what_detected TEXT NOT NULL,
        why_detected TEXT NOT NULL,
        supporting_evidence_json TEXT NOT NULL DEFAULT '[]',
        estimated_risk TEXT NOT NULL,
        recommended_action TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'active',
        created_at TEXT NOT NULL
    )
    """,
]

INDEX_STATEMENTS: list[str] = [
    "CREATE INDEX IF NOT EXISTS idx_traffic_history_coords ON traffic_history (latitude, longitude, id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_incidents_status_sev ON incidents (status, severity, detected_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_incidents_segment ON incidents (road_segment_id, detected_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_incidents_camera ON incidents (camera_id, detected_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_verifications_entity ON verification_records (entity_type, entity_id, verified_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_nearmiss_risk ON near_miss_events (risk_category, risk_score DESC, detected_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_nearmiss_segment ON near_miss_events (road_segment_id, detected_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_emergency_status ON emergency_events (verification_status, route_priority_status, detected_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_wrongway_segment ON wrong_way_events (road_segment_id, violation_type, detected_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_sim_results_created ON simulation_results (scenario_type, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_ai_rec_priority ON ai_recommendations (status, priority_score DESC, created_at DESC)",
]


DEFAULT_ROAD_SEGMENTS: list[dict[str, Any]] = [
    {
        "segment_id": "AP-VJA-BENZ-E",
        "name": "Benz Circle - MG Road Eastbound",
        "road_code": "NH-16 / MG Road",
        "start_lat": 16.4988,
        "start_lon": 80.6460,
        "end_lat": 16.4970,
        "end_lon": 80.6562,
        "lanes": 3,
        "permitted_direction_deg": 95.0,
        "speed_limit_kmh": 50.0,
        "one_way": 1,
        "metadata": {"city": "Vijayawada", "junction": "Benz Circle", "node_from": "MG_WEST", "node_to": "BENZ_CIRCLE"},
    },
    {
        "segment_id": "AP-VJA-NH16-N",
        "name": "NH-16 Ramavarappadu Ring Northbound",
        "road_code": "NH-16",
        "start_lat": 16.4970,
        "start_lon": 80.6562,
        "end_lat": 16.5162,
        "end_lon": 80.6745,
        "lanes": 3,
        "permitted_direction_deg": 42.0,
        "speed_limit_kmh": 65.0,
        "one_way": 1,
        "metadata": {"city": "Vijayawada", "junction": "Ramavarappadu", "node_from": "BENZ_CIRCLE", "node_to": "RAMAVARAPPADU"},
    },
    {
        "segment_id": "AP-VJA-BANDAR-S",
        "name": "Bandar Road - Patamata Southbound",
        "road_code": "Bandar Rd",
        "start_lat": 16.4970,
        "start_lon": 80.6562,
        "end_lat": 16.4835,
        "end_lon": 80.6708,
        "lanes": 2,
        "permitted_direction_deg": 135.0,
        "speed_limit_kmh": 45.0,
        "one_way": 0,
        "metadata": {"city": "Vijayawada", "junction": "Patamata", "node_from": "BENZ_CIRCLE", "node_to": "PATAMATA"},
    },
    {
        "segment_id": "AP-VJA-ELURU-NE",
        "name": "Eluru Road - Gunadala Corridor",
        "road_code": "Eluru Rd",
        "start_lat": 16.5125,
        "start_lon": 80.6358,
        "end_lat": 16.5162,
        "end_lon": 80.6745,
        "lanes": 2,
        "permitted_direction_deg": 84.0,
        "speed_limit_kmh": 45.0,
        "one_way": 0,
        "metadata": {"city": "Vijayawada", "junction": "Gunadala", "node_from": "CONTROL_ROOM", "node_to": "RAMAVARAPPADU"},
    },
    {
        "segment_id": "AP-VJA-INNER-N",
        "name": "Inner Ring Road - Kanuru Link",
        "road_code": "IRR",
        "start_lat": 16.4835,
        "start_lon": 80.6708,
        "end_lat": 16.5162,
        "end_lon": 80.6745,
        "lanes": 2,
        "permitted_direction_deg": 5.0,
        "speed_limit_kmh": 60.0,
        "one_way": 0,
        "metadata": {"city": "Vijayawada", "junction": "Kanuru", "node_from": "PATAMATA", "node_to": "RAMAVARAPPADU"},
    },
    {
        "segment_id": "AP-VJA-BRTS-N",
        "name": "BRTS Corridor - Hospital Approach",
        "road_code": "BRTS",
        "start_lat": 16.4988,
        "start_lon": 80.6460,
        "end_lat": 16.5125,
        "end_lon": 80.6358,
        "lanes": 2,
        "permitted_direction_deg": 325.0,
        "speed_limit_kmh": 40.0,
        "one_way": 0,
        "metadata": {"city": "Vijayawada", "junction": "GGH Hospital", "node_from": "MG_WEST", "node_to": "CONTROL_ROOM"},
    },
]

DEFAULT_CAMERAS: list[dict[str, Any]] = [
    {
        "camera_id": "CAM-VJA-01",
        "name": "Benz Circle Eastbound Cam 01",
        "road_segment_id": "AP-VJA-BENZ-E",
        "latitude": 16.4974,
        "longitude": 80.6540,
        "fps": 24.0,
        "calibration_px_per_meter": None,
        "calibrated": 0,
        "permitted_direction_deg": 90.0,
        "direction_tolerance_deg": 110.0,
        "stop_line": [[0.15, 0.72], [0.85, 0.72]],
        "lanes": [],
        "rules": {
            "unexpected_stop_seconds": 3.0,
            "collision_iou_threshold": 0.12,
            "wrong_way_min_frames": 4,
            "wrong_way_min_displacement_px": 22.0,
        },
    },
    {
        "camera_id": "CAM-VJA-02",
        "name": "NH-16 Ramavarappadu Flyover Cam 02",
        "road_segment_id": "AP-VJA-NH16-N",
        "latitude": 16.5060,
        "longitude": 80.6650,
        "fps": 24.0,
        "calibration_px_per_meter": None,
        "calibrated": 0,
        "permitted_direction_deg": 45.0,
        "direction_tolerance_deg": 110.0,
        "stop_line": [],
        "lanes": [],
        "rules": {
            "unexpected_stop_seconds": 3.0,
            "collision_iou_threshold": 0.12,
            "wrong_way_min_frames": 4,
            "wrong_way_min_displacement_px": 22.0,
        },
    },
]


def initialize_all_tables(db_path: Path | None = None) -> None:
    """Create all tables and indexes idempotently without disturbing existing data."""
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    now = utc_now_iso()

    with get_db_connection(db_path) as conn:
        for stmt in SCHEMA_STATEMENTS:
            conn.execute(stmt)
        for idx_stmt in INDEX_STATEMENTS:
            conn.execute(idx_stmt)

        # Record migration v2.0.0 if not already applied
        existing_mig = conn.execute(
            "SELECT version FROM schema_migrations WHERE version = ?",
            ("2.0.0_traffiq_intelligence",),
        ).fetchone()
        if not existing_mig:
            conn.execute(
                """
                INSERT INTO schema_migrations (version, applied_at, description)
                VALUES (?, ?, ?)
                """,
                (
                    "2.0.0_traffiq_intelligence",
                    now,
                    "Add tables for incidents, near-miss, emergency corridor, wrong-way, digital twin, road segments, camera configs, verification logs, and AI recommendations.",
                ),
            )

        # Seed default road network & camera geometry ONLY if empty (configuration metadata, not fake events)
        seg_count = conn.execute("SELECT COUNT(*) FROM road_segments").fetchone()[0]
        if seg_count == 0:
            for seg in DEFAULT_ROAD_SEGMENTS:
                conn.execute(
                    """
                    INSERT INTO road_segments (
                        segment_id, name, road_code, start_lat, start_lon,
                        end_lat, end_lon, lanes, permitted_direction_deg,
                        speed_limit_kmh, one_way, metadata_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        seg["segment_id"],
                        seg["name"],
                        seg["road_code"],
                        seg["start_lat"],
                        seg["start_lon"],
                        seg["end_lat"],
                        seg["end_lon"],
                        seg["lanes"],
                        seg["permitted_direction_deg"],
                        seg["speed_limit_kmh"],
                        seg["one_way"],
                        json.dumps(seg["metadata"]),
                        now,
                    ),
                )

        cam_count = conn.execute("SELECT COUNT(*) FROM camera_configurations").fetchone()[0]
        if cam_count == 0:
            for cam in DEFAULT_CAMERAS:
                conn.execute(
                    """
                    INSERT INTO camera_configurations (
                        camera_id, name, road_segment_id, latitude, longitude,
                        fps, calibration_px_per_meter, calibrated,
                        permitted_direction_deg, direction_tolerance_deg,
                        stop_line_json, lane_polygons_json, rules_json,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        cam["camera_id"],
                        cam["name"],
                        cam["road_segment_id"],
                        cam["latitude"],
                        cam["longitude"],
                        cam["fps"],
                        cam["calibration_px_per_meter"],
                        cam["calibrated"],
                        cam["permitted_direction_deg"],
                        cam["direction_tolerance_deg"],
                        json.dumps(cam["stop_line"]),
                        json.dumps(cam["lanes"]),
                        json.dumps(cam["rules"]),
                        now,
                        now,
                    ),
                )
        conn.commit()
