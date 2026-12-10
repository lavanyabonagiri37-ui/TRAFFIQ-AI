"""
NEXUS AI - Vehicle Analysis API
Stores, returns, and runs YOLO tracking + video analysis on uploaded road videos.
Uses a separate SQLite table and does not modify TomTom endpoints.
"""

from datetime import datetime, timezone
import json
import os
import shutil
import sqlite3
import tempfile
import threading
import uuid
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from ultralytics import YOLO

from nexus_ai_pipeline import MODEL_PATH, analyze_video_file, parse_positive_int_env


router = APIRouter(
    prefix="/api/vehicle-analysis",
    tags=["Vehicle video analysis"]
)

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "nexus_traffic_history.db"
ANNOTATED_DIR = BASE_DIR / "annotated_videos"
ALLOWED_VIDEO_EXTENSIONS = {".mp4", ".avi", ".mov", ".mkv", ".webm"}

_model_lock = threading.Lock()
_yolo_model: YOLO | None = None


def configure_torch_threads() -> None:
    """Limit PyTorch CPU threads on constrained single-vCPU environments."""
    raw_threads = os.getenv("TORCH_NUM_THREADS", "").strip()
    is_render = os.getenv("RENDER", "").strip().lower() == "true"
    if not raw_threads and not is_render:
        return
    num_threads = parse_positive_int_env("TORCH_NUM_THREADS", 1, minimum=1)
    import torch

    torch.set_num_threads(num_threads)
    try:
        torch.set_num_interop_threads(1)
    except RuntimeError:
        pass


def get_yolo_model() -> YOLO:
    """Lazily load and cache the trained YOLO model without altering weights."""
    global _yolo_model
    with _model_lock:
        if _yolo_model is None:
            if not MODEL_PATH.exists():
                raise FileNotFoundError(f"Trained YOLO model not found: {MODEL_PATH}")
            if MODEL_PATH.stat().st_size < 1024:
                head = MODEL_PATH.read_text(encoding="utf-8", errors="ignore")
                if head.startswith("version https://git-lfs.github.com/spec/v1"):
                    raise FileNotFoundError(
                        "Trained YOLO model is an unfetched Git LFS pointer. Run `git lfs pull` to download weights."
                    )
            configure_torch_threads()
            _yolo_model = YOLO(str(MODEL_PATH))
        return _yolo_model


class RoadResult(BaseModel):
    road: str
    average_count: float = Field(ge=0)
    max_count: int = Field(ge=0)
    density: str
    green_seconds: int = Field(ge=0)


class TimelinePoint(BaseModel):
    frame: int = Field(ge=1)
    time_seconds: float = Field(ge=0)
    count: int = Field(ge=0)
    active_tracks: int | None = Field(default=None, ge=0)
    new_tracks: int | None = Field(default=None, ge=0)
    density_level: str | None = None


class VehicleAnalysis(BaseModel):
    source: str = "processed_video"
    video_name: str = "unknown"
    frames_processed: int = Field(ge=0)
    total_video_frames: int | None = Field(default=None, ge=0)
    video_duration_seconds: float | None = Field(default=None, ge=0)
    frame_stride: int | None = Field(default=None, ge=1)
    confidence_threshold: float | None = Field(default=None, ge=0, le=1)
    tracker_used: str | None = None
    fallback_reason: str | None = None
    tracking_summary: dict | None = None
    confidence_stats: dict | None = None
    processing_time_sec: float | None = Field(default=None, ge=0)
    average_fps: float | None = Field(default=None, ge=0)
    total_raw_detections: int | None = Field(default=None, ge=0)
    total_detections: int | None = Field(default=None, ge=0)
    unique_vehicles: int | None = Field(default=None, ge=0)
    unique_class_counts: dict[str, int] | None = None
    vehicle_distribution: dict[str, int] | None = None
    raw_class_counts: dict[str, int] | None = None
    class_counts: dict[str, int] | None = None
    frame_timeline: list[TimelinePoint] | None = None
    density_timeline: list[TimelinePoint] | None = None
    peak_interval: dict | None = None
    annotated_video_ready: bool | None = None
    annotated_video_url: str | None = None
    road_segmentation_available: bool | None = None
    scene_mode: str | None = None
    cycle_seconds: int = Field(default=90, ge=1)
    clearance_seconds: int = Field(default=15, ge=0)
    roads: list[RoadResult]


def connect_db():
    from db import _AutoCloseConnection

    conn = sqlite3.connect(DB_PATH, timeout=15.0, factory=_AutoCloseConnection)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS latest_vehicle_analysis (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            payload TEXT NOT NULL
        )
    """)

    return conn


def cleanup_old_annotated_videos(retained_ids: set[int]) -> None:
    """Remove annotated video files no longer referenced by the last 10 analyses."""
    if not ANNOTATED_DIR.exists():
        return
    for item in ANNOTATED_DIR.glob("*.webm"):
        if item.stem.isdigit() and int(item.stem) not in retained_ids:
            try:
                item.unlink()
            except OSError:
                pass


def persist_vehicle_analysis(payload: dict) -> tuple[int, str]:
    """Save a completed analysis payload and keep the most recent 10 entries."""
    timestamp = datetime.now(timezone.utc).isoformat()
    with connect_db() as conn:
        cursor = conn.execute(
            """
            INSERT INTO latest_vehicle_analysis
            (created_at, payload)
            VALUES (?, ?)
            """,
            (timestamp, json.dumps(payload)),
        )
        analysis_id = int(cursor.lastrowid)

        conn.execute("""
            DELETE FROM latest_vehicle_analysis
            WHERE id NOT IN (
                SELECT id
                FROM latest_vehicle_analysis
                ORDER BY id DESC
                LIMIT 10
            )
        """)

        rows = conn.execute("SELECT id FROM latest_vehicle_analysis").fetchall()
        retained_ids = {int(r[0]) for r in rows}

    cleanup_old_annotated_videos(retained_ids)
    return analysis_id, timestamp


@router.post("")
def save_vehicle_analysis(data: VehicleAnalysis):
    payload = data.model_dump(exclude_none=True)

    try:
        analysis_id, timestamp = persist_vehicle_analysis(payload)
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Could not save video analysis: {exc}"
        )

    return {
        "saved": True,
        "analysis_id": analysis_id,
        "created_at": timestamp,
        "analysis": payload
    }


@router.post("/upload")
async def upload_and_analyze_video(file: UploadFile = File(...)):
    """Run the existing trained YOLO model + ByteTrack on an uploaded road video."""
    original_name = Path(file.filename or "uploaded_video.mp4").name
    suffix = Path(original_name).suffix.lower()

    if suffix not in ALLOWED_VIDEO_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Unsupported video format '{suffix or 'unknown'}'. "
                "Please upload an MP4, AVI, MOV, MKV, or WEBM file."
            ),
        )

    temp_path: Path | None = None
    temp_annotated: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            temp_path = Path(tmp.name)
            shutil.copyfileobj(file.file, tmp)
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to receive uploaded video: {exc}",
        ) from exc
    finally:
        await file.close()

    ANNOTATED_DIR.mkdir(parents=True, exist_ok=True)
    temp_annotated = ANNOTATED_DIR / f"pending_{uuid.uuid4().hex}.webm"

    try:
        max_sampled_frames = parse_positive_int_env("YOLO_MAX_SAMPLED_FRAMES", 60, minimum=1)
        model = await run_in_threadpool(get_yolo_model)
        payload = await run_in_threadpool(
            analyze_video_file,
            temp_path,
            original_name,
            model,
            "uploaded_video",
            max_sampled_frames,
            temp_annotated,
        )
        analysis_id, timestamp = persist_vehicle_analysis(payload)

        annotated_url = None
        if payload.get("annotated_video_ready") and temp_annotated.exists() and temp_annotated.stat().st_size > 0:
            final_annotated = ANNOTATED_DIR / f"{analysis_id}.webm"
            shutil.move(str(temp_annotated), str(final_annotated))
            annotated_url = f"/api/vehicle-analysis/video/{analysis_id}"
            payload["annotated_video_url"] = annotated_url
            with connect_db() as conn:
                conn.execute(
                    "UPDATE latest_vehicle_analysis SET payload = ? WHERE id = ?",
                    (json.dumps(payload), analysis_id),
                )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"YOLO video analysis failed: {exc}",
        ) from exc
    finally:
        if temp_path is not None and temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                pass
        if temp_annotated is not None and temp_annotated.exists():
            try:
                temp_annotated.unlink()
            except OSError:
                pass

    return {
        "saved": True,
        "analysis_id": analysis_id,
        "created_at": timestamp,
        "annotated_video_url": payload.get("annotated_video_url"),
        "analysis": payload,
    }


@router.get("/video/{analysis_id}")
def get_annotated_video(analysis_id: int):
    """Serve the YOLO-annotated WebM video for a completed analysis."""
    video_file = ANNOTATED_DIR / f"{analysis_id}.webm"
    if not video_file.exists():
        raise HTTPException(
            status_code=404,
            detail="Annotated video is not available for this analysis ID.",
        )
    return FileResponse(
        path=video_file,
        media_type="video/webm",
        filename=f"nexus_yolo_analysis_{analysis_id}.webm",
    )


@router.get("/latest")
def latest_vehicle_analysis():
    try:
        with connect_db() as conn:
            row = conn.execute(
                """
                SELECT id, created_at, payload
                FROM latest_vehicle_analysis
                ORDER BY id DESC
                LIMIT 1
                """
            ).fetchone()

    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Could not read video analysis: {exc}"
        )

    if not row:
        return {
            "available": False,
            "message": (
                "No video analysis saved yet. "
                "Upload a video in the dashboard or run nexus_ai_pipeline.py first."
            )
        }

    analysis_id = row[0]
    payload = json.loads(row[2])
    if (ANNOTATED_DIR / f"{analysis_id}.webm").exists() and not payload.get("annotated_video_url"):
        payload["annotated_video_url"] = f"/api/vehicle-analysis/video/{analysis_id}"

    return {
        "available": True,
        "analysis_id": analysis_id,
        "created_at": row[1],
        "annotated_video_url": payload.get("annotated_video_url"),
        "analysis": payload,
    }


@router.get("/history")
def list_vehicle_analysis_history():
    """List saved video analyses (most recent 10) for historical inspection and comparison."""
    try:
        with connect_db() as conn:
            rows = conn.execute(
                """
                SELECT id, created_at, payload
                FROM latest_vehicle_analysis
                ORDER BY id DESC
                LIMIT 10
                """
            ).fetchall()
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Could not list video analysis history: {exc}",
        ) from exc

    items = []
    for row in rows:
        analysis_id = int(row[0])
        payload = json.loads(row[2])
        ann_url = payload.get("annotated_video_url")
        if (ANNOTATED_DIR / f"{analysis_id}.webm").exists() and not ann_url:
            ann_url = f"/api/vehicle-analysis/video/{analysis_id}"
        items.append(
            {
                "analysis_id": analysis_id,
                "created_at": row[1],
                "video_name": payload.get("video_name", "unknown"),
                "frames_processed": payload.get("frames_processed", 0),
                "unique_vehicles": payload.get("unique_vehicles"),
                "total_detections": payload.get("total_detections"),
                "tracker_used": payload.get("tracker_used"),
                "average_fps": payload.get("average_fps"),
                "video_duration_seconds": payload.get("video_duration_seconds"),
                "vehicle_distribution": payload.get("vehicle_distribution") or payload.get("unique_class_counts") or payload.get("class_counts"),
                "peak_interval": payload.get("peak_interval"),
                "annotated_video_url": ann_url,
            }
        )
    return {"count": len(items), "items": items}


@router.get("/history/{analysis_id}")
def get_vehicle_analysis_by_id(analysis_id: int):
    """Retrieve a specific historical video analysis payload without mixing sessions."""
    try:
        with connect_db() as conn:
            row = conn.execute(
                """
                SELECT id, created_at, payload
                FROM latest_vehicle_analysis
                WHERE id = ?
                """,
                (analysis_id,),
            ).fetchone()
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Could not load video analysis #{analysis_id}: {exc}",
        ) from exc

    if not row:
        raise HTTPException(
            status_code=404,
            detail=f"Video analysis #{analysis_id} not found.",
        )

    payload = json.loads(row[2])
    if (ANNOTATED_DIR / f"{analysis_id}.webm").exists() and not payload.get("annotated_video_url"):
        payload["annotated_video_url"] = f"/api/vehicle-analysis/video/{analysis_id}"

    return {
        "available": True,
        "analysis_id": int(row[0]),
        "created_at": row[1],
        "annotated_video_url": payload.get("annotated_video_url"),
        "analysis": payload,
    }
