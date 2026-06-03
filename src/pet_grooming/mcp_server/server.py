"""FastMCP server exposing the grooming tools.

Runs two ways with the same code:
  * standalone for a live demo:  ``mcp dev src/pet_grooming/mcp_server/server.py``
    (MCP Inspector) or via Claude Desktop;
  * as a stdio subprocess spawned by the Discord host (see ``agent/mcp_client.py``).

Backends are built lazily on first tool call so importing this module (for tests
or schema introspection) never requires credentials or network.

The docstrings below ARE the tool descriptions the LLM sees — keep them crisp.
"""
from __future__ import annotations

from datetime import datetime

from mcp.server.fastmcp import FastMCP

from ..config import Settings, load_settings
from ..services.calendar_service import CalendarService
from ..services.followup_service import IntentScheduler
from ..services.sheets_service import SheetsRepo
from .tools import GroomingTools

mcp = FastMCP("pet-grooming")
server = mcp  # alias for `mcp dev` auto-detection

_tools: GroomingTools | None = None


class LazyCalendarBackend:
    """Build CalendarService only when a calendar operation is actually used."""

    def __init__(self, settings: Settings):
        self._settings = settings
        self._calendar: CalendarService | None = None

    def _backend(self) -> CalendarService:
        if self._calendar is None:
            self._calendar = CalendarService(self._settings)
        return self._calendar

    def list_busy(self, date_iso: str, tz: str) -> list[tuple[datetime, datetime]]:
        return self._backend().list_busy(date_iso, tz)

    def create_event(
        self, summary: str, start_iso: str, end_iso: str, description: str, tz: str
    ) -> str:
        return self._backend().create_event(summary, start_iso, end_iso, description, tz)

    def delete_event(self, event_id: str) -> None:
        self._backend().delete_event(event_id)


def get_tools() -> GroomingTools:
    global _tools
    if _tools is None:
        settings = load_settings()
        _tools = GroomingTools(
            sheets=SheetsRepo(settings),
            calendar=LazyCalendarBackend(settings),
            scheduler=IntentScheduler(),
            settings=settings,
        )
    return _tools


# --- lead / qualification --------------------------------------------------
@mcp.tool()
def start_lead(discord_user_id: str, source: str = "discord") -> dict:
    """Create (or resume) the lead for a Discord user. Returns the lead state
    plus the brand's welcome copy. Call this first, once, at the start of a chat."""
    return get_tools().start_lead(discord_user_id, source)


@mcp.tool()
def get_lead(lead_id: str) -> dict:
    """Fetch a lead's current state, pet profile, missing fields, and appointments."""
    return get_tools().get_lead(lead_id)


@mcp.tool()
def get_lead_by_discord(discord_user_id: str) -> dict:
    """Look up the most recent lead for a Discord user id (to resume a chat)."""
    return get_tools().get_lead_by_discord(discord_user_id)


@mcp.tool()
def capture_contact(lead_id: str, name: str = "", phone: str = "", city: str = "") -> dict:
    """Save the customer's contact details onto the lead. Pass only the fields you
    have; returns what is still missing for qualification."""
    return get_tools().capture_contact(lead_id, name, phone, city)


@mcp.tool()
def capture_pet(
    lead_id: str,
    pet_name: str = "",
    species: str = "",
    breed: str = "",
    weight_kg: float | str = "",
    age_years: float | str = "",
    coat_condition: str = "",
    notes: str = "",
) -> dict:
    """Save/merge the pet profile for a lead. Required for qualification: breed,
    weight_kg, age_years, coat_condition. Returns remaining missing fields."""
    return get_tools().capture_pet(
        lead_id, pet_name, species, breed, weight_kg, age_years, coat_condition, notes
    )


@mcp.tool()
def mark_qualified(lead_id: str) -> dict:
    """Advance the lead to `qualified`. Succeeds only when required contact (name,
    phone) and pet (breed, weight, age, coat) fields are present; otherwise returns
    the missing list."""
    return get_tools().mark_qualified(lead_id)


# --- services / pricing ----------------------------------------------------
@mcp.tool()
def list_services() -> dict:
    """List the grooming services from the Services sheet (id, title, price, duration).
    Always quote from here — never invent prices."""
    return get_tools().list_services()


@mcp.tool()
def quote_service(service_id: str, breed: str = "", weight_kg: float | str = "") -> dict:
    """Price a service for a given breed/weight (base × breed × weight multipliers).
    If the service id is unknown, returns the closest service as a suggestion."""
    return get_tools().quote_service(service_id, breed, weight_kg)


@mcp.tool()
def recommend_service(breed: str = "", weight_kg: float | str = "", coat: str = "", hint: str = "") -> dict:
    """Recommend the best-matching service when the customer is vague, with a price.
    Use for 'service not found' / 'what do you suggest' situations."""
    return get_tools().recommend_service(breed, weight_kg, coat, hint)


# --- booking / calendar ----------------------------------------------------
@mcp.tool()
def get_available_slots(date_iso: str, service_id: str = "") -> dict:
    """Return bookable start times on a date (YYYY-MM-DD), filtered against Google
    Calendar free/busy and the service duration. Empty if the shop is closed."""
    return get_tools().get_available_slots(date_iso, service_id)


@mcp.tool()
def book_appointment(lead_id: str, service_id: str, start_iso: str) -> dict:
    """Book an appointment: creates the Google Calendar event, writes the
    Appointments row, and sets the lead to `booked`. Requires a qualified lead and a
    free slot; on conflict returns alternatives. Atomic with calendar rollback."""
    return get_tools().book_appointment(lead_id, service_id, start_iso)


# --- brand / objections / follow-up ---------------------------------------
@mcp.tool()
def get_brand_info(topic: str = "") -> dict:
    """Answer business questions (hours, location, timezone, welcome) from BrandConfig."""
    return get_tools().get_brand_info(topic)


@mcp.tool()
def get_objection_snippet(kind: str = "price") -> dict:
    """Get the brand's objection-handling snippet (e.g. kind='price') plus upsell
    options, for when a customer pushes back on price."""
    return get_tools().get_objection_snippet(kind)


@mcp.tool()
def schedule_followup(lead_id: str, delay_hours: int = 24) -> dict:
    """Schedule a follow-up reminder for a stalled, unbooked lead (default 24h). The
    lead stays `qualified`. Use when the customer says they'll think about it."""
    return get_tools().schedule_followup(lead_id, delay_hours)


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
