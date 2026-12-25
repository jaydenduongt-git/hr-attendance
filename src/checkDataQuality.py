"""Read-only daily Data Completeness & Accuracy Scorecard for PMK HR Attendance.

Checks:
  1. LOCKED period SHA-256 checksums (`usp_CheckLockedPayrollChecksums`).
  2. MITA immutability (`dbo.CheckInOut` vs `dbo.vw_CheckInOutEffective`).
  3. Payroll parity (`dbo.tbl_AttendancePayrollFinal` + applied adjustments vs `dbo.vw_AttendancePayrollPayable`).
  4. FINAL structural invariants (0 duplicates, 0 negative mins, 0 >16h non-AUTO_10H, 0 NULL identity).
  5. Rule trace failures (`BR-00.1`, `BR-00.2`, `BR-03.1`).
  6. Approval-lag check (days with PRELIM rows missing FINAL approval > 2 days old).

Exit codes:
  0 = PASS (or WARN only when --strict is not set)
  2 = FAIL (hard integrity violation, or any WARN when --strict is set)
"""

from __future__ import annotations

import argparse
import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import text

from src.common import create_mssql_engine, load_env

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")


def evaluate_scorecard(snapshot: dict[str, Any], *, strict: bool = False) -> tuple[list[tuple[str, str, str]], int]:
    """Pure evaluator returning (rows, exit_code) where each row is (level, check_name, detail)."""
    rows: list[tuple[str, str, str]] = []

    checksum_rows = snapshot.get("checksums", [])
    bad_checksums = [r for r in checksum_rows if str(r.get("integrityStatus", "")).upper() != "OK"]
    if bad_checksums:
        rows.append(("FAIL", "LOCKED_CHECKSUMS", f"{len(bad_checksums)} mismatch(es): {bad_checksums}"))
    else:
        rows.append(("PASS", "LOCKED_CHECKSUMS", f"{len(checksum_rows)} LOCKED period(s) OK"))

    mita_cnt = int(snapshot.get("mita_count", 0))
    eff_cnt = int(snapshot.get("eff_count", 0))
    if mita_cnt != eff_cnt and int(snapshot.get("applied_punch_overrides", 0)) == 0:
        rows.append(("FAIL", "MITA_VS_EFFECTIVE", f"MITA={mita_cnt} != Effective={eff_cnt} with 0 overrides"))
    else:
        rows.append(("PASS", "MITA_VS_EFFECTIVE", f"MITA={mita_cnt}, Effective={eff_cnt}"))

    final_sum = int(snapshot.get("final_sum") or 0)
    adj_sum = int(snapshot.get("adj_sum") or 0)
    payable_sum = int(snapshot.get("payable_sum") or 0)
    if final_sum + adj_sum != payable_sum:
        rows.append(("FAIL", "PAYABLE_PARITY", f"Final({final_sum})+Adj({adj_sum}) != Payable({payable_sum})"))
    else:
        rows.append(("PASS", "PAYABLE_PARITY", f"Final={final_sum}, Adj={adj_sum}, Payable={payable_sum}"))

    dup_groups = int(snapshot.get("dup_groups", 0))
    neg_rows = int(snapshot.get("neg_rows", 0))
    gt16h_rows = int(snapshot.get("gt16h_rows", 0))
    null_id_rows = int(snapshot.get("null_identity_rows", 0))
    for name, count in (
        ("DUPLICATE_KEYS", dup_groups),
        ("NEGATIVE_MINUTES", neg_rows),
        ("SHIFTS_GT_16H", gt16h_rows),
        ("NULL_IDENTITY", null_id_rows),
    ):
        rows.append(("FAIL" if count > 0 else "PASS", name, f"{count}"))

    br001_fail = int(snapshot.get("br001_fail", 0))
    br002_fail = int(snapshot.get("br002_fail", 0))
    br031_fail = int(snapshot.get("br031_fail", 0))
    rows.append(("FAIL" if br001_fail > 0 else "PASS", "BR-00.1_FAIL", f"{br001_fail}"))
    rows.append(("WARN" if br002_fail > 0 else "PASS", "BR-00.2_FAIL", f"{br002_fail}"))
    rows.append(("WARN" if br031_fail > 0 else "PASS", "BR-03.1_FAIL", f"{br031_fail}"))

    lag_days = snapshot.get("lag_days", [])
    if lag_days:
        summary = ", ".join(f"{d['dt']}(F={d['final_rows']}/P={d['prelim_rows']})" for d in lag_days)
        rows.append(("WARN", "APPROVAL_LAG_GT_2D", summary))
    else:
        rows.append(("PASS", "APPROVAL_LAG_GT_2D", "none"))

    has_fail = any(lvl == "FAIL" for lvl, _, _ in rows)
    has_warn = any(lvl == "WARN" for lvl, _, _ in rows)
    exit_code = 2 if (has_fail or (strict and has_warn)) else 0
    return rows, exit_code


def collect_snapshot(engine: Any, start_date: datetime.date, end_date: datetime.date) -> dict[str, Any]:
    period_month = start_date.replace(day=1)
    lag_cutoff = datetime.datetime.now(VN_TZ).date() - datetime.timedelta(days=2)

    with engine.connect() as conn:
        checksums = [dict(r) for r in conn.execute(text("EXEC dbo.usp_CheckLockedPayrollChecksums")).mappings()]
        fresh = conn.execute(
            text(
                """
                SELECT
                    (SELECT COUNT(*) FROM dbo.CheckInOut) AS mita_count,
                    (SELECT COUNT(*) FROM dbo.vw_CheckInOutEffective) AS eff_count,
                    (SELECT COUNT(*) FROM dbo.vw_AttendanceAdjustmentStatus
                      WHERE adjType = 'PUNCH_OVERRIDE' AND isApplied = 1 AND isReversed = 0) AS applied_punch_overrides
                """
            )
        ).mappings().one()
        inv = conn.execute(
            text(
                """
                SELECT
                    SUM(CASE WHEN totalWorkingMinutesAdj < 0 OR dayMinutesAdj < 0
                                  OR nightMinutesAdj < 0 OR totalOtMinutesAdj < 0 THEN 1 ELSE 0 END) AS neg_rows,
                    SUM(CASE WHEN totalWorkingMinutesAdj > 960
                                  AND employeeNum NOT IN ('PMK00018', 'PMK00062') THEN 1 ELSE 0 END) AS gt16h_rows,
                    SUM(CASE WHEN branch IS NULL OR employeeName IS NULL OR deviceEmployeeCode IS NULL
                             THEN 1 ELSE 0 END) AS null_identity_rows
                FROM dbo.tbl_AttendancePayrollFinal
                WHERE attendanceDate BETWEEN :s AND :e
                """
            ),
            {"s": start_date, "e": end_date},
        ).mappings().one()
        dup_groups = conn.execute(
            text(
                """
                SELECT COUNT(*) FROM (
                    SELECT employeeNum, attendanceDate, shiftAssigned
                    FROM dbo.tbl_AttendancePayrollFinal
                    WHERE attendanceDate BETWEEN :s AND :e
                    GROUP BY employeeNum, attendanceDate, shiftAssigned
                    HAVING COUNT(*) > 1
                ) d
                """
            ),
            {"s": start_date, "e": end_date},
        ).scalar()
        trace_map = {
            r[0]: int(r[1])
            for r in conn.execute(
                text(
                    """
                    SELECT ruleId, COUNT(*)
                    FROM dbo.vw_AttendanceRuleTraceCurrent
                    WHERE attendanceDate BETWEEN :s AND :e
                      AND status = 'FAIL'
                      AND ruleId IN ('BR-00.1', 'BR-00.2', 'BR-03.1')
                    GROUP BY ruleId
                    """
                ),
                {"s": start_date, "e": end_date},
            )
        }
        parity = conn.execute(
            text(
                """
                SELECT
                    (SELECT SUM(totalWorkingMinutesAdj)
                       FROM dbo.tbl_AttendancePayrollFinal
                      WHERE attendanceDate >= :pm AND attendanceDate < DATEADD(MONTH, 1, :pm)) AS final_sum,
                    (SELECT SUM(adjTotalMinutes)
                       FROM dbo.vw_AttendancePayrollPayable
                      WHERE periodMonth = :pm) AS adj_sum,
                    (SELECT SUM(payableTotalMinutes)
                       FROM dbo.vw_AttendancePayrollPayable
                      WHERE periodMonth = :pm) AS payable_sum
                """
            ),
            {"pm": period_month},
        ).mappings().one()
        lag_days = [
            dict(r)
            for r in conn.execute(
                text(
                    """
                    SELECT
                        CONVERT(varchar(10), p.attendanceDate, 23) AS dt,
                        COUNT(*) AS prelim_rows,
                        (SELECT COUNT(*) FROM dbo.tbl_AttendancePayrollFinal f
                          WHERE f.attendanceDate = p.attendanceDate) AS final_rows
                    FROM dbo.tbl_AttendancePayrollPrelim p
                    WHERE p.attendanceDate BETWEEN :s AND :cutoff
                    GROUP BY p.attendanceDate
                    HAVING (SELECT COUNT(*) FROM dbo.tbl_AttendancePayrollFinal f
                             WHERE f.attendanceDate = p.attendanceDate) < COUNT(*) - 10
                    ORDER BY p.attendanceDate
                    """
                ),
                {"s": start_date, "cutoff": min(end_date, lag_cutoff)},
            ).mappings()
        ]

    return {
        "checksums": checksums,
        "mita_count": fresh["mita_count"],
        "eff_count": fresh["eff_count"],
        "applied_punch_overrides": fresh["applied_punch_overrides"],
        "dup_groups": dup_groups or 0,
        "neg_rows": inv["neg_rows"] or 0,
        "gt16h_rows": inv["gt16h_rows"] or 0,
        "null_identity_rows": inv["null_identity_rows"] or 0,
        "br001_fail": trace_map.get("BR-00.1", 0),
        "br002_fail": trace_map.get("BR-00.2", 0),
        "br031_fail": trace_map.get("BR-03.1", 0),
        "final_sum": parity["final_sum"] or 0,
        "adj_sum": parity["adj_sum"] or 0,
        "payable_sum": parity["payable_sum"] or 0,
        "lag_days": lag_days,
    }


def main(argv: list[str] | None = None) -> int:
    today = datetime.datetime.now(VN_TZ).date()
    default_start = today.replace(day=1).isoformat()
    default_end = (today - datetime.timedelta(days=1)).isoformat() if today.day > 1 else today.isoformat()

    parser = argparse.ArgumentParser(description="PMK HR Attendance Data Completeness & Accuracy Scorecard")
    parser.add_argument("--start", default=default_start, help="Start date YYYY-MM-DD")
    parser.add_argument("--end", default=default_end, help="End date YYYY-MM-DD")
    parser.add_argument("--strict", action="store_true", help="Exit 2 on WARN as well as FAIL (month-end lock gate)")
    args = parser.parse_args(argv)

    start_date = datetime.date.fromisoformat(args.start)
    end_date = datetime.date.fromisoformat(args.end)
    if start_date > end_date:
        print(f"[FAIL] start ({start_date}) > end ({end_date})")
        return 2

    load_env(Path(__file__).resolve())
    engine = create_mssql_engine()
    snapshot = collect_snapshot(engine, start_date, end_date)
    rows, code = evaluate_scorecard(snapshot, strict=args.strict)

    print(f"PMK HR Attendance DQ Scorecard ({start_date}..{end_date}, strict={args.strict})")
    for level, name, detail in rows:
        print(f"  [{level:<4}] {name:<20} {detail}")
    status = "PASS" if code == 0 else "FAIL"
    print(f"OVERALL: {status} (exit={code})")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
