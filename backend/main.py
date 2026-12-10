
import os
import sqlite3
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import List

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

ENV_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
load_dotenv(ENV_PATH)

from db import initialize_all_tables
from seed_samples import seed_default_sample_data
from ws_manager import ws_manager


@asynccontextmanager
async def lifespan(_app: FastAPI):
    import asyncio
    ws_manager.bind_loop(asyncio.get_running_loop())
    initialize_all_tables()
    seed_default_sample_data()
    yield


app = FastAPI(
    title="NEXUS AI / TRAFFIQ AI Traffic Intelligence API",
    version="2.0.0",
    lifespan=lifespan,
)
from vehicle_analysis_api import router as vehicle_analysis_router
from camera_api import router as camera_router
from routers.incidents import router as incidents_router
from routers.safety import router as safety_router
from routers.emergency import router as emergency_router
from routers.simulation import router as simulation_router
from routers.intelligence import router as intelligence_router

DEFAULT_CORS_ORIGINS = [
    "http://127.0.0.1:5500",
    "http://localhost:5500",
    "http://127.0.0.1:5501",
    "http://localhost:5501",
    "http://127.0.0.1:3000",
    "http://localhost:3000",
]
extra_cors_origins = [
    origin.strip().rstrip("/")
    for origin in os.getenv("CORS_ORIGINS", "").split(",")
    if origin.strip()
]
cors_origins = list(dict.fromkeys([*DEFAULT_CORS_ORIGINS, *extra_cors_origins]))
cors_origin_regex = (
    os.getenv("CORS_ORIGIN_REGEX", r"https://.*\.onrender\.com").strip() or None
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_origin_regex=cors_origin_regex,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

_PLACEHOLDER_TOMTOM_KEYS = {
    "",
    "PASTE_YOUR_TOMTOM_API_KEY_HERE",
    "YOUR_TOMTOM_API_KEY_HERE",
}


def get_tomtom_api_key() -> str:
    """Return configured TomTom API key, ignoring unreplaced template placeholders."""
    key = os.getenv("TOMTOM_API_KEY", "").strip()
    if key in _PLACEHOLDER_TOMTOM_KEYS and os.path.exists(ENV_PATH):
        load_dotenv(ENV_PATH, override=True)
        key = os.getenv("TOMTOM_API_KEY", "").strip()
    if key in _PLACEHOLDER_TOMTOM_KEYS:
        return ""
    return key


TOMTOM_API_KEY = get_tomtom_api_key()
TOMTOM_FLOW_URL = (
    "https://api.tomtom.com/traffic/services/4/"
    "flowSegmentData/absolute/10/json"
)

DB_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "nexus_traffic_history.db",
)


class TrafficRequest(BaseModel):
    latitude: float = Field(..., ge=-90, le=90)
    longitude: float = Field(..., ge=-180, le=180)


def get_db_connection():
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    return connection


def initialize_database():
    with get_db_connection() as connection:
        connection.execute(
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
            """
        )


initialize_database()
initialize_all_tables()


def save_traffic_reading(
    latitude: float,
    longitude: float,
    current_speed: float,
    free_flow_speed: float,
    congestion: str,
):
    recorded_at = datetime.now(timezone.utc).isoformat()

    with get_db_connection() as connection:
        connection.execute(
            """
            INSERT INTO traffic_history
            (latitude, longitude, current_speed, free_flow_speed,
             congestion, recorded_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                round(latitude, 4),
                round(longitude, 4),
                current_speed,
                free_flow_speed,
                congestion,
                recorded_at,
            ),
        )


def calculate_congestion(current_speed: float, free_flow_speed: float):
    ratio = (
        current_speed / free_flow_speed
        if free_flow_speed > 0
        else 1.0
    )

    if ratio >= 0.75:
        congestion = "Low"
    elif ratio >= 0.40:
        congestion = "Moderate"
    else:
        congestion = "High"

    return ratio, congestion


@app.get("/")
def root():
    return {
        "project": "NEXUS AI",
        "status": "backend running",
    }


@app.get("/health")
def health():
    return {
        "status": "ok",
        "tomtom_key_configured": bool(get_tomtom_api_key()),
        "history_database": "connected",
        "intelligence_modules": [
            "accident_intelligence",
            "near_miss_prediction",
            "emergency_corridor",
            "wrong_way_detection",
            "digital_twin_simulation",
        ],
        "websocket_clients": ws_manager.active_count,
    }


@app.post("/api/traffic")
async def get_traffic(request: TrafficRequest):
    api_key = get_tomtom_api_key()
    if not api_key:
        raise HTTPException(
            status_code=500,
            detail=(
                "TomTom API key is not configured. "
                "Paste your actual key into backend/.env (TOMTOM_API_KEY=...) or set TOMTOM_API_KEY in your environment."
            ),
        )

    params = {
        "point": f"{request.latitude},{request.longitude}",
        "key": api_key,
    }

    try:
        async with httpx.AsyncClient(timeout=25) as client:
            response = await client.get(
                TOMTOM_FLOW_URL,
                params=params,
            )
    except httpx.RequestError as exc:
        raise HTTPException(
            status_code=502,
            detail="Could not reach TomTom. Check your internet connection.",
        ) from exc

    if response.status_code != 200:
        raise HTTPException(
            status_code=502,
            detail=(
                f"TomTom returned HTTP {response.status_code}. "
                "Check your API key, access, and quota."
            ),
        )

    try:
        flow = response.json()["flowSegmentData"]
        current_speed = float(flow["currentSpeed"])
        free_flow_speed = float(flow["freeFlowSpeed"])
    except (KeyError, TypeError, ValueError):
        raise HTTPException(
            status_code=502,
            detail="TomTom response did not contain expected speed data.",
        )

    ratio, congestion = calculate_congestion(
        current_speed,
        free_flow_speed,
    )

    save_traffic_reading(
        request.latitude,
        request.longitude,
        current_speed,
        free_flow_speed,
        congestion,
    )

    return {
        "latitude": request.latitude,
        "longitude": request.longitude,
        "current_speed": current_speed,
        "free_flow_speed": free_flow_speed,
        "speed_ratio": round(ratio, 2),
        "congestion": congestion,
        "source": "TomTom Traffic Flow API",
        "history_saved": True,
    }


@app.post("/api/traffic/history")
def get_traffic_history(request: TrafficRequest):
    latitude = round(request.latitude, 4)
    longitude = round(request.longitude, 4)

    with get_db_connection() as connection:
        rows = connection.execute(
            """
            SELECT current_speed, free_flow_speed, congestion, recorded_at
            FROM traffic_history
            WHERE latitude = ? AND longitude = ?
            ORDER BY id DESC
            LIMIT 100
            """,
            (latitude, longitude),
        ).fetchall()

    readings = [dict(row) for row in reversed(rows)]

    return {
        "latitude": latitude,
        "longitude": longitude,
        "count": len(readings),
        "readings": readings,
    }


@app.post("/api/traffic/forecast")
def get_traffic_forecast(request: TrafficRequest):
    latitude = round(request.latitude, 4)
    longitude = round(request.longitude, 4)

    with get_db_connection() as connection:
        rows = connection.execute(
            """
            SELECT current_speed, free_flow_speed, recorded_at
            FROM traffic_history
            WHERE latitude = ? AND longitude = ?
            ORDER BY id DESC
            LIMIT 30
            """,
            (latitude, longitude),
        ).fetchall()

    readings = [dict(row) for row in reversed(rows)]

    if len(readings) < 3:
        return {
            "status": "collecting_data",
            "message": (
                "At least 3 traffic readings are needed. "
                "Keep requesting traffic data for this road."
            ),
            "readings_available": len(readings),
            "required_readings": 3,
            "forecast": [],
        }

    try:
        times = [
            datetime.fromisoformat(row["recorded_at"]).timestamp()
            for row in readings
        ]
        speeds = [float(row["current_speed"]) for row in readings]
        free_flow = float(readings[-1]["free_flow_speed"])
    except (ValueError, TypeError):
        raise HTTPException(
            status_code=500,
            detail="Could not process saved traffic history.",
        )

    # Convert timestamps to minutes since the first reading.
    x_values = [(time - times[0]) / 60.0 for time in times]
    y_values = speeds

    x_mean = sum(x_values) / len(x_values)
    y_mean = sum(y_values) / len(y_values)

    denominator = sum((x - x_mean) ** 2 for x in x_values)

    if denominator == 0:
        slope = 0.0
    else:
        slope = sum(
            (x - x_mean) * (y - y_mean)
            for x, y in zip(x_values, y_values)
        ) / denominator

    latest_time = x_values[-1]
    latest_speed = y_values[-1]

    forecast = []

    for minutes_ahead in [5, 10]:
        future_time = latest_time + minutes_ahead
        predicted_speed = y_mean + slope * (
            future_time - x_mean
        )

        predicted_speed = max(
            0.0,
            min(predicted_speed, max(free_flow, latest_speed)),
        )

        ratio, congestion = calculate_congestion(
            predicted_speed,
            free_flow,
        )

        forecast.append(
            {
                "minutes_ahead": minutes_ahead,
                "predicted_speed": round(predicted_speed, 2),
                "speed_ratio": round(ratio, 2),
                "predicted_congestion": congestion,
            }
        )

    return {
        "status": "success",
        "latitude": latitude,
        "longitude": longitude,
        "current_speed": latest_speed,
        "readings_used": len(readings),
        "forecast_method": "recent_speed_trend",
        "forecast": forecast,
    }
app.include_router(vehicle_analysis_router)
app.include_router(camera_router)
app.include_router(incidents_router)
app.include_router(safety_router)
app.include_router(emergency_router)
app.include_router(simulation_router)
app.include_router(intelligence_router)


@app.websocket("/ws/intelligence")
async def intelligence_websocket(websocket: WebSocket):
    await ws_manager.connect(websocket)
    try:
        await websocket.send_json({
            "type": "connected",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "data": {"message": "Connected to TRAFFIQ AI real-time intelligence stream"},
        })
        while True:
            msg = await websocket.receive_text()
            if msg == "ping":
                await websocket.send_json({"type": "pong"})
    except WebSocketDisconnect:
        await ws_manager.disconnect(websocket)
    except Exception:
        await ws_manager.disconnect(websocket)