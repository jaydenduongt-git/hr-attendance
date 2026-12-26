#!/usr/bin/env python3
"""Export formatted Attendance & Payroll Excel workbook from dbo.tbl_AttendancePayrollFinal."""
from __future__ import annotations

import argparse
from datetime import date, datetime
import logging
from pathlib import Path
import sys

from openpyxl import Workbook
from openpyxl.chart import BarChart, DoughnutChart, Reference
from openpyxl.drawing.image import Image as XLImage
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
import pandas as pd
from sqlalchemy import text

if __package__ is None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.common import create_mssql_engine, load_env

load_env(__file__)
log = logging.getLogger("exportPayrollReport")

LOGO_PATH = Path(__file__).resolve().parents[1] / "assets" / "pmk_logo.png"
NORMAL_PUNCH_FLAGS = {"Paired Punches", "4 Punches"}


def _attach_logo(ws, *, size_px: int = 50) -> None:
    """Attach the PMK logo in top-left A1 if the asset file exists."""
    if not LOGO_PATH.is_file():
        return
    img = XLImage(str(LOGO_PATH))
    img.width = size_px
    img.height = size_px
    ws.add_image(img, "A1")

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

MULTI_BRANCH_SQL = """
SELECT
    n.MaNhanVien AS employeeNum,
    CAST(c.GioCham AS DATE) AS punchDate
FROM dbo.CheckInOut c
INNER JOIN dbo.NHANVIEN n
    ON CAST(n.MaChamCong AS VARCHAR(50)) = CAST(c.MaChamCong AS VARCHAR(50))
WHERE CAST(c.GioCham AS DATE) BETWEEN :start_date AND :end_date
  AND NULLIF(LTRIM(RTRIM(c.TenMay)), '') IS NOT NULL
GROUP BY n.MaNhanVien, CAST(c.GioCham AS DATE)
HAVING COUNT(DISTINCT LTRIM(RTRIM(c.TenMay))) >= 2
"""

RULE_TRACE_SQL = """
SELECT
    attendanceDate AS [Ngày Làm],
    employeeNum    AS [Mã Nhân Viên],
    ruleId         AS [Rule ID],
    ruleVersion    AS [Phiên Bản],
    status         AS [Kết Quả],
    reason         AS [Giải Thích],
    beforeMinutes  AS [Phút Trước],
    deltaMinutes   AS [Điều Chỉnh (Phút)],
    afterMinutes   AS [Phút Sau],
    formula        AS [Công Thức],
    finalMinutes   AS [Phút Cuối Ngày],
    inputJson      AS [Dữ Liệu Đầu Vào],
    createdDate    AS [Thời Gian Tạo]
FROM dbo.vw_AttendanceRuleTraceCurrent
WHERE runMode = 'FINAL'
  AND attendanceDate BETWEEN :start_date AND :end_date
ORDER BY attendanceDate, employeeNum, ruleId
"""

# PMK_THEME — Editorial high-contrast, pure white data cells, Tufte horizontal rules + emerald/gold accents
HEADER_FILL = PatternFill("solid", fgColor="1B4332")
GOLD_FILL = PatternFill("solid", fgColor="D4A338")
WHITE_FILL = PatternFill("solid", fgColor="FFFFFF")
ZEBRA_FILL = PatternFill("solid", fgColor="F5F8F6")
TOTAL_FILL = PatternFill("solid", fgColor="FFFFFF")
LATE_FILL = PatternFill("solid", fgColor="FEF08A")
MULTI_BRANCH_FILL = PatternFill("solid", fgColor="CFE2FF")

TITLE_FONT = Font(name="Arial", size=14, bold=True, color="1B4332")
HERO_FONT = Font(name="Arial", size=15, bold=True, color="FFFFFF")
HERO_SUB_FONT = Font(name="Arial", size=9, italic=True, color="FFFFFF")
KPI_LABEL_FONT = Font(name="Arial", size=8, bold=True, color="4A5550")
KPI_VAL_FONT = Font(name="Arial", size=18, bold=True, color="1B4332")
LINK_FONT = Font(name="Arial", size=10, bold=True, color="1B4332", underline="single")
SUBTITLE_FONT = Font(name="Arial", size=9, italic=True, color="4A5550")
HEADER_FONT = Font(name="Arial", size=10, bold=True, color="FFFFFF")
BODY_FONT = Font(name="Arial", size=10, color="000000")
BOLD_FONT = Font(name="Arial", size=10, bold=True, color="000000")
ROLLUP_FONT = Font(name="Arial", size=10, bold=True, color="1B4332")
OK_TEXT_FONT = Font(name="Arial", size=10, bold=True, color="1B4332")
WARN_TEXT_FONT = Font(name="Arial", size=10, bold=True, color="92400E")
ALERT_TEXT_FONT = Font(name="Arial", size=10, bold=True, color="9B1C1C")

H_LIGHT = Side(border_style="thin", color="D1DFD8")
V_DOTTED = Side(border_style="dotted", color="D1DFD8")
MED_GREEN = Side(border_style="medium", color="1B4332")
THIN_GREEN = Side(border_style="thin", color="1B4332")
DOUBLE_GREEN = Side(border_style="double", color="1B4332")
GOLD_MED = Side(border_style="medium", color="D4A338")
GOLD_THIN = Side(border_style="thin", color="D4A338")

# Clean horizontal rules + subtle dotted vertical column dividers; emerald + gold anchors
CELL_BORDER = Border(left=V_DOTTED, right=V_DOTTED, bottom=H_LIGHT)
LATE_MULTI_SIDE = Side(border_style="medium", color="EAB308")
LATE_MULTI_BORDER = Border(left=LATE_MULTI_SIDE, right=LATE_MULTI_SIDE, top=LATE_MULTI_SIDE, bottom=LATE_MULTI_SIDE)
HEADER_BORDER = Border(left=V_DOTTED, right=V_DOTTED, top=MED_GREEN, bottom=GOLD_MED)
ROLLUP_BORDER = Border(left=V_DOTTED, right=V_DOTTED, top=MED_GREEN, bottom=GOLD_THIN)
TOTAL_BORDER = Border(left=V_DOTTED, right=V_DOTTED, top=THIN_GREEN, bottom=DOUBLE_GREEN)
KPI_TOP_BORDER = Border(top=MED_GREEN, bottom=H_LIGHT)
KPI_BOT_BORDER = Border(bottom=GOLD_THIN)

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
DETAIL_MINUTE_TO_HOUR_COLS = {
    "Tổng Số Phút Làm": "Tổng Giờ Làm",
    "Tổng Số Phút OT": "Tổng Giờ OT",
    "Tổng Số Phút - Ca Ngày": "Giờ Ca Ngày",
    "Tổng Số Phút - Ca Đêm": "Giờ Ca Đêm",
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


def build_action_items_df(summary_df: pd.DataFrame, detail_df: pd.DataFrame) -> pd.DataFrame:
    """Generate a prioritized, owner-assigned Action Items table from attendance data."""
    cols = ["Priority", "Category", "Branch", "Employee ID", "Employee Name", "Metric / Evidence", "Recommended Action", "Owner"]
    actions: list[dict[str, str]] = []

    if not detail_df.empty:
        exc_df = detail_df[~detail_df["Trạng Thái Chấm Công"].isin(NORMAL_PUNCH_FLAGS)].copy()
        if not exc_df.empty:
            exc_df["Mã Nhân Viên"] = exc_df["Mã Nhân Viên"].astype(str).str.strip().str.upper()
            top_exc = (
                exc_df.groupby("Mã Nhân Viên", as_index=False)
                .agg(
                    {
                        "Chi Nhánh": "first",
                        "Tên Nhân Viên": "first",
                        "Ca": "count",
                        "Trạng Thái Chấm Công": lambda s: ", ".join(s.value_counts().head(2).index.tolist()),
                    }
                )
                .sort_values("Ca", ascending=False)
                .head(15)
            )
            for _, r in top_exc.iterrows():
                actions.append(
                    {
                        "Priority": "HIGH",
                        "Category": "Punch Exception",
                        "Branch": str(r["Chi Nhánh"] or ""),
                        "Employee ID": str(r["Mã Nhân Viên"]),
                        "Employee Name": str(r["Tên Nhân Viên"] or ""),
                        "Metric / Evidence": f"{int(r['Ca'])} exception shift(s): {r['Trạng Thái Chấm Công']}",
                        "Recommended Action": "Verify raw CheckInOut device logs and regularize before payroll close",
                        "Owner": "Branch Manager / HR",
                    }
                )

    if not summary_df.empty:
        high_ot = summary_df[summary_df["Tổng Giờ OT"] >= 40.0].sort_values("Tổng Giờ OT", ascending=False).head(10)
        for _, r in high_ot.iterrows():
            actions.append(
                {
                    "Priority": "MEDIUM",
                    "Category": "High Overtime",
                    "Branch": str(r["Chi Nhánh"] or ""),
                    "Employee ID": str(r["Mã Nhân Viên"]),
                    "Employee Name": str(r["Tên Nhân Viên"] or ""),
                    "Metric / Evidence": f"{float(r['Tổng Giờ OT']):.2f}h OT ({float(r['Tổng Giờ Làm']):.2f}h worked)",
                    "Recommended Action": "Review shift scheduling & fatigue compliance; confirm OT approval",
                    "Owner": "Operations Lead",
                }
            )

        late_df = summary_df[summary_df["Giờ Vào Trễ"] >= 1.0].sort_values("Giờ Vào Trễ", ascending=False).head(10)
        for _, r in late_df.iterrows():
            actions.append(
                {
                    "Priority": "MEDIUM",
                    "Category": "Late Arrivals",
                    "Branch": str(r["Chi Nhánh"] or ""),
                    "Employee ID": str(r["Mã Nhân Viên"]),
                    "Employee Name": str(r["Tên Nhân Viên"] or ""),
                    "Metric / Evidence": f"{float(r['Giờ Vào Trễ']):.2f}h total late across {int(r['Số Ca'])} shift(s)",
                    "Recommended Action": "Coach punctuality or verify shift start / allowCheckInEarly settings",
                    "Owner": "Branch Supervisor",
                }
            )

    return pd.DataFrame(actions, columns=cols)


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

    ws["B1"] = title
    ws["B1"].font = TITLE_FONT
    ws["B1"].alignment = Alignment(horizontal="left", vertical="center")
    ws["B2"] = subtitle
    ws["B2"].font = SUBTITLE_FONT
    ws["B2"].alignment = Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[1].height = 32
    ws.row_dimensions[2].height = 22
    ws.row_dimensions[3].height = 10
    _attach_logo(ws, size_px=76)

    header_row = 4
    headers = list(df.columns)
    ws.row_dimensions[header_row].height = 34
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
        ws.row_dimensions[r_idx].height = 24
        row_fill = ZEBRA_FILL if r_offset % 2 == 1 else WHITE_FILL

        is_exc = False
        if highlight_exceptions and "Trạng Thái Chấm Công" in row:
            is_exc = row["Trạng Thái Chấm Công"] not in NORMAL_PUNCH_FLAGS

        for col_idx, col_name in enumerate(headers, start=1):
            val = _cell_value(row[col_name])
            cell = ws.cell(row=r_idx, column=col_idx, value=val)
            cell.fill = row_fill
            cell.font = ALERT_TEXT_FONT if is_exc else BODY_FONT
            cell.border = CELL_BORDER

            if col_name == "Ngày Làm" and val is not None:
                cell.number_format = "yyyy-mm-dd"
                cell.alignment = Alignment(horizontal="center", vertical="center")
            elif col_name in TIME_COLS and val is not None:
                cell.number_format = "hh:mm"
                cell.alignment = Alignment(horizontal="center", vertical="center")
            elif col_name in DEC_COLS:
                cell.number_format = '#,##0.00;(#,##0.00);"-"'
                cell.alignment = Alignment(horizontal="right", vertical="center", indent=1)
            elif col_name in INT_COLS:
                cell.number_format = '#,##0;(#,##0);"-"'
                cell.alignment = Alignment(horizontal="right", vertical="center", indent=1)
                if col_name == "Vào Trễ" and isinstance(val, (int, float)) and val > 0 and not is_exc:
                    cell.font = WARN_TEXT_FONT
                if col_name == "Số Ca Bất Thường" and isinstance(val, (int, float)) and val > 0:
                    cell.font = ALERT_TEXT_FONT
            else:
                cell.alignment = Alignment(horizontal="left", vertical="center", indent=1)

    data_end = data_start + len(df) - 1
    if add_totals and not df.empty:
        tot_row = data_end + 1
        ws.row_dimensions[tot_row].height = 28
        for col_idx, col_name in enumerate(headers, start=1):
            col_letter = get_column_letter(col_idx)
            cell = ws.cell(row=tot_row, column=col_idx)
            cell.fill = TOTAL_FILL
            cell.font = ROLLUP_FONT
            cell.border = TOTAL_BORDER
            if col_idx == 1:
                cell.value = "TOTAL"
                cell.alignment = Alignment(horizontal="left", vertical="center", indent=1)
            elif col_name == "Tên Nhân Viên":
                cell.value = f'=COUNTA({col_letter}{data_start}:{col_letter}{data_end}) & " NV"'
                cell.alignment = Alignment(horizontal="left", vertical="center", indent=1)
            elif col_name in DEC_COLS:
                cell.value = f"=SUM({col_letter}{data_start}:{col_letter}{data_end})"
                cell.number_format = '#,##0.00;(#,##0.00);"-"'
                cell.alignment = Alignment(horizontal="right", vertical="center", indent=1)
            elif col_name in INT_COLS:
                cell.value = f"=SUM({col_letter}{data_start}:{col_letter}{data_end})"
                cell.number_format = '#,##0;(#,##0);"-"'
                cell.alignment = Alignment(horizontal="right", vertical="center", indent=1)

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


def _build_dashboard_sheet(ws, summary_df: pd.DataFrame, detail_df: pd.DataFrame, start_date: str, end_date: str) -> None:
    """Build a branded PMK_THEME interactive landing Dashboard with live formulas and charts."""
    ws.views.sheetView[0].showGridLines = False
    ws.sheet_properties.tabColor = "1B4332"
    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 1
    ws.sheet_properties.pageSetUpPr.fitToPage = True

    # Hero banner (rows 1-2) + gold accent bar (row 3)
    ws.merge_cells("B1:J1")
    ws["B1"] = f"PHÚ MINH KHANG — ATTENDANCE & PAYROLL DASHBOARD ({start_date} to {end_date})"
    ws["B1"].font = HERO_FONT
    ws["B1"].alignment = Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[1].height = 38

    ws.merge_cells("B2:J2")
    ws["B2"] = f"Source: dbo.tbl_AttendancePayrollFinal | Generated: {datetime.now().strftime('%Y-%m-%d %H:%M')} | Use filters & outline toggles on tabs below"
    ws["B2"].font = HERO_SUB_FONT
    ws["B2"].alignment = Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[2].height = 24

    for r in (1, 2):
        for c in range(1, 11):
            ws.cell(row=r, column=c).fill = HEADER_FILL
    _attach_logo(ws, size_px=76)
    ws.row_dimensions[3].height = 4
    for c in range(1, 11):
        ws.cell(row=3, column=c).fill = GOLD_FILL

    # Quick navigation links (row 4)
    ws.row_dimensions[4].height = 22
    ws["A4"] = "Quick Jump:"
    ws["A4"].font = BOLD_FONT
    for col_idx, (label, sheet_target) in enumerate(
        (
            ("Summary by Employee ->", "'Summary by Employee'!A1"),
            ("Detail by Employee ->", "'Detail by Employee'!A1"),
            ("Daily Detail ->", "'Daily Detail'!A1"),
            ("Action Items ->", "'Action Items'!A1"),
        ),
        start=2,
    ):
        link_cell = ws.cell(row=4, column=col_idx * 2 - 2, value=label)
        link_cell.hyperlink = f"#{sheet_target}"
        link_cell.font = LINK_FONT
        link_cell.alignment = Alignment(horizontal="left", vertical="center")

    # KPI Cards (rows 6-7)
    emp_count = len(summary_df)
    sum_end = 4 + max(emp_count, 1)
    kpis = [
        ("A", "B", "TOTAL EMPLOYEES", f"=COUNTA('Summary by Employee'!B5:B{sum_end})", "#,##0"),
        ("C", "D", "TOTAL SHIFTS", f"=SUM('Summary by Employee'!H5:H{sum_end})", "#,##0"),
        ("E", "F", "TOTAL MAN-DAYS (CÔNG)", f"=SUM('Summary by Employee'!I5:I{sum_end})", "#,##0.00"),
        ("G", "H", "TOTAL WORKED HOURS", f"=SUM('Summary by Employee'!J5:J{sum_end})", "#,##0.00"),
        ("I", "J", "CLEAN PUNCH RATE", f"=IFERROR(1-(SUM('Summary by Employee'!P5:P{sum_end})/SUM('Summary by Employee'!H5:H{sum_end})),1)", "0.0%"),
    ]
    ws.row_dimensions[6].height = 18
    ws.row_dimensions[7].height = 30
    for c1, c2, lbl, formula, num_fmt in kpis:
        ws.merge_cells(f"{c1}6:{c2}6")
        ws.merge_cells(f"{c1}7:{c2}7")
        top = ws[f"{c1}6"]
        top.value = lbl
        top.font = KPI_LABEL_FONT
        top.alignment = Alignment(horizontal="center", vertical="center")
        val_cell = ws[f"{c1}7"]
        val_cell.value = formula if emp_count else 0
        val_cell.font = KPI_VAL_FONT
        val_cell.number_format = num_fmt
        val_cell.alignment = Alignment(horizontal="center", vertical="center")
        for col_ltr in (c1, c2):
            ws[f"{col_ltr}6"].fill = WHITE_FILL
            ws[f"{col_ltr}6"].border = KPI_TOP_BORDER
            ws[f"{col_ltr}7"].fill = WHITE_FILL
            ws[f"{col_ltr}7"].border = KPI_BOT_BORDER

    # Branch Breakdown table (rows 9+)
    ws["A9"] = "BRANCH PERFORMANCE (LIVE FORMULAS)"
    ws["A9"].font = TITLE_FONT
    ws.row_dimensions[9].height = 22
    b_headers = ["Branch", "Employees", "Shifts", "Total Công", "Worked Hrs", "OT Hrs", "Exceptions"]
    ws.row_dimensions[10].height = 24
    for idx, h in enumerate(b_headers, start=1):
        c = ws.cell(row=10, column=idx, value=h)
        c.fill = HEADER_FILL
        c.font = HEADER_FONT
        c.border = HEADER_BORDER
        c.alignment = Alignment(horizontal="center", vertical="center")

    branches = sorted(summary_df["Chi Nhánh"].dropna().astype(str).unique().tolist()) if not summary_df.empty else []
    for offset, br in enumerate(branches):
        r = 11 + offset
        ws.row_dimensions[r].height = 20
        vals = [
            br,
            f'=COUNTIF(\'Summary by Employee\'!E5:E{sum_end}, A{r})',
            f'=SUMIF(\'Summary by Employee\'!E5:E{sum_end}, A{r}, \'Summary by Employee\'!H5:H{sum_end})',
            f'=SUMIF(\'Summary by Employee\'!E5:E{sum_end}, A{r}, \'Summary by Employee\'!I5:I{sum_end})',
            f'=SUMIF(\'Summary by Employee\'!E5:E{sum_end}, A{r}, \'Summary by Employee\'!J5:J{sum_end})',
            f'=SUMIF(\'Summary by Employee\'!E5:E{sum_end}, A{r}, \'Summary by Employee\'!K5:K{sum_end})',
            f'=SUMIF(\'Summary by Employee\'!E5:E{sum_end}, A{r}, \'Summary by Employee\'!P5:P{sum_end})',
        ]
        for idx, v in enumerate(vals, start=1):
            cell = ws.cell(row=r, column=idx, value=v)
            cell.fill = WHITE_FILL
            cell.font = BODY_FONT
            cell.border = CELL_BORDER
            if idx == 1:
                cell.font = BOLD_FONT
                cell.alignment = Alignment(horizontal="center", vertical="center")
            elif idx in (4, 5, 6):
                cell.number_format = "#,##0.00"
                cell.alignment = Alignment(horizontal="right", vertical="center")
            else:
                cell.number_format = "#,##0"
                cell.alignment = Alignment(horizontal="right", vertical="center")

    # Punch Status table (cols I-J, rows 9+)
    ws["I9"] = "PUNCH STATUS"
    ws["I9"].font = TITLE_FONT
    for idx, h in enumerate(("Status", "Shifts"), start=9):
        c = ws.cell(row=10, column=idx, value=h)
        c.fill = HEADER_FILL
        c.font = HEADER_FONT
        c.border = HEADER_BORDER
        c.alignment = Alignment(horizontal="center", vertical="center")

    det_end = 4 + max(len(detail_df), 1)
    statuses = (
        detail_df["Trạng Thái Chấm Công"].value_counts().index.tolist()
        if not detail_df.empty
        else []
    )
    for offset, st in enumerate(statuses):
        r = 11 + offset
        c1 = ws.cell(row=r, column=9, value=st)
        c2 = ws.cell(row=r, column=10, value=f'=COUNTIF(\'Daily Detail\'!V5:V{det_end}, I{r})')
        c1.fill = WHITE_FILL
        c2.fill = WHITE_FILL
        c1.border = CELL_BORDER
        c2.border = CELL_BORDER
        c2.number_format = "#,##0"
        c2.alignment = Alignment(horizontal="right", vertical="center")
        if st not in NORMAL_PUNCH_FLAGS:
            c1.font = ALERT_TEXT_FONT
            c2.font = ALERT_TEXT_FONT
        else:
            c1.font = OK_TEXT_FONT
            c2.font = OK_TEXT_FONT

    # Native Excel Charts
    if branches:
        b_end = 10 + len(branches)
        bar = BarChart()
        bar.type = "col"
        bar.style = 10
        bar.title = "Worked Hours vs. OT Hours by Branch"
        bar.y_axis.title = "Hours"
        bar.add_data(Reference(ws, min_col=5, min_row=10, max_col=6, max_row=b_end), titles_from_data=True)
        bar.set_categories(Reference(ws, min_col=1, min_row=11, max_row=b_end))
        bar.series[0].graphicalProperties.solidFill = "1B4332"
        bar.series[1].graphicalProperties.solidFill = "D4A338"
        bar.width = 16
        bar.height = 9
        ws.add_chart(bar, f"A{b_end + 2}")

    if statuses:
        s_end = 10 + len(statuses)
        donut = DoughnutChart()
        donut.title = "Punch Status Mix"
        donut.add_data(Reference(ws, min_col=10, min_row=10, max_row=s_end), titles_from_data=True)
        donut.set_categories(Reference(ws, min_col=9, min_row=11, max_row=s_end))
        donut.width = 13
        donut.height = 9
        ws.add_chart(donut, f"G{max(10 + len(branches), s_end) + 2}")

    for col_idx, width in enumerate((16, 14, 12, 14, 14, 12, 13, 12, 24, 12), start=1):
        ws.column_dimensions[get_column_letter(col_idx)].width = width


def _prepare_detail_hours_df(detail_df: pd.DataFrame) -> pd.DataFrame:
    """Return a copy of detail_df with the 4 minute columns converted to full-precision hours."""
    rollup_df = detail_df.copy()
    for src_col in DETAIL_MINUTE_TO_HOUR_COLS:
        if src_col in rollup_df.columns:
            rollup_df[src_col] = pd.to_numeric(rollup_df[src_col], errors="coerce") / 60.0
    return rollup_df.rename(columns=DETAIL_MINUTE_TO_HOUR_COLS)


def _style_employee_rollup_sheet(ws, detail_df: pd.DataFrame, *, title: str, subtitle: str) -> None:
    """Render an outline-grouped sheet: each employee has a SUBTOTAL rollup row above their shift rows."""
    detail_df = _prepare_detail_hours_df(detail_df)
    ws.views.sheetView[0].showGridLines = False
    ws.sheet_properties.tabColor = "0A7E5A"
    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.sheet_properties.outlinePr.summaryBelow = False

    ws["B1"] = title
    ws["B1"].font = TITLE_FONT
    ws["B1"].alignment = Alignment(horizontal="left", vertical="center")
    ws["B2"] = f"{subtitle} | Tip: Use Excel outline buttons [1] / [2] (top-left) to collapse/expand employee details"
    ws["B2"].font = SUBTITLE_FONT
    ws["B2"].alignment = Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[1].height = 32
    ws.row_dimensions[2].height = 22
    ws.row_dimensions[3].height = 10
    _attach_logo(ws, size_px=76)

    header_row = 4
    headers = list(detail_df.columns)
    ws.row_dimensions[header_row].height = 34
    for col_idx, name in enumerate(headers, start=1):
        cell = ws.cell(row=header_row, column=col_idx, value=name)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = HEADER_BORDER

    sum_cols = {
        "Vào Trễ",
        "Ra Sớm",
        "Tổng Giờ Làm",
        "Tổng Giờ OT",
        "Giờ Ca Ngày",
        "Giờ Ca Đêm",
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

            ws.row_dimensions[rollup_row].height = 26
            for col_idx, col_name in enumerate(headers, start=1):
                col_letter = get_column_letter(col_idx)
                cell = ws.cell(row=rollup_row, column=col_idx)
                cell.fill = WHITE_FILL
                cell.font = ROLLUP_FONT
                cell.border = ROLLUP_BORDER
                if col_name == "Ngày Làm":
                    cell.value = f"{len(grp)} shifts"
                    cell.alignment = Alignment(horizontal="center", vertical="center")
                elif col_name in ("Chi Nhánh", "Mã Chấm Công", "Mã Nhân Viên", "Tên Nhân Viên", "Phòng Ban", "Chức Vụ"):
                    cell.value = _cell_value(emp_num if col_name == "Mã Nhân Viên" else (emp_name if col_name == "Tên Nhân Viên" else first_row[col_name]))
                    cell.alignment = Alignment(horizontal="left", vertical="center", indent=1)
                elif col_name in sum_cols:
                    cell.value = f"=SUBTOTAL(9,{col_letter}{detail_start}:{col_letter}{detail_end})"
                    cell.number_format = '#,##0.00;(#,##0.00);"-"' if col_name in DEC_COLS else '#,##0;(#,##0);"-"'
                    cell.alignment = Alignment(horizontal="right", vertical="center", indent=1)
                elif col_name == "Trạng Thái Chấm Công":
                    exc_cnt = int((~grp["Trạng Thái Chấm Công"].isin(NORMAL_PUNCH_FLAGS)).sum())
                    cell.value = f"{exc_cnt} exception(s)" if exc_cnt else "OK"
                    cell.alignment = Alignment(horizontal="left", vertical="center", indent=1)
                    cell.font = ALERT_TEXT_FONT if exc_cnt else OK_TEXT_FONT

            curr_row = detail_start
            for r_offset, (_, row) in enumerate(grp.iterrows()):
                ws.row_dimensions[curr_row].height = 23
                ws.row_dimensions[curr_row].outlineLevel = 1
                is_exc = row["Trạng Thái Chấm Công"] not in NORMAL_PUNCH_FLAGS
                row_fill = ZEBRA_FILL if r_offset % 2 == 1 else WHITE_FILL

                for col_idx, col_name in enumerate(headers, start=1):
                    val = _cell_value(row[col_name])
                    cell = ws.cell(row=curr_row, column=col_idx, value=val)
                    cell.fill = row_fill
                    cell.font = ALERT_TEXT_FONT if is_exc else BODY_FONT
                    cell.border = CELL_BORDER

                    if col_name == "Ngày Làm" and val is not None:
                        cell.number_format = "yyyy-mm-dd"
                        cell.alignment = Alignment(horizontal="center", vertical="center")
                    elif col_name in TIME_COLS and val is not None:
                        cell.number_format = "hh:mm"
                        cell.alignment = Alignment(horizontal="center", vertical="center")
                    elif col_name in DEC_COLS:
                        cell.number_format = '#,##0.00;(#,##0.00);"-"'
                        cell.alignment = Alignment(horizontal="right", vertical="center", indent=1)
                    elif col_name in INT_COLS:
                        cell.number_format = '#,##0;(#,##0);"-"'
                        cell.alignment = Alignment(horizontal="right", vertical="center", indent=1)
                        if col_name == "Vào Trễ" and isinstance(val, (int, float)) and val > 0 and not is_exc:
                            cell.font = WARN_TEXT_FONT
                    else:
                        cell.alignment = Alignment(horizontal="left", vertical="center", indent=1)
                curr_row += 1

        last_data_row = curr_row - 1
        tot_row = curr_row
        ws.row_dimensions[tot_row].height = 28
        for col_idx, col_name in enumerate(headers, start=1):
            col_letter = get_column_letter(col_idx)
            cell = ws.cell(row=tot_row, column=col_idx)
            cell.fill = TOTAL_FILL
            cell.font = ROLLUP_FONT
            cell.border = TOTAL_BORDER
            if col_idx == 1:
                cell.value = "GRAND TOTAL"
                cell.alignment = Alignment(horizontal="left", vertical="center", indent=1)
            elif col_name in sum_cols:
                cell.value = f"=SUBTOTAL(9,{col_letter}{first_data_row}:{col_letter}{last_data_row})"
                cell.number_format = '#,##0.00;(#,##0.00);"-"' if col_name in DEC_COLS else '#,##0;(#,##0);"-"'
                cell.alignment = Alignment(horizontal="right", vertical="center", indent=1)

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


def _style_action_items_sheet(ws, action_df: pd.DataFrame, *, title: str, subtitle: str) -> None:
    """Render the prioritized Action Items sheet with high-contrast Priority text on white cells."""
    _style_sheet(ws, action_df, title=title, subtitle=subtitle, add_totals=False, highlight_exceptions=False)
    for r_offset, (_, row) in enumerate(action_df.iterrows()):
        p_cell = ws.cell(row=5 + r_offset, column=1)
        p_cell.fill = WHITE_FILL
        p_cell.alignment = Alignment(horizontal="center", vertical="center")
        p_cell.font = ALERT_TEXT_FONT if row["Priority"] == "HIGH" else WARN_TEXT_FONT
    ws.column_dimensions["F"].width = 40
    ws.column_dimensions["G"].width = 48
    ws.column_dimensions["H"].width = 22


def _style_business_rules_sheet(ws, *, subtitle: str) -> None:
    """Populate the Vietnamese 'Quy Tắc Nghiệp Vụ' tab at the end of the attendance workbook."""
    ws.views.sheetView[0].showGridLines = False
    _attach_logo(ws)
    ws.row_dimensions[1].height = 24
    ws.row_dimensions[2].height = 18

    ws["B1"] = "PHÚ MINH KHANG — QUY TẮC NGHIỆP VỤ CHẤM CÔNG & TÍNH LƯƠNG"
    ws["B1"].font = Font(name="Arial", size=13, bold=True, color="1B4332")
    ws["B2"] = subtitle
    ws["B2"].font = Font(name="Arial", size=9, italic=True, color="4B5563")

    widths = [7.0, 24.0, 24.0, 44.0, 56.0, 24.0]
    for idx, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(idx)].width = w

    sec_fill = PatternFill("solid", fgColor="2D6A4F")
    hdr_fill = PatternFill("solid", fgColor="1B4332")
    zebra_fill = PatternFill("solid", fgColor="F5F8F6")
    white_fill = PatternFill("solid", fgColor="FFFFFF")
    thin_side = Side(style="thin", color="D1D5DB")
    border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    row = 4
    ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=6)
    sec = ws.cell(row=row, column=1, value="MA TRẬN QUY TẮC NGHIỆP VỤ & ĐIỀU KIỆN TRUY VẤN (CHẤM CÔNG)")
    sec.fill = sec_fill
    sec.font = Font(name="Arial", size=10, bold=True, color="FFFFFF")
    sec.alignment = Alignment(vertical="center", horizontal="left")
    ws.row_dimensions[row].height = 22
    row += 1

    headers = ["STT", "Nhóm Quy Tắc", "Trường / Chỉ Tiêu", "Ý Nghĩa Nghiệp Vụ", "Điều Kiện / Công Thức SQL", "Nguồn Dữ Liệu"]
    ws.row_dimensions[row].height = 24
    for col_idx, hdr in enumerate(headers, start=1):
        c = ws.cell(row=row, column=col_idx, value=hdr)
        c.fill = hdr_fill
        c.font = Font(name="Arial", size=10, bold=True, color="FFFFFF")
        c.alignment = Alignment(vertical="center", horizontal="center", wrap_text=True)
        c.border = border
    row += 1

    rules = [
        ("Phạm Vi & Lọc Dữ Liệu", "Kỳ chấm công", "Chỉ lấy dữ liệu chấm công trong khoảng ngày bắt đầu đến ngày kết thúc.", "attendanceDate BETWEEN :start_date AND :end_date", "dbo.tbl_AttendancePayrollFinal"),
        ("Tính Toán Chỉ Số", "Tổng hợp theo nhân viên", "Nhóm theo Mã Nhân Viên bất biến để tránh tách dòng khi đổi tên hiển thị.", "GROUP BY Mã Nhân Viên (canonical employeeNum)", "exportPayrollReport.py"),
        ("Cảnh Báo & Phân Loại", "Cờ chấm công (Flag)", "Đánh dấu ngoại lệ khi trạng thái không thuộc nhóm 2 lần hoặc 4 lần quẹt chuẩn.", "flagStatus NOT IN ('Paired Punches', '4 Punches')", "dbo.tbl_AttendancePayrollFinal"),
        ("Tính Toán Chỉ Số", "Giờ làm & Tăng ca", "Tổng hợp số công, giờ tiêu chuẩn, giờ tăng ca và phút đi trễ theo ngày công.", "SUM(workUnits), SUM(standardHours), SUM(otHours), SUM(lateMinutes)", "dbo.tbl_AttendancePayrollFinal"),
        ("Sắp Xếp & Khử Trùng", "Thứ tự hiển thị", "Sắp xếp chi tiết theo ngày làm việc, chi nhánh, phòng ban và mã nhân viên.", "ORDER BY attendanceDate, branch, department, employeeNum", "DETAIL_SQL"),
    ]
    body_font = Font(name="Arial", size=9.5, color="111827")
    code_font = Font(name="Consolas", size=9, color="1E293B")
    for idx, (rtype, field_name, meaning, cond, src) in enumerate(rules, start=1):
        fill = zebra_fill if idx % 2 == 0 else white_fill
        ws.row_dimensions[row].height = 28
        for col_idx, val in enumerate([idx, rtype, field_name, meaning, cond, src], start=1):
            c = ws.cell(row=row, column=col_idx, value=val)
            c.fill = fill
            c.font = code_font if col_idx == 5 else body_font
            c.border = border
            c.alignment = Alignment(vertical="top", horizontal="center" if col_idx == 1 else "left", wrap_text=True)
        row += 1


def _to_roman(num: int) -> str:
    """Convert a positive integer to a Roman numeral for department group headers."""
    val = num
    parts: list[str] = []
    for arabic, roman in ((1000, "M"), (900, "CM"), (500, "D"), (400, "CD"), (100, "C"), (90, "XC"), (50, "L"), (40, "XL"), (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")):
        while val >= arabic:
            parts.append(roman)
            val -= arabic
    return "".join(parts)


def _iter_month_starts(start_date: str, end_date: str) -> list[date]:
    """Return the first day of each calendar month overlapping [start_date, end_date]."""
    s = date.fromisoformat(start_date)
    e = date.fromisoformat(end_date)
    if e < s:
        s, e = e, s
    months: list[date] = []
    cur = date(s.year, s.month, 1)
    end_m = date(e.year, e.month, 1)
    while cur <= end_m:
        months.append(cur)
        cur = date(cur.year + 1, 1, 1) if cur.month == 12 else date(cur.year, cur.month + 1, 1)
    return months


def _build_tong_cong_sheet(
    ws,
    month_df: pd.DataFrame,
    month_start: date,
    *,
    subtitle: str,
    multi_branch_days: set[tuple[str, date]] | None = None,
) -> None:
    """Populate the 'Tổng Công' monthly attendance matrix matching the TỔNG CÔNG 1 layout."""
    ws.views.sheetView[0].showGridLines = False
    ws.sheet_properties.tabColor = "0A7E5A"
    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True

    ws.merge_cells("C1:AJ1")
    ws["C1"] = f"PHÚ MINH KHANG — BẢNG TỔNG CÔNG THÁNG {month_start.strftime('%m/%Y')}"
    ws["C1"].font = TITLE_FONT
    ws["C1"].alignment = Alignment(horizontal="left", vertical="center")
    ws.merge_cells("C2:AJ2")
    ws["C2"] = subtitle
    ws["C2"].font = SUBTITLE_FONT
    ws["C2"].alignment = Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[1].height = 32
    ws.row_dimensions[2].height = 22
    ws.row_dimensions[3].height = 20
    _attach_logo(ws, size_px=58)

    # Row 3: Compact color-coded legend for F:AJ daily cells
    legend_font = Font(name="Arial", size=9, bold=True, color="1B4332")
    legend_text_font = Font(name="Arial", size=9, color="1F2937")
    legend_border = Border(left=H_LIGHT, right=H_LIGHT, top=H_LIGHT, bottom=H_LIGHT)
    ws.merge_cells("F3:G3")
    ws["F3"] = "Chú thích:"
    ws["F3"].font = legend_font
    ws["F3"].alignment = Alignment(horizontal="left", vertical="center")
    legend_items = [
        (8, 9, 11, LATE_FILL, legend_border, "Đi trễ ≥ 5 phút"),
        (12, 13, 16, MULTI_BRANCH_FILL, legend_border, "≥ 2 chi nhánh/ngày"),
        (17, 18, 22, MULTI_BRANCH_FILL, LATE_MULTI_BORDER, "Cả hai (trễ ≥ 5p & ≥ 2 CN)"),
    ]
    for swatch_col, text_start, text_end, fill_style, border_style, label in legend_items:
        sc = ws.cell(row=3, column=swatch_col, value="")
        sc.fill = fill_style
        sc.border = border_style
        s_ltr = get_column_letter(text_start)
        e_ltr = get_column_letter(text_end)
        ws.merge_cells(f"{s_ltr}3:{e_ltr}3")
        tc = ws.cell(row=3, column=text_start, value=label)
        tc.font = legend_text_font
        tc.alignment = Alignment(horizontal="left", vertical="center")

    # Row 4: month anchor D4 and 31 daily date formulas F4..AJ4
    ws["D4"] = month_start
    ws["D4"].number_format = "mm/yyyy"
    ws["D4"].font = BOLD_FONT
    ws["D4"].alignment = Alignment(horizontal="center", vertical="center")
    ws["F4"] = "=D4"
    for col_idx in range(7, 37):  # G..AJ (cols 7..36)
        prev_ltr = get_column_letter(col_idx - 1)
        ws.cell(row=4, column=col_idx, value=f"={prev_ltr}4+1")
    for col_idx in range(6, 37):
        c = ws.cell(row=4, column=col_idx)
        c.number_format = "dd/mm"
        c.font = Font(name="Arial", size=8, color="6B7280")
        c.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[4].height = 16
    ws.row_dimensions[4].hidden = True
    ws.row_dimensions[5].height = 6

    # Rows 6-8 merged headers (A..AS = 45 cols) with grouped banners on AM:AS
    ws.row_dimensions[6].height = 24
    ws.row_dimensions[7].height = 30
    ws.row_dimensions[8].height = 26

    full_height_headers = {
        1: "STT",
        2: "Mã Nhân viên",
        3: "Họ và tên",
        4: "Chức\n vụ",
        5: "Chi Nhánh",
        37: "TỔNG \nCỘNG",
        38: "Tổng Giờ Làm",
    }
    for col_idx, label in full_height_headers.items():
        ltr = get_column_letter(col_idx)
        ws.merge_cells(f"{ltr}6:{ltr}8")
        c = ws.cell(row=6, column=col_idx, value=label)
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    ws.merge_cells("F6:AJ6")
    ws["F6"] = "Ngày làm việc trong tháng"
    ws["F6"].alignment = Alignment(horizontal="center", vertical="center")

    for col_idx in range(6, 37):
        ltr = get_column_letter(col_idx)
        wd = ws.cell(
            row=7,
            column=col_idx,
            value=f'=IF(MONTH({ltr}$4)=MONTH($D$4),CHOOSE(WEEKDAY({ltr}$4),"CN","Hai","Ba","Tư","Năm","Sáu","Bảy"),"")',
        )
        wd.alignment = Alignment(horizontal="center", vertical="center")
        dy = ws.cell(row=8, column=col_idx, value=f'=IF(MONTH({ltr}$4)=MONTH($D$4),{ltr}$4,"")')
        dy.number_format = "dd"
        dy.alignment = Alignment(horizontal="center", vertical="center")

    # Apply base dark-green header style to A..AL (rows 6-8) and AM..AS (rows 7-8)
    for r in (6, 7, 8):
        max_c = 39 if r == 6 else 46
        for col_idx in range(1, max_c):
            cell = ws.cell(row=r, column=col_idx)
            cell.fill = HEADER_FILL
            cell.font = HEADER_FONT
            cell.border = HEADER_BORDER

    # Grouped banners on row 6 for AM:AS matching screenshot specification
    banner_specs = [
        (39, 41, "3 cột này sẽ bao gồm tất cả ngày đi làm", "BDD7EE"),
        (42, 43, "GIỜ NGÀY LỄ", "C6E0B4"),
        (44, 45, "GIỜ NGÀY NGHỈ CA (không cố định ngày)", "FCE4D6"),
    ]
    banner_font = Font(name="Arial", size=9, bold=True, color="1F2937")
    for start_c, end_c, banner_label, bg_hex in banner_specs:
        s_ltr, e_ltr = get_column_letter(start_c), get_column_letter(end_c)
        ws.merge_cells(f"{s_ltr}6:{e_ltr}6")
        bc = ws.cell(row=6, column=start_c, value=banner_label)
        bc.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        b_fill = PatternFill("solid", fgColor=bg_hex)
        for col_idx in range(start_c, end_c + 1):
            c = ws.cell(row=6, column=col_idx)
            c.fill = b_fill
            c.font = banner_font
            c.border = HEADER_BORDER

    # Sub-headers merged across rows 7-8 for AM:AS (39..45)
    red_header_font = Font(name="Arial", size=10, bold=True, color="FF6B6B")
    summary_sub_headers = {
        39: ("Giờ Ca Đêm", red_header_font),
        40: ("Giờ Ca Ngày", red_header_font),
        41: ("Giờ OT", red_header_font),
        42: ("Giờ Ca Đêm -\nLễ", HEADER_FONT),
        43: ("Giờ Ca Ngày - Lễ\n(bằng giờ ngày + giờ OT)", HEADER_FONT),
        44: ("Giờ Ca Đêm -\nngày nghỉ ca\n(ngày nghỉ tuần)", HEADER_FONT),
        45: ("Giờ Ca Ngày - ngày nghỉ ca\n(ngày nghỉ tuần)\n(bằng giờ ngày + giờ OT)", HEADER_FONT),
    }
    for col_idx, (label, h_font) in summary_sub_headers.items():
        ltr = get_column_letter(col_idx)
        ws.merge_cells(f"{ltr}7:{ltr}8")
        c = ws.cell(row=7, column=col_idx, value=label)
        c.font = h_font
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    # Aggregate month_df per employee (preserving full-precision hours)
    dept_fill = PatternFill("solid", fgColor="D1E7DD")
    curr_row = 9
    dept_header_rows: list[int] = []
    hour_num_fmt = '#,##0.0;(#,##0.0);"-"'

    if not month_df.empty:
        work = month_df.copy()
        work["Mã Nhân Viên"] = work["Mã Nhân Viên"].astype(str).str.strip().str.upper()
        for col_name in ("Tên Nhân Viên", "Chức Vụ", "Chi Nhánh", "Phòng Ban"):
            work[col_name] = work[col_name].fillna("").astype(str).str.strip()
        for min_col in DETAIL_MINUTE_TO_HOUR_COLS:
            work[min_col] = pd.to_numeric(work[min_col], errors="coerce").fillna(0.0)

        work["Phòng Ban"] = work["Phòng Ban"].replace("", "CHƯA PHÂN BỘ PHẬN")
        work["_day"] = pd.to_datetime(work["Ngày Làm"], errors="coerce").dt.day if "Ngày Làm" in work.columns else pd.Series(dtype="float64")
        if "Vào Trễ" in work.columns:
            work["_late_min"] = pd.to_numeric(work["Vào Trễ"], errors="coerce").fillna(0.0)
        else:
            work["_late_min"] = 0.0
        emp_rows: list[dict[str, object]] = []
        for (dept, emp_id), grp in work.groupby(["Phòng Ban", "Mã Nhân Viên"], sort=False, dropna=False):
            branch = next((v for v in grp["Chi Nhánh"] if v), "")
            role = next((v for v in grp["Chức Vụ"] if v), "")
            name = next((v for v in grp["Tên Nhân Viên"] if v), "")
            day_grp = grp.dropna(subset=["_day"])
            daily_hrs = (day_grp.groupby("_day")["Tổng Số Phút Làm"].sum() / 60.0).to_dict() if not day_grp.empty else {}
            late_days = {int(d) for d, is_late in (day_grp.groupby("_day")["_late_min"].max() >= 5).items() if is_late} if not day_grp.empty else set()
            emp_rows.append(
                {
                    "dept": dept,
                    "emp_id": emp_id,
                    "name": name,
                    "role": role,
                    "branch": branch,
                    "daily_hrs": {int(d): float(v) for d, v in daily_hrs.items() if v},
                    "late_days": late_days,
                    "work_hrs": float(grp["Tổng Số Phút Làm"].sum()) / 60.0,
                    "ot_hrs": float(grp["Tổng Số Phút OT"].sum()) / 60.0,
                    "day_hrs": float(grp["Tổng Số Phút - Ca Ngày"].sum()) / 60.0,
                    "night_hrs": float(grp["Tổng Số Phút - Ca Đêm"].sum()) / 60.0,
                }
            )
        emp_df = pd.DataFrame(emp_rows)

        for dept_idx, (dept_name, dgrp) in enumerate(emp_df.groupby("dept", sort=True), start=1):
            dept_row = curr_row
            dept_header_rows.append(dept_row)
            emp_start = dept_row + 1
            emp_end = dept_row + len(dgrp)

            ws.row_dimensions[dept_row].height = 24
            ws.merge_cells(f"B{dept_row}:AJ{dept_row}")
            ws.cell(row=dept_row, column=1, value=_to_roman(dept_idx)).alignment = Alignment(
                horizontal="center", vertical="center"
            )
            dept_label = dept_name if dept_name == "CHƯA PHÂN BỘ PHẬN" else f"BỘ PHẬN {dept_name}"
            ws.cell(row=dept_row, column=2, value=dept_label).alignment = Alignment(
                horizontal="left", vertical="center", indent=1
            )
            for col_idx in range(1, 46):
                c = ws.cell(row=dept_row, column=col_idx)
                c.fill = dept_fill
                c.font = ROLLUP_FONT
                c.border = ROLLUP_BORDER
            ws.cell(row=dept_row, column=37, value=f"=SUM(AK{emp_start}:AK{emp_end})").number_format = hour_num_fmt
            for col_idx in range(38, 42):
                ltr = get_column_letter(col_idx)
                c = ws.cell(row=dept_row, column=col_idx, value=f"=SUM({ltr}{emp_start}:{ltr}{emp_end})")
                c.number_format = hour_num_fmt
                c.alignment = Alignment(horizontal="right", vertical="center", indent=1)
            ws.cell(row=dept_row, column=37).alignment = Alignment(horizontal="right", vertical="center", indent=1)

            curr_row = emp_start
            for stt, (_, erow) in enumerate(dgrp.iterrows(), start=1):
                ws.row_dimensions[curr_row].height = 22
                row_fill = ZEBRA_FILL if stt % 2 == 0 else WHITE_FILL
                vals = {
                    1: stt,
                    2: erow["emp_id"],
                    3: erow["name"],
                    4: erow["role"],
                    5: erow["branch"],
                    **{5 + d: hrs for d, hrs in erow["daily_hrs"].items() if 1 <= d <= 31},
                    37: f"=SUM(F{curr_row}:AJ{curr_row})",
                    38: erow["work_hrs"],
                    39: erow["night_hrs"],
                    40: erow["day_hrs"],
                    41: erow["ot_hrs"],
                    # AP:AS (42..45) left blank until holiday/non-fixed rest-day raw data is wired
                }
                for col_idx in range(1, 46):
                    c = ws.cell(row=curr_row, column=col_idx, value=vals.get(col_idx))
                    c.fill = row_fill
                    c.font = BODY_FONT
                    c.border = CELL_BORDER
                    if col_idx in (1, 2, 4, 5):
                        c.alignment = Alignment(horizontal="center", vertical="center")
                    elif col_idx == 3:
                        c.alignment = Alignment(horizontal="left", vertical="center", indent=1)
                    elif col_idx >= 37:
                        c.number_format = hour_num_fmt
                        c.alignment = Alignment(horizontal="right", vertical="center", indent=1)
                    else:
                        c.number_format = hour_num_fmt
                        c.alignment = Alignment(horizontal="center", vertical="center")
                        day_num = col_idx - 5
                        is_late = day_num in erow["late_days"]
                        is_multi_branch = False
                        if multi_branch_days:
                            try:
                                cell_date = month_start.replace(day=day_num)
                                is_multi_branch = (erow["emp_id"], cell_date) in multi_branch_days
                            except ValueError:
                                is_multi_branch = False
                        if is_multi_branch and is_late:
                            c.fill = MULTI_BRANCH_FILL
                            c.border = LATE_MULTI_BORDER
                        elif is_multi_branch:
                            c.fill = MULTI_BRANCH_FILL
                        elif is_late:
                            c.fill = LATE_FILL
                curr_row += 1

    # Grand total row
    tot_row = curr_row
    ws.row_dimensions[tot_row].height = 26
    ws.merge_cells(f"A{tot_row}:E{tot_row}")
    ws.cell(row=tot_row, column=1, value="TỔNG CỘNG").alignment = Alignment(
        horizontal="center", vertical="center"
    )
    for col_idx in range(1, 46):
        c = ws.cell(row=tot_row, column=col_idx)
        c.fill = TOTAL_FILL
        c.font = ROLLUP_FONT
        c.border = TOTAL_BORDER
    for col_idx in range(37, 42):
        ltr = get_column_letter(col_idx)
        c = ws.cell(row=tot_row, column=col_idx)
        if dept_header_rows:
            refs = ",".join(f"{ltr}{r}" for r in dept_header_rows)
            c.value = f"=SUM({refs})"
        else:
            c.value = 0
        c.number_format = hour_num_fmt
        c.alignment = Alignment(horizontal="right", vertical="center", indent=1)

    # Signature footer
    sig_row = tot_row + 2
    ws.cell(row=sig_row, column=3, value="P.HCNS").font = BOLD_FONT
    ws.cell(row=sig_row, column=15, value="Xét duyệt").font = BOLD_FONT
    ws.cell(row=sig_row, column=30, value="Ngày …… tháng …… năm ……").font = BODY_FONT

    ws.freeze_panes = "F9"
    col_widths = {1: 6, 2: 14, 3: 24, 4: 15, 5: 12, 37: 12, 38: 14, 39: 13, 40: 13, 41: 12, 42: 15, 43: 20, 44: 18, 45: 22}
    for col_idx in range(1, 46):
        ws.column_dimensions[get_column_letter(col_idx)].width = col_widths.get(col_idx, 5.5)


def _style_rule_trace_sheet(ws, trace_df: pd.DataFrame, *, title: str, subtitle: str) -> None:
    """Populate the per-employee, per-day, per-Rule-ID traceability tab."""
    ws.views.sheetView[0].showGridLines = False
    ws.sheet_properties.tabColor = "2D6A4F"
    ws["A1"] = title
    ws["A1"].font = TITLE_FONT
    ws["A2"] = subtitle
    ws["A2"].font = SUBTITLE_FONT
    ws.row_dimensions[1].height = 28
    ws.row_dimensions[2].height = 18

    cols = list(trace_df.columns)
    ws.row_dimensions[4].height = 26
    for ci, h in enumerate(cols, 1):
        c = ws.cell(4, ci, h)
        c.fill = HEADER_FILL
        c.font = HEADER_FONT
        c.border = HEADER_BORDER
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    pass_fill = PatternFill("solid", fgColor="D1FAE5")
    fail_fill = PatternFill("solid", fgColor="FEE2E2")
    na_fill = PatternFill("solid", fgColor="F3F4F6")

    for ri, row in enumerate(trace_df.itertuples(index=False), start=5):
        rf = ZEBRA_FILL if ri % 2 == 1 else WHITE_FILL
        for ci, val in enumerate(row, 1):
            c = ws.cell(ri, ci, None if pd.isna(val) else val)
            c.font = BODY_FONT
            c.fill = rf
            c.border = CELL_BORDER
            if ci in (1, 2, 3, 4, 5):
                c.alignment = Alignment(horizontal="center", vertical="center")
            elif ci in (7, 8, 9, 11):
                c.alignment = Alignment(horizontal="right", vertical="center")
                c.number_format = '#,##0;(#,##0);"-"'
            else:
                c.alignment = Alignment(horizontal="left", vertical="center", wrap_text=False)
            if ci == 5:
                st = str(val or "").strip().upper()
                c.fill = pass_fill if st == "PASS" else (fail_fill if st == "FAIL" else na_fill)
                c.font = BOLD_FONT

    widths = [12, 13, 10, 10, 10, 42, 11, 13, 11, 28, 12, 42, 20]
    for ci, w in enumerate(widths[: len(cols)], 1):
        ws.column_dimensions[get_column_letter(ci)].width = w
    ws.freeze_panes = "D5"
    if len(trace_df) > 0:
        ws.auto_filter.ref = f"A4:{get_column_letter(len(cols))}{4 + len(trace_df)}"


def export_workbook(
    detail_df: pd.DataFrame,
    out_path: Path,
    start_date: str,
    end_date: str,
    *,
    include_business_rules: bool = True,
    multi_branch_days: set[tuple[str, date]] | None = None,
    rule_trace_df: pd.DataFrame | None = None,
) -> Path:
    """Create a branded PMK_THEME Excel workbook with optional hidden 'Quy Tắc Nghiệp Vụ' tab."""
    wb = Workbook()
    summary_ws = wb.active
    summary_ws.title = "Summary by Employee"
    rollup_ws = wb.create_sheet(title="Detail by Employee")

    months = _iter_month_starts(start_date, end_date)
    tong_cong_sheets: list[tuple[date, object]] = []
    for m in months:
        tc_title = "Tổng Công" if len(months) == 1 else f"Tổng Công {m.strftime('%Y-%m')}"
        tong_cong_sheets.append((m, wb.create_sheet(title=tc_title)))

    detail_ws = wb.create_sheet(title="Daily Detail")
    action_ws = wb.create_sheet(title="Action Items")
    dash_ws = wb.create_sheet(title="Dashboard")
    trace_ws = wb.create_sheet(title="Rule Trace") if rule_trace_df is not None and not rule_trace_df.empty else None

    rules_ws = wb.create_sheet(title="Quy Tắc Nghiệp Vụ") if include_business_rules else None

    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    subtitle = f"Period: {start_date} to {end_date} | Generated: {stamp} | Source: dbo.tbl_AttendancePayrollFinal"

    period_label = f"{start_date} .. {end_date}"
    summary_df = build_summary_df(detail_df, period_label=period_label)
    action_df = build_action_items_df(summary_df, detail_df)
    _build_dashboard_sheet(dash_ws, summary_df, detail_df, start_date, end_date)
    _style_sheet(
        summary_ws,
        summary_df,
        title="PHÚ MINH KHANG — ATTENDANCE & PAYROLL SUMMARY",
        subtitle=subtitle,
        add_totals=True,
        highlight_exceptions=False,
    )
    _style_employee_rollup_sheet(
        rollup_ws,
        detail_df,
        title="PHÚ MINH KHANG — EMPLOYEE DETAIL & ROLLUP",
        subtitle=subtitle,
    )
    _style_sheet(
        detail_ws,
        detail_df,
        title="PHÚ MINH KHANG — DAILY ATTENDANCE DETAIL",
        subtitle=subtitle,
        add_totals=False,
        highlight_exceptions=True,
    )
    _style_action_items_sheet(
        action_ws,
        action_df,
        title="PHÚ MINH KHANG — ACTIONABLE PAYROLL & OPS ITEMS",
        subtitle=subtitle,
    )
    if not detail_df.empty and "Ngày Làm" in detail_df.columns:
        parsed_dates = pd.to_datetime(detail_df["Ngày Làm"], errors="coerce")
    else:
        parsed_dates = pd.Series(dtype="datetime64[ns]")
    for m, tc_ws in tong_cong_sheets:
        if not detail_df.empty and not parsed_dates.empty:
            mask = (parsed_dates.dt.year == m.year) & (parsed_dates.dt.month == m.month)
            month_df = detail_df.loc[mask]
        else:
            month_df = detail_df.iloc[0:0]
        _build_tong_cong_sheet(tc_ws, month_df, m, subtitle=subtitle, multi_branch_days=multi_branch_days)
    if trace_ws is not None and rule_trace_df is not None:
        _style_rule_trace_sheet(
            trace_ws,
            rule_trace_df,
            title="PHÚ MINH KHANG — BUSINESS RULE TRACEABILITY (BR-01..BR-03)",
            subtitle=f"{subtitle} | Source: dbo.vw_AttendanceRuleTraceCurrent",
        )
    if rules_ws is not None:
        _style_business_rules_sheet(rules_ws, subtitle=subtitle)
        rules_ws.sheet_state = "hidden"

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
        mb_rows = pd.read_sql_query(
            text(MULTI_BRANCH_SQL), engine, params={"start_date": args.start_date, "end_date": args.end_date}
        )
        try:
            rule_trace_df: pd.DataFrame | None = pd.read_sql_query(
                text(RULE_TRACE_SQL), engine, params={"start_date": args.start_date, "end_date": args.end_date}
            )
        except Exception as exc:
            log.warning("Rule Trace view unavailable (skipping tab): %s", exc)
            rule_trace_df = None
    finally:
        engine.dispose()

    multi_branch_days: set[tuple[str, date]] = set()
    for emp_val, dt_val in zip(mb_rows.get("employeeNum", []), mb_rows.get("punchDate", []), strict=True):
        if pd.notna(emp_val) and pd.notna(dt_val):
            parsed_dt = pd.to_datetime(dt_val).date()
            multi_branch_days.add((str(emp_val).strip().upper(), parsed_dt))

    export_workbook(
        detail_df,
        out_path,
        args.start_date,
        args.end_date,
        multi_branch_days=multi_branch_days,
        rule_trace_df=rule_trace_df,
    )
    log.info("Exported %d detail rows to %s", len(detail_df), out_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
