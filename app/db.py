"""Read-only PostgreSQL access layer — queries hr.\"vw*\" views ONLY."""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from app.config import get_settings

MAX_ROWS = 200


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


def _clamp_limit(limit: int) -> int:
    return max(1, min(int(limit), MAX_ROWS))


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
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(sql, {"limit": _clamp_limit(limit)}).mappings().all()]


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
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(sql, {"limit": _clamp_limit(limit)}).mappings().all()]


def fetch_daily_attendance(
    engine: Engine,
    branch_code: str = "",
    search: str = "",
    limit: int = 100,
) -> list[dict[str, Any]]:
    sql = text(
        """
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
        WHERE (:branch = '' OR "branchCode" = :branch)
          AND (:search = '' OR "employeeCode" ILIKE :pattern OR "displayName" ILIKE :pattern)
        ORDER BY "attendanceDate" DESC, "employeeCode" ASC
        LIMIT :limit
        """
    )
    cleaned_branch = branch_code.strip().upper()[:20]
    cleaned_search = search.strip()[:50]
    with engine.connect() as conn:
        rows = conn.execute(
            sql,
            {
                "branch": cleaned_branch,
                "search": cleaned_search,
                "pattern": f"%{cleaned_search}%",
                "limit": _clamp_limit(limit),
            },
        ).mappings().all()
    return [dict(r) for r in rows]


def fetch_risk_queue(engine: Engine, branch_code: str = "", limit: int = 100) -> list[dict[str, Any]]:
    sql = text(
        """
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
        WHERE (:branch = '' OR "branchCode" = :branch)
        ORDER BY "attendanceDate" DESC, "riskRowId" DESC
        LIMIT :limit
        """
    )
    cleaned_branch = branch_code.strip().upper()[:20]
    with engine.connect() as conn:
        return [
            dict(r)
            for r in conn.execute(
                sql,
                {"branch": cleaned_branch, "limit": _clamp_limit(limit)},
            ).mappings().all()
        ]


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
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(sql, {"limit": _clamp_limit(limit)}).mappings().all()]


def fetch_directory(engine: Engine, search: str = "", limit: int = 100) -> list[dict[str, Any]]:
    sql = text(
        """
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
        WHERE (:search = '' OR "employeeCode" ILIKE :pattern OR "displayName" ILIKE :pattern)
        ORDER BY "employeeCode" ASC
        LIMIT :limit
        """
    )
    cleaned_search = search.strip()[:50]
    with engine.connect() as conn:
        return [
            dict(r)
            for r in conn.execute(
                sql,
                {
                    "search": cleaned_search,
                    "pattern": f"%{cleaned_search}%",
                    "limit": _clamp_limit(limit),
                },
            ).mappings().all()
        ]
