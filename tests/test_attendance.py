"""Unit tests for PMK HR Attendance helpers and validation."""
from __future__ import annotations

from datetime import date
import unittest

from src.common import clean, make_lookup_key, remove_accents


class CommonHelperTests(unittest.TestCase):
    def test_clean_preserves_dots_and_nfc(self) -> None:
        self.assertEqual(clean("  A.  TIẾN \n"), "A. TIẾN")
        self.assertEqual(clean(1234.0), "1234")
        self.assertEqual(clean(None), "")

    def test_remove_accents_handles_vietnamese_d(self) -> None:
        self.assertEqual(remove_accents("CN1_CĐ_Ca1"), "CN1_CD_Ca1")
        self.assertEqual(remove_accents("đêm"), "dem")

    def test_make_lookup_key_keeps_tone_marks(self) -> None:
        self.assertNotEqual(make_lookup_key("A ÂN"), make_lookup_key("A AN"))
        self.assertEqual(make_lookup_key("A. MINH"), make_lookup_key("A MINH"))


class PicExtractParsingTests(unittest.TestCase):
    def setUp(self) -> None:
        try:
            from src import extractScheduleFromPic
        except ImportError as exc:
            self.skipTest(f"Optional dependency missing for extractScheduleFromPic: {exc}")
        self.mod = extractScheduleFromPic

    def test_parse_date_formats(self) -> None:
        self.assertEqual(self.mod.parse_date("24/11/2026"), date(2026, 11, 24))
        self.assertEqual(self.mod.parse_date("01-12-2026"), date(2026, 12, 1))
        self.assertIsNone(self.mod.parse_date("not-a-date"))

    def test_parse_hours_multi_and_open(self) -> None:
        self.assertEqual(self.mod.parse_hours(["06:30-11:30", "13:00-18:00"]), "06:30-11:30 ** 13:00-18:00")
        self.assertEqual(self.mod.parse_hours(["04:00-....."]), "04:00-")


class ReviewedToSqlParsingTests(unittest.TestCase):
    def setUp(self) -> None:
        try:
            from src import ingestReviewedToMssql
        except ImportError as exc:
            self.skipTest(f"Optional dependency missing for ingestReviewedToMssql: {exc}")
        self.mod = ingestReviewedToMssql

    def test_to_bit(self) -> None:
        self.assertEqual(self.mod.to_bit("TRUE"), 1)
        self.assertEqual(self.mod.to_bit("Có"), 1)
        self.assertEqual(self.mod.to_bit("FALSE"), 0)
        self.assertEqual(self.mod.to_bit(""), 0)
        self.assertIsNone(self.mod.to_bit("MAYBE"))

    def test_parse_rows_holds_back_invalid_employee_day(self) -> None:
        rows = [
            (
                2,
                {
                    "Mã Nhân Viên": "PMK001",
                    "Tên Nhân Viên": "Nguyen Van A",
                    "Tên Thường gọi": "A",
                    "Ngày Làm Việc": "2026-12-07",
                    "Ca Làm Việc": "CN1_SH_CA1",
                    "Cho Phép Vào Sớm": "FALSE",
                    "Cho Phép Về Trễ": "FALSE",
                    "Người Cập Nhật": "Reviewer",
                    "Người Duyệt": "Approver",
                    "Ghi Chú": "",
                },
            ),
            (
                3,
                {
                    "Mã Nhân Viên": "PMK001",
                    "Tên Nhân Viên": "Nguyen Van A",
                    "Tên Thường gọi": "A",
                    "Ngày Làm Việc": "2026-12-07",
                    "Ca Làm Việc": "BAD_SHIFT",
                    "Cho Phép Vào Sớm": "FALSE",
                    "Cho Phép Về Trễ": "FALSE",
                    "Người Cập Nhật": "Reviewer",
                    "Người Duyệt": "Approver",
                    "Ghi Chú": "",
                },
            ),
        ]
        df, problems, stats = self.mod.parse_rows(rows, {"CN1_SH_CA1"}, window_all=True)
        self.assertTrue(df.empty)
        self.assertEqual(stats["invalid_rows"], 1)
        self.assertEqual(stats["blocked_rows"], 1)
        self.assertEqual(len(problems), 2)


class ExportReportTests(unittest.TestCase):
    def test_export_workbook_builds_summary_and_detail_sheets(self) -> None:
        from datetime import time
        from pathlib import Path
        import tempfile

        from openpyxl import load_workbook
        import pandas as pd

        from src.exportPayrollReport import export_workbook

        df = pd.DataFrame(
            [
                {
                    "Ngày Làm": date(2026, 11, 1),
                    "Chi Nhánh": "CN1",
                    "Mã Chấm Công": "101",
                    "Mã Nhân Viên": "PMK001",
                    "Tên Nhân Viên": "Nguyen Van A",
                    "Phòng Ban": "KHO",
                    "Chức Vụ": "NV",
                    "Ca": "CN1_SH_CA1",
                    "Giờ Ca Bắt Đầu": time(8, 0),
                    "Giờ Ca Kết Thúc": time(17, 0),
                    "Chấm Lần 1": time(8, 5),
                    "Chấm Lần 2": time(17, 0),
                    "Chấm Lần 3": None,
                    "Chấm Lần 4": None,
                    "Vào Trễ": 5,
                    "Ra Sớm": 0,
                    "Tổng Số Phút Làm": 480,
                    "Tổng Số Phút OT": 0,
                    "Tổng Số Phút - Ca Ngày": 480,
                    "Tổng Số Phút - Ca Đêm": 0,
                    "Công": 1.0,
                    "Trạng Thái Chấm Công": "Paired Punches",
                }
            ]
        )
        with tempfile.TemporaryDirectory() as tmp:
            out = export_workbook(df, Path(tmp) / "out.xlsx", "2026-11-01", "2026-11-30")
            wb = load_workbook(out)
            self.assertEqual(
                wb.sheetnames,
                ["Summary by Employee", "Detail by Employee", "Daily Detail", "Action Items", "Dashboard", "Quy Tắc Nghiệp Vụ"],
            )
            for name in wb.sheetnames:
                self.assertEqual(len(wb[name]._images), 1, f"Missing logo on sheet {name}")
            self.assertEqual(len(wb["Dashboard"]._charts), 2)
            self.assertEqual(wb["Summary by Employee"]["A6"].value, "TOTAL")
            self.assertEqual(wb["Detail by Employee"]["A5"].value, "1 shifts")
            self.assertEqual(wb["Detail by Employee"].row_dimensions[6].outlineLevel, 1)
            self.assertEqual(wb["Detail by Employee"]["A7"].value, "GRAND TOTAL")
            self.assertEqual(wb["Daily Detail"]["D5"].value, "PMK001")

    def test_build_summary_groups_same_employee_num_across_name_variants(self) -> None:
        import pandas as pd

        from src.exportPayrollReport import build_summary_df

        df = pd.DataFrame(
            [
                {
                    "Mã Nhân Viên": "PMK00163",
                    "Mã Chấm Công": "30",
                    "Tên Nhân Viên": "T.T Le Trinh",
                    "Chi Nhánh": "CN1",
                    "Phòng Ban": "KHO",
                    "Chức Vụ": "NV",
                    "Ca": "CN1_SH_CA1",
                    "Công": 1.0,
                    "Tổng Số Phút Làm": 480,
                    "Tổng Số Phút OT": 0,
                    "Tổng Số Phút - Ca Ngày": 480,
                    "Tổng Số Phút - Ca Đêm": 0,
                    "Vào Trễ": 0,
                    "Ra Sớm": 0,
                    "Trạng Thái Chấm Công": "Paired Punches",
                },
                {
                    "Mã Nhân Viên": "pmk00163",
                    "Mã Chấm Công": "30",
                    "Tên Nhân Viên": "T.T. Le Trinh",
                    "Chi Nhánh": "CN1",
                    "Phòng Ban": "KHO",
                    "Chức Vụ": "NV",
                    "Ca": "CN1_SH_CA2",
                    "Công": 1.0,
                    "Tổng Số Phút Làm": 480,
                    "Tổng Số Phút OT": 0,
                    "Tổng Số Phút - Ca Ngày": 480,
                    "Tổng Số Phút - Ca Đêm": 0,
                    "Vào Trễ": 0,
                    "Ra Sớm": 0,
                    "Trạng Thái Chấm Công": "Paired Punches",
                },
            ]
        )
        summary = build_summary_df(df, period_label="2026-11-01 .. 2026-11-30")
        self.assertEqual(list(summary.columns)[0], "Ngày Làm")
        self.assertEqual(summary.iloc[0]["Ngày Làm"], "2026-11-01 .. 2026-11-30")
        self.assertEqual(len(summary), 1)
        self.assertEqual(int(summary.iloc[0]["Số Ca"]), 2)
        self.assertEqual(float(summary.iloc[0]["Tổng Công"]), 2.0)
        self.assertEqual(float(summary.iloc[0]["Tổng Giờ Làm"]), 16.0)


class RunDailyTests(unittest.TestCase):
    def test_compute_window(self) -> None:
        from src.runAttendanceDaily import compute_window

        y, start, end = compute_window(date(2026, 12, 8), lookback_days=7)
        self.assertEqual(y, "2026-12-07")
        self.assertEqual(start, "2026-12-01")
        self.assertEqual(end, "2026-12-07")


if __name__ == "__main__":
    unittest.main()
