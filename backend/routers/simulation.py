"""Router for Module 5: AI Traffic Digital Twin and Simulation."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from services.digital_twin_engine import (
    SCENARIO_PRESETS,
    list_simulation_history,
    run_digital_twin_simulation,
)
from ws_manager import ws_manager

router = APIRouter(prefix="/api/simulation", tags=["Digital Twin Simulation"])


class SimulationRunRequest(BaseModel):
    scenario_type: str = Field(default="normal_traffic")
    name: str | None = Field(default=None, max_length=120)
    density_multiplier: float | None = Field(default=None, ge=0.2, le=5.0)
    cycle_seconds: int | None = Field(default=None, ge=45, le=240)
    green_split_mode: str | None = Field(default=None, pattern="^(proportional|equal|adaptive|emergency_preemption)$")
    closed_segments: list[str] | None = None
    accident_segment: str | None = None
    accident_capacity_factor: float | None = Field(default=None, ge=0.1, le=1.0)
    emergency_priority: bool | None = None
    duration_minutes: int | None = Field(default=15, ge=5, le=60)
    compare_strategy: dict[str, Any] | None = None
    custom_network: list[dict[str, Any]] | None = None


@router.get("/scenarios")
def get_simulation_scenarios():
    return {
        "engine": "modular_python_mesoscopic_twin",
        "sumo_available": False,
        "scenarios": [
            {"scenario_type": key, **val}
            for key, val in SCENARIO_PRESETS.items()
        ],
    }


@router.post("/run")
async def run_simulation(body: SimulationRunRequest):
    if body.scenario_type not in SCENARIO_PRESETS:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown scenario_type '{body.scenario_type}'. Available: {list(SCENARIO_PRESETS.keys())}",
        )

    custom_params: dict[str, Any] = {}
    for field in (
        "density_multiplier",
        "cycle_seconds",
        "green_split_mode",
        "closed_segments",
        "accident_segment",
        "accident_capacity_factor",
        "emergency_priority",
        "duration_minutes",
    ):
        val = getattr(body, field)
        if val is not None:
            custom_params[field] = val

    result = run_digital_twin_simulation(
        scenario_type=body.scenario_type,
        name=body.name,
        custom_parameters=custom_params,
        custom_network=body.custom_network,
        compare_strategy=body.compare_strategy,
        persist=True,
    )
    await ws_manager.broadcast("simulation_completed", {
        "result_uid": result["result_uid"],
        "scenario_type": result["scenario_type"],
        "scenario_name": result["scenario_name"],
        "metrics": result["metrics"],
        "is_simulated": True,
    })
    return result


@router.get("/history")
def get_simulation_history(
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    return list_simulation_history(limit=limit, offset=offset)
