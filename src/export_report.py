#!/usr/bin/env python3
"""Export formatted Attendance & Payroll Excel workbook from dbo.tbl_AttendancePayrollFinal."""
from __future__ import annotations

import argparse
from datetime import date, datetime
import logging
from pathlib import Path
import sys

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
import pandas as pd
from sqlalchemy import text

if __package__ is None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.common import create_mssql_engine, load_env

load_env(__file__)
log = logging.getLogger("export_report")

NORMAL_PUNCH_FLAGS = {"Paired Punches", "4 Punches"}

DETAIL_SQL = """
SELECT
    attendanceDate           AS [Ngày Làm],
    branch                   AS [Chi Nhánh],
    deviceEmployeeCode       AS [Mã Chấm Công],
    employeeNum              AS [Mã Nhân Viên],
    employeeName             AS [Tên Nhân Viên],
    deptName                 AS [Phòng Ban],
    title                    AS [Chức Vụ],
    shiftAssigned            AS [Ca],
    shiftStartTime           AS [Giờ Ca Bắt Đầu],
    shiftEndTime             AS [Giờ Ca Kết Thúc],
    clock1Adj                AS [Chấm Lần 1],
    clock2Adj                AS [Chấm Lần 2],
    clock3Adj                AS [Chấm Lần 3],
    clock4Adj                AS [Chấm Lần 4],
    clockInLateAdj           AS [Vào Trễ],
    clockOutEarlyAdj         AS [Ra Sớm],
    totalWorkingMinutesAdj   AS [Tổng Số Phút Làm],
    totalOtMinutesAdj        AS [Tổng Số Phút OT],
    dayMinutesAdj            AS [Tổng Số Phút - Ca Ngày],
    nightMinutesAdj          AS [Tổng Số Phút - Ca Đêm],
    totalManDay              AS [Công],
    punchStatusFlag          AS [Trạng Thái Chấm Công]
FROM dbo.tbl_AttendancePayrollFinal
WHERE branch IS NOT NULL
  AND attendanceDate BETWEEN :start_date AND :end_date
ORDER BY employeeName, attendanceDate, shiftStartTime
"""

# PMK_THEME (shared with HTML email & pmk_dw_preprod Excel reports)
EMP_ROLLUP_FILL = PatternFill("solid", fgColor="E8F3EE")
HEADER_FILL = PatternFill("solid", fgColor="1B4332")
ZEBRA_FILL = PatternFill("solid", fgColor="E8F3EE")
TOTAL_FILL = PatternFill("solid", fgColor="F7F8F7")
WARN_FILL = PatternFill("solid", fgColor="FFF2CC")
ALERT_FILL = PatternFill("solid", fgColor="FCE4D6")

TITLE_FONT = Font(name="Arial", size=14, bold=True, color="1B4332")
SUBTITLE_FONT = Font(name="Arial", size=10, italic=True, color="4A5550")
HEADER_FONT = Font(name="Arial", size=10, bold=True, color="FFFFFF")
BODY_FONT = Font(name="Arial", size=10, color="1A1A1A")
BOLD_FONT = Font(name="Arial", size=10, bold=True, color="1A1A1A")

THIN_SIDE = Side(border_style="thin", color="D1DFD8")
MED_GREEN = Side(border_style="medium", color="2D6A4F")
GOLD_SIDE = Side(border_style="medium", color="D4A338")
CELL_BORDER = Border(left=THIN_SIDE, right=THIN_SIDE, top=THIN_SIDE, bottom=THIN_SIDE)
HEADER_BORDER = Border(left=THIN_SIDE, right=THIN_SIDE, top=MED_GREEN, bottom=GOLD_SIDE)
TOTAL_BORDER = Border(top=MED_GREEN, bottom=MED_GREEN, left=THIN_SIDE, right=THIN_SIDE)

TIME_COLS = {"Giờ Ca Bắt Đầu", "Giờ Ca Kết Thúc", "Chấm Lần 1", "Chấm Lần 2", "Chấm Lần 3", "Chấm Lần 4"}
INT_COLS = {
    "Vào Trễ",
    "Ra Sớm",
    "Tổng Số Phút Làm",
    "Tổng Số Phút OT",
    "Tổng Số Phút - Ca Ngày",
    "Tổng Số Phút - Ca Đêm",
    "Số Ca",
    "Số Ca Bất Thường",
}
DEC_COLS = {
    "Công",
    "Tổng Công",
    "Tổng Giờ Làm",
    "Tổng Giờ OT",
    "Giờ Ca Ngày",
    "Giờ Ca Đêm",
    "Giờ Vào Trễ",
    "Giờ Ra Sớm",
}


def build_summary_df(detail_df: pd.DataFrame, *, period_label: str = "") -> pd.DataFrame:
    """Aggregate detail rows into an employee-level payroll summary (hours rounded to 2 decimals)."""
    cols = [
        "Ngày Làm",
        "Mã Nhân Viên",
        "Mã Chấm Công",
        "Tên Nhân Viên",
        "Chi Nhánh",
        "Phòng Ban",
        "Chức Vụ",
        "Số Ca",
        "Tổng Công",
        "Tổng Giờ Làm",
        "Tổng Giờ OT",
        "Giờ Ca Ngày",
        "Giờ Ca Đêm",
        "Giờ Vào Trễ",
        "Giờ Ra Sớm",
        "Số Ca Bất Thường",
    ]
    if detail_df.empty:
        return pd.DataFrame(columns=cols)

    work = detail_df.copy()
    work["Mã Nhân Viên"] = work["Mã Nhân Viên"].astype(str).str.strip().str.upper()
    work["_is_exception"] = (~work["Trạng Thái Chấm Công"].isin(NORMAL_PUNCH_FLAGS)).astype(int)
    grouped = (
        work.groupby(["Mã Nhân Viên"], dropna=False, as_index=False)
        .agg(
            {
                "Mã Chấm Công": "first",
                "Tên Nhân Viên": "first",
                "Chi Nhánh": "first",
                "Phòng Ban": "first",
                "Chức Vụ": "first",
                "Ca": "count",
                "Công": "sum",
                "Tổng Số Phút Làm": "sum",
                "Tổng Số Phút OT": "sum",
                "Tổng Số Phút - Ca Ngày": "sum",
                "Tổng Số Phút - Ca Đêm": "sum",
                "Vào Trễ": "sum",
                "Ra Sớm": "sum",
                "_is_exception": "sum",
            }
        )
        .rename(
            columns={
                "Ca": "Số Ca",
                "Công": "Tổng Công",
                "Tổng Số Phút Làm": "Tổng Giờ Làm",
                "Tổng Số Phút OT": "Tổng Giờ OT",
                "Tổng Số Phút - Ca Ngày": "Giờ Ca Ngày",
                "Tổng Số Phút - Ca Đêm": "Giờ Ca Đêm",
                "Vào Trễ": "Giờ Vào Trễ",
                "Ra Sớm": "Giờ Ra Sớm",
                "_is_exception": "Số Ca Bất Thường",
            }
        )
    )
    grouped.insert(0, "Ngày Làm", period_label)
    grouped["Tổng Công"] = grouped["Tổng Công"].round(2)
    for hr_col in ("Tổng Giờ Làm", "Tổng Giờ OT", "Giờ Ca Ngày", "Giờ Ca Đêm", "Giờ Vào Trễ", "Giờ Ra Sớm"):
        grouped[hr_col] = (grouped[hr_col] / 60.0).round(2)
    return grouped[cols].sort_values(["Chi Nhánh", "Tên Nhân Viên"], kind="stable").reset_index(drop=True)


def _cell_value(val: object) -> object:
    if val is None or (isinstance(val, float) and pd.isna(val)) or pd.isna(val):
        return None
    if isinstance(val, pd.Timestamp):
        return val.date()
    return val


def _style_sheet(
    ws,
    df: pd.DataFrame,
    *,
    title: str,
    subtitle: str,
    add_totals: bool = False,
    highlight_exceptions: bool = False,
) -> None:
    ws.views.sheetView[0].showGridLines = False
    ws.sheet_properties.tabColor = "0A7E5A"
    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True

    ws["A1"] = title
    ws["A1"].font = TITLE_FONT
    ws["A2"] = subtitle
    ws["A2"].font = SUBTITLE_FONT
    ws.row_dimensions[1].height = 24
    ws.row_dimensions[2].height = 18

    header_row = 4
    headers = list(df.columns)
    ws.row_dimensions[header_row].height = 28
    for col_idx, name in enumerate(headers, start=1):
        cell = ws.cell(row=header_row, column=col_idx, value=name)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = HEADER_BORDER

    data_start = header_row + 1
    col_map = {name: idx for idx, name in enumerate(headers, start=1)}

    for r_offset, (_, row) in enumerate(df.iterrows()):
        r_idx = data_start + r_offset
        ws.row_dimensions[r_idx].height = 20
        row_fill = ZEBRA_FILL if r_offset % 2 == 1 else PatternFill(fill_type=None)

        is_exc = False
        if highlight_exceptions and "Trạng Thái Chấm Công" in row:
            is_exc = row["Trạng Thái Chấm Công"] not in NORMAL_PUNCH_FLAGS

        for col_idx, col_name in enumerate(headers, start=1):
            val = _cell_value(row[col_name])
            cell = ws.cell(row=r_idx, column=col_idx, value=val)
            cell.font = BODY_FONT
            cell.border = CELL_BORDER

            if is_exc:
                cell.fill = ALERT_FILL
            elif row_fill.fill_type:
                cell.fill = row_fill

            if col_name == "Ngày Làm" and val is not None:
                cell.number_format = "yyyy-mm-dd"
                cell.alignment = Alignment(horizontal="center", vertical="center")
            elif col_name in TIME_COLS and val is not None:
                cell.number_format = "hh:mm"
                cell.alignment = Alignment(horizontal="center", vertical="center")
            elif col_name in DEC_COLS:
                cell.number_format = "#,##0.00"
                cell.alignment = Alignment(horizontal="right", vertical="center")
            elif col_name in INT_COLS:
                cell.number_format = "#,##0"
                cell.alignment = Alignment(horizontal="right", vertical="center")
                if col_name == "Vào Trễ" and isinstance(val, (int, float)) and val > 0 and not is_exc:
                    cell.fill = WARN_FILL
                if col_name == "Số Ca Bất Thường" and isinstance(val, (int, float)) and val > 0:
                    cell.fill = ALERT_FILL
            else:
                cell.alignment = Alignment(horizontal="left", vertical="center")

    data_end = data_start + len(df) - 1
    if add_totals and not df.empty:
        tot_row = data_end + 1
        ws.row_dimensions[tot_row].height = 22
        for col_idx, col_name in enumerate(headers, start=1):
            col_letter = get_column_letter(col_idx)
            cell = ws.cell(row=tot_row, column=col_idx)
            cell.fill = TOTAL_FILL
            cell.font = BOLD_FONT
            cell.border = TOTAL_BORDER
            if col_idx == 1:
                cell.value = "TOTAL"
                cell.alignment = Alignment(horizontal="left", vertical="center")
            elif col_name == "Tên Nhân Viên":
                cell.value = f'=COUNTA({col_letter}{data_start}:{col_letter}{data_end}) & " NV"'
                cell.alignment = Alignment(horizontal="left", vertical="center")
            elif col_name in DEC_COLS:
                cell.value = f"=SUM({col_letter}{data_start}:{col_letter}{data_end})"
                cell.number_format = "#,##0.00"
                cell.alignment = Alignment(horizontal="right", vertical="center")
            elif col_name in INT_COLS:
                cell.value = f"=SUM({col_letter}{data_start}:{col_letter}{data_end})"
                cell.number_format = "#,##0"
                cell.alignment = Alignment(horizontal="right", vertical="center")

    last_col_letter = get_column_letter(len(headers))
    ws.auto_filter.ref = f"A{header_row}:{last_col_letter}{max(header_row, data_end)}"
    ws.freeze_panes = f"A{data_start}"

    for col_idx, col_name in enumerate(headers, start=1):
        max_len = len(str(col_name))
        if not df.empty:
            sample = df[col_name].dropna().astype(str).map(len)
            if not sample.empty:
                max_len = max(max_len, int(sample.max()))
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max(max_len + 4, 11), 34)

    if "Mã Nhân Viên" in col_map and "Tên Nhân Viên" in col_map:
        ws.column_dimensions[get_column_letter(col_map["Tên Nhân Viên"])].width = max(
            ws.column_dimensions[get_column_letter(col_map["Tên Nhân Viên"])].width, 24
        )


def _style_employee_rollup_sheet(ws, detail_df: pd.DataFrame, *, title: str, subtitle: str) -> None:
    """Render an outline-grouped sheet: each employee has a SUBTOTAL rollup row above their shift rows."""
    ws.views.sheetView[0].showGridLines = False
    ws.sheet_properties.tabColor = "0A7E5A"
    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.sheet_properties.outlinePr.summaryBelow = False

    ws["A1"] = title
    ws["A1"].font = TITLE_FONT
    ws["A2"] = f"{subtitle} | Tip: Use Excel outline buttons [1] / [2] (top-left) to collapse/expand employee details"
    ws["A2"].font = SUBTITLE_FONT
    ws.row_dimensions[1].height = 24
    ws.row_dimensions[2].height = 18

    header_row = 4
    headers = list(detail_df.columns)
    ws.row_dimensions[header_row].height = 28
    for col_idx, name in enumerate(headers, start=1):
        cell = ws.cell(row=header_row, column=col_idx, value=name)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = HEADER_BORDER

    sum_cols = {
        "Vào Trễ",
        "Ra Sớm",
        "Tổng Số Phút Làm",
        "Tổng Số Phút OT",
        "Tổng Số Phút - Ca Ngày",
        "Tổng Số Phút - Ca Đêm",
        "Công",
    }
    col_map = {name: idx for idx, name in enumerate(headers, start=1)}
    curr_row = header_row + 1
    first_data_row = curr_row

    if not detail_df.empty:
        grouped_df = detail_df.copy()
        grouped_df["Mã Nhân Viên"] = grouped_df["Mã Nhân Viên"].astype(str).str.strip().str.upper()
        for emp_num, grp in grouped_df.groupby("Mã Nhân Viên", sort=False, dropna=False):
            rollup_row = curr_row
            detail_start = curr_row + 1
            detail_end = curr_row + len(grp)
            first_row = grp.iloc[0]
            emp_name = first_row["Tên Nhân Viên"]

            ws.row_dimensions[rollup_row].height = 22
            for col_idx, col_name in enumerate(headers, start=1):
                col_letter = get_column_letter(col_idx)
                cell = ws.cell(row=rollup_row, column=col_idx)
                cell.fill = EMP_ROLLUP_FILL
                cell.font = BOLD_FONT
                cell.border = TOTAL_BORDER
                if col_name == "Ngày Làm":
                    cell.value = f"{len(grp)} shifts"
                    cell.alignment = Alignment(horizontal="center", vertical="center")
                elif col_name == "Chi Nhánh":
                    cell.value = _cell_value(first_row["Chi Nhánh"])
                    cell.alignment = Alignment(horizontal="left", vertical="center")
                elif col_name == "Mã Chấm Công":
                    cell.value = _cell_value(first_row["Mã Chấm Công"])
                    cell.alignment = Alignment(horizontal="left", vertical="center")
                elif col_name == "Mã Nhân Viên":
                    cell.value = _cell_value(emp_num)
                    cell.alignment = Alignment(horizontal="left", vertical="center")
                elif col_name == "Tên Nhân Viên":
                    cell.value = _cell_value(emp_name)
                    cell.alignment = Alignment(horizontal="left", vertical="center")
                elif col_name == "Phòng Ban":
                    cell.value = _cell_value(first_row["Phòng Ban"])
                    cell.alignment = Alignment(horizontal="left", vertical="center")
                elif col_name == "Chức Vụ":
                    cell.value = _cell_value(first_row["Chức Vụ"])
                    cell.alignment = Alignment(horizontal="left", vertical="center")
                elif col_name in sum_cols:
                    cell.value = f"=SUBTOTAL(9,{col_letter}{detail_start}:{col_letter}{detail_end})"
                    cell.number_format = "#,##0.00" if col_name in DEC_COLS else "#,##0"
                    cell.alignment = Alignment(horizontal="right", vertical="center")
                elif col_name == "Trạng Thái Chấm Công":
                    exc_cnt = int((~grp["Trạng Thái Chấm Công"].isin(NORMAL_PUNCH_FLAGS)).sum())
                    cell.value = f"{exc_cnt} exception(s)" if exc_cnt else "OK"
                    cell.alignment = Alignment(horizontal="left", vertical="center")
                    if exc_cnt:
                        cell.fill = ALERT_FILL

            curr_row = detail_start
            for r_offset, (_, row) in enumerate(grp.iterrows()):
                ws.row_dimensions[curr_row].height = 19
                ws.row_dimensions[curr_row].outlineLevel = 1
                is_exc = row["Trạng Thái Chấm Công"] not in NORMAL_PUNCH_FLAGS
                row_fill = ZEBRA_FILL if r_offset % 2 == 1 else PatternFill(fill_type=None)

                for col_idx, col_name in enumerate(headers, start=1):
                    val = _cell_value(row[col_name])
                    cell = ws.cell(row=curr_row, column=col_idx, value=val)
                    cell.font = BODY_FONT
                    cell.border = CELL_BORDER
                    if is_exc:
                        cell.fill = ALERT_FILL
                    elif row_fill.fill_type:
                        cell.fill = row_fill

                    if col_name == "Ngày Làm" and val is not None:
                        cell.number_format = "yyyy-mm-dd"
                        cell.alignment = Alignment(horizontal="center", vertical="center")
                    elif col_name in TIME_COLS and val is not None:
                        cell.number_format = "hh:mm"
                        cell.alignment = Alignment(horizontal="center", vertical="center")
                    elif col_name in DEC_COLS:
                        cell.number_format = "#,##0.00"
                        cell.alignment = Alignment(horizontal="right", vertical="center")
                    elif col_name in INT_COLS:
                        cell.number_format = "#,##0"
                        cell.alignment = Alignment(horizontal="right", vertical="center")
                        if col_name == "Vào Trễ" and isinstance(val, (int, float)) and val > 0 and not is_exc:
                            cell.fill = WARN_FILL
                    else:
                        cell.alignment = Alignment(horizontal="left", vertical="center")
                curr_row += 1

        last_data_row = curr_row - 1
        tot_row = curr_row
        ws.row_dimensions[tot_row].height = 22
        for col_idx, col_name in enumerate(headers, start=1):
            col_letter = get_column_letter(col_idx)
            cell = ws.cell(row=tot_row, column=col_idx)
            cell.fill = TOTAL_FILL
            cell.font = BOLD_FONT
            cell.border = TOTAL_BORDER
            if col_idx == 1:
                cell.value = "GRAND TOTAL"
                cell.alignment = Alignment(horizontal="left", vertical="center")
            elif col_name in sum_cols:
                cell.value = f"=SUBTOTAL(9,{col_letter}{first_data_row}:{col_letter}{last_data_row})"
                cell.number_format = "#,##0.00" if col_name in DEC_COLS else "#,##0"
                cell.alignment = Alignment(horizontal="right", vertical="center")

    ws.freeze_panes = f"A{header_row + 1}"
    for col_idx, col_name in enumerate(headers, start=1):
        max_len = len(str(col_name))
        if not detail_df.empty:
            sample = detail_df[col_name].dropna().astype(str).map(len)
            if not sample.empty:
                max_len = max(max_len, int(sample.max()))
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max(max_len + 4, 11), 34)
    if "Tên Nhân Viên" in col_map:
        ws.column_dimensions[get_column_letter(col_map["Tên Nhân Viên"])].width = max(
            ws.column_dimensions[get_column_letter(col_map["Tên Nhân Viên"])].width, 24
        )


def export_workbook(detail_df: pd.DataFrame, out_path: Path, start_date: str, end_date: str) -> Path:
    """Create a formatted 3-sheet Excel workbook and return its path."""
    wb = Workbook()
    summary_ws = wb.active
    summary_ws.title = "Summary by Employee"
    rollup_ws = wb.create_sheet(title="Detail by Employee")
    detail_ws = wb.create_sheet(title="Daily Detail")

    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    subtitle = f"Period: {start_date} to {end_date} | Generated: {stamp} | Source: dbo.tbl_AttendancePayrollFinal"

    period_label = f"{start_date} .. {end_date}"
    summary_df = build_summary_df(detail_df, period_label=period_label)
    _style_sheet(
        summary_ws,
        summary_df,
        title="PMK FOODS — ATTENDANCE & PAYROLL SUMMARY",
        subtitle=subtitle,
        add_totals=True,
        highlight_exceptions=False,
    )
    _style_employee_rollup_sheet(
        rollup_ws,
        detail_df,
        title="PMK FOODS — EMPLOYEE DETAIL & ROLLUP",
        subtitle=subtitle,
    )
    _style_sheet(
        detail_ws,
        detail_df,
        title="PMK FOODS — DAILY ATTENDANCE DETAIL",
        subtitle=subtitle,
        add_totals=False,
        highlight_exceptions=True,
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_path)
    return out_path


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Export formatted Attendance & Payroll Excel report")
    parser.add_argument("start_date", help="Start date (YYYY-MM-DD)")
    parser.add_argument("end_date", help="End date (YYYY-MM-DD)")
    parser.add_argument("-o", "--output", default=None, help="Output .xlsx path")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)-7s | %(message)s")

    # Validate date strings
    date.fromisoformat(args.start_date)
    date.fromisoformat(args.end_date)

    out_path = Path(args.output or f"attendance_payroll_{args.start_date[:7]}.xlsx")
    engine = create_mssql_engine()
    try:
        detail_df = pd.read_sql_query(
            text(DETAIL_SQL), engine, params={"start_date": args.start_date, "end_date": args.end_date}
        )
    finally:
        engine.dispose()

    export_workbook(detail_df, out_path, args.start_date, args.end_date)
    log.info("Exported %d detail rows to %s", len(detail_df), out_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
