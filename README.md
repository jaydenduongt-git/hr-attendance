# PMK Foods — `hrPortal`

Unified HR Portal & Attendance/Payroll monorepo for PMK Foods.

## Structure
- `hr-attendance/` — Live MSSQL attendance, payroll engine (`8caf0ac`), risk views, HR adjustment ledger, `make dq-check`, and architecture specs (`hr-attendance/docs/GCP_HR_PORTAL_ARCHITECTURE.md`).
- `db/migrations/` — Local-first PostgreSQL 18 migrations (single schema `hr`: quoted `camelCase` prefixes `core*`, `pii*`, `vw*`, zero `_`).
- `db/seed/` — Synthetic local development seed data (zero real PII).
- `ingest/mitaco/reader.py` — 1-way read-only `MITACOSQL` → `PostgreSQL 18` punch reader (SHA-256 hash, 72h rolling replay, SQLite watermark, heartbeat).
- `ingest/mitaco/syncEmployeePayroll.py` — 1-way read-only non-PII `NHANVIEN` + `tbl_AttendancePayrollFinal` sync with atomic parity rollback.
- `payroll/engine.py` — Pure `Decimal` `ROUND_HALF_UP` parity port of PMK's live T-SQL engine (`8caf0ac`).
- `requirements/` — Layered dependency manifests (`base.txt`, `ingest.txt`, `portal.txt`, `dev.txt`) so Cloud Run, the LAN agent, and local dev stay lean.
- `app/` — Read-only Vietnamese-first HR Portal (`FastAPI + Jinja2 + HTMX` vendored locally, multi-select/date-range filters, accent-insensitive autocomplete, indexed PG18 fraud protection, `hr."vw*"` only).
- `docs/WEEK3_HANDOFF.md` — Current verified state, parity table, shipped commits, and Week 4 next-steps checklist.
- `tests/` — Root `hrPortal` schema, naming, RBAC, reader, sync, portal security, and golden payroll parity tests.
- `compose.yaml` & `.env.example` — Local PostgreSQL 18 setup matching Cloud SQL PG18.

## Quick Commands
```bash
# Install layered local dev dependencies (portal + tests)
hr-attendance/.venv/bin/pip install -r requirements/dev.txt

# Apply Week 3 read-only portal views & hr_portal_ro login role (idempotent)
psql -v ON_ERROR_STOP=1 -h 127.0.0.1 -p 5436 -d pmk_hr_local -f db/migrations/002_portal_views.sql

# Run Week 3 read-only HR Portal locally (loopback only)
hr-attendance/.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8080 --reload

# Legacy MSSQL attendance checks
make -C hr-attendance check
make -C hr-attendance dq-check

# All hrPortal root tests (schema, reader, parity, portal security, live PG RBAC)
hr-attendance/.venv/bin/python -m unittest discover -s tests -v

# Start local PostgreSQL 18 (native Homebrew saves RAM on 8 GB Macs)
brew services start postgresql@18
```
