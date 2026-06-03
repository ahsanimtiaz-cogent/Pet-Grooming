"""Typed settings loaded from `.env`.

Kept dependency-light (stdlib + python-dotenv) so it imports cleanly in the MCP
server process, the Discord host, and the eval suite. Fields are optional with
sensible defaults; call `.require(...)` for the few that a given entrypoint
truly needs (e.g. the bot needs a Discord token; evals need neither Discord nor
network).
"""
from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _list(name: str, default: tuple[str, ...]) -> tuple[str, ...]:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return tuple(item.strip() for item in raw.split(",") if item.strip())


@dataclass(frozen=True)
class Settings:
    # Discord host
    discord_token: str | None = None
    # Gemini
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-2.5-flash"
    # Tried in order when the primary model returns a transient 503/UNAVAILABLE.
    gemini_fallback_models: tuple[str, ...] = ("gemini-2.5-flash-lite", "gemini-flash-latest")
    # Google Sheets / Calendar
    google_sheet_id: str | None = None
    google_service_account_file: str | None = None
    google_calendar_credentials_file: str = "credentials.json"
    google_calendar_token_file: str = "token.pickle"
    google_calendar_id: str = "primary"
    # Behaviour tunables
    business_open_hour: int = 9
    business_close_hour: int = 18
    default_slot_minutes: int = 60
    followup_delay_hours: int = 24
    default_timezone: str = "Asia/Karachi"

    def require(self, *fields: str) -> "Settings":
        missing = [f for f in fields if not getattr(self, f, None)]
        if missing:
            raise RuntimeError(
                "Missing required settings: "
                + ", ".join(missing)
                + ". Set them in .env (see .env.example)."
            )
        return self


def load_settings() -> Settings:
    """Read `.env` (if present) and the process environment into a Settings."""
    load_dotenv()
    return Settings(
        discord_token=os.environ.get("DISCORD_TOKEN") or None,
        gemini_api_key=os.environ.get("GEMINI_API_KEY") or None,
        gemini_model=os.environ.get("GEMINI_MODEL") or "gemini-2.5-flash",
        gemini_fallback_models=_list(
            "GEMINI_FALLBACK_MODELS", ("gemini-2.5-flash-lite", "gemini-flash-latest")
        ),
        google_sheet_id=os.environ.get("GOOGLE_SHEET_ID") or None,
        google_service_account_file=os.environ.get("GOOGLE_SERVICE_ACCOUNT_FILE") or None,
        google_calendar_credentials_file=(
            os.environ.get("GOOGLE_CALENDAR_CREDENTIALS_FILE") or "credentials.json"
        ),
        google_calendar_token_file=os.environ.get("GOOGLE_CALENDAR_TOKEN_FILE") or "token.pickle",
        google_calendar_id=os.environ.get("GOOGLE_CALENDAR_ID") or "primary",
        business_open_hour=_int("BUSINESS_OPEN_HOUR", 9),
        business_close_hour=_int("BUSINESS_CLOSE_HOUR", 18),
        default_slot_minutes=_int("DEFAULT_SLOT_MINUTES", 60),
        followup_delay_hours=_int("FOLLOWUP_DELAY_HOURS", 24),
        default_timezone=os.environ.get("DEFAULT_TIMEZONE") or "Asia/Karachi",
    )
