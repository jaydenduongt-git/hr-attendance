"""Week 1 contract tests for hrPortal PostgreSQL 18 schema, naming, and RBAC."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "db" / "migrations" / "001_init_hr.sql"
COMPOSE = ROOT / "compose.yaml"
ENV_EXAMPLE = ROOT / ".env.example"


class HrSchemaContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sql = MIGRATION.read_text(encoding="utf-8")

    def test_single_schema_hr_and_default_deny(self) -> None:
        self.assertIn("CREATE SCHEMA IF NOT EXISTS hr;", self.sql)
        self.assertIn("REVOKE ALL ON SCHEMA hr FROM PUBLIC;", self.sql)
        self.assertIn("ALTER DEFAULT PRIVILEGES IN SCHEMA hr REVOKE ALL ON TABLES FROM PUBLIC;", self.sql)
        self.assertNotIn("CREATE SCHEMA IF NOT EXISTS raw", self.sql)
        self.assertNotIn("CREATE SCHEMA IF NOT EXISTS payroll", self.sql)

    def test_quoted_camelcase_prefixes_only_core_pii_vw_no_underscores(self) -> None:
        objs = re.findall(r'CREATE (?:TABLE IF NOT EXISTS|OR REPLACE VIEW) hr\."([^"]+)"', self.sql)
        self.assertGreaterEqual(len(objs), 10)
        for name in objs:
            self.assertNotIn("_", name, f"Underscore forbidden in hr object name: {name}")
            self.assertTrue(
                name.startswith(("core", "pii", "vw")),
                f"Object {name} must start with core, pii, or vw",
            )

    def test_least_privilege_rbac_roles_and_pii_isolation(self) -> None:
        for role in ("hr_owner", "hr_ingest", "hr_app", "hr_pii", "hr_payroll"):
            self.assertIn(f"rolname = '{role}'", self.sql)
        self.assertIn('GRANT SELECT ON hr."vwEmployeeDirectory", hr."vwDailyAttendance" TO hr_app;', self.sql)
        self.assertNotIn('TO hr_app;\nGRANT SELECT ON hr."pii', self.sql)
        self.assertNotRegex(self.sql, r'GRANT [^\n]*piiEmployee[^\n]*\bhr_app\b')
        self.assertRegex(self.sql, r'GRANT SELECT, INSERT, UPDATE ON hr\."piiEmployee" TO hr_pii;')

    def test_12_week_scheduler_constraints_and_vi_collation(self) -> None:
        self.assertIn("CREATE EXTENSION IF NOT EXISTS btree_gist;", self.sql)
        self.assertIn("EXCLUDE USING gist", self.sql)
        self.assertIn("INTERVAL '12 hours'", self.sql)
        self.assertIn('COLLATE "vi-x-icu"', self.sql)

    def test_compose_matches_pg18_and_env_example_complete(self) -> None:
        compose = COMPOSE.read_text(encoding="utf-8")
        env = ENV_EXAMPLE.read_text(encoding="utf-8")
        self.assertIn("image: postgres:18-alpine", compose)
        self.assertIn("AUTH_MODE=dev", env)
        self.assertIn("DATABASE_URL=", env)


if __name__ == "__main__":
    unittest.main()
