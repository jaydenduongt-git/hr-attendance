# PMK Foods — `hrPortal`

Unified HR Portal & Attendance/Payroll monorepo for PMK Foods.

## Structure
- `hr-attendance/` — Live MSSQL attendance, payroll engine (`8caf0ac`), risk views, HR adjustment ledger, `make dq-check`, and architecture specs (`hr-attendance/docs/GCP_HR_PORTAL_ARCHITECTURE.md`).
- *(Upcoming)* `db/`, `ingest/`, `app/` — Local-first PostgreSQL (`hr` schema: `"core*"`, `"pii*"`, `"vw*"`) + FastAPI/HTMX portal (zero GCP spend until parity passes).

## Quick Checks
```bash
make -C hr-attendance check
make -C hr-attendance dq-check
```
