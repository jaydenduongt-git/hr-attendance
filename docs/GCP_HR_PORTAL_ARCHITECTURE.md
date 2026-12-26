# PMK Foods — Google Cloud HR Portal Architecture, Feature Roadmap & Cutover Specification

> **Status:** Draft Spec (3-Model Consensus: Gemini, Claude Code, Codex) · **Date:** `2026-12-26`  
> **Baseline Engine:** `hr-attendance` `main` @ `8caf0ac` (live T-SQL rules, risk views, adjustment ledger, `make dq-check`)  
> **Architectural Decision:** **Google Cloud (`Cloud Run + Cloud SQL PostgreSQL`)** with a **Thin Custom Vietnamese-first Portal (`FastAPI + Jinja2 + HTMX + Tailwind`)**. `MITACOSQL` (`192.168.1.250`) becomes strictly a **1-way raw punch source**. Horilla HRMS is **deferred** (no fork; revisit only if non-payroll HR suites justify `+\$80–100/mo` + dedicated Django ops).

---

## 1. Executive Architecture Diagram

```text
┌─────────────────────────── OFFICE LAN (192.168.1.250) ───────────────────────────┐
│  MITACOSQL (dbo.CheckInOut — read-only login, zero writes ever!)                 │
│     └─► Lightweight LAN Push Agent (Python, 60s poll + 72h rolling replay)       │
│          • Encrypted local SQLite outbox (7-day outage buffer)                   │
│          • Canonical SHA-256 hash + NTP clock-drift check (>120s flag)           │
│          • Outbound HTTPS 443 only via Workload Identity Federation (OIDC)       │
└───────────────────────────────────────┬──────────────────────────────────────────┘
                                        │ (no VPN needed for users; SQL 1433 stays LAN)
                                        ▼
┌──────────────────────────── GOOGLE CLOUD (asia-southeast1) ──────────────────────┐
│  Cloud Run: Ingest API (min=0, max=3, invoker-only SA)                           │
│     └─► hr."corePunch" (UNIQUE "punchHash", ON CONFLICT DO NOTHING)              │
│                                                                                  │
│  Cloud SQL: PostgreSQL 16+ (ONE schema: hr; 3 prefixes in quoted camelCase)      │
│     ├─ hr."core*"  Everyday HR work (punches, org, schedules, requests, payroll) │
│     ├─ hr."pii*"   Private sensitive data (ID, bank, DOB, phone, salary)         │
│     └─ hr."vw*"    Read-only report/portal/BI views (safe, PII-excluded)         │
│                                                                                  │
│  Cloud Scheduler + Cloud Run Jobs (scale to zero; NO Redis / Celery!)            │
│     ├─ Payroll refresh (PRELIM / FINAL) + Rule Trace generation                  │
│     ├─ Daily DQ Scorecard (port of make dq-check) + Founder digest alert         │
│     └─ Agent heartbeat monitor (page after 3 missed 60s heartbeats)              │
│                                                                                  │
│  Google SSO / IAP (or Cloudflare Access) ──► Cloud Run: HR Portal                │
│     (FastAPI + Jinja2 + HTMX + Tailwind PWA, VI/EN, mobile-first 375px)          │
│                                                                                  │
│  Cloud Storage (private, CMEK/encrypted) ──► SHA-256 named evidence/photos       │
│  Secret Manager ──► DB credentials, OIDC config, notification keys               │
└──────────────────────────────────────────────────────────────────────────────────┘
```

---

## 2. Complete Feature Catalog (Broken Into Phases)

> **Stop-Overbuilding Rule:** Every phase ships measurable value, passes its exit gate, and avoids microservices, Kubernetes, native mobile apps, Redis/Celery bloat, and duplicate payroll engines.

### Phase 0 — Foundation, Data Path & Legal Gate *(Weeks 1–2)*
- **1-way LAN `MITACOSQL → Cloud Run Ingest` agent** (`hr."corePunch"` + `hr."coreAgentHeartbeat"`).
- **Single PostgreSQL schema `hr` with 3 quoted `camelCase` prefixes** (**Core · Private · Views**: `core*`, `pii*`, `vw*`) + default-deny (`REVOKE ALL ON SCHEMA hr FROM PUBLIC;`) + per-object RBAC grants (`ingest_rw`, `portal_ro`, `portal_rw`, `payroll_job`) verified by automated CI prefix/privilege tests.
- **T-SQL → PostgreSQL payroll parity port** of `8caf0ac` (`BR-00..BR-03`, Option C `900s` debounce, `≤ 60m` `late=0` OUT cap, `BR-01` `-60m`, `BR-01.3` lunch bridge, `%TX%` `≥ 4` raw `600m` floor, `PMK00018`/`62` config-driven `600m`).
- **Vietnam PDPL compliance gate** (Law No. 91/2025/QH15 Art. 20 — legal sign-off on cross-border transfer to `asia-southeast1` or exemption documentation within 60 days; **never export biometric templates**).
- **Automated backups, restore drill, and `50/80/90/100%` billing alerts.**

### Phase 1 — Read-Only Portal & Daily Workhour Reporting *(Weeks 3–4)*
- **Portal Shell:** Google SSO, default-deny RBAC (`hr."corePortalUser"`), `VI / EN` toggle (Vietnamese default), mobile-first `375px` PWA.
- **Daily Workhour Reporting:**
  - Live `PRELIM` vs `FINAL` vs `Payable` views per employee, branch (`CN1–CN4`), and shift.
  - Day / Night (`22:00–06:00`) / OT (`> 480m`) breakdowns with **`Rule Trace` drill-down** (“why was I marked late / deducted 60m?”).
  - **Missing punch & exception board** (`BR-00.1`, `BR-00.2`, `BR-03.1`, approval lag `> 2` days).
  - **Controlled Excel exports** (`Summary`, `Detail`, `Tổng Công`, `Rule Trace`, `Discrepancy Report`).
- **Fraud / Integrity Risk Dashboard:** `hr."vwAttendanceIntegrityRisk"` + `hr."vwAttendanceIntegrityRisk30d"` (`P1_ESCALATE`, `P2_PATTERN`, `P3_ISOLATED`).
- **Founder Mobile Cockpit:** period status, attendance %, OT exposure, 30-day risk summary, and automated daily digest email/Google Chat alert.
- **Daily DQ Scorecard UI:** live port of `make dq-check` (`LOCKED` checksums, `MITA == Effective`, `Final == Payable`, invariants).

### Phase 2 — Employee Time Requests, Approvals & HR Adjustments *(Weeks 5–7)*
- **Unified Request & Adjustment Inbox** (target `≤ 30–60s` per decision):
  - **Missing punch / machine fault** (`ADD` virtual punch with photo/CCTV evidence — `punchSource = 'HR_VIRTUAL'`, never inflates MITA raw counts).
  - **Suppress bad machine read** (`SUPPRESS` by SHA-256 hash, dual approval mandatory).
  - **Early / late OT pre-approval** (only approved requests set `allowCheckInEarly` / `allowCheckOutLate` — prevents casual `BR-01.3` misuse).
  - **Extra shift (`Ca Phát Sinh`)** request & approval (single `origin` key eliminates manual vs `PHAT_SINH_AUTO_*` duplication).
  - **Retroactive corrections (`RETRO_*`)** for `LOCKED` months posted into the next `OPEN` month.
- **Controls:** server-derived actor identity from SSO session (never form inputs), maker-checker SoD (`approver ≠ requester ≠ beneficiary`), automatic **dual approval** (`SUPPRESS`, `RETRO_*`, `|Δ| > 120m`, `FRAUD_CLAWBACK`), idempotency keys, compensating reversals (zero deletes), and risk-disposition workflow.
- **Period Close Screen:** Ops `VERIFY` (checks DQ gate + `HIGH` risk dispositions), Founder `LOCK` (immutable snapshot + SHA-256 checksum), authorized `REOPEN` with mandatory reason.

### Phase 3 — 12-Week Advance Rule-Based Work Schedule *(Weeks 8–11)*
- **Rolling 12-Week (`84-day`) Planning Horizon** per branch (`CN1–CN4`), role, and employee:
  - **Shift Templates & Rotation Patterns:** define reusable shifts (`startLocal`, `durationMin`, `expectedPunches`, break rules) and multi-week rotation patterns (`rotationSlot`) that auto-expand into 84 days.
  - **Holiday & Tết Calendar Overrides:** precedence order `holidayCalendar > branch exception > rotation pattern`.
  - **Automated Constraint Validation** *(hard-block before publish!)*:
    - No overlapping shifts & `≥ 12h` inter-shift rest (enforced by PostgreSQL `EXCLUDE USING gist`).
    - Max `2` shifts per local day (`split shift = 2`), `≥ 24h` continuous weekly rest.
    - Branch minimum staffing per role/dayType (`branchStaffingRule`).
    - Employee eligibility & certificate validity (`employeeCert`: driver license class, food hygiene, forklift expiry).
    - Vietnam Labor Code checks *(confirm with legal counsel)*: OT `≤ 40h/mo`, `≤ 200h/yr` (`300h` notice flag), normal + OT `≤ 12h/day`, Art. 137 protected-worker night/OT block, commercial driver limits (`≤ 10h/day`, `≤ 4h` continuous, `≤ 48h/week`).
  - **Live Payroll Preview at Publish/Swap:** calls the real PostgreSQL payroll engine to show exact `BR-01` (`-60m`), `BR-01.3`, and `%TX%` impact before confirming!
  - **Version Lifecycle:** `DRAFT → PUBLISHED → LOCKED` (with `supersedesId` rollback & diff viewer).
- **Employee Schedule Requests:**
  - **Reciprocal 2-party shift swap** (atomic lock on both employee-days, both partner consent + manager approval, blocks double-swaps & circular chains).
  - **Open-shift pickup** (row-locked claim, eligibility-filtered).
  - **Cross-branch transfer (`CN1–CN4`)** (travel-time validation, cost-center routing, dual branch-manager sign-off).
  - **Leave management** (annual balance, Art. 115 paid leave, sick leave routed to social insurance, half-day conflict warning).
  - **Emergency same-day coverage** (auto-expire deadline if unapproved) & **no-show backfill escalation**.
- **Notifications:** Vietnamese mobile push/email/Zalo/Google Chat alerts on publish, swap requests, approvals, and expiring certs.

### Phase 4 — Full HR Management, Payroll & Analytics *(Weeks 12+)*
- **Core HR Management:**
  - Employee directory (PII-isolated: general users never see salary, national ID, or phone).
  - Digital onboarding / offboarding checklists (auto-revoke portal access & MITA badge mapping on termination!).
  - Document vault & contract expiry alerts (`30/60/90` days) + cert/license renewal tracker.
  - Asset assignment tracking (uniforms, handheld scanners, keys, vehicles).
  - SCD2 shift-rule & policy editor (maker-checker approval before new effective date).
- **End-to-End Payroll & Finance:**
  - Gross-to-net calculator (base salary + allowances + OT `150/200/300%` + night `+30%` / night OT `+20%` + holiday multipliers + `RETRO` adjustments − deductions/clawbacks).
  - PIT (personal income tax) & BHXH/BHYT/BHTN statutory hooks *(legal/accountant sign-off required)*.
  - Digital PDF payslips inside Employee Self-Service (`LOCKED` periods only).
  - Controlled banking export file (dual approval + checksum) & accounting journal summary by branch/cost center.
- **Executive Workforce Analytics:**
  - Absenteeism, turnover, OT cost variance vs budget, branch labor productivity, approver SLA aging, and fraud-risk trend dashboards.
- **Optional Future Hybrid Gate:** revisit unmodified **Horilla HRMS** (or Vietnamese HR SaaS) **only** if recruitment ATS / performance appraisals justify a second system.

---

## 3. 1-Way LAN Ingest Hardening (`MITACOSQL → Cloud Run`)

| Failure Mode | Exact Engineering Control |
|---|---|
| **Watermark lag** | Poll every `60s`; advance watermark **only after** durable HTTP `200` + DB commit; alert if lag `> 5m`. |
| **Late-arriving punches** | Rolling `72h` replay window on every sync cycle + nightly full-period count reconciliation. |
| **Device clock drift** | Enforce NTP on terminals; preserve raw `GioCham` untouched; flag any drift `> 120s`. |
| **LAN / Cloud outage** | Encrypted local SQLite outbox (`≥ 7 days` capacity), exponential backoff with jitter, idempotent replay on reconnect. |
| **Authentication** | Outbound HTTPS `443` only; keyless **Workload Identity Federation** (short-lived OIDC tokens), invoker-only service account. |
| **Duplicate punches** | `SHA-256` over canonical immutable source fields (`deviceCode\|punchDateLocal\|deviceName\|sourceId`); DB `UNIQUE` + `ON CONFLICT DO NOTHING`. |
| **Silent agent death** | Independent `60s` heartbeat to `hr."coreAgentHeartbeat"`; page after **3 missed heartbeats** (`3m`). |

---

## 4. 12-Week Scheduler PostgreSQL Data Model (Key Constraints)

*(Single schema `hr`, 3 quoted `camelCase` prefixes: `core*`, `pii*`, `vw*`; timestamp columns end in `...Date`.)*

- **`hr."coreSchedVersion"`:** `(versionId, branchId, periodStart, status ['DRAFT'|'PUBLISHED'|'LOCKED'], supersedesId, publishedBy, publishedDate)`. Partial unique index `(branchId, periodStart) WHERE status = 'PUBLISHED'`; trigger blocks mutations when `LOCKED`.
- **`hr."coreShiftTemplate"`:** `(templateId, shiftCode, startLocal, durationMin, expectedPunches, breakRuleCode, isNightEligible)`.
- **`hr."coreRotationPattern"` & `hr."coreRotationSlot"`:** `(patternId, dayIdx 0..83, templateId)` expanding into 12 weeks (`84` days).
- **`hr."coreShiftAssignment"`:** `(assignmentId, versionId, employeeId, period tstzrange, restBlock tstzrange, origin ['ROTATION'|'SWAP'|'OPEN_PICKUP'|'EXTRA'|'OVERRIDE'], costCenterId)` using `(d + startLocal) AT TIME ZONE 'Asia/Ho_Chi_Minh'`.
  - **Single DB constraint covering both no-overlap AND `≥ 12h` rest** (`btree_gist` extension):
    ```sql
    EXCLUDE USING gist (
        "versionId" WITH =,
        "employeeId" WITH =,
        "restBlock" WITH &&   -- populated via trigger as [lower(period), upper(period) + 12h)
    )
    ```
    *(Populated via trigger because `timestamptz + interval` is `STABLE`, not `IMMUTABLE`.)*
- **Set-based publish-time validator** (run before `DRAFT → PUBLISHED`):
  - `≤ 2` shifts per local day (`split shift = 2`).
  - `≥ 24h` continuous weekly rest (via `LEAD` gap check).
  - `hr."coreBranchStaffingRule"` `(dayType, templateId, roleCode, minHeadcount)`.
  - `hr."coreEmployeeCert"` `(employeeId, certCode, validFrom, validTo)` covers every shift date.
- **`hr."coreHolidayCalendar"`:** `(holidayDate, branchId NULL=all, action, multiplier)` — precedence: **`holiday > branch exception > rotation`**.

---

## 5. T-SQL → PostgreSQL Parity Gotchas (`8caf0ac` Port)

| Area | T-SQL Behavior | PostgreSQL Trap & Exact Fix |
|---|---|---|
| **Vietnamese collation & `đ/Đ`** | `CI_AI` ignores case & accents | Use ICU nondeterministic collation or `unaccent(lower(...))`; test `đ/Đ` explicitly. |
| **Pattern matching** | `LIKE '%TX%'` is case-insensitive | PG `LIKE` is case-sensitive — use **`ILIKE`** (or normalize uppercase). |
| **`DATEDIFF(MINUTE)`** | Counts minute boundaries crossed (`10:00:59→10:01:00 = 1`) | Match with `date_trunc('minute', ...)` diffs — **not** raw epoch division. |
| **Rounding (`ROUND`)** | `DECIMAL` rounds half away from zero | PG `float8` and Python `Decimal` default to banker's rounding — cast to `numeric` / `ROUND_HALF_UP`. |
| **Timestamp precision** | `DATETIME` steps ~`3ms`; `DATETIME2` `100ns` | PG stores `µs`; truncate consistently before `900s` debounce comparisons; store `Asia/Ho_Chi_Minh` local `attendanceDate`. |
| **Debounce tie-breaks** | `ORDER BY GioCham` | Match exact `<` vs `<=` (`> 900`) and deterministic tie-breaker `ORDER BY punchDate, punchId`. |
| **Golden parity suite** | Live `8caf0ac` outputs | Build automated pytest parity tests directly from real Dec 1–20 outputs (`550,199m`) and Nov `LOCKED` (`1,800` rows), including midnight, Tết, `BR-01`, `BR-01.3`, and `%TX%` `3/4`-punch edges. |

---

## 6. Security, Privacy & Vietnam PDPL Checklist

- **Identity & SSO:** validate IAP / Cloudflare Access JWT on every request; auto-revoke portal access when `NHANVIEN` / `hr."coreEmployee"` turns inactive. *(Note: Cloudflare Access free tier covers `≤ 50` users; PMK has `55+` active — use **Google Cloud IAP** or budget seats/kiosk auth for Phase 2+ employee self-service.)*
- **PII Isolation (Single-Schema Per-Object RBAC):** `hr."pii*"` tables (salary, national ID, bank account, DOB, phone, address) are isolated via `REVOKE ALL ON SCHEMA hr FROM PUBLIC` + `ALTER DEFAULT PRIVILEGES` revokes + explicit per-table/view `GRANT`s verified by a CI privilege test. Allowlisted `hr."vw*"` views omit PII.
- **Audit Logging:** append-only log of sensitive reads, exports, approvals, and period actions (`actor`, `runId`, `action`, `eventDate`, PII redacted).
- **Vietnam PDPL (Law No. 91/2025/QH15 Art. 20):** minimize exported PII, **never export biometric fingerprint/face templates**, encrypt at rest & in transit, and obtain legal sign-off on cross-border transfer impact assessment (`60`-day filing requirement unless exemption applies) **before** production cutover.

---

## 7. Cutover & Rollback Strategy

| Gate | Requirement | Exit Criteria |
|---|---|---|
| **Stage 0 — Backfill & DR Drill** | Historical punches + schedules loaded to Cloud SQL PG | `100%` count match + verified restore drill (`RPO ≤ 5m`, `RTO ≤ 30m`) |
| **Stage 1 — Shadow Run (`≥ 2` cycles)** | Legacy `MITACOSQL`/Sheets stays authoritative; GCP mirrors | **`0`-minute unexplained variance per employee-day** across `2` full payroll cycles (midnight, Tết, `BR-01`, `BR-01.3`, `%TX%`); empty OCR queue; identical hash on rerun |
| **Stage 2 — 1-Branch Pilot** | Feature flag switches 1 branch (`CN1–CN4`) to GCP as **sole writer** | **Zero dual-write**; HR/Finance sign-off; RBAC & PII masking verified |
| **Stage 3 — Branch-by-Branch Rollout** | Switch remaining branches one at a time | Full `dq-check` `PASS` (`STRICT=1`) per cycle |
| **Stage 4 — Freeze Legacy** | Google Sheet set **read-only** (never deleted); OCR retired | 2 clean GCP-only payroll closes |

**Rollback Playbook (Any Material Discrepancy):**
1. Freeze writes on the affected branch in GCP portal.
2. Export delta reconciliation (`GCP vs Legacy`) and preserve all audit logs.
3. Flip branch feature flag back to legacy (`RTO ≤ 30m`).
4. Fix root cause, pass golden parity tests, and re-run shadow check before re-enabling.

---

## 8. FinOps Guardrails (Shared `\$300/mo` GCP Ceiling)

| Component | Sizing / Policy | Est. Monthly *(USD, `asia-southeast1`)* |
|---|---|---:|
| **Cloud Run** (Portal + Ingest + Jobs) | `min = 0`, `max = 3`, scale-to-zero | `\$2–7` |
| **Cloud SQL PostgreSQL** | Reuse existing instance (isolated DB + pooling); resize only if sustained CPU `> 70%` | `\$0` *(shared)* or `\$30–40` *(new `g1-small`)* |
| **Cloud Scheduler + Secret Manager + Logging** | Standard tiers | `\$1–5` |
| **Cloud Storage** (evidence/backups) | Lifecycle rules (`Nearline` after 90d) | `\$1–3` |
| **Redis / Celery** | **Explicitly deferred** (use Cloud Scheduler + Cloud Tasks) | `\$0` |
| **Total Incremental** | **Fits comfortably inside `\$300/mo` shared ceiling** | **`~\$4–15/mo`** *(shared DB)* / **`~\$35–55/mo`** *(dedicated DB)* |

- **Billing Alerts:** configure shared alerts at **`50% / 80% / 90% / 100%`** of `\$300/mo` *(remember: alerts do not hard-cap spend)*.
- **Upgrade Triggers:** scale Cloud SQL or add Memorystore/dedicated queues **only** with measured SLA pressure and confirmed budget headroom.

---

## 9. Local-First → GCP Migration Plan (`\$0` GCP Spend Until Week 5)

### 9.1 Verified Local Environment Facts *(Checked `2026-12-26`)*
| Check | Actual Local State | Plan Impact |
|---|---|---|
| **macOS / CPU / Disk** | `macOS 26.5.1` · `8` cores · `111 Gi` free | Plenty of CPU & disk |
| **RAM** | **`8 GB`** | Keep local dev lean — no Redis/Celery/Horilla containers |
| **Docker** | Engine **`29.9.3`** + Compose **`v5.7.0`** (running) | Ready for `compose.yaml` & `Dockerfile` parity tests |
| **PostgreSQL (native)** | Homebrew **`postgresql@18` (`18.6`)** installed (stopped) | Pin the **same major version** (`16` or `18`) locally and on Cloud SQL before writing migrations |
| **`hr-attendance/.venv`** | **`Python 3.13.18`** (`psycopg2-binary 2.9.13`, `pymssql 2.4.7`, `SQLAlchemy 2.1.10`, `pydantic 2.14.4`) | Ready for W1–W2; add `fastapi`, `uvicorn`, `jinja2`, `pydantic-settings` in W3 |
| **`MITACOSQL` (`192.168.1.250:1433`)** | **Reachable** on office LAN/VPN | Ready for W2 1-way punch reader testing |

> **8 GB RAM Tip:** Use native Homebrew PostgreSQL + `Python 3.13` venv for daily dev (saves ~1–2 GB RAM vs Docker Desktop); run `compose.yaml` for portability checks before Week 5.

### 9.2 Folder Layout *(Existing MSSQL Pipeline Stays Untouched)*
```text
hr_portal/
  compose.yaml           # PostgreSQL + FastAPI/HTMX app
  db/migrations/         # Single schema hr: "core*", "pii*", "vw*" (quoted camelCase, ...Date)
  db/seed/               # Synthetic seed data only (never commit real PII)
  ingest/mitaco/         # Read-only MITACOSQL reader -> hr."corePunch" (SQLite outbox)
  app/                   # FastAPI, Jinja2 templates/, static/ (HTMX + Tailwind)
  app/auth/              # DevAuth (local only) | IapAuth (Cloud Run prod)
  tests/{unit,parity}/   # RBAC negative tests + MSSQL->PG golden parity suite
  deploy/                # Dockerfile + Cloud Run config (unused until Week 5)
  .env.example           # Identical variable names for local & Secret Manager
```

### 9.3 Week-by-Week Build Sequence
| Week | Milestone | Exit Criteria |
|---|---|---|
| **W1** | Local DB & RBAC | Migrations run as **non-superuser**; `hr_app` reads `hr."vw*"` only; `hr_pii` reads `hr."pii*"`; synthetic seed loads |
| **W2** | 1-Way Punch Reader + Payroll Port | Read-only `MITACOSQL` → local `hr."corePunch"` (`UNIQUE` hash, watermark, 72h replay); PG port of `8caf0ac` runs locally |
| **W3** | Thin Portal UI (`FastAPI + Jinja2 + HTMX`) | Vietnamese-first `375px` mobile UI on `hr."vw*"` only: daily workhours, rule trace, risk queue, adjustment inbox, `DevAuth` |
| **W4** | 12-Week Scheduler + Parity & Restore Gates | `btree_gist` no-overlap/`≥ 12h` rest; `0` unexplained diffs vs Dec 1–20 (`550,199m`) & Nov `LOCKED` (`1,800` rows); restore drill passes |
| **W5** | GCP Dev Provisioning *(first `\$` spent)* | Artifact Registry, Cloud SQL PG (matched major version), Secret Manager, Cloud Run (`min=0, max=3`) + migration Job, IAP |
| **W6** | Shadow Run → Cutover | Parity re-verified on Cloud SQL; Sheet frozen read-only (never deleted); HR/Finance sign-off |

### 9.4 Build-Once, Deploy-Twice Contract & Gotchas
- **Identical local & GCP:** PostgreSQL major version, single `hr` schema (`"core*"`/`"pii*"`/`"vw*"`), FastAPI/Jinja2/HTMX code, `Dockerfile`, migrations, `pytest` parity & RBAC suites, and on-prem `MITACOSQL` reader.
- **Swaps via `.env` / Secret Manager:** `DATABASE_URL` (local TCP → `/cloudsql/<conn>`), `APP_ENV`, `BASE_URL`, `DevAuth` → `IapAuth`.
- **Mandatory Gotchas Prevented Upfront:**
  1. **`DevAuth` fail-safe:** refuse to start `DevAuth` whenever `K_SERVICE` is set (Cloud Run sets it automatically).
  2. **Non-superuser migrations:** only Cloud SQL–supported extensions (`pgcrypto`, `btree_gist`).
  3. **Vietnamese sorting (`đ/Đ`):** explicit ICU collation (`"vi-x-icu"`) on name columns.
  4. **Pool sizing:** bound SQLAlchemy pool size × `max_instances` (`3`) against Cloud SQL connection limits.
  5. **Readiness gates before spending `\$1` on GCP:** payroll parity (`0` diffs), RBAC/PII negative tests, empty-PG restore drill, clean `docker compose up` portability test, and Vietnam PDPL sign-off.

---

## 10. Immediate Next Step (Founder Approval Required)
Confirm **Week 1 local kickoff** (and choose PostgreSQL major version: **`PG16`** or **`PG18`** to match Cloud SQL) to scaffold:
1. `hr_portal/compose.yaml` + `.env.example`,
2. `hr_portal/db/migrations/001_init_hr.sql` (single schema `hr`, `"core*"`/`"pii*"`/`"vw*"`, non-superuser RBAC roles, `btree_gist` 12-week schedule constraints), and
3. `hr_portal/db/seed/` (synthetic data) + `hr_portal/tests/test_rbac.py`.
