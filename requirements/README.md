# `hrPortal` Dependency Layout

Dependencies are layered by runtime boundary so Cloud Run images, the LAN ingest agent, and local dev never carry unneeded packages.

| File | Purpose | Deployed Where |
|---|---|---|
| `base.txt` | Shared PostgreSQL + Pydantic runtime (`SQLAlchemy`, `psycopg2-binary`, `pydantic`, `python-dotenv`) | All services |
| `ingest.txt` | `base.txt` + `pymssql` for read-only `MITACOSQL` polling | On-prem LAN agent only |
| `portal.txt` | `base.txt` + `fastapi`, `uvicorn`, `jinja2`, `pydantic-settings` | Cloud Run HR Portal |
| `dev.txt` | `portal.txt` + `httpx` (FastAPI `TestClient`) | Local dev & CI |

Legacy MSSQL pipeline dependencies remain isolated in `hr-attendance/requirements.txt`.

## Install Command (Local Dev)
```bash
hr-attendance/.venv/bin/pip install -r requirements/dev.txt
```
