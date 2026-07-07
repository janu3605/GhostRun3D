"""
Strava API client — all HTTP communication with Strava lives here.

Design notes
────────────
• Uses httpx.AsyncClient for non-blocking I/O under FastAPI.
• Raises domain-specific exceptions so the router layer can map
  them to appropriate HTTP status codes.
• Never stores tokens — that responsibility belongs to the caller.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from app.config import Settings, get_settings
from app.models.strava import ActivityStreams, StravaTokenResponse

logger = logging.getLogger(__name__)

# ── Exceptions ──────────────────────────────────────────────────────


class StravaAPIError(Exception):
    """Raised when Strava returns a non-2xx response."""

    def __init__(self, status_code: int, detail: str) -> None:
        self.status_code = status_code
        self.detail = detail
        super().__init__(f"Strava API {status_code}: {detail}")


class StreamDataError(Exception):
    """Raised when stream data is missing, empty, or unparseable."""


# ── Public helpers ──────────────────────────────────────────────────


def build_authorization_url(settings: Settings | None = None) -> str:
    """
    Construct the Strava OAuth authorization URL.

    The user's browser is redirected here to grant us access.
    We request `activity:read_all` so we can pull streams for
    private activities too.
    """
    s = settings or get_settings()
    params = {
        "client_id": s.strava_client_id,
        "redirect_uri": s.strava_redirect_uri,
        "response_type": "code",
        "approval_prompt": "auto",
        "scope": "activity:read_all",
    }
    query = "&".join(f"{k}={v}" for k, v in params.items())
    return f"{s.strava_auth_url}?{query}"


async def exchange_token(code: str, settings: Settings | None = None) -> StravaTokenResponse:
    """
    Exchange a one-time authorization code for long-lived tokens.

    Returns a validated StravaTokenResponse (access + refresh tokens,
    expiry, and minimal athlete profile).
    """
    s = settings or get_settings()

    payload = {
        "client_id": s.strava_client_id,
        "client_secret": s.strava_client_secret,
        "code": code,
        "grant_type": "authorization_code",
    }

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(s.strava_token_url, data=payload)

    if resp.status_code != 200:
        logger.error("Token exchange failed: %s %s", resp.status_code, resp.text)
        raise StravaAPIError(resp.status_code, resp.text)

    data = resp.json()
    logger.info(
        "Token obtained for athlete %s (expires_at=%s)",
        data.get("athlete", {}).get("id"),
        data.get("expires_at"),
    )
    return StravaTokenResponse(**data)


async def fetch_athlete_activities(
    access_token: str,
    per_page: int = 30,
    page: int = 1,
    settings: Settings | None = None,
) -> list[dict]:
    """
    Fetch the authenticated athlete's recent activities.

    Returns a list of lightweight activity summaries suitable for
    a picker UI (id, name, type, distance, date, etc.).
    """
    s = settings or get_settings()
    url = f"{s.strava_api_base}/athlete/activities"

    params = {"per_page": per_page, "page": page}
    headers = {"Authorization": f"Bearer {access_token}"}

    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(url, params=params, headers=headers)

    if resp.status_code != 200:
        logger.error(
            "Activity list fetch failed: %s %s",
            resp.status_code, resp.text,
        )
        raise StravaAPIError(resp.status_code, resp.text)

    activities = resp.json()
    logger.info("Fetched %d activities (page %d)", len(activities), page)
    return activities


async def fetch_activity_streams(
    activity_id: int,
    access_token: str,
    settings: Settings | None = None,
) -> ActivityStreams:
    """
    Pull raw telemetry streams for one activity, clean them,
    and return parallel arrays guaranteed to be in sync.

    Cleaning rules
    ──────────────
    1. Drop any sample where latlng is null (GPS dropout).
    2. Back-fill missing altitude with None (barometer gap).
    3. Back-fill missing heartrate with None (no HR strap).
    4. Sort all arrays chronologically by the time-delta array.
    """
    s = settings or get_settings()
    url = f"{s.strava_api_base}/activities/{activity_id}/streams"

    params = {
        "keys": "latlng,time,altitude,heartrate",
        "key_type": "stream",
    }
    headers = {"Authorization": f"Bearer {access_token}"}

    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(url, params=params, headers=headers)

    if resp.status_code != 200:
        logger.error(
            "Stream fetch failed for activity %s: %s %s",
            activity_id, resp.status_code, resp.text,
        )
        raise StravaAPIError(resp.status_code, resp.text)

    raw_streams: list[dict[str, Any]] = resp.json()
    return _clean_streams(activity_id, raw_streams)


# ── Internal helpers ────────────────────────────────────────────────


def _extract_stream(
    streams: list[dict[str, Any]],
    key: str,
) -> list[Any] | None:
    """
    Strava returns streams as a list of objects:
        [{"type": "latlng", "data": [...]}, {"type": "time", "data": [...]}, ...]

    Pull out the `data` array for the requested key, or None if
    that stream wasn't recorded (e.g. heartrate without a sensor).
    """
    for stream in streams:
        if stream.get("type") == key:
            return stream.get("data")
    return None


def _clean_streams(
    activity_id: int,
    raw_streams: list[dict[str, Any]],
) -> ActivityStreams:
    """
    Zip → filter → sort → unzip.

    After this function returns, every list in the ActivityStreams
    model has exactly the same length and no null GPS values.
    """
    latlng_raw = _extract_stream(raw_streams, "latlng")
    time_raw = _extract_stream(raw_streams, "time")

    if not latlng_raw or not time_raw:
        raise StreamDataError(
            f"Activity {activity_id} is missing required latlng or time streams. "
            "This may be a manual entry or a treadmill run."
        )

    n = len(time_raw)

    # Optional streams — pad with None if absent or shorter
    altitude_raw = _extract_stream(raw_streams, "altitude") or [None] * n
    heartrate_raw = _extract_stream(raw_streams, "heartrate") or [None] * n

    # Pad in case Strava returns streams of unequal length (rare but documented)
    altitude_raw.extend([None] * (n - len(altitude_raw)))
    heartrate_raw.extend([None] * (n - len(heartrate_raw)))

    # Zip into sample tuples for atomic filtering
    samples = list(zip(time_raw, latlng_raw, altitude_raw, heartrate_raw))

    # ── Filter: drop any sample where GPS is null ──────────────
    clean = [
        (t, ll, alt, hr)
        for t, ll, alt, hr in samples
        if ll is not None and len(ll) == 2
    ]

    if not clean:
        raise StreamDataError(
            f"Activity {activity_id}: all GPS samples were null after cleaning."
        )

    # ── Sort chronologically by time delta ─────────────────────
    clean.sort(key=lambda s: s[0])

    # ── Unzip back into parallel arrays ────────────────────────
    times, latlngs, altitudes, heartrates = zip(*clean)

    logger.info(
        "Activity %s: %d raw samples → %d clean samples",
        activity_id, n, len(clean),
    )

    return ActivityStreams(
        activity_id=activity_id,
        point_count=len(clean),
        time=list(times),
        latlng=[list(ll) for ll in latlngs],
        altitude=list(altitudes),
        heartrate=list(heartrates),
    )
