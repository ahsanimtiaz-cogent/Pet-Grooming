from __future__ import annotations

import pickle
from pathlib import Path

import pytest

from pet_grooming.config import Settings, load_settings
from pet_grooming.mcp_server import server as server_mod
from pet_grooming.mcp_server.tools import GroomingTools
from pet_grooming.services import calendar_service as cal_mod
from pet_grooming.services.calendar_service import CalendarService

from .fakes import FakeSheets


class FakeCreds:
    def __init__(
        self,
        *,
        valid: bool = True,
        expired: bool = False,
        refresh_token: str | None = None,
    ) -> None:
        self.valid = valid
        self.expired = expired
        self.refresh_token = refresh_token
        self.refreshed = False

    def refresh(self, _request) -> None:
        self.refreshed = True
        self.valid = True
        self.expired = False


class FakeExecute:
    def __init__(self, result: dict | None = None, exc: Exception | None = None) -> None:
        self.result = result or {}
        self.exc = exc

    def execute(self) -> dict:
        if self.exc:
            raise self.exc
        return self.result


class FakeEvents:
    def __init__(self) -> None:
        self.inserted: list[dict] = []
        self.deleted: list[dict] = []
        self.list_calls: list[dict] = []
        self.list_response: dict = {"items": []}
        self.delete_exc: Exception | None = None

    def insert(self, *, calendarId: str, body: dict) -> FakeExecute:
        self.inserted.append({"calendarId": calendarId, "body": body})
        return FakeExecute({"id": "evt-123"})

    def delete(self, *, calendarId: str, eventId: str) -> FakeExecute:
        self.deleted.append({"calendarId": calendarId, "eventId": eventId})
        return FakeExecute(exc=self.delete_exc)

    def list(self, **kwargs) -> FakeExecute:
        self.list_calls.append(kwargs)
        return FakeExecute(self.list_response)


class FakeCalendars:
    def __init__(self) -> None:
        self.created: list[dict] = []

    def get(self, *, calendarId: str) -> FakeExecute:
        return FakeExecute({"id": calendarId, "summary": "Primary"})

    def insert(self, *, body: dict) -> FakeExecute:
        self.created.append(body)
        return FakeExecute({"id": "new-calendar"})


class FakeAcl:
    def __init__(self) -> None:
        self.inserted: list[dict] = []

    def insert(self, *, calendarId: str, body: dict) -> FakeExecute:
        self.inserted.append({"calendarId": calendarId, "body": body})
        return FakeExecute({})


class FakeGoogleService:
    def __init__(self) -> None:
        self.events_api = FakeEvents()
        self.calendars_api = FakeCalendars()
        self.acl_api = FakeAcl()

    def events(self) -> FakeEvents:
        return self.events_api

    def calendars(self) -> FakeCalendars:
        return self.calendars_api

    def acl(self) -> FakeAcl:
        return self.acl_api


class BuildRecorder:
    def __init__(self, service: FakeGoogleService) -> None:
        self.service = service
        self.calls: list[dict] = []

    def __call__(self, api: str, version: str, **kwargs) -> FakeGoogleService:
        self.calls.append({"api": api, "version": version, **kwargs})
        return self.service


class FlowRecorder:
    def __init__(self, creds: FakeCreds) -> None:
        self.creds = creds
        self.from_client_calls: list[dict] = []
        self.local_server_ports: list[int] = []

    def from_client_secrets_file(self, credentials_path: str, scopes: list[str]):
        self.from_client_calls.append({"path": credentials_path, "scopes": scopes})
        return self

    def run_local_server(self, port: int = 0) -> FakeCreds:
        self.local_server_ports.append(port)
        return self.creds


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        google_calendar_credentials_file=str(tmp_path / "credentials.json"),
        google_calendar_token_file=str(tmp_path / "token.pickle"),
        google_calendar_id="primary",
        default_timezone="Asia/Karachi",
    )


def _calendar_with_token(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    creds: FakeCreds | None = None,
) -> tuple[CalendarService, FakeGoogleService, BuildRecorder]:
    settings = _settings(tmp_path)
    with open(settings.google_calendar_token_file, "wb") as fh:
        pickle.dump(creds or FakeCreds(valid=True), fh)
    service = FakeGoogleService()
    build_recorder = BuildRecorder(service)
    monkeypatch.setattr(cal_mod, "build", build_recorder)
    return CalendarService(settings), service, build_recorder


def test_load_settings_reads_calendar_oauth_paths(monkeypatch):
    monkeypatch.setenv("GOOGLE_CALENDAR_CREDENTIALS_FILE", "/tmp/oauth-client.json")
    monkeypatch.setenv("GOOGLE_CALENDAR_TOKEN_FILE", "/tmp/oauth-token.pickle")

    settings = load_settings()

    assert settings.google_calendar_credentials_file == "/tmp/oauth-client.json"
    assert settings.google_calendar_token_file == "/tmp/oauth-token.pickle"


def test_calendar_service_reuses_cached_valid_oauth_token(tmp_path, monkeypatch):
    creds = FakeCreds(valid=True)
    settings = _settings(tmp_path)
    with open(settings.google_calendar_token_file, "wb") as fh:
        pickle.dump(creds, fh)
    service = FakeGoogleService()
    build_recorder = BuildRecorder(service)
    flow_recorder = FlowRecorder(FakeCreds(valid=True))

    monkeypatch.setattr(cal_mod, "build", build_recorder)
    monkeypatch.setattr(cal_mod.InstalledAppFlow, "from_client_secrets_file", flow_recorder.from_client_secrets_file)

    CalendarService(settings)

    assert flow_recorder.from_client_calls == []
    assert len(build_recorder.calls) == 1
    call = build_recorder.calls[0]
    assert call["api"] == "calendar"
    assert call["version"] == "v3"
    assert call["cache_discovery"] is False
    assert isinstance(call["credentials"], FakeCreds)
    assert call["credentials"].valid


def test_calendar_service_runs_oauth_flow_and_writes_token_when_token_missing(tmp_path, monkeypatch):
    settings = _settings(tmp_path)
    service = FakeGoogleService()
    build_recorder = BuildRecorder(service)
    flow_creds = FakeCreds(valid=True)
    flow_recorder = FlowRecorder(flow_creds)

    monkeypatch.setattr(cal_mod, "build", build_recorder)
    monkeypatch.setattr(cal_mod.InstalledAppFlow, "from_client_secrets_file", flow_recorder.from_client_secrets_file)

    CalendarService(settings)

    assert flow_recorder.from_client_calls == [
        {"path": settings.google_calendar_credentials_file, "scopes": cal_mod.CALENDAR_SCOPES}
    ]
    assert flow_recorder.local_server_ports == [0]
    with open(settings.google_calendar_token_file, "rb") as fh:
        stored = pickle.load(fh)
    assert isinstance(stored, FakeCreds)
    assert stored.valid


def test_create_event_sends_expected_calendar_event_body(tmp_path, monkeypatch):
    calendar, service, _build_recorder = _calendar_with_token(tmp_path, monkeypatch)

    event_id = calendar.create_event(
        "Full Groom - Ada",
        "2026-06-10T09:00:00+05:00",
        "2026-06-10T10:30:00+05:00",
        "Lead LEAD123",
        "Asia/Karachi",
    )

    assert event_id == "evt-123"
    assert service.events_api.inserted == [
        {
            "calendarId": "primary",
            "body": {
                "summary": "Full Groom - Ada",
                "description": "Lead LEAD123",
                "start": {
                    "dateTime": "2026-06-10T09:00:00+05:00",
                    "timeZone": "Asia/Karachi",
                },
                "end": {
                    "dateTime": "2026-06-10T10:30:00+05:00",
                    "timeZone": "Asia/Karachi",
                },
            },
        }
    ]


def test_list_busy_converts_calendar_events_to_timezone_aware_windows(tmp_path, monkeypatch):
    calendar, service, _build_recorder = _calendar_with_token(tmp_path, monkeypatch)
    service.events_api.list_response = {
        "items": [
            {
                "start": {"dateTime": "2026-06-10T04:00:00+00:00"},
                "end": {"dateTime": "2026-06-10T05:30:00+00:00"},
            }
        ]
    }

    busy = calendar.list_busy("2026-06-10", "Asia/Karachi")

    assert [start.isoformat() for start, _end in busy] == ["2026-06-10T09:00:00+05:00"]
    assert [end.isoformat() for _start, end in busy] == ["2026-06-10T10:30:00+05:00"]
    assert service.events_api.list_calls == [
        {
            "calendarId": "primary",
            "timeMin": "2026-06-10T00:00:00+05:00",
            "timeMax": "2026-06-11T00:00:00+05:00",
            "singleEvents": True,
            "orderBy": "startTime",
        }
    ]


def test_delete_event_is_best_effort(tmp_path, monkeypatch):
    calendar, service, _build_recorder = _calendar_with_token(tmp_path, monkeypatch)
    service.events_api.delete_exc = RuntimeError("calendar unavailable")

    calendar.delete_event("evt-123")

    assert service.events_api.deleted == [{"calendarId": "primary", "eventId": "evt-123"}]


def test_mcp_tools_initialization_does_not_eagerly_authorize_calendar(monkeypatch):
    class BrokenCalendar:
        def __init__(self, _settings) -> None:
            raise FileNotFoundError("credentials.json")

    server_mod._tools = None
    monkeypatch.setattr(server_mod, "SheetsRepo", lambda _settings: FakeSheets())
    monkeypatch.setattr(server_mod, "CalendarService", BrokenCalendar)
    monkeypatch.setattr(server_mod, "load_settings", lambda: Settings(default_timezone="Asia/Karachi"))

    tools = server_mod.get_tools()
    result = tools.start_lead("discord-user")

    assert result["ok"]
    assert result["lead"]["status"] == "initiated"


def test_get_available_slots_returns_calendar_error_when_calendar_setup_fails():
    class BrokenCalendar:
        def list_busy(self, _date_iso: str, _tz: str):
            raise FileNotFoundError("credentials.json")

        def create_event(self, *_args, **_kwargs):
            raise AssertionError("not used")

        def delete_event(self, *_args, **_kwargs):
            raise AssertionError("not used")

    tools = GroomingTools(
        sheets=FakeSheets(),
        calendar=BrokenCalendar(),
        scheduler=server_mod.IntentScheduler(),
        settings=Settings(default_timezone="Asia/Karachi"),
    )

    result = tools.get_available_slots("2026-06-10", "SVC001")

    assert not result["ok"]
    assert result["reason"] == "calendar_error"
    assert "scripts/setup_calendar.py" in result["hint"]


def test_book_appointment_returns_calendar_error_when_calendar_conflict_check_fails():
    class BrokenCalendar:
        def list_busy(self, _date_iso: str, _tz: str):
            raise FileNotFoundError("credentials.json")

        def create_event(self, *_args, **_kwargs):
            raise AssertionError("not used")

        def delete_event(self, *_args, **_kwargs):
            raise AssertionError("not used")

    tools = GroomingTools(
        sheets=FakeSheets(),
        calendar=BrokenCalendar(),
        scheduler=server_mod.IntentScheduler(),
        settings=Settings(default_timezone="Asia/Karachi"),
    )
    lead = tools.start_lead("discord-user")["lead"]
    lead_id = lead["lead_id"]
    tools.capture_contact(lead_id, name="Syed", phone="+1555")
    tools.capture_pet(lead_id, breed="Poodle", weight_kg=12, age_years=3, coat_condition="curly")
    tools.mark_qualified(lead_id)

    result = tools.book_appointment(lead_id, "SVC001", "2026-06-10T09:00:00+05:00")

    assert not result["ok"]
    assert result["reason"] == "calendar_error"
    assert "scripts/setup_calendar.py" in result["hint"]
