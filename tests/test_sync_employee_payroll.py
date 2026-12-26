"""Contract tests for 1-way MITACOSQL non-PII employee & payroll sync."""

from __future__ import annotations

import datetime
import unittest
from decimal import Decimal

from ingest.mitaco.syncEmployeePayroll import (
    BRANCH_MAP,
    build_employee_select_sql,
    build_payroll_select_sql,
    compute_source_totals,
    validate_source_data,
)


class SyncEmployeePayrollTests(unittest.TestCase):
    def test_select_sql_excludes_all_pii_and_biometrics(self) -> None:
        emp_sql = build_employee_select_sql()
        pay_sql = build_payroll_select_sql()
        self.assertNotIn("SELECT *", emp_sql.upper())
        self.assertNotIn("SELECT *", pay_sql.upper())
        for forbidden in (
            "CMND",
            "NgaySinh",
            "NoiSinh",
            "DienThoaiLienHe",
            "Email",
            "HinhAnh",
            "TienLuong",
            "LuongHopDong",
            "UserPassWord",
            "PassWord",
            "Template",
            "Face",
        ):
            self.assertNotIn(forbidden, emp_sql)
            self.assertNotIn(forbidden, pay_sql)
        self.assertNotIn("vw_AttendanceIntegrityRisk", emp_sql + pay_sql)

    def test_branch_map_covers_cn1_to_cn4(self) -> None:
        self.assertEqual(BRANCH_MAP["KV00001"], "CN1")
        self.assertEqual(BRANCH_MAP["KV00002"], "CN2")
        self.assertEqual(BRANCH_MAP["KV00003"], "CN3")
        self.assertEqual(BRANCH_MAP["KV00004"], "CN4")

    def test_validate_rejects_demo_collision_and_orphan_payroll(self) -> None:
        with self.assertRaisesRegex(ValueError, "DEMO"):
            validate_source_data(
                [{"employeeCode": "DEMO999", "deviceEmployeeCode": "123"}],
                [],
            )
        with self.assertRaisesRegex(ValueError, "900"):
            validate_source_data(
                [{"employeeCode": "PMK00001", "deviceEmployeeCode": "9005"}],
                [],
            )
        with self.assertRaisesRegex(ValueError, "Orphan"):
            validate_source_data(
                [{"employeeCode": "PMK00001", "deviceEmployeeCode": "101"}],
                [
                    {
                        "employeeCode": "PMK99999",
                        "attendanceDate": datetime.date(2026, 12, 1),
                        "shiftCode": "CA1",
                    }
                ],
            )

    def test_compute_source_totals_uses_exact_decimal(self) -> None:
        totals = compute_source_totals(
            [
                {
                    "employeeCode": "PMK00001",
                    "totalWorkingMin": 480,
                    "dayMin": 480,
                    "nightMin": 0,
                    "otMin": 0,
                    "totalManDay": Decimal("1.00"),
                },
                {
                    "employeeCode": "PMK00002",
                    "totalWorkingMin": 300,
                    "dayMin": 180,
                    "nightMin": 120,
                    "otMin": 60,
                    "totalManDay": Decimal("0.63"),
                },
            ]
        )
        self.assertEqual(totals["rows"], 2)
        self.assertEqual(totals["employees"], 2)
        self.assertEqual(totals["totalWorkingMin"], 780)
        self.assertEqual(totals["totalManDay"], Decimal("1.63"))


if __name__ == "__main__":
    unittest.main()
