# PMK Foods — `hrPortal`

Unified HR Portal & Attendance/Payroll monorepo for PMK Foods.

## Structure
- `hr-attendance/` — Live MSSQL attendance, payroll engine (`8caf0ac`), risk views, HR adjustment ledger, `make dq-check`, and architecture specs (`hr-attendance/docs/GCP_HR_PORTAL_ARCHITECTURE.md`).
- `db/migrations/` — Local-first PostgreSQL 18 migrations (single schema `hr`: quoted `camelCase` prefixes `core*`, `pii*`, `vw*`, zero `_`).
- `db/seed/` — Synthetic local development seed data (zero real PII).
- `ingest/mitaco/reader.py` — 1-way read-only `MITACOSQL` → `PostgreSQL 18` punch reader (SHA-256 hash, 72h rolling replay, SQLite watermark, heartbeat).
- `payroll/engine.py` — Pure `Decimal` `ROUND_HALF_UP` parity port of PMK's live T-SQL engine (`8caf0ac`).
- `tests/` — Root `hrPortal` schema, naming, RBAC, reader, and golden payroll parity tests.
- `compose.yaml` & `.env.example` — Local PostgreSQL 18 setup matching Cloud SQL PG18.

## Quick Commands
```bash
# Legacy MSSQL attendance checks
make -C hr-attendance check
make -C hr-attendance dq-check

# Week 1 hrPortal schema & RBAC contract tests
hr-attendance/.venv/bin/python -m unittest discover -s tests -v

# Start local PostgreSQL 18 (native Homebrew saves RAM on 8 GB Macs)
brew services start postgresql@18
```
