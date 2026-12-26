"""Read-only PostgreSQL access layer — queries hr.\"vw*\" views ONLY."""

from __future__ import annotations

import datetime
import math
from functools import lru_cache
from typing import Any

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from app.config import get_settings

DEFAULT_PAGE_SIZE = 100
MAX_PAGE_SIZE = 200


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


def fetch_daily_attendance_page(
    engine: Engine,
    branch_code: str = "",
    search: str = "",
    attendance_date: str = "",
    include_demo: bool = False,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> dict[str, Any]:
    safe_page, safe_size = _normalize_pagination(page, page_size)
    cleaned_branch = branch_code.strip().upper()[:20]
    cleaned_search = search.strip()[:50]
    parsed_date = _parse_iso_date(attendance_date)

    where_clause = """
        WHERE (:include_demo = TRUE OR "employeeCode" NOT LIKE 'DEMO%')
          AND (:branch = '' OR "branchCode" = :branch)
          AND (:search = '' OR "employeeCode" ILIKE :pattern OR "displayName" ILIKE :pattern)
          AND (:att_date IS NULL OR "attendanceDate" = :att_date)
    """
    params: dict[str, Any] = {
        "include_demo": bool(include_demo),
        "branch": cleaned_branch,
        "search": cleaned_search,
        "pattern": f"%{cleaned_search}%",
        "att_date": parsed_date,
    }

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
    branch_code: str = "",
    flag: str = "",
    search: str = "",
    attendance_date: str = "",
    include_demo: bool = False,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> dict[str, Any]:
    safe_page, safe_size = _normalize_pagination(page, page_size)
    cleaned_branch = branch_code.strip().upper()[:20]
    cleaned_flag = flag.strip()[:50]
    cleaned_search = search.strip()[:50]
    parsed_date = _parse_iso_date(attendance_date)

    where_clause = """
        WHERE (:include_demo = TRUE OR "dataKind" <> 'DEMO')
          AND (:branch = '' OR "branchCode" = :branch)
          AND (:flag = '' OR "punchStatusFlag" = :flag)
          AND (:search = '' OR "employeeCode" ILIKE :pattern OR "displayName" ILIKE :pattern)
          AND (:att_date IS NULL OR "attendanceDate" = :att_date)
    """
    params: dict[str, Any] = {
        "include_demo": bool(include_demo),
        "branch": cleaned_branch,
        "flag": cleaned_flag,
        "search": cleaned_search,
        "pattern": f"%{cleaned_search}%",
        "att_date": parsed_date,
    }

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
    branch_code: str = "",
    search: str = "",
    include_demo: bool = False,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> dict[str, Any]:
    safe_page, safe_size = _normalize_pagination(page, page_size)
    cleaned_branch = branch_code.strip().upper()[:20]
    cleaned_search = search.strip()[:50]

    where_clause = """
        WHERE (:include_demo = TRUE OR "employeeCode" NOT LIKE 'DEMO%')
          AND (:branch = '' OR "branchCode" = :branch)
          AND (:search = '' OR "employeeCode" ILIKE :pattern OR "displayName" ILIKE :pattern)
    """
    params: dict[str, Any] = {
        "include_demo": bool(include_demo),
        "branch": cleaned_branch,
        "search": cleaned_search,
        "pattern": f"%{cleaned_search}%",
    }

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
    branch_code: str = "",
    search: str = "",
    include_demo: bool = False,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> dict[str, Any]:
    safe_page, safe_size = _normalize_pagination(page, page_size)
    cleaned_branch = branch_code.strip().upper()[:20]
    cleaned_search = search.strip()[:50]

    where_clause = """
        WHERE (:include_demo = TRUE OR "dataKind" <> 'DEMO')
          AND (:branch = '' OR "branchCode" = :branch)
          AND (:search = '' OR "employeeCode" ILIKE :pattern OR "displayName" ILIKE :pattern)
    """
    params: dict[str, Any] = {
        "include_demo": bool(include_demo),
        "branch": cleaned_branch,
        "search": cleaned_search,
        "pattern": f"%{cleaned_search}%",
    }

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
    branch_code: str = "",
    risk_tier: str = "",
    risk_class: str = "",
    signal: str = "",
    search: str = "",
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> dict[str, Any]:
    safe_page, safe_size = _normalize_pagination(page, page_size)
    cleaned_branch = branch_code.strip().upper()[:20]
    cleaned_tier = risk_tier.strip().upper()[:10]
    cleaned_class = risk_class.strip().upper()[:20]
    cleaned_signal = signal.strip().upper()[:40]
    cleaned_search = search.strip()[:50]

    where_clause = """
        WHERE (:branch = '' OR "branchCode" = :branch)
          AND (:tier = '' OR "riskTier" = :tier)
          AND (:rclass = '' OR "riskClass" = :rclass)
          AND (:signal = '' OR "signalCodes" ILIKE :signal_pattern)
          AND (:search = '' OR "employeeCode" ILIKE :pattern OR "displayName" ILIKE :pattern)
    """
    params: dict[str, Any] = {
        "branch": cleaned_branch,
        "tier": cleaned_tier,
        "rclass": cleaned_class,
        "signal": cleaned_signal,
        "signal_pattern": f"%{cleaned_signal}%",
        "search": cleaned_search,
        "pattern": f"%{cleaned_search}%",
    }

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
