"""
Pydantic models for Strava API responses and our cleaned output.

These models serve as the **contract** between the ingestion layer
and every downstream consumer (Ghost Engine, Canvas Renderer).
"""

from __future__ import annotations

from pydantic import BaseModel, Field


# ── OAuth token exchange ────────────────────────────────────────────


class StravaAthlete(BaseModel):
    """Minimal athlete profile returned inside the token response."""
    id: int
    firstname: str | None = None
    lastname: str | None = None


class StravaTokenResponse(BaseModel):
    """What Strava sends back after a successful code-for-token exchange."""
    token_type: str
    access_token: str
    refresh_token: str
    expires_at: int
    expires_in: int
    athlete: StravaAthlete


# ── Cleaned activity streams ───────────────────────────────────────


class ActivityStreams(BaseModel):
    """
    Cleaned, parallel arrays from a single Strava activity.

    Every list has the same length N.  Index *i* across all arrays
    corresponds to the same recorded GPS sample.

    Guarantees after cleaning:
    • No null / missing GPS coordinates.
    • Sorted chronologically by `time` (seconds from activity start).
    • Heart-rate values are nullable — Strava only returns them when
      the athlete wore an HR sensor.
    """

    activity_id: int = Field(..., description="Strava activity ID")
    point_count: int = Field(..., description="Number of clean samples")

    time: list[int] = Field(
        ...,
        description="Seconds elapsed since activity start (monotonic)",
    )
    latlng: list[list[float]] = Field(
        ...,
        description="[lat, lng] pairs in decimal degrees (WGS-84)",
    )
    altitude: list[float | None] = Field(
        ...,
        description="Elevation in metres (null if barometer missing)",
    )
    heartrate: list[int | None] = Field(
        ...,
        description="BPM (null if no HR sensor was worn)",
    )
