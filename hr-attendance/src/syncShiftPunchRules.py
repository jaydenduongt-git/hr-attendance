#!/usr/bin/env python3
"""Sync all shift definitions and expected punch counts from Google Drive using SCD Type 2."""
from __future__ import annotations

import argparse
from datetime import datetime, time
from decimal import Decimal, InvalidOperation
import hashlib
import io
import json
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


def _format_time_cell(value: object) -> str | None:
    """Normalize Excel time or HH:MM string to 'HH:MM', or None when blank."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.strftime("%H:%M")
    if isinstance(value, time):
        return value.strftime("%H:%M")
    text_val = clean(value)
    if not text_val:
        return None
    return text_val[:10]


def _parse_optional_decimal(value: object, field_name: str, raw_shift: str) -> Decimal | None:
    """Parse optional numeric cells (Nghỉ Ca, Thời gian tính lương) cleanly."""
    if value is None:
        return None
    text_val = clean(value)
    if not text_val:
        return None
    try:
        dec = Decimal(text_val)
    except InvalidOperation as exc:
        raise RuntimeError(f"Invalid {field_name} {text_val!r} for shift {raw_shift!r}") from exc
    if not dec.is_finite():
        raise RuntimeError(f"Non-finite {field_name} {text_val!r} for shift {raw_shift!r}")
    try:
        quantized = dec.quantize(Decimal("0.01"))
    except InvalidOperation as exc:
        raise RuntimeError(f"Out-of-range {field_name} {text_val!r} for shift {raw_shift!r}") from exc
    if quantized < Decimal("-99999999.99") or quantized > Decimal("99999999.99"):
        raise RuntimeError(f"Out-of-range {field_name} {text_val!r} for shift {raw_shift!r}")
    return quantized


def _compute_row_hash(record: dict[str, object]) -> str:
    """Build deterministic SHA-256 hash of tracked SCD2 business attributes."""
    canonical = {
        "shiftCode": record["shiftCode"],
        "rawShiftCode": record["rawShiftCode"],
        "deptName": record["deptName"],
        "roleCode": record["roleCode"],
        "branchCode": record["branchCode"],
        "shiftShortName": record["shiftShortName"],
        "shiftDescription": record["shiftDescription"],
        "shiftStartTime": record["shiftStartTime"],
        "shiftEndTime": record["shiftEndTime"],
        "expectedPunches": record["expectedPunches"],
        "breakMinutes": str(record["breakMinutes"]) if record["breakMinutes"] is not None else None,
        "paidHours": str(record["paidHours"]) if record["paidHours"] is not None else None,
        "notes": record["notes"],
    }
    payload = json.dumps(canonical, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def parse_shift_punch_rules(rows: list[tuple[object, ...]]) -> dict[str, dict[str, object]]:
    """Extract all columns from 'Ca Lam Viec' keyed by normalized shiftCode."""
    header_idx = None
    col_map: dict[str, int] = {}

    for idx, row in enumerate(rows[:10]):
        normalized = [remove_accents(clean(cell)).lower() for cell in row]
        if "ten ca" in normalized and "so lan cham ra/vao" in normalized:
            header_idx = idx
            for col_idx, name in enumerate(normalized):
                if name and name not in col_map:
                    col_map[name] = col_idx
            break

    if header_idx is None:
        raise RuntimeError("Could not find 'Tên Ca' and 'Số lần chấm ra/vào' headers in shift rules sheet.")

    shift_col = col_map["ten ca"]
    punch_col = col_map["so lan cham ra/vao"]

    def cell_at(row: tuple[object, ...], header_key: str) -> object:
        cidx = col_map.get(header_key)
        return row[cidx] if cidx is not None and len(row) > cidx else None

    rules: dict[str, dict[str, object]] = {}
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
        if not parsed.is_finite():
            raise RuntimeError(f"Non-finite punch count {raw_punches!r} for shift {raw_shift!r}")
        try:
            is_int = parsed == parsed.to_integral_value()
        except InvalidOperation as exc:
            raise RuntimeError(f"Out-of-range punch count {raw_punches!r} for shift {raw_shift!r}") from exc
        if not is_int:
            raise RuntimeError(f"Non-integer punch count {raw_punches!r} for shift {raw_shift!r}")
        expected = int(parsed)
        if expected < 1 or expected > 100:
            raise RuntimeError(f"Expected punch count must be 1..100 for shift {raw_shift!r}, got {expected}")

        record: dict[str, object] = {
            "shiftCode": shift_code,
            "rawShiftCode": raw_shift,
            "deptName": clean(cell_at(row, "bo phan")) or None,
            "roleCode": clean(cell_at(row, "vi tri")) or None,
            "branchCode": clean(cell_at(row, "chi nhanh")) or None,
            "shiftShortName": clean(cell_at(row, "ca")) or None,
            "shiftDescription": clean(cell_at(row, "y nghia cua ca")) or None,
            "shiftStartTime": _format_time_cell(cell_at(row, "gio vao ca")),
            "shiftEndTime": _format_time_cell(cell_at(row, "gio ket thuc ca")),
            "expectedPunches": expected,
            "breakMinutes": _parse_optional_decimal(cell_at(row, "nghi ca"), "Nghỉ Ca", raw_shift),
            "paidHours": _parse_optional_decimal(cell_at(row, "thoi gian tinh luong"), "Thời gian tính lương", raw_shift),
            "notes": clean(cell_at(row, "ghi chu")) or None,
        }
        record["rowHash"] = _compute_row_hash(record)

        if shift_code in rules and rules[shift_code]["rowHash"] != record["rowHash"]:
            raise RuntimeError(f"Conflicting duplicate shift definition for normalized shift {shift_code!r}")
        rules[shift_code] = record

    if not rules:
        raise RuntimeError("No shift punch rules parsed from shift rules sheet.")
    return rules


def fetch_shift_punch_rules(
    file_id: str | None = None,
    tab_name: str | None = None,
    key_file: str | None = None,
) -> dict[str, dict[str, object]]:
    """Download the shift rules workbook from Google Drive and parse all shift rows."""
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


def apply_scd2_shift_punch_rules(engine, rules: dict[str, dict[str, object]]) -> dict[str, int]:
    """Apply SCD Type 2 changes to dbo.tbl_ShiftPunchRules inside one transaction."""
    if not rules:
        return {"inserted": 0, "updated": 0, "expired": 0, "unchanged": 0}

    now = datetime.now()
    stats = {"inserted": 0, "updated": 0, "expired": 0, "unchanged": 0}
    select_sql = (
        "SELECT ruleId, shiftCode, rowHash FROM dbo.tbl_ShiftPunchRules WITH (UPDLOCK, HOLDLOCK) WHERE isCurrent = 1"
        if engine.dialect.name == "mssql"
        else "SELECT ruleId, shiftCode, rowHash FROM dbo.tbl_ShiftPunchRules WHERE isCurrent = 1"
    )

    with engine.begin() as conn:
        current_rows = conn.execute(text(select_sql)).mappings().all()
        current_by_code = {str(r["shiftCode"]).strip().upper(): r for r in current_rows}

        to_expire_ids: list[int] = []
        to_insert: list[dict[str, object]] = []

        for code, rec in sorted(rules.items()):
            existing = current_by_code.get(code)
            if existing is None:
                stats["inserted"] += 1
                to_insert.append({**rec, "effectiveFrom": now, "sourceUpdatedDate": now})
            elif existing["rowHash"] != rec["rowHash"]:
                stats["updated"] += 1
                to_expire_ids.append(int(existing["ruleId"]))
                to_insert.append({**rec, "effectiveFrom": now, "sourceUpdatedDate": now})
            else:
                stats["unchanged"] += 1

        for code, existing in current_by_code.items():
            if code not in rules:
                stats["expired"] += 1
                to_expire_ids.append(int(existing["ruleId"]))

        if to_expire_ids:
            conn.execute(
                text(
                    "UPDATE dbo.tbl_ShiftPunchRules "
                    "SET isCurrent = 0, effectiveTo = :now, sourceUpdatedDate = :now "
                    "WHERE ruleId = :ruleId AND isCurrent = 1"
                ),
                [{"ruleId": rid, "now": now} for rid in to_expire_ids],
            )

        if to_insert:
            conn.execute(
                text(
                    "INSERT INTO dbo.tbl_ShiftPunchRules ("
                    "shiftCode, rawShiftCode, deptName, roleCode, branchCode, shiftShortName, "
                    "shiftDescription, shiftStartTime, shiftEndTime, expectedPunches, "
                    "breakMinutes, paidHours, notes, rowHash, effectiveFrom, effectiveTo, isCurrent, sourceUpdatedDate"
                    ") VALUES ("
                    ":shiftCode, :rawShiftCode, :deptName, :roleCode, :branchCode, :shiftShortName, "
                    ":shiftDescription, :shiftStartTime, :shiftEndTime, :expectedPunches, "
                    ":breakMinutes, :paidHours, :notes, :rowHash, :effectiveFrom, NULL, 1, :sourceUpdatedDate"
                    ")"
                ),
                to_insert,
            )

    return stats


def sync_shift_punch_rules(engine) -> dict[str, int]:
    """Fetch latest shift rules from Google Drive and apply SCD2 updates to SQL Server."""
    rules = fetch_shift_punch_rules()
    stats = apply_scd2_shift_punch_rules(engine, rules)
    log.info(
        "Synced %d shift punch rules (SCD2: +%d new, ~%d updated, -%d expired, =%d unchanged).",
        len(rules),
        stats["inserted"],
        stats["updated"],
        stats["expired"],
        stats["unchanged"],
    )
    return stats


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    parser = argparse.ArgumentParser(description="Sync shift punch rules (SCD2) from Google Drive to SQL Server")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    rules = fetch_shift_punch_rules()
    log.info("Parsed %d shift punch rules from Google Drive.", len(rules))
    if args.dry_run:
        for code, rec in sorted(rules.items()):
            print(f"{code}: expected={rec['expectedPunches']} | {rec['shiftStartTime']}-{rec['shiftEndTime']}")
        return 0

    engine = create_mssql_engine(pool_recycle=1800)
    try:
        apply_scd2_shift_punch_rules(engine, rules)
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(main())
