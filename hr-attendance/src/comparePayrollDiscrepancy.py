#!/usr/bin/env python3
"""Generate PMK HR vs SQL attendance discrepancy report in the canonical 'Chi Tiết Sai Lệch' format."""
from __future__ import annotations

import argparse
import calendar
from datetime import date, datetime, timedelta
import logging
from pathlib import Path
import re
import sys
from zoneinfo import ZoneInfo

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
import pandas as pd
from sqlalchemy import text

if __package__ is None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.common import create_mssql_engine, load_env

load_env(__file__)
log = logging.getLogger("comparePayrollDiscrepancy")

HDR_FILL = PatternFill("solid", fgColor="1B4332")
WHITE_FILL = PatternFill("solid", fgColor="FFFFFF")
ZEBRA_FILL = PatternFill("solid", fgColor="F3F4F6")
HDR_FONT = Font(name="Arial", size=10, bold=True, color="FFFFFF")
TITLE_FONT = Font(name="Arial", size=13, bold=True, color="1B4332")
SUB_FONT = Font(name="Arial", size=9, italic=True, color="4B5563")
BODY_FONT = Font(name="Arial", size=10, color="111827")
BOLD_FONT = Font(name="Arial", size=10, bold=True, color="1B4332")
THIN = Side(border_style="thin", color="D1D5DB")
CELL_BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)

GROUP_ORDER = [
    ("1. Lỗi Dữ Liệu & Phân Ca", "Cao — HR xử lý trên dữ liệu gốc"),
    ("2. Dính Giờ 22:00 / Qua Đêm", "Cao — Cần kiểm tra punch gốc"),
    ("3. Quên Chấm Công / Thiếu Lần Chấm", "Trung bình — HR xác nhận bổ sung công"),
    ("4. Quy Tắc & Làm Tròn", "Thấp — Chờ HR chốt quy tắc nghiệp vụ"),
]
EMP_ID_RE = re.compile(r"^[A-Z]{2,4}\d{3,}$")
EXCEL_ERRORS = {"#VALUE!", "#NUM!", "#REF!", "#NAME?", "#N/A", "#DIV/0!", "#NULL!"}
SAT_FILL = PatternFill("solid", fgColor="FFE699")
SUN_FILL = PatternFill("solid", fgColor="FF9900")
WEEKDAY_VN = {0: "T2", 1: "T3", 2: "T4", 3: "T5", 4: "T6", 5: "T7", 6: "CN"}
TOL = 0.05


def _as_date(val: object) -> date | None:
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    return None


def _resolve_day_columns(ws_v, expected_dates: list[date]) -> tuple[int, dict[date, int]]:
    """Locate the visible 'dd' date header row and map each expected date to its exact column.

    Fails closed (ValueError) if the header is missing, ambiguous, wrong-month, duplicated,
    or out of chronological order.
    """
    candidates: list[tuple[int, dict[date, int], list[date]]] = []
    max_scan_row = min(ws_v.max_row, 15)
    max_scan_col = min(ws_v.max_column, 60)
    expected_set = set(expected_dates)

    for r in range(1, max_scan_row + 1):
        if ws_v.row_dimensions[r].hidden:
            continue
        found_list: list[tuple[date, int]] = []
        for c in range(1, max_scan_col + 1):
            cell = ws_v.cell(r, c)
            d = _as_date(cell.value)
            if d is not None and cell.number_format == "dd":
                found_list.append((d, c))
        if not found_list:
            continue
        matched = [(d, c) for d, c in found_list if d in expected_set]
        if matched:
            col_map: dict[date, int] = {}
            for d, c in matched:
                if d in col_map:
                    raise ValueError(
                        f"Duplicate date {d.isoformat()} in header row {r} "
                        f"(cols {get_column_letter(col_map[d])} and {get_column_letter(c)})"
                    )
                col_map[d] = c
            candidates.append((r, col_map, [d for d, _ in matched]))

    if len(candidates) != 1:
        raise ValueError(
            f"Expected exactly 1 visible 'dd' date header row matching {expected_dates[0]}..{expected_dates[-1]}, "
            f"found {len(candidates)} (wrong sheet, wrong month, or uncached formulas)."
        )

    hdr_row, date_to_col, matched_order = candidates[0]
    missing = [d.isoformat() for d in expected_dates if d not in date_to_col]
    if missing:
        raise ValueError(f"Header row {hdr_row} is missing expected date(s): {missing[:5]}")
    if matched_order != expected_dates:
        raise ValueError(f"Header row {hdr_row} dates are not in chronological order for {expected_dates[0]}..{expected_dates[-1]}")
    cols = [date_to_col[d] for d in expected_dates]
    if cols != list(range(cols[0], cols[0] + len(cols))):
        raise ValueError(f"Header row {hdr_row} date columns are not contiguous: {cols[:5]}...")
    return hdr_row, date_to_col


def _hidden_column_indices(ws_v) -> set[int]:
    """Return 1-indexed hidden column numbers, expanding grouped ranges (dim.min..dim.max)."""
    hidden: set[int] = set()
    for dim in ws_v.column_dimensions.values():
        if not dim.hidden:
            continue
        if dim.min is not None and dim.max is not None:
            hidden.update(range(dim.min, dim.max + 1))
        elif dim.index:
            try:
                from openpyxl.utils import column_index_from_string

                hidden.add(column_index_from_string(str(dim.index)))
            except ValueError:
                pass
    return hidden


def _detect_month_window(ws_v, as_of: date | None = None) -> tuple[int, list[date], dict[date, int]]:
    """Auto-detect the active month and contiguous date columns from a visible 'dd' header row.

    Handles 28/29/30/31-day months dynamically and excludes hidden trailing/grouped columns
    or trailing blank/future days after `as_of`. Fails closed on ambiguous, duplicate, or
    wrong/mixed-month headers and hidden columns inside the active window.
    """
    max_scan_row = min(ws_v.max_row, 15)
    max_scan_col = min(ws_v.max_column, 60)
    candidates: list[tuple[int, list[tuple[date, int]]]] = []
    for r in range(1, max_scan_row + 1):
        if ws_v.row_dimensions[r].hidden:
            continue
        found: list[tuple[date, int]] = []
        for c in range(1, max_scan_col + 1):
            cell = ws_v.cell(r, c)
            d = _as_date(cell.value)
            if d is not None and cell.number_format == "dd":
                found.append((d, c))
        if found:
            candidates.append((r, found))

    if len(candidates) != 1:
        raise ValueError(
            f"Expected exactly 1 visible 'dd' date header row to auto-detect month, found {len(candidates)}."
        )

    hdr_row, found_list = candidates[0]
    first_dt = found_list[0][0]
    target_ym = (first_dt.year, first_dt.month)
    _, month_days = calendar.monthrange(target_ym[0], target_ym[1])
    full_month = [date(target_ym[0], target_ym[1], d) for d in range(1, month_days + 1)]

    date_to_col: dict[date, int] = {}
    for d, c in found_list:
        if (d.year, d.month) != target_ym:
            # Allow trailing next-month dates only if hidden or completely blank
            hidden_cols = _hidden_column_indices(ws_v)
            if c in hidden_cols:
                continue
            has_data = any(
                ws_v.cell(r, c).value not in (None, "", 0)
                for r in range(hdr_row + 1, ws_v.max_row + 1)
                if isinstance(ws_v.cell(r, 2).value, str) and EMP_ID_RE.match(ws_v.cell(r, 2).value.strip().upper())
            )
            if not has_data:
                continue
            raise ValueError(
                f"Header row {hdr_row} mixes months: expected {target_ym[0]}-{target_ym[1]:02d}, "
                f"found populated {d.isoformat()} in col {get_column_letter(c)}."
            )
        if d in date_to_col:
            raise ValueError(
                f"Duplicate date {d.isoformat()} in header row {hdr_row} "
                f"(cols {get_column_letter(date_to_col[d])} and {get_column_letter(c)})"
            )
        date_to_col[d] = c

    missing = [d.isoformat() for d in full_month if d not in date_to_col]
    if missing:
        raise ValueError(f"Header row {hdr_row} is missing day(s) of {target_ym[0]}-{target_ym[1]:02d}: {missing[:5]}")
    cols = [date_to_col[d] for d in full_month]
    if cols != list(range(cols[0], cols[0] + len(cols))):
        raise ValueError(f"Header row {hdr_row} date columns are not contiguous for {target_ym[0]}-{target_ym[1]:02d}.")

    hidden_cols = _hidden_column_indices(ws_v)
    cutoff = as_of or datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).date()

    # Determine employee rows once
    emp_rows = [
        r
        for r in range(hdr_row + 1, ws_v.max_row + 1)
        if isinstance(ws_v.cell(r, 2).value, str) and EMP_ID_RE.match(ws_v.cell(r, 2).value.strip().upper())
    ]

    # Active end = earliest of (last non-hidden day before first trailing hidden group, as_of, last day with non-empty data/marker)
    last_visible_idx = -1
    for idx, d in enumerate(full_month):
        if date_to_col[d] in hidden_cols:
            break
        last_visible_idx = idx
    if last_visible_idx < 0:
        raise ValueError(f"All date columns for {target_ym[0]}-{target_ym[1]:02d} are hidden.")

    last_data_idx = -1
    for idx in range(last_visible_idx, -1, -1):
        d = full_month[idx]
        if d > cutoff:
            continue
        col = date_to_col[d]
        has_any = False
        for r in emp_rows:
            v = ws_v.cell(r, col).value
            if isinstance(v, (int, float)) and v != 0:
                has_any = True
                break
            if isinstance(v, str) and v.strip():
                has_any = True  # includes markers (PN/OFF) and error tokens (never shorten window on errors)
                break
        if has_any:
            last_data_idx = idx
            break

    if last_data_idx < 0:
        raise ValueError(f"No populated attendance data found for {target_ym[0]}-{target_ym[1]:02d} on or before {cutoff}.")

    active_dates = full_month[: last_data_idx + 1]
    hidden_inside = [d.isoformat() for d in active_dates if date_to_col[d] in hidden_cols]
    if hidden_inside:
        raise ValueError(f"Hidden column(s) found inside active window: {hidden_inside[:5]}")

    if len(active_dates) < len(full_month):
        log.warning(
            "Auto-detected partial month window %s..%s (%d/%d days of %04d-%02d; as_of=%s).",
            active_dates[0],
            active_dates[-1],
            len(active_dates),
            len(full_month),
            target_ym[0],
            target_ym[1],
            cutoff,
        )
    return hdr_row, active_dates, {d: date_to_col[d] for d in active_dates}


def _load_hr_sheet(
    hr_path: Path,
    sheet_name: str,
    dates: list[date] | None = None,
    *,
    as_of: date | None = None,
) -> tuple[list[date], dict[str, dict], dict[tuple[str, date], dict]]:
    wb_v = openpyxl.load_workbook(hr_path, data_only=True)
    wb_f = openpyxl.load_workbook(hr_path, data_only=False)
    ws_v = wb_v[sheet_name]
    ws_f = wb_f[sheet_name]

    try:
        if dates is None:
            hdr_row, active_dates, date_to_col = _detect_month_window(ws_v, as_of=as_of)
        else:
            hdr_row, date_to_col = _resolve_day_columns(ws_v, dates)
            active_dates = dates
        hr_emps: dict[str, dict] = {}
        hr_day: dict[tuple[str, date], dict] = {}
        skipped_non_emp = 0
        for r in range(hdr_row + 1, ws_v.max_row + 1):
            emp_raw = ws_v.cell(r, 2).value
            if not isinstance(emp_raw, str):
                continue
            emp = emp_raw.strip().upper()
            if not EMP_ID_RE.match(emp):
                skipped_non_emp += 1
                continue
            hr_emps[emp] = {
                "name": str(ws_v.cell(r, 3).value or "").strip(),
                "role": str(ws_v.cell(r, 4).value or "").strip(),
                "hr_row": r,
            }
            for d in active_dates:
                col = date_to_col[d]
                val = ws_v.cell(r, col).value
                fml = str(ws_f.cell(r, col).value or "")
                coord = f"{get_column_letter(col)}{r}"
                if isinstance(val, str) and val.strip().upper() in EXCEL_ERRORS:
                    raise ValueError(f"Excel error token {val!r} in {sheet_name}!{coord} ({emp}, {d.isoformat()})")
                hrs = float(val) if isinstance(val, (int, float)) else 0.0
                marker = val.strip().upper() if isinstance(val, str) and val.strip() else ""
                m = re.search(r"\)\)\s*([-+])\s*(\d+(?:\.\d+)?)\s*$", fml.strip())
                adj = (float(m.group(2)) if m.group(1) == "+" else -float(m.group(2))) if m else 0.0
                hr_day[(emp, d)] = {
                    "hr_hrs": hrs,
                    "hr_marker": marker,
                    "hr_adj": adj,
                    "hr_cell": coord,
                    "hr_formula": fml,
                }
        log.info(
            "Loaded %s!%s (header row %d, cols %s..%s, %s..%s): %d employees (%d non-employee rows skipped)",
            hr_path.name,
            sheet_name,
            hdr_row,
            get_column_letter(date_to_col[active_dates[0]]),
            get_column_letter(date_to_col[active_dates[-1]]),
            active_dates[0],
            active_dates[-1],
            len(hr_emps),
            skipped_non_emp,
        )
    finally:
        wb_v.close()
        wb_f.close()
    return active_dates, hr_emps, hr_day


def _load_sql_final(start_dt: date, end_dt: date) -> tuple[dict[str, dict], dict[tuple[str, date], dict]]:
    eng = create_mssql_engine()
    try:
        with eng.connect() as c:
            df = pd.read_sql(
                text(
                    """
                    SELECT attendanceDate, employeeNum, employeeName, title, branch,
                           shiftAssigned,
                           CONVERT(VARCHAR(5), clock1Adj, 108) AS c1,
                           CONVERT(VARCHAR(5), clock2Adj, 108) AS c2,
                           CONVERT(VARCHAR(5), clock3Adj, 108) AS c3,
                           CONVERT(VARCHAR(5), clock4Adj, 108) AS c4,
                           ISNULL(totalWorkingMinutesAdj, 0) AS work_min,
                           punchStatusFlag
                    FROM dbo.tbl_AttendancePayrollFinal
                    WHERE branch IS NOT NULL
                      AND attendanceDate BETWEEN :s AND :e
                    ORDER BY employeeNum, attendanceDate, shiftStartTime
                    """
                ),
                c,
                params={"s": start_dt, "e": end_dt},
            )
    finally:
        eng.dispose()

    df["emp_id"] = df["employeeNum"].astype(str).str.strip().str.upper()
    df["date"] = pd.to_datetime(df["attendanceDate"]).dt.date

    sql_emps: dict[str, dict] = {}
    for emp_id, g in df.groupby("emp_id"):
        sql_emps[emp_id] = {
            "name": str(g["employeeName"].dropna().iloc[0]).strip() if g["employeeName"].notna().any() else "",
            "role": str(g["title"].dropna().iloc[0]).strip() if g["title"].notna().any() else "",
            "branch": str(g["branch"].dropna().iloc[0]).strip() if g["branch"].notna().any() else "",
        }

    sql_day: dict[tuple[str, date], dict] = {}
    for (emp_id, dt), g in df.groupby(["emp_id", "date"]):
        flags = sorted({str(x).strip() for x in g["punchStatusFlag"] if pd.notna(x) and str(x).strip()})
        shifts = ", ".join(sorted({str(x).strip() for x in g["shiftAssigned"] if pd.notna(x) and str(x).strip()}))
        punches = []
        for row in g.itertuples(index=False):
            pts = [str(p) for p in (row.c1, row.c2, row.c3, row.c4) if pd.notna(p) and str(p).strip()]
            if pts:
                punches.append("/".join(pts))
        main_cnt = int((~g["shiftAssigned"].astype(str).str.upper().str.startswith("PHAT_SINH")).sum())
        sql_day[(emp_id, dt)] = {
            "sql_hrs": float(g["work_min"].sum()) / 60.0,
            "flags": ", ".join(flags),
            "shifts": shifts,
            "shift_cnt": main_cnt,
            "punches": " | ".join(punches),
        }
    return sql_emps, sql_day


def _classify_group(emp_id: str, in_sql: bool, in_hr: bool, emp_days: list[dict]) -> tuple[str, str]:
    if not in_sql or not in_hr:
        side = "chỉ có ở SQL (kiểm tra phạm vi VP/CSKH)" if not in_hr else "chỉ có ở HR (thiếu trong NHANVIEN/lịch duyệt)"
        return (
            "1. Lỗi Dữ Liệu & Phân Ca",
            f"HR kiểm tra phạm vi nhân viên — {side}.",
        )
    if any(("Overlapping Shifts" in d["flags"] or "More than 2" in d["flags"] or d["shift_cnt"] > 2) for d in emp_days if abs(d["diff"]) > TOL):
        return (
            "1. Lỗi Dữ Liệu & Phân Ca",
            "HR xóa các ca bị gán trùng / chồng lấp trên sheet Reviewed.",
        )
    if any((d["sql_hrs"] >= 14.0 and d["diff"] >= 2.0) for d in emp_days):
        return (
            "2. Dính Giờ 22:00 / Qua Đêm",
            "Kiểm tra punch gốc qua đêm / ranh giới 22:00.",
        )
    if any((not d["has_sql"] and d["hr_hrs"] > 0) for d in emp_days):
        return (
            "1. Lỗi Dữ Liệu & Phân Ca",
            "HR bổ sung lịch duyệt còn thiếu trên sheet Reviewed.",
        )
    if any(any(k in d["flags"] for k in ("No Punch", "Missed Clock", "Missed Final", "Missed Mid")) for d in emp_days if abs(d["diff"]) > TOL):
        return (
            "3. Quên Chấm Công / Thiếu Lần Chấm",
            "HR xác nhận giờ chấm công bổ sung cho các ngày thiếu punch.",
        )
    if any(("4 Punches" in d["flags"] and 1.0 <= d["diff"] <= 2.6) for d in emp_days):
        return (
            "4. Quy Tắc & Làm Tròn",
            "HR/Chủ DN chốt quy tắc tính nghỉ trưa cho ca 4 lần chấm.",
        )
    if all(abs(d["diff"]) <= 0.3 for d in emp_days):
        return (
            "4. Quy Tắc & Làm Tròn",
            "Chênh nhỏ do chia chính xác phút/60 — HR chốt quy tắc làm tròn.",
        )
    return (
        "3. Quên Chấm Công / Thiếu Lần Chấm",
        "HR đối chiếu lại lịch duyệt, punch gốc và các ô chỉnh tay (+/-).",
    )


def _fmt_day_note(d: dict) -> str:
    wd = WEEKDAY_VN[d["date"].weekday()]
    wd_tag = f" ({wd})" if d["date"].weekday() in (5, 6) else ""
    dt_s = f"{d['date'].strftime('%d/%m')}{wd_tag}"
    hr_s = d["hr_marker"] if d["hr_marker"] else f"{d['hr_hrs']:.1f}"
    sql_s = f"{d['sql_hrs']:.2f}" if d["has_sql"] else "-"
    reason = f" ({d['flags']})" if d["flags"] and d["flags"] not in ("Paired Punches", "4 Punches") else ""
    adj_s = f" [HR {d['hr_adj']:+.1f}h]" if d["hr_adj"] != 0 else ""
    return f"{dt_s}: Live {hr_s} | HT {sql_s}{reason}{adj_s}"


def build_report(
    hr_path: Path,
    out_path: Path,
    start_dt: date | None = None,
    end_dt: date | None = None,
    sheet_name: str = "TỔNG CÔNG 1",
    *,
    as_of: date | None = None,
) -> dict[str, object]:
    if (start_dt is None) != (end_dt is None):
        raise ValueError("Provide both start_date and end_date, or omit both to auto-detect the month window.")
    explicit_dates = (
        [start_dt + timedelta(days=i) for i in range((end_dt - start_dt).days + 1)]
        if start_dt is not None and end_dt is not None
        else None
    )
    dates, hr_emps, hr_day = _load_hr_sheet(hr_path, sheet_name, explicit_dates, as_of=as_of)
    start_dt, end_dt = dates[0], dates[-1]
    sql_emps, sql_day = _load_sql_final(start_dt, end_dt)
    all_emps = sorted(set(hr_emps) | set(sql_emps))

    daily_records: list[dict] = []
    detail_rows: list[dict] = []
    for emp_id in all_emps:
        in_sql = emp_id in sql_emps
        in_hr = emp_id in hr_emps
        name = sql_emps.get(emp_id, {}).get("name") or hr_emps.get(emp_id, {}).get("name", "")
        role = hr_emps.get(emp_id, {}).get("role") or sql_emps.get(emp_id, {}).get("role", "")
        emp_days = []
        for dt in dates:
            sr = sql_day.get((emp_id, dt))
            hr = hr_day.get((emp_id, dt))
            sh = sr["sql_hrs"] if sr else 0.0
            hh = hr["hr_hrs"] if hr else 0.0
            rec = {
                "date": dt,
                "emp_id": emp_id,
                "name": name,
                "role": role,
                "has_sql": sr is not None,
                "sql_hrs": sh,
                "hr_hrs": hh,
                "diff": sh - hh,
                "flags": sr["flags"] if sr else ("Không có lịch SQL" if hh > 0 else ""),
                "shifts": sr["shifts"] if sr else "",
                "shift_cnt": sr["shift_cnt"] if sr else 0,
                "punches": sr["punches"] if sr else "",
                "hr_marker": hr["hr_marker"] if hr else "",
                "hr_adj": hr["hr_adj"] if hr else 0.0,
                "hr_cell": hr["hr_cell"] if hr else "",
            }
            emp_days.append(rec)
            daily_records.append(rec)

        diff_days = [d for d in emp_days if abs(d["diff"]) > TOL]
        off_pn_zero = [d for d in emp_days if abs(d["diff"]) <= TOL and d["hr_marker"] in ("PN", "OFF")]
        abs_tot = sum(abs(d["diff"]) for d in emp_days)
        if not diff_days:
            continue
        group, action = _classify_group(emp_id, in_sql, in_hr, diff_days)
        # Pick up to 10 largest-diff days, then display chronologically (01 -> 20)
        top_days = sorted(diff_days, key=lambda x: -abs(x["diff"]))[:10]
        ordered = sorted(top_days, key=lambda x: x["date"])
        shown = [_fmt_day_note(d) for d in ordered]
        parts = ["; ".join(shown)]
        if len(diff_days) > len(top_days):
            parts.append(f"… (+{len(diff_days) - len(top_days)} ngày lệch khác, xem 'So Sánh Từng Ngày')")
        if off_pn_zero:
            pn_list = ", ".join(d["date"].strftime("%d/%m") for d in sorted(off_pn_zero, key=lambda x: x["date"]))
            parts.append(f"[PN/OFF 0h: {pn_list}]")
        detail_txt = "; ".join(parts)
        detail_rows.append(
            {
                "group": group,
                "emp_id": emp_id,
                "name": name,
                "role": role,
                "detail": detail_txt,
                "action": action,
                "abs_tot": abs_tot,
            }
        )

    group_rank = {g: i for i, (g, _) in enumerate(GROUP_ORDER)}
    detail_rows.sort(key=lambda r: (group_rank.get(r["group"], 99), -r["abs_tot"], r["emp_id"]))

    wb = openpyxl.Workbook()
    # Tab 1: Chi Tiết Sai Lệch (exact reference template)
    ws = wb.active
    ws.title = "Chi Tiết Sai Lệch"
    ws.views.sheetView[0].showGridLines = True
    period_lbl = f"{start_dt.strftime('%d/%m')} – {end_dt.strftime('%d/%m')}"
    ws["A1"] = f"PHÚ MINH KHANG — BÁO CÁO ĐỐI CHIẾU SAI LỆCH CHẤM CÔNG THÁNG {start_dt.strftime('%m/%Y')} ({period_lbl})"
    ws["A1"].font = TITLE_FONT
    ws["A2"] = f"Đối chiếu giữa Báo cáo Live của HR ({hr_path.name} — {sheet_name}) và SQL FINAL (dbo.tbl_AttendancePayrollFinal)"
    ws["A2"].font = SUB_FONT

    headers = [
        "STT",
        "Nhóm Sai Lệch",
        "Mã Nhân viên",
        "Họ và Tên",
        "Chức vụ",
        "Chi tiết sai lệch (Live vs Hệ thống)",
        "Đề xuất xử lý",
        "Ghi chú HR",
        "Trạng thái",
    ]
    ws.row_dimensions[4].height = 28
    for ci, h in enumerate(headers, 1):
        c = ws.cell(4, ci, h)
        c.fill = HDR_FILL
        c.font = HDR_FONT
        c.border = CELL_BORDER
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    for idx, row in enumerate(detail_rows, start=1):
        r = 4 + idx
        fill = WHITE_FILL if idx % 2 == 1 else ZEBRA_FILL
        vals = [idx, row["group"], row["emp_id"], row["name"], row["role"], row["detail"], row["action"], "", ""]
        for ci, v in enumerate(vals, 1):
            c = ws.cell(r, ci, v)
            c.fill = fill
            c.font = BODY_FONT
            c.border = CELL_BORDER
            if ci in (1, 3, 5, 9):
                c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            else:
                c.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        # Auto-adjust row height for wrapped detail lines
        est_lines = max(2, len(row["detail"]) // 65 + 1)
        ws.row_dimensions[r].height = min(90, max(28, est_lines * 14))

    last_r = 4 + len(detail_rows)
    widths = [6.0, 28.0, 15.0, 24.0, 18.0, 62.0, 46.0, 32.0, 15.0]
    for ci, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(ci)].width = w
    ws.freeze_panes = "A5"
    ws.auto_filter.ref = f"A4:I{last_r}"

    # Tab 2: Tóm Tắt Nhóm (exact reference template + live COUNTIF)
    ws_g = wb.create_sheet("Tóm Tắt Nhóm")
    ws_g["A1"] = f"TÓM TẮT SAI LỆCH THEO NHÓM ({period_lbl}/{start_dt.year})"
    ws_g["A1"].font = TITLE_FONT
    ws_g.row_dimensions[3].height = 24
    for ci, h in enumerate(["Nhóm Sai Lệch", "Số dòng ghi nhận", "Mức độ ưu tiên"], 1):
        c = ws_g.cell(3, ci, h)
        c.fill = HDR_FILL
        c.font = HDR_FONT
        c.border = CELL_BORDER
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for offset, (g_name, prio) in enumerate(GROUP_ORDER):
        r = 4 + offset
        fill = WHITE_FILL if offset % 2 == 0 else ZEBRA_FILL
        c1 = ws_g.cell(r, 1, g_name)
        c2 = ws_g.cell(r, 2, f"=COUNTIF('Chi Tiết Sai Lệch'!$B$5:$B${last_r},A{r})")
        c3 = ws_g.cell(r, 3, prio)
        for ci, c in enumerate((c1, c2, c3), 1):
            c.fill = fill
            c.font = BODY_FONT
            c.border = CELL_BORDER
            c.alignment = Alignment(horizontal="center" if ci == 2 else "left", vertical="center")
    ws_g.column_dimensions["A"].width = 34
    ws_g.column_dimensions["B"].width = 18
    ws_g.column_dimensions["C"].width = 38

    # Tab 3: So Sánh Từng Ngày (compact supporting day-by-day audit with weekend highlighting)
    ws_d = wb.create_sheet("So Sánh Từng Ngày")
    d_headers = ["Ngày", "Thứ", "Mã NV", "Họ và Tên", "SQL (h)", "HR (h)", "Lệch (SQL-HR)", "Trạng Thái SQL", "Giờ Chấm", "Mã HR", "HR Chỉnh Tay", "Ô Nguồn HR"]
    for ci, h in enumerate(d_headers, 1):
        c = ws_d.cell(1, ci, h)
        c.fill = HDR_FILL
        c.font = HDR_FONT
        c.border = CELL_BORDER
        c.alignment = Alignment(horizontal="center", vertical="center")
    for ri, rec in enumerate(daily_records, start=2):
        wd = WEEKDAY_VN[rec["date"].weekday()]
        wknd_fill = SAT_FILL if rec["date"].weekday() == 5 else (SUN_FILL if rec["date"].weekday() == 6 else WHITE_FILL)
        vals = [rec["date"], wd, rec["emp_id"], rec["name"], rec["sql_hrs"], rec["hr_hrs"], f"=E{ri}-F{ri}", rec["flags"], rec["punches"], rec["hr_marker"], rec["hr_adj"], rec["hr_cell"]]
        for ci, v in enumerate(vals, 1):
            c = ws_d.cell(ri, ci, v)
            c.font = BODY_FONT
            c.border = CELL_BORDER
            if ci in (1, 2):
                c.fill = wknd_fill
                c.alignment = Alignment(horizontal="center", vertical="center")
            if ci == 1:
                c.number_format = "dd/mm/yyyy"
            elif ci in (5, 6, 7, 11):
                c.number_format = '#,##0.00;(#,##0.00);"-"'
    for ci, w in enumerate([11, 5, 11, 22, 9, 9, 12, 22, 22, 9, 11, 10], 1):
        ws_d.column_dimensions[get_column_letter(ci)].width = w
    ws_d.freeze_panes = "E2"
    ws_d.auto_filter.ref = f"A1:L{1 + len(daily_records)}"

    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_path)
    return {
        "start_date": start_dt.isoformat(),
        "end_date": end_dt.isoformat(),
        "detail_rows": len(detail_rows),
        "daily_rows": len(daily_records),
        "employees": len(all_emps),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Build HR vs SQL discrepancy report in canonical format")
    parser.add_argument("hr_file", type=Path, help="Path to HR Excel file (e.g. T12_2026_BANG_CHAM_CONG.xlsx)")
    parser.add_argument("start_date", nargs="?", help="Optional start date YYYY-MM-DD (auto-detected if omitted)")
    parser.add_argument("end_date", nargs="?", help="Optional end date YYYY-MM-DD (auto-detected if omitted)")
    parser.add_argument("-o", "--output", type=Path, required=True, help="Output .xlsx path")
    parser.add_argument("--sheet", default="TỔNG CÔNG 1", help="HR worksheet name (default: 'TỔNG CÔNG 1')")
    parser.add_argument("--as-of", default=None, help="Optional cutoff date YYYY-MM-DD for auto-detection")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)-7s | %(message)s")
    if bool(args.start_date) != bool(args.end_date):
        log.error("Provide both start_date and end_date, or omit both to auto-detect.")
        return 2
    s_dt = date.fromisoformat(args.start_date) if args.start_date else None
    e_dt = date.fromisoformat(args.end_date) if args.end_date else None
    as_of_dt = date.fromisoformat(args.as_of) if args.as_of else None
    stats = build_report(args.hr_file, args.output, s_dt, e_dt, args.sheet, as_of=as_of_dt)
    log.info(
        "Saved %s (window=%s..%s, employees=%d, detail_rows=%d, daily_rows=%d)",
        args.output,
        stats["start_date"],
        stats["end_date"],
        stats["employees"],
        stats["detail_rows"],
        stats["daily_rows"],
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
