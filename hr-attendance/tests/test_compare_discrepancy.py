"""Unit tests for fail-closed HR date-header resolution and employee ID matching."""
from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
import tempfile
import unittest

import openpyxl

from src.comparePayrollDiscrepancy import _load_hr_sheet, _resolve_day_columns
from src.comparePayrollDiscrepancy import main as compare_main


def _make_workbook(
    path: Path,
    start_col: int,
    dates: list[date],
    *,
    sheet_name: str = "TỔNG CÔNG 1",
    rows: list[tuple[str, str, str, list[object]]] | None = None,
    override_hdr: dict[int, object] | None = None,
) -> Path:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet_name
    for idx, d in enumerate(dates):
        c = ws.cell(8, start_col + idx, d)
        c.number_format = "dd"
    if override_hdr:
        for col, val in override_hdr.items():
            c = ws.cell(8, col, val)
            c.number_format = "dd"
    for r_offset, (emp, name, role, vals) in enumerate(rows or []):
        r = 10 + r_offset
        ws.cell(r, 2, emp)
        ws.cell(r, 3, name)
        ws.cell(r, 4, role)
        for i, v in enumerate(vals):
            ws.cell(r, start_col + i, v)
    wb.save(path)
    wb.close()
    return path


class CompareDiscrepancyHeaderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dates = [date(2026, 12, 1) + timedelta(days=i) for i in range(20)]

    def test_col_e_and_shifted_col_f_resolve_dynamically(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p_e = _make_workbook(Path(tmp) / "e.xlsx", 5, self.dates)
            wb = openpyxl.load_workbook(p_e, data_only=True)
            row, mapping = _resolve_day_columns(wb.active, self.dates)
            wb.close()
            self.assertEqual(row, 8)
            self.assertEqual(mapping[date(2026, 12, 1)], 5)
            self.assertEqual(mapping[date(2026, 12, 20)], 24)

            p_f = _make_workbook(Path(tmp) / "f.xlsx", 6, self.dates)
            wb = openpyxl.load_workbook(p_f, data_only=True)
            _, mapping_f = _resolve_day_columns(wb.active, self.dates)
            wb.close()
            self.assertEqual(mapping_f[date(2026, 12, 1)], 6)
            self.assertEqual(mapping_f[date(2026, 12, 20)], 25)

    def test_wrong_month_and_duplicate_date_fail_closed(self) -> None:
        oct_dates = [date(2026, 10, 1) + timedelta(days=i) for i in range(20)]
        with tempfile.TemporaryDirectory() as tmp:
            p_oct = _make_workbook(Path(tmp) / "oct.xlsx", 5, oct_dates)
            wb = openpyxl.load_workbook(p_oct, data_only=True)
            with self.assertRaises(ValueError):
                _resolve_day_columns(wb.active, self.dates)
            wb.close()

            p_dup = _make_workbook(
                Path(tmp) / "dup.xlsx",
                5,
                self.dates,
                override_hdr={25: date(2026, 12, 2)},
            )
            wb = openpyxl.load_workbook(p_dup, data_only=True)
            with self.assertRaises(ValueError):
                _resolve_day_columns(wb.active, self.dates)
            wb.close()

    def test_fm00005_included_and_error_token_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p_ok = _make_workbook(
                Path(tmp) / "ok.xlsx",
                5,
                self.dates,
                rows=[("FM00005", "Ng Phuong Quynh", "XLĐH", [9] * 20)],
            )
            _, emps, days = _load_hr_sheet(p_ok, "TỔNG CÔNG 1", self.dates)
            self.assertIn("FM00005", emps)
            self.assertEqual(days[("FM00005", date(2026, 12, 1))]["hr_hrs"], 9.0)

            bad_vals = [8] * 20
            bad_vals[3] = "#VALUE!"
            p_err = _make_workbook(
                Path(tmp) / "err.xlsx",
                5,
                self.dates,
                rows=[("PMK00001", "Test", "KHO", bad_vals)],
            )
            with self.assertRaises(ValueError):
                _load_hr_sheet(p_err, "TỔNG CÔNG 1", self.dates)

    def test_auto_detect_handles_28_29_30_31_day_months(self) -> None:
        cases = [
            (2027, 2, 28),
            (2028, 2, 29),
            (2026, 4, 30),
            (2026, 12, 31),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for yr, mo, n_days in cases:
                month_dates = [date(yr, mo, d) for d in range(1, n_days + 1)]
                p = _make_workbook(
                    Path(tmp) / f"{yr}_{mo}.xlsx",
                    5,
                    month_dates,
                    rows=[("PMK00001", "Test", "KHO", [8] * n_days)],
                )
                detected, _, _ = _load_hr_sheet(p, "TỔNG CÔNG 1", dates=None, as_of=date(2030, 1, 1))
                self.assertEqual(len(detected), n_days)
                self.assertEqual(detected[0], date(yr, mo, 1))
                self.assertEqual(detected[-1], date(yr, mo, n_days))

    def test_auto_detect_stops_before_grouped_hidden_cols_and_ignores_hidden_errors(self) -> None:
        full_dec = [date(2026, 12, d) for d in range(1, 32)]
        vals = [8] * 31
        vals[24] = "#VALUE!"  # day 25 (col AC=29) is hidden -> must NOT fail
        with tempfile.TemporaryDirectory() as tmp:
            p = _make_workbook(
                Path(tmp) / "hidden_tail.xlsx",
                5,
                full_dec,
                rows=[("PMK00001", "Test", "KHO", vals)],
            )
            wb = openpyxl.load_workbook(p)
            ws = wb.active
            ws.column_dimensions.group("Y", "AI", hidden=True)  # days 21..31 grouped hidden
            wb.save(p)
            wb.close()

            detected, _, _ = _load_hr_sheet(p, "TỔNG CÔNG 1", dates=None, as_of=date(2026, 12, 24))
            self.assertEqual(detected[0], date(2026, 12, 1))
            self.assertEqual(detected[-1], date(2026, 12, 20))

    def test_cli_rejects_single_date_arg(self) -> None:
        rc = compare_main(["dummy.xlsx", "2026-12-01", "-o", "out.xlsx"])
        self.assertEqual(rc, 2)


if __name__ == "__main__":
    unittest.main()
