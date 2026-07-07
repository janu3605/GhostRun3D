"""
Ghost Engine — the mathematical core of GhostRun 3D.

Responsibilities
────────────────
1. Parse human-readable pace strings ("5:30", "5:30 /km", "5:30 per km").
2. Compute cumulative Haversine distances from a coordinate path.
3. Build a synthetic "Pace Ghost" that follows the identical path at
   perfectly uniform speed.
4. Provide a frame-sync function: given any timestamp T, return the
   exact interpolated lat/lng for both the actual runner and the ghost.

Design notes
────────────
• All distance computations use the **Haversine formula** with
  Earth radius = 6 371 008.8 m (IUGG mean radius).
• Interpolation uses ``scipy.interpolate.interp1d`` (linear) so we
  get sub-sample accuracy without adding artificial curvature.
• Coordinate arrays are converted to numpy once at init time;
  every subsequent ``get_positions()`` call is O(1).
• The engine is a **pure function of its inputs** — no I/O, no state
  mutation after construction, trivially testable.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from scipy.interpolate import interp1d

from app.models.ghost import (
    Position,
    RaceSnapshot,
    RaceTimeline,
)
from app.models.strava import ActivityStreams

# ── Constants ───────────────────────────────────────────────────────

EARTH_RADIUS_M: float = 6_371_008.8  # IUGG mean radius (metres)


# ── Pace parsing ────────────────────────────────────────────────────


def parse_pace(pace_str: str) -> float:
    """
    Convert a human-readable pace string to seconds per kilometre.

    Accepted formats:
        "5:30"              → 330.0
        "5:30 /km"          → 330.0
        "5:30 per km"       → 330.0
        "5:30 per kilometer"→ 330.0
        "4:00/km"           → 240.0

    Raises ``ValueError`` on unparseable input.
    """
    cleaned = pace_str.strip()

    # Strip optional trailing unit — matches patterns like:
    #   /km, per km, per kilometer, per kilometre, /kilometer
    cleaned = re.sub(
        r"\s*(?:per\s+|/)\s*(?:km|kms|kilometer|kilometre|kilometers|kilometres)\s*$",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = cleaned.strip()

    parts = cleaned.split(":")
    if len(parts) != 2:
        raise ValueError(
            f"Cannot parse pace '{pace_str}'. Expected 'M:SS' format, "
            f"e.g. '5:30' or '5:30 /km'."
        )

    try:
        minutes = int(parts[0])
        seconds = int(parts[1])
    except ValueError as exc:
        raise ValueError(
            f"Cannot parse pace '{pace_str}'. Minutes and seconds must "
            f"be integers."
        ) from exc

    if seconds < 0 or seconds >= 60:
        raise ValueError(
            f"Seconds component must be 0–59, got {seconds}."
        )
    if minutes < 0:
        raise ValueError(
            f"Minutes component must be non-negative, got {minutes}."
        )

    total = minutes * 60 + seconds
    if total == 0:
        raise ValueError("Pace cannot be zero (infinite speed).")

    return float(total)


def format_pace(seconds_per_km: float) -> str:
    """Format seconds-per-km back into a human-readable 'M:SS /km' string."""
    total_s = int(round(seconds_per_km))
    m, s = divmod(total_s, 60)
    return f"{m}:{s:02d} /km"


# ── Haversine ───────────────────────────────────────────────────────


def haversine_distances(
    lats: NDArray[np.float64],
    lngs: NDArray[np.float64],
) -> NDArray[np.float64]:
    """
    Compute the great-circle distance between each pair of consecutive
    coordinates using the Haversine formula.

    Parameters
    ──────────
    lats : (N,) array of latitudes in **degrees**.
    lngs : (N,) array of longitudes in **degrees**.

    Returns
    ───────
    (N,) array where element 0 is 0.0 and element *i* is the
    cumulative distance in **metres** from point 0 to point *i*.
    """
    lat_rad = np.radians(lats)
    lng_rad = np.radians(lngs)

    dlat = np.diff(lat_rad)
    dlng = np.diff(lng_rad)

    a = (
        np.sin(dlat / 2.0) ** 2
        + np.cos(lat_rad[:-1]) * np.cos(lat_rad[1:]) * np.sin(dlng / 2.0) ** 2
    )
    c = 2.0 * np.arctan2(np.sqrt(a), np.sqrt(1.0 - a))
    segment_distances = EARTH_RADIUS_M * c

    cumulative = np.zeros(len(lats), dtype=np.float64)
    cumulative[1:] = np.cumsum(segment_distances)
    return cumulative


# ── Ghost Engine ────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class GhostEngine:
    """
    Immutable race-state machine.

    Constructed from an ``ActivityStreams`` object and a target pace.
    After construction, call ``get_positions(t)`` in a rendering loop
    to get frame-synced positions for both entities.

    All interpolation functions are pre-built at init time, so each
    ``get_positions()`` call is effectively O(1).
    """

    # ── Pre-computed metadata ──────────────────────────────────
    timeline: RaceTimeline

    # ── Internal interpolators (not serialised) ────────────────
    _runner_lat_interp: interp1d
    _runner_lng_interp: interp1d
    _runner_dist_interp: interp1d
    _ghost_lat_interp: interp1d
    _ghost_lng_interp: interp1d
    _ghost_dist_interp: interp1d
    _hr_interp: interp1d | None

    # Raw numpy arrays for boundary checks
    _runner_times: NDArray[np.float64]
    _cumulative_dist: NDArray[np.float64]
    _ghost_total_time: float
    _total_distance: float

    def get_positions(self, t: float) -> RaceSnapshot:
        """
        Return the exact interpolated state of both entities at time *t*.

        Parameters
        ──────────
        t : Seconds elapsed since the activity started.
            Clamped to [0, race_duration].

        Returns
        ───────
        A ``RaceSnapshot`` with runner and ghost positions, distances,
        signed gap, and finish flags.
        """
        # Use unrounded race duration for clamping to avoid
        # floating-point mismatches with the rounded timeline value.
        race_end = max(float(self._runner_times[-1]), self._ghost_total_time)
        t = float(np.clip(t, 0.0, race_end))

        # ── Runner position ────────────────────────────────────
        t_runner = float(np.clip(t, self._runner_times[0], self._runner_times[-1]))
        runner_lat = float(self._runner_lat_interp(t_runner))
        runner_lng = float(self._runner_lng_interp(t_runner))
        runner_dist = float(self._runner_dist_interp(t_runner))
        runner_finished = bool(t >= float(self._runner_times[-1]))

        # ── Ghost position ─────────────────────────────────────
        t_ghost = float(np.clip(t, 0.0, self._ghost_total_time))
        ghost_dist = float(self._ghost_dist_interp(t_ghost))
        ghost_lat = float(self._ghost_lat_interp(ghost_dist))
        ghost_lng = float(self._ghost_lng_interp(ghost_dist))
        ghost_finished = bool(t >= self._ghost_total_time)

        # ── Heart rate ─────────────────────────────────────────
        hr: int | None = None
        if self._hr_interp is not None:
            hr = int(round(float(self._hr_interp(t_runner))))

        # ── Gap (positive = runner ahead) ──────────────────────
        gap = runner_dist - ghost_dist

        return RaceSnapshot(
            timestamp=t,
            runner=Position(lat=runner_lat, lng=runner_lng),
            ghost=Position(lat=ghost_lat, lng=ghost_lng),
            runner_distance_m=runner_dist,
            ghost_distance_m=ghost_dist,
            gap_m=gap,
            runner_finished=runner_finished,
            ghost_finished=ghost_finished,
            heartrate=hr,
        )


def build_ghost_engine(
    streams: ActivityStreams,
    target_pace: str,
) -> GhostEngine:
    """
    Factory function — constructs a ``GhostEngine`` from raw activity
    data and a target pace string.

    Parameters
    ──────────
    streams     : Cleaned activity telemetry from Phase 1.
    target_pace : Human-readable pace, e.g. ``"5:30 /km"``.

    Returns
    ───────
    A fully-initialised ``GhostEngine`` ready for frame queries.
    """
    pace_s_per_km = parse_pace(target_pace)

    # ── Unpack to numpy ────────────────────────────────────────
    latlng = np.array(streams.latlng, dtype=np.float64)  # (N, 2)
    lats = latlng[:, 0]
    lngs = latlng[:, 1]
    times = np.array(streams.time, dtype=np.float64)  # (N,)

    # ── Cumulative distance ────────────────────────────────────
    cum_dist = haversine_distances(lats, lngs)  # (N,) in metres
    total_distance_m = float(cum_dist[-1])
    total_distance_km = total_distance_m / 1000.0

    # ── Runner interpolators (time → lat/lng/distance) ─────────
    runner_lat_interp = interp1d(
        times, lats, kind="linear", bounds_error=False, fill_value=(lats[0], lats[-1]),
    )
    runner_lng_interp = interp1d(
        times, lngs, kind="linear", bounds_error=False, fill_value=(lngs[0], lngs[-1]),
    )
    runner_dist_interp = interp1d(
        times, cum_dist, kind="linear", bounds_error=False,
        fill_value=(0.0, total_distance_m),
    )

    # ── Ghost timeline ─────────────────────────────────────────
    #   Ghost speed is uniform: pace_s_per_km → s/km → s/m
    ghost_speed_m_per_s = 1000.0 / pace_s_per_km  # m/s
    ghost_total_time = total_distance_m / ghost_speed_m_per_s  # seconds

    # Ghost distance is simply a linear function of time:
    #   ghost_dist(t) = ghost_speed * t
    # We model this as an interpolator for API consistency, but it's
    # just a two-point line.
    ghost_dist_interp = interp1d(
        [0.0, ghost_total_time],
        [0.0, total_distance_m],
        kind="linear",
        bounds_error=False,
        fill_value=(0.0, total_distance_m),
    )

    # Ghost position is distance → lat/lng along the route.
    # We must ensure cum_dist is strictly increasing for interp1d.
    # Duplicate distances (GPS jitter on standstill) are resolved by
    # adding a tiny epsilon to maintain monotonicity.
    mono_dist = _make_strictly_increasing(cum_dist)

    ghost_lat_interp = interp1d(
        mono_dist, lats, kind="linear", bounds_error=False,
        fill_value=(lats[0], lats[-1]),
    )
    ghost_lng_interp = interp1d(
        mono_dist, lngs, kind="linear", bounds_error=False,
        fill_value=(lngs[0], lngs[-1]),
    )

    # ── Heart rate interpolator (optional) ─────────────────────
    hr_interp: interp1d | None = None
    if streams.heartrate and any(h is not None for h in streams.heartrate):
        # Fill None values with nearest known value for interpolation
        hr_filled = _fill_none_nearest(streams.heartrate)
        hr_interp = interp1d(
            times,
            np.array(hr_filled, dtype=np.float64),
            kind="linear",
            bounds_error=False,
            fill_value=(hr_filled[0], hr_filled[-1]),
        )

    # ── Race metadata ──────────────────────────────────────────
    runner_total_time = float(times[-1] - times[0])
    runner_avg_pace = runner_total_time / total_distance_km if total_distance_km > 0 else 0.0
    race_duration = max(runner_total_time, ghost_total_time)

    timeline = RaceTimeline(
        total_distance_m=total_distance_m,
        total_distance_km=round(total_distance_km, 3),
        runner_total_time_s=runner_total_time,
        ghost_total_time_s=round(ghost_total_time, 2),
        race_duration_s=round(race_duration, 2),
        target_pace_str=format_pace(pace_s_per_km),
        runner_avg_pace_str=format_pace(runner_avg_pace),
    )

    return GhostEngine(
        timeline=timeline,
        _runner_lat_interp=runner_lat_interp,
        _runner_lng_interp=runner_lng_interp,
        _runner_dist_interp=runner_dist_interp,
        _ghost_lat_interp=ghost_lat_interp,
        _ghost_lng_interp=ghost_lng_interp,
        _ghost_dist_interp=ghost_dist_interp,
        _hr_interp=hr_interp,
        _runner_times=times,
        _cumulative_dist=cum_dist,
        _ghost_total_time=ghost_total_time,
        _total_distance=total_distance_m,
    )


# ── Internal utilities ──────────────────────────────────────────────


def _make_strictly_increasing(arr: NDArray[np.float64]) -> NDArray[np.float64]:
    """
    Ensure an array is strictly increasing by adding tiny epsilons
    to any duplicate values.  Required by ``interp1d`` for the
    distance → coordinate mapping.

    GPS jitter during standstills (red lights, shoe-tying) can
    produce consecutive points with identical cumulative distances.
    """
    result = arr.copy()
    eps = 1e-9
    for i in range(1, len(result)):
        if result[i] <= result[i - 1]:
            result[i] = result[i - 1] + eps
    return result


def _fill_none_nearest(values: list[int | None]) -> list[float]:
    """
    Replace None values with the nearest non-None neighbour.

    Used to build a continuous heart-rate signal for interpolation
    when Strava leaves occasional gaps in the HR stream.
    """
    filled = [float(v) if v is not None else float("nan") for v in values]
    arr = np.array(filled, dtype=np.float64)

    # Forward fill
    mask = np.isnan(arr)
    if not mask.all():
        # Find first valid value for leading NaNs
        first_valid_idx = int(np.argmin(mask))
        first_valid = arr[first_valid_idx]

        for i in range(len(arr)):
            if mask[i]:
                arr[i] = arr[i - 1] if i > 0 and not np.isnan(arr[i - 1]) else first_valid
            # Once we hit a valid value, forward fill takes over

    return arr.tolist()
