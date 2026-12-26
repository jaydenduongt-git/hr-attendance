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
│     └─► hr.raw_punch (UNIQUE punchHash, ON CONFLICT DO NOTHING)                  │
│                                                                                  │
│  Cloud SQL: PostgreSQL 16+ (ONE schema: hr; functional prefixes on all objects)  │
│     ├─ hr.raw_*      Immutable MITA punches + ingest heartbeats                  │
│     ├─ hr.core_*     Non-PII employees, branches, org, certs                     │
│     ├─ hr.pii_*      Restricted ID, bank, DOB, phone, address (HR Admin only)    │
│     ├─ hr.sched_*    12-week advance schedule engine + templates + holidays      │
│     ├─ hr.req_*      Employee time/leave/swap/OT requests + approval events      │
│     ├─ hr.payroll_*  Parity-tested port of 8caf0ac + locked snapshots + RETRO    │
│     ├─ hr.risk_*     Fraud/error dispositions + hr.vw_risk_* (daily + 30d)       │
│     ├─ hr.portal_*   Portal users, sessions, audit log, evidence metadata        │
│     └─ hr.vw_mart_*  De-identified aggregates for BI / dashboards                │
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
- **1-way LAN `MITACOSQL → Cloud Run Ingest` agent** (`hr.raw_punch` + `hr.raw_agent_heartbeat`).
- **Single PostgreSQL schema `hr` with functional prefixes** (`raw_`, `core_`, `pii_`, `sched_`, `req_`, `payroll_`, `risk_`, `portal_`, `mart_`, views prefixed `vw_<prefix>_`) + default-deny (`REVOKE ALL ON SCHEMA hr FROM PUBLIC;`) + per-object RBAC grants (`ingest_rw`, `portal_ro`, `portal_rw`, `payroll_job`) verified by automated CI prefix/privilege tests.
- **T-SQL → PostgreSQL payroll parity port** of `8caf0ac` (`BR-00..BR-03`, Option C `900s` debounce, `≤ 60m` `late=0` OUT cap, `BR-01` `-60m`, `BR-01.3` lunch bridge, `%TX%` `≥ 4` raw `600m` floor, `PMK00018`/`62` config-driven `600m`).
- **Vietnam PDPL compliance gate** (Law No. 91/2025/QH15 Art. 20 — legal sign-off on cross-border transfer to `asia-southeast1` or exemption documentation within 60 days; **never export biometric templates**).
- **Automated backups, restore drill, and `50/80/90/100%` billing alerts.**

### Phase 1 — Read-Only Portal & Daily Workhour Reporting *(Weeks 3–4)*
- **Portal Shell:** Google SSO, default-deny RBAC (`tbl_PortalUser`), `VI / EN` toggle (Vietnamese default), mobile-first `375px` PWA.
- **Daily Workhour Reporting:**
  - Live `PRELIM` vs `FINAL` vs `Payable` views per employee, branch (`CN1–CN4`), and shift.
  - Day / Night (`22:00–06:00`) / OT (`> 480m`) breakdowns with **`Rule Trace` drill-down** (“why was I marked late / deducted 60m?”).
  - **Missing punch & exception board** (`BR-00.1`, `BR-00.2`, `BR-03.1`, approval lag `> 2` days).
  - **Controlled Excel exports** (`Summary`, `Detail`, `Tổng Công`, `Rule Trace`, `Discrepancy Report`).
- **Fraud / Integrity Risk Dashboard:** `vw_AttendanceIntegrityRisk` + `vw_AttendanceIntegrityRisk30d` (`P1_ESCALATE`, `P2_PATTERN`, `P3_ISOLATED`).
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
| **Silent agent death** | Independent `60s` heartbeat to `hr.raw_agent_heartbeat`; page after **3 missed heartbeats** (`3m`). |

---

## 4. 12-Week Scheduler PostgreSQL Data Model (Key Constraints)

*(Single schema `hr`, lowercase `snake_case` functional prefixes on tables/views, quoted `camelCase` columns, and `...Date` timestamp suffixes.)*

- **`hr.sched_version`:** `(versionId, branchId, periodStart, status ['DRAFT'|'PUBLISHED'|'LOCKED'], supersedesId, publishedBy, publishedDate)`. Partial unique index `(branchId, periodStart) WHERE status = 'PUBLISHED'`; trigger blocks mutations when `LOCKED`.
- **`hr.sched_shift_template`:** `(templateId, shiftCode, startLocal, durationMin, expectedPunches, breakRuleCode, isNightEligible)`.
- **`hr.sched_rotation_pattern` & `hr.sched_rotation_slot`:** `(patternId, dayIdx 0..83, templateId)` expanding into 12 weeks (`84` days).
- **`hr.sched_assignment`:** `(assignmentId, versionId, employeeId, period tstzrange, restBlock tstzrange, origin ['ROTATION'|'SWAP'|'OPEN_PICKUP'|'EXTRA'|'OVERRIDE'], costCenterId)` using `(d + startLocal) AT TIME ZONE 'Asia/Ho_Chi_Minh'`.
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
  - `hr.sched_branch_staffing_rule` `(dayType, templateId, roleCode, minHeadcount)`.
  - `hr.core_employee_cert` `(employeeId, certCode, validFrom, validTo)` covers every shift date.
- **`hr.sched_holiday_calendar`:** `(holidayDate, branchId NULL=all, action, multiplier)` — precedence: **`holiday > branch exception > rotation`**.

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

- **Identity & SSO:** validate IAP / Cloudflare Access JWT on every request; auto-revoke portal access when `NHANVIEN` / `hr.core_employee` turns inactive. *(Note: Cloudflare Access free tier covers `≤ 50` users; PMK has `55+` active — use **Google Cloud IAP** or budget seats/kiosk auth for Phase 2+ employee self-service.)*
- **PII Isolation (Single-Schema Per-Object RBAC):** `hr.pii_*` tables (salary, national ID, bank account, DOB, phone, address) are isolated via `REVOKE ALL ON SCHEMA hr FROM PUBLIC` + `ALTER DEFAULT PRIVILEGES` revokes + explicit per-table/view `GRANT`s verified by a CI privilege test. Allowlisted `hr.vw_portal_*` views omit PII.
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

## 9. Immediate Next Step (Founder Approval Required)
Confirm **Phase 0 kickoff** to create:
1. `ingest/lan_punch_agent.py` (1-way `MITACOSQL → Cloud Run` agent with SQLite outbox + SHA-256 + heartbeat),
2. `sql/postgres/001_hr_schema_and_raw.sql` (single schema `hr` with `raw_`, `core_`, `pii_`, `sched_`, `req_`, `payroll_`, `risk_`, `portal_`, `mart_` prefixes + default-deny RBAC + `btree_gist` 12-week schedule constraints), and
3. `tests/test_pg_parity.py` (golden parity suite against `8caf0ac`).
