"""``CalendarService`` — the live Google Calendar backend.

Implements ``services.base.CalendarBackend`` and adds a couple of admin helpers
(create/share a calendar) used by ``scripts/setup_calendar.py``. Auth uses an
OAuth Desktop client so bookings land on the authorized user's calendar.
"""
from __future__ import annotations

import logging
import os
import pickle
from datetime import datetime, timedelta

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

from ..config import Settings
from ..timeutils import at, parse_iso, to_iso, tz

logger = logging.getLogger(__name__)

CALENDAR_SCOPES = ["https://www.googleapis.com/auth/calendar"]


class CalendarService:
    def __init__(self, settings: Settings):
        self._settings = settings
        self.calendar_id = settings.google_calendar_id or "primary"
        self._credentials_path = settings.google_calendar_credentials_file
        self._token_path = settings.google_calendar_token_file
        self.service = self._build_service()

    def _build_service(self):
        creds: Credentials | None = None
        if os.path.exists(self._token_path):
            with open(self._token_path, "rb") as fh:
                creds = pickle.load(fh)

        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            else:
                flow = InstalledAppFlow.from_client_secrets_file(
                    self._credentials_path, CALENDAR_SCOPES
                )
                creds = flow.run_local_server(port=0)

            token_dir = os.path.dirname(os.path.abspath(self._token_path))
            if token_dir:
                os.makedirs(token_dir, exist_ok=True)
            with open(self._token_path, "wb") as fh:
                pickle.dump(creds, fh)

        return build("calendar", "v3", credentials=creds, cache_discovery=False)

    # --- CalendarBackend ---------------------------------------------------
    def list_busy(self, date_iso: str, tz_name: str) -> list[tuple[datetime, datetime]]:
        day_start = at(date_iso, 0, 0, tz_name)
        day_end = day_start + timedelta(days=1)
        resp = self.service.events().list(
            calendarId=self.calendar_id,
            timeMin=to_iso(day_start),
            timeMax=to_iso(day_end),
            singleEvents=True,
            orderBy="startTime",
        ).execute()
        out: list[tuple[datetime, datetime]] = []
        for event in resp.get("items", []):
            start = _event_datetime(event.get("start", {}), tz_name)
            end = _event_datetime(event.get("end", {}), tz_name)
            if start and end:
                out.append((start, end))
        return out

    def create_event(
        self, summary: str, start_iso: str, end_iso: str, description: str, tz_name: str
    ) -> str:
        event = {
            "summary": summary,
            "description": description,
            "start": {"dateTime": start_iso, "timeZone": tz_name},
            "end": {"dateTime": end_iso, "timeZone": tz_name},
        }
        created = self.service.events().insert(calendarId=self.calendar_id, body=event).execute()
        return created["id"]

    def delete_event(self, event_id: str) -> None:
        if not event_id:
            return
        try:
            self.service.events().delete(calendarId=self.calendar_id, eventId=event_id).execute()
        except Exception as exc:  # pragma: no cover - best-effort rollback cleanup
            logger.warning("Failed to delete calendar event %s: %s", event_id, exc)

    # --- admin helpers (setup_calendar.py) ---------------------------------
    def get_metadata(self) -> dict:
        return self.service.calendars().get(calendarId=self.calendar_id).execute()

    def create_secondary_calendar(self, summary: str, tz_name: str) -> str:
        body = {"summary": summary, "timeZone": tz_name}
        created = self.service.calendars().insert(body=body).execute()
        return created["id"]

    def share_with(self, email: str, role: str = "writer") -> None:
        rule = {"scope": {"type": "user", "value": email}, "role": role}
        self.service.acl().insert(calendarId=self.calendar_id, body=rule).execute()


def _event_datetime(raw: dict, tz_name: str) -> datetime | None:
    value = raw.get("dateTime") or raw.get("date")
    parsed = parse_iso(value or "")
    if not parsed:
        return None
    zone = tz(tz_name)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=zone)
    return parsed.astimezone(zone)
