"""Unit tests for src.extractScheduleFromDriveExcel (dates, merges, NFC, layouts)."""
from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
import tempfile
import unittest

import openpyxl

from src.extractScheduleFromDriveExcel import (
    DateAmbiguityError,
    LayoutError,
    ScheduleRow,
    detect_duplicate_sources,
    lookup_key,
    parse_workbook,
    resolve_week_dates,
    rows_to_dataframe,
)


class DriveExcelExtractorTests(unittest.TestCase):
    def test_dmy_vs_mdy_disambiguation(self) -> None:
        wd = ["THỨ 2", "THỨ 3", "THỨ 4", "THỨ 5", "THỨ 6", "THỨ 7", "CHỦ NHẬT"]
        # Dec 21-27, 2026 in dd/mm/yyyy
        dates_dmy, fmt = resolve_week_dates(
            ["21/12/2026", "22/12/2026", "23/12/2026", "24/12/2026", "25/12/2026", "26/12/2026", "27/12/2026"],
            wd,
            target_week=52,
        )
        self.assertEqual(fmt, "DMY")
        self.assertEqual(dates_dmy[0], date(2026, 12, 21))

        # Same week in mm/dd/yyyy
        dates_mdy, fmt2 = resolve_week_dates(
            ["12/21/2026", "12/22/2026", "12/23/2026", "12/24/2026", "12/25/2026", "12/26/2026", "12/27/2026"],
            wd,
            target_week=52,
        )
        self.assertEqual(fmt2, "MDY")
        self.assertEqual(dates_mdy[0], date(2026, 12, 21))

        # Ambiguous-looking day numbers (1..7) still resolve uniquely via consecutive-day rule!
        dates_seq, fmt3 = resolve_week_dates(
            ["07/12/2026", "08/12/2026", "09/12/2026", "10/12/2026", "11/12/2026", "12/12/2026", "13/12/2026"],
            wd,
            target_week=50,
        )
        self.assertEqual(fmt3, "DMY")
        self.assertEqual(dates_seq[0], date(2026, 12, 7))

        # Wrong week fails closed
        with self.assertRaises(DateAmbiguityError):
            resolve_week_dates(
                ["21/12/2026", "22/12/2026", "23/12/2026", "24/12/2026", "25/12/2026", "26/12/2026", "27/12/2026"],
                wd,
                target_week=51,
            )

    def test_vietnamese_nfc_preserves_diacritics(self) -> None:
        self.assertNotEqual(lookup_key("C. TIẾN"), lookup_key("C. TIÊN"))
        self.assertEqual(lookup_key("  tài   bs "), "TÀI BS")

    def test_branch_tab_parses_merges_and_multiline_shifts(self) -> None:
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "DĨ AN "
        ws.cell(2, 2, "LỊCH LÀM VIỆC CN DĨ AN TUẦN 52")
        ws.cell(3, 2, "VỊ TRÍ")
        ws.cell(3, 3, "CA LÀM VIỆC")
        ws.cell(3, 4, "NGÀY THÁNG")
        for i in range(7):
            ws.cell(3, 5 + i, datetime(2026, 12, 21 + i))
        ws.cell(4, 4, "GIỜ LÀM VIỆC")
        for i, lbl in enumerate(["THỨ 2", "THỨ 3", "THỨ 4", "THỨ 5", "THỨ 6", "THỨ 7", "CHỦ NHẬT"]):
            ws.cell(4, 5 + i, lbl)
        ws.cell(5, 2, "KHO HÀNG")
        ws.merge_cells("B5:B6")
        ws.cell(5, 3, " CN4_KH_Ca1\n CN4_KH_Ca2")
        ws.cell(5, 4, "03:00-11:00\n12:00-15:00")
        ws.cell(5, 5, "A PHI")
        ws.cell(6, 3, "CN4_TX_Ca3")
        ws.cell(6, 4, "04:00-.....")
        ws.cell(6, 5, "A CHÂU\nTÀI BS ")

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "tuan_52.xlsx"
            wb.save(p)
            rows, meta = parse_workbook(p, target_week=52)

        self.assertEqual(len(meta), 1)
        self.assertEqual(meta[0]["layout"], "branch_tabs")
        # 2 shifts for A PHI + 2 employees on row 6 = 4 rows
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[2].work_position, "KHO HÀNG")  # inherited via merge!
        self.assertEqual({r.employee_key for r in rows}, {"A PHI", "A CHÂU", "TÀI BS"})

    def test_rows_to_dataframe_maps_known_and_flags_unresolved(self) -> None:
        sample = [
            ScheduleRow(
                source_file="Tuan_52.xlsx",
                tab_name="DĨ AN ",
                branch="DĨ AN",
                week=52,
                work_date="2026-12-24",
                weekday="THỨ 5",
                work_position="TÀI XẾ GN",
                shift_code="CN4_TX_Ca3",
                work_hours="04:00-.....",
                break_minutes=None,
                employee_raw="A CHÂU",
                employee_key="A CHÂU",
            ),
            ScheduleRow(
                source_file="Tuan_52.xlsx",
                tab_name="DĨ AN ",
                branch="DĨ AN",
                week=52,
                work_date="2026-12-24",
                weekday="THỨ 5",
                work_position="TÀI XẾ GN",
                shift_code="CN4_TX_Ca3",
                work_hours="04:00-.....",
                break_minutes=None,
                employee_raw="TÀI BS",
                employee_key="TÀI BS",
            ),
        ]
        df, unresolved = rows_to_dataframe(
            sample,
            nick_to_id={"A CHÂU": "PMK00099"},
            id_to_nick={"PMK00099": "A CHÂU"},
            executed_by="tester",
        )
        self.assertEqual(len(df), 2)
        self.assertEqual(df.loc[0, "employeeNum"], "PMK00099")
        self.assertEqual(df.loc[0, "branch"], "CN DĨ AN")
        self.assertEqual(df.loc[0, "extractedPicName"], "Tuan_52.xlsx#DĨ AN")
        self.assertEqual(unresolved, ["DĨ AN:2026-12-24:TÀI BS"])

    def test_target_year_and_duplicate_source_guard(self) -> None:
        wd = ["THỨ 2", "THỨ 3", "THỨ 4", "THỨ 5", "THỨ 6", "THỨ 7", "CHỦ NHẬT"]
        with self.assertRaises(DateAmbiguityError):
            resolve_week_dates(
                ["21/12/2026", "22/12/2026", "23/12/2026", "24/12/2026", "25/12/2026", "26/12/2026", "27/12/2026"],
                wd,
                target_week=52,
                target_year=2027,
            )
        with self.assertRaises(LayoutError):
            detect_duplicate_sources(
                [
                    {"file": "Tuan_52.xlsx", "tab": "BVB", "branch": "BVB", "iso_year": 2026, "week": 52},
                    {"file": "Tuan_52_v2.xlsx", "tab": "BVB", "branch": "BVB", "iso_year": 2026, "week": 52},
                ]
            )


if __name__ == "__main__":
    unittest.main()
