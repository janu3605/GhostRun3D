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
            "Duration of the full race animation — whichever entity "
            "finishes last (seconds)"
        ),
    )
    target_pace_str: str = Field(
        ...,
        description="Human-readable target pace, e.g. '5:30 /km'",
    )
    runner_avg_pace_str: str = Field(
        ...,
        description="Runner's actual average pace, e.g. '5:45 /km'",
    )
