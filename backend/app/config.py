"""
Centralised configuration loaded once from environment / .env file.

Every secret and tuneable lives here so the rest of the codebase
never touches os.environ directly.
"""

from functools import lru_cache
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # ── Strava OAuth 2.0 ────────────────────────────────────────────
    strava_client_id: str
    strava_client_secret: str
    strava_redirect_uri: str = "http://localhost:8000/auth/strava/callback"

    # ── Strava API base URLs (overridable for testing) ──────────────
    strava_auth_url: str = "https://www.strava.com/oauth/authorize"
    strava_token_url: str = "https://www.strava.com/oauth/token"
    strava_api_base: str = "https://www.strava.com/api/v3"

    # ── App settings ────────────────────────────────────────────────
    app_name: str = "GhostRun 3D"
    debug: bool = False

    model_config = {
        "env_file": ".env",
        "env_file_encoding": "utf-8",
        "case_sensitive": False,
    }


@lru_cache()
def get_settings() -> Settings:
    """Return a cached singleton so .env is only parsed once."""
    return Settings()
