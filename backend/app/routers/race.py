"""
Ghost Engine API router.

Endpoints
─────────
POST /race/simulate  → Build a ghost engine from streams + pace,
                        return race timeline and a batch of snapshots.
POST /race/snapshot   → Given pre-fetched streams + pace + timestamp,
                        return a single RaceSnapshot (for ad-hoc queries).
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.models.ghost import RaceSnapshot, RaceTimeline
from app.models.strava import ActivityStreams
from app.services.ghost_engine import build_ghost_engine

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/race", tags=["race"])


# ── Request / Response models ───────────────────────────────────────


class SimulateRequest(BaseModel):
    """Input payload for the race simulation endpoint."""
    streams: ActivityStreams = Field(
        ..., description="Cleaned activity streams from Phase 1"
    )
    target_pace: str = Field(
        ...,
        description="Target pace for the ghost, e.g. '5:30' or '5:30 /km'",
        examples=["5:30", "4:00 /km", "6:15 per kilometer"],
    )
    fps: float = Field(
        30.0,
        description="Frames per second for the snapshot timeline",
        ge=1.0,
        le=120.0,
    )


class SimulateResponse(BaseModel):
    """Full race simulation output."""
    timeline: RaceTimeline
    snapshots: list[RaceSnapshot] = Field(
        ...,
        description=(
            "Pre-computed snapshots at the requested FPS, covering the "
            "entire race duration from t=0 to the last finisher."
        ),
    )
    snapshot_count: int


class SnapshotRequest(BaseModel):
    """Input payload for a single-frame snapshot query."""
    streams: ActivityStreams
    target_pace: str
    timestamp: float = Field(
        ...,
        description="Seconds elapsed since activity start",
        ge=0.0,
    )


# ── Endpoints ───────────────────────────────────────────────────────


@router.post(
    "/simulate",
    summary="Simulate a full ghost race",
    response_model=SimulateResponse,
)
async def simulate_race(req: SimulateRequest) -> SimulateResponse:
    """
    Build the Ghost Engine, then pre-render snapshots at the
    requested FPS for the entire race duration.

    This is the primary endpoint the video pipeline will call:
    it receives the full timeline of frame-synced positions in
    one response, ready to be fed into the Canvas Renderer.
    """
    try:
        engine = build_ghost_engine(req.streams, req.target_pace)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    duration = engine.timeline.race_duration_s
    frame_interval = 1.0 / req.fps
    num_frames = int(duration * req.fps) + 1

    snapshots = [
        engine.get_positions(i * frame_interval)
        for i in range(num_frames)
    ]

    logger.info(
        "Simulated race: %.1f km in %.0fs (runner) vs %.0fs (ghost @ %s), "
        "%d frames @ %.0f fps",
        engine.timeline.total_distance_km,
        engine.timeline.runner_total_time_s,
        engine.timeline.ghost_total_time_s,
        engine.timeline.target_pace_str,
        len(snapshots),
        req.fps,
    )

    return SimulateResponse(
        timeline=engine.timeline,
        snapshots=snapshots,
        snapshot_count=len(snapshots),
    )


@router.post(
    "/snapshot",
    summary="Get a single race snapshot at time T",
    response_model=RaceSnapshot,
)
async def get_snapshot(req: SnapshotRequest) -> RaceSnapshot:
    """
    Return the exact interpolated positions of both the runner and
    the ghost at a specific timestamp.  Useful for scrubbing through
    the timeline or debugging frame alignment.
    """
    try:
        engine = build_ghost_engine(req.streams, req.target_pace)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return engine.get_positions(req.timestamp)
