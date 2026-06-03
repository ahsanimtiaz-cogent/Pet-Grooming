# Architecture

## The one idea

> **MCP is the deterministic boundary.** The LLM (Gemini) handles fuzzy, non‑deterministic
> human conversation. The MCP server exposes a small set of deterministic *tools* that encode the
> business rules and the lead state machine. Non‑determinism lives in language; determinism lives in
> tools.

A booking can therefore never go wrong "because the model said so": the tools refuse to qualify a
lead without the required fields, refuse to book a lead that isn't qualified, only ever quote from
the Services sheet, and write Calendar + Sheet atomically.

## Components

```
Discord user
    │  message
    ▼
discord.py bot (host)  ── per-user Session (history, lead_id, status)
    │  agent.handle(session, text)
    ▼
GeminiAgent ── explicit function-calling loop
    │   • MCP tool schemas → Gemini FunctionDeclarations (agent/schema.py)
    │   • dispatch function_calls → MCP, feed results back, repeat
    ▼
MCP ClientSession (stdio)        ← also used directly by MCP Inspector / Claude Desktop
    ▼
FastMCP server (separate process, mcp_server/server.py)
    │   14 tools → GroomingTools (mcp_server/tools.py)
    │   FSM guards (domain/fsm.py) + pricing (domain/pricing.py)
    ▼
SheetsRepo (gspread)        CalendarService (Google Calendar API)
    ▼                            ▼
Google Sheet                Google Calendar
(Leads, Pets, Services,     (events; freebusy = availability)
 Appointments, BrandConfig)
```

The same `server.py` is launched two ways:
1. as a **stdio subprocess** spawned by the bot (`agent/mcp_client.py`), and
2. **standalone** for a live demo via MCP Inspector or Claude Desktop.

The eval suite swaps the gspread/Calendar backends for in‑memory fakes (`evals/fakes.py`) behind the
`services/base.py` Protocols, so tests run with no network.

## The lead FSM (7‑step flow, enforced server‑side)

```mermaid
stateDiagram-v2
    [*] --> INITIATED: start_lead
    INITIATED --> QUALIFYING: capture_contact / capture_pet
    QUALIFYING --> QUALIFIED: mark_qualified (all required fields present)
    QUALIFIED --> PRESENTING: list_services / quote_service
    PRESENTING --> SCHEDULING: get_available_slots
    SCHEDULING --> BOOKING: book_appointment
    BOOKING --> BOOKED: calendar event + appointments row written
    QUALIFIED --> FOLLOWUP: schedule_followup (customer stalls)
    FOLLOWUP --> SCHEDULING: customer returns
    BOOKED --> [*]
```

`domain/fsm.py` persists only the three lifecycle statuses the Requirements name
(`initiated → qualified → booked`); the intermediate steps above are the conversational flow. Hard
guards: `mark_qualified` needs name+phone and breed+weight+age+coat; `book_appointment` needs a
`qualified` lead; transitions never move backwards. A stalled lead stays `qualified` (Case 5).

## Booking sequence (atomic, with rollback)

```mermaid
sequenceDiagram
    participant U as Customer
    participant G as GeminiAgent
    participant M as MCP server
    participant C as Google Calendar
    participant S as Google Sheet

    U->>G: "Book the Full Groom, first slot"
    G->>M: get_available_slots(date, SVC001)
    M->>C: freebusy(date)
    C-->>M: busy intervals
    M-->>G: open slots
    G->>M: book_appointment(lead, SVC001, start)
    M->>M: guard — lead must be qualified
    M->>C: create_event()  → event_id
    M->>S: append Appointments row (status=booked, event_id)
    alt sheet write fails
        M->>C: delete_event(event_id)   %% rollback
        M-->>G: { ok:false, reason:"sheet_write_failed" }
    else success
        M->>S: set lead status = booked
        M-->>G: { ok:true, appointment, quote, when }
    end
    G-->>U: confirmation (service, price, date/time)
```

## Tool catalog

| Tool | Purpose | FSM effect |
|---|---|---|
| `start_lead` | create/resume the lead, return welcome copy | → `initiated` |
| `capture_contact` | save name/phone/city | — |
| `capture_pet` | save/merge pet profile | — |
| `mark_qualified` | gate qualification | `initiated → qualified` |
| `list_services` | services from the sheet | — |
| `quote_service` | base × breed × weight multipliers | — |
| `recommend_service` | closest match when vague (Case 3) | — |
| `get_available_slots` | business hours − Calendar busy | — |
| `book_appointment` | Calendar event + Appointments row | `qualified → booked` |
| `get_brand_info` | hours/location/etc. (BrandConfig) | — |
| `get_objection_snippet` | price objection handling (Case 4) | — |
| `schedule_followup` | reminder for a stalled lead (Case 5) | stays `qualified` |
| `get_lead` / `get_lead_by_discord` | resume current state | — |

## Pricing (confirmed from the live sheet)

```
total = base_price × breed_multiplier × weight_multiplier
```
`breed_modifier_json` maps a breed → multiplier (`{"Poodle": 1.15}`); `weight_brackets_json` is a
list of `{"min","max","mult"}`. Unknown breed/weight default to ×1.0 and surface a note (Case 3).

## Note on the schema vs `ERD.md`

`scripts/verify_sheets.py` confirmed the **live** schema differs from `ERD.md`:
Pets uses `pet_name, weight_kg, age_years, coat_condition` (not `name/weight/age/coat`); pricing JSON
is multiplicative; Appointments status is `booked`/`cancelled`; `BrandConfig.hours` is a human string;
`objection_snippets_json` is a dict keyed by kind. The code (and `domain/models.py` HEADER lists)
target the real sheet, not the stale ERD.

## Evals

- **Deterministic backbone** (always on, offline): drive `GroomingTools` with fakes and assert the
  FSM/state/quote/scheduling outcomes; the tool‑call trace is graded by DeepEval
  `ToolCorrectnessMetric` (a real DeepEval metric that needs no LLM).
- **LLM quality** (gated by `RUN_LLM_EVALS=1`): run the real Gemini agent over the fakes and grade
  the conversation with DeepEval `GEval`, using **Gemini as the judge** (`evals/judge.py`).
