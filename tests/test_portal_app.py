"""Week 3 tests for hrPortal read-only FastAPI/Jinja2/HTMX app, RBAC, and security."""

from __future__ import annotations

import hashlib
import os
import re
import unittest
from pathlib import Path
from unittest.mock import patch

import psycopg2
from fastapi.testclient import TestClient

from app.config import Settings, get_settings
from app.main import create_app

ROOT = Path(__file__).resolve().parents[1]
APP_DIR = ROOT / "app"
HTMX_PATH = APP_DIR / "static" / "vendor" / "htmx.min.js"
EXPECTED_HTMX_SHA256 = "e209dda5c8235479f3166defc7750e1dbcd5a5c1808b7792fc2e6733768fb447"


class PortalStartupSecurityTests(unittest.TestCase):
    def test_dev_auth_refuses_k_service_even_when_empty(self) -> None:
        settings = Settings(auth_mode="dev", app_env="local", bind_host="127.0.0.1")
        with patch.dict(os.environ, {"K_SERVICE": ""}, clear=False):
            with self.assertRaisesRegex(RuntimeError, "K_SERVICE"):
                settings.validate_startup_security()

    def test_dev_auth_refuses_non_local_env(self) -> None:
        settings = Settings(auth_mode="dev", app_env="staging", bind_host="127.0.0.1")
        env = {k: v for k, v in os.environ.items() if k != "K_SERVICE"}
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaisesRegex(RuntimeError, "APP_ENV"):
                settings.validate_startup_security()

    def test_dev_auth_refuses_non_loopback_bind_host(self) -> None:
        settings = Settings(auth_mode="dev", app_env="local", bind_host="0.0.0.0")
        env = {k: v for k, v in os.environ.items() if k != "K_SERVICE"}
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaisesRegex(RuntimeError, "non-loopback"):
                settings.validate_startup_security()

    def test_iap_auth_refuses_missing_audience(self) -> None:
        settings = Settings(auth_mode="iap", app_env="prod", iap_expected_audience="   ")
        with self.assertRaisesRegex(RuntimeError, "IAP_EXPECTED_AUDIENCE"):
            settings.validate_startup_security()


class PortalStaticBoundaryTests(unittest.TestCase):
    def test_app_never_imports_payroll_or_ingest(self) -> None:
        for py_file in APP_DIR.rglob("*.py"):
            src = py_file.read_text(encoding="utf-8")
            self.assertNotRegex(src, r"^\s*(?:from|import)\s+(?:payroll|ingest)\b", f"Forbidden import in {py_file}")

    def test_app_sql_references_only_vw_objects_no_core_or_pii(self) -> None:
        db_src = (APP_DIR / "db.py").read_text(encoding="utf-8")
        refs = re.findall(r'hr\."([^"]+)"', db_src)
        self.assertGreaterEqual(len(refs), 7)
        for name in refs:
            self.assertTrue(name.startswith("vw"), f"app/db.py must only query vw* views, found: {name}")
            self.assertNotIn("pii", name.lower())
            self.assertNotIn("core", name.lower())

    def test_vendored_htmx_sha256_matches_pin(self) -> None:
        digest = hashlib.sha256(HTMX_PATH.read_bytes()).hexdigest()
        self.assertEqual(digest, EXPECTED_HTMX_SHA256)


class PortalRouteAndSecurityTests(unittest.TestCase):
    def _build_client(self, settings: Settings) -> TestClient:
        app = create_app()
        app.dependency_overrides[get_settings] = lambda: settings
        return TestClient(app)

    def test_founder_all_screens_headers_and_labels(self) -> None:
        fake_cockpit = {
            "branchCount": 4,
            "activeEmployeeCount": 3,
            "syntheticEmployeeCount": 3,
            "rawMitaPunchCount": 3846,
            "syntheticPunchCount": 2,
            "calculatedPayrollRows": 1,
            "flaggedRiskCount": 0,
            "openPeriodCount": 1,
            "latestHeartbeatDate": "2026-12-26T10:00:47+07:00",
            "latestHeartbeatStatus": "OK",
            "snapshotDate": "2026-12-26T10:35:00+07:00",
        }
        fake_rows = [
            {
                "attendanceDate": "2026-12-01",
                "employeeCode": "DEMO001",
                "displayName": "<script>alert(1)</script>",
                "branchCode": "CN1",
                "shiftCode": "DEMO_CA1",
                "totalWorkingMin": 480,
                "dayMin": 480,
                "nightMin": 0,
                "otMin": 0,
                "totalManDay": "1.00",
                "punchStatusFlag": "Paired Punches",
                "calculatedDate": "2026-12-01T17:00:00+07:00",
            }
        ]
        fake_pager = {
            "rows": fake_rows,
            "total": 1488,
            "page": 1,
            "page_size": 100,
            "total_pages": 15,
            "start_idx": 1,
            "end_idx": 100,
            "has_prev": False,
            "has_next": True,
        }
        empty_pager = {
            "rows": [],
            "total": 0,
            "page": 1,
            "page_size": 100,
            "total_pages": 1,
            "start_idx": 0,
            "end_idx": 0,
            "has_prev": False,
            "has_next": False,
        }
        fake_flags = [{"punchStatusFlag": "No Punch", "flagCount": 33}]
        settings = Settings(auth_mode="dev", app_env="local", bind_host="127.0.0.1", dev_user_role="FOUNDER")
        client = self._build_client(settings)

        with (
            patch("app.main.fetch_cockpit", return_value=fake_cockpit),
            patch("app.main.fetch_branch_summary", return_value=[]),
            patch("app.main.fetch_periods", return_value=[]),
            patch("app.main.fetch_heartbeats", return_value=[]),
            patch("app.main.fetch_daily_attendance_page", return_value=fake_pager),
            patch("app.main.fetch_employee_summary_page", return_value=empty_pager),
            patch("app.main.fetch_fraud_signals_page", return_value=empty_pager),
            patch("app.main.fetch_fraud_tier_counts", return_value=[]),
            patch("app.main.fetch_fraud_30d", return_value=[]),
            patch("app.main.fetch_risk_queue_page", return_value=empty_pager),
            patch("app.main.fetch_risk_flag_counts", return_value=fake_flags),
            patch("app.main.fetch_adjustments", return_value=[]),
            patch("app.main.fetch_directory_page", return_value=empty_pager),
            patch("app.main.get_engine", return_value=object()),
        ):
            for path in ("/", "/summary", "/workhours", "/partials/workhours", "/rule-trace", "/risk", "/partials/risk", "/fraud", "/partials/fraud", "/adjustments", "/directory", "/rules"):
                resp = client.get(path)
                self.assertEqual(resp.status_code, 200, f"GET {path} failed")
                self.assertIn("no-store", resp.headers.get("Cache-Control", ""))
                self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
                self.assertIn("script-src 'self'", resp.headers.get("Content-Security-Policy", ""))

            # Verify XSS escaping, pagination totals, demo toggle, and honest labels
            wh = client.get("/workhours")
            self.assertNotIn("<script>alert(1)</script>", wh.text)
            self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", wh.text)
            self.assertIn("Dữ liệu mẫu", wh.text)
            self.assertIn("1–100", wh.text)
            self.assertIn("1488", wh.text)
            self.assertIn("Hiện dữ liệu mẫu", wh.text)
            self.assertIn('hx-history="false"', wh.text)

            risk = client.get("/risk")
            self.assertIn("No Punch (33)", risk.text)

            adj = client.get("/adjustments")
            self.assertIn("Chưa có nguồn dữ liệu", adj.text)

            cockpit = client.get("/")
            self.assertIn("3846", cockpit.text)
            self.assertIn("không", cockpit.text)
            self.assertIn("No Punch (33)", cockpit.text)

    def test_employee_rbac_denies_privileged_pages_and_fragments(self) -> None:
        settings = Settings(auth_mode="dev", app_env="local", bind_host="127.0.0.1", dev_user_role="EMPLOYEE")
        client = self._build_client(settings)
        # Client attempts to spoof FOUNDER via headers — must be ignored!
        spoof = {"X-User-Email": "admin@pmk.vn", "X-Dev-Role": "FOUNDER"}
        for path in ("/", "/summary", "/risk", "/partials/risk", "/fraud", "/partials/fraud", "/adjustments", "/directory", "/partials/employee-options"):
            resp = client.get(path, headers=spoof)
            self.assertEqual(resp.status_code, 403, f"Expected 403 for EMPLOYEE on {path}")

        ops_settings = Settings(auth_mode="dev", app_env="local", bind_host="127.0.0.1", dev_user_role="OPS_PAYROLL")
        ops_client = self._build_client(ops_settings)
        for path in ("/fraud", "/partials/fraud"):
            resp = ops_client.get(path, headers=spoof)
            self.assertEqual(resp.status_code, 403, f"Expected 403 for OPS_PAYROLL on {path}")

    def test_unauthenticated_and_iap_fail_closed(self) -> None:
        dev_off = Settings(auth_mode="dev", app_env="local", bind_host="127.0.0.1", dev_auth_enabled_user=False)
        client = self._build_client(dev_off)
        for path in ("/", "/workhours", "/partials/workhours", "/risk", "/partials/risk", "/adjustments", "/directory"):
            self.assertEqual(client.get(path).status_code, 401)
        self.assertEqual(client.get("/healthz").status_code, 200)

        iap = Settings(auth_mode="iap", app_env="prod", iap_expected_audience="/projects/123/global/backendServices/456")
        iap_client = self._build_client(iap)
        self.assertEqual(iap_client.get("/workhours").status_code, 401)


class PortalLiveDatabaseRbacTests(unittest.TestCase):
    """Verifies effective least-privilege grants for hr_portal_ro on local PG 18."""

    def test_hr_portal_ro_reads_views_only_and_denied_all_base_tables(self) -> None:
        try:
            conn = psycopg2.connect(host="127.0.0.1", port=5436, dbname="pmk_hr_local", user="hr_portal_ro", connect_timeout=2)
        except psycopg2.OperationalError as exc:
            self.skipTest(f"Local PG 18 not reachable on 127.0.0.1:5436: {exc}")

        try:
            with conn.cursor() as cur:
                cur.execute("SHOW default_transaction_read_only;")
                self.assertEqual(cur.fetchone()[0], "on")

                for view_name in (
                    "vwFounderCockpit",
                    "vwPayrollPeriodStatus",
                    "vwAgentHeartbeat",
                    "vwDailyAttendance",
                    "vwRiskQueue",
                    "vwAdjustmentInbox",
                    "vwEmployeeDirectory",
                    "vwBranchSummary",
                    "vwEmployeeSummary",
                    "vwFraudSignals",
                    "vwFraud30d",
                ):
                    cur.execute(f'SELECT * FROM hr."{view_name}" LIMIT 1;')
                    cur.fetchall()

                # Verify exact payroll parity inside vwEmployeeSummary (non-DEMO)
                cur.execute(
                    'SELECT COUNT(*), SUM("totalWorkingMin"), SUM("totalManDay") '
                    'FROM hr."vwEmployeeSummary" WHERE "dataKind" = \'PAYROLL\';'
                )
                emp_cnt, sum_min, sum_cong = cur.fetchone()
                if emp_cnt > 0:
                    self.assertEqual(emp_cnt, 55)
                    self.assertEqual(int(sum_min), 604170)
                    self.assertEqual(str(sum_cong), "1019.98")

                # Every single core*/pii* table MUST be denied
                for table_name in (
                    "coreAgentHeartbeat",
                    "coreBranch",
                    "coreEmployee",
                    "coreEmployeeCert",
                    "coreHolidayCalendar",
                    "corePayrollFinal",
                    "corePayrollPeriod",
                    "corePortalUser",
                    "corePunch",
                    "coreSchedVersion",
                    "coreShiftAssignment",
                    "coreShiftTemplate",
                    "piiEmployee",
                ):
                    with self.assertRaises(psycopg2.errors.InsufficientPrivilege, msg=f"Should deny {table_name}"):
                        cur.execute(f'SELECT 1 FROM hr."{table_name}" LIMIT 1;')
                    conn.rollback()

                # Write MUST fail
                with self.assertRaises((psycopg2.errors.ReadOnlySqlTransaction, psycopg2.errors.InsufficientPrivilege)):
                    cur.execute("CREATE TEMP TABLE _t (x INT);")
                conn.rollback()
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
