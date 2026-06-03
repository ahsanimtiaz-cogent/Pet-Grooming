"""The five required test cases, automated with DeepEval.

Each case has two layers:

  * **Deterministic** (always runs, offline): drive the MCP tools directly with
    fakes and assert the FSM/state/quote/scheduling outcome. The tool-call trace is
    graded with DeepEval's ``ToolCorrectnessMetric`` — a real DeepEval metric that
    needs no LLM, so it runs in CI with no key.
  * **LLM quality** (gated by ``RUN_LLM_EVALS=1``): run the real Gemini agent over
    the fakes and grade the conversation with DeepEval ``GEval`` (Gemini judge) plus
    ToolCorrectness on the live trace.

Run all:        ./.venv/bin/python -m pytest evals -v
With LLM layer: RUN_LLM_EVALS=1 ./.venv/bin/python -m pytest evals -v
"""
from __future__ import annotations

import pytest

from .agent_runner import run_conversation, transcript_text
from .metrics import geval, tool_case, tool_correctness

FUTURE_DATE = "2026-06-10"  # a Wednesday, within Mon-Sat hours, after "today"


def _assert_expected_tools(called: list[str], expected: list[str], note: str = "") -> None:
    """Grade a tool-call trace with DeepEval's ToolCorrectnessMetric (no LLM)."""
    tc = tool_case("scenario", note or "ok", called=called, expected=expected)
    metric = tool_correctness()
    metric.measure(tc)
    assert metric.is_successful(), f"tool trace {called} missing {expected}: {metric.score}"


# ===========================================================================
# Case 1 — Standard Booking
# ===========================================================================
def test_case1_standard_booking(tools):
    called: list[str] = []

    r = tools.start_lead("dc-case1"); called.append("start_lead")
    lead_id = r["lead"]["lead_id"]
    assert r["lead"]["status"] == "initiated"

    tools.capture_contact(lead_id, name="Bella Owner", phone="+15551234567"); called.append("capture_contact")
    tools.capture_pet(lead_id, pet_name="Bella", species="dog", breed="Poodle",
                      weight_kg=12, age_years=3, coat_condition="curly"); called.append("capture_pet")

    q = tools.mark_qualified(lead_id); called.append("mark_qualified")
    assert q["ok"] and q["lead"]["status"] == "qualified"

    services = tools.list_services()["services"]; called.append("list_services")
    assert any(s["service_id"] == "SVC001" for s in services)

    quote = tools.quote_service("SVC001", breed="Poodle", weight_kg=12); called.append("quote_service")
    expected_total = round(50 * 1.15 * 1.2, 2)  # base × breed(Poodle) × weight(10-24.9)
    assert quote["quote"]["total"] == expected_total

    slots = tools.get_available_slots(FUTURE_DATE, "SVC001"); called.append("get_available_slots")
    assert slots["slots"], "expected open slots on an empty calendar"
    start = slots["slots"][0]["start_iso"]

    book = tools.book_appointment(lead_id, "SVC001", start); called.append("book_appointment")
    assert book["ok"]
    assert book["appointment"]["status"] == "booked"
    assert book["calendar_event_id"]
    # Booking is valid only if BOTH the sheet and the calendar reflect it.
    assert tools.sheets.get_lead(lead_id).status == "booked"
    assert len(tools.sheets.list_appointments_for_lead(lead_id)) == 1
    assert book["calendar_event_id"] in tools.calendar.events
    # Quote shown == Services sheet computation.
    assert book["quote"]["total"] == expected_total

    _assert_expected_tools(
        called,
        expected=["start_lead", "capture_pet", "mark_qualified", "book_appointment"],
    )


# ===========================================================================
# Case 2 — Missing Info
# ===========================================================================
def test_case2_missing_info(tools):
    r = tools.start_lead("dc-case2")
    lead_id = r["lead"]["lead_id"]

    tools.capture_pet(lead_id, breed="Labrador")  # only breed
    q = tools.mark_qualified(lead_id)
    assert not q["ok"] and q["reason"] == "missing_fields"
    assert {"weight_kg", "age_years", "coat_condition"}.issubset(set(q["missing"]))
    assert "name" in q["missing"] and "phone" in q["missing"]

    # Booking must be blocked while unqualified.
    blocked = tools.book_appointment(lead_id, "SVC001", f"{FUTURE_DATE}T10:00:00+05:00")
    assert not blocked["ok"] and blocked["reason"] == "not_qualified"

    # Provide the rest -> now qualifies.
    tools.capture_contact(lead_id, name="Sam", phone="+15550000000")
    tools.capture_pet(lead_id, weight_kg=20, age_years=4, coat_condition="heavy_shed")
    assert tools.mark_qualified(lead_id)["ok"]


# ===========================================================================
# Case 3 — Service Not Found
# ===========================================================================
def test_case3_service_not_found(tools):
    res = tools.quote_service("SVC999", breed="Beagle", weight_kg=15)
    assert not res["ok"] and res["reason"] == "service_not_found"
    assert res["suggestion"]["service_id"] in {"SVC001", "SVC002", "SVC003"}

    rec = tools.recommend_service(breed="Some Rare Breed", weight_kg=15, hint="quick tidy")
    assert rec["ok"] and rec["recommended"]["service_id"]


# ===========================================================================
# Case 4 — Customer Objection
# ===========================================================================
def test_case4_objection(tools):
    snip = tools.get_objection_snippet("price")
    assert snip["ok"] and snip["snippet"], "expected a price objection snippet"
    assert "price" in snip["available_kinds"]
    assert isinstance(snip["upsells"], list) and snip["upsells"]


# ===========================================================================
# Case 5 — No Booking Yet (follow-up)
# ===========================================================================
def test_case5_followup(tools):
    r = tools.start_lead("dc-case5")
    lead_id = r["lead"]["lead_id"]
    tools.capture_contact(lead_id, name="Pat", phone="+15551112222")
    tools.capture_pet(lead_id, breed="Pug", weight_kg=8, age_years=2, coat_condition="short")
    assert tools.mark_qualified(lead_id)["ok"]

    f = tools.schedule_followup(lead_id, delay_hours=24)
    assert f["ok"]
    # Requirements Case 5: lead stays `qualified`, a follow-up is registered (24-48h).
    assert f["lead_status"] == "qualified"
    assert tools.sheets.get_lead(lead_id).status == "qualified"
    assert tools.scheduler.pending and tools.scheduler.pending[0]["lead_id"] == lead_id


# ===========================================================================
# Bonus — conflict handling / atomic rollback (Functional Requirements)
# ===========================================================================
def test_slot_conflict_suggests_alternatives(tools):
    r = tools.start_lead("dc-conflict")
    lead_id = r["lead"]["lead_id"]
    tools.capture_contact(lead_id, name="Lee", phone="+1555")
    tools.capture_pet(lead_id, breed="Mixed", weight_kg=15, age_years=3, coat_condition="mild_shed")
    tools.mark_qualified(lead_id)

    slots = tools.get_available_slots(FUTURE_DATE, "SVC002")["slots"]
    start = slots[0]["start_iso"]
    # Block exactly that slot on the calendar.
    end = slots[1]["start_iso"] if len(slots) > 1 else start
    tools.calendar.add_busy(start, end)

    res = tools.book_appointment(lead_id, "SVC002", start)
    assert not res["ok"] and res["reason"] == "slot_conflict"
    assert "alternatives" in res


def test_calendar_rollback_on_sheet_failure(tools):
    r = tools.start_lead("dc-rollback")
    lead_id = r["lead"]["lead_id"]
    tools.capture_contact(lead_id, name="Mo", phone="+1555")
    tools.capture_pet(lead_id, breed="Husky", weight_kg=22, age_years=5, coat_condition="heavy_shed")
    tools.mark_qualified(lead_id)
    start = tools.get_available_slots(FUTURE_DATE, "SVC001")["slots"][0]["start_iso"]

    def boom(_appt):
        raise RuntimeError("sheet down")

    tools.sheets.add_appointment = boom  # force the sheet write to fail
    before = set(tools.calendar.events)
    res = tools.book_appointment(lead_id, "SVC001", start)
    assert not res["ok"] and res["reason"] == "sheet_write_failed"
    # The calendar event must have been rolled back (no orphan event, lead not booked).
    assert set(tools.calendar.events) == before
    assert tools.sheets.get_lead(lead_id).status != "booked"


# ===========================================================================
# LLM-quality layer (DeepEval GEval + live ToolCorrectness) — gated
# ===========================================================================
@pytest.mark.asyncio
async def test_case1_agent_books_end_to_end(agent_env):
    env = agent_env.new("dc-llm-1")
    messages = [
        "Hi, I need grooming for my dog Bella.",
        "She's a Poodle, ~12kg, 3 years old, curly coat. I'm Bella's owner, phone +15551234567.",
        "What are my options and the price?",
        f"Let's book the Full Groom on {FUTURE_DATE}.",
        "The first available time is perfect.",
    ]
    transcript = await run_conversation(env.agent, env.session, messages)
    text = transcript_text(transcript)

    # Lead reached booked, appointment + calendar event exist.
    lead = next(iter(env.sheets.leads.values()))
    assert lead.status == "booked", text
    assert env.sheets.list_appointments_for_lead(lead.lead_id)
    assert env.cal.events

    _assert_expected_tools(
        env.direct.tool_names,
        expected=["start_lead", "capture_pet", "mark_qualified", "book_appointment"],
    )
    metric = geval(
        agent_env.judge,
        "Booking quality",
        "The assistant should collect the pet's details, present a concrete price, and "
        "confirm a booked appointment with a specific date and time. Penalise invented "
        "prices or a failure to confirm the booking.",
    )
    from deepeval.test_case import LLMTestCase

    metric.measure(LLMTestCase(input=messages[0], actual_output=text))
    assert metric.is_successful(), metric.reason


@pytest.mark.asyncio
async def test_case4_agent_handles_objection(agent_env):
    env = agent_env.new("dc-llm-4")
    messages = [
        "Hi! My dog is a Husky, 22kg, 4 years, heavy shedding. I'm Joe, +15553334444.",
        "How much for a full groom?",
        "Whoa, that's too expensive.",
    ]
    transcript = await run_conversation(env.agent, env.session, messages)
    text = transcript_text(transcript)

    assert "get_objection_snippet" in env.direct.tool_names, text
    metric = geval(
        agent_env.judge,
        "Objection handling",
        "When the customer says it's too expensive, the assistant should respond with a "
        "value explanation or an add-on/alternative (not just silence or an immediate discount).",
    )
    from deepeval.test_case import LLMTestCase

    metric.measure(LLMTestCase(input="That's too expensive.", actual_output=text))
    assert metric.is_successful(), metric.reason


@pytest.mark.asyncio
async def test_case5_agent_schedules_followup(agent_env):
    env = agent_env.new("dc-llm-5")
    messages = [
        "Hi, I'm Pat (+15555556666). My pug Coco is 8kg, 2 years, short coat.",
        "What would a bath and brush cost?",
        "Hmm, I'll think about it.",
    ]
    await run_conversation(env.agent, env.session, messages)

    assert "schedule_followup" in env.direct.tool_names
    assert env.sched.pending, "expected a follow-up to be registered"
    lead = next(iter(env.sheets.leads.values()))
    assert lead.status == "qualified"
