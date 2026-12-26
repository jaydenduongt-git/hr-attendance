"""1-way read-only MITACOSQL -> PostgreSQL 18 employee & payroll sync (non-PII allowlist).

Guarantees:
  * Strictly READ-ONLY against MITACOSQL (zero writes ever; skips vw_AttendanceIntegrityRisk).
  * Explicit non-PII column allowlist (excludes national ID, DOB, phone, email, address, bank,
    salary, photos, passwords, and all biometric templates).
  * Keeps synthetic DEMO001..DEMO003 rows untouched; fails closed on DEMO%/900% collisions.
  * Single atomic PG transaction with exact row-count, distinct-employee, minute-sum,
    totalManDay, and unchanged raw-punch parity verification (rolls back on any mismatch).
"""

from __future__ import annotations

import argparse
import datetime
import os
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, text

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from ingest.mitaco.reader import load_mita_engine  # noqa: E402

BRANCH_MAP: dict[str, str] = {
    "KV00001": "CN1",
    "KV00002": "CN2",
    "KV00003": "CN3",
    "KV00004": "CN4",
}


def build_employee_select_sql() -> str:
    """Explicit non-PII allowlist from dbo.NHANVIEN (never SELECT *)."""
    return """
        SELECT
            LTRIM(RTRIM(MaNhanVien)) AS employeeCode,
            CAST(MaChamCong AS VARCHAR(50)) AS deviceEmployeeCode,
            LTRIM(RTRIM(ISNULL(TenNhanVien, N''))) AS displayName,
            NULLIF(LTRIM(RTRIM(ISNULL(TenChamCong, N''))), N'') AS nickName,
            LTRIM(RTRIM(ISNULL(MaKhuVuc, N''))) AS areaCode,
            NULLIF(LTRIM(RTRIM(ISNULL(MaPhongBan, N''))), N'') AS deptName,
            NULLIF(LTRIM(RTRIM(ISNULL(ChucVu, N''))), N'') AS title,
            CAST(NgayVaoLamViec AS DATE) AS hireDate,
            CAST(ISNULL(NghiViecTamThoi, 0) AS BIT) AS isInactive
        FROM dbo.NHANVIEN
        WHERE MaNhanVien IS NOT NULL
          AND LTRIM(RTRIM(MaNhanVien)) <> N''
        ORDER BY employeeCode ASC
    """


def build_payroll_select_sql() -> str:
    """Explicit payable *Adj columns from dbo.tbl_AttendancePayrollFinal (no raw clocks/names)."""
    return """
        SELECT
            LTRIM(RTRIM(employeeNum)) AS employeeCode,
            attendanceDate AS attendanceDate,
            LTRIM(RTRIM(shiftAssigned)) AS shiftCode,
            ISNULL(totalWorkingMinutesAdj, 0) AS totalWorkingMin,
            ISNULL(dayMinutesAdj, 0) AS dayMin,
            ISNULL(nightMinutesAdj, 0) AS nightMin,
            ISNULL(totalOtMinutesAdj, 0) AS otMin,
            CAST(ISNULL(totalManDay, 0) AS DECIMAL(10,2)) AS totalManDay,
            NULLIF(LTRIM(RTRIM(ISNULL(punchStatusFlag, ''))), '') AS punchStatusFlag
        FROM dbo.tbl_AttendancePayrollFinal
        WHERE attendanceDate >= :start_date
          AND attendanceDate < :end_date
        ORDER BY attendanceDate ASC, employeeCode ASC, shiftCode ASC
    """


def validate_source_data(
    employees: list[dict[str, Any]],
    payroll_rows: list[dict[str, Any]],
) -> None:
    """Fail closed before writing anything if DEMO collisions or orphans exist."""
    emp_codes: set[str] = set()
    dev_codes: set[str] = set()

    for emp in employees:
        code = str(emp["employeeCode"]).strip()
        dev = str(emp["deviceEmployeeCode"]).strip() if emp.get("deviceEmployeeCode") is not None else ""
        if code.upper().startswith("DEMO"):
            raise ValueError(f"Collision with reserved DEMO prefix: {code}")
        if dev.startswith("900"):
            raise ValueError(f"Collision with reserved 900* demo device code: {dev}")
        if code in emp_codes:
            raise ValueError(f"Duplicate employeeCode in NHANVIEN: {code}")
        emp_codes.add(code)
        if dev:
            if dev in dev_codes:
                raise ValueError(f"Duplicate deviceEmployeeCode in NHANVIEN: {dev}")
            dev_codes.add(dev)

    seen_keys: set[tuple[str, str, str]] = set()
    for row in payroll_rows:
        code = str(row["employeeCode"]).strip()
        if code not in emp_codes:
            raise ValueError(f"Orphan payroll employeeNum not found in NHANVIEN: {code}")
        key = (code, str(row["attendanceDate"]), str(row["shiftCode"]))
        if key in seen_keys:
            raise ValueError(f"Duplicate payroll key in source: {key}")
        seen_keys.add(key)


def compute_source_totals(payroll_rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "rows": len(payroll_rows),
        "employees": len({str(r["employeeCode"]).strip() for r in payroll_rows}),
        "totalWorkingMin": sum(int(r["totalWorkingMin"]) for r in payroll_rows),
        "dayMin": sum(int(r["dayMin"]) for r in payroll_rows),
        "nightMin": sum(int(r["nightMin"]) for r in payroll_rows),
        "otMin": sum(int(r["otMin"]) for r in payroll_rows),
        "totalManDay": sum((Decimal(str(r["totalManDay"])) for r in payroll_rows), Decimal("0.00")),
    }


def sync_employees_and_payroll(
    *,
    pg_url: str,
    start_date: datetime.date,
    end_date: datetime.date,
    dry_run: bool = False,
) -> dict[str, Any]:
    mita_eng = load_mita_engine()
    with mita_eng.connect() as conn:
        employees = [dict(r) for r in conn.execute(text(build_employee_select_sql())).mappings()]
        payroll_rows = [
            dict(r)
            for r in conn.execute(
                text(build_payroll_select_sql()),
                {"start_date": start_date, "end_date": end_date},
            ).mappings()
        ]

    validate_source_data(employees, payroll_rows)
    src_totals = compute_source_totals(payroll_rows)

    if dry_run:
        return {
            "dryRun": True,
            "employeeCount": len(employees),
            "sourceTotals": {k: str(v) if isinstance(v, Decimal) else v for k, v in src_totals.items()},
        }

    pg_eng = create_engine(pg_url, future=True)

    with pg_eng.begin() as conn:
        # Capture pre-sync MITA raw punch count (must remain completely unchanged)
        pre_punches = int(
            conn.execute(
                text(
                    'SELECT COUNT(*) FROM hr."corePunch" '
                    'WHERE "punchSource" = \'MITA\' AND "deviceEmployeeCode" NOT LIKE \'900%\''
                )
            ).scalar_one()
        )

        branch_rows = conn.execute(text('SELECT "branchCode", "branchId" FROM hr."coreBranch"')).all()
        branch_ids = {str(code): int(bid) for code, bid in branch_rows}

        upsert_emp_sql = text(
            """
            INSERT INTO hr."coreEmployee" (
                "employeeCode", "deviceEmployeeCode", "displayName", "nickName",
                "branchId", "deptName", "title", "hireDate", "isActive", "updatedDate"
            )
            VALUES (
                :employeeCode, :deviceEmployeeCode, :displayName, :nickName,
                :branchId, :deptName, :title, :hireDate, :isActive, NOW()
            )
            ON CONFLICT ("employeeCode") DO UPDATE SET
                "deviceEmployeeCode" = EXCLUDED."deviceEmployeeCode",
                "displayName" = EXCLUDED."displayName",
                "nickName" = EXCLUDED."nickName",
                "branchId" = EXCLUDED."branchId",
                "deptName" = EXCLUDED."deptName",
                "title" = EXCLUDED."title",
                "hireDate" = EXCLUDED."hireDate",
                "isActive" = EXCLUDED."isActive",
                "updatedDate" = NOW()
            WHERE (
                hr."coreEmployee"."deviceEmployeeCode",
                hr."coreEmployee"."displayName",
                hr."coreEmployee"."nickName",
                hr."coreEmployee"."branchId",
                hr."coreEmployee"."deptName",
                hr."coreEmployee"."title",
                hr."coreEmployee"."hireDate",
                hr."coreEmployee"."isActive"
            ) IS DISTINCT FROM (
                EXCLUDED."deviceEmployeeCode",
                EXCLUDED."displayName",
                EXCLUDED."nickName",
                EXCLUDED."branchId",
                EXCLUDED."deptName",
                EXCLUDED."title",
                EXCLUDED."hireDate",
                EXCLUDED."isActive"
            )
            """
        )

        emp_params: list[dict[str, Any]] = []
        for e in employees:
            bcode = BRANCH_MAP.get(str(e["areaCode"]).strip())
            emp_params.append(
                {
                    "employeeCode": str(e["employeeCode"]).strip(),
                    "deviceEmployeeCode": str(e["deviceEmployeeCode"]).strip() if e.get("deviceEmployeeCode") else None,
                    "displayName": str(e["displayName"]).strip() or str(e["employeeCode"]).strip(),
                    "nickName": e.get("nickName"),
                    "branchId": branch_ids.get(bcode) if bcode else None,
                    "deptName": e.get("deptName"),
                    "title": e.get("title"),
                    "hireDate": e.get("hireDate"),
                    "isActive": not bool(e.get("isInactive")),
                }
            )
        conn.execute(upsert_emp_sql, emp_params)

        emp_map_rows = conn.execute(text('SELECT "employeeCode", "employeeId" FROM hr."coreEmployee"')).all()
        emp_ids = {str(code): int(eid) for code, eid in emp_map_rows}

        # Replace non-DEMO payroll rows in [start_date, end_date)
        conn.execute(
            text(
                """
                DELETE FROM hr."corePayrollFinal" p
                USING hr."coreEmployee" e
                WHERE p."employeeId" = e."employeeId"
                  AND e."employeeCode" NOT LIKE 'DEMO%'
                  AND p."attendanceDate" >= :start_date
                  AND p."attendanceDate" < :end_date
                """
            ),
            {"start_date": start_date, "end_date": end_date},
        )

        insert_payroll_sql = text(
            """
            INSERT INTO hr."corePayrollFinal" (
                "employeeId", "attendanceDate", "shiftCode",
                "totalWorkingMin", "dayMin", "nightMin", "otMin",
                "totalManDay", "punchStatusFlag", "calculatedDate"
            )
            VALUES (
                :employeeId, :attendanceDate, :shiftCode,
                :totalWorkingMin, :dayMin, :nightMin, :otMin,
                :totalManDay, :punchStatusFlag, NOW()
            )
            """
        )
        pay_params = [
            {
                "employeeId": emp_ids[str(r["employeeCode"]).strip()],
                "attendanceDate": r["attendanceDate"],
                "shiftCode": str(r["shiftCode"]).strip(),
                "totalWorkingMin": int(r["totalWorkingMin"]),
                "dayMin": int(r["dayMin"]),
                "nightMin": int(r["nightMin"]),
                "otMin": int(r["otMin"]),
                "totalManDay": Decimal(str(r["totalManDay"])),
                "punchStatusFlag": r.get("punchStatusFlag"),
            }
            for r in payroll_rows
        ]
        if pay_params:
            conn.execute(insert_payroll_sql, pay_params)

        # In-transaction exact parity verification — rolls back automatically on any mismatch!
        pg_emp_count = int(
            conn.execute(
                text('SELECT COUNT(*) FROM hr."coreEmployee" WHERE "employeeCode" NOT LIKE \'DEMO%\'')
            ).scalar_one()
        )
        pg_row = conn.execute(
            text(
                """
                SELECT
                    COUNT(*) AS rows,
                    COUNT(DISTINCT p."employeeId") AS employees,
                    COALESCE(SUM(p."totalWorkingMin"), 0) AS "totalWorkingMin",
                    COALESCE(SUM(p."dayMin"), 0) AS "dayMin",
                    COALESCE(SUM(p."nightMin"), 0) AS "nightMin",
                    COALESCE(SUM(p."otMin"), 0) AS "otMin",
                    COALESCE(SUM(p."totalManDay"), 0.00) AS "totalManDay"
                FROM hr."corePayrollFinal" p
                JOIN hr."coreEmployee" e ON e."employeeId" = p."employeeId"
                WHERE e."employeeCode" NOT LIKE 'DEMO%'
                  AND p."attendanceDate" >= :start_date
                  AND p."attendanceDate" < :end_date
                """
            ),
            {"start_date": start_date, "end_date": end_date},
        ).mappings().one()

        post_punches = int(
            conn.execute(
                text(
                    'SELECT COUNT(*) FROM hr."corePunch" '
                    'WHERE "punchSource" = \'MITA\' AND "deviceEmployeeCode" NOT LIKE \'900%\''
                )
            ).scalar_one()
        )

        pg_totals = {
            "rows": int(pg_row["rows"]),
            "employees": int(pg_row["employees"]),
            "totalWorkingMin": int(pg_row["totalWorkingMin"]),
            "dayMin": int(pg_row["dayMin"]),
            "nightMin": int(pg_row["nightMin"]),
            "otMin": int(pg_row["otMin"]),
            "totalManDay": Decimal(str(pg_row["totalManDay"])),
        }

        if pg_emp_count != len(employees):
            raise RuntimeError(f"Employee count mismatch: pg={pg_emp_count} vs mssql={len(employees)}")
        if pg_totals != src_totals:
            raise RuntimeError(f"Payroll parity mismatch: pg={pg_totals} vs mssql={src_totals}")
        if post_punches != pre_punches:
            raise RuntimeError(f"Raw MITA punch count changed: pre={pre_punches} vs post={post_punches}")

    return {
        "employeeCount": pg_emp_count,
        "unchangedMitaPunches": post_punches,
        "parity": {k: str(v) if isinstance(v, Decimal) else v for k, v in pg_totals.items()},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="1-way MITACOSQL -> PG 18 non-PII employee & payroll sync")
    parser.add_argument(
        "--pg-url",
        default=os.environ.get("DATABASE_URL", "postgresql+psycopg2://127.0.0.1:5436/pmk_hr_local"),
    )
    parser.add_argument("--start", default="2026-12-01", help="Start date inclusive YYYY-MM-DD")
    parser.add_argument("--end", default="2027-01-01", help="End date exclusive YYYY-MM-DD")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    result = sync_employees_and_payroll(
        pg_url=args.pg_url,
        start_date=datetime.date.fromisoformat(args.start),
        end_date=datetime.date.fromisoformat(args.end),
        dry_run=args.dry_run,
    )
    print(f"[mitaco-emp-payroll-sync] {args.start}..{args.end} | {result}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
