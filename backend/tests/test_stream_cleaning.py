"""
Unit tests for the stream-cleaning pipeline.

These tests exercise _clean_streams directly with synthetic Strava
payloads, validating every cleaning rule without hitting the real API.
"""

from __future__ import annotations

import pytest

from app.models.strava import ActivityStreams
from app.services.strava import StreamDataError, _clean_streams


# ── Helpers ─────────────────────────────────────────────────────────


def _make_stream(type_: str, data: list) -> dict:
    """Build a Strava-shaped stream dict."""
    return {"type": type_, "data": data}


def _make_raw_streams(
    *,
    time: list[int],
    latlng: list,
    altitude: list | None = None,
    heartrate: list | None = None,
) -> list[dict]:
    """Assemble a realistic Strava /streams response payload."""
    streams = [
        _make_stream("time", time),
        _make_stream("latlng", latlng),
    ]
    if altitude is not None:
        streams.append(_make_stream("altitude", altitude))
    if heartrate is not None:
        streams.append(_make_stream("heartrate", heartrate))
    return streams


# ── Tests ───────────────────────────────────────────────────────────


class TestCleanStreams:
    """Tests for the zip → filter → sort → unzip pipeline."""

    def test_clean_data_passthrough(self) -> None:
        """All-clean data should pass through with count preserved."""
        raw = _make_raw_streams(
            time=[0, 1, 2],
            latlng=[[40.0, -74.0], [40.1, -74.1], [40.2, -74.2]],
            altitude=[100.0, 105.0, 110.0],
            heartrate=[140, 145, 150],
        )
        result = _clean_streams(activity_id=999, raw_streams=raw)

        assert isinstance(result, ActivityStreams)
        assert result.point_count == 3
        assert result.time == [0, 1, 2]
        assert result.latlng == [[40.0, -74.0], [40.1, -74.1], [40.2, -74.2]]
        assert result.altitude == [100.0, 105.0, 110.0]
        assert result.heartrate == [140, 145, 150]

    def test_null_latlng_filtered(self) -> None:
        """Samples with null GPS should be removed."""
        raw = _make_raw_streams(
            time=[0, 1, 2, 3],
            latlng=[[40.0, -74.0], None, [40.2, -74.2], None],
            altitude=[100.0, 105.0, 110.0, 115.0],
            heartrate=[140, 145, 150, 155],
        )
        result = _clean_streams(activity_id=1, raw_streams=raw)

        assert result.point_count == 2
        assert result.time == [0, 2]
        assert result.latlng == [[40.0, -74.0], [40.2, -74.2]]
        assert result.altitude == [100.0, 110.0]
        assert result.heartrate == [140, 150]

    def test_malformed_latlng_filtered(self) -> None:
        """Single-element latlng arrays should be treated as corrupt."""
        raw = _make_raw_streams(
            time=[0, 1],
            latlng=[[40.0, -74.0], [40.1]],  # second is malformed
            altitude=[100.0, 105.0],
        )
        result = _clean_streams(activity_id=2, raw_streams=raw)

        assert result.point_count == 1
        assert result.latlng == [[40.0, -74.0]]

    def test_chronological_sort(self) -> None:
        """Output must be sorted by time even if Strava sends it unsorted."""
        raw = _make_raw_streams(
            time=[5, 2, 8, 1],
            latlng=[[1, 1], [2, 2], [3, 3], [4, 4]],
            altitude=[10.0, 20.0, 30.0, 40.0],
            heartrate=[100, 110, 120, 130],
        )
        result = _clean_streams(activity_id=3, raw_streams=raw)

        assert result.time == [1, 2, 5, 8]
        assert result.latlng == [[4, 4], [2, 2], [1, 1], [3, 3]]
        assert result.altitude == [40.0, 20.0, 10.0, 30.0]
        assert result.heartrate == [130, 110, 100, 120]

    def test_missing_heartrate_becomes_none(self) -> None:
        """When no HR sensor was worn, heartrate should be all Nones."""
        raw = _make_raw_streams(
            time=[0, 1],
            latlng=[[40.0, -74.0], [40.1, -74.1]],
            altitude=[100.0, 105.0],
            # heartrate deliberately omitted
        )
        result = _clean_streams(activity_id=4, raw_streams=raw)

        assert result.heartrate == [None, None]

    def test_missing_altitude_becomes_none(self) -> None:
        """Activities without altitude data should fill Nones."""
        raw = _make_raw_streams(
            time=[0, 1],
            latlng=[[40.0, -74.0], [40.1, -74.1]],
            # altitude deliberately omitted
            heartrate=[140, 145],
        )
        result = _clean_streams(activity_id=5, raw_streams=raw)

        assert result.altitude == [None, None]

    def test_all_null_gps_raises(self) -> None:
        """If every sample has null GPS, we should get a clear error."""
        raw = _make_raw_streams(
            time=[0, 1, 2],
            latlng=[None, None, None],
        )
        with pytest.raises(StreamDataError, match="all GPS samples were null"):
            _clean_streams(activity_id=6, raw_streams=raw)

    def test_missing_time_stream_raises(self) -> None:
        """Activities missing the time stream entirely should fail fast."""
        raw = [_make_stream("latlng", [[40.0, -74.0]])]

        with pytest.raises(StreamDataError, match="missing required"):
            _clean_streams(activity_id=7, raw_streams=raw)

    def test_missing_latlng_stream_raises(self) -> None:
        """Activities missing latlng (e.g. treadmill) should fail fast."""
        raw = [_make_stream("time", [0, 1, 2])]

        with pytest.raises(StreamDataError, match="missing required"):
            _clean_streams(activity_id=8, raw_streams=raw)

    def test_activity_id_preserved(self) -> None:
        """The activity_id in the output must match the input."""
        raw = _make_raw_streams(
            time=[0],
            latlng=[[40.0, -74.0]],
        )
        result = _clean_streams(activity_id=42, raw_streams=raw)
        assert result.activity_id == 42

    def test_combined_filter_and_sort(self) -> None:
        """Filtering and sorting must compose correctly."""
        raw = _make_raw_streams(
            time=[10, 5, 1, 8],
            latlng=[None, [2, 2], [1, 1], [3, 3]],
            altitude=[None, 200.0, 100.0, 300.0],
            heartrate=[None, 120, 110, 130],
        )
        result = _clean_streams(activity_id=9, raw_streams=raw)

        # index 0 filtered (null GPS), rest sorted by time: 1→5→8
        assert result.point_count == 3
        assert result.time == [1, 5, 8]
        assert result.latlng == [[1, 1], [2, 2], [3, 3]]
