"""
Strava OAuth & data-ingestion router.

Endpoints
─────────
GET  /auth/strava            → Redirect browser to Strava consent screen.
GET  /auth/strava/callback    → Exchange code → tokens, return athlete info.
GET  /activities/{id}/streams → Fetch + clean telemetry for one activity.

Token handling note
───────────────────
Tokens are held in a simple in-memory dict keyed by athlete ID.
This is intentionally temporary — Phase 2+ will introduce a proper
persistence layer (Redis / Postgres).  The current design lets us
iterate on the data pipeline without coupling to a DB schema yet.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import RedirectResponse

from app.models.strava import ActivityStreams, StravaTokenResponse
from app.services.strava import (
    StravaAPIError,
    StreamDataError,
    build_authorization_url,
    exchange_token,
    fetch_athlete_activities,
    fetch_activity_streams,
)

logger = logging.getLogger(__name__)
router = APIRouter()

# ── Ephemeral token store (replaced by DB in Phase 2) ──────────────
_token_store: dict[int, StravaTokenResponse] = {}


# ── OAuth flow ──────────────────────────────────────────────────────


@router.get(
    "/auth/strava",
    summary="Initiate Strava OAuth",
    tags=["auth"],
)
async def authorize_strava() -> RedirectResponse:
    """Redirect the user's browser to Strava's OAuth consent screen."""
    url = build_authorization_url()
    logger.info("Redirecting to Strava OAuth: %s", url)
    return RedirectResponse(url=url)


@router.get(
    "/auth/strava/callback",
    summary="Strava OAuth callback",
    response_model=StravaTokenResponse,
    tags=["auth"],
)
async def strava_callback(
    code: str = Query(..., description="Authorization code from Strava"),
    scope: str = Query("", description="Granted scopes"),
) -> StravaTokenResponse:
    """
    Strava redirects here after the user grants consent.

    We exchange the one-time `code` for a long-lived access token,
    stash it in memory, and return the full token payload (including
    the athlete profile) to the caller.
    """
    try:
        token_resp = await exchange_token(code)
    except StravaAPIError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=f"Strava token exchange failed: {exc.detail}",
        ) from exc

    # Verify the granted scope includes activity read access
    if scope and "activity:read" not in scope:
        logger.warning(
            "Athlete %s granted insufficient scope: %s",
            token_resp.athlete.id,
            scope,
        )
        raise HTTPException(
            status_code=403,
            detail=(
                "GhostRun 3D requires the 'activity:read_all' scope. "
                "Please re-authorize and grant activity access."
            ),
        )

    _token_store[token_resp.athlete.id] = token_resp
    logger.info(
        "Stored token for athlete %s (%s %s)",
        token_resp.athlete.id,
        token_resp.athlete.firstname,
        token_resp.athlete.lastname,
    )

    # Redirect to the activity picker with the athlete ID
    return RedirectResponse(
        url=f"/picker.html?athlete_id={token_resp.athlete.id}",
        status_code=302,
    )


# ── Activity streams ────────────────────────────────────────────────


@router.get(
    "/activities/{activity_id}/streams",
    summary="Fetch cleaned activity streams",
    response_model=ActivityStreams,
    tags=["activities"],
)
async def get_activity_streams(
    activity_id: int,
    athlete_id: int = Query(
        ...,
        description="Athlete ID whose stored token to use",
    ),
) -> ActivityStreams:
    """
    Pull latlng, time, altitude, and heartrate streams for a single
    Strava activity, clean them, and return as parallel arrays.

    The response object guarantees:
    • All arrays have the same length (`point_count`).
    • No null GPS values — dropout samples are discarded.
    • Arrays are sorted chronologically by time delta.
    """
    token = _token_store.get(athlete_id)
    if token is None:
        raise HTTPException(
            status_code=401,
            detail=(
                f"No stored token for athlete {athlete_id}. "
                "Complete the OAuth flow first via GET /auth/strava."
            ),
        )

    try:
        streams = await fetch_activity_streams(
            activity_id=activity_id,
            access_token=token.access_token,
        )
    except StravaAPIError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=f"Strava API error: {exc.detail}",
        ) from exc
    except StreamDataError as exc:
        raise HTTPException(
            status_code=422,
            detail=str(exc),
        ) from exc

    return streams


# ── Activity list ───────────────────────────────────────────────────


@router.get(
    "/activities",
    summary="List recent activities",
    tags=["activities"],
)
async def list_activities(
    athlete_id: int = Query(
        ...,
        description="Athlete ID whose stored token to use",
    ),
    per_page: int = Query(30, description="Activities per page"),
    page: int = Query(1, description="Page number"),
) -> list[dict]:
    """
    Return the authenticated athlete's recent activities.

    Each item contains Strava summary fields: id, name, type,
    distance, moving_time, start_date, etc.
    """
    token = _token_store.get(athlete_id)
    if token is None:
        raise HTTPException(
            status_code=401,
            detail=(
                f"No stored token for athlete {athlete_id}. "
                "Complete the OAuth flow first via GET /auth/strava."
            ),
        )

    try:
        activities = await fetch_athlete_activities(
            access_token=token.access_token,
            per_page=per_page,
            page=page,
        )
    except StravaAPIError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=f"Strava API error: {exc.detail}",
        ) from exc

    return activities
