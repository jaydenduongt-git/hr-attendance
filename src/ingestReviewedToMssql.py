#!/usr/bin/env python3
"""Synchronize reviewed attendance schedules from Google Sheets to SQL Server."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, datetime, timedelta
import json
import logging
import math
import os
from pathlib import Path
import sys
import time
import unicodedata
import uuid

import gspread
import pandas as pd
import requests
from sqlalchemy import text
from sqlalchemy.types import DATE, NVARCHAR, Boolean

if __package__ is None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.common import RunLog, create_mssql_engine, current_user, load_env, pg_url, remove_accents
from src.syncShiftPunchRules import sync_shift_punch_rules

load_env(__file__)
log = logging.getLogger("ingestReviewedToMssql")

SCRIPT_NAME = Path(__file__).name
SPREADSHEET_ID = os.getenv("REVIEW_SHEET_ID", "").strip()
REVIEWED_TAB = os.getenv("REVIEWED_TAB", "Reviewed").strip() or "Reviewed"
ERROR_TAB = os.getenv("SYNC_ERRORS_TAB", "Sync Errors").strip() or "Sync Errors"
KEY_FILE = os.getenv("GOOGLE_KEY_FILE", "").strip()

SYNC_DAYS = int(os.getenv("SYNC_DAYS", "90"))
MAX_SOFT_DELETE = int(os.getenv("MAX_SOFT_DELETE", "300"))
SQL_CONNECT_TIMEOUT = int(os.getenv("SQL_CONNECT_TIMEOUT", "30"))
SQL_LOCK_TIMEOUT_MS = int(os.getenv("SQL_LOCK_TIMEOUT_MS", "15000"))

if SYNC_DAYS < 0 or MAX_SOFT_DELETE < 0 or SQL_CONNECT_TIMEOUT <= 0 or SQL_LOCK_TIMEOUT_MS < 0:
    raise RuntimeError("Invalid numeric configuration in environment variables.")

TARGET = "dbo.tbl_attendanceSchedDailyApproved"
SHIFT_TABLE = "dbo.CaLamViecNew"
SPECIAL_SHIFT_MARK = "_TX_"
APP_LOCK_RESOURCE = "PMK:attendanceReviewedToSql:dbo.tbl_attendanceSchedDailyApproved"

SHEET_TO_FIELD = {
    "Mã Nhân Viên": "employeeNum",
    "Tên Nhân Viên": "employeeName",
    "Tên Thường gọi": "employeeNickName",
    "Ngày Làm Việc": "attendanceDate",
    "Ca Làm Việc": "shiftAssigned",
    "Cho Phép Vào Sớm": "allowCheckInEarly",
    "Cho Phép Về Trễ": "allowCheckOutLate",
    "Người Cập Nhật": "ReviewedBy",
    "Người Duyệt": "approvedBy",
    "Ghi Chú": "notes",
    "Giờ Bắt Đầu Vào": "shiftStartTime",
    "Giờ Kết Thúc Ca": "shiftEndTime",
    "Ca Phát Sinh": "extraShiftFlag",
}
OPTIONAL_HEADERS = ("Người Duyệt", "Ghi Chú", "Giờ Bắt Đầu Vào", "Giờ Kết Thúc Ca", "Ca Phát Sinh")
DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%Y-%m-%d %H:%M:%S", "%b %d %Y %I:%M%p", "%b %d %Y")
TRUE_WORDS = {"1", "TRUE", "YES", "Y", "X", "CÓ"}
FALSE_WORDS = {"", "0", "FALSE", "NO", "N", "KHÔNG"}
NOT_REVIEWED = {"", "NAN", "NONE", "NULL"}

STAGE_TYPES = {
    "employeeNum": NVARCHAR(50),
    "employeeName": NVARCHAR(255),
    "employeeNickName": NVARCHAR(255),
    "attendanceDate": DATE(),
    "shiftAssigned": NVARCHAR(100),
    "allowCheckInEarly": Boolean(),
    "allowCheckOutLate": Boolean(),
    "approvedBy": NVARCHAR(255),
    "ReviewedBy": NVARCHAR(255),
    "notes": NVARCHAR(1000),
    "extraShiftFlag": Boolean(),
}


def clean_sheet_val(value: object) -> str:
    """Convert a sheet value to trimmed NFC text; 1234.0 becomes '1234'."""
    if value is None:
        return ""
    if isinstance(value, float):
        if math.isnan(value):
            return ""
        if value.is_integer():
            value = int(value)
    return unicodedata.normalize("NFC", str(value)).strip()


def parse_date(value: object) -> date | None:
    """Parse Google Sheets date serials or explicit supported date formats."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if not math.isfinite(float(value)) or not 20000 < value < 80000:
            return None
        try:
            return (datetime(1899, 12, 30) + timedelta(days=float(value))).date()
        except (OverflowError, ValueError):
            return None
    text_value = clean_sheet_val(value)
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text_value, fmt).date()
        except ValueError:
            continue
    return None


def to_bit(value: object) -> int | None:
    """Convert known true/false representations to 1/0; unknown values return None."""
    if isinstance(value, bool):
        return int(value)
    word = clean_sheet_val(value).upper()
    if word in TRUE_WORDS:
        return 1
    if word in FALSE_WORDS:
        return 0
    return None


def with_retry(call, retry_codes=(429, 500, 502, 503), tries: int = 4):
    for attempt in range(1, tries + 1):
        try:
            return call()
        except gspread.exceptions.APIError as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status not in retry_codes or attempt == tries:
                raise
            problem = f"HTTP {status}"
        except requests.exceptions.RequestException as exc:
            if attempt == tries:
                raise
            problem = type(exc).__name__
        wait = 5 * 2 ** (attempt - 1)
        log.warning("Google Sheets: %s; retrying in %ds (%d/%d)", problem, wait, attempt, tries)
        time.sleep(wait)
    raise RuntimeError("Retry loop exited unexpectedly")


def explain_google_error(exc: Exception) -> str:
    response = getattr(exc, "response", None)
    code = getattr(response, "status_code", None)
    message = str(exc)
    if code == 400 and "not supported for this document" in message:
        return "Uploaded .xlsx is not a native Google Sheet; save as Google Sheets and set REVIEW_SHEET_ID."
    if code in (403, 404):
        try:
            who = json.loads(Path(KEY_FILE).read_text(encoding="utf-8"))["client_email"]
        except Exception:
            who = "the service account"
        return f"No access (HTTP {code}). Share the sheet with {who} as Editor."
    return message


def open_sheet():
    if not SPREADSHEET_ID:
        raise RuntimeError("REVIEW_SHEET_ID is not set.")
    key_path = Path(KEY_FILE).expanduser()
    if not key_path.is_file():
        raise RuntimeError(f"GOOGLE_KEY_FILE not found: {key_path}")
    client = gspread.service_account(filename=str(key_path), scopes=["https://www.googleapis.com/auth/spreadsheets"])
    client.set_timeout(60)
    return with_retry(lambda: client.open_by_key(SPREADSHEET_ID))


def read_reviewed(sheet) -> list:
    try:
        ws = sheet.worksheet(REVIEWED_TAB)
    except gspread.WorksheetNotFound as exc:
        tabs = [w.title for w in sheet.worksheets()]
        raise RuntimeError(f"Tab {REVIEWED_TAB!r} not found. Tabs: {tabs}") from exc

    values = with_retry(lambda: ws.get_all_values(value_render_option="UNFORMATTED_VALUE"))
    if not values:
        return []

    header = [clean_sheet_val(h) for h in values[0]]
    wanted = [h for h in SHEET_TO_FIELD if h in header]
    missing = [h for h in SHEET_TO_FIELD if h not in header and h not in OPTIONAL_HEADERS]
    duplicated = [h for h in wanted if header.count(h) > 1]
    if missing or duplicated:
        raise RuntimeError(f"Tab {REVIEWED_TAB!r}: missing {missing}; duplicated {duplicated}.")

    positions = {h: header.index(h) for h in wanted}

    def cell(row, header_name):
        idx = positions.get(header_name)
        return row[idx] if idx is not None and idx < len(row) else ""

    return [
        (row_number, {name: cell(row, name) for name in SHEET_TO_FIELD})
        for row_number, row in enumerate(values[1:], start=2)
        if any(clean_sheet_val(v) for v in row)
    ]


def write_error_tab(sheet, problems: list) -> bool:
    try:
        try:
            ws = sheet.worksheet(ERROR_TAB)
        except gspread.WorksheetNotFound:
            if not problems:
                return True
            ws = sheet.add_worksheet(title=ERROR_TAB, rows=max(200, len(problems) + 10), cols=6)

        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        if problems:
            output = [
                ["Dòng trong tab " + REVIEWED_TAB, "Mã Nhân Viên", "Ngày Làm Việc", "Ca Làm Việc", "Vấn đề", f"Kiểm tra lúc {stamp}"]
            ]
            output.extend([[p["row"], p["emp"], p["day"], p["shift"], p["why"], ""] for p in problems])
        else:
            output = [[f"Không có lỗi (kiểm tra lúc {stamp})"]]

        with_retry(ws.clear)
        with_retry(lambda: ws.update(range_name="A1", values=output, value_input_option="RAW"))
        return True
    except Exception as exc:
        log.exception("Could not update tab %r: %s", ERROR_TAB, str(exc)[:200])
        return False


def parse_rows(rows: list, valid_shifts: set[str], window_all: bool):
    cutoff = None if (window_all or SYNC_DAYS == 0) else date.today() - timedelta(days=SYNC_DAYS)
    good: dict[tuple[str, date, str], dict] = {}
    problems: list[dict] = []
    blocked: set[tuple[str, date]] = set()
    stats = Counter(rows=len(rows))

    for row_number, row in rows:
        reviewer = clean_sheet_val(row["Người Cập Nhật"])
        if reviewer.upper() in NOT_REVIEWED:
            stats["not_reviewed"] += 1
            continue

        employee = clean_sheet_val(row["Mã Nhân Viên"]).upper()
        shift = remove_accents(clean_sheet_val(row["Ca Làm Việc"]).upper())
        day = parse_date(row["Ngày Làm Việc"])

        if day is not None and cutoff is not None and day < cutoff:
            stats["too_old"] += 1
            continue

        if shift.startswith("PHAT_SINH"):
            # Handled separately in parse_extra_rows so regular shifts are never held back by PHAT_SINH errors.
            continue

        early = to_bit(row["Cho Phép Vào Sớm"])
        late = to_bit(row["Cho Phép Về Trễ"])
        reasons = []
        if not employee:
            reasons.append("Thiếu Mã Nhân Viên")
        if day is None:
            reasons.append(f"Ngày không đọc được: {clean_sheet_val(row['Ngày Làm Việc'])!r}")
        if not shift:
            reasons.append("Thiếu Mã Ca Làm Việc")
        elif shift not in valid_shifts:
            reasons.append(f"Ca '{shift}' không có trong danh sách ca (gõ sai?)")
        if early is None or late is None:
            reasons.append("Ô 'Cho Phép Vào Sớm' / 'Cho Phép Về Trễ' phải là TRUE/FALSE (hoặc 1/0)")

        if reasons:
            problems.append(
                {"row": row_number, "emp": employee, "day": str(day or clean_sheet_val(row["Ngày Làm Việc"])), "shift": shift, "why": "; ".join(reasons)}
            )
            if employee and day:
                blocked.add((employee, day))
            stats["invalid_rows"] += 1
            continue

        if SPECIAL_SHIFT_MARK in shift:
            early = late = 1

        key = (employee, day, shift)
        if key in good:
            stats["duplicates"] += 1
            problems.append(
                {"row": row_number, "emp": employee, "day": str(day), "shift": shift, "why": f"Trùng nhân viên/ngày/ca với dòng {good[key]['_row']}; dòng sau được ưu tiên"}
            )
        good[key] = {
            "employeeNum": employee,
            "employeeName": clean_sheet_val(row["Tên Nhân Viên"]),
            "employeeNickName": clean_sheet_val(row["Tên Thường gọi"]),
            "attendanceDate": day,
            "shiftAssigned": shift,
            "allowCheckInEarly": early,
            "allowCheckOutLate": late,
            "approvedBy": clean_sheet_val(row["Người Duyệt"]) or None,
            "ReviewedBy": reviewer,
            "notes": clean_sheet_val(row["Ghi Chú"]) or None,
            "extraShiftFlag": 1 if to_bit(row.get("Ca Phát Sinh", "")) == 1 else 0,
            "_row": row_number,
        }

    for key in [k for k in good if k[:2] in blocked]:
        held = good.pop(key)
        problems.append(
            {"row": held["_row"], "emp": key[0], "day": str(key[1]), "shift": key[2], "why": "Giữ lại vì một dòng khác của cùng nhân viên/ngày bị lỗi"}
        )
        stats["blocked_rows"] += 1

    problems.sort(key=lambda item: item["row"])
    records = [{k: v for k, v in item.items() if k != "_row"} for item in good.values()]
    return pd.DataFrame(records, columns=list(STAGE_TYPES)), problems, stats


def _parse_hhmm(value: object) -> tuple[int, int, int] | None:
    text_val = clean_sheet_val(value)
    if not text_val:
        return None
    parts = text_val.split(":")
    if len(parts) not in (2, 3):
        return None
    try:
        h, m = int(parts[0]), int(parts[1])
        s = int(parts[2]) if len(parts) == 3 else 0
    except ValueError:
        return None
    if not (0 <= h <= 23 and 0 <= m <= 59 and 0 <= s <= 59):
        return None
    return (h, m, s)


def parse_extra_rows(rows: list, window_all: bool) -> tuple[pd.DataFrame, list[dict]]:
    """Parse HR-approved PHAT_SINH rows where Ca Phát Sinh = 1 without blocking scheduled shifts."""
    from datetime import datetime as _dt
    from datetime import time as _time

    cutoff = None if (window_all or SYNC_DAYS == 0) else date.today() - timedelta(days=SYNC_DAYS)
    approved: dict[tuple[str, date, _dt], dict] = {}
    problems: list[dict] = []

    for row_number, row in rows:
        reviewer = clean_sheet_val(row["Người Cập Nhật"])
        if reviewer.upper() in NOT_REVIEWED:
            continue
        shift = remove_accents(clean_sheet_val(row["Ca Làm Việc"]).upper())
        if not shift.startswith("PHAT_SINH"):
            continue
        employee = clean_sheet_val(row["Mã Nhân Viên"]).upper()
        day = parse_date(row["Ngày Làm Việc"])
        if day is not None and cutoff is not None and day < cutoff:
            continue

        flag = to_bit(row.get("Ca Phát Sinh", ""))
        if flag is None:
            problems.append({"row": row_number, "emp": employee, "day": str(day or ""), "shift": shift, "why": "Cột 'Ca Phát Sinh' phải là 1 (duyệt) hoặc 0/trống"})
            continue

        t_in = _parse_hhmm(row.get("Giờ Bắt Đầu Vào", ""))
        t_out = _parse_hhmm(row.get("Giờ Kết Thúc Ca", ""))
        if not employee or day is None or t_in is None or t_out is None:
            if flag == 0:
                continue
            problems.append({"row": row_number, "emp": employee, "day": str(day or ""), "shift": shift, "why": "Ca Phát Sinh thiếu Mã NV, Ngày hoặc Giờ Bắt Đầu/Kết Thúc"})
            continue

        start_dt = _dt.combine(day, _time(*t_in))
        end_dt = _dt.combine(day, _time(*t_out))
        if t_in == t_out:
            if flag == 0:
                continue
            problems.append({"row": row_number, "emp": employee, "day": str(day), "shift": shift, "why": "Ca Phát Sinh có giờ bắt đầu trùng giờ kết thúc"})
            continue
        if end_dt < start_dt:
            end_dt = end_dt + timedelta(days=1)
        if flag == 1 and (end_dt - start_dt).total_seconds() < 1800:
            problems.append({"row": row_number, "emp": employee, "day": str(day), "shift": shift, "why": "Ca Phát Sinh phải từ 30 phút trở lên"})
            continue

        key = (employee, day, start_dt)
        approved[key] = {
            "employeeNum": employee,
            "employeeName": clean_sheet_val(row["Tên Nhân Viên"]),
            "employeeNickName": clean_sheet_val(row["Tên Thường gọi"]),
            "attendanceDate": day,
            "startDate": start_dt,
            "endDate": end_dt,
            "approvedBy": clean_sheet_val(row["Người Duyệt"]) or None,
            "reviewedBy": reviewer,
            "notes": clean_sheet_val(row["Ghi Chú"]) or None,
            "isDeleted": 0 if flag == 1 else 1,
        }

    cols = ["employeeNum", "employeeName", "employeeNickName", "attendanceDate", "startDate", "endDate", "approvedBy", "reviewedBy", "notes", "isDeleted"]
    return pd.DataFrame(list(approved.values()), columns=cols), problems


def load_valid_shifts(engine) -> set[str]:
    query = text(
        f"SELECT LTRIM(RTRIM(UPPER(CaLamViec))) AS name, "  # noqa: S608
        f"CAST(GioVaoLamViec AS TIME) AS dbStart, CAST(GioKetThucLamViec AS TIME) AS dbEnd FROM {SHIFT_TABLE}"
    )
    with engine.connect() as conn:
        records = conn.execute(query).mappings().all()
    if not records:
        raise RuntimeError(f"No shift records found in {SHIFT_TABLE}")

    counts = Counter(remove_accents(row["name"]) for row in records if row["name"])
    duplicates = [name for name, count in counts.items() if count > 1]
    if duplicates:
        raise RuntimeError(f"Duplicate normalized shift codes in {SHIFT_TABLE}: {duplicates[:20]}")

    invalid = [row["name"] for row in records if not row["name"] or row["dbStart"] is None or row["dbEnd"] is None]
    if invalid:
        raise RuntimeError(f"Shift master contains blank codes or missing times: {invalid[:20]}")
    return set(counts)


def build_sql(stage: str, allow_soft_delete: bool) -> str:
    def key(col: str) -> str:
        return f"REPLACE(LTRIM(RTRIM(UPPER(ISNULL({col}, N'')))), N'Đ', N'D')"

    same_day = f"{key('t.employeeNum')} = {key('s.employeeNum')} AND CAST(t.attendanceDate AS DATE) = CAST(s.attendanceDate AS DATE)"
    same_row = f"{same_day} AND {key('t.shiftAssigned')} = {key('s.shiftAssigned')}"
    text_cols = ["employeeName", "employeeNickName", "allowCheckInEarly", "allowCheckOutLate", "approvedBy", "ReviewedBy", "notes", "extraShiftFlag"]
    differs = [
        f"ISNULL(CAST(t.{c} AS NVARCHAR(4000)), N'') <> ISNULL(CAST(s.{c} AS NVARCHAR(4000)), N'')"
        for c in text_cols
    ] + [
        f"ISNULL(CONVERT(VARCHAR(8), t.{tc}, 108), '') <> ISNULL(CONVERT(VARCHAR(8), s.{sc}, 108), '')"
        for tc, sc in (("shiftStartTime", "GioVaoLamViec"), ("shiftEndTime", "GioKetThucLamViec"))
    ]

    delete_sql = (
        f"UPDATE t SET t.IsDeleted = 1 FROM {TARGET} AS t "  # noqa: S608
        f"WHERE ISNULL(t.IsDeleted, 0) = 0 AND EXISTS (SELECT 1 FROM #src AS s WHERE {same_day}) "
        f"AND NOT EXISTS (SELECT 1 FROM #src AS s WHERE {same_row}); SET @deleted = @@ROWCOUNT;"
        if allow_soft_delete
        else "SET @deleted = 0;"
    )

    return f"""
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    DECLARE @deleted INT = 0, @updated INT = 0, @inserted INT = 0, @lockResult INT;

    EXEC @lockResult = sys.sp_getapplock
        @Resource = N'{APP_LOCK_RESOURCE}', @LockMode = 'Exclusive',
        @LockOwner = 'Transaction', @LockTimeout = {SQL_LOCK_TIMEOUT_MS};
    IF @lockResult < 0 THROW 51001, 'Could not obtain attendance synchronization lock.', 1;

    SELECT s.employeeNum, s.employeeName, s.employeeNickName, CAST(s.attendanceDate AS DATE) AS attendanceDate,
           s.shiftAssigned, s.allowCheckInEarly, s.allowCheckOutLate,
           s.approvedBy, s.ReviewedBy, s.notes, ISNULL(s.extraShiftFlag, 0) AS extraShiftFlag,
           CAST(b.GioVaoLamViec AS TIME) AS GioVaoLamViec,
           CAST(b.GioKetThucLamViec AS TIME) AS GioKetThucLamViec
    INTO #src
    FROM dbo.[{stage}] AS s
    JOIN {SHIFT_TABLE} AS b
      ON REPLACE(LTRIM(RTRIM(UPPER(b.CaLamViec))), N'Đ', N'D') = {key('s.shiftAssigned')};

    IF (SELECT COUNT_BIG(*) FROM #src) <> (SELECT COUNT_BIG(*) FROM dbo.[{stage}])
        THROW 51002, 'One or more staged rows do not map to an official shift definition.', 1;

    IF EXISTS (
        SELECT 1 FROM {TARGET} AS t JOIN #src AS s ON {same_row}
        GROUP BY t.employeeNum, CAST(t.attendanceDate AS DATE), {key('t.shiftAssigned')}
        HAVING COUNT_BIG(*) > 1
    )
        THROW 51003, 'Duplicate target rows exist for a staged employee/date/shift.', 1;

    {delete_sql}

    UPDATE t
       SET t.employeeName = s.employeeName, t.employeeNickName = s.employeeNickName,
           t.shiftStartTime = s.GioVaoLamViec, t.shiftEndTime = s.GioKetThucLamViec,
           t.allowCheckInEarly = s.allowCheckInEarly, t.allowCheckOutLate = s.allowCheckOutLate,
           t.approvedBy = s.approvedBy, t.ReviewedBy = s.ReviewedBy, t.notes = s.notes,
           t.extraShiftFlag = s.extraShiftFlag, t.IsDeleted = 0
    FROM {TARGET} AS t JOIN #src AS s ON {same_row}
    WHERE ISNULL(t.IsDeleted, 0) <> 0 OR {' OR '.join(differs)};
    SET @updated = @@ROWCOUNT;

    INSERT INTO {TARGET}
        (employeeNum, employeeName, employeeNickName, shiftStartTime, shiftEndTime,
         allowCheckInEarly, allowCheckOutLate, attendanceDate, shiftAssigned, approvedBy, ReviewedBy, notes, extraShiftFlag, IsDeleted)
    SELECT s.employeeNum, s.employeeName, s.employeeNickName, s.GioVaoLamViec, s.GioKetThucLamViec,
           s.allowCheckInEarly, s.allowCheckOutLate, s.attendanceDate, s.shiftAssigned, s.approvedBy, s.ReviewedBy, s.notes, s.extraShiftFlag, 0
    FROM #src AS s
    WHERE NOT EXISTS (SELECT 1 FROM {TARGET} AS t WITH (UPDLOCK, HOLDLOCK) WHERE {same_row});
    SET @inserted = @@ROWCOUNT;

    DROP TABLE #src;
    DROP TABLE dbo.[{stage}];
    SELECT @deleted AS deleted, @updated AS updated, @inserted AS inserted;
    """  # noqa: S608


def sync_extra_sql(engine, extra_df: pd.DataFrame, *, dry_run: bool) -> int:
    if extra_df.empty or dry_run:
        return 0
    upsert_sql = text("""
        MERGE dbo.tbl_AttendanceExtraShiftApproved AS t
        USING (
            SELECT :employeeNum AS employeeNum, :employeeName AS employeeName, :employeeNickName AS employeeNickName,
                   CAST(:attendanceDate AS DATE) AS attendanceDate, CAST(:startDate AS DATETIME) AS startDate,
                   CAST(:endDate AS DATETIME) AS endDate, :approvedBy AS approvedBy, :reviewedBy AS reviewedBy,
                   :notes AS notes, CAST(:isDeleted AS BIT) AS isDeleted
        ) AS s
        ON LTRIM(RTRIM(UPPER(t.employeeNum))) = LTRIM(RTRIM(UPPER(s.employeeNum)))
           AND t.attendanceDate = s.attendanceDate
           AND t.startDate = s.startDate
        WHEN MATCHED THEN
            UPDATE SET t.endDate = s.endDate, t.approvedBy = s.approvedBy, t.reviewedBy = s.reviewedBy,
                       t.notes = s.notes, t.IsDeleted = s.isDeleted, t.updatedDate = GETDATE()
        WHEN NOT MATCHED AND s.isDeleted = 0 THEN
            INSERT (employeeNum, employeeName, employeeNickName, attendanceDate, startDate, endDate, approvedBy, reviewedBy, notes, IsDeleted)
            VALUES (s.employeeNum, s.employeeName, s.employeeNickName, s.attendanceDate, s.startDate, s.endDate, s.approvedBy, s.reviewedBy, s.notes, 0);
    """)
    with engine.begin() as conn:
        for row in extra_df.to_dict(orient="records"):
            conn.execute(upsert_sql, row)
    return len(extra_df)


def sync_sql(engine, df: pd.DataFrame, *, dry_run: bool, force: bool, allow_soft_delete: bool, start_date_str: str, end_date_str: str, extra_df: pd.DataFrame | None = None) -> dict[str, int]:
    if df.empty and (extra_df is None or extra_df.empty):
        return {"deleted": 0, "updated": 0, "inserted": 0}

    deleted = updated = inserted = 0
    if not df.empty:
        stage = f"stg_attendanceSchedDailyApproved_{uuid.uuid4().hex[:12]}"
        with engine.connect() as conn:
            tx = conn.begin()
            try:
                df.to_sql(stage, conn, schema="dbo", if_exists="fail", index=False, dtype=STAGE_TYPES)
                result = conn.execute(text(build_sql(stage, allow_soft_delete))).mappings().one()
                deleted, updated, inserted = int(result["deleted"]), int(result["updated"]), int(result["inserted"])
                if deleted > MAX_SOFT_DELETE and not force:
                    raise RuntimeError(f"{deleted} shifts would be soft-deleted (limit {MAX_SOFT_DELETE}); rolled back.")
                if dry_run:
                    tx.rollback()
                else:
                    tx.commit()
            except BaseException:
                if tx.is_active:
                    tx.rollback()
                raise

    if extra_df is not None and not extra_df.empty:
        sync_extra_sql(engine, extra_df, dry_run=dry_run)

    if not dry_run:
        try:
            sync_shift_punch_rules(engine)
        except Exception as exc:
            log.warning("Shift punch rules sync skipped (using cached DB rules): %s", exc)
        with engine.connect() as conn:
            conn.execute(
                text("EXEC dbo.usp_RefreshAttendancePayroll @startDate = :s, @endDate = :e, @RunMode = 'FINAL'"),
                {"s": start_date_str, "e": end_date_str},
            )
            conn.commit()
    return {"deleted": deleted, "updated": updated, "inserted": inserted}


def run(args, run_id: int | None, start_date_str: str, end_date_str: str) -> int:
    runlog = RunLog(pg_url(), getattr(args, "schema", "staging"), run_id, target_table=TARGET, script_name=SCRIPT_NAME)
    runlog.start(current_user())
    totals = {"deleted": 0, "updated": 0, "inserted": 0}
    error_msg: str | None = None

    sheet = open_sheet()
    rows = read_reviewed(sheet)
    if not rows:
        runlog.finish(totals, None)
        return 0

    engine = create_mssql_engine(login_timeout=SQL_CONNECT_TIMEOUT, pool_recycle=1800)
    try:
        valid_shifts = load_valid_shifts(engine)
        df, problems, stats = parse_rows(rows, valid_shifts, getattr(args, "all", False))
        extra_df, extra_problems = parse_extra_rows(rows, getattr(args, "all", False))
        problems.extend(extra_problems)
        log.info("Tab %r: source=%d | waiting=%d | invalid=%d | eligible=%d | extra=%d", REVIEWED_TAB, stats["rows"], stats["not_reviewed"], stats["invalid_rows"], len(df), len(extra_df))

        error_tab_ok = True if args.dry_run else write_error_tab(sheet, problems)
        if df.empty and extra_df.empty:
            runlog.finish(totals, "Validation errors, no valid rows synced" if (problems or not error_tab_ok) else None)
            return 2 if (problems or not error_tab_ok) else 0

        counts = sync_sql(engine, df, dry_run=args.dry_run, force=args.force, allow_soft_delete=args.allow_soft_delete, start_date_str=start_date_str, end_date_str=end_date_str, extra_df=extra_df)
        totals.update(counts)
        if problems or not error_tab_ok:
            runlog.finish(totals, "Completed with validation errors")
            return 2
        runlog.finish(totals, None)
        return 0
    except Exception as exc:
        error_msg = str(exc)
        raise
    finally:
        engine.dispose()
        runlog.finish(totals, error_msg)
        if runlog.engine:
            runlog.engine.dispose()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Sync reviewed attendance schedules from Google Sheets to SQL Server")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--allow-soft-delete", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("run_id", nargs="?", type=int)
    parser.add_argument("from_date", nargs="?")
    parser.add_argument("to_date", nargs="?")
    parser.add_argument("schema", nargs="?", default="staging")
    parser.add_argument("log_dir", nargs="?")
    args, _ = parser.parse_known_args(argv)

    logging.basicConfig(level=logging.INFO, stream=sys.stdout, format="%(asctime)s | %(levelname)-7s | %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
    if args.force and not args.allow_soft_delete:
        log.error("--force requires --allow-soft-delete")
        return 2

    yesterday = datetime.now() - timedelta(days=1)
    start_date_str = args.from_date[:10] if args.from_date else yesterday.strftime("%Y-%m-%d")
    end_date_str = args.to_date[:10] if args.to_date else yesterday.strftime("%Y-%m-%d")

    try:
        return run(args, args.run_id, start_date_str, end_date_str)
    except gspread.exceptions.APIError as exc:
        log.error("Google Sheets error: %s", explain_google_error(exc))
        return 1
    except Exception:
        log.exception("Synchronization failed")
        return 1


if __name__ == "__main__":
    sys.exit(main())
