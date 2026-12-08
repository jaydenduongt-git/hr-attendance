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
            from src import pic_extract
        except ImportError as exc:
            self.skipTest(f"Optional dependency missing for pic_extract: {exc}")
        self.mod = pic_extract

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
            from src import reviewed_to_sql
        except ImportError as exc:
            self.skipTest(f"Optional dependency missing for reviewed_to_sql: {exc}")
        self.mod = reviewed_to_sql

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


if __name__ == "__main__":
    unittest.main()
