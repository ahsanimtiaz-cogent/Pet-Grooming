# Google Sheets ERD

This diagram reflects the sheet schema used by `services/sheets_service.py`, which is the implementation that actually reads and writes Google Sheets at runtime.

```mermaid
erDiagram
    LEADS ||--o{ PETS : "has"
    LEADS ||--o{ APPOINTMENTS : "books"
    SERVICES ||--o{ APPOINTMENTS : "selected for"

    LEADS {
        string lead_id PK
        datetime created_at_iso
        string source
        string discord_user_id UK
        string name
        string phone
        string city
        string status
    }

    PETS {
        string lead_id FK
        string pet_id PK
        string name
        string species
        string breed
        string weight
        string age
        string coat
        string notes
    }

    SERVICES {
        string service_id PK
        string title
        string description
        number base_price
        number duration_min
        json breed_modifier_json
        json weight_brackets_json
        json upsells_json
    }

    APPOINTMENTS {
        string appt_id PK
        string lead_id FK
        string service_id FK
        string status
        datetime scheduled_at_iso
        string calendar_event_id
    }

    BRAND_CONFIG {
        string brand_id PK
        string brand_name
        string welcome_copy
        string hours
        string location
        string timezone
        json upsells_json
        json objection_snippets_json
    }
```

## Worksheets

| Worksheet | Role | Primary key | Referenced by |
|---|---|---:|---|
| `Leads` | Customer/contact record created from a Discord user | `lead_id` | `Pets.lead_id`, `Appointments.lead_id` |
| `Pets` | Pet profile captured during qualification | `pet_id` | None |
| `Services` | Service catalog, price inputs, durations, matching metadata | `service_id` | `Appointments.service_id` |
| `Appointments` | Booked grooming appointments mirrored to Google Calendar | `appt_id` | None |
| `BrandConfig` | Singleton business configuration row used for hours, location, timezone, copy, upsells, and objection snippets | `brand_id` | None |

## Relationship Notes

- `Leads.lead_id` to `Pets.lead_id` is one-to-many. A lead may have multiple pets, although the current conversation flow usually captures one active pet.
- `Leads.lead_id` to `Appointments.lead_id` is one-to-many. The booking node checks existing appointments for the same lead before writing another row.
- `Services.service_id` to `Appointments.service_id` is one-to-many. Services are read dynamically from the sheet, so adding a service row can affect booking choices without a code change.
- `Appointments.calendar_event_id` references a Google Calendar event, not another sheet. It exists so the app can roll back the calendar event if the sheet write fails.
- `Services.upsells_json` stores upsell IDs, while `BrandConfig.upsells_json` stores upsell definitions. That is an implicit JSON-level link, not a normalized sheet relationship.

## Schema Review

The runtime code and docs are not fully aligned:

| Area | Runtime implementation | Existing docs that appear stale |
|---|---|---|
| `Leads` | Writes `lead_id`, `created_at_iso`, `source`, `discord_user_id`, `name`, `phone`, `city`, `status` | `02_ARCHITECTURE.md` lists `note` and `created_at`, but not `source`, `city`, or `created_at_iso` |
| `Pets` | Writes `lead_id`, `pet_id`, `name`, `species`, `breed`, `weight`, `age`, `coat`, `notes` | `02_ARCHITECTURE.md` omits `species` and `notes`; `evals/fakes.py` uses names like `pet_name`, `weight_kg`, `age_years`, `coat_condition` |
| `Services` | Reads `breed_modifier_json`, `weight_brackets_json`, and `upsells_json` | `02_ARCHITECTURE.md` lists older fields: `breed_keywords`, `weight_brackets`, `breed_modifier` |
| `BrandConfig` | Reads the first row as a wide config record with columns such as `brand_id`, `brand_name`, `hours`, `timezone`, and JSON config fields | `02_ARCHITECTURE.md` describes a `key` / `value` layout |
| Header checks | Verifies only the `Appointments` header at startup | Other worksheets are assumed to have compatible headers and row order |

For future cleanup, align `02_ARCHITECTURE.md`, `07_SETUP_AND_DEPLOYMENT.md`, and `evals/fakes.py` with `SheetsRepo`, or add explicit header validation for all required worksheets.
