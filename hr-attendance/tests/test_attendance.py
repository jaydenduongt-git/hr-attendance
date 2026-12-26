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

    def test_tx_shift_keeps_sheet_early_late_flags(self) -> None:
        rows = [
            (
                2,
                {
                    "Mã Nhân Viên": "PMK00023",
                    "Tên Nhân Viên": "Driver A",
                    "Tên Thường gọi": "A",
                    "Ngày Làm Việc": "2026-12-07",
                    "Ca Làm Việc": "CN1_TX_CA1",
                    "Cho Phép Vào Sớm": "0",
                    "Cho Phép Về Trễ": "0",
                    "Người Cập Nhật": "HR",
                    "Người Duyệt": "",
                    "Ghi Chú": "",
                },
            ),
        ]
        df, problems, _ = self.mod.parse_rows(rows, {"CN1_TX_CA1"}, window_all=True)
        self.assertEqual(problems, [])
        self.assertEqual(int(df.iloc[0]["allowCheckInEarly"]), 0)
        self.assertEqual(int(df.iloc[0]["allowCheckOutLate"]), 0)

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
                [
                    "Summary by Employee",
                    "Detail by Employee",
                    "Tổng Công",
                    "Daily Detail",
                    "Action Items",
                    "Dashboard",
                    "Quy Tắc Nghiệp Vụ",
                ],
            )
            for name in wb.sheetnames:
                self.assertEqual(len(wb[name]._images), 1, f"Missing logo on sheet {name}")
            self.assertEqual(len(wb["Dashboard"]._charts), 2)
            self.assertEqual(wb["Summary by Employee"]["A6"].value, "TOTAL")
            self.assertEqual(wb["Detail by Employee"]["A5"].value, "1 shifts")
            self.assertEqual(wb["Detail by Employee"].row_dimensions[6].outlineLevel, 1)
            self.assertEqual(wb["Detail by Employee"]["A7"].value, "GRAND TOTAL")
            # Detail by Employee converts the 4 minute columns to hours with 2 decimals
            det_ws = wb["Detail by Employee"]
            self.assertEqual(
                [det_ws.cell(4, c).value for c in range(17, 21)],
                ["Tổng Giờ Làm", "Tổng Giờ OT", "Giờ Ca Ngày", "Giờ Ca Đêm"],
            )
            for col_idx, expected_val in ((17, 8.0), (18, 0.0), (19, 8.0), (20, 0.0)):
                self.assertAlmostEqual(float(det_ws.cell(6, col_idx).value), expected_val)
                self.assertIn("#,##0.00", det_ws.cell(6, col_idx).number_format)
                col_ltr = det_ws.cell(5, col_idx).column_letter
                self.assertEqual(det_ws.cell(5, col_idx).value, f"=SUBTOTAL(9,{col_ltr}6:{col_ltr}6)")
                self.assertEqual(det_ws.cell(7, col_idx).value, f"=SUBTOTAL(9,{col_ltr}5:{col_ltr}6)")
            # Daily Detail remains in original minutes
            self.assertEqual(wb["Daily Detail"]["D5"].value, "PMK001")
            self.assertEqual(wb["Daily Detail"].cell(4, 17).value, "Tổng Số Phút Làm")
            self.assertEqual(wb["Daily Detail"].cell(5, 17).value, 480)
            # Summary by Employee remains unchanged (8.00 hours)
            self.assertAlmostEqual(float(wb["Summary by Employee"]["J5"].value), 8.0)
            # Tổng Công layout & grouped banners, populated AL:AO (Night/Day/OT), blank F:AJ and AP:AS
            tc_ws = wb["Tổng Công"]
            self.assertTrue(tc_ws.row_dimensions[4].hidden)
            self.assertEqual(tc_ws["A6"].value, "STT")
            self.assertEqual(tc_ws["AK6"].value, "TỔNG \nCỘNG")
            self.assertEqual(tc_ws["AM6"].value, "3 cột này sẽ bao gồm tất cả ngày đi làm")
            self.assertEqual(tc_ws["AP6"].value, "GIỜ NGÀY LỄ")
            self.assertEqual(tc_ws["AR6"].value, "GIỜ NGÀY NGHỈ CA (không cố định ngày)")
            self.assertEqual(tc_ws["AM7"].value, "Giờ Ca Đêm")
            self.assertEqual(tc_ws["AN7"].value, "Giờ Ca Ngày")
            self.assertEqual(tc_ws["AO7"].value, "Giờ OT")
            self.assertIn("Giờ Ca Đêm", tc_ws["AP7"].value)
            self.assertIn("bằng giờ ngày + giờ OT", tc_ws["AQ7"].value)
            self.assertIn("ngày nghỉ ca", tc_ws["AR7"].value)
            self.assertIn("bằng giờ ngày + giờ OT", tc_ws["AS7"].value)
            self.assertEqual(tc_ws["A9"].value, "I")
            self.assertEqual(tc_ws["B9"].value, "BỘ PHẬN KHO")
            self.assertEqual(tc_ws["B10"].value, "PMK001")
            # 2026-11-01 (day 1 -> col F=6) has 480 min = 8.0 hours; other days blank
            self.assertAlmostEqual(float(tc_ws.cell(10, 6).value), 8.0)
            for c_idx in range(7, 37):
                self.assertIsNone(tc_ws.cell(10, c_idx).value)
            for c_idx in range(42, 46):
                self.assertIsNone(tc_ws.cell(10, c_idx).value)
            self.assertEqual(tc_ws["AK10"].value, "=SUM(F10:AJ10)")
            self.assertAlmostEqual(float(tc_ws["AL10"].value), 8.0)
            self.assertAlmostEqual(float(tc_ws["AM10"].value), 0.0)  # Night
            self.assertAlmostEqual(float(tc_ws["AN10"].value), 8.0)  # Day
            self.assertAlmostEqual(float(tc_ws["AO10"].value), 0.0)  # OT
            self.assertEqual(tc_ws["A11"].value, "TỔNG CỘNG")

    def test_detail_hours_precision_and_multimonth_tong_cong(self) -> None:
        from datetime import time
        from pathlib import Path
        import tempfile

        from openpyxl import load_workbook
        import pandas as pd

        from src.exportPayrollReport import export_workbook

        rows = [
            {
                "Ngày Làm": date(2026, 11, 2),
                "Chi Nhánh": "CN1",
                "Mã Chấm Công": "101",
                "Mã Nhân Viên": "PMK001",
                "Tên Nhân Viên": "Nguyen Van A",
                "Phòng Ban": "KHO",
                "Chức Vụ": "NV",
                "Ca": f"CA{i}",
                "Giờ Ca Bắt Đầu": time(8, 0),
                "Giờ Ca Kết Thúc": time(17, 0),
                "Chấm Lần 1": time(8, 0),
                "Chấm Lần 2": time(8, 20),
                "Chấm Lần 3": None,
                "Chấm Lần 4": None,
                "Vào Trễ": 0,
                "Ra Sớm": 0,
                "Tổng Số Phút Làm": 20,
                "Tổng Số Phút OT": 15,
                "Tổng Số Phút - Ca Ngày": 20,
                "Tổng Số Phút - Ca Đêm": 0,
                "Công": 0.0,
                "Trạng Thái Chấm Công": "Paired Punches",
            }
            for i in range(1, 4)
        ]
        # Same employee works in a second department in Nov and in Dec
        rows.append(
            {
                "Ngày Làm": date(2026, 11, 3),
                "Chi Nhánh": "CN2",
                "Mã Chấm Công": "101",
                "Mã Nhân Viên": "PMK001",
                "Tên Nhân Viên": "Nguyen Van A",
                "Phòng Ban": "VAN_HANH",
                "Chức Vụ": "NV",
                "Ca": "CA1",
                "Giờ Ca Bắt Đầu": time(8, 0),
                "Giờ Ca Kết Thúc": time(10, 0),
                "Chấm Lần 1": time(8, 0),
                "Chấm Lần 2": time(10, 0),
                "Chấm Lần 3": None,
                "Chấm Lần 4": None,
                "Vào Trễ": 0,
                "Ra Sớm": 0,
                "Tổng Số Phút Làm": 120,
                "Tổng Số Phút OT": 0,
                "Tổng Số Phút - Ca Ngày": 60,
                "Tổng Số Phút - Ca Đêm": 60,
                "Công": 0.5,
                "Trạng Thái Chấm Công": "Paired Punches",
            }
        )
        rows.append(
            {
                "Ngày Làm": date(2026, 12, 5),
                "Chi Nhánh": "CN1",
                "Mã Chấm Công": "101",
                "Mã Nhân Viên": "PMK001",
                "Tên Nhân Viên": "Nguyen Van A",
                "Phòng Ban": "",
                "Chức Vụ": "NV",
                "Ca": "CA1",
                "Giờ Ca Bắt Đầu": time(8, 0),
                "Giờ Ca Kết Thúc": time(12, 0),
                "Chấm Lần 1": time(8, 0),
                "Chấm Lần 2": time(12, 0),
                "Chấm Lần 3": None,
                "Chấm Lần 4": None,
                "Vào Trễ": 0,
                "Ra Sớm": 0,
                "Tổng Số Phút Làm": 240,
                "Tổng Số Phút OT": 0,
                "Tổng Số Phút - Ca Ngày": 240,
                "Tổng Số Phút - Ca Đêm": 0,
                "Công": 0.5,
                "Trạng Thái Chấm Công": "Paired Punches",
            }
        )
        df = pd.DataFrame(rows)
        with tempfile.TemporaryDirectory() as tmp:
            out = export_workbook(df, Path(tmp) / "multi.xlsx", "2026-11-01", "2026-12-15")
            wb = load_workbook(out)
            self.assertIn("Tổng Công 2026-11", wb.sheetnames)
            self.assertIn("Tổng Công 2026-12", wb.sheetnames)
            for name in ("Tổng Công 2026-11", "Tổng Công 2026-12"):
                self.assertEqual(len(wb[name]._images), 1)
            # Detail by Employee stores full-precision float hours (20 min -> 0.3333...)
            self.assertAlmostEqual(float(wb["Detail by Employee"].cell(6, 17).value), 1.0 / 3.0, places=4)
            tc_nov = wb["Tổng Công 2026-11"]
            self.assertEqual(tc_nov["A9"].value, "I")
            self.assertEqual(tc_nov["B9"].value, "BỘ PHẬN KHO")
            self.assertEqual(tc_nov["A10"].value, 1)
            self.assertAlmostEqual(float(tc_nov["G10"].value), 1.0)
            self.assertIsNone(tc_nov["F10"].value)
            self.assertAlmostEqual(float(tc_nov["AL10"].value), 1.0)
            self.assertAlmostEqual(float(tc_nov["AO10"].value), 0.75)  # OT moved AM->AO
            self.assertEqual(tc_nov["A11"].value, "II")
            self.assertEqual(tc_nov["B11"].value, "BỘ PHẬN VAN_HANH")
            self.assertEqual(tc_nov["A12"].value, 1)
            self.assertAlmostEqual(float(tc_nov["H12"].value), 2.0)
            self.assertAlmostEqual(float(tc_nov["AL12"].value), 2.0)
            self.assertAlmostEqual(float(tc_nov["AM12"].value), 1.0)  # Night moved AO->AM
            self.assertEqual(tc_nov["AL13"].value, "=SUM(AL9,AL11)")
            tc_dec = wb["Tổng Công 2026-12"]
            self.assertEqual(tc_dec["B9"].value, "CHƯA PHÂN BỘ PHẬN")
            self.assertAlmostEqual(float(tc_dec["J10"].value), 4.0)
            self.assertAlmostEqual(float(tc_dec["AL10"].value), 4.0)
            self.assertEqual(tc_dec["A11"].value, "TỔNG CỘNG")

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

    def test_tong_cong_highlights_late_and_multibranch(self) -> None:
        from pathlib import Path
        import tempfile

        import openpyxl
        import pandas as pd

        from src.exportPayrollReport import LATE_FILL, MULTI_BRANCH_FILL, export_workbook

        df = pd.DataFrame(
            [
                {
                    "Ngày Làm": date(2026, 12, 1),
                    "Chi Nhánh": "CN1",
                    "Mã Chấm Công": "10",
                    "Mã Nhân Viên": "PMK00010",
                    "Tên Nhân Viên": "Nguyen Van A",
                    "Phòng Ban": "Kho",
                    "Chức Vụ": "NV",
                    "Ca": "CA1",
                    "Giờ Ca Bắt Đầu": "08:00:00",
                    "Giờ Ca Kết Thúc": "17:00:00",
                    "Chấm Lần 1": "08:06:00",
                    "Chấm Lần 2": "17:00:00",
                    "Chấm Lần 3": None,
                    "Chấm Lần 4": None,
                    "Vào Trễ": 6,
                    "Ra Sớm": 0,
                    "Tổng Số Phút Làm": 534,
                    "Tổng Số Phút OT": 54,
                    "Tổng Số Phút - Ca Ngày": 480,
                    "Tổng Số Phút - Ca Đêm": 0,
                    "Công": 1.0,
                    "Trạng Thái Chấm Công": "Paired Punches",
                },
                {
                    "Ngày Làm": date(2026, 12, 2),
                    "Chi Nhánh": "CN1",
                    "Mã Chấm Công": "10",
                    "Mã Nhân Viên": "PMK00010",
                    "Tên Nhân Viên": "Nguyen Van A",
                    "Phòng Ban": "Kho",
                    "Chức Vụ": "NV",
                    "Ca": "CA1",
                    "Giờ Ca Bắt Đầu": "08:00:00",
                    "Giờ Ca Kết Thúc": "17:00:00",
                    "Chấm Lần 1": "08:00:00",
                    "Chấm Lần 2": "17:00:00",
                    "Chấm Lần 3": None,
                    "Chấm Lần 4": None,
                    "Vào Trễ": 0,
                    "Ra Sớm": 0,
                    "Tổng Số Phút Làm": 540,
                    "Tổng Số Phút OT": 60,
                    "Tổng Số Phút - Ca Ngày": 480,
                    "Tổng Số Phút - Ca Đêm": 0,
                    "Công": 1.0,
                    "Trạng Thái Chấm Công": "Paired Punches",
                },
                {
                    "Ngày Làm": date(2026, 12, 3),
                    "Chi Nhánh": "CN1",
                    "Mã Chấm Công": "10",
                    "Mã Nhân Viên": "PMK00010",
                    "Tên Nhân Viên": "Nguyen Van A",
                    "Phòng Ban": "Kho",
                    "Chức Vụ": "NV",
                    "Ca": "CA1",
                    "Giờ Ca Bắt Đầu": "08:00:00",
                    "Giờ Ca Kết Thúc": "17:00:00",
                    "Chấm Lần 1": "08:10:00",
                    "Chấm Lần 2": "17:00:00",
                    "Chấm Lần 3": None,
                    "Chấm Lần 4": None,
                    "Vào Trễ": 10,
                    "Ra Sớm": 0,
                    "Tổng Số Phút Làm": 530,
                    "Tổng Số Phút OT": 50,
                    "Tổng Số Phút - Ca Ngày": 480,
                    "Tổng Số Phút - Ca Đêm": 0,
                    "Công": 1.0,
                    "Trạng Thái Chấm Công": "Paired Punches",
                },
            ]
        )
        with tempfile.TemporaryDirectory() as td:
            out = export_workbook(
                df,
                Path(td) / "test.xlsx",
                "2026-12-01",
                "2026-12-31",
                multi_branch_days={("PMK00010", date(2026, 12, 2)), ("PMK00010", date(2026, 12, 3))},
            )
            wb = openpyxl.load_workbook(out)
            ws = wb["Tổng Công"]
            # Row 3 legend + Row 9 dept header + Row 10 PMK00010; F=day 1, G=day 2, H=day 3
            self.assertEqual(ws["F3"].value, "Chú thích:")
            self.assertEqual(ws["H3"].fill.fgColor.rgb, LATE_FILL.fgColor.rgb)
            self.assertEqual(ws["L3"].fill.fgColor.rgb, MULTI_BRANCH_FILL.fgColor.rgb)
            self.assertEqual(ws["Q3"].fill.fgColor.rgb, MULTI_BRANCH_FILL.fgColor.rgb)
            self.assertEqual(ws["Q3"].border.top.style, "medium")
            self.assertEqual(ws["F10"].fill.fgColor.rgb, LATE_FILL.fgColor.rgb)
            self.assertEqual(ws["G10"].fill.fgColor.rgb, MULTI_BRANCH_FILL.fgColor.rgb)
            self.assertEqual(ws["H10"].fill.fgColor.rgb, MULTI_BRANCH_FILL.fgColor.rgb)
            self.assertEqual(ws["H10"].border.top.style, "medium")


class RunDailyTests(unittest.TestCase):
    def test_compute_window(self) -> None:
        from src.runAttendanceDaily import compute_window

        y, start, end = compute_window(date(2026, 12, 8), lookback_days=7)
        self.assertEqual(y, "2026-12-07")
        self.assertEqual(start, "2026-12-01")
        self.assertEqual(end, "2026-12-07")


class ShiftPunchRulesTests(unittest.TestCase):
    def test_parse_shift_punch_rules_normalizes_codes(self) -> None:
        from src.syncShiftPunchRules import parse_shift_punch_rules

        rows = [
            ("Title", None, None, None),
            ("Bộ Phận", "Tên Ca", "Số lần chấm ra/vào", "Nghỉ Ca"),
            ("BÁN HÀNG", "CN1_XLDH_Ca1", "2", 30.0),
            ("KHO HÀNG", "CN1_TLVH_CĐ", 4.0, 90.0),
            ("KHO HÀNG", "", "2", None),
        ]
        rules = parse_shift_punch_rules(rows)
        self.assertEqual(set(rules.keys()), {"CN1_XLDH_CA1", "CN1_TLVH_CD"})
        self.assertEqual(rules["CN1_XLDH_CA1"]["expectedPunches"], 2)
        self.assertEqual(rules["CN1_XLDH_CA1"]["deptName"], "BÁN HÀNG")
        self.assertEqual(rules["CN1_TLVH_CD"]["expectedPunches"], 4)
        self.assertEqual(str(rules["CN1_TLVH_CD"]["breakMinutes"]), "90.00")

    def test_parse_shift_punch_rules_rejects_missing_headers(self) -> None:
        from src.syncShiftPunchRules import parse_shift_punch_rules

        with self.assertRaises(RuntimeError):
            parse_shift_punch_rules([("Foo", "Bar")])

    def test_parse_shift_punch_rules_rejects_non_integer_and_conflicts(self) -> None:
        from src.syncShiftPunchRules import parse_shift_punch_rules

        with self.assertRaises(RuntimeError):
            parse_shift_punch_rules([("Tên Ca", "Số lần chấm ra/vào"), ("CN1_A", "2.5")])

        with self.assertRaises(RuntimeError):
            parse_shift_punch_rules([("Tên Ca", "Số lần chấm ra/vào"), ("CN1_A", "2"), ("CN1_Á", "4")])

        with self.assertRaises(RuntimeError):
            parse_shift_punch_rules([("Tên Ca", "Số lần chấm ra/vào"), ("CN1_A", "")])

        with self.assertRaises(RuntimeError):
            parse_shift_punch_rules([("Tên Ca", "Số lần chấm ra/vào"), ("CN1_A",)])

        with self.assertRaises(RuntimeError):
            parse_shift_punch_rules([("Tên Ca", "Số lần chấm ra/vào"), ("CN1_A", "2.0000000000000001")])

    def test_apply_scd2_tracks_insert_unchanged_update_and_expire(self) -> None:
        from sqlalchemy import create_engine, text

        from src.syncShiftPunchRules import apply_scd2_shift_punch_rules, parse_shift_punch_rules

        engine = create_engine("sqlite:///:memory:")
        with engine.begin() as conn:
            conn.execute(text("ATTACH DATABASE ':memory:' AS dbo"))
            conn.execute(
                text(
                    """
                    CREATE TABLE dbo.tbl_ShiftPunchRules (
                        ruleId INTEGER PRIMARY KEY AUTOINCREMENT,
                        shiftCode TEXT NOT NULL,
                        rawShiftCode TEXT NOT NULL,
                        deptName TEXT,
                        roleCode TEXT,
                        branchCode TEXT,
                        shiftShortName TEXT,
                        shiftDescription TEXT,
                        shiftStartTime TEXT,
                        shiftEndTime TEXT,
                        expectedPunches INTEGER NOT NULL,
                        breakMinutes NUMERIC,
                        paidHours NUMERIC,
                        notes TEXT,
                        rowHash TEXT NOT NULL,
                        effectiveFrom TEXT NOT NULL,
                        effectiveTo TEXT,
                        isCurrent INTEGER NOT NULL,
                        sourceUpdatedDate TEXT NOT NULL
                    )
                    """
                )
            )
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX dbo.UX_tbl_ShiftPunchRules_Current "
                    "ON tbl_ShiftPunchRules (shiftCode) WHERE isCurrent = 1"
                )
            )

        r1 = parse_shift_punch_rules([("Tên Ca", "Số lần chấm ra/vào"), ("CN1_A", "2"), ("CN1_B", "4")])
        self.assertEqual(apply_scd2_shift_punch_rules(engine, r1), {"inserted": 2, "updated": 0, "expired": 0, "unchanged": 0})
        self.assertEqual(apply_scd2_shift_punch_rules(engine, r1), {"inserted": 0, "updated": 0, "expired": 0, "unchanged": 2})

        r2 = parse_shift_punch_rules([("Tên Ca", "Số lần chấm ra/vào"), ("CN1_A", "4"), ("CN1_C", "2")])
        self.assertEqual(apply_scd2_shift_punch_rules(engine, r2), {"inserted": 1, "updated": 1, "expired": 1, "unchanged": 0})

        with engine.connect() as conn:
            rows = conn.execute(
                text("SELECT shiftCode, expectedPunches, isCurrent, effectiveTo FROM dbo.tbl_ShiftPunchRules ORDER BY ruleId")
            ).fetchall()
        self.assertEqual(len(rows), 4)
        active = {r[0]: r[1] for r in rows if r[2] == 1}
        self.assertEqual(active, {"CN1_A": 4, "CN1_C": 2})
        expired = [r for r in rows if r[2] == 0]
        self.assertEqual(len(expired), 2)
        self.assertTrue(all(r[3] is not None for r in expired))

    def test_parse_shift_punch_rules_rejects_overflow_and_non_finite(self) -> None:
        from src.syncShiftPunchRules import parse_shift_punch_rules

        for bad_punches, bad_break in [("Infinity", "0"), ("2147483648", "0"), ("2", "99999999.999"), ("2", "1e40")]:
            with self.assertRaises(RuntimeError):
                parse_shift_punch_rules([("Tên Ca", "Số lần chấm ra/vào", "Nghỉ Ca"), ("CN1_X", bad_punches, bad_break)])

    def test_payroll_sp_guards_punch_culling_overnight_and_fixed10h(self) -> None:
        from pathlib import Path

        sp_path = Path(__file__).resolve().parents[1] / "sql" / "procedures" / "usp_RefreshAttendancePayroll.sql"
        sql_text = sp_path.read_text(encoding="utf-8")
        # HasNext/HasPrev must require punch outside current shift and closer to neighbor shift
        self.assertIn("p.clock3_dt > p.ShiftEndDT", sql_text)
        self.assertIn("p.clock1_dt < p.ShiftStartDT", sql_text)
        self.assertIn("p.NextShiftStartDT = p.ShiftEndDT AND p.clock3_dt >= DATEADD(MINUTE, -90, p.ShiftEndDT)", sql_text)
        # Same-day touching shift pairs (e.g. 11:00-18:00 + 18:00-22:00) pool punches and keep '4 Punches' flag
        self.assertIn("CTE_TouchingMeta AS", sql_text)
        self.assertIn("WHEN f.UseTouchBlock = 1 AND f.BlockTotal >= 4 THEN '4 Punches'", sql_text)
        self.assertIn("WHEN f.UseTouchBlock = 1 AND f.BlockTotal IN (2, 3) THEN 'Paired Punches'", sql_text)
        # BR-01..BR-03: fixed 60m break deduction on touching 2-shift pairs + Rule Traceability
        self.assertIn("CTE_BreakFlagged AS", sql_text)
        self.assertIn("THEN 60 ELSE 0 END AS TouchBreakDeductMin", sql_text)
        self.assertIn("INSERT INTO dbo.tbl_AttendanceRuleTrace", sql_text)
        for rule_id in ("BR-00.1", "BR-01.1", "BR-01.2", "BR-02.1", "BR-02.2", "BR-02.3", "BR-03.1"):
            self.assertIn(f"'{rule_id}'", sql_text)
        # Gapped 2-punch pair pooling (0 < gap <= 120m, BlockTotal = 2 only) + Lunch-bridge override
        self.assertIn("IsGappedPair", sql_text)
        self.assertIn("p.IsGappedPair = 1 AND p.BlockTotal = 2", sql_text)
        self.assertIn("IsLunchBridge", sql_text)
        self.assertIn("p.IsGappedPair = 1 AND p.IsLunchBridge = 1 THEN p.NextShiftStartDT", sql_text)
        self.assertIn("'BR-01.3'", sql_text)
        # Option B: manual touching PHAT_SINH_* pairs with 1 main shift at gap=0, excluding PHAT_SINH_AUTO_*
        self.assertIn("PHAT\\_SINH\\_AUTO\\_%' ESCAPE '\\'", sql_text)
        self.assertIn("TouchingPairCount = 2 AND f.MinPairEnd = f.MaxPairStart", sql_text)
        self.assertIn("AND f.HasTxShift = 0", sql_text)
        # Auto extra shift (BR-03) when extraShiftFlag = 1 on regular shift row
        self.assertIn("PHAT_SINH_AUTO_", sql_text)
        self.assertIn("extraShiftFlag", sql_text)
        # 2-punch first/last selection must check original TotalPunches > 2 and guard next-day / extra-shift bleed via DATETIME
        self.assertIn("c.HasNext = 0 AND c.HasPrev = 0 AND c.TotalPunches > 2", sql_text)
        self.assertIn("(ISNULL(c.allowCheckOutLate, 0) = 0 OR c.last_dt >= DATEADD(MINUTE, 120, c.ShiftEndDT))", sql_text)
        self.assertIn("AND f.c2_dt > f.ShiftEndDT AND ISNULL(f.allowCheckOutLate, 0) <> 1", sql_text)
        # Midnight +86400 rollover must guard against clamping inversions while preserving midnight OT
        self.assertIn("DATEDIFF(SECOND, p.clock1Adj, COALESCE(p.clock4Adj, p.clock2Adj)) + 86400 <= 57600", sql_text)
        self.assertIn("DATEDIFF(SECOND, o.clock1Adj, COALESCE(o.clock4Adj, o.clock2Adj)) + 86400 <= 57600", sql_text)
        # 4-punch unpaid break: split into [clock1->clock2] + [clock3->clock4] (never hardcode 0 AS p2_a)
        self.assertNotIn("0 AS p2_a,", sql_text)
        self.assertIn("DATEDIFF(SECOND, p.clock3Adj, p.clock4Adj)", sql_text)
        self.assertIn("END AS p2_a,", sql_text)
        self.assertIn("END AS p2_r,", sql_text)
        # Option C unified non-destructive punch debounce (15m=900s clusters) + flag-aware outer selection + DATETIME clock1Adj clamp + symmetric rollover guards
        self.assertIn("DATEDIFF(SECOND, x.prev_dt, x.GioCham) > 900", sql_text)
        self.assertIn("COALESCE(MAX(CASE WHEN agg.c_min <= agg.shift_start_dt THEN agg.clusterId END) OVER (), 1) AS in_cid", sql_text)
        self.assertIn("MIN(CASE WHEN b1.clusterId > b1.in_cid", sql_text)
        self.assertIn("(b1.allow_late = 1 OR DATEDIFF(MINUTE, b1.shift_end_dt, b1.c_max) <= 60)", sql_text)
        self.assertIn("WHEN db4.hasUni = 1 AND spr.expectedPunches = 2 THEN db4.db4_dt", sql_text)
        self.assertIn("WHEN db4.hasUni = 1 AND spr.expectedPunches = 4 AND db4.midCnt = 2 THEN 4", sql_text)
        self.assertIn("ep.PrevPunchDT IS NOT NULL AND ep.PrevPunchDT <= c.WindowStart", sql_text)
        self.assertIn("AND f.c1_dt IS NOT NULL AND f.c1_dt < f.ShiftStartDT", sql_text)
        self.assertIn("THEN CASE WHEN p.clock2 < p.clock1 THEN CASE WHEN (p.shiftEndTime < p.shiftStartTime OR p.shiftStartTime IS NULL) THEN DATEDIFF(SECOND, p.clock1, p.clock2) + 86400 ELSE 0 END", sql_text)
        self.assertIn("THEN CASE WHEN p.clock4 < p.clock3 THEN CASE WHEN (p.shiftEndTime < p.shiftStartTime OR p.shiftStartTime IS NULL) THEN DATEDIFF(SECOND, p.clock3, p.clock4) + 86400 ELSE 0 END", sql_text)
        self.assertIn("'BR-00.2'", sql_text)
        self.assertIn("p.clock2 < p.clock1 AND (p.shiftEndTime < p.shiftStartTime OR p.shiftStartTime IS NULL)", sql_text)
        self.assertIn("WHEN d.finalMin > 960 AND d.isFixed10h = 0 THEN 'FAIL'", sql_text)
        # %TX% 10h floor requires >= 4 raw punches (2-punch days pay actual time)
        self.assertIn("CTE_DailyPunchCounts AS", sql_text)
        self.assertIn("f.HasTxShift = 1 AND f.DailyRawPunchCount >= 4 AND f.DailyTotalTimeAdj < 600", sql_text)
        # Fixed 10h override for PMK00018/PMK00062 restored
        self.assertIn("CASE WHEN d.employeeNum IN ('PMK00018', 'PMK00062') THEN 1 ELSE 0 END AS IsFixed10hEmp", sql_text)
        # Cross-day shift sequencing via #ShiftEdges with nullable attendanceRowId and 600-min neighbor cap
        self.assertIn("CREATE TABLE #ShiftEdges", sql_text)
        self.assertIn("DATEDIFF(MINUTE, b.BaseEndDT, s.nStart) <= 600", sql_text)
        self.assertIn("DATEDIFF(MINUTE, s.pEnd, b.BaseStartDT) <= 600", sql_text)
        # Pre-shift detached-session guard & ad-hoc Ca Phát Sinh pipeline
        self.assertIn("INTO #EmployeePunches", sql_text)
        self.assertIn("c.PrevPunchDT <= p.WindowStart", sql_text)
        self.assertIn("tbl_AttendanceExtraShiftCandidate", sql_text)
        self.assertIn("tbl_AttendanceExtraShiftApproved", sql_text)
        # allowCheckOutLate=1 extends WindowEnd to NextShiftStartDT - 30m
        self.assertIn("s.PrevAllowCheckOutLate = 1 AND ISNULL(s.allowCheckInEarly, 0) = 0", sql_text)
        self.assertIn("ISNULL(s.allowCheckOutLate, 0) = 1 AND s.NextAllowCheckInEarly = 0", sql_text)

    def test_integrity_risk_views_and_hr_adjustment_ledger_contracts(self) -> None:
        from pathlib import Path

        base = Path(__file__).resolve().parents[1] / "sql"
        risk_sql = (base / "ddl" / "010_integrity_risk_view.sql").read_text(encoding="utf-8")
        adj_sql = (base / "ddl" / "011_hr_adjustment_ledger.sql").read_text(encoding="utf-8")
        sp_sql = (base / "procedures" / "usp_AttendanceAdjustments.sql").read_text(encoding="utf-8")

        # Phase 1: Integrity risk views & append-only disposition table
        self.assertIn("CREATE OR ALTER VIEW dbo.vw_AttendanceIntegrityRisk", risk_sql)
        self.assertIn("CREATE OR ALTER VIEW dbo.vw_AttendanceIntegrityRisk30d", risk_sql)
        self.assertIn("TR_tbl_AttendanceRiskDisposition_AppendOnly", risk_sql)
        self.assertIn("INSTEAD OF UPDATE, DELETE", risk_sql)
        for sig in (
            "TX_PUNCH_PADDING",
            "DEBOUNCE_EDGE",
            "DEVICE_VELOCITY",
            "CO_PUNCH_PAIR",
            "OUT_CAP_PRESSURE",
            "LUNCH_BRIDGE",
            "FIXED10H_THIN",
            "EARLY_SPIKE",
            "ZERO_PAY_TRAP",
            "BR002_EXCESS_OR_MISSING",
        ):
            self.assertIn(sig, risk_sql)
        self.assertNotIn("UPDATE dbo.CheckInOut", risk_sql)
        self.assertNotIn("DELETE FROM dbo.CheckInOut", risk_sql)

        # Phase 2: Immutable append-only HR adjustment ledger (zero MITA mutation)
        self.assertIn("TR_tbl_AttendanceAdjustmentRequest_AppendOnly", adj_sql)
        self.assertIn("TR_tbl_AttendanceAdjustmentEvent_AppendOnly", adj_sql)
        self.assertIn("CREATE OR ALTER VIEW dbo.vw_CheckInOutEffective", adj_sql)
        self.assertIn("'HR_VIRTUAL' AS punchSource", adj_sql)
        self.assertIn("HASHBYTES('SHA2_256'", adj_sql)
        self.assertIn("CREATE OR ALTER VIEW dbo.vw_AttendancePayrollPayable", adj_sql)
        self.assertNotIn("UPDATE dbo.CheckInOut", adj_sql)
        self.assertNotIn("DELETE FROM dbo.CheckInOut", adj_sql)
        self.assertNotIn("INSERT INTO dbo.CheckInOut", adj_sql)

        # Controlled procedures: maker-checker SoD + dual approval + period locks + idempotency
        for proc in (
            "usp_SubmitAttendanceAdjustment",
            "usp_ApproveAttendanceAdjustment",
            "usp_RejectAttendanceAdjustment",
            "usp_ApplyAttendanceAdjustment",
            "usp_ReverseAttendanceAdjustment",
        ):
            self.assertIn(f"CREATE OR ALTER PROCEDURE dbo.{proc}", sp_sql)
        self.assertIn("SoD violation: Approver cannot be the same as RequestedBy.", sp_sql)
        self.assertIn("SoD violation: Approver cannot be the beneficiary employee.", sp_sql)
        self.assertIn("WHEN @ActionCode = 'SUPPRESS' THEN 1", sp_sql)
        self.assertIn("WHEN @EffectivePostingMonth <> @TargetPeriodMonth THEN 1", sp_sql)
        self.assertIn("WHEN ABS(ISNULL(@DeltaTotalMinutes, 0)) > 120 THEN 1", sp_sql)
        self.assertIn("WHEN @ReasonCode = 'FRAUD_CLAWBACK' THEN 1", sp_sql)
        self.assertIn("LOCKED period requires a different OPEN PostingPeriodMonth", sp_sql)
        self.assertNotIn("UPDATE dbo.CheckInOut", sp_sql)
        self.assertNotIn("DELETE FROM dbo.CheckInOut", sp_sql)
        self.assertNotIn("INSERT INTO dbo.CheckInOut", sp_sql)

    def test_data_quality_scorecard_evaluator(self) -> None:
        from src.checkDataQuality import evaluate_scorecard

        base_ok = {
            "checksums": [{"periodMonth": "2026-11-01", "integrityStatus": "OK"}],
            "mita_count": 100,
            "eff_count": 100,
            "applied_punch_overrides": 0,
            "dup_groups": 0,
            "neg_rows": 0,
            "gt16h_rows": 0,
            "null_identity_rows": 0,
            "br001_fail": 0,
            "br002_fail": 0,
            "br031_fail": 0,
            "final_sum": 5000,
            "adj_sum": 0,
            "payable_sum": 5000,
            "lag_days": [],
        }
        rows, code = evaluate_scorecard(base_ok)
        self.assertEqual(code, 0)
        self.assertTrue(all(lvl == "PASS" for lvl, _, _ in rows))

        # Warnings pass normally but fail in --strict lock-gate mode
        warn_snap = {**base_ok, "br002_fail": 1, "lag_days": [{"dt": "2026-12-23", "final_rows": 1, "prelim_rows": 71}]}
        _, code_normal = evaluate_scorecard(warn_snap, strict=False)
        _, code_strict = evaluate_scorecard(warn_snap, strict=True)
        self.assertEqual(code_normal, 0)
        self.assertEqual(code_strict, 2)

        # Hard integrity failures always exit 2
        fail_snap = {**base_ok, "final_sum": 4999}
        fail_rows, code_fail = evaluate_scorecard(fail_snap)
        self.assertEqual(code_fail, 2)
        self.assertIn(("FAIL", "PAYABLE_PARITY", "Final(4999)+Adj(0) != Payable(5000)"), fail_rows)

    def test_parse_extra_rows_approves_multiple_and_isolates_errors(self) -> None:
        from src.ingestReviewedToMssql import parse_extra_rows, parse_rows

        rows = [
            (2, {"Mã Nhân Viên": "PMK00087", "Tên Nhân Viên": "Tuan", "Tên Thường gọi": "", "Ngày Làm Việc": "2026-12-04", "Ca Làm Việc": "CN1_KH_CA1", "Cho Phép Vào Sớm": "0", "Cho Phép Về Trễ": "0", "Người Cập Nhật": "HR", "Người Duyệt": "Mgr", "Ghi Chú": ""}),
            (3, {"Mã Nhân Viên": "PMK00087", "Tên Nhân Viên": "Tuan", "Tên Thường gọi": "", "Ngày Làm Việc": "2026-12-04", "Ca Làm Việc": "PHAT_SINH_2000", "Giờ Bắt Đầu Vào": "20:00:03", "Giờ Kết Thúc Ca": "22:00:58", "Cho Phép Vào Sớm": "1", "Cho Phép Về Trễ": "1", "Người Cập Nhật": "HR", "Người Duyệt": "Mgr", "Ghi Chú": "OT", "Ca Phát Sinh": "1"}),
            (4, {"Mã Nhân Viên": "PMK00087", "Tên Nhân Viên": "Tuan", "Tên Thường gọi": "", "Ngày Làm Việc": "2026-12-04", "Ca Làm Việc": "PHAT_SINH_2300", "Giờ Bắt Đầu Vào": "23:00:00", "Giờ Kết Thúc Ca": "01:00:00", "Cho Phép Vào Sớm": "1", "Cho Phép Về Trễ": "1", "Người Cập Nhật": "HR", "Người Duyệt": "Mgr", "Ghi Chú": "OT2", "Ca Phát Sinh": "1"}),
            (5, {"Mã Nhân Viên": "PMK00087", "Tên Nhân Viên": "Tuan", "Tên Thường gọi": "", "Ngày Làm Việc": "2026-12-04", "Ca Làm Việc": "PHAT_SINH_1800", "Giờ Bắt Đầu Vào": "18:00:00", "Giờ Kết Thúc Ca": "19:00:00", "Cho Phép Vào Sớm": "1", "Cho Phép Về Trễ": "1", "Người Cập Nhật": "HR", "Người Duyệt": "Mgr", "Ghi Chú": "", "Ca Phát Sinh": ""}),
            (6, {"Mã Nhân Viên": "PMK00087", "Tên Nhân Viên": "Tuan", "Tên Thường gọi": "", "Ngày Làm Việc": "2026-12-04", "Ca Làm Việc": "PHAT_SINH_1900", "Giờ Bắt Đầu Vào": "bad", "Giờ Kết Thúc Ca": "19:30:00", "Cho Phép Vào Sớm": "1", "Cho Phép Về Trễ": "1", "Người Cập Nhật": "HR", "Người Duyệt": "Mgr", "Ghi Chú": "", "Ca Phát Sinh": "1"}),
            (7, {"Mã Nhân Viên": "PMK00087", "Tên Nhân Viên": "Tuan", "Tên Thường gọi": "", "Ngày Làm Việc": "2026-12-04", "Ca Làm Việc": "PHAT_SINH_1915", "Giờ Bắt Đầu Vào": "19:15:00", "Giờ Kết Thúc Ca": "19:30:00", "Cho Phép Vào Sớm": "1", "Cho Phép Về Trễ": "1", "Người Cập Nhật": "HR", "Người Duyệt": "Mgr", "Ghi Chú": "", "Ca Phát Sinh": "1"}),
            (8, {"Mã Nhân Viên": "PMK00087", "Tên Nhân Viên": "Tuan", "Tên Thường gọi": "", "Ngày Làm Việc": "2026-12-04", "Ca Làm Việc": "PHAT_SINH_1940", "Giờ Bắt Đầu Vào": "19:40:00", "Giờ Kết Thúc Ca": "19:40:00", "Cho Phép Vào Sớm": "1", "Cho Phép Về Trễ": "1", "Người Cập Nhật": "HR", "Người Duyệt": "Mgr", "Ghi Chú": "", "Ca Phát Sinh": "1"}),
        ]
        sched_df, sched_probs, _ = parse_rows(rows, {"CN1_KH_CA1"}, window_all=True)
        self.assertEqual(len(sched_df), 1)
        self.assertEqual(sched_probs, [])

        extra_df, extra_probs = parse_extra_rows(rows, window_all=True)
        self.assertEqual(len(extra_df), 3)
        self.assertEqual(int(extra_df.iloc[2]["isDeleted"]), 1)
        self.assertEqual(len(extra_probs), 3)
        self.assertEqual(extra_df.iloc[1]["endDate"].day, 5)


if __name__ == "__main__":
    unittest.main()
