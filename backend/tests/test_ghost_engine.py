"""
Tests for the Ghost Engine — pace parsing, Haversine distances,
ghost timeline generation, and frame-sync interpolation.

Uses a realistic synthetic GPS route (a ~1 km straight line between
two known geographic coordinates) so we can validate distance
calculations against independently-verified values.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from app.models.strava import ActivityStreams
from app.services.ghost_engine import (
    EARTH_RADIUS_M,
    GhostEngine,
    build_ghost_engine,
    format_pace,
    haversine_distances,
    parse_pace,
)


# ── Fixtures ────────────────────────────────────────────────────────


def _make_streams(
    *,
    n_points: int = 100,
    start_lat: float = 40.748817,   # Empire State Building
    start_lng: float = -73.985428,
    end_lat: float = 40.758896,     # Times Square (~1.15 km north)
    end_lng: float = -73.985130,
    duration_s: int = 360,          # 6 minutes
    heartrate: list[int | None] | None = None,
) -> ActivityStreams:
    """
    Generate a synthetic ActivityStreams along a straight line.

    Default route: Empire State Building → Times Square (~1.15 km).
    Default time:  6 minutes (≈ 5:13 /km pace).
    """
    lats = np.linspace(start_lat, end_lat, n_points)
    lngs = np.linspace(start_lng, end_lng, n_points)
    times = np.linspace(0, duration_s, n_points, dtype=int).tolist()
    latlng = [[float(lat), float(lng)] for lat, lng in zip(lats, lngs)]
    altitudes = [10.0] * n_points  # flat

    if heartrate is None:
        heartrate = [150] * n_points

    return ActivityStreams(
        activity_id=1,
        point_count=n_points,
        time=times,
        latlng=latlng,
        altitude=altitudes,
        heartrate=heartrate,
    )


# ── Pace parsing ───────────────────────────────────────────────────


class TestParsePace:
    """Tests for the pace string parser."""

    def test_basic(self) -> None:
        assert parse_pace("5:30") == 330.0

    def test_with_unit(self) -> None:
        assert parse_pace("5:30 /km") == 330.0

    def test_with_per_keyword(self) -> None:
        assert parse_pace("5:30 per km") == 330.0

    def test_with_kilometer_full(self) -> None:
        assert parse_pace("5:30 per kilometer") == 330.0

    def test_four_minute_pace(self) -> None:
        assert parse_pace("4:00") == 240.0

    def test_with_whitespace(self) -> None:
        assert parse_pace("  6:15  /km  ") == 375.0

    def test_zero_seconds(self) -> None:
        assert parse_pace("5:00") == 300.0

    def test_invalid_format(self) -> None:
        with pytest.raises(ValueError, match="Cannot parse"):
            parse_pace("five thirty")

    def test_zero_pace_raises(self) -> None:
        with pytest.raises(ValueError, match="cannot be zero"):
            parse_pace("0:00")

    def test_seconds_out_of_range(self) -> None:
        with pytest.raises(ValueError, match="0–59"):
            parse_pace("5:60")


class TestFormatPace:
    """Tests for pace formatting back to string."""

    def test_round_trip(self) -> None:
        assert format_pace(330.0) == "5:30 /km"

    def test_single_digit_seconds(self) -> None:
        assert format_pace(305.0) == "5:05 /km"


# ── Haversine ───────────────────────────────────────────────────────


class TestHaversine:
    """Tests for Haversine cumulative distance calculation."""

    def test_single_point(self) -> None:
        """One point → zero distance."""
        lats = np.array([40.0])
        lngs = np.array([-74.0])
        result = haversine_distances(lats, lngs)
        assert len(result) == 1
        assert result[0] == 0.0

    def test_two_points_known_distance(self) -> None:
        """
        Empire State Building → Times Square is approximately 1.14 km.
        We allow 5% tolerance for Haversine vs real-world path differences.
        """
        lats = np.array([40.748817, 40.758896])
        lngs = np.array([-73.985428, -73.985130])
        result = haversine_distances(lats, lngs)

        assert result[0] == 0.0
        dist_km = result[1] / 1000.0
        assert 1.0 < dist_km < 1.3, f"Expected ~1.12 km, got {dist_km:.3f} km"

    def test_cumulative_monotonic(self) -> None:
        """Cumulative distance must be non-decreasing."""
        lats = np.array([40.0, 40.01, 40.02, 40.03])
        lngs = np.array([-74.0, -74.0, -74.0, -74.0])
        result = haversine_distances(lats, lngs)

        for i in range(1, len(result)):
            assert result[i] >= result[i - 1]

    def test_same_point_zero_distance(self) -> None:
        """Identical consecutive points should add zero distance."""
        lats = np.array([40.0, 40.0, 40.0])
        lngs = np.array([-74.0, -74.0, -74.0])
        result = haversine_distances(lats, lngs)
        np.testing.assert_allclose(result, [0.0, 0.0, 0.0])

    def test_antipodal_half_circumference(self) -> None:
        """North pole → South pole should be ~π × R ≈ 20 015 km."""
        lats = np.array([90.0, -90.0])
        lngs = np.array([0.0, 0.0])
        result = haversine_distances(lats, lngs)
        expected = math.pi * EARTH_RADIUS_M
        assert abs(result[1] - expected) < 1000  # within 1 km


# ── Ghost Engine ────────────────────────────────────────────────────


class TestGhostEngine:
    """Integration tests for the full Ghost Engine pipeline."""

    def test_build_returns_engine(self) -> None:
        streams = _make_streams()
        engine = build_ghost_engine(streams, "5:30")
        assert isinstance(engine, GhostEngine)

    def test_timeline_metadata(self) -> None:
        streams = _make_streams(duration_s=360)
        engine = build_ghost_engine(streams, "5:30")

        assert engine.timeline.total_distance_km > 0
        assert engine.timeline.runner_total_time_s == 360.0
        assert engine.timeline.ghost_total_time_s > 0
        assert engine.timeline.target_pace_str == "5:30 /km"

    def test_race_duration_is_max(self) -> None:
        """Race duration should be max(runner_time, ghost_time)."""
        streams = _make_streams(duration_s=360)
        engine = build_ghost_engine(streams, "5:30")

        expected = max(
            engine.timeline.runner_total_time_s,
            engine.timeline.ghost_total_time_s,
        )
        assert abs(engine.timeline.race_duration_s - expected) < 0.1

    def test_positions_at_start(self) -> None:
        """At t=0, both runner and ghost should be at the start."""
        streams = _make_streams()
        engine = build_ghost_engine(streams, "5:30")
        snap = engine.get_positions(0.0)

        assert snap.timestamp == 0.0
        assert abs(snap.runner.lat - 40.748817) < 0.001
        assert abs(snap.ghost.lat - 40.748817) < 0.001
        assert snap.runner_distance_m == pytest.approx(0.0, abs=1.0)
        assert snap.ghost_distance_m == pytest.approx(0.0, abs=1.0)

    def test_runner_at_finish(self) -> None:
        """At runner's finish time, runner should be at the end coordinate."""
        streams = _make_streams(duration_s=360)
        engine = build_ghost_engine(streams, "5:30")
        snap = engine.get_positions(360.0)

        assert snap.runner_finished is True
        assert abs(snap.runner.lat - 40.758896) < 0.001

    def test_ghost_constant_speed(self) -> None:
        """Ghost distance should grow linearly with time."""
        streams = _make_streams()
        engine = build_ghost_engine(streams, "5:00")

        # Sample at 25%, 50%, 75% of ghost time
        t_ghost = engine.timeline.ghost_total_time_s
        dists = []
        for frac in [0.25, 0.50, 0.75]:
            snap = engine.get_positions(frac * t_ghost)
            dists.append(snap.ghost_distance_m)

        total = engine.timeline.total_distance_m
        assert dists[0] == pytest.approx(0.25 * total, rel=0.02)
        assert dists[1] == pytest.approx(0.50 * total, rel=0.02)
        assert dists[2] == pytest.approx(0.75 * total, rel=0.02)

    def test_gap_sign_convention(self) -> None:
        """
        With a very slow ghost pace, runner should be ahead (positive gap)
        at midpoint.
        """
        streams = _make_streams(duration_s=300)
        # Ghost at 10:00/km is much slower than runner's ~4:20/km
        engine = build_ghost_engine(streams, "10:00")
        snap = engine.get_positions(150.0)  # midpoint of runner's time

        assert snap.gap_m > 0, "Runner should be ahead of a slow ghost"

    def test_negative_gap_fast_ghost(self) -> None:
        """
        With a very fast ghost pace, ghost should be ahead (negative gap).
        """
        streams = _make_streams(duration_s=600)
        # Ghost at 3:00/km is much faster than runner's ~8:40/km
        engine = build_ghost_engine(streams, "3:00")
        snap = engine.get_positions(300.0)

        assert snap.gap_m < 0, "Ghost should be ahead at fast pace"

    def test_heartrate_interpolation(self) -> None:
        """Heart rate should be interpolated when available."""
        hr = [140] * 50 + [160] * 50
        streams = _make_streams(heartrate=hr)
        engine = build_ghost_engine(streams, "5:00")

        # Near start → ~140, near end → ~160
        snap_start = engine.get_positions(5.0)
        snap_end = engine.get_positions(350.0)

        assert snap_start.heartrate is not None
        assert snap_end.heartrate is not None
        assert snap_start.heartrate < snap_end.heartrate

    def test_no_heartrate(self) -> None:
        """When HR data is all None, snapshots should have null HR."""
        streams = _make_streams(heartrate=[None] * 100)
        engine = build_ghost_engine(streams, "5:00")
        snap = engine.get_positions(100.0)

        assert snap.heartrate is None

    def test_clamping_beyond_race(self) -> None:
        """Querying beyond race duration should clamp, not crash."""
        streams = _make_streams(duration_s=300)
        engine = build_ghost_engine(streams, "5:00")
        snap = engine.get_positions(99999.0)

        assert snap.runner_finished is True
        assert snap.ghost_finished is True

    def test_clamping_negative_time(self) -> None:
        """Negative timestamps should clamp to 0."""
        streams = _make_streams()
        engine = build_ghost_engine(streams, "5:00")
        snap = engine.get_positions(-10.0)

        assert snap.timestamp == 0.0

    def test_many_frames_no_crash(self) -> None:
        """Stress test: 1000 frames should all succeed."""
        streams = _make_streams(duration_s=600)
        engine = build_ghost_engine(streams, "5:30")

        for t in np.linspace(0, engine.timeline.race_duration_s, 1000):
            snap = engine.get_positions(float(t))
            assert snap.runner.lat is not None
            assert snap.ghost.lat is not None
