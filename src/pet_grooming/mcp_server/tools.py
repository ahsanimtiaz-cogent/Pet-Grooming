"""``GroomingTools`` — the business logic behind every MCP tool.

Each public method is one MCP "endpoint". They share three rules:

  1. **FSM guards** — transitions go through ``domain.fsm`` (can't qualify
     without required fields; can't book unless qualified; never move backwards).
  2. **Structured returns** — always a JSON-able dict with ``ok`` plus, on
     failure, a machine-readable ``reason`` and ``missing``/``alternatives`` so
     the agent can recover and "explain and suggest alternatives".
  3. **No transport coupling** — methods take plain args and touch only the
     injected backends, so the eval suite drives them directly with fakes.

``server.py`` exposes these over MCP; ``evals`` call them in-process.
"""
from __future__ import annotations

import re
from typing import Any

from ..config import Settings
from ..domain import fsm, pricing
from ..domain.models import Appointment
from ..ids import new_appt_id
from ..services.base import CalendarBackend, FollowupBackend, SheetsBackend
from ..timeutils import add_minutes, at, now, parse_iso, to_iso

_DAY_INDEX = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}


def _parse_hours(text: str) -> tuple[int | None, int | None, set[int] | None]:
    """Parse a BrandConfig.hours string like 'Mon-Sat 9:00-18:00'."""
    open_h = close_h = None
    days: set[int] | None = None
    tmatch = re.search(r"(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})", text or "")
    if tmatch:
        open_h, close_h = int(tmatch.group(1)), int(tmatch.group(3))
    dmatch = re.search(r"(mon|tue|wed|thu|fri|sat|sun)\s*-\s*(mon|tue|wed|thu|fri|sat|sun)",
                       (text or "").lower())
    if dmatch:
        lo, hi = _DAY_INDEX[dmatch.group(1)], _DAY_INDEX[dmatch.group(2)]
        days = set(range(lo, hi + 1)) if lo <= hi else None
    return open_h, close_h, days


class GroomingTools:
    def __init__(
        self,
        sheets: SheetsBackend,
        calendar: CalendarBackend,
        scheduler: FollowupBackend,
        settings: Settings,
    ):
        self.sheets = sheets
        self.calendar = calendar
        self.scheduler = scheduler
        self.settings = settings

    # --- shared helpers ----------------------------------------------------
    def _timezone(self) -> str:
        brand = self.sheets.get_brand_config()
        return brand.timezone or self.settings.default_timezone

    def _hours(self) -> tuple[int, int, set[int] | None]:
        brand = self.sheets.get_brand_config()
        o, c, days = _parse_hours(brand.hours)
        return (
            o if o is not None else self.settings.business_open_hour,
            c if c is not None else self.settings.business_close_hour,
            days,
        )

    def _lead_state(self, lead) -> dict[str, Any]:
        pet = self.sheets.get_pet(lead.lead_id)
        return {
            "lead_id": lead.lead_id,
            "status": lead.status,
            "name": lead.name,
            "phone": lead.phone,
            "city": lead.city,
            "pet": (pet.__dict__ if pet else None),
            "missing_contact": fsm.missing_contact_fields(lead),
            "missing_pet": fsm.missing_pet_fields(pet),
        }

    # --- lead / qualification ---------------------------------------------
    def start_lead(self, discord_user_id: str, source: str = "discord") -> dict[str, Any]:
        existing = self.sheets.get_lead_by_discord(discord_user_id)
        if existing and existing.status != fsm.LeadStatus.BOOKED.value:
            lead = existing
            is_new = False
        else:
            lead = self.sheets.create_lead(discord_user_id, source=source)
            is_new = True
        brand = self.sheets.get_brand_config()
        return {
            "ok": True,
            "new_lead": is_new,
            "lead": self._lead_state(lead),
            "brand": {"brand_name": brand.brand_name, "welcome_copy": brand.welcome_copy},
        }

    def get_lead(self, lead_id: str) -> dict[str, Any]:
        lead = self.sheets.get_lead(lead_id)
        if not lead:
            return {"ok": False, "reason": "lead_not_found", "lead_id": lead_id}
        appts = [a.to_record() for a in self.sheets.list_appointments_for_lead(lead_id)]
        return {"ok": True, "lead": self._lead_state(lead), "appointments": appts}

    def get_lead_by_discord(self, discord_user_id: str) -> dict[str, Any]:
        lead = self.sheets.get_lead_by_discord(discord_user_id)
        if not lead:
            return {"ok": False, "reason": "lead_not_found", "discord_user_id": discord_user_id}
        return {"ok": True, "lead": self._lead_state(lead)}

    def capture_contact(
        self, lead_id: str, name: str = "", phone: str = "", city: str = ""
    ) -> dict[str, Any]:
        if not self.sheets.get_lead(lead_id):
            return {"ok": False, "reason": "lead_not_found", "lead_id": lead_id}
        lead = self.sheets.update_lead(lead_id, name=name, phone=phone, city=city)
        return {"ok": True, "lead": self._lead_state(lead)}

    def capture_pet(
        self,
        lead_id: str,
        pet_name: str = "",
        species: str = "",
        breed: str = "",
        weight_kg: float | str = "",
        age_years: float | str = "",
        coat_condition: str = "",
        notes: str = "",
    ) -> dict[str, Any]:
        if not self.sheets.get_lead(lead_id):
            return {"ok": False, "reason": "lead_not_found", "lead_id": lead_id}
        self.sheets.upsert_pet(
            lead_id,
            pet_name=pet_name,
            species=species,
            breed=breed,
            weight_kg=weight_kg,
            age_years=age_years,
            coat_condition=coat_condition,
            notes=notes,
        )
        lead = self.sheets.get_lead(lead_id)
        return {"ok": True, "lead": self._lead_state(lead)}

    def mark_qualified(self, lead_id: str) -> dict[str, Any]:
        lead = self.sheets.get_lead(lead_id)
        if not lead:
            return {"ok": False, "reason": "lead_not_found", "lead_id": lead_id}
        if lead.status == fsm.LeadStatus.BOOKED.value:
            return {"ok": False, "reason": "already_booked", "lead": self._lead_state(lead)}
        pet = self.sheets.get_pet(lead_id)
        gaps = fsm.qualification_gaps(lead, pet)
        if gaps:
            return {"ok": False, "reason": "missing_fields", "missing": gaps,
                    "lead": self._lead_state(lead)}
        if lead.status != fsm.LeadStatus.QUALIFIED.value:
            lead = self.sheets.set_lead_status(lead_id, fsm.LeadStatus.QUALIFIED.value)
        return {"ok": True, "lead": self._lead_state(lead)}

    # --- services / pricing ------------------------------------------------
    def list_services(self) -> dict[str, Any]:
        services = self.sheets.list_services()
        return {
            "ok": True,
            "services": [
                {
                    "service_id": s.service_id,
                    "title": s.title,
                    "description": s.description,
                    "base_price": s.base_price,
                    "duration_min": s.duration_min,
                }
                for s in services
            ],
        }

    def quote_service(
        self, service_id: str, breed: str = "", weight_kg: float | str = ""
    ) -> dict[str, Any]:
        weight = _to_float(weight_kg)
        svc = self.sheets.get_service(service_id)
        if not svc:
            # Case 3: not found -> suggest the closest service instead of failing hard.
            fallback = pricing.closest_service(self.sheets.list_services(), service_id)
            if not fallback:
                return {"ok": False, "reason": "no_services_available"}
            return {
                "ok": False,
                "reason": "service_not_found",
                "requested": service_id,
                "suggestion": pricing.quote(fallback, breed or None, weight),
            }
        return {"ok": True, "quote": pricing.quote(svc, breed or None, weight)}

    def recommend_service(
        self, breed: str = "", weight_kg: float | str = "", coat: str = "", hint: str = ""
    ) -> dict[str, Any]:
        services = self.sheets.list_services()
        svc = pricing.closest_service(services, hint or breed or coat)
        if not svc:
            return {"ok": False, "reason": "no_services_available"}
        weight = _to_float(weight_kg)
        return {
            "ok": True,
            "recommended": pricing.quote(svc, breed or None, weight),
            "reason": "closest_match" if (hint or breed or coat) else "default_starter",
        }

    # --- booking / calendar ------------------------------------------------
    def get_available_slots(self, date_iso: str, service_id: str = "") -> dict[str, Any]:
        tz_name = self._timezone()
        open_h, close_h, days = self._hours()
        duration = self.settings.default_slot_minutes
        if service_id:
            svc = self.sheets.get_service(service_id)
            if svc:
                duration = svc.duration_min

        day = parse_iso(date_iso) or at(date_iso, 0, 0, tz_name)
        if days is not None and day.weekday() not in days:
            return {"ok": True, "date": date_iso[:10], "timezone": tz_name, "slots": [],
                    "message": "We're closed that day. Please pick another date."}

        try:
            busy = self.calendar.list_busy(date_iso, tz_name)
        except Exception as exc:  # noqa: BLE001 - return a tool-readable setup error
            return _calendar_error(exc)
        current = at(date_iso, open_h, 0, tz_name)
        end_of_day = at(date_iso, close_h, 0, tz_name)
        right_now = now(tz_name)

        slots: list[dict[str, str]] = []
        while add_minutes(current, duration) <= end_of_day:
            slot_end = add_minutes(current, duration)
            if current <= right_now:
                current = slot_end
                continue
            overlaps = any(b_start < slot_end and current < b_end for b_start, b_end in busy)
            if not overlaps:
                slots.append({"start_iso": to_iso(current), "label": current.strftime("%a %d %b %H:%M")})
            current = slot_end

        return {
            "ok": True,
            "date": date_iso[:10],
            "timezone": tz_name,
            "duration_min": duration,
            "slots": slots,
        }

    def book_appointment(
        self, lead_id: str, service_id: str, start_iso: str
    ) -> dict[str, Any]:
        lead = self.sheets.get_lead(lead_id)
        if not lead:
            return {"ok": False, "reason": "lead_not_found", "lead_id": lead_id}
        if lead.status == fsm.LeadStatus.BOOKED.value:
            return {"ok": False, "reason": "already_booked", "lead": self._lead_state(lead)}
        if not fsm.can_transition(lead.status, fsm.LeadStatus.BOOKED):
            pet = self.sheets.get_pet(lead_id)
            return {
                "ok": False,
                "reason": "not_qualified",
                "missing": fsm.qualification_gaps(lead, pet),
                "lead": self._lead_state(lead),
            }
        svc = self.sheets.get_service(service_id)
        if not svc:
            return {"ok": False, "reason": "service_not_found", "requested": service_id}

        start_dt = parse_iso(start_iso)
        if not start_dt:
            return {"ok": False, "reason": "bad_datetime", "value": start_iso}
        tz_name = self._timezone()
        end_dt = add_minutes(start_dt, svc.duration_min)

        # Re-check the slot against the calendar before committing.
        try:
            busy = self.calendar.list_busy(start_iso, tz_name)
        except Exception as exc:  # noqa: BLE001 - return a tool-readable setup error
            return _calendar_error(exc)
        if any(b_start < end_dt and start_dt < b_end for b_start, b_end in busy):
            return {
                "ok": False,
                "reason": "slot_conflict",
                "alternatives": self.get_available_slots(start_iso, service_id).get("slots", []),
            }

        # 1) Calendar event first so we have an id to roll back if the sheet fails.
        brand = self.sheets.get_brand_config()
        summary = f"{svc.title} — {lead.name or 'Customer'}"
        pet = self.sheets.get_pet(lead_id)
        description = (
            f"Lead {lead_id}\nService {svc.service_id} ({svc.title})\n"
            f"Pet: {pet.pet_name if pet else '-'} ({pet.breed if pet else '-'})\n"
            f"Booked via {brand.brand_name or 'grooming bot'}."
        )
        try:
            event_id = self.calendar.create_event(
                summary, to_iso(start_dt), to_iso(end_dt), description, tz_name
            )
        except Exception as exc:  # noqa: BLE001 - surface a clean, actionable error
            return _calendar_error(exc)

        # 2) Appointments row. On failure, roll the calendar event back.
        appt = Appointment(
            appt_id=new_appt_id(),
            lead_id=lead_id,
            service_id=service_id,
            status="booked",
            scheduled_at_iso=to_iso(start_dt),
            calendar_event_id=event_id,
        )
        try:
            self.sheets.add_appointment(appt)
        except Exception as exc:  # noqa: BLE001 - we re-raise context via reason
            self.calendar.delete_event(event_id)
            return {"ok": False, "reason": "sheet_write_failed", "detail": str(exc)}

        # 3) Advance the lead FSM to booked.
        self.sheets.set_lead_status(lead_id, fsm.LeadStatus.BOOKED.value)

        return {
            "ok": True,
            "appointment": appt.to_record(),
            "calendar_event_id": event_id,
            "quote": pricing.quote(svc, pet.breed if pet else None, pet.weight_kg if pet else None),
            "when": to_iso(start_dt),
        }

    # --- brand / objections / follow-up -----------------------------------
    def get_brand_info(self, topic: str = "") -> dict[str, Any]:
        b = self.sheets.get_brand_config()
        info = {
            "brand_name": b.brand_name,
            "hours": b.hours,
            "location": b.location,
            "timezone": b.timezone,
            "welcome_copy": b.welcome_copy,
        }
        if topic:
            t = topic.lower()
            picked = {k: v for k, v in info.items() if t in k.lower()}
            if picked:
                return {"ok": True, "topic": topic, **picked}
        return {"ok": True, **info}

    def get_objection_snippet(self, kind: str = "price") -> dict[str, Any]:
        b = self.sheets.get_brand_config()
        snippets = b.objection_snippets or {}
        snippet = snippets.get(kind) or (next(iter(snippets.values()), "") if snippets else "")
        return {
            "ok": True,
            "kind": kind,
            "snippet": snippet,
            "available_kinds": list(snippets.keys()),
            "upsells": b.upsells,
        }

    def schedule_followup(self, lead_id: str, delay_hours: int | None = None) -> dict[str, Any]:
        lead = self.sheets.get_lead(lead_id)
        if not lead:
            return {"ok": False, "reason": "lead_not_found", "lead_id": lead_id}
        if lead.status == fsm.LeadStatus.BOOKED.value:
            return {"ok": False, "reason": "already_booked"}
        hours = delay_hours if delay_hours is not None else self.settings.followup_delay_hours
        tz_name = self._timezone()
        run_at = add_minutes(now(tz_name), int(hours) * 60)
        note = (
            f"Following up with {lead.name or 'the customer'} about grooming for "
            f"{(self.sheets.get_pet(lead_id).pet_name if self.sheets.get_pet(lead_id) else 'their pet')}."
        )
        job_id = self.scheduler.add(lead_id, to_iso(run_at), note)
        # Per Requirements Case 5 the lead stays `qualified`; we do not change status.
        return {
            "ok": True,
            "job_id": job_id,
            "lead_id": lead_id,
            "discord_user_id": lead.discord_user_id,
            "scheduled_at_iso": to_iso(run_at),
            "delay_hours": hours,
            "lead_status": lead.status,
            "note": note,
        }


def _to_float(value) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _calendar_error(exc: Exception) -> dict[str, Any]:
    return {
        "ok": False,
        "reason": "calendar_error",
        "detail": str(exc),
        "hint": (
            "Google Calendar OAuth may not be authorized, or the configured "
            "GOOGLE_CALENDAR_CREDENTIALS_FILE/GOOGLE_CALENDAR_TOKEN_FILE may be invalid. "
            "Run scripts/setup_calendar.py and authorize the Google account that should "
            "receive booking events."
        ),
    }
