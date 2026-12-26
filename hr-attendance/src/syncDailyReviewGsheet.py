#!/usr/bin/env python3
"""Sync unreviewed schedules to Google Sheets and refresh PRELIM payroll."""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta
from decimal import Decimal
import fcntl
import logging
import os
from pathlib import Path
import re
import sys
import time
import unicodedata

import gspread
import pandas as pd
from sqlalchemy import text

if __package__ is None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.common import RunLog, create_mssql_engine, current_user, load_env, pg_url
from src.syncShiftPunchRules import sync_shift_punch_rules

load_env(__file__)

SCRIPT_DIR = Path(__file__).resolve().parent
LOCK_PATH = SCRIPT_DIR / "syncDailyReviewGsheet.lock"
SCRIPT_NAME = Path(__file__).name
TARGET_TABLE = "tbl_attendanceSchedDailyReview"

SPREADSHEET_ID = os.getenv("REVIEW_SHEET_ID", "").strip()
MAIN_TAB = os.getenv("REVIEW_TAB", "Sheet1")
PRELIM_TAB = os.getenv("PRELIM_TAB", "Prelim Review")
CHECKED_TABS = [tab.strip() for tab in os.getenv("REVIEWED_TABS", "Reviewed").split(",") if tab.strip()]
KEY_FILE = os.getenv("GOOGLE_KEY_FILE", "").strip()

MAX_APPEND = int(os.getenv("MAX_APPEND_ROWS", "2000"))
CHUNK = 500
RETRY_ATTEMPTS = 5
RETRY_DELAY_SECONDS = 3

EXPECTED_HEADERS = [
    "Mã Nhân Viên",
    "Tên Nhân Viên",
    "Tên Thường gọi",
    "Ngày Làm Việc",
    "Thứ",
    "Ca Làm Việc",
    "Giờ Bắt Đầu Vào",
    "Giờ Kết Thúc Ca",
    "Cho Phép Vào Sớm",
    "Cho Phép Về Trễ",
    "Người Duyệt",
    "Người Cập Nhật",
    "Ghi Chú",
    "Ca Phát Sinh",
]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)

# Uses LEFT JOIN NHANVIEN so unmapped nicknames still surface in Review for human correction.
# Note: dayOfWeek is a computed column in SQL Server, so it is omitted from INSERT.
INSERT_SQL = """
WITH CTE_Base AS (
    SELECT
        TRIM(a.employeeNum) AS employeeNum,
        TRIM(ISNULL(nv.TenNhanVien, a.employeeNickName)) AS employeeName,
        TRIM(a.employeeNickName) AS employeeNickName,
        CAST(a.attendanceDate AS DATE) AS attendanceDate,
        TRIM(a.shiftAssigned) AS shiftAssigned,
        CAST(b.GioVaoLamViec AS TIME) AS shiftStartTime,
        CAST(b.GioKetThucLamViec AS TIME) AS shiftEndTime,
        CASE WHEN b.CaLamViec IS NULL THEN 1 ELSE 0 END AS isInvalidShift,
        CASE WHEN nv.MaNhanVien IS NULL THEN 1 ELSE 0 END AS isUnknownEmp,
        DATEADD(MINUTE, DATEDIFF(MINUTE, CAST('00:00:00' AS TIME), ISNULL(CAST(b.GioVaoLamViec AS TIME), '00:00:00')), CAST(CAST(a.attendanceDate AS DATE) AS DATETIME)) AS StartDT,
        CASE WHEN CAST(b.GioKetThucLamViec AS TIME) < CAST(b.GioVaoLamViec AS TIME)
             THEN DATEADD(DAY, 1, DATEADD(MINUTE, DATEDIFF(MINUTE, CAST('00:00:00' AS TIME), CAST(b.GioKetThucLamViec AS TIME)), CAST(CAST(a.attendanceDate AS DATE) AS DATETIME)))
             ELSE DATEADD(MINUTE, DATEDIFF(MINUTE, CAST('00:00:00' AS TIME), ISNULL(CAST(b.GioKetThucLamViec AS TIME), '00:00:00')), CAST(CAST(a.attendanceDate AS DATE) AS DATETIME))
        END AS EndDT
    FROM dbo.tbl_weeklyAttendancePicExtract AS a
    LEFT JOIN dbo.CaLamViecNew AS b
        ON REPLACE(UPPER(TRIM(a.shiftAssigned)), N'Đ', N'D') = REPLACE(UPPER(TRIM(b.CaLamViec)), N'Đ', N'D')
    LEFT JOIN dbo.NHANVIEN AS nv
        ON UPPER(TRIM(nv.MaNhanVien)) = UPPER(TRIM(a.employeeNum))
    WHERE a.attendanceDate >= CAST(:start_date AS DATE)
      AND a.attendanceDate <= CAST(:end_date AS DATE)
      AND a.employeeNum IS NOT NULL
      AND TRIM(a.employeeNum) <> ''
),
CTE_Windowing AS (
    SELECT
        *,
        COUNT(*) OVER(
            PARTITION BY
                employeeNum,
                ISNULL(employeeName, '') COLLATE Latin1_General_BIN,
                ISNULL(employeeNickName, '') COLLATE Latin1_General_BIN,
                attendanceDate
        ) AS totalShifts,
        LAG(EndDT) OVER(
            PARTITION BY
                employeeNum,
                ISNULL(employeeName, '') COLLATE Latin1_General_BIN,
                ISNULL(employeeNickName, '') COLLATE Latin1_General_BIN,
                attendanceDate
            ORDER BY StartDT
        ) AS PrevEndDT,
        LEAD(StartDT) OVER(
            PARTITION BY
                employeeNum,
                ISNULL(employeeName, '') COLLATE Latin1_General_BIN,
                ISNULL(employeeNickName, '') COLLATE Latin1_General_BIN,
                attendanceDate
            ORDER BY StartDT
        ) AS NextStartDT
    FROM CTE_Base
),
CTE_Flags AS (
    SELECT
        employeeNum,
        employeeName,
        employeeNickName,
        attendanceDate,
        shiftAssigned,
        shiftStartTime,
        shiftEndTime,
        CASE
            WHEN isUnknownEmp = 1 THEN N'Không tìm thấy Mã NV trong danh mục'
            WHEN isInvalidShift = 1 THEN N'Mã ca ngoài danh mục'
            WHEN totalShifts > 2 THEN N'Vượt quá 2 ca'
            WHEN totalShifts >= 2 AND (StartDT < PrevEndDT OR EndDT > NextStartDT) THEN N'Trùng giờ ca'
            ELSE NULL
        END AS notes
    FROM CTE_Windowing
)
INSERT INTO dbo.tbl_attendanceSchedDailyReview
(
    employeeNum,
    employeeName,
    employeeNickName,
    attendanceDate,
    shiftAssigned,
    shiftStartTime,
    shiftEndTime,
    notes
)
SELECT
    employeeNum,
    employeeName,
    employeeNickName,
    attendanceDate,
    shiftAssigned,
    shiftStartTime,
    shiftEndTime,
    notes
FROM CTE_Flags f
WHERE NOT EXISTS (
    SELECT 1
    FROM dbo.tbl_attendanceSchedDailyReview AS r
    WHERE UPPER(TRIM(r.employeeNum)) = UPPER(TRIM(f.employeeNum))
      AND UPPER(TRIM(ISNULL(r.employeeName, ''))) COLLATE Latin1_General_BIN = UPPER(TRIM(ISNULL(f.employeeName, ''))) COLLATE Latin1_General_BIN
      AND UPPER(TRIM(ISNULL(r.employeeNickName, ''))) COLLATE Latin1_General_BIN = UPPER(TRIM(ISNULL(f.employeeNickName, ''))) COLLATE Latin1_General_BIN
      AND CAST(r.attendanceDate AS DATE) = CAST(f.attendanceDate AS DATE)
      AND REPLACE(UPPER(TRIM(r.shiftAssigned)), N'Đ', N'D') = REPLACE(UPPER(TRIM(f.shiftAssigned)), N'Đ', N'D')
);
"""

SELECT_SQL = """
WITH CTE_SheetRows AS (
    SELECT
        employeeNum AS [Mã Nhân Viên],
        employeeName AS [Tên Nhân Viên],
        employeeNickName AS [Tên Thường gọi],
        CONVERT(VARCHAR(10), attendanceDate, 23) AS [Ngày Làm Việc],
        dayOfWeek AS [Thứ],
        shiftAssigned AS [Ca Làm Việc],
        CONVERT(VARCHAR(5), shiftStartTime, 108) AS [Giờ Bắt Đầu Vào],
        CONVERT(VARCHAR(5), shiftEndTime, 108) AS [Giờ Kết Thúc Ca],
        allowCheckInEarly AS [Cho Phép Vào Sớm],
        allowCheckOutLate AS [Cho Phép Về Trễ],
        approvedBy AS [Người Duyệt],
        reviewedBy AS [Người Cập Nhật],
        notes AS [Ghi Chú],
        CAST(NULL AS VARCHAR(10)) AS [Ca Phát Sinh]
    FROM dbo.tbl_attendanceSchedDailyReview
    WHERE
        attendanceDate >= CAST(:start_date AS DATE)
        AND attendanceDate <= CAST(:end_date AS DATE)
        AND reviewedBy IS NULL
    UNION ALL
    SELECT
        c.employeeNum AS [Mã Nhân Viên],
        nv.TenNhanVien AS [Tên Nhân Viên],
        nv.TenChamCong AS [Tên Thường gọi],
        CONVERT(VARCHAR(10), c.attendanceDate, 23) AS [Ngày Làm Việc],
        CASE DATEPART(WEEKDAY, c.attendanceDate)
            WHEN 1 THEN N'Chủ nhật' WHEN 2 THEN N'Thứ hai' WHEN 3 THEN N'Thứ ba'
            WHEN 4 THEN N'Thứ tư' WHEN 5 THEN N'Thứ năm' WHEN 6 THEN N'Thứ sáu'
            ELSE N'Thứ bảy' END AS [Thứ],
        'PHAT_SINH_' + REPLACE(CONVERT(VARCHAR(5), CAST(c.clockInDate AS TIME), 108), ':', '') AS [Ca Làm Việc],
        CONVERT(VARCHAR(8), c.clockInDate, 108) AS [Giờ Bắt Đầu Vào],
        CONVERT(VARCHAR(8), c.clockOutDate, 108) AS [Giờ Kết Thúc Ca],
        CAST(1 AS BIT) AS [Cho Phép Vào Sớm],
        CAST(1 AS BIT) AS [Cho Phép Về Trễ],
        CAST(NULL AS NVARCHAR(255)) AS [Người Duyệt],
        CAST(NULL AS NVARCHAR(255)) AS [Người Cập Nhật],
        N'Ca Phát Sinh (' + CAST(c.candidateMinutes AS NVARCHAR(10)) + N'p)' AS [Ghi Chú],
        N'' AS [Ca Phát Sinh]
    FROM dbo.tbl_AttendanceExtraShiftCandidate c
    LEFT JOIN dbo.NHANVIEN nv ON LTRIM(RTRIM(UPPER(nv.MaNhanVien))) = LTRIM(RTRIM(UPPER(c.employeeNum)))
    WHERE c.runMode = 'PRELIM'
      AND c.isPaired = 1
      AND c.attendanceDate >= CAST(:start_date AS DATE)
      AND c.attendanceDate <= CAST(:end_date AS DATE)
)
SELECT *
FROM CTE_SheetRows
ORDER BY
    [Ngày Làm Việc] DESC,
    [Ghi Chú],
    [Tên Nhân Viên] COLLATE Latin1_General_BIN,
    [Tên Thường gọi] COLLATE Latin1_General_BIN,
    [Ca Làm Việc];
"""


def validate_environment() -> None:
    required_sql_vars = ["MSSQL_SERVER", "MSSQL_DB", "MSSQL_USER", "MSSQL_PASSWORD"]
    missing = [var for var in required_sql_vars if not os.getenv(var)]
    if missing:
        raise RuntimeError("Missing required SQL env vars: " + ", ".join(missing))
    if not KEY_FILE or not Path(KEY_FILE).expanduser().is_file():
        raise FileNotFoundError(f"GOOGLE_KEY_FILE not found: {KEY_FILE!r}")
    if not SPREADSHEET_ID or not MAIN_TAB:
        raise RuntimeError("REVIEW_SHEET_ID or REVIEW_TAB is missing.")
    if MAX_APPEND <= 0 or CHUNK <= 0:
        raise ValueError("MAX_APPEND_ROWS and CHUNK must be > 0.")


def norm(value: object) -> str:
    if value is None or pd.isna(value):
        return ""
    text_val = unicodedata.normalize("NFC", str(value).strip())
    return re.sub(r"\s+", " ", text_val).upper()


def norm_date(value: object) -> str:
    if value is None or pd.isna(value):
        return ""
    try:
        parsed = pd.to_datetime(value, errors="coerce")
        return parsed.strftime("%Y-%m-%d") if not pd.isna(parsed) else norm(value)
    except Exception:
        return norm(value)


def make_key(record: dict | pd.Series) -> tuple[str, str, str, str, str]:
    return (
        norm(record.get("Mã Nhân Viên", "")),
        norm(record.get("Tên Nhân Viên", "")),
        norm(record.get("Tên Thường gọi", "")),
        norm_date(record.get("Ngày Làm Việc", "")),
        norm(record.get("Ca Làm Việc", "")),
    )


def to_cell(value: object) -> object:
    if value is None or pd.isna(value):
        return ""
    if isinstance(value, (datetime, pd.Timestamp)):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, Decimal):
        return float(value)
    if hasattr(value, "isoformat") and not isinstance(value, str):
        try:
            return value.isoformat()
        except Exception as exc:
            logger.debug("Could not isoformat %r: %s", value, exc)
    return value


def with_retry(func, *args, **kwargs):
    last_error = None
    for attempt in range(1, RETRY_ATTEMPTS + 1):
        try:
            return func(*args, **kwargs)
        except Exception as exc:
            last_error = exc
            if attempt == RETRY_ATTEMPTS:
                break
            time.sleep(RETRY_DELAY_SECONDS * attempt)
    if last_error is not None:
        raise last_error
    raise RuntimeError("Retry failed without exception")


def open_sheet():
    client = gspread.service_account(filename=str(Path(KEY_FILE).expanduser()))
    return with_retry(client.open_by_key, SPREADSHEET_ID)


def ensure_headers(worksheet, expected_headers: list[str], *, dry_run: bool = False) -> None:
    existing_headers = [str(v).strip() for v in with_retry(worksheet.row_values, 1)]
    if not existing_headers:
        if not dry_run:
            with_retry(worksheet.update, values=[expected_headers], range_name="A1", value_input_option="RAW")
        return
    if existing_headers == expected_headers[:-1]:
        if not dry_run:
            with_retry(worksheet.update, values=[expected_headers], range_name="A1", value_input_option="RAW")
        return
    if existing_headers != expected_headers:
        raise RuntimeError(f"Header mismatch in '{worksheet.title}'.")


def read_tab(spreadsheet, tab_name: str) -> pd.DataFrame:
    try:
        worksheet = with_retry(spreadsheet.worksheet, tab_name)
    except gspread.exceptions.WorksheetNotFound:
        return pd.DataFrame()
    values = with_retry(worksheet.get_all_values)
    if not values or not values[0]:
        return pd.DataFrame()
    headers = [str(h).strip() for h in values[0]]
    rows = [list(r[: len(headers)]) + [""] * (len(headers) - len(r)) for r in values[1:]]
    return pd.DataFrame(rows, columns=headers)


def keys_in(df: pd.DataFrame) -> set[tuple[str, str, str, str, str]]:
    if df is None or df.empty:
        return set()
    return {make_key(row) for _, row in df.iterrows() if any(make_key(row))}


def append_rows_in_chunks(worksheet, rows: list[list[object]]) -> int:
    appended = 0
    for start in range(0, len(rows), CHUNK):
        chunk = rows[start : start + CHUNK]
        with_retry(worksheet.append_rows, chunk, value_input_option="USER_ENTERED")
        appended += len(chunk)
    return appended


def insert_rows_at_top(worksheet, rows: list[list[object]]) -> int:
    if not rows:
        return 0
    with_retry(worksheet.insert_rows, rows, row=2, value_input_option="USER_ENTERED")
    return len(rows)


def sync_prelim_review(engine, spreadsheet, start_date: str, end_date: str) -> int:
    logger.info("--- Starting PRELIM REVIEW (%s to %s) ---", start_date, end_date)
    try:
        try:
            sync_shift_punch_rules(engine)
        except Exception as exc:
            logger.warning("Shift punch rules sync skipped (using cached DB rules): %s", exc)
        with engine.begin() as conn:
            conn.execute(
                text("EXEC dbo.usp_RefreshAttendancePayroll @startDate = :s, @endDate = :e, @RunMode = 'PRELIM'"),
                {"s": start_date, "e": end_date},
            )
            all_prelim_data = []
            columns: list[str] = []
            date_list = pd.date_range(start=start_date, end=end_date).strftime("%Y-%m-%d").tolist()[::-1]
            for dt in date_list:
                result = conn.execute(
                    text("EXEC dbo.usp_GetAttendanceReport @ReportDate = :dt, @RunMode = 'PRELIM'"),
                    {"dt": dt},
                )
                if not columns:
                    columns = list(result.keys())
                all_prelim_data.extend(result.fetchall())

        if not all_prelim_data:
            return 0

        prelim_df = pd.DataFrame(all_prelim_data, columns=columns)
        try:
            ws = with_retry(spreadsheet.worksheet, PRELIM_TAB)
        except gspread.exceptions.WorksheetNotFound:
            logger.warning("Tab '%s' not found.", PRELIM_TAB)
            return 0

        with_retry(ws.clear)
        headers = list(prelim_df.columns)
        rows_to_insert = [headers] + [[to_cell(row.get(col, "")) for col in headers] for _, row in prelim_df.iterrows()]
        written = append_rows_in_chunks(ws, rows_to_insert) - 1
        logger.info("PRELIM REVIEW synced %d row(s) to '%s'.", written, PRELIM_TAB)
        return written
    except Exception as exc:
        logger.error("PRELIM sync error (continuing): %s", exc)
        return 0


def run(args, start_date_str: str, end_date_str: str) -> None:
    validate_environment()
    engine = create_mssql_engine(pool_recycle=1800)
    runlog = RunLog(pg_url(), args.schema, args.run_id, target_table=TARGET_TABLE, script_name=SCRIPT_NAME)
    runlog.start(current_user())
    totals = {"INSERT": 0, "UPDATE": 0, "DELETE": 0}
    error = None

    try:
        if not args.dry_run:
            with engine.begin() as conn:
                totals["INSERT"] = conn.execute(
                    text(INSERT_SQL), {"start_date": start_date_str, "end_date": end_date_str}
                ).rowcount

        df = pd.read_sql_query(text(SELECT_SQL), engine, params={"start_date": start_date_str, "end_date": end_date_str})
        if list(df.columns) != EXPECTED_HEADERS:
            raise RuntimeError("SQL result columns mismatch.")

        spreadsheet = open_sheet()
        main_ws = with_retry(spreadsheet.worksheet, MAIN_TAB)
        ensure_headers(main_ws, EXPECTED_HEADERS, dry_run=args.dry_run)

        if not df.empty:
            df["_dedupe_key"] = df.apply(make_key, axis=1)
            df = df.drop_duplicates(subset=["_dedupe_key"], keep="first").drop(columns=["_dedupe_key"])

            existing_keys = keys_in(read_tab(spreadsheet, MAIN_TAB))
            for tab_name in CHECKED_TABS:
                if tab_name != MAIN_TAB:
                    existing_keys.update(keys_in(read_tab(spreadsheet, tab_name)))

            fresh_df = df.loc[~df.apply(lambda row: make_key(row) in existing_keys, axis=1)].copy()
            if not fresh_df.empty and not args.dry_run:
                rows_to_insert = [[to_cell(r[c]) for c in EXPECTED_HEADERS] for _, r in fresh_df.iterrows()]
                totals["UPDATE"] = insert_rows_at_top(main_ws, rows_to_insert)

        if not args.dry_run:
            prelim_rows = sync_prelim_review(engine, spreadsheet, start_date_str, end_date_str)
            logger.info(
                "Workflow done | main_inserted=%d main_sheet_added=%d prelim_rows=%d",
                totals["INSERT"],
                totals["UPDATE"],
                prelim_rows,
            )
    except Exception as exc:
        error = str(exc)
        logger.error("Error during execution: %s", error)
        raise
    finally:
        runlog.finish(totals, error)
        engine.dispose()
        if runlog.engine:
            runlog.engine.dispose()


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Daily attendance review sync")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("run_id", nargs="?", type=int)
    parser.add_argument("from_date", nargs="?")
    parser.add_argument("to_date", nargs="?")
    parser.add_argument("schema", nargs="?", default="staging")
    parser.add_argument("log_dir", nargs="?")
    args, _ = parser.parse_known_args(argv)
    return args


def main(argv=None) -> int:
    args = parse_args(argv)
    yesterday = datetime.now() - timedelta(days=1)
    start_date_str = args.from_date[:10] if args.from_date else yesterday.strftime("%Y-%m-%d")
    end_date_str = args.to_date[:10] if args.to_date else yesterday.strftime("%Y-%m-%d")

    try:
        with open(LOCK_PATH, "w", encoding="utf-8") as lock_file:
            try:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return 1
            logger.info("Starting workflow. Run ID: %s | Window: %s .. %s", args.run_id, start_date_str, end_date_str)
            run(args, start_date_str, end_date_str)
            return 0
    except KeyboardInterrupt:
        return 130
    except Exception:
        logger.exception("Workflow failed")
        return 1


if __name__ == "__main__":
    sys.exit(main())
