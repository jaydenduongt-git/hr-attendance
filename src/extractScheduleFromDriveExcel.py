#!/usr/bin/env python3
"""Direct Google Drive Excel schedule extractor (zero OCR, read-only shadow mode).

Rules enforced:
1. STRICT single-folder boundary: lists ONLY direct children of the configured Drive folder ID.
   Never opens subfolders, never follows shortcuts, never hardcodes file IDs.
2. Mixed date handling: accepts real Excel dates, serial numbers, dd/mm/yyyy, and mm/dd/yyyy.
   Solves all 7 day columns together against weekday labels + consecutive 7-day sequence + week number.
   Fails closed if 0 or >1 interpretations match.
3. Exact Vietnamese UTF-8 fidelity: normalizes with Unicode NFC, never strips diacritics for matching.
4. Supports both live PMK Excel layouts discovered in Drive folder:
   - `multi_week_horizontal` (e.g. BH schedule tab 'Lich' with side-by-side week blocks)
   - `branch_tabs` (e.g. Tuan_52.xlsx with one tab per branch)
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import date, datetime, timedelta
import hashlib
import json
import logging
import os
from pathlib import Path
import re
from typing import Any
import unicodedata
import urllib.parse
import urllib.request

from dotenv import load_dotenv
from google.auth.transport.requests import Request
from google.oauth2 import service_account
import openpyxl
import pandas as pd

from src.common import make_lookup_key

log = logging.getLogger("hr_attendance.drive_excel")

BRANCH_LABELS = {
    "BH_ALL": "TỔNG HỢP",
    "BVB": "BVB",
    "TC4": "CN TC4",
    "TU": "CN TÂN UYÊN",
    "DĨ AN": "CN DĨ AN",
}

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
XLSM_MIME = "application/vnd.ms-excel.sheet.macroEnabled.12"
GSHEET_MIME = "application/vnd.google-apps.spreadsheet"
ALLOWED_MIMES = frozenset({XLSX_MIME, XLSM_MIME, GSHEET_MIME})

EXCEL_EPOCH = date(1899, 12, 30)
WEEK_RE = re.compile(r"TU[ẦA]N\s*(\d{1,2})", re.I)
SHIFT_CODE_RE = re.compile(r"^CN\d+(?:_[A-Za-zĐđ0-9]+)+$")
TEXT_DATE_RE = re.compile(r"^\s*(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})\s*$")
MULTI_EMP_SPLIT_RE = re.compile(r"[\n,;+/]+")

WEEKDAY_MAP = {
    "THU 2": 0,
    "THỨ 2": 0,
    "T2": 0,
    "THU 3": 1,
    "THỨ 3": 1,
    "T3": 1,
    "THU 4": 2,
    "THỨ 4": 2,
    "T4": 2,
    "THU 5": 3,
    "THỨ 5": 3,
    "T5": 3,
    "THU 6": 4,
    "THỨ 6": 4,
    "T6": 4,
    "THU 7": 5,
    "THỨ 7": 5,
    "T7": 5,
    "CHU NHAT": 6,
    "CHỦ NHẬT": 6,
    "CN": 6,
}


class DateAmbiguityError(ValueError):
    """Raised when a 7-day header cannot be resolved unambiguously."""


class LayoutError(ValueError):
    """Raised when a workbook/tab layout cannot be parsed fail-closed."""


@dataclass(frozen=True)
class ScheduleRow:
    source_file: str
    tab_name: str
    branch: str
    week: int
    work_date: str
    weekday: str
    work_position: str
    shift_code: str
    work_hours: str
    break_minutes: int | None
    employee_raw: str
    employee_key: str
    was_merged: bool = False


def nfc_clean(value: Any) -> str:
    """Normalize text to Unicode NFC and collapse internal/outer spaces (preserves accents)."""
    if value is None:
        return ""
    text = unicodedata.normalize("NFC", str(value))
    return re.sub(r"[ \t]+", " ", text).strip()


def lookup_key(name: str) -> str:
    """Delegate directly to canonical src.common.make_lookup_key (preserves Vietnamese diacritics)."""
    return make_lookup_key(nfc_clean(name))


def _parse_weekday(label: Any) -> int | None:
    key = lookup_key(label)
    return WEEKDAY_MAP.get(key)


def _try_parse_text_dates(raw_values: list[str], order: str) -> list[date] | None:
    out: list[date] = []
    for raw in raw_values:
        m = TEXT_DATE_RE.match(raw)
        if not m:
            return None
        a, b, yr = int(m.group(1)), int(m.group(2)), int(m.group(3))
        day, month = (a, b) if order == "DMY" else (b, a)
        try:
            out.append(date(yr, month, day))
        except ValueError:
            return None
    return out


def _is_consecutive_week(
    dates: list[date],
    weekdays: list[int] | None,
    target_week: int | None,
    target_year: int | None = None,
) -> bool:
    if len(dates) != 7:
        return False
    for idx in range(1, 7):
        if dates[idx] - dates[idx - 1] != timedelta(days=1):
            return False
    if dates[0].weekday() != 0:
        return False
    if weekdays is not None and any(dates[i].weekday() != weekdays[i] for i in range(7)):
        return False
    iso = dates[0].isocalendar()
    if target_week is not None and iso.week != target_week:
        return False
    if target_year is not None and iso.year != target_year:
        return False
    return True


def resolve_week_dates(
    raw_dates: list[Any],
    raw_weekdays: list[Any] | None = None,
    *,
    target_week: int | None = None,
    target_year: int | None = None,
) -> tuple[list[date], str]:
    """Resolve 7 header date cells (Excel date, serial number, dd/mm/yyyy, or mm/dd/yyyy).

    Returns (dates, format_used) or raises DateAmbiguityError when ambiguous/invalid.
    """
    if len(raw_dates) != 7:
        raise DateAmbiguityError(f"Expected 7 date cells, got {len(raw_dates)}")

    weekdays: list[int] | None = None
    if raw_weekdays is not None:
        if len(raw_weekdays) != 7:
            raise DateAmbiguityError(f"Expected 7 weekday labels, got {len(raw_weekdays)}")
        parsed_wd = [_parse_weekday(v) for v in raw_weekdays]
        if all(w is not None for w in parsed_wd):
            weekdays = [int(w) for w in parsed_wd if w is not None]

    # Case 1: real Excel datetime / date / serial numbers
    direct: list[date] = []
    all_direct = True
    for v in raw_dates:
        if isinstance(v, datetime):
            direct.append(v.date())
        elif isinstance(v, date):
            direct.append(v)
        elif isinstance(v, (int, float)) and 35000 <= float(v) <= 75000:
            direct.append(EXCEL_EPOCH + timedelta(days=int(round(float(v)))))
        else:
            all_direct = False
            break
    if all_direct:
        if not _is_consecutive_week(direct, weekdays, target_week, target_year):
            raise DateAmbiguityError(
                f"Excel dates do not match consecutive Mon-Sun week {target_week} (year={target_year}): {direct}"
            )
        return direct, "EXCEL_DATE"

    # Case 2: text dates (solve dd/mm/yyyy vs mm/dd/yyyy across all 7 cells together)
    texts = [nfc_clean(v) for v in raw_dates]
    valid: list[tuple[str, list[date]]] = []
    for order in ("DMY", "MDY"):
        cand = _try_parse_text_dates(texts, order)
        if cand is not None and _is_consecutive_week(cand, weekdays, target_week, target_year):
            valid.append((order, cand))

    if len(valid) == 1:
        return valid[0][1], valid[0][0]
    if len(valid) == 0:
        raise DateAmbiguityError(f"No valid DMY/MDY interpretation for {texts} (week={target_week})")
    raise DateAmbiguityError(f"Ambiguous DMY vs MDY for {texts} (week={target_week})")


def _expand_grid(ws: openpyxl.worksheet.worksheet.Worksheet) -> tuple[list[list[Any]], set[tuple[int, int]]]:
    """Read worksheet into 0-indexed matrix with merged_cells.ranges expanded."""
    max_r, max_c = ws.max_row, ws.max_column
    grid: list[list[Any]] = [
        [ws.cell(r, c).value for c in range(1, max_c + 1)]
        for r in range(1, max_r + 1)
    ]
    merged_cells: set[tuple[int, int]] = set()
    for rng in ws.merged_cells.ranges:
        anchor_val = grid[rng.min_row - 1][rng.min_col - 1]
        for r in range(rng.min_row - 1, rng.max_row):
            for c in range(rng.min_col - 1, rng.max_col):
                if r != rng.min_row - 1 or c != rng.min_col - 1:
                    grid[r][c] = anchor_val
                    merged_cells.add((r, c))
    return grid, merged_cells


def _parse_break_minutes(raw: Any) -> int | None:
    txt = nfc_clean(raw)
    if not txt:
        return None
    m = re.search(r"(\d+)", txt)
    return int(m.group(1)) if m else None


def _split_shift_pairs(raw_shift: Any, raw_hours: Any) -> list[tuple[str, str]]:
    """Split multi-line shift code and hour cells cleanly (e.g. CN2_KH_Ca1\\nCN2_KH_Ca2)."""
    shifts = [nfc_clean(s) for s in str(raw_shift or "").splitlines() if nfc_clean(s)]
    hours = [nfc_clean(h) for h in str(raw_hours or "").splitlines() if nfc_clean(h)]
    if not shifts:
        return []
    if len(hours) == len(shifts):
        return list(zip(shifts, hours, strict=True))
    joined_hours = " ".join(hours)
    return [(s, joined_hours) for s in shifts]


def _split_employees(raw_cell: Any) -> list[str]:
    if raw_cell is None:
        return []
    text = unicodedata.normalize("NFC", str(raw_cell))
    return [nfc_clean(part) for part in MULTI_EMP_SPLIT_RE.split(text) if nfc_clean(part)]


def _extract_rows_from_block(
    *,
    grid: list[list[Any]],
    merged_cells: set[tuple[int, int]],
    source_file: str,
    tab_name: str,
    branch: str,
    week: int,
    dates: list[date],
    weekdays: list[str],
    start_row: int,
    pos_col: int,
    shift_col: int,
    hours_col: int,
    break_col: int | None,
    day_start_col: int,
    stop_at_blank: bool = False,
) -> list[ScheduleRow]:
    rows: list[ScheduleRow] = []
    seen_shift = False
    for r in range(start_row, len(grid)):
        row = grid[r]
        if shift_col >= len(row):
            if stop_at_blank and seen_shift:
                break
            continue
        raw_shift = row[shift_col]
        shift_pairs = _split_shift_pairs(raw_shift, row[hours_col] if hours_col < len(row) else "")
        if not shift_pairs:
            if stop_at_blank and seen_shift:
                break
            continue
        if not all(SHIFT_CODE_RE.match(sc) for sc, _ in shift_pairs):
            if stop_at_blank and seen_shift:
                break
            continue
        seen_shift = True
        pos = nfc_clean(row[pos_col]) if pos_col < len(row) else ""
        brk = _parse_break_minutes(row[break_col]) if (break_col is not None and break_col < len(row)) else None
        for d_idx in range(7):
            c = day_start_col + d_idx
            if c >= len(row):
                continue
            emps = _split_employees(row[c])
            was_merged = (r, c) in merged_cells
            for emp in emps:
                for sc, hrs in shift_pairs:
                    rows.append(
                        ScheduleRow(
                            source_file=source_file,
                            tab_name=tab_name,
                            branch=branch,
                            week=week,
                            work_date=dates[d_idx].isoformat(),
                            weekday=weekdays[d_idx],
                            work_position=pos,
                            shift_code=sc,
                            work_hours=hrs,
                            break_minutes=brk,
                            employee_raw=emp,
                            employee_key=lookup_key(emp),
                            was_merged=was_merged,
                        )
                    )
    return rows


def parse_branch_tab(
    ws: openpyxl.worksheet.worksheet.Worksheet,
    *,
    source_file: str,
    target_week: int,
    target_year: int | None = None,
) -> tuple[list[ScheduleRow], str] | None:
    """Parse a single-branch weekly tab (layout: Tuan_52.xlsx)."""
    if ws.max_row < 5 or ws.max_column < 10:
        return None
    grid, merged = _expand_grid(ws)
    title = " ".join(nfc_clean(c) for c in grid[1][:6] if nfc_clean(c))
    m_week = WEEK_RE.search(title)
    if not m_week:
        return None
    tab_week = int(m_week.group(1))
    if tab_week != target_week:
        return None

    # Locate the 7 date cells (cols E..K => index 4..10) on R3 (index 2) and weekdays on R4 (index 3)
    raw_dates = [grid[2][c] if c < len(grid[2]) else None for c in range(4, 11)]
    raw_wd = [grid[3][c] if c < len(grid[3]) else None for c in range(4, 11)]
    dates, fmt = resolve_week_dates(raw_dates, raw_wd, target_week=target_week, target_year=target_year)
    weekdays = [nfc_clean(w) for w in raw_wd]
    branch = nfc_clean(ws.title)
    rows = _extract_rows_from_block(
        grid=grid,
        merged_cells=merged,
        source_file=source_file,
        tab_name=ws.title,
        branch=branch,
        week=tab_week,
        dates=dates,
        weekdays=weekdays,
        start_row=4,
        pos_col=1,
        shift_col=2,
        hours_col=3,
        break_col=None,
        day_start_col=4,
    )
    return rows, fmt


def parse_multi_week_tab(
    ws: openpyxl.worksheet.worksheet.Worksheet,
    *,
    source_file: str,
    target_week: int,
    target_year: int | None = None,
) -> tuple[list[ScheduleRow], str] | None:
    """Parse a horizontal multi-week tab (layout: BH schedule tab 'Lich')."""
    if ws.max_row < 4 or ws.max_column < 11:
        return None
    grid, merged = _expand_grid(ws)
    matches: list[tuple[list[ScheduleRow], str]] = []
    for c in range(len(grid[2]) - 10):
        header_label = nfc_clean(grid[2][c])
        m_week = WEEK_RE.match(header_label)
        if not m_week:
            continue
        if int(m_week.group(1)) != target_week:
            continue
        # Dynamically locate 'Thứ 2' right after column c (some weeks omit 'Nghỉ ca' column).
        day_col: int | None = None
        break_col: int | None = None
        for offset in range(2, 6):
            if c + offset + 6 >= len(grid[2]):
                break
            lbl = _parse_weekday(grid[2][c + offset])
            if lbl == 0:
                day_col = c + offset
                break
            if "NGHỈ" in lookup_key(grid[2][c + offset]):
                break_col = c + offset
        if day_col is None:
            raise LayoutError(f"Could not locate 'Thứ 2' header in week {target_week} block at col {c + 1} ({ws.title!r})")
        raw_dates = [grid[1][day_col + i] for i in range(7)]
        raw_wd = [grid[2][day_col + i] for i in range(7)]
        dates, fmt = resolve_week_dates(raw_dates, raw_wd, target_week=target_week, target_year=target_year)
        weekdays = [nfc_clean(w) for w in raw_wd]
        rows = _extract_rows_from_block(
            grid=grid,
            merged_cells=merged,
            source_file=source_file,
            tab_name=ws.title,
            branch="BH_ALL",
            week=target_week,
            dates=dates,
            weekdays=weekdays,
            start_row=3,
            pos_col=c,
            shift_col=c + 1,
            hours_col=c + 2,
            break_col=break_col,
            day_start_col=day_col,
            stop_at_blank=True,
        )
        matches.append((rows, fmt))
    if len(matches) == 0:
        return None
    if len(matches) > 1:
        raise LayoutError(f"Multiple week {target_week} blocks found in tab {ws.title!r}")
    return matches[0]


def detect_duplicate_sources(meta: list[dict[str, Any]]) -> None:
    """Fail closed if two different files/tabs provide the same (branch, iso_year, week)."""
    seen: dict[tuple[str, int, int], str] = {}
    for m in meta:
        key = (str(m["branch"]), int(m["iso_year"]), int(m["week"]))
        origin = f"{m['file']}#{m['tab']}"
        if key in seen:
            raise LayoutError(
                f"Duplicate schedule for branch={key[0]} iso_year={key[1]} week={key[2]}: "
                f"{seen[key]} vs {origin}"
            )
        seen[key] = origin


def parse_workbook(
    path: Path,
    *,
    target_week: int,
    target_year: int | None = None,
    source_file: str | None = None,
) -> tuple[list[ScheduleRow], list[dict[str, Any]]]:
    """Parse all matching week tabs in an Excel workbook using fail-closed rules."""
    wb = openpyxl.load_workbook(path, data_only=True)
    src_name = source_file or path.name
    all_rows: list[ScheduleRow] = []
    meta: list[dict[str, Any]] = []
    for name in wb.sheetnames:
        ws = wb[name]
        parsed = parse_branch_tab(ws, source_file=src_name, target_week=target_week, target_year=target_year)
        layout = "branch_tabs"
        if parsed is None:
            parsed = parse_multi_week_tab(ws, source_file=src_name, target_week=target_week, target_year=target_year)
            layout = "multi_week_horizontal"
        if parsed is not None:
            rows, fmt = parsed
            all_rows.extend(rows)
            branch = rows[0].branch if rows else nfc_clean(name)
            iso_yr = date.fromisoformat(rows[0].work_date).isocalendar().year if rows else (target_year or 0)
            meta.append(
                {
                    "file": src_name,
                    "tab": name,
                    "branch": branch,
                    "iso_year": iso_yr,
                    "week": target_week,
                    "layout": layout,
                    "date_format": fmt,
                    "rows": len(rows),
                }
            )
    return all_rows, meta


def list_direct_excel_files(folder_id: str, key_file: Path) -> tuple[list[dict[str, Any]], str]:
    """List ONLY direct Excel/Sheets children of `folder_id` across all pages (zero subfolders/shortcuts)."""
    creds = service_account.Credentials.from_service_account_file(
        str(key_file),
        scopes=["https://www.googleapis.com/auth/drive.readonly"],
    )
    creds.refresh(Request())
    q = f"'{folder_id}' in parents and trashed = false"
    excel_files: list[dict[str, Any]] = []
    page_token: str | None = None
    while True:
        query_params: dict[str, str | int] = {
            "q": q,
            "fields": "nextPageToken,files(id,name,mimeType,size,md5Checksum,modifiedTime)",
            "pageSize": 100,
            "supportsAllDrives": "true",
            "includeItemsFromAllDrives": "true",
        }
        if page_token:
            query_params["pageToken"] = page_token
        params = urllib.parse.urlencode(query_params)
        req = urllib.request.Request(  # noqa: S310
            f"https://www.googleapis.com/drive/v3/files?{params}",
            headers={"Authorization": f"Bearer {creds.token}"},
        )
        with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310
            data = json.loads(resp.read().decode("utf-8"))
        for f in data.get("files", []):
            if f.get("mimeType") in ALLOWED_MIMES:
                excel_files.append(f)
        page_token = data.get("nextPageToken")
        if not page_token:
            break
    return sorted(excel_files, key=lambda x: str(x.get("name", ""))), str(creds.token)


def download_drive_excel(file_meta: dict[str, Any], token: str, dest_dir: Path) -> Path:
    """Download an Excel file (or export Google Sheet as xlsx) atomically with MD5 verification."""
    fid = str(file_meta["id"])
    mime = str(file_meta.get("mimeType", ""))
    dest_dir.mkdir(parents=True, exist_ok=True)
    safe_name = re.sub(r"[^\w.\- ()]", "_", str(file_meta.get("name", fid)))
    if mime == GSHEET_MIME:
        url = f"https://www.googleapis.com/drive/v3/files/{fid}/export?mimeType={urllib.parse.quote(XLSX_MIME)}"
        if not safe_name.endswith(".xlsx"):
            safe_name += ".xlsx"
    else:
        url = f"https://www.googleapis.com/drive/v3/files/{fid}?alt=media&supportsAllDrives=true"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})  # noqa: S310
    with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310
        payload = resp.read()
    want_md5 = file_meta.get("md5Checksum")
    if want_md5 and mime != GSHEET_MIME:
        got_md5 = hashlib.md5(payload).hexdigest()  # noqa: S324 - Drive API uses MD5 checksum
        if got_md5 != want_md5:
            raise LayoutError(f"MD5 mismatch for {safe_name}: got={got_md5} want={want_md5}")
    dest = dest_dir / safe_name
    tmp = dest.with_suffix(dest.suffix + ".part")
    tmp.write_bytes(payload)
    os.replace(tmp, dest)
    return dest


def rows_to_dataframe(
    rows: list[ScheduleRow],
    nick_to_id: dict[str, str],
    id_to_nick: dict[str, str],
    *,
    executed_by: str = "drive_excel",
) -> tuple[pd.DataFrame, list[str]]:
    """Map parsed ScheduleRows into the exact CSV_COLS schema used by tbl_weeklyAttendancePicExtract."""
    records: list[dict[str, Any]] = []
    unresolved: list[str] = []
    seen_unresolved: set[str] = set()
    for r in rows:
        emp_num = nick_to_id.get(r.employee_key, "")
        if emp_num:
            nick_display = id_to_nick.get(emp_num, r.employee_raw)
        else:
            nick_display = r.employee_raw
            marker = f"{r.branch}:{r.work_date}:{r.employee_raw}"
            if marker not in seen_unresolved:
                seen_unresolved.add(marker)
                unresolved.append(marker)
        branch_label = BRANCH_LABELS.get(r.branch, r.branch)
        records.append(
            {
                "attendanceDate": r.work_date,
                "employeeNum": emp_num or r.employee_raw,
                "employeeNickName": nick_display,
                "week": r.week,
                "workPosition": r.work_position,
                "shiftAssigned": r.shift_code,
                "branch": branch_label,
                "extractedPicName": f"{r.source_file}#{nfc_clean(r.tab_name)}",
                "executedBy": executed_by,
                "workPeriod": r.work_hours,
                "breakDuration": r.break_minutes,
            }
        )
    df = pd.DataFrame(records)
    if not df.empty:
        df = df.drop_duplicates(subset=["attendanceDate", "employeeNum", "shiftAssigned"], keep="last").reset_index(drop=True)
    return df, unresolved


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Direct Drive Excel weekly schedule extractor.")
    parser.add_argument("--folder-id", default="12aCH0qmp8NdWBIW-1n1vwaljFbec_P10")
    parser.add_argument("--week", type=int, default=None, help="Target ISO week number (defaults to current ISO week).")
    parser.add_argument("--year", type=int, default=None, help="Target ISO year (defaults to current ISO year when --week omitted).")
    parser.add_argument("--local-dir", type=Path, default=None, help="Parse already-downloaded local xlsx files instead of Drive.")
    parser.add_argument("--download-dir", type=Path, default=Path("logs/drive_excel_cache"))
    parser.add_argument("--env-file", type=Path, default=Path("msSQL.env"))
    parser.add_argument("--list-only", action="store_true", help="List Excel files in the Drive folder and exit.")
    parser.add_argument("--write-db", action="store_true", help="Load mapped rows into SQL Server dbo.tbl_weeklyAttendancePicExtract.")
    parser.add_argument("--map-employees", action="store_true", help="Map nicknames using Google Sheets EMP_SHEET_ID.")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)-7s | %(message)s", datefmt="%H:%M:%S")
    if args.env_file.is_file():
        load_dotenv(args.env_file)

    today_iso = date.today().isocalendar()
    target_week = args.week if args.week is not None else today_iso.week
    target_year = args.year if args.year is not None else (today_iso.year if args.week is None else None)

    paths: list[tuple[Path, str]] = []
    if args.local_dir is not None:
        for p in sorted(args.local_dir.glob("*.xls*")):
            paths.append((p, p.name))
    else:
        key_file = Path(os.environ["GOOGLE_KEY_FILE"]).expanduser()
        files, token = list_direct_excel_files(args.folder_id, key_file)
        log.info("Found %d Excel file(s) directly in folder %s (subfolders ignored).", len(files), args.folder_id)
        for f in files:
            log.info("  - %s | md5=%s | mod=%s", f.get("name"), f.get("md5Checksum"), f.get("modifiedTime"))
        if args.list_only:
            return 0
        for f in files:
            local_path = download_drive_excel(f, token, args.download_dir)
            paths.append((local_path, str(f.get("name", local_path.name))))

    all_rows: list[ScheduleRow] = []
    all_meta: list[dict[str, Any]] = []
    for path, src_name in paths:
        rows, meta = parse_workbook(path, target_week=target_week, target_year=target_year, source_file=src_name)
        all_rows.extend(rows)
        all_meta.extend(meta)

    detect_duplicate_sources(all_meta)

    for m in all_meta:
        log.info("PARSED %s [%s] layout=%s date_fmt=%s rows=%d", m["file"], m["tab"], m["layout"], m["date_format"], m["rows"])

    if not args.map_employees and not args.write_db:
        log.info("TOTAL shadow rows extracted for Week %d: %d (0 SQL writes, $0.00 AI cost)", target_week, len(all_rows))
        return 0

    from src.common import create_mssql_engine
    from src.extractScheduleFromPic import load_employee_mapping, load_sqlserver

    nick_to_id, id_to_nick = load_employee_mapping(os.environ["EMP_SHEET_ID"], os.environ["GOOGLE_KEY_FILE"])
    user = os.getenv("EXECUTED_BY", "drive_excel")
    df, unresolved = rows_to_dataframe(all_rows, nick_to_id, id_to_nick, executed_by=user)
    if unresolved:
        log.warning("Unresolved nickname(s) (%d cell(s), kept raw): %s", len(unresolved), ", ".join(unresolved[:12]))
    log.info("Mapped %d unique row(s) for Week %d (unresolved=%d).", len(df), target_week, len(unresolved))

    if not args.write_db:
        log.info("DRY-RUN complete: 0 SQL writes, $0.00 AI cost.")
        return 0

    engine = create_mssql_engine()
    try:
        for pic_name, sub_df in df.groupby("extractedPicName", sort=True):
            counts = load_sqlserver(engine, sub_df.reset_index(drop=True), str(pic_name), guard=0.5)
            log.info("LOADED %s: %d rows | %s", pic_name, len(sub_df), dict(counts))
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
