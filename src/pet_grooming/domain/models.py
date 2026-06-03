"""Dataclasses mirroring the live Google Sheet worksheets.

Column orders below were confirmed against the real spreadsheet via
`scripts/verify_sheets.py` (they differ from ERD.md, which is stale for Pets and
for the JSON pricing fields). Writers always project through these HEADER lists
so a column reorder in the sheet can't silently scramble a write.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

# --- Worksheet names & header orders (source of truth for reads/writes) ---
WS_LEADS = "Leads"
WS_PETS = "Pets"
WS_SERVICES = "Services"
WS_APPOINTMENTS = "Appointments"
WS_BRAND = "BrandConfig"

LEADS_HEADER = ["lead_id", "created_at_iso", "source", "discord_user_id", "name", "phone", "city", "status"]
PETS_HEADER = ["lead_id", "pet_id", "pet_name", "species", "breed", "weight_kg", "age_years", "coat_condition", "notes"]
SERVICES_HEADER = ["service_id", "title", "description", "base_price", "duration_min", "breed_modifier_json", "weight_brackets_json", "upsells_json"]
APPTS_HEADER = ["appt_id", "lead_id", "service_id", "status", "scheduled_at_iso", "calendar_event_id"]
BRAND_HEADER = ["brand_id", "brand_name", "welcome_copy", "hours", "location", "timezone", "upsells_json", "objection_snippets_json"]


def _f(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _json(value: Any, fallback: Any) -> Any:
    if value is None or value == "":
        return fallback
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError, json.JSONDecodeError):
        return fallback


def row_from(header: list[str], record: dict[str, Any]) -> list[Any]:
    """Project a record dict into a row list aligned to `header`."""
    return [record.get(col, "") for col in header]


@dataclass
class Lead:
    lead_id: str
    created_at_iso: str = ""
    source: str = "discord"
    discord_user_id: str = ""
    name: str = ""
    phone: str = ""
    city: str = ""
    status: str = "initiated"

    @classmethod
    def from_record(cls, r: dict[str, Any]) -> "Lead":
        return cls(
            lead_id=str(r.get("lead_id", "")),
            created_at_iso=str(r.get("created_at_iso", "")),
            source=str(r.get("source", "discord")),
            discord_user_id=str(r.get("discord_user_id", "")),
            name=str(r.get("name", "")),
            phone=str(r.get("phone", "")),
            city=str(r.get("city", "")),
            status=str(r.get("status", "initiated")) or "initiated",
        )

    def to_record(self) -> dict[str, Any]:
        return {
            "lead_id": self.lead_id,
            "created_at_iso": self.created_at_iso,
            "source": self.source,
            "discord_user_id": self.discord_user_id,
            "name": self.name,
            "phone": self.phone,
            "city": self.city,
            "status": self.status,
        }


@dataclass
class Pet:
    lead_id: str
    pet_id: str
    pet_name: str = ""
    species: str = ""
    breed: str = ""
    weight_kg: float | None = None
    age_years: float | None = None
    coat_condition: str = ""
    notes: str = ""

    @classmethod
    def from_record(cls, r: dict[str, Any]) -> "Pet":
        return cls(
            lead_id=str(r.get("lead_id", "")),
            pet_id=str(r.get("pet_id", "")),
            pet_name=str(r.get("pet_name", "")),
            species=str(r.get("species", "")),
            breed=str(r.get("breed", "")),
            weight_kg=_f(r.get("weight_kg")),
            age_years=_f(r.get("age_years")),
            coat_condition=str(r.get("coat_condition", "")),
            notes=str(r.get("notes", "")),
        )

    def to_record(self) -> dict[str, Any]:
        return {
            "lead_id": self.lead_id,
            "pet_id": self.pet_id,
            "pet_name": self.pet_name,
            "species": self.species,
            "breed": self.breed,
            "weight_kg": "" if self.weight_kg is None else self.weight_kg,
            "age_years": "" if self.age_years is None else self.age_years,
            "coat_condition": self.coat_condition,
            "notes": self.notes,
        }


@dataclass
class Service:
    service_id: str
    title: str = ""
    description: str = ""
    base_price: float = 0.0
    duration_min: int = 60
    breed_modifier: dict[str, float] = field(default_factory=dict)
    weight_brackets: list[dict[str, Any]] = field(default_factory=list)
    upsells: list[str] = field(default_factory=list)

    @classmethod
    def from_record(cls, r: dict[str, Any]) -> "Service":
        return cls(
            service_id=str(r.get("service_id", "")),
            title=str(r.get("title", "")),
            description=str(r.get("description", "")),
            base_price=_f(r.get("base_price")) or 0.0,
            duration_min=int(_f(r.get("duration_min")) or 60),
            breed_modifier=_json(r.get("breed_modifier_json"), {}),
            weight_brackets=_json(r.get("weight_brackets_json"), []),
            upsells=_json(r.get("upsells_json"), []),
        )


@dataclass
class Appointment:
    appt_id: str
    lead_id: str
    service_id: str
    status: str = "booked"
    scheduled_at_iso: str = ""
    calendar_event_id: str = ""

    def to_record(self) -> dict[str, Any]:
        return {
            "appt_id": self.appt_id,
            "lead_id": self.lead_id,
            "service_id": self.service_id,
            "status": self.status,
            "scheduled_at_iso": self.scheduled_at_iso,
            "calendar_event_id": self.calendar_event_id,
        }

    @classmethod
    def from_record(cls, r: dict[str, Any]) -> "Appointment":
        return cls(
            appt_id=str(r.get("appt_id", "")),
            lead_id=str(r.get("lead_id", "")),
            service_id=str(r.get("service_id", "")),
            status=str(r.get("status", "")),
            scheduled_at_iso=str(r.get("scheduled_at_iso", "")),
            calendar_event_id=str(r.get("calendar_event_id", "")),
        )


@dataclass
class BrandConfig:
    brand_id: str = ""
    brand_name: str = ""
    welcome_copy: str = ""
    hours: str = ""
    location: str = ""
    timezone: str = ""
    upsells: list[dict[str, Any]] = field(default_factory=list)
    objection_snippets: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_record(cls, r: dict[str, Any]) -> "BrandConfig":
        return cls(
            brand_id=str(r.get("brand_id", "")),
            brand_name=str(r.get("brand_name", "")),
            welcome_copy=str(r.get("welcome_copy", "")),
            hours=str(r.get("hours", "")),
            location=str(r.get("location", "")),
            timezone=str(r.get("timezone", "")),
            upsells=_json(r.get("upsells_json"), []),
            objection_snippets=_json(r.get("objection_snippets_json"), {}),
        )
