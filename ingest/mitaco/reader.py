"""Week 2: 1-way read-only MITACOSQL -> PostgreSQL 18 punch reader.

Guarantees:
  * Strictly READ-ONLY against MITACOSQL dbo.CheckInOut (zero writes ever).
  * Transfers ONLY non-PII punch columns (ID, MaChamCong, GioCham, TenMay, MaSoMay, KieuCham).
  * Deterministic SHA-256 punchHash + ON CONFLICT DO NOTHING idempotency.
  * Local SQLite watermark advanced ONLY AFTER PostgreSQL commit succeeds.
  * Rolling 72h replay window catches late-arriving terminal punches.
  * Writes heartbeat row to hr."coreAgentHeartbeat" on every run.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import os
import sqlite3
import sys
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import create_engine, text

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
REPO_ROOT = Path(__file__).resolve().parents[2]
ATTENDANCE_ROOT = REPO_ROOT / "hr-attendance"


def canonical_punch_hash(
    source_row_id: int,
    device_employee_code: str,
    punch_dt_vn: datetime.datetime,
    device_name: str,
) -> str:
    """Return deterministic SHA-256 hex digest for a raw MITA punch."""
    iso_local = punch_dt_vn.astimezone(VN_TZ).strftime("%Y-%m-%dT%H:%M:%S")
    payload = f"{device_employee_code.strip()}|{iso_local}|{device_name.strip()}|{int(source_row_id)}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def to_vn_datetime(raw_dt: datetime.datetime) -> datetime.datetime:
    """Interpret naive MITACOSQL GioCham as Asia/Ho_Chi_Minh local time."""
    if raw_dt.tzinfo is None:
        return raw_dt.replace(tzinfo=VN_TZ)
    return raw_dt.astimezone(VN_TZ)


def build_mita_select_sql() -> str:
    return """
        SELECT
            ID AS sourceRowId,
            CAST(MaChamCong AS VARCHAR(50)) AS deviceEmployeeCode,
            GioCham AS punchDateRaw,
            ISNULL(LTRIM(RTRIM(TenMay)), N'') AS deviceName,
            MaSoMay AS deviceNumber,
            KieuCham AS punchType
        FROM dbo.CheckInOut
        WHERE GioCham >= :start_dt AND GioCham < :end_dt
        ORDER BY GioCham ASC, ID ASC
    """


class WatermarkStore:
    """Tiny local SQLite watermark store (advances only after durable PG commit)."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS watermark (
                    agentName TEXT PRIMARY KEY,
                    lastPunchIso TEXT NOT NULL,
                    updatedDate TEXT NOT NULL
                )
                """
            )

    def get(self, agent_name: str) -> datetime.datetime | None:
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT lastPunchIso FROM watermark WHERE agentName = ?",
                (agent_name,),
            ).fetchone()
        if not row:
            return None
        return to_vn_datetime(datetime.datetime.fromisoformat(row[0]))

    def set(self, agent_name: str, punch_dt: datetime.datetime) -> None:
        now_iso = datetime.datetime.now(VN_TZ).isoformat()
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO watermark (agentName, lastPunchIso, updatedDate)
                VALUES (?, ?, ?)
                ON CONFLICT(agentName) DO UPDATE SET
                    lastPunchIso = excluded.lastPunchIso,
                    updatedDate = excluded.updatedDate
                """,
                (agent_name, punch_dt.astimezone(VN_TZ).isoformat(), now_iso),
            )


def transform_rows(raw_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for r in raw_rows:
        dt_vn = to_vn_datetime(r["punchDateRaw"])
        dev_code = str(r["deviceEmployeeCode"]).strip()
        dev_name = str(r.get("deviceName") or "").strip()
        src_id = int(r["sourceRowId"])
        out.append(
            {
                "punchHash": canonical_punch_hash(src_id, dev_code, dt_vn, dev_name),
                "sourceRowId": src_id,
                "deviceEmployeeCode": dev_code,
                "punchDate": dt_vn,
                "deviceName": dev_name or None,
                "deviceNumber": int(r["deviceNumber"]) if r.get("deviceNumber") is not None else None,
                "punchType": str(r["punchType"]).strip() if r.get("punchType") is not None else None,
                "punchSource": "MITA",
            }
        )
    return out


def load_mita_engine():
    sys.path.insert(0, str(ATTENDANCE_ROOT))
    from src.common import create_mssql_engine, load_env

    load_env(ATTENDANCE_ROOT / "src" / "common.py")
    return create_mssql_engine()


def sync_punches(
    *,
    pg_url: str,
    start_dt: datetime.datetime,
    end_dt: datetime.datetime,
    state_db: Path,
    agent_name: str = "mitaco-lan-reader",
    dry_run: bool = False,
    advance_watermark: bool = True,
) -> dict[str, Any]:
    mita_eng = load_mita_engine()
    start_naive = start_dt.astimezone(VN_TZ).replace(tzinfo=None)
    end_naive = end_dt.astimezone(VN_TZ).replace(tzinfo=None)

    with mita_eng.connect() as conn:
        raw_rows = [
            dict(r)
            for r in conn.execute(
                text(build_mita_select_sql()),
                {"start_dt": start_naive, "end_dt": end_naive},
            ).mappings()
        ]

    records = transform_rows(raw_rows)
    if dry_run:
        return {"sourceCount": len(records), "insertedCount": 0, "dryRun": True}

    pg_eng = create_engine(pg_url, future=True)
    inserted = 0
    max_dt: datetime.datetime | None = max((r["punchDate"] for r in records), default=None)

    insert_sql = text(
        """
        INSERT INTO hr."corePunch" (
            "punchHash", "sourceRowId", "deviceEmployeeCode",
            "punchDate", "deviceName", "deviceNumber", "punchType", "punchSource"
        )
        VALUES (
            :punchHash, :sourceRowId, :deviceEmployeeCode,
            :punchDate, :deviceName, :deviceNumber, :punchType, :punchSource
        )
        ON CONFLICT ("punchHash") DO NOTHING
        """
    )
    heartbeat_sql = text(
        """
        INSERT INTO hr."coreAgentHeartbeat" ("agentName", "watermarkDate", "pushedCount", "status")
        VALUES (:agentName, :watermarkDate, :pushedCount, :status)
        """
    )

    with pg_eng.begin() as conn:
        if records:
            res = conn.execute(insert_sql, records)
            inserted = max(int(res.rowcount or 0), 0)
        conn.execute(
            heartbeat_sql,
            {
                "agentName": agent_name,
                "watermarkDate": max_dt,
                "pushedCount": inserted,
                "status": "OK",
            },
        )

    # Advance watermark strictly AFTER durable PG commit
    if advance_watermark and max_dt is not None:
        WatermarkStore(state_db).set(agent_name, max_dt)

    return {"sourceCount": len(records), "insertedCount": inserted, "maxPunchDate": max_dt.isoformat() if max_dt else None}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="1-way MITACOSQL -> PostgreSQL 18 punch reader")
    parser.add_argument("--pg-url", default=os.environ.get("DATABASE_URL", "postgresql+psycopg2://127.0.0.1:5436/pmk_hr_local"))
    parser.add_argument("--state-db", default=str(Path(__file__).resolve().parent / ".state.db"))
    parser.add_argument("--start", help="Optional backfill start date YYYY-MM-DD (inclusive)")
    parser.add_argument("--end", help="Optional backfill end date YYYY-MM-DD (inclusive)")
    parser.add_argument("--replay-hours", type=int, default=72, help="Rolling replay window (default 72h)")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    state_path = Path(args.state_db)
    store = WatermarkStore(state_path)
    now_vn = datetime.datetime.now(VN_TZ)

    if bool(args.start) != bool(args.end):
        print("Provide both --start and --end, or omit both for incremental mode.")
        return 2

    if args.start and args.end:
        start_dt = datetime.datetime.fromisoformat(args.start).replace(tzinfo=VN_TZ)
        end_dt = (datetime.datetime.fromisoformat(args.end) + datetime.timedelta(days=1)).replace(tzinfo=VN_TZ)
        advance_wm = False
    else:
        wm = store.get("mitaco-lan-reader")
        start_dt = (wm - datetime.timedelta(hours=args.replay_hours)) if wm else (now_vn - datetime.timedelta(hours=args.replay_hours))
        end_dt = now_vn + datetime.timedelta(minutes=5)
        advance_wm = True

    result = sync_punches(
        pg_url=args.pg_url,
        start_dt=start_dt,
        end_dt=end_dt,
        state_db=state_path,
        dry_run=args.dry_run,
        advance_watermark=advance_wm,
    )
    print(f"[mitaco-reader] {start_dt.isoformat()} -> {end_dt.isoformat()} | {result}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
