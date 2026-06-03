#!/usr/bin/env python3
"""READ-ONLY: connect to the configured Google Sheet and print, per worksheet,
the headers, row count, and a couple of sample rows.

Purpose: confirm the live schema matches ERD.md *before* building SheetsRepo on
top of it (the ERD warns its companion docs may be stale). This script never
writes anything.

Usage:
    ./.venv/bin/python scripts/verify_sheets.py
"""
from __future__ import annotations

import json
import os
import sys

import gspread
from dotenv import load_dotenv
from google.oauth2.service_account import Credentials

SCOPES = ["https://www.googleapis.com/auth/spreadsheets.readonly"]


def _short(value: str, limit: int = 80) -> str:
    value = str(value).replace("\n", " ")
    return value if len(value) <= limit else value[: limit - 1] + "…"


def main() -> int:
    load_dotenv()
    sheet_id = os.environ.get("GOOGLE_SHEET_ID")
    sa_file = os.environ.get("GOOGLE_SERVICE_ACCOUNT_FILE")
    if not sheet_id or not sa_file:
        print("Missing GOOGLE_SHEET_ID or GOOGLE_SERVICE_ACCOUNT_FILE in .env", file=sys.stderr)
        return 2
    if not os.path.exists(sa_file):
        print(f"Service account file not found: {sa_file}", file=sys.stderr)
        return 2

    creds = Credentials.from_service_account_file(sa_file, scopes=SCOPES)
    client = gspread.authorize(creds)
    sh = client.open_by_key(sheet_id)

    print(f"Spreadsheet: {sh.title}")
    print(f"URL: {sh.url}\n")

    for ws in sh.worksheets():
        rows = ws.get_all_values()
        header = rows[0] if rows else []
        data = rows[1:] if len(rows) > 1 else []
        print(f"=== {ws.title}  (rows: {len(data)} data, cols: {len(header)}) ===")
        print("  headers:", header)
        for i, row in enumerate(data[:2]):
            cells = {h: _short(v) for h, v in zip(header, row)}
            print(f"  sample[{i}]:")
            for k, v in cells.items():
                marker = ""
                # Flag JSON-ish columns so we can see their real shape.
                if v.strip().startswith(("{", "[")):
                    try:
                        json.loads(row[header.index(k)])
                        marker = "  <valid-json>"
                    except Exception:
                        marker = "  <looks-json/INVALID>"
                print(f"      {k}: {v}{marker}")
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
