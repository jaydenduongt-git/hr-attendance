"""Golden parity tests proving Python/PG18 engine matches live T-SQL 8caf0ac outputs."""

from __future__ import annotations

import datetime
import sys
import unittest
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from payroll.engine import ShiftInput, calculate_shift_day, round_half_up_minutes  # noqa: E402

VN = ZoneInfo("Asia/Ho_Chi_Minh")


def _dt(y: int, m: int, d: int, hh: int, mm: int, ss: int = 0) -> datetime.datetime:
    return datetime.datetime(y, m, d, hh, mm, ss, tzinfo=VN)


class PayrollParityTests(unittest.TestCase):
    def test_round_half_up_matches_tsql_not_bankers(self) -> None:
        self.assertEqual(round_half_up_minutes(30), 1)   # 0.5 -> 1 (not 0)
        self.assertEqual(round_half_up_minutes(90), 2)   # 1.5 -> 2
        self.assertEqual(round_half_up_minutes(150), 3)  # 2.5 -> 3 (not 2)

    def test_pmk00165_dec19_five_clusters_option_c_481m(self) -> None:
        res = calculate_shift_day(
            employee_code="PMK00165",
            attendance_date=datetime.date(2026, 12, 19),
            shifts=[ShiftInput("CN2_XLDH_CA3", _dt(2026, 12, 19, 9, 0), _dt(2026, 12, 19, 18, 0), 4, False, False)],
            raw_punches=[
                _dt(2026, 12, 19, 8, 0, 58),
                _dt(2026, 12, 19, 8, 55, 58),
                _dt(2026, 12, 19, 11, 30, 16),
                _dt(2026, 12, 19, 12, 29, 25),
                _dt(2026, 12, 19, 18, 0, 13),
            ],
        )
        self.assertEqual(res.total_working_min, 481)
        self.assertEqual(res.punch_status_flag, "4 Punches")
        self.assertEqual(res.man_day, Decimal("1.00"))

    def test_pmk00050_dec07_4punch_unpaid_break_476m(self) -> None:
        res = calculate_shift_day(
            employee_code="PMK00050",
            attendance_date=datetime.date(2026, 12, 7),
            shifts=[ShiftInput("CN2_XLDH_CA2", _dt(2026, 12, 7, 8, 0), _dt(2026, 12, 7, 17, 0), 4, True, False)],
            raw_punches=[
                _dt(2026, 12, 7, 8, 4, 24),
                _dt(2026, 12, 7, 12, 1, 43),
                _dt(2026, 12, 7, 13, 1, 36),
                _dt(2026, 12, 7, 17, 3, 37),
            ],
        )
        self.assertEqual(res.total_working_min, 476)
        self.assertEqual(res.punch_status_flag, "4 Punches")

    def test_pmk00036_dec14_double_tap_debounce_598m(self) -> None:
        res = calculate_shift_day(
            employee_code="PMK00036",
            attendance_date=datetime.date(2026, 12, 14),
            shifts=[ShiftInput("CN1_DP_CD", _dt(2026, 12, 14, 7, 0), _dt(2026, 12, 14, 18, 0), 4, True, False)],
            raw_punches=[
                _dt(2026, 12, 14, 6, 34, 7),
                _dt(2026, 12, 14, 6, 35, 10),
                _dt(2026, 12, 14, 11, 30, 16),
                _dt(2026, 12, 14, 12, 57, 55),
                _dt(2026, 12, 14, 18, 0, 37),
            ],
        )
        self.assertEqual(res.total_working_min, 598)
        self.assertEqual(res.punch_status_flag, "4 Punches")

    def test_cn3_early_1_cases_match_8caf0ac(self) -> None:
        # PMK00155 12/17 -> 621m
        r1 = calculate_shift_day(
            employee_code="PMK00155",
            attendance_date=datetime.date(2026, 12, 17),
            shifts=[ShiftInput("CN3_XLDH_CA2", _dt(2026, 12, 17, 9, 0), _dt(2026, 12, 17, 17, 0), 2, True, False)],
            raw_punches=[
                _dt(2026, 12, 17, 6, 39, 20),
                _dt(2026, 12, 17, 10, 30, 5),
                _dt(2026, 12, 17, 12, 51, 43),
                _dt(2026, 12, 17, 17, 2, 55),
            ],
        )
        # PMK00155 12/18 -> 623m
        r2 = calculate_shift_day(
            employee_code="PMK00155",
            attendance_date=datetime.date(2026, 12, 18),
            shifts=[ShiftInput("CN3_XLDH_CA2", _dt(2026, 12, 18, 9, 0), _dt(2026, 12, 18, 17, 0), 2, True, False)],
            raw_punches=[
                _dt(2026, 12, 18, 6, 36, 35),
                _dt(2026, 12, 18, 10, 33, 27),
                _dt(2026, 12, 18, 12, 53, 22),
                _dt(2026, 12, 18, 15, 31, 8),
                _dt(2026, 12, 18, 17, 0, 8),
            ],
        )
        # PMK00182 12/19 -> 547m
        r3 = calculate_shift_day(
            employee_code="PMK00182",
            attendance_date=datetime.date(2026, 12, 19),
            shifts=[ShiftInput("CN3_XLDH_CA2", _dt(2026, 12, 19, 9, 0), _dt(2026, 12, 19, 17, 0), 2, True, False)],
            raw_punches=[
                _dt(2026, 12, 19, 7, 53, 11),
                _dt(2026, 12, 19, 11, 30, 11),
                _dt(2026, 12, 19, 12, 21, 44),
                _dt(2026, 12, 19, 17, 1, 15),
            ],
        )
        self.assertEqual((r1.total_working_min, r2.total_working_min, r3.total_working_min), (621, 623, 547))

    def test_br01_touching_pair_deducts_60m(self) -> None:
        res = calculate_shift_day(
            employee_code="PMK00127",
            attendance_date=datetime.date(2026, 12, 6),
            shifts=[
                ShiftInput("CN1_SH_CA2", _dt(2026, 12, 6, 11, 0), _dt(2026, 12, 6, 18, 0), 2, False, False),
                ShiftInput("CN1_SH_CBST", _dt(2026, 12, 6, 18, 0), _dt(2026, 12, 6, 22, 0), 2, False, False),
            ],
            raw_punches=[_dt(2026, 12, 6, 10, 55), _dt(2026, 12, 6, 22, 5)],
        )
        self.assertEqual(res.total_working_min, 600)
        self.assertEqual(res.ot_min, 120)

    def test_br013_lunch_bridge_no_deduction(self) -> None:
        res = calculate_shift_day(
            employee_code="PMK00184",
            attendance_date=datetime.date(2026, 12, 3),
            shifts=[
                ShiftInput("CN4_KH_CA1", _dt(2026, 12, 3, 3, 0), _dt(2026, 12, 3, 11, 0), 2, False, True),
                ShiftInput("CN4_KH_CA2", _dt(2026, 12, 3, 12, 0), _dt(2026, 12, 3, 15, 0), 2, True, False),
            ],
            raw_punches=[_dt(2026, 12, 3, 2, 59), _dt(2026, 12, 3, 15, 1)],
        )
        self.assertEqual(res.total_working_min, 720)

    def test_tx_floor_requires_4_raw_punches_and_fixed10h_preserved(self) -> None:
        two_punch = calculate_shift_day(
            employee_code="PMK00100",
            attendance_date=datetime.date(2026, 12, 10),
            shifts=[ShiftInput("CN1_TX_CA1", _dt(2026, 12, 10, 8, 0), _dt(2026, 12, 10, 18, 0), 2, False, False)],
            raw_punches=[_dt(2026, 12, 10, 8, 0), _dt(2026, 12, 10, 13, 27)],
        )
        four_punch = calculate_shift_day(
            employee_code="PMK00100",
            attendance_date=datetime.date(2026, 12, 10),
            shifts=[ShiftInput("CN1_TX_CA1", _dt(2026, 12, 10, 8, 0), _dt(2026, 12, 10, 18, 0), 4, False, False)],
            raw_punches=[
                _dt(2026, 12, 10, 8, 0),
                _dt(2026, 12, 10, 11, 0),
                _dt(2026, 12, 10, 12, 0),
                _dt(2026, 12, 10, 14, 27),
            ],
        )
        fixed = calculate_shift_day(
            employee_code="PMK00018",
            attendance_date=datetime.date(2026, 12, 1),
            shifts=[ShiftInput("AUTO_10H", _dt(2026, 12, 1, 8, 0), _dt(2026, 12, 1, 18, 0), 2, False, False)],
            raw_punches=[_dt(2026, 12, 1, 4, 45), _dt(2026, 12, 1, 15, 59)],
        )
        self.assertEqual(two_punch.total_working_min, 327)
        self.assertEqual(four_punch.total_working_min, 600)
        self.assertEqual(fixed.total_working_min, 600)

    def test_late_false_60m_out_cap_prevents_phantom_full_shift(self) -> None:
        res = calculate_shift_day(
            employee_code="PMK00999",
            attendance_date=datetime.date(2026, 12, 15),
            shifts=[ShiftInput("CN1_CA1", _dt(2026, 12, 15, 8, 0), _dt(2026, 12, 15, 17, 0), 2, False, False)],
            raw_punches=[
                _dt(2026, 12, 15, 8, 0),
                _dt(2026, 12, 15, 15, 0),
                _dt(2026, 12, 15, 15, 1),
                _dt(2026, 12, 15, 19, 0),
            ],
        )
        self.assertEqual(res.total_working_min, 421)


if __name__ == "__main__":
    unittest.main()
