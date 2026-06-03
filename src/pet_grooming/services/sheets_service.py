"""``SheetsRepo`` — the live Google Sheets backend (gspread + service account).

Implements ``services.base.SheetsBackend``. Reads are header-keyed
(``get_all_records``); writes project through the HEADER lists in
``domain.models`` and target a row located by its key column, so a column
reorder in the sheet can't scramble a write.
"""
from __future__ import annotations

import gspread
from google.oauth2.service_account import Credentials
from gspread.utils import rowcol_to_a1

from ..config import Settings
from ..domain import models as m
from ..domain.models import Appointment, BrandConfig, Lead, Pet, Service
from ..ids import new_lead_id, new_pet_id
from ..timeutils import date_only, now_iso

_SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]


class SheetsRepo:
    def __init__(self, settings: Settings):
        settings.require("google_sheet_id", "google_service_account_file")
        self._settings = settings
        creds = Credentials.from_service_account_file(
            settings.google_service_account_file, scopes=_SCOPES
        )
        self._client = gspread.authorize(creds)
        self._sh = self._client.open_by_key(settings.google_sheet_id)
        self._ws_cache: dict[str, gspread.Worksheet] = {}

    # --- low-level helpers -------------------------------------------------
    def _ws(self, name: str) -> gspread.Worksheet:
        if name not in self._ws_cache:
            self._ws_cache[name] = self._sh.worksheet(name)
        return self._ws_cache[name]

    def _records(self, name: str) -> list[dict]:
        return self._ws(name).get_all_records()

    def _row_index(self, name: str, key_col: str, value: str) -> int | None:
        """1-based sheet row number where key_col == value (header is row 1)."""
        ws = self._ws(name)
        header = ws.row_values(1)
        if key_col not in header:
            return None
        col_idx = header.index(key_col) + 1
        col = ws.col_values(col_idx)
        for i, cell in enumerate(col[1:], start=2):  # skip header
            if str(cell) == str(value):
                return i
        return None

    def _write_row(self, name: str, header: list[str], row_idx: int, record: dict) -> None:
        values = m.row_from(header, record)
        last = rowcol_to_a1(row_idx, len(header))
        first = rowcol_to_a1(row_idx, 1)
        self._ws(name).update(f"{first}:{last}", [values], value_input_option="USER_ENTERED")

    def _append_row(self, name: str, header: list[str], record: dict) -> None:
        self._ws(name).append_row(m.row_from(header, record), value_input_option="USER_ENTERED")

    # --- brand / catalog ---------------------------------------------------
    def get_brand_config(self) -> BrandConfig:
        records = self._records(m.WS_BRAND)
        return BrandConfig.from_record(records[0]) if records else BrandConfig()

    def list_services(self) -> list[Service]:
        return [Service.from_record(r) for r in self._records(m.WS_SERVICES) if r.get("service_id")]

    def get_service(self, service_id: str) -> Service | None:
        for svc in self.list_services():
            if svc.service_id == service_id:
                return svc
        return None

    # --- leads -------------------------------------------------------------
    def create_lead(self, discord_user_id: str, source: str = "discord") -> Lead:
        lead = Lead(
            lead_id=new_lead_id(),
            created_at_iso=now_iso(self._settings.default_timezone),
            source=source,
            discord_user_id=str(discord_user_id),
            status="initiated",
        )
        self._append_row(m.WS_LEADS, m.LEADS_HEADER, lead.to_record())
        return lead

    def get_lead(self, lead_id: str) -> Lead | None:
        for r in self._records(m.WS_LEADS):
            if str(r.get("lead_id")) == str(lead_id):
                return Lead.from_record(r)
        return None

    def get_lead_by_discord(self, discord_user_id: str) -> Lead | None:
        match = None
        for r in self._records(m.WS_LEADS):
            if str(r.get("discord_user_id")) == str(discord_user_id):
                match = r  # keep last (most recent) match
        return Lead.from_record(match) if match else None

    def update_lead(self, lead_id: str, **fields) -> Lead:
        lead = self.get_lead(lead_id)
        if lead is None:
            raise KeyError(f"lead not found: {lead_id}")
        record = lead.to_record()
        for k, v in fields.items():
            if k in record and v not in (None, ""):
                record[k] = v
        row_idx = self._row_index(m.WS_LEADS, "lead_id", lead_id)
        if row_idx:
            self._write_row(m.WS_LEADS, m.LEADS_HEADER, row_idx, record)
        return Lead.from_record(record)

    def set_lead_status(self, lead_id: str, status: str) -> Lead:
        return self.update_lead(lead_id, status=status)

    # --- pets --------------------------------------------------------------
    def get_pet(self, lead_id: str) -> Pet | None:
        for r in self._records(m.WS_PETS):
            if str(r.get("lead_id")) == str(lead_id):
                return Pet.from_record(r)
        return None

    def upsert_pet(self, lead_id: str, **fields) -> Pet:
        existing = self.get_pet(lead_id)
        if existing is None:
            pet = Pet(lead_id=str(lead_id), pet_id=new_pet_id())
        else:
            pet = existing
        for k, v in fields.items():
            if hasattr(pet, k) and v not in (None, ""):
                setattr(pet, k, v)
        record = pet.to_record()
        row_idx = self._row_index(m.WS_PETS, "pet_id", pet.pet_id)
        if row_idx:
            self._write_row(m.WS_PETS, m.PETS_HEADER, row_idx, record)
        else:
            self._append_row(m.WS_PETS, m.PETS_HEADER, record)
        return pet

    # --- appointments ------------------------------------------------------
    def list_appointments_for_lead(self, lead_id: str) -> list[Appointment]:
        return [
            Appointment.from_record(r)
            for r in self._records(m.WS_APPOINTMENTS)
            if str(r.get("lead_id")) == str(lead_id)
        ]

    def list_appointments_on(self, date_iso: str) -> list[Appointment]:
        day = date_only(date_iso)
        return [
            Appointment.from_record(r)
            for r in self._records(m.WS_APPOINTMENTS)
            if date_only(str(r.get("scheduled_at_iso", ""))) == day
        ]

    def add_appointment(self, appt: Appointment) -> Appointment:
        self._append_row(m.WS_APPOINTMENTS, m.APPTS_HEADER, appt.to_record())
        return appt

    def delete_appointment(self, appt_id: str) -> None:
        row_idx = self._row_index(m.WS_APPOINTMENTS, "appt_id", appt_id)
        if row_idx:
            self._ws(m.WS_APPOINTMENTS).delete_rows(row_idx)
