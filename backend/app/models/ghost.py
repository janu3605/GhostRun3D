"""
Data models for the Ghost Engine output.

These models define the contract between the Ghost Engine (math layer)
and the Canvas Renderer / API endpoints that consume race state.
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class Position(BaseModel):
    """A single interpolated geographic position."""
    lat: float = Field(..., description="Latitude in decimal degrees (WGS-84)")
    lng: float = Field(..., description="Longitude in decimal degrees (WGS-84)")


class RaceSnapshot(BaseModel):
    """
    The state of the race at a single instant in time.

    This is the primary output of ``GhostEngine.get_positions(t)`` and
    contains everything the renderer needs to draw one frame.
    """
    timestamp: float = Field(
        ...,
        description="Seconds elapsed since activity start",
    )
    runner: Position = Field(
        ...,
        description="Actual runner's interpolated position",
    )
    ghost: Position = Field(
        ...,
        description="Pace ghost's interpolated position",
    )
    runner_distance_m: float = Field(
        ...,
        description="Cumulative distance the runner has covered (metres)",
    )
    ghost_distance_m: float = Field(
        ...,
        description="Cumulative distance the ghost has covered (metres)",
    )
    gap_m: float = Field(
        ...,
        description=(
            "Signed gap in metres: positive = runner ahead, negative = ghost ahead"
        ),
    )
    runner_finished: bool = Field(
        False,
        description="True once the runner has completed the route",
    )
    ghost_finished: bool = Field(
        False,
        description="True once the ghost has completed the route",
    )
    heartrate: int | None = Field(
        None,
        description="Runner's heart rate at this instant (BPM), if available",
    )


class RaceTimeline(BaseModel):
    """
    Pre-computed metadata about the full race, returned when the
    GhostEngine is initialised.  Useful for UI overlays and progress bars.
    """
    total_distance_m: float = Field(
        ...,
        description="Total route distance in metres (Haversine)",
    )
    total_distance_km: float = Field(
        ...,
        description="Total route distance in kilometres",
    )
    runner_total_time_s: float = Field(
        ...,
        description="Actual runner's total elapsed time (seconds)",
    )
    ghost_total_time_s: float = Field(
        ...,
        description="Ghost's total elapsed time at target pace (seconds)",
    )
    race_duration_s: float = Field(
        ...,
        description=(
            "Maximum of runner and ghost times (when the race truly ends)"
        ),
    )
    target_pace_str: str = Field(
        ...,
        description="E.g., '5:30 /km'",
    )


class RacePayload(BaseModel):
    """
    Full payload for the 3D Canvas Renderer (Phase 3).
    
    This matches the structure of `sample-race.json` and provides the exact
    arrays needed by deck.gl TripsLayer for WebGL rendering.
    """
    meta: dict = Field(..., description="Race metadata (distance, pace, duration)")
    path: list[list[float]] = Field(
        ..., description="Array of [lng, lat, altitude] points along the route"
    )
    runner_timestamps: list[float] = Field(
        ..., description="Seconds since start when the runner reached each path point"
    )
    ghost_timestamps: list[float] = Field(
        ..., description="Seconds since start when the ghost reached each path point"
    )
    heartrates: list[int | None] = Field(
        ..., description="Runner's heartrate at each path point"
    )
