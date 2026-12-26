# PMK Foods `hrPortal` — Week 3 Handoff & Next Steps

> **Date:** `2026-12-26` · **Repo:** `jaydenduongt-git/hrPortal` (`main` @ `bea4cf4`, CI `51895706410` `success`)  
> **GCP Spend:** **`$0`** (local-first until Week 4 parity, RBAC/PII, restore drill, and Vietnam PDPL sign-off pass)

---

## 1. Local Environment & Live Database State

| Item | Verified Value |
|---|---|
| **PostgreSQL** | Native Homebrew `postgresql@18` (`18.6`) on **`127.0.0.1:5436`** *(moved from `5432` to avoid `cloud-sql-proxy`)* |
| **Database / Schema** | `pmk_hr_local` · single schema **`hr`** (quoted `camelCase`: `core*`, `pii*`, `vw*`, zero `_`, `...Date` timestamps) |
| **Portal DB Login** | **`hr_portal_ro`** (inherits `hr_app`, `default_transaction_read_only = on`, reads `hr."vw*"` ONLY, denied all `13` base tables) |
| **Objects in `hr`** | `13` base tables + **`11` read-only views** + covering index **`idxCorePunchDeviceDate`** |
| **Python Runtime** | `hr-attendance/.venv` (`Python 3.13.18`) · layered manifests in `requirements/` |
| **DBeaver** | Connected (`PostgreSQL 18.6`, `69 ms`, port `5436`, blank password locally, `ssl=off`) |

### Real Non-PII Data Parity (`2026-12-01` .. `2026-12-25`, excluding `DEMO001–003`)

| Metric | `MITACOSQL` | Local `pmk_hr_local` |
|---|---:|---:|
| Employees (`coreEmployee`) | `83` | **`83`** *(+ `3` isolated `DEMO001–003`)* |
| Raw `MITA` punches (`corePunch`) | `3,846` | **`3,846`** *(unchanged, + `2` demo)* |
| Payroll rows (`corePayrollFinal`) | `1,488` | **`1,488`** *(+ `1` demo)* |
| Distinct employees in Dec payroll | `55` | **`55`** |
| `Σ totalWorkingMinutesAdj` | `604,170` | **`604,170`** |
| `Σ dayMinutesAdj` | `388,723` | **`388,723`** |
| `Σ nightMinutesAdj` | `100,790` | **`100,790`** |
| `Σ totalOtMinutesAdj` | `114,661` | **`114,661`** |
| `Σ totalManDay` | `1,019.98` | **`1,019.98`** |
| `vwFraudSignals` query time (`EXPLAIN ANALYZE`) | MSSQL timed out `>10s` | **`15.9 ms`** *(630× faster)* |

*(Zero real employee names, dumps, or credentials are committed to Git.)*

---

## 2. Commits Shipped This Session (`f3c4b76` → `bea4cf4`)

| Commit | CI Run | Summary |
|---|---|---|
| `f3c4b76` | `51889505986` (`success`) | Moved local PG18 port `5432` → `5436`; verified DBeaver `Connected (69 ms)` |
| `72616f1` | `51891560101` (`success`) | Layered `requirements/`, vendored `htmx.min.js 2.0.4`, `002_portal_views.sql` + `hr_portal_ro`, FastAPI/Jinja2/HTMX portal scaffold |
| `8a5fbca` | `51892790331` (`success`) | `ingest/mitaco/syncEmployeePayroll.py` non-PII allowlist sync with in-transaction parity rollback |
| `74e2813` | `51893489821` (`success`) | Server-side pagination (`1–100 / 1,488`), risk flag filters + clickable chips, default-hidden `DEMO001–003` toggle |
| `1e10843` | `51894218219` (`success`) | `003_analytics_and_fraud_views.sql` (`idxCorePunchDeviceDate`, `vwBranchSummary`, `vwEmployeeSummary`, `vwFraudSignals`, `vwFraud30d`), Branch Dashboard on `/`, `/summary`, `/fraud` (`FOUNDER`/`HR` only), `/rules` |
| `7536fcf` | `51894559785` (`success`) | Native multi-select dropdowns on all filters + `Từ ngày / Đến ngày` + multi-month + multi-year |
| `7634827` | `51894904212` (`success`) | External `filters.js` live summary labels, removable `Đang lọc:` chips, instant auto-refresh |
| `d82f086` | `51895352243` (`success`) | Removed visible `Áp dụng` / `Xóa lọc` buttons; `.sr-only` Enter submit, `<noscript>` fallback, deferred dropdown-close reload |
| `bea4cf4` | `51895706410` (`success`) | Accent-insensitive HTMX `<ul role="listbox">` autocomplete (`fold_vi`) across all 6 search boxes (`EMPLOYEE` returns `403`) |

---

## 3. Quick Commands for Next Session

```bash
cd /Users/thinhduong/dev/ai-projects/portfolios/pmk-foods/domains/hrPortal

# 1. Start local PostgreSQL 18 (if stopped)
brew services start postgresql@18

# 2. Refresh real non-PII Dec 2026 data from MITACOSQL (idempotent, office LAN)
hr-attendance/.venv/bin/python ingest/mitaco/syncEmployeePayroll.py --start 2026-12-01 --end 2027-01-01

# 3. Run the HR Portal locally (loopback only)
hr-attendance/.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8080 --reload

# 4. Run all tests (root 33/33 incl. live RBAC/parity + legacy 34/34)
hr-attendance/.venv/bin/python -m unittest discover -s tests -v
make -C hr-attendance check
```

### Portal Routes Currently Live (`13` routes, `hr."vw*"` only)
- `/` (`cockpit.html`) — Global KPIs + Branch Dashboard + Fraud chips (`FOUNDER`/`HR`) + Risk chips + Periods + Heartbeat
- `/summary` — Per-employee rollup (`FOUNDER`/`HR`/`OPS_PAYROLL`)
- `/workhours` & `/partials/workhours` — Daily attendance + HTMX filters/pagination (all roles)
- `/risk` & `/partials/risk` — Exception queue + flag chips (`FOUNDER`/`HR`/`OPS_PAYROLL`)
- `/fraud` & `/partials/fraud` — Fraud review signals + 30d patterns (`FOUNDER`/`HR` **only**; `OPS_PAYROLL`/`EMPLOYEE` → `403`)
- `/rule-trace` — Pairing summary *(step-by-step Rule Trace pending Week 4)*
- `/adjustments` — Typed empty inbox *(Phase 2 write ledger pending)*
- `/directory` — Non-PII employee directory (`FOUNDER`/`HR`/`OPS_PAYROLL`)
- `/partials/employee-options` — Accent-insensitive listbox autocomplete (`FOUNDER`/`HR`/`OPS_PAYROLL`)
- `/rules` — Vietnamese business rules glossary (all roles)
- `/healthz` — Public liveness probe

---

## 4. Next Steps Checklist (Pick Up Here Next Time)

### Priority 1 — Week 4 Local Readiness Gates (`$0` GCP spend)
- [ ] **12-week `btree_gist` scheduler UI & generator** (`hr."coreSchedVersion"`, `hr."coreShiftAssignment"`, `≥12h` rest constraint, rotation expansion).
- [ ] **Full T-SQL → PG payroll parity run** on Dec 1–25 (`604,170m` / `1,019.98` công) and Nov `LOCKED` (`1,800` rows) directly from `hr."corePunch"` using `payroll/engine.py`.
- [ ] **Step-by-step Rule Trace & missing fraud signals** (`LUNCH_BRIDGE`, `ZERO_PAY_TRAP`, `OUT_CAP_PRESSURE`, `EARLY_SPIKE`, `MANUAL_OVERRIDE`) once `payroll/engine.py` persists outputs + trace rows locally.
- [ ] **Empty-PG restore drill** (`pg_dump` → fresh DB → verify counts & RBAC).
- [ ] **Add root `hrPortal/tests/` to `.github/workflows/ci.yml`** alongside `hr-attendance/`.

### Priority 2 — Phase 1b / Discrepancy Report
- [ ] Add a local-only read-only importer for `hr_discrepancy_report_*.xlsx` (`SQL (h)`, `HR (h)`, `Δ`, `HR Chỉnh Tay`) so discrepancy triage lives inside the portal without committing Excel files to Git.

### Priority 3 — Phase 2 (Writes & Approvals) & Week 5 (GCP Cutover)
- [ ] Adjustment ledger (`ADD`, `SUPPRESS`, maker-checker SoD, dual approval, append-only `coreRiskDisposition`).
- [ ] Replace `DevAuth` with live Google **IAP JWT** verification (`IapAuth`).
- [ ] Complete **Vietnam PDPL Law 91/2025/QH15 Art. 20** sign-off before provisioning Cloud SQL / Cloud Run in `asia-southeast1`.
- [ ] Pending HR/data items in live `MITACOSQL`: Dec `23–25` `Reviewed` approvals, `PMK00157` `12/23`, `PMK00155` `12/18`, `PMK00087` `12/21` row `3166`, unused views audit.
