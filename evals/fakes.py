"""In-memory fakes implementing the service backends, so the tools and agent run
with zero network. Seed data mirrors the real sheet's shapes (multiplicative
pricing JSON, brand objection snippets), so quotes computed here exercise the
same parsing/pricing path as production.
"""
from __future__ import annotations

from datetime import datetime

from pet_grooming.domain.models import (
    Appointment,
    BrandConfig,
    Lead,
    Pet,
    Service,
)
from pet_grooming.ids import new_appt_id, new_lead_id, new_pet_id
from pet_grooming.timeutils import date_only, parse_iso

# --- seed records (same column shapes as the live sheet) -------------------
_SERVICE_RECORDS = [
    {
        "service_id": "SVC001",
        "title": "Full Groom",
        "description": "Bath, brush, haircut, nails, ears.",
        "base_price": 50,
        "duration_min": 90,
        "breed_modifier_json": '{"Poodle": 1.15, "Husky": 1.2, "Shih Tzu": 1.1}',
        "weight_brackets_json": '[{"min": 0, "max": 9.9, "mult": 1.0}, {"min": 10, "max": 24.9, "mult": 1.2}, {"min": 25, "max": 100, "mult": 1.4}]',
        "upsells_json": '["UPS001", "UPS002", "UPS003"]',
    },
    {
        "service_id": "SVC002",
        "title": "Bath & Brush",
        "description": "Shampoo, blow-dry, brush out.",
        "base_price": 30,
        "duration_min": 60,
        "breed_modifier_json": '{"Husky": 1.25, "German Shepherd": 1.15}',
        "weight_brackets_json": '[{"min": 0, "max": 9.9, "mult": 1.0}, {"min": 10, "max": 24.9, "mult": 1.15}, {"min": 25, "max": 100, "mult": 1.3}]',
        "upsells_json": '["UPS001", "UPS003"]',
    },
    {
        "service_id": "SVC003",
        "title": "Nail Trim & Tidy",
        "description": "Quick nails, paw tidy, ear clean.",
        "base_price": 18,
        "duration_min": 30,
        "breed_modifier_json": "{}",
        "weight_brackets_json": '[{"min": 0, "max": 100, "mult": 1.0}]',
        "upsells_json": '["UPS003"]',
    },
]

_BRAND_RECORD = {
    "brand_id": "1234567890",
    "brand_name": "Paws & Relax",
    "welcome_copy": "Hey there! I can help you with quotes and bookings for dog grooming.",
    "hours": "Mon-Sat 9:00-18:00",
    "location": "DHA Phase 6, Karachi",
    "timezone": "Asia/Karachi",
    "upsells_json": '[{"id": "UPS001", "title": "Teeth Brushing", "price": 7}, {"id": "UPS002", "title": "De-shedding", "price": 12}, {"id": "UPS003", "title": "Nail Trim", "price": 5}]',
    "objection_snippets_json": '{"price": "We keep pricing transparent and match it to coat and weight, so you only pay for what your dog needs. Many clients add the de-shed and find it saves a return visit.", "time": "Appointments usually run 60-90 minutes; we can also do a quick tidy if you are short on time."}',
}


class FakeSheets:
    """Implements services.base.SheetsBackend in memory."""

    def __init__(self) -> None:
        self.leads: dict[str, Lead] = {}
        self.pets: dict[str, Pet] = {}  # one active pet per lead_id
        self.appointments: list[Appointment] = []

    # brand / catalog
    def get_brand_config(self) -> BrandConfig:
        return BrandConfig.from_record(_BRAND_RECORD)

    def list_services(self) -> list[Service]:
        return [Service.from_record(r) for r in _SERVICE_RECORDS]

    def get_service(self, service_id: str) -> Service | None:
        for s in self.list_services():
            if s.service_id == service_id:
                return s
        return None

    # leads
    def create_lead(self, discord_user_id: str, source: str = "discord") -> Lead:
        lead = Lead(
            lead_id=new_lead_id(),
            created_at_iso="2026-06-03T10:00:00+05:00",
            source=source,
            discord_user_id=str(discord_user_id),
            status="initiated",
        )
        self.leads[lead.lead_id] = lead
        return lead

    def get_lead(self, lead_id: str) -> Lead | None:
        return self.leads.get(lead_id)

    def get_lead_by_discord(self, discord_user_id: str) -> Lead | None:
        match = None
        for lead in self.leads.values():
            if lead.discord_user_id == str(discord_user_id):
                match = lead
        return match

    def update_lead(self, lead_id: str, **fields) -> Lead:
        lead = self.leads[lead_id]
        for k, v in fields.items():
            if hasattr(lead, k) and v not in (None, ""):
                setattr(lead, k, v)
        return lead

    def set_lead_status(self, lead_id: str, status: str) -> Lead:
        self.leads[lead_id].status = status
        return self.leads[lead_id]

    # pets
    def get_pet(self, lead_id: str) -> Pet | None:
        return self.pets.get(lead_id)

    def upsert_pet(self, lead_id: str, **fields) -> Pet:
        pet = self.pets.get(lead_id) or Pet(lead_id=str(lead_id), pet_id=new_pet_id())
        for k, v in fields.items():
            if hasattr(pet, k) and v not in (None, ""):
                if k in ("weight_kg", "age_years"):
                    try:
                        v = float(v)
                    except (TypeError, ValueError):
                        continue
                setattr(pet, k, v)
        self.pets[lead_id] = pet
        return pet

    # appointments
    def list_appointments_for_lead(self, lead_id: str) -> list[Appointment]:
        return [a for a in self.appointments if a.lead_id == lead_id]

    def list_appointments_on(self, date_iso: str) -> list[Appointment]:
        day = date_only(date_iso)
        return [a for a in self.appointments if date_only(a.scheduled_at_iso) == day]

    def add_appointment(self, appt: Appointment) -> Appointment:
        self.appointments.append(appt)
        return appt

    def delete_appointment(self, appt_id: str) -> None:
        self.appointments = [a for a in self.appointments if a.appt_id != appt_id]


class FakeCalendar:
    """Implements services.base.CalendarBackend in memory. Empty busy list = all
    slots free; ``add_busy`` lets a test force a conflict."""

    def __init__(self) -> None:
        self.busy: list[tuple[datetime, datetime]] = []
        self.events: dict[str, dict] = {}

    def add_busy(self, start_iso: str, end_iso: str) -> None:
        s, e = parse_iso(start_iso), parse_iso(end_iso)
        if s and e:
            self.busy.append((s, e))

    def list_busy(self, date_iso: str, tz: str) -> list[tuple[datetime, datetime]]:
        day = date_only(date_iso)
        return [(s, e) for (s, e) in self.busy if date_only(s.isoformat()) == day]

    def create_event(self, summary, start_iso, end_iso, description, tz) -> str:
        eid = "EVT" + new_appt_id()[4:]
        self.events[eid] = {
            "summary": summary,
            "start": start_iso,
            "end": end_iso,
            "description": description,
        }
        return eid

    def delete_event(self, event_id: str) -> None:
        self.events.pop(event_id, None)
