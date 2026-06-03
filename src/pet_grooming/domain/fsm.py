"""The lead finite-state machine — the deterministic guardrail layer.

The conversation (Gemini) is non-deterministic; *this* is where determinism
lives. The MCP tools call into these helpers so business rules are enforced
server-side regardless of what the model says:

  - a lead can only become ``qualified`` once the required contact + pet fields
    are present;
  - a lead can only be ``booked`` from ``qualified``;
  - status never moves backwards.

Two views are intentionally separated:

  * ``LeadStatus`` — the small set of values actually persisted to ``Leads.status``
    (matches the Requirements acceptance criteria: initiated -> qualified -> booked).
  * ``FlowStep`` — the 7-step conversational flow ("FSM control") used for the
    system prompt and the architecture diagram. It is narrative, not persisted.
"""
from __future__ import annotations

from enum import Enum


class LeadStatus(str, Enum):
    INITIATED = "initiated"
    QUALIFIED = "qualified"
    BOOKED = "booked"
    # Recognised in legacy seed data; we never *transition* a lead here (a
    # stalled lead stays `qualified` per Requirements Case 5), but reads tolerate it.
    FOLLOW_UP = "follow_up"


class FlowStep(str, Enum):
    GREETING = "greeting"
    QUALIFYING = "qualifying"
    QUALIFIED = "qualified"
    PRESENTING = "presenting"
    SCHEDULING = "scheduling"
    BOOKING = "booking"
    BOOKED = "booked"


# Only forward moves are legal. Same-state is allowed for idempotent re-marks.
ALLOWED_TRANSITIONS: dict[LeadStatus, set[LeadStatus]] = {
    LeadStatus.INITIATED: {LeadStatus.QUALIFIED},
    LeadStatus.QUALIFIED: {LeadStatus.QUALIFIED, LeadStatus.BOOKED},
    LeadStatus.FOLLOW_UP: {LeadStatus.QUALIFIED, LeadStatus.BOOKED},
    LeadStatus.BOOKED: set(),
}

REQUIRED_CONTACT_FIELDS = ["name", "phone"]
# Per Requirements Case 2: breed, weight, age, coat must all be collected.
REQUIRED_PET_FIELDS = ["breed", "weight_kg", "age_years", "coat_condition"]


def _coerce(value) -> LeadStatus | None:
    if isinstance(value, LeadStatus):
        return value
    try:
        return LeadStatus(str(value).strip().lower())
    except ValueError:
        return None


def can_transition(current, target) -> bool:
    cur = _coerce(current) or LeadStatus.INITIATED
    tgt = _coerce(target)
    if tgt is None:
        return False
    return tgt in ALLOWED_TRANSITIONS.get(cur, set())


def missing_contact_fields(lead) -> list[str]:
    """Names of required contact fields still blank on a Lead model/record."""
    return [f for f in REQUIRED_CONTACT_FIELDS if not _present(lead, f)]


def missing_pet_fields(pet) -> list[str]:
    """Names of required pet fields still blank on a Pet model/record (or None)."""
    if pet is None:
        return list(REQUIRED_PET_FIELDS)
    return [f for f in REQUIRED_PET_FIELDS if not _present(pet, f)]


def qualification_gaps(lead, pet) -> list[str]:
    """Everything still missing before a lead may be marked qualified."""
    return missing_contact_fields(lead) + missing_pet_fields(pet)


def _present(obj, attr: str) -> bool:
    value = obj.get(attr) if isinstance(obj, dict) else getattr(obj, attr, None)
    if value is None:
        return False
    if isinstance(value, str):
        return value.strip() != ""
    return True
