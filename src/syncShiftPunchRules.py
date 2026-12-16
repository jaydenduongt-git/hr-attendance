#!/usr/bin/env python3
"""Sync expected punch counts ("Số lần chấm ra/vào") from Google Drive to SQL Server."""
from __future__ import annotations

import argparse
from decimal import Decimal, InvalidOperation
import io
import logging
import os
from pathlib import Path
import sys

from google.auth.transport.requests import Request
from google.oauth2 import service_account
import openpyxl
import requests
from sqlalchemy import text

if __package__ is None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.common import clean, create_mssql_engine, load_env, remove_accents

load_env(__file__)

DEFAULT_SHIFT_RULES_FILE_ID = "12LWCHHx6oaEgrIzmAgLbJ5RRj3KKdbrs"
DEFAULT_SHIFT_RULES_TAB = "Ca Lam Viec"

log = logging.getLogger("sync_shift_punch_rules")


def parse_shift_punch_rules(rows: list[tuple[object, ...]]) -> dict[str, int]:
    """Extract {normalized_shift_code: expected_punches} from the 'Ca Lam Viec' sheet rows."""
    header_idx = None
    shift_col = None
    punch_col = None

    for idx, row in enumerate(rows[:10]):
        normalized = [remove_accents(clean(cell)).lower() for cell in row]
        if "ten ca" in normalized and "so lan cham ra/vao" in normalized:
            header_idx = idx
            shift_col = normalized.index("ten ca")
            punch_col = normalized.index("so lan cham ra/vao")
            break

    if header_idx is None or shift_col is None or punch_col is None:
        raise RuntimeError("Could not find 'Tên Ca' and 'Số lần chấm ra/vào' headers in shift rules sheet.")

    rules: dict[str, int] = {}
    for row in rows[header_idx + 1 :]:
        raw_shift = clean(row[shift_col]) if len(row) > shift_col else ""
        raw_punches = clean(row[punch_col]) if len(row) > punch_col else ""
        if not raw_shift and not raw_punches:
            continue
        if not raw_shift:
            continue
        if not raw_punches:
            raise RuntimeError(f"Missing 'Số lần chấm ra/vào' for shift {raw_shift!r}")
        shift_code = remove_accents(raw_shift).upper()
        try:
            parsed = Decimal(raw_punches)
        except InvalidOperation as exc:
            raise RuntimeError(f"Invalid punch count {raw_punches!r} for shift {raw_shift!r}") from exc
        if parsed != parsed.to_integral_value():
            raise RuntimeError(f"Non-integer punch count {raw_punches!r} for shift {raw_shift!r}")
        expected = int(parsed)
        if expected < 1:
            raise RuntimeError(f"Expected punch count must be >= 1 for shift {raw_shift!r}, got {expected}")
        if shift_code in rules and rules[shift_code] != expected:
            raise RuntimeError(
                f"Conflicting punch counts for normalized shift {shift_code!r}: {rules[shift_code]} vs {expected}"
            )
        rules[shift_code] = expected

    if not rules:
        raise RuntimeError("No shift punch rules parsed from shift rules sheet.")
    return rules


def fetch_shift_punch_rules(
    file_id: str | None = None,
    tab_name: str | None = None,
    key_file: str | None = None,
) -> dict[str, int]:
    """Download the shift rules workbook from Google Drive and parse expected punch counts."""
    fid = (file_id or os.getenv("SHIFT_RULES_FILE_ID", DEFAULT_SHIFT_RULES_FILE_ID)).strip()
    tab = (tab_name or os.getenv("SHIFT_RULES_TAB", DEFAULT_SHIFT_RULES_TAB)).strip()
    kfile = (key_file or os.getenv("GOOGLE_KEY_FILE", "")).strip()
    if not kfile:
        raise RuntimeError("GOOGLE_KEY_FILE is not set.")
    key_path = Path(kfile)
    if not key_path.is_file():
        raise RuntimeError(f"GOOGLE_KEY_FILE not found: {key_path}")

    creds = service_account.Credentials.from_service_account_file(
        str(key_path),
        scopes=["https://www.googleapis.com/auth/drive.readonly"],
    )
    creds.refresh(Request())
    resp = requests.get(
        f"https://www.googleapis.com/drive/v3/files/{fid}?alt=media",
        headers={"Authorization": f"Bearer {creds.token}"},
        timeout=30,
    )
    resp.raise_for_status()

    wb = openpyxl.load_workbook(io.BytesIO(resp.content), data_only=True)
    if tab not in wb.sheetnames:
        raise RuntimeError(f"Worksheet {tab!r} not found in {fid}; available: {wb.sheetnames}")
    rows = list(wb[tab].iter_rows(values_only=True))
    return parse_shift_punch_rules(rows)


def upsert_shift_punch_rules(engine, rules: dict[str, int]) -> int:
    """Replace dbo.tbl_ShiftPunchRules contents inside a single transaction."""
    if not rules:
        return 0
    payload = [{"shiftCode": code, "expectedPunches": count} for code, count in sorted(rules.items())]
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM dbo.tbl_ShiftPunchRules"))
        conn.execute(
            text(
                "INSERT INTO dbo.tbl_ShiftPunchRules (shiftCode, expectedPunches, sourceUpdatedAt) "
                "VALUES (:shiftCode, :expectedPunches, GETDATE())"
            ),
            payload,
        )
    return len(payload)


def sync_shift_punch_rules(engine) -> int:
    """Fetch latest shift punch rules from Google Drive and persist to SQL Server."""
    rules = fetch_shift_punch_rules()
    count = upsert_shift_punch_rules(engine, rules)
    log.info("Synced %d shift punch rules into dbo.tbl_ShiftPunchRules.", count)
    return count


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    parser = argparse.ArgumentParser(description="Sync shift punch rules from Google Drive to SQL Server")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    rules = fetch_shift_punch_rules()
    log.info("Parsed %d shift punch rules from Google Drive.", len(rules))
    if args.dry_run:
        for code, count in sorted(rules.items()):
            print(f"{code}: {count}")
        return 0

    engine = create_mssql_engine(pool_recycle=1800)
    try:
        upsert_shift_punch_rules(engine, rules)
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(main())
