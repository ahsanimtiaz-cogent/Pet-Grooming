# Pet Grooming Booking Chatbot — MCP edition

A Discord chatbot for a pet‑grooming business. **Gemini** drives the conversation; an **MCP server**
exposes deterministic tools for lead capture, quoting, availability, and booking. Data lives in
**Google Sheets**; appointments are mirrored to **Google Calendar**.

> **Design idea (the interview pitch):** MCP is the *deterministic boundary*. The LLM handles fuzzy
> human chat; the MCP tools enforce the business rules and the lead state machine
> (`initiated → qualified → booked`). You can't book a lead that isn't qualified, and prices only ever
> come from the Services sheet. See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

This is exercise #3 (MCP Server) from the case study, with the five required test cases automated
using **DeepEval**.

## What it does

1. A customer DMs the bot → a **Leads** row is created (`status=initiated`).
2. The bot collects contact + pet details (breed, weight, age, coat) → `status=qualified`.
3. It quotes services from the **Services** sheet (base × breed × weight multipliers).
4. It shows open slots from **Google Calendar**, books one → writes the **Appointments** row + a
   Calendar event (atomic, with rollback) → `status=booked`.
5. Business questions are answered from **BrandConfig**; price objections use its snippets; a stalled
   lead gets a scheduled follow‑up DM.

## Layout

```
src/pet_grooming/
  config.py                 typed settings from .env
  domain/                   models.py · fsm.py (guards) · pricing.py   (pure, no I/O)
  services/                 sheets_service.py · calendar_service.py · followup_service.py · base.py
  mcp_server/               tools.py (GroomingTools) · server.py (FastMCP, 14 tools)
  agent/                    schema.py · mcp_client.py · gemini_agent.py · prompts.py · session.py
  discord_bot/bot.py        Discord host
  run_bot.py                entrypoint (spawns MCP server, runs the bot)
scripts/                    verify_sheets.py (read-only) · setup_calendar.py
evals/                      fakes.py · judge.py · metrics.py · test_cases.py  (DeepEval)
docs/ARCHITECTURE.md
```

## Prerequisites

- Python 3.11
- A Google **service account** JSON key (`google-key.json`) with the Sheets API enabled.
- The target **Google Sheet** (Leads, Pets, Services, Appointments, BrandConfig) shared with the
  service account email as Editor.
- A Google Calendar **OAuth Desktop client** JSON (`credentials.json`) with the Calendar API enabled.
- A **Discord bot** token (enable the *Message Content Intent* in the Developer Portal).
- A **Gemini** API key (Google AI Studio).

## Setup

```bash
python3 -m venv .venv
./.venv/bin/python -m pip install -r requirements.txt
./.venv/bin/python -m pip install -e .

cp .env.example .env   # then fill in the values
```

`.env` keys (see `.env.example`):

```
DISCORD_TOKEN=...
GEMINI_API_KEY=...
GEMINI_MODEL=gemini-2.5-flash
GOOGLE_SHEET_ID=...
GOOGLE_SERVICE_ACCOUNT_FILE=/abs/path/to/google-key.json
GOOGLE_CALENDAR_CREDENTIALS_FILE=/abs/path/to/credentials.json
GOOGLE_CALENDAR_TOKEN_FILE=token.pickle
GOOGLE_CALENDAR_ID=primary          # OAuth-authorized user's primary calendar
```

Verify the live sheet schema and the calendar:

```bash
./.venv/bin/python scripts/verify_sheets.py        # read-only: prints headers + sample rows
./.venv/bin/python scripts/setup_calendar.py       # first run opens browser OAuth, then verifies
# optional: share the authorized user's bookings calendar with another Google account
./.venv/bin/python scripts/setup_calendar.py --share you@example.com
```

## Run

### A. Discord bot (end‑to‑end)

```bash
./.venv/bin/python -m pet_grooming.run_bot
```

DM the bot: *"Hi, I need grooming for my dog Bella."* and walk it to a confirmed booking. The bot
spawns the MCP server as a stdio subprocess automatically.

### B. Standalone MCP demo (MCP Inspector / Claude Desktop)

The same server, runnable on its own to demo each tool live. Launch the MCP
Inspector directly (needs Node/`npx`, no `uv`):

```bash
npx @modelcontextprotocol/inspector ./.venv/bin/python -m pet_grooming.mcp_server.server
```

> `mcp dev src/.../server.py` does **not** work here: it imports the file by path
> (breaking package-relative imports) and shells out to `uv`. If you prefer it,
> `pip install uv` and run `./.venv/bin/mcp dev server_app.py` (the top-level
> launcher with absolute imports).

Or add it to Claude Desktop's `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "pet-grooming": {
      "command": "/Users/cogent/Ai Training/Pet-Grooming/.venv/bin/python",
      "args": ["-m", "pet_grooming.mcp_server.server"],
      "env": {
        "GOOGLE_SHEET_ID": "<sheet id>",
        "GOOGLE_SERVICE_ACCOUNT_FILE": "/abs/path/to/google-key.json",
        "GOOGLE_CALENDAR_CREDENTIALS_FILE": "/abs/path/to/credentials.json",
        "GOOGLE_CALENDAR_TOKEN_FILE": "/abs/path/to/token.pickle",
        "GOOGLE_CALENDAR_ID": "primary",
        "GEMINI_API_KEY": "<not needed for the server, but harmless>"
      }
    }
  }
}
```

## Tests (DeepEval)

```bash
# Deterministic backbone — offline, no key needed (16 tests, incl. CalendarService OAuth checks)
./.venv/bin/python -m pytest evals -v

# Add the LLM-quality layer — runs the real Gemini agent + Gemini-as-judge GEval
RUN_LLM_EVALS=1 ./.venv/bin/python -m pytest evals -v
```

The five required cases — standard booking, missing info, service‑not‑found, objection, follow‑up —
are covered, plus slot‑conflict and calendar‑rollback checks.

## ⚠️ Security

`.env` and `google-key.json` are git‑ignored — never commit them. The credentials originally shared
during development should be treated as compromised: **rotate the Discord token and Gemini key**.
