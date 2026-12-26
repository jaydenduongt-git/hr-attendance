"""Shared helpers for the PMK HR Attendance pipeline."""
from __future__ import annotations

import getpass
import json
import logging
import math
import os
from pathlib import Path
import re
import unicodedata
from urllib.parse import quote_plus

from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

log = logging.getLogger("hr_attendance")

SCHEMA_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def load_env(anchor_file: str | Path) -> None:
    """Load msSQL.env next to the script or repo root, then fallback .env."""
    anchor = Path(anchor_file).resolve()
    for candidate in (anchor.parent / "msSQL.env", anchor.parents[1] / "msSQL.env"):
        if candidate.is_file():
            load_dotenv(dotenv_path=candidate)
            break
    load_dotenv()


def clean(value: object) -> str:
    """Trim and normalize text to NFC, preserving dots/punctuation; 1234.0 -> '1234'."""
    if value is None:
        return ""
    if isinstance(value, float):
        if math.isnan(value):
            return ""
        if value.is_integer():
            value = int(value)
    text_val = unicodedata.normalize("NFC", str(value)).replace("Ð", "Đ").replace("ð", "đ")
    return " ".join(text_val.split())


def sanitize_spreadsheet_cell(value: object) -> object:
    """Neutralize OWASP CSV/Excel formula injection on untrusted string cells."""
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")):
        return f"'{value}"
    return value


def remove_accents(value: str) -> str:
    """Strip Vietnamese diacritics and normalize Đ/đ -> D/d (for shift codes only)."""
    if not value:
        return ""
    s = re.sub(r"[ĐÐ]", "D", value)
    s = re.sub(r"[đð]", "d", s)
    s = unicodedata.normalize("NFD", s)
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    return unicodedata.normalize("NFC", s)


def make_lookup_key(name: str) -> str:
    """Build a comparison key preserving Vietnamese tone marks while normalizing dots/spaces."""
    if not name:
        return ""
    s = re.sub(r"[.,_]", " ", unicodedata.normalize("NFC", name))
    return " ".join(s.split()).upper()


def current_user() -> str:
    """Return human-readable operator name for RunLog auditing."""
    user = getpass.getuser()
    known = {"thinhduong": "Thịnh Duong", "jaydenduong": "Jayden Duong", "sa": "System Admin"}
    if user.lower() in known:
        return known[user.lower()]
    try:
        import pwd

        full = pwd.getpwnam(user).pw_gecos.split(",")[0].strip()
        return full.title() if full else user.title()
    except Exception:
        return user.title()


def pg_url() -> str | None:
    """Build PostgreSQL SQLAlchemy URL from DB_CONFIG_JSON or PG_* env vars."""
    raw = os.getenv("DB_CONFIG_JSON")
    cfg = (
        json.loads(raw)
        if raw
        else {
            "host": os.getenv("PG_HOST"),
            "port": os.getenv("PG_PORT", "5432"),
            "database": os.getenv("PG_DATABASE"),
            "user": os.getenv("PG_USER"),
            "password": os.getenv("PG_PASSWORD"),
        }
    )
    if not (cfg.get("host") and cfg.get("database") and cfg.get("user") and cfg.get("password")):
        return None
    return (
        f"postgresql+psycopg2://{cfg['user']}:{quote_plus(str(cfg['password']))}"
        f"@{cfg['host']}:{cfg['port']}/{cfg['database']}"
    )


def create_mssql_engine(*, login_timeout: int | None = None, pool_recycle: int = 300):
    """Create a validated SQLAlchemy pymssql engine from MSSQL_* environment variables."""
    required = ("MSSQL_SERVER", "MSSQL_DB", "MSSQL_USER", "MSSQL_PASSWORD")
    missing = [var for var in required if not os.getenv(var)]
    if missing:
        raise RuntimeError(f"Missing SQL Server env vars: {', '.join(missing)}")

    query: dict[str, str] = {"charset": "utf8"}
    if login_timeout is not None:
        query["login_timeout"] = str(login_timeout)

    url = URL.create(
        drivername="mssql+pymssql",
        username=os.environ["MSSQL_USER"],
        password=os.environ["MSSQL_PASSWORD"],
        host=os.environ["MSSQL_SERVER"],
        port=int(os.getenv("MSSQL_PORT", "1433")),
        database=os.environ["MSSQL_DB"],
        query=query,
    )
    return create_engine(url, pool_pre_ping=True, pool_recycle=pool_recycle)


class RunLog:
    """PostgreSQL masterRun / masterRunDetail lifecycle tracker."""

    def __init__(self, url: str | None, schema: str, run_id: int | None, *, target_table: str, script_name: str):
        if not SCHEMA_RE.fullmatch(schema):
            raise ValueError(f"Invalid schema name: {schema!r}")
        self.engine = create_engine(url) if url else None
        self.q = f'"{schema}"'
        self.run_id = run_id
        self.own = run_id is None
        self.target_table = target_table
        self.script_name = script_name

    def _x(self, sql: str, **params):
        if not self.engine:
            return None
        try:
            with self.engine.begin() as conn:
                res = conn.execute(text(sql), params)
                return res.scalar() if res.returns_rows else None
        except Exception as exc:
            log.warning("Postgres logging failed (continuing): %s", str(exc)[:200])
            return None

    def start(self, user: str) -> None:
        if self.own:
            self.run_id = self._x(
                f'INSERT INTO {self.q}."masterRun" ("pipelineName","startExtractTime","status","executedBy") '  # noqa: S608
                "VALUES (:n, CURRENT_TIMESTAMP, 'RUNNING', :u) RETURNING \"runId\"",
                n=self.script_name,
                u=user,
            )
        if self.run_id:
            exists = self._x(
                f'SELECT COUNT(1) FROM {self.q}."masterRunDetail" '  # noqa: S608
                'WHERE "runId"=:r AND "targetTableName"=:t AND "scriptName"=:s',
                r=self.run_id,
                t=self.target_table,
                s=self.script_name,
            )
            if not exists:
                self._x(
                    f'INSERT INTO {self.q}."masterRunDetail" '  # noqa: S608
                    '("runId","targetTableName","scriptName","recordsInserted","recordsUpdated","recordsDeleted") '
                    "VALUES (:r, :t, :s, 0, 0, 0)",
                    r=self.run_id,
                    t=self.target_table,
                    s=self.script_name,
                )

    def finish(self, totals: dict[str, int], error: str | None) -> None:
        if not self.run_id:
            return
        ins = totals.get("INSERT", totals.get("inserted", 0))
        upd = totals.get("UPDATE", totals.get("updated", 0))
        dlt = totals.get("DELETE", totals.get("deleted", 0))
        self._x(
            f'UPDATE {self.q}."masterRunDetail" '  # noqa: S608
            'SET "recordsInserted"=:i, "recordsUpdated"=:u, "recordsDeleted"=:d '
            'WHERE "runId"=:r AND "targetTableName"=:t AND "scriptName"=:s',
            i=ins,
            u=upd,
            d=dlt,
            r=self.run_id,
            t=self.target_table,
            s=self.script_name,
        )
        if self.own:
            self._x(
                f'UPDATE {self.q}."masterRun" SET "status"=:st, "endExtractTime"=CURRENT_TIMESTAMP, '  # noqa: S608
                '"recordsIngested"=:n, "errorMessage"=:e WHERE "runId"=:r',
                st="FAILED" if error else "SUCCESS",
                n=ins + upd,
                e=(error or "")[-1000:] or None,
                r=self.run_id,
            )
