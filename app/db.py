"""Read-only PostgreSQL access layer — queries hr.\"vw*\" views ONLY."""

from __future__ import annotations

import datetime
import math
import unicodedata
from collections.abc import Sequence
from functools import lru_cache
from typing import Any

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from app.config import get_settings

DEFAULT_PAGE_SIZE = 100
MAX_PAGE_SIZE = 200
ALL_BRANCHES: tuple[str, ...] = ("CN1", "CN2", "CN3", "CN4")
ALL_YEARS: tuple[int, ...] = (2025, 2026, 2027)
ALL_MONTHS: tuple[int, ...] = tuple(range(1, 13))


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    settings = get_settings()
    return create_engine(
        settings.database_url,
        pool_size=2,
        max_overflow=0,
        pool_pre_ping=True,
        future=True,
    )


def _normalize_pagination(page: int, page_size: int) -> tuple[int, int]:
    safe_size = max(1, min(int(page_size), MAX_PAGE_SIZE))
    safe_page = max(1, int(page))
    return safe_page, safe_size


def _build_page_result(
    rows: list[dict[str, Any]],
    total: int,
    page: int,
    page_size: int,
) -> dict[str, Any]:
    total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1
    safe_page = min(page, total_pages)
    if total == 0:
        start_idx = 0
        end_idx = 0
    else:
        start_idx = (safe_page - 1) * page_size + 1
        end_idx = min(safe_page * page_size, total)
    return {
        "rows": rows,
        "total": total,
        "page": safe_page,
        "page_size": page_size,
        "total_pages": total_pages,
        "start_idx": start_idx,
        "end_idx": end_idx,
        "has_prev": safe_page > 1,
        "has_next": safe_page < total_pages,
    }


def _parse_iso_date(raw_date: str) -> datetime.date | None:
    cleaned = raw_date.strip()
    if not cleaned:
        return None
    try:
        return datetime.date.fromisoformat(cleaned)
    except ValueError:
        return None


def _clean_str_list(values: Sequence[str] | None, *, upper: bool = False, max_len: int = 50) -> list[str]:
    if not values:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for raw in values:
        v = str(raw).strip()[:max_len]
        if upper:
            v = v.upper()
        if v and v not in seen:
            seen.add(v)
            out.append(v)
    return out


def _clean_int_list(values: Sequence[int] | None, *, min_val: int, max_val: int) -> list[int]:
    if not values:
        return []
    out: list[int] = []
    seen: set[int] = set()
    for raw in values:
        iv = int(raw)
        if min_val <= iv <= max_val and iv not in seen:
            seen.add(iv)
            out.append(iv)
    return out


def fetch_cockpit(engine: Engine) -> dict[str, Any]:
    sql = text(
        """
        SELECT
            "branchCount",
            "activeEmployeeCount",
            "syntheticEmployeeCount",
            "rawMitaPunchCount",
            "syntheticPunchCount",
            "calculatedPayrollRows",
            "flaggedRiskCount",
            "openPeriodCount",
            "latestHeartbeatDate",
            "latestHeartbeatStatus",
            "snapshotDate"
        FROM hr."vwFounderCockpit"
        LIMIT 1
        """
    )
    with engine.connect() as conn:
        row = conn.execute(sql).mappings().first()
    return dict(row) if row else {}


def fetch_periods(engine: Engine, limit: int = 12) -> list[dict[str, Any]]:
    sql = text(
        """
        SELECT
            "periodMonth",
            "periodStatus",
            "lockVersion",
            "verifiedBy",
            "verifiedDate",
            "lockedBy",
            "lockedDate",
            "updatedDate"
        FROM hr."vwPayrollPeriodStatus"
        LIMIT :limit
        """
    )
    _, safe_limit = _normalize_pagination(1, limit)
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(sql, {"limit": safe_limit}).mappings().all()]


def fetch_heartbeats(engine: Engine, limit: int = 10) -> list[dict[str, Any]]:
    sql = text(
        """
        SELECT
            "heartbeatId",
            "agentName",
            "watermarkDate",
            "pushedCount",
            "status",
            "reportedDate"
        FROM hr."vwAgentHeartbeat"
        LIMIT :limit
        """
    )
    _, safe_limit = _normalize_pagination(1, limit)
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(sql, {"limit": safe_limit}).mappings().all()]


def _build_date_clauses(
    *,
    col: str,
    start_date: str,
    end_date: str,
    years: Sequence[int] | None,
    months: Sequence[int] | None,
    params: dict[str, Any],
) -> list[str]:
    clauses: list[str] = []
    parsed_start = _parse_iso_date(start_date)
    parsed_end = _parse_iso_date(end_date)
    if parsed_start is not None:
        clauses.append(f'{col} >= :start_date')
        params["start_date"] = parsed_start
    if parsed_end is not None:
        clauses.append(f'{col} <= :end_date')
        params["end_date"] = parsed_end

    clean_years = _clean_int_list(years, min_val=2020, max_val=2100)
    if clean_years:
        clauses.append(f'EXTRACT(YEAR FROM {col})::INTEGER = ANY(:years)')
        params["years"] = clean_years

    clean_months = _clean_int_list(months, min_val=1, max_val=12)
    if clean_months:
        clauses.append(f'EXTRACT(MONTH FROM {col})::INTEGER = ANY(:months)')
        params["months"] = clean_months

    return clauses


def fetch_daily_attendance_page(
    engine: Engine,
    branches: Sequence[str] | None = None,
    search: str = "",
    start_date: str = "",
    end_date: str = "",
    years: Sequence[int] | None = None,
    months: Sequence[int] | None = None,
    include_demo: bool = False,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> dict[str, Any]:
    safe_page, safe_size = _normalize_pagination(page, page_size)
    clean_branches = _clean_str_list(branches, upper=True, max_len=20)
    cleaned_search = search.strip()[:50]

    clauses = ['(:include_demo = TRUE OR "employeeCode" NOT LIKE \'DEMO%\')']
    params: dict[str, Any] = {"include_demo": bool(include_demo)}
    if clean_branches:
        clauses.append('"branchCode" = ANY(:branches)')
        params["branches"] = clean_branches
    if cleaned_search:
        clauses.append('("employeeCode" ILIKE :pattern OR "displayName" ILIKE :pattern)')
        params["pattern"] = f"%{cleaned_search}%"
    clauses.extend(
        _build_date_clauses(
            col='"attendanceDate"',
            start_date=start_date,
            end_date=end_date,
            years=years,
            months=months,
            params=params,
        )
    )
    where_clause = "WHERE " + " AND ".join(clauses)

    count_sql = text(f'SELECT COUNT(*)::INTEGER FROM hr."vwDailyAttendance" {where_clause}')
    with engine.connect() as conn:
        total = int(conn.execute(count_sql, params).scalar_one() or 0)
        total_pages = max(1, math.ceil(total / safe_size)) if total > 0 else 1
        clamped_page = min(safe_page, total_pages)
        offset = (clamped_page - 1) * safe_size

        data_sql = text(
            f"""
            SELECT
                "attendanceDate",
                "employeeCode",
                "displayName",
                "branchCode",
                "shiftCode",
                "totalWorkingMin",
                "dayMin",
                "nightMin",
                "otMin",
                "totalManDay",
                "punchStatusFlag",
                "calculatedDate"
            FROM hr."vwDailyAttendance"
            {where_clause}
            ORDER BY "attendanceDate" DESC, "employeeCode" ASC, "shiftCode" ASC
            LIMIT :limit OFFSET :offset
            """
        )
        rows = [
            dict(r)
            for r in conn.execute(
                data_sql,
                {**params, "limit": safe_size, "offset": offset},
            ).mappings().all()
        ]

    return _build_page_result(rows, total, clamped_page, safe_size)


def fetch_risk_flag_counts(
    engine: Engine,
    include_demo: bool = False,
) -> list[dict[str, Any]]:
    sql = text(
        """
        SELECT
            "punchStatusFlag",
            COUNT(*)::INTEGER AS "flagCount"
        FROM hr."vwRiskQueue"
        WHERE (:include_demo = TRUE OR "dataKind" <> 'DEMO')
        GROUP BY "punchStatusFlag"
        ORDER BY "flagCount" DESC, "punchStatusFlag" ASC
        """
    )
    with engine.connect() as conn:
        return [
            dict(r)
            for r in conn.execute(sql, {"include_demo": bool(include_demo)}).mappings().all()
        ]


def fetch_risk_queue_page(
    engine: Engine,
    branches: Sequence[str] | None = None,
    flags: Sequence[str] | None = None,
    search: str = "",
    start_date: str = "",
    end_date: str = "",
    years: Sequence[int] | None = None,
    months: Sequence[int] | None = None,
    include_demo: bool = False,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> dict[str, Any]:
    safe_page, safe_size = _normalize_pagination(page, page_size)
    clean_branches = _clean_str_list(branches, upper=True, max_len=20)
    clean_flags = _clean_str_list(flags, upper=False, max_len=50)
    cleaned_search = search.strip()[:50]

    clauses = ['(:include_demo = TRUE OR "dataKind" <> \'DEMO\')']
    params: dict[str, Any] = {"include_demo": bool(include_demo)}
    if clean_branches:
        clauses.append('"branchCode" = ANY(:branches)')
        params["branches"] = clean_branches
    if clean_flags:
        clauses.append('"punchStatusFlag" = ANY(:flags)')
        params["flags"] = clean_flags
    if cleaned_search:
        clauses.append('("employeeCode" ILIKE :pattern OR "displayName" ILIKE :pattern)')
        params["pattern"] = f"%{cleaned_search}%"
    clauses.extend(
        _build_date_clauses(
            col='"attendanceDate"',
            start_date=start_date,
            end_date=end_date,
            years=years,
            months=months,
            params=params,
        )
    )
    where_clause = "WHERE " + " AND ".join(clauses)

    count_sql = text(f'SELECT COUNT(*)::INTEGER FROM hr."vwRiskQueue" {where_clause}')
    with engine.connect() as conn:
        total = int(conn.execute(count_sql, params).scalar_one() or 0)
        total_pages = max(1, math.ceil(total / safe_size)) if total > 0 else 1
        clamped_page = min(safe_page, total_pages)
        offset = (clamped_page - 1) * safe_size

        data_sql = text(
            f"""
            SELECT
                "riskRowId",
                "attendanceDate",
                "employeeCode",
                "displayName",
                "branchCode",
                "shiftCode",
                "totalWorkingMin",
                "punchStatusFlag",
                "dataKind",
                "calculatedDate"
            FROM hr."vwRiskQueue"
            {where_clause}
            ORDER BY "attendanceDate" DESC, "riskRowId" DESC
            LIMIT :limit OFFSET :offset
            """
        )
        rows = [
            dict(r)
            for r in conn.execute(
                data_sql,
                {**params, "limit": safe_size, "offset": offset},
            ).mappings().all()
        ]

    return _build_page_result(rows, total, clamped_page, safe_size)


def fetch_adjustments(engine: Engine, limit: int = 100) -> list[dict[str, Any]]:
    sql = text(
        """
        SELECT
            "requestId",
            "attendanceDate",
            "employeeCode",
            "requestType",
            "statusCode",
            "requestedDate"
        FROM hr."vwAdjustmentInbox"
        LIMIT :limit
        """
    )
    _, safe_limit = _normalize_pagination(1, limit)
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(sql, {"limit": safe_limit}).mappings().all()]


def fetch_directory_page(
    engine: Engine,
    branches: Sequence[str] | None = None,
    search: str = "",
    include_demo: bool = False,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> dict[str, Any]:
    safe_page, safe_size = _normalize_pagination(page, page_size)
    clean_branches = _clean_str_list(branches, upper=True, max_len=20)
    cleaned_search = search.strip()[:50]

    clauses = ['(:include_demo = TRUE OR "employeeCode" NOT LIKE \'DEMO%\')']
    params: dict[str, Any] = {"include_demo": bool(include_demo)}
    if clean_branches:
        clauses.append('"branchCode" = ANY(:branches)')
        params["branches"] = clean_branches
    if cleaned_search:
        clauses.append('("employeeCode" ILIKE :pattern OR "displayName" ILIKE :pattern)')
        params["pattern"] = f"%{cleaned_search}%"
    where_clause = "WHERE " + " AND ".join(clauses)

    count_sql = text(f'SELECT COUNT(*)::INTEGER FROM hr."vwEmployeeDirectory" {where_clause}')
    with engine.connect() as conn:
        total = int(conn.execute(count_sql, params).scalar_one() or 0)
        total_pages = max(1, math.ceil(total / safe_size)) if total > 0 else 1
        clamped_page = min(safe_page, total_pages)
        offset = (clamped_page - 1) * safe_size

        data_sql = text(
            f"""
            SELECT
                "employeeCode",
                "displayName",
                "nickName",
                "branchCode",
                "branchName",
                "deptName",
                "title",
                "hireDate",
                "isActive"
            FROM hr."vwEmployeeDirectory"
            {where_clause}
            ORDER BY "employeeCode" ASC
            LIMIT :limit OFFSET :offset
            """
        )
        rows = [
            dict(r)
            for r in conn.execute(
                data_sql,
                {**params, "limit": safe_size, "offset": offset},
            ).mappings().all()
        ]

    return _build_page_result(rows, total, clamped_page, safe_size)


def fetch_branch_summary(engine: Engine) -> list[dict[str, Any]]:
    sql = text(
        """
        SELECT
            "branchCode",
            "branchName",
            "employeeCount",
            "shiftCount",
            "totalManDay",
            "workedHours",
            "dayHours",
            "nightHours",
            "otHours",
            "exceptionCount",
            "latestCalculatedDate"
        FROM hr."vwBranchSummary"
        ORDER BY "branchCode" ASC
        LIMIT 20
        """
    )
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(sql).mappings().all()]


def fetch_employee_summary_page(
    engine: Engine,
    branches: Sequence[str] | None = None,
    search: str = "",
    include_demo: bool = False,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> dict[str, Any]:
    safe_page, safe_size = _normalize_pagination(page, page_size)
    clean_branches = _clean_str_list(branches, upper=True, max_len=20)
    cleaned_search = search.strip()[:50]

    clauses = ['(:include_demo = TRUE OR "dataKind" <> \'DEMO\')']
    params: dict[str, Any] = {"include_demo": bool(include_demo)}
    if clean_branches:
        clauses.append('"branchCode" = ANY(:branches)')
        params["branches"] = clean_branches
    if cleaned_search:
        clauses.append('("employeeCode" ILIKE :pattern OR "displayName" ILIKE :pattern)')
        params["pattern"] = f"%{cleaned_search}%"
    where_clause = "WHERE " + " AND ".join(clauses)

    count_sql = text(f'SELECT COUNT(*)::INTEGER FROM hr."vwEmployeeSummary" {where_clause}')
    with engine.connect() as conn:
        total = int(conn.execute(count_sql, params).scalar_one() or 0)
        total_pages = max(1, math.ceil(total / safe_size)) if total > 0 else 1
        clamped_page = min(safe_page, total_pages)
        offset = (clamped_page - 1) * safe_size

        data_sql = text(
            f"""
            SELECT
                "employeeCode",
                "displayName",
                "branchCode",
                "deptName",
                "shiftCount",
                "workdayCount",
                "totalWorkingMin",
                "dayMin",
                "nightMin",
                "otMin",
                "totalManDay",
                "exceptionCount",
                "dataKind",
                "latestCalculatedDate"
            FROM hr."vwEmployeeSummary"
            {where_clause}
            ORDER BY "totalManDay" DESC, "employeeCode" ASC
            LIMIT :limit OFFSET :offset
            """
        )
        rows = [
            dict(r)
            for r in conn.execute(
                data_sql,
                {**params, "limit": safe_size, "offset": offset},
            ).mappings().all()
        ]

    return _build_page_result(rows, total, clamped_page, safe_size)


def fetch_fraud_tier_counts(engine: Engine) -> list[dict[str, Any]]:
    sql = text(
        """
        SELECT
            "riskTier",
            "riskClass",
            COUNT(*)::INTEGER AS "rowCount"
        FROM hr."vwFraudSignals"
        GROUP BY "riskTier", "riskClass"
        ORDER BY
            CASE "riskTier" WHEN 'HIGH' THEN 1 WHEN 'MED' THEN 2 WHEN 'LOW' THEN 3 ELSE 4 END,
            "rowCount" DESC
        """
    )
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(sql).mappings().all()]


def fetch_fraud_signals_page(
    engine: Engine,
    branches: Sequence[str] | None = None,
    tiers: Sequence[str] | None = None,
    rclasses: Sequence[str] | None = None,
    signals: Sequence[str] | None = None,
    search: str = "",
    start_date: str = "",
    end_date: str = "",
    years: Sequence[int] | None = None,
    months: Sequence[int] | None = None,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> dict[str, Any]:
    safe_page, safe_size = _normalize_pagination(page, page_size)
    clean_branches = _clean_str_list(branches, upper=True, max_len=20)
    clean_tiers = _clean_str_list(tiers, upper=True, max_len=10)
    clean_classes = _clean_str_list(rclasses, upper=True, max_len=20)
    clean_signals = _clean_str_list(signals, upper=True, max_len=40)
    cleaned_search = search.strip()[:50]

    clauses: list[str] = ["1 = 1"]
    params: dict[str, Any] = {}
    if clean_branches:
        clauses.append('"branchCode" = ANY(:branches)')
        params["branches"] = clean_branches
    if clean_tiers:
        clauses.append('"riskTier" = ANY(:tiers)')
        params["tiers"] = clean_tiers
    if clean_classes:
        clauses.append('"riskClass" = ANY(:rclasses)')
        params["rclasses"] = clean_classes
    if clean_signals:
        sig_or = []
        for idx, sig in enumerate(clean_signals):
            pname = f"sig_{idx}"
            sig_or.append(f'"signalCodes" ILIKE :{pname}')
            params[pname] = f"%{sig}%"
        clauses.append("(" + " OR ".join(sig_or) + ")")
    if cleaned_search:
        clauses.append('("employeeCode" ILIKE :pattern OR "displayName" ILIKE :pattern)')
        params["pattern"] = f"%{cleaned_search}%"
    clauses.extend(
        _build_date_clauses(
            col='"attendanceDate"',
            start_date=start_date,
            end_date=end_date,
            years=years,
            months=months,
            params=params,
        )
    )
    where_clause = "WHERE " + " AND ".join(clauses)

    count_sql = text(f'SELECT COUNT(*)::INTEGER FROM hr."vwFraudSignals" {where_clause}')
    with engine.connect() as conn:
        total = int(conn.execute(count_sql, params).scalar_one() or 0)
        total_pages = max(1, math.ceil(total / safe_size)) if total > 0 else 1
        clamped_page = min(safe_page, total_pages)
        offset = (clamped_page - 1) * safe_size

        data_sql = text(
            f"""
            SELECT
                "signalRowId",
                "employeeCode",
                "displayName",
                "branchCode",
                "deptName",
                "attendanceDate",
                "shiftCode",
                "punchStatusFlag",
                "rawPunchCount",
                "rawSpanMin",
                "distinctDeviceCount",
                "paidMin",
                "paidOtMin",
                "estimatedBenefitMin",
                "riskScore",
                "riskTier",
                "riskClass",
                "signalCodes",
                "firstRawDate",
                "lastRawDate",
                "partialCoverage"
            FROM hr."vwFraudSignals"
            {where_clause}
            ORDER BY "riskScore" DESC, "attendanceDate" DESC, "signalRowId" DESC
            LIMIT :limit OFFSET :offset
            """
        )
        rows = [
            dict(r)
            for r in conn.execute(
                data_sql,
                {**params, "limit": safe_size, "offset": offset},
            ).mappings().all()
        ]

    return _build_page_result(rows, total, clamped_page, safe_size)


def fetch_fraud_30d(engine: Engine, limit: int = 30) -> list[dict[str, Any]]:
    sql = text(
        """
        SELECT
            "employeeCode",
            "displayName",
            "branchCode",
            "asOfDate",
            "eligibleWorkdays30d",
            "flaggedDays30d",
            "flaggedDayPct30d",
            "highRows30d",
            "fraudReviewRows30d",
            "errorRows30d",
            "totalEstimatedBenefitMin30d",
            "maxRiskScore30d",
            "escalationTier30d"
        FROM hr."vwFraud30d"
        ORDER BY
            CASE "escalationTier30d" WHEN 'P1_ESCALATE' THEN 1 WHEN 'P2_PATTERN' THEN 2 ELSE 3 END,
            "maxRiskScore30d" DESC,
            "flaggedDays30d" DESC
        LIMIT :limit
        """
    )
    _, safe_limit = _normalize_pagination(1, limit)
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(sql, {"limit": safe_limit}).mappings().all()]


def fold_vi(text_val: str) -> str:
    """Accent-insensitive Vietnamese fold (handles đ/Đ and NFC/NFD)."""
    normalized = unicodedata.normalize("NFD", text_val or "")
    stripped = "".join(ch for ch in normalized if unicodedata.category(ch) != "Mn")
    return stripped.replace("đ", "d").replace("Đ", "D").lower().strip()


def fetch_employee_autocomplete(
    engine: Engine,
    query: str = "",
    include_demo: bool = False,
    limit: int = 12,
) -> list[dict[str, Any]]:
    """Fast accent-insensitive employee suggestions from hr.\"vwEmployeeDirectory\"."""
    _, safe_limit = _normalize_pagination(1, min(limit, 20))
    needle = fold_vi(query[:50])
    sql = text(
        """
        SELECT
            "employeeCode",
            "displayName",
            COALESCE("branchCode", '—') AS "branchCode",
            "isActive"
        FROM hr."vwEmployeeDirectory"
        WHERE (:include_demo = TRUE OR "employeeCode" NOT LIKE 'DEMO%')
        ORDER BY "isActive" DESC, "employeeCode" ASC
        LIMIT 200
        """
    )
    with engine.connect() as conn:
        all_rows = [dict(r) for r in conn.execute(sql, {"include_demo": bool(include_demo)}).mappings().all()]

    if not needle:
        return all_rows[:safe_limit]

    matches: list[dict[str, Any]] = []
    for row in all_rows:
        hay_code = fold_vi(str(row["employeeCode"]))
        hay_name = fold_vi(str(row["displayName"]))
        hay_branch = fold_vi(str(row["branchCode"]))
        if needle in hay_code or needle in hay_name or needle in hay_branch:
            matches.append(row)
            if len(matches) >= safe_limit:
                break
    return matches
