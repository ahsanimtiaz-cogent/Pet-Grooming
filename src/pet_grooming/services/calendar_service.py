"""``CalendarService`` — the live Google Calendar backend.

Implements ``services.base.CalendarBackend`` and adds a couple of admin helpers
(create/share a calendar) used by ``scripts/setup_calendar.py``. Auth is the
same service account used for Sheets; ``GOOGLE_CALENDAR_ID`` defaults to
``primary`` (the service account's own calendar).
"""
from __future__ import annotations

from datetime import datetime

from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build

from ..config import Settings
from ..timeutils import at, parse_iso, to_iso, tz

_SCOPES = ["https://www.googleapis.com/auth/calendar"]


class CalendarService:
    def __init__(self, settings: Settings):
        settings.require("google_service_account_file")
        self._settings = settings
        self.calendar_id = settings.google_calendar_id or "primary"
        creds = Credentials.from_service_account_file(
            settings.google_service_account_file, scopes=_SCOPES
        )
        self.service = build("calendar", "v3", credentials=creds, cache_discovery=False)

    # --- CalendarBackend ---------------------------------------------------
    def list_busy(self, date_iso: str, tz_name: str) -> list[tuple[datetime, datetime]]:
        day_start = at(date_iso, 0, 0, tz_name)
        day_end = at(date_iso, 23, 59, tz_name)
        body = {
            "timeMin": to_iso(day_start),
            "timeMax": to_iso(day_end),
            "timeZone": tz_name,
            "items": [{"id": self.calendar_id}],
        }
        resp = self.service.freebusy().query(body=body).execute()
        cal = resp.get("calendars", {}).get(self.calendar_id, {})
        out: list[tuple[datetime, datetime]] = []
        for slot in cal.get("busy", []):
            start = parse_iso(slot.get("start", ""))
            end = parse_iso(slot.get("end", ""))
            if start and end:
                out.append((start.astimezone(tz(tz_name)), end.astimezone(tz(tz_name))))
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
        self.service.events().delete(calendarId=self.calendar_id, eventId=event_id).execute()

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
