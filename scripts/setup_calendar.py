#!/usr/bin/env python3
"""Provision / verify the Google Calendar used for bookings.

Behaviour:
  * First run uses ``GOOGLE_CALENDAR_CREDENTIALS_FILE`` to open a browser OAuth
    consent flow and writes ``GOOGLE_CALENDAR_TOKEN_FILE``.
  * If ``GOOGLE_CALENDAR_ID`` is set (default ``primary``), verify the OAuth user
    can access it and print its metadata.
  * If it's empty, create an OAuth-user-owned secondary calendar and write the
    new id back into ``.env``.
  * ``--share you@example.com`` grants another user "make changes to events".
  * ``--create`` forces creating a fresh secondary calendar even if an id is set.

Usage:
    ./.venv/bin/python scripts/setup_calendar.py [--share EMAIL] [--name NAME] [--create]
"""
from __future__ import annotations

import argparse
import os
import sys

from dotenv import load_dotenv

from pet_grooming.config import load_settings
from pet_grooming.services.calendar_service import CalendarService

ENV_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env")


def _write_env(key: str, value: str) -> None:
    lines: list[str] = []
    found = False
    if os.path.exists(ENV_PATH):
        with open(ENV_PATH) as fh:
            for line in fh:
                if line.strip().startswith(f"{key}="):
                    lines.append(f"{key}={value}\n")
                    found = True
                else:
                    lines.append(line)
    if not found:
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
        lines.append(f"{key}={value}\n")
    with open(ENV_PATH, "w") as fh:
        fh.writelines(lines)


def main() -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(
        description="Authorize and verify the OAuth user's bookings calendar."
    )
    parser.add_argument("--share", metavar="EMAIL", help="share the calendar with this email")
    parser.add_argument("--name", default="Paws & Relax Bookings", help="name for a new calendar")
    parser.add_argument("--create", action="store_true", help="force-create a new secondary calendar")
    args = parser.parse_args()

    settings = load_settings()
    cal = CalendarService(settings)
    current_id = settings.google_calendar_id or ""

    if args.create or not current_id:
        new_id = cal.create_secondary_calendar(args.name, settings.default_timezone)
        cal.calendar_id = new_id
        _write_env("GOOGLE_CALENDAR_ID", new_id)
        print(f"Created calendar '{args.name}' -> {new_id}")
        print(f"Wrote GOOGLE_CALENDAR_ID to {ENV_PATH}")
    else:
        meta = cal.get_metadata()
        print(f"Calendar accessible: id={current_id}")
        print(f"  summary : {meta.get('summary')}")
        print(f"  timeZone: {meta.get('timeZone')}")

    if args.share:
        cal.share_with(args.share, role="writer")
        print(f"Shared with {args.share} (writer).")

    print("Done.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
