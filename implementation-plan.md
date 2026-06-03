# Pet Grooming Booking Chatbot — MCP Implementation Plan

## Context

This is a **greenfield** repo (`/Users/cogent/Ai Training/Pet-Grooming`): only `README.md` is
tracked. `ERD.md` and `Requirements.md` describe the *target* schema and spec; the files they
reference (`services/sheets_service.py`, `02_ARCHITECTURE.md`, `evals/fakes.py`) do **not** exist
yet — they describe what to build.

**Goal:** a Discord chatbot for a pet‑grooming business where **Gemini** drives the conversation
(non‑deterministic natural‑language understanding) and an **MCP server** exposes deterministic
tools for lead capture, services/quoting, calendar availability, and booking. The lead finite‑state
machine (`initiated → qualified → booked`) is **enforced server‑side in the MCP tools**, not in the
prompt. Google Sheets is the datastore (5 worksheets per `ERD.md`); Google Calendar mirrors
bookings. Built primarily as an **AI‑interview presentation piece**, so architecture clarity, the
MCP story, and passing evals matter as much as the running bot.

**The interview narrative (the reason for the design):** MCP is the *deterministic boundary*. The
LLM handles fuzzy human chat; the MCP tools encode business rules and FSM guardrails (e.g. you
cannot `book_appointment` for a lead that isn't `qualified`; prices come only from the Services
sheet). Non‑determinism lives in language; determinism lives in tools.

### Decisions locked in (from clarifying Q&A)
- **Scope: MCP version only** — exercise #3. Prompt‑based / LangGraph / A2A are **out of scope**.
- **Sheet: already seeded** to the ERD schema. First build step verifies headers (read‑only) rather
  than creating them.
- **Calendar: compulsory.** Every booking is mirrored to Google Calendar and availability always
  comes from Calendar free/busy. `GOOGLE_CALENDAR_ID` is currently empty, so a one‑time
  `scripts/setup_calendar.py` creates a **service‑account‑owned** secondary calendar (creds already
  in `google-key.json` — no human sharing needed), optionally shares it with a human email for the
  demo, and writes the new ID back into `.env`. A booking counts only if **both** the Calendar event
  and the Appointments row succeed (atomic, with rollback).
- **Standalone MCP demo: yes** — the same server runs over stdio for MCP Inspector / Claude Desktop
  so each tool can be demoed live.
- **`.env` correction:** `GOOGLE_SERVICE_ACCOUNT_FILE` → local
  `/Users/cogent/Ai Training/Pet-Grooming/google-key.json` (per user).

### Environment (verified)
Python 3.11.13 (pyenv), pip 24.0, no `uv`, Node v26. Service account
`capstone@shaped-terrain-496406-i4.iam.gserviceaccount.com`. **None** of the needed packages are
installed yet (`mcp`, `google-genai`, `discord.py`, `gspread`, `google-auth`,
`google-api-python-client`, `python-dotenv`, `APScheduler`, `pytest`).

### ⚠️ Secret hygiene (do first)
`.env` exposes a live `DISCORD_TOKEN` and `GEMINI_API_KEY` in plaintext (also surfaced in the IDE
selection / chat). Plan adds a `.gitignore` for `.env` + `*google-key*.json`, and **recommends
rotating the Discord token and Gemini key** since they've been shared. No secrets get committed.

---

## Architecture

```
Discord user ─► discord.py bot (host) ─► GeminiAgent (tool loop)
                                              │  lists tools, converts MCP JSON-Schema
                                              ▼  ↔ Gemini function-calling
                                         MCP ClientSession (stdio)
                                              ▼
                                       FastMCP server (separate process)
                                              ▼  thin tool wrappers + FSM guards
                          SheetsRepo (gspread) ── CalendarService (Google Calendar API)
                                              ▼
                          Google Sheets (Leads/Pets/Services/Appointments/BrandConfig)
```

Same `server.py` is launched two ways: (a) as a subprocess by the bot over stdio, and (b)
standalone via MCP Inspector / Claude Desktop for the live demo.

### Proposed layout
```
Pet-Grooming/
  .env  google-key.json  .gitignore  requirements.txt  README.md  (expand)
  docs/ARCHITECTURE.md                 # diagrams: MCP host/server, 7-state FSM, booking sequence
  scripts/
    verify_sheets.py                   # READ-ONLY: print live worksheet headers vs ERD
    setup_calendar.py                  # provision a service-account-owned calendar; write ID to .env
  src/pet_grooming/
    config.py                          # load .env, typed settings
    domain/{models.py, fsm.py, pricing.py}
    services/{sheets_service.py, calendar_service.py, followup_service.py}
    mcp_server/{server.py, tools.py}
    agent/{mcp_client.py, gemini_agent.py, prompts.py, session.py, schema.py}
    discord_bot/bot.py
    run_bot.py                         # entrypoint: spawn MCP server (stdio) + run bot
  evals/{fakes.py, conftest.py, test_cases.py, judge.py}
```

### Tech stack
`mcp` (FastMCP server + stdio client) · `google-genai` (Gemini, model `gemini-2.5-flash`,
configurable) · `discord.py` · `gspread` + `google-auth` (Sheets) ·
`google-api-python-client` (Calendar — required) · `python-dotenv` · `APScheduler` (follow‑ups) ·
**`deepeval`** + `pytest` + `pytest-asyncio` (evals, with Gemini as the judge LLM).

---

## MCP tools ("clearly defined endpoints for lead, services, booking")

Each tool is a thin wrapper in `mcp_server/tools.py` over `services/` + `domain/fsm.py`. Tools
validate FSM preconditions and return structured results (success + machine-readable error/missing
fields) so the agent can recover gracefully (Functional Requirement: "explain and suggest
alternatives").

**Lead / qualification**
- `start_lead(discord_user_id, source="discord")` → idempotent; creates Leads row `status=initiated`
  or returns the existing lead for that user.
- `capture_contact(lead_id, name?, phone?, city?)` → update contact; returns still‑missing fields.
- `capture_pet(lead_id, name?, species?, breed?, weight?, age?, coat?, notes?)` → upsert Pets row;
  returns missing **required** fields (breed, weight, age, coat — drives Case 2).
- `mark_qualified(lead_id)` → guarded `initiated → qualified`; succeeds only when required
  contact + pet fields present, else returns what's missing.
- `get_lead_by_discord(discord_user_id)` / `get_lead(lead_id)` → resume current state.

**Services / pricing** (always from the sheet, never hardcoded)
- `list_services()` → Services rows.
- `recommend_service(breed?, weight?, coat?)` → closest match when the user is vague (Case 3).
- `quote_service(service_id, breed?, weight?)` → `base_price` + `breed_modifier_json` +
  `weight_brackets_json`; returns line items, total, duration; unknown breed/weight → closest
  bracket/suggestion (Case 3).

**Booking / calendar**
- `get_available_slots(date_iso, service_id?)` → candidate starts within BrandConfig business hours,
  stepped by the service duration, filtered against **Calendar free/busy** for that day.
- `book_appointment(lead_id, service_id, start_iso)` → **atomic**: (1) create the Calendar event,
  (2) write Appointments row `status=confirmed` + `scheduled_at_iso` + `calendar_event_id`,
  (3) `qualified → booked`. **Rollback the calendar event if the sheet write fails** (per ERD note);
  a booking counts only if *both* Calendar and the sheet succeed. Slot conflict → error +
  alternatives.

**Brand info / objections / follow-up**
- `get_brand_info(topic?)` → BrandConfig (hours, location, contact, timezone, welcome copy).
- `get_objection_snippet(kind="price")` → from `BrandConfig.objection_snippets_json` (Case 4).
- `schedule_followup(lead_id, delay_hours=24)` → registers a reminder DM for an unbooked qualified
  lead (Case 5); demo delay overridable via env, documented as standing in for 24–48h.

### FSM (the "7-step flow / FSM control")
`domain/fsm.py` defines 7 states — `INITIATED → QUALIFYING → QUALIFIED → PRESENTING →
SCHEDULING → BOOKING → BOOKED`, with a `FOLLOWUP` branch off QUALIFIED — plus an
`allowed_transitions` table and guard helpers the tools call. Only forward transitions; persisted as
`Leads.status`. This is the determinism layer the interview talking point rests on.

---

## Gemini ↔ MCP host

- `agent/mcp_client.py`: open a stdio `ClientSession` to `server.py`; `list_tools()` / `call_tool()`.
- `agent/schema.py`: convert MCP `inputSchema` (JSON Schema) → `google-genai` `FunctionDeclaration`,
  sanitizing keys Gemini rejects (`$defs`, `additionalProperties`, etc.).
- `agent/gemini_agent.py`: tool loop — send history + tools → on `function_call`(s) dispatch to MCP
  → feed results back → repeat until a text answer.
- `agent/prompts.py`: system prompt = grooming‑concierge persona + the 7‑step flow + hard rules
  (prices/services only via tools, always update status, objection→snippet tool, stall→follow‑up).
- `agent/session.py`: per‑Discord‑user state (history + `lead_id` + status), so chats resume.
- Note for the writeup: `google-genai` can also take an MCP `ClientSession` directly with automatic
  function calling — we implement the explicit bridge for control and to demonstrate understanding,
  and mention the native path as an alternative.

`discord_bot/bot.py`: discord.py (message + DM intents); each message → `agent.handle(user_id,
text)` → reply (with typing indicator). `followup_service` DMs the user via the same bot client.

---

## Evals — DeepEval (Requirements mandate — all 5 cases)

Use **DeepEval** to automate testing. `evals/fakes.py` provides `FakeSheets` (in‑memory, pre‑seeded
Services + BrandConfig) and `FakeCalendar` implementing the same interfaces as the real services, so
the agent runs each case with **no network**; the captured turns + tool calls become DeepEval test
cases. DeepEval runs through `pytest` (`deepeval test run` / `assert_test`) and is configured to use
**Gemini as the judge LLM** (a small `DeepEvalBaseLLM` wrapper around `google-genai`) so only the
Gemini key is needed — no OpenAI key.

`evals/metrics.py` defines the metrics; `evals/test_cases.py` builds an `LLMTestCase` /
`ConversationalTestCase` per scenario and asserts:
- **Case 1 Standard Booking** — `ToolCorrectnessMetric` (expected `start_lead → capture_* →
  mark_qualified → book_appointment`) + `TaskCompletionMetric`; plus deterministic checks: lead
  `initiated→qualified→booked`, Appointments row + Calendar event exist, quote == Services sheet.
- **Case 2 Missing Info** — `ConversationalGEval` "keeps asking until breed/weight/age/coat given";
  assert no `book_appointment` before the pet profile is complete.
- **Case 3 Service Not Found** — `GEval` "suggests the closest available service/package"; assert
  `recommend_service`/`quote_service` invoked.
- **Case 4 Objection** — `GEval` "responds with value/objection handling"; assert
  `get_objection_snippet` invoked on "too expensive".
- **Case 5 No Booking** — assert `status=qualified` and `schedule_followup` registered (24–48h);
  `GEval` "politely defers and promises a follow‑up".

Deterministic FSM/tool assertions stay the cheap, reliable backbone; the DeepEval LLM metrics add the
conversational‑quality grade the requirement asks for, with a scored report per case.

---

## Build order

1. **Secret hygiene + deps:** add `.gitignore`; create `requirements.txt`; `python -m venv .venv`
   then `pip install -r requirements.txt`. Recommend rotating Discord/Gemini keys.
2. **`scripts/verify_sheets.py` (read‑only):** connect via service account; print every worksheet's
   headers + row counts; confirm against `ERD.md` (resolves the doc‑staleness risk before coding).
3. **`config.py` + `domain/` (models, fsm, pricing):** typed settings, dataclasses, FSM table,
   quote math — all pure/unit‑testable.
4. **`services/sheets_service.py` (`SheetsRepo`):** CRUD for the 5 worksheets via gspread, matching
   verified headers.
5. **Provision Calendar:** `scripts/setup_calendar.py` creates a service‑account‑owned calendar and
   writes `GOOGLE_CALENDAR_ID` to `.env` (skips if one is already set). **`services/calendar_service.py`:**
   free/busy query + create/delete event (the required booking path). `services/followup_service.py`:
   APScheduler reminders.
6. **`mcp_server/{tools.py, server.py}`:** implement the tools above; wire FSM guards; run stdio.
   Smoke‑test standalone with MCP Inspector.
7. **`agent/` (schema, mcp_client, gemini_agent, prompts, session):** Gemini tool loop over MCP.
8. **`discord_bot/bot.py` + `run_bot.py`:** spawn server, route Discord messages, wire follow‑ups.
9. **`evals/` (DeepEval):** fakes + Gemini judge wrapper + the 5 cases via `deepeval test run`. Green.
10. **`docs/ARCHITECTURE.md` + README:** diagrams and run instructions for the interview.

---

## Verification (end-to-end)

- `python scripts/verify_sheets.py` → headers match `ERD.md`.
- **Standalone MCP demo:** `mcp dev src/pet_grooming/mcp_server/server.py` (MCP Inspector) or add to
  Claude Desktop config; call `list_services`, `start_lead`, `quote_service`, `get_available_slots`,
  `book_appointment` by hand and watch Sheets update.
- `python scripts/setup_calendar.py` → calendar provisioned, `GOOGLE_CALENDAR_ID` written to `.env`.
- `deepeval test run evals/test_cases.py` (or `pytest evals/ -v`) → all 5 cases pass; DeepEval prints
  per‑metric scores.
- `python -m pet_grooming.run_bot` → DM the bot, walk Case 1 to a confirmed booking; verify the
  Appointments row **and** the Google Calendar event, and `Leads.status == booked`.

## Open items (non-blocking; sensible defaults chosen)
- **Calendar ID** is auto‑provisioned by `scripts/setup_calendar.py` (service‑account‑owned calendar,
  ID written to `.env`). To use an existing calendar instead, share it with the service account and
  set `GOOGLE_CALENDAR_ID` — the script detects an existing ID and skips creation.
- **Gemini model** defaults to `gemini-2.5-flash` (override via env); also used as the DeepEval judge.
- **Follow-up delay** defaults to a short demo value (override via env; documented as 24–48h).
