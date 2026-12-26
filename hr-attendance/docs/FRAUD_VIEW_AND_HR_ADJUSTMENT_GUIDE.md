# PMK HR Attendance — Fraud/Error Detection View & HR Adjustment Layer Guide & Training Manual

> **Audience:** Founder, HR Specialists, Operations Managers, Payroll Officers, and Analysts  
> **Applies to:** `hr-attendance` (`main`, MS SQL Server, Option C rules @ `80c0af8`)  
> **Golden Rule:** **`dbo.CheckInOut` (raw MITA biometric data) is NEVER edited, updated, or deleted.** Every correction lives as an auditable layer on top of MITA evidence.

---

## 1. Big Picture — How All 3 Layers Fit Together

```text
Layer 1: Immutable Evidence       Layer 2: Automated Calculation       Layer 3: Auditable HR Corrections       Output
┌─────────────────────────┐       ┌─────────────────────────────┐      ┌──────────────────────────────┐      ┌─────────────────────────────┐
│ dbo.CheckInOut (MITA)   │ ────► │ usp_RefreshAttendancePayroll│ ───► │ tbl_AttendanceAdjustment*    │ ───► │ vw_AttendancePayrollPayable │
│ NEVER edited or deleted │       │ -> tbl_AttendancePayrollFinal│      │ (Append-only + Maker-Checker)│      │ (Final + Type C deltas/RETRO)│
└─────────────────────────┘       └─────────────────────────────┘      └──────────────────────────────┘      └─────────────────────────────┘
              │                                  │                                   │
              └──────────────────────────────────┴───────────────────────────────────┘
                                                 ▼
                         ┌───────────────────────────────────────────────┐
                         │ dbo.vw_AttendanceIntegrityRisk (Daily)        │
                         │ dbo.vw_AttendanceIntegrityRisk30d (Rolling)   │
                         │ -> Flags potential scams, gaming & errors     │
                         └───────────────────────────────────────────────┘
```

### Why This Design Protects the Company
1. **Audit-Proof:** If an employee, auditor, or regulator ever questions a paycheck, you can prove every minute from raw MITA punches → rule trace → approved HR adjustment.
2. **No Silent Rewriting:** Locked payroll snapshots (`tbl_AttendancePayrollSnapshot`) and SHA-256 checksums are never altered. Post-lock corrections post cleanly to the next `OPEN` month as `RETRO`.
3. **Pattern Over Blame:** A single weird punch is normal (`P3_ISOLATED`). Rolling 30-day detection separates honest mistakes from repeated gaming (`P2_PATTERN` / `P1_ESCALATE`).

---

## 2. Part A — Fraud, Gaming & Error Detection Views (`010_integrity_risk_view.sql`)

### Objects Created
| Object | Type | Purpose |
|---|---|---|
| `dbo.vw_AttendanceIntegrityRisk` | View (read-only) | Daily row-level anomalies (`employeeNum × attendanceDate × shiftAssigned`) |
| `dbo.vw_AttendanceIntegrityRisk30d` | View (read-only) | Rolling 30-day employee pattern summary (`P1_ESCALATE`, `P2_PATTERN`, `P3_ISOLATED`) |
| `dbo.tbl_AttendanceRiskDisposition` | Append-only table | Records human review decisions (`UPDATE`/`DELETE` blocked by trigger `51100`) |

### Signal Dictionary (Plain English + Vietnamese)

| Signal Code | Risk Class | Wt | What It Means (Plain English) | Ý Nghĩa (Tiếng Việt) |
|---|---|---:|---|---|
| `TX_PUNCH_PADDING` | `FRAUD_REVIEW` | `30` | `%TX%` driver has `4–5` raw punches unlocking the `600m` (10h) floor, but actual span `< 450m` or extra taps `< 30m` apart | Tài xế `%TX%` có `4–5` lần chấm để hưởng sàn `600p`, nhưng tổng thời gian thực tế quá ngắn |
| `DEBOUNCE_EDGE` | `FRAUD_REVIEW` | `15` | Two punches sit `901–1080s` (`15–18m`) apart — just past the `15m` debounce threshold | 2 lần chấm cách nhau `15–18 phút`, sát ngưỡng gộp trùng `900s` |
| `DEVICE_VELOCITY` | `FRAUD_REVIEW` | `35` | Same employee punched on **two different machines (`TenMay`) within 5 minutes** (possible buddy-punch) | Chấm ở 2 máy khác nhau trong vòng 5 phút (nghi nhờ chấm công hộ) |
| `CO_PUNCH_PAIR` | `FRAUD_REVIEW` | `20` | Two different employees punched on the **same machine within `±10s`** (normal in shift rush if isolated; watch if repeated!) | 2 nhân viên khác nhau chấm cùng máy trong `±10 giây` |
| `EARLY_SPIKE` | `FRAUD_REVIEW` | `20` | `allowCheckInEarly = 1` and first punch is `≥ 60m` before shift start | Cờ vào sớm `= 1` và chấm sớm `≥ 60 phút` trước giờ vào ca |
| `OUT_CAP_PRESSURE` | `FRAUD_REVIEW` | `10` | `allowCheckOutLate = 0` but last raw punch is `> 60m` after shift end | Cờ về trễ `= 0` nhưng chấm ra trễ hơn `60 phút` sau giờ hết ca |
| `LUNCH_BRIDGE` | `FRAUD_REVIEW` | `15` | `BR-01.3` lunch-bridge applied (no 1h break deducted) — verify employee really worked through lunch | Đã nối ca xuyên trưa `BR-01.3` — xác minh có thật sự làm xuyên trưa |
| `FIXED10H_THIN` | `POLICY_REVIEW` | `30` | `PMK00018` / `PMK00062` got flat `600m` from `≤ 1` punch or `< 240m` span | NV cố định 10h hưởng `600p` nhưng chỉ có `≤ 1` lần chấm hoặc `< 4 giờ` |
| `MANUAL_OVERRIDE` | `REVIEW` | `0` | Informational tag: row involves manual `PHAT_SINH_*` or approved extra shift | Có điều chỉnh `Ca Phát Sinh` duyệt tay (dùng để kiểm tra tần suất) |
| `ZERO_PAY_TRAP` | `ERROR` | `25` | `BR-00.1 FAIL`: `≥ 2` raw punches with `0m` paid, OR paid `> 960m (16h)` | Có chấm công nhưng `0p` lương, hoặc `> 16 giờ` bất thường |
| `BR002_EXCESS_OR_MISSING` | `ERROR` | `20` | `Excess Punches`, missing punch, overlapping shifts, `> 2 Shifts`, or paid with `0` raw punches | Dư/thiếu lần chấm, trùng ca, hoặc có lương nhưng thiếu dữ liệu máy chấm công |

### Risk Score, Tier & 30-Day Escalation
- **`riskScore` (`0–100`):** sum of triggered weights (capped at `100`).
  - **`HIGH` (`≥ 60`):** Mandatory review + disposition entry required before payroll verification.
  - **`MED` (`30–59`):** Weekly HR spot check.
  - **`LOW` (`1–29`):** Informational / data hygiene.
- **Rolling 30-Day Escalation (`vw_AttendanceIntegrityRisk30d`):**
  - **`P1_ESCALATE`:** `≥ 2` `HIGH` rows AND `≥ 2` `FRAUD_REVIEW` rows in 30 days → escalate to HR Manager + Founder.
  - **`P2_PATTERN`:** `≥ 3` flagged days AND `≥ 20%` of eligible workdays in 30 days → coach employee / audit shift rules.
  - **`P3_ISOLATED`:** isolated anomaly → treat as **error/data issue**, NOT fraud.

> **Important HR Rule:** A risk signal is **NOT proof of misconduct**. Always inspect raw punches, CCTV/supervisor confirmation, and known machine outages before taking any action. Never automatically deduct wages.
> **Live Calibration Note (2026-12-25):** Initial Dec 1–20 run flagged `2` `HIGH` `FRAUD_REVIEW` rows (`PMK00182` `12/19` and `PMK00155` `12/18`, both `score=60`), while `CO_PUNCH_PAIR` fires broadly during normal shift-change rush (`50` employees in `P2_PATTERN`). Treat `CO_PUNCH_PAIR` as meaningful only when paired with other signals or repeated `>= 3` days in 30d with the same co-worker.

### How to Query the Views (Daily & Weekly SOP)

```sql
-- 1. Morning / Pre-Close Check: All HIGH-risk unresolved rows this month
SELECT
    employeeNum, employeeName, attendanceDate, shiftAssigned,
    riskScore, riskTier, riskClass, signalCodes,
    rawPunchCount, rawSpanMin, paidMin, estimatedBenefitMin, evidenceJson
FROM dbo.vw_AttendanceIntegrityRisk
WHERE attendanceDate >= '2026-12-01'
  AND riskTier = 'HIGH'
  AND dispositionStatus IS NULL
ORDER BY riskScore DESC, attendanceDate DESC;

-- 2. Rolling 30-Day Pattern Report (Managers / Founder)
SELECT
    employeeNum, employeeName, branch, eligibleWorkdays30d,
    flaggedDays30d, flaggedDayPct30d, highRows30d,
    fraudReviewRows30d, unresolvedHighRows30d,
    totalEstimatedBenefitMin30d, escalationTier30d
FROM dbo.vw_AttendanceIntegrityRisk30d
ORDER BY
    CASE escalationTier30d WHEN 'P1_ESCALATE' THEN 1 WHEN 'P2_PATTERN' THEN 2 ELSE 3 END,
    totalEstimatedBenefitMin30d DESC;

-- 3. Record a Review Decision (append-only!)
INSERT INTO dbo.tbl_AttendanceRiskDisposition (
    employeeNum, attendanceDate, shiftAssigned, signalCodes,
    dispositionStatus, decisionNote, evidenceRef, decidedBy
)
VALUES (
    'PMK00165', '2026-12-19', 'CN2_XLDH_CA3', 'BR002_EXCESS_OR_MISSING',
    'ERROR_FIXED',
    N'Verified Option C debounce resolved 5-cluster drop; 481m matches HR sheet.',
    'TICKET-2026-1219-01',
    N'hr_lead'
);
```

Allowed `dispositionStatus` values:
- `CLEARED_LEGIT` — Checked and confirmed valid work (e.g., approved off-site task).
- `ERROR_FIXED` — Data/shift/flag error corrected via HR Adjustment Layer.
- `CONFIRMED_VIOLATION` — Confirmed policy violation after investigation.
- `ESCALATED_HR` — Sent to HR Manager / Operations for follow-up.
- `CLAWBACK_OPENED` — Linked to a `FRAUD_CLAWBACK` adjustment request.

---

## 3. Part B — Post-`FINAL` HR Adjustment Layer (`011_hr_adjustment_ledger.sql` + `usp_AttendanceAdjustments.sql`)

### Objects Created
| Object | Type | Purpose |
|---|---|---|
| `dbo.tbl_AttendanceAdjustmentRequest` | Immutable table | One row per HR correction request (`UPDATE`/`DELETE` blocked by trigger `51110`) |
| `dbo.tbl_AttendanceAdjustmentEvent` | Append-only table | Workflow history (`SUBMITTED → APPROVED/REJECTED → APPLIED → REVERSED`; blocked by trigger `51111`) |
| `dbo.vw_AttendanceAdjustmentStatus` | View | Current status, approval counts, and dual-approval requirement per request |
| `dbo.vw_CheckInOutEffective` | View | `MITA` raw punches + approved `HR_VIRTUAL` punches − approved `SUPPRESS` hashes |
| `dbo.vw_AttendancePayrollPayable` | View | `tbl_AttendancePayrollFinal` + applied `MINUTE_DELTA` adjustments (including `RETRO` deltas!) |

### The 3 Adjustment Types (When to Use Each)

| Type | Use Case | Allowed Target Period | Modifies MITA? |
|---|---|---|---|
| **`SCHED_FLAG`** (Type A) | Wrong shift code, wrong `early`/`late` flag, missing `extraShiftFlag` | `OPEN` or `REOPENED` only | **NO** |
| **`PUNCH_OVERRIDE`** (Type B) | `ADD` a virtual punch (forgot punch / machine fault) or `SUPPRESS` a bad machine read (by SHA-256 hash) | `OPEN` or `REOPENED` only | **NO** (`Source = 'HR_VIRTUAL'`) |
| **`MINUTE_DELTA`** (Type C) | Explicit signed minutes (`+` or `-`) for total/day/night/OT — **including `RETRO` adjustments for `LOCKED` months** | `OPEN`, `REOPENED`, or **`LOCKED` → posts to next `OPEN` month** | **NO** |

### Built-In Safety Controls (Maker-Checker & SoD)
- **Idempotency:** Every request requires a unique `@IdempotencyKey` (e.g., `ADJ-2026-12-PMK00182-19-01`). Re-running the same call returns `ALREADY_EXISTS` without double-paying.
- **Segregation of Duties (SoD):**
  - Approver **cannot** be `RequestedBy` (`THROW 51126`).
  - Approver **cannot** be the beneficiary `EmployeeNum` (`THROW 51127`).
  - Same person cannot approve twice (`THROW 51128`).
- **Automatic Dual-Approval (`requiresDualApproval = 1`, needs 2 distinct approvers):**
  - Any `SUPPRESS` action (hiding a raw MITA punch from calculation)
  - Any **`RETRO`** adjustment (`postingPeriodMonth <> targetPeriodMonth`)
  - Any adjustment with **`|deltaTotalMinutes| > 120`** (`> 2` hours)
  - Any **`FRAUD_CLAWBACK`**
- **Period-Lock Enforcement:**
  - `VERIFIED` periods reject all changes until reopened.
  - `LOCKED` periods reject `SCHED_FLAG`/`PUNCH_OVERRIDE` and require `MINUTE_DELTA` with a **different `OPEN` `PostingPeriodMonth`**.
- **Reversals:** Mistakes are undone with `usp_ReverseAttendanceAdjustment` (adds a `REVERSED` event) — **nothing is ever deleted**.

### Allowed Reason Codes
- **Type A (`SCHED_FLAG`):** `SCHEDULE_ERROR`, `FLAG_ERROR`, `SHIFT_SWAP`, `OFFSITE_DUTY`
- **Type B (`PUNCH_OVERRIDE`):** `DEVICE_FAULT`, `FORGOT_PUNCH` *(HR policy soft cap: max 2/month)*, `OFFSITE_DUTY`
- **Type C (`MINUTE_DELTA`):** `RULE_DEFECT`, `RETRO_CORRECTION`, `DISCIPLINARY`, `FRAUD_CLAWBACK`, `REVERSAL`

---

## 4. Step-by-Step Training Scenarios (Copy-Paste Ready)

### Scenario 1: HR Requests `+60m` Correction in an `OPEN` Month (`MINUTE_DELTA`, Single Approval)
```sql
-- Step 1: HR (Maker) submits
EXEC dbo.usp_SubmitAttendanceAdjustment
    @IdempotencyKey = '<unique-id>',
    @AdjType = 'MINUTE_DELTA',
    @ActionCode = 'DELTA',
    @EmployeeNum = 'PMK00182',
    @AttendanceDate = '2026-12-19',
    @ShiftAssigned = 'CN3_XLDH_CA2',
    @ReasonCode = 'FLAG_ERROR',
    @EvidenceRef = 'HR-EMAIL-2026-12-25-01',
    @RequestedBy = N'hr_specialist_a',
    @DeltaTotalMinutes = -67,
    @DeltaDayMinutes = -67;
-- Returns: adjustmentId = 1, status = 'SUBMITTED', requiresDualApproval = 0

-- Step 2: Manager / Payroll Lead (Checker != Maker) approves
EXEC dbo.usp_ApproveAttendanceAdjustment
    @AdjustmentId = 1,
    @Approver = N'payroll_manager',
    @ApproverRole = 'PAYROLL_MANAGER',
    @Note = N'Confirmed HR did not approve early check-in 07:53.';

-- Step 3: Payroll applies
EXEC dbo.usp_ApplyAttendanceAdjustment
    @AdjustmentId = 1,
    @AppliedBy = N'payroll_ops';

-- Step 4: Verify payable totals (tbl_AttendancePayrollFinal is untouched; vw_AttendancePayrollPayable reflects -67m!)
SELECT *
FROM dbo.vw_AttendancePayrollPayable
WHERE periodMonth = '2026-12-01' AND employeeNum = 'PMK00182';
```

### Scenario 2: Fixing a `LOCKED` Month (`2026-11`) Without Reopening It (`RETRO`, Dual Approval!)
```sql
-- Post November's +180m correction into December (OPEN) as RETRO
EXEC dbo.usp_SubmitAttendanceAdjustment
    @IdempotencyKey = '<unique-retro-id>',
    @AdjType = 'MINUTE_DELTA',
    @ActionCode = 'DELTA',
    @EmployeeNum = 'PMK00087',
    @AttendanceDate = '2026-11-15',        -- targetPeriodMonth = 2026-11-01 (LOCKED)
    @PostingPeriodMonth = '2026-12-01',    -- postingPeriodMonth = 2026-12-01 (OPEN)
    @ReasonCode = 'RETRO_CORRECTION',
    @EvidenceRef = 'TICKET-NOV-RETRO-09',
    @RequestedBy = N'hr_specialist_a',
    @DeltaTotalMinutes = 180,
    @DeltaOtMinutes = 180;
-- Automatically sets requiresDualApproval = 1!

-- Two DISTINCT approvers required:
EXEC dbo.usp_ApproveAttendanceAdjustment @AdjustmentId = 2, @Approver = N'payroll_manager', @ApproverRole = 'PAYROLL_MANAGER';
EXEC dbo.usp_ApproveAttendanceAdjustment @AdjustmentId = 2, @Approver = N'founder', @ApproverRole = 'FOUNDER';
EXEC dbo.usp_ApplyAttendanceAdjustment   @AdjustmentId = 2, @AppliedBy = N'payroll_ops';
-- Result: 2026-11 LOCKED snapshot checksum stays 100% intact; 2026-12 retroMinutes = +180!
```

### Scenario 3: Adding a Virtual Punch (Employee Forgot Punch / Machine Fault)
```sql
EXEC dbo.usp_SubmitAttendanceAdjustment
    @IdempotencyKey = '<unique-vp-id>',
    @AdjType = 'PUNCH_OVERRIDE',
    @ActionCode = 'ADD',
    @EmployeeNum = 'PMK00050',
    @AttendanceDate = '2026-12-20',
    @ShiftAssigned = 'CN2_XLDH_CA2',
    @ReasonCode = 'FORGOT_PUNCH',
    @EvidenceRef = 'CCTV-CAM3-20261220-1702',
    @RequestedBy = N'hr_specialist_a',
    @VirtualPunchDate = '2026-12-20 17:02:00';
-- Appears in vw_CheckInOutEffective with punchSource = 'HR_VIRTUAL' (NEVER alters dbo.CheckInOut!)
```

### Scenario 4: Undoing a Mistake (Reversal — Never Delete!)
```sql
EXEC dbo.usp_ReverseAttendanceAdjustment
    @AdjustmentId = 1,
    @ReversedBy = N'payroll_manager',
    @Note = N'Submitted under wrong employee code; re-submitting for correct employee.';
```

---

## 5. Role-Based Training Checklist (Onboarding New Staff)

| Role | What They Must Know | Routine Cadence |
|---|---|---|
| **HR Specialist (Maker)** | Never ask IT to edit `dbo.CheckInOut`. Always include `EvidenceRef` (ticket/email/CCTV) and a unique `IdempotencyKey`. Choose the right `adjType` (`SCHED_FLAG` / `PUNCH_OVERRIDE` / `MINUTE_DELTA`). | Daily / as requests arrive |
| **HR / Payroll Manager (Checker)** | Review `vw_AttendanceIntegrityRisk` (`riskTier = 'HIGH'`) before closing a period. Verify evidence before approving adjustments. Never approve your own requests. | Daily + pre-close |
| **Founder / Finance (2nd Approver)** | Review `vw_AttendanceIntegrityRisk30d` (`P1_ESCALATE` / `P2_PATTERN`). Co-approve all `SUPPRESS`, `RETRO_*`, `|delta| > 120m`, and `FRAUD_CLAWBACK` requests. | Weekly + month-end |
| **Data / BI Engineer** | Use `vw_AttendancePayrollPayable` for final payroll reporting and `vw_CheckInOutEffective` for effective punch audits. Confirm `tbl_AttendancePayrollPeriod` checksums remain `OK`. | Month-end |

---

## 6. Frequently Asked Questions (FAQ)

- **Q: Can anyone edit or delete a MITA punch?**  
  **A:** No. `dbo.CheckInOut` is strictly read-only evidence. Even `SUPPRESS` only hides a punch by its SHA-256 hash inside `vw_CheckInOutEffective`.
- **Q: Does adding a `HR_VIRTUAL` punch accidentally give a `%TX%` driver the `600m` 4-punch floor?**  
  **A:** No. `vw_CheckInOutEffective` tags virtual punches as `punchSource = 'HR_VIRTUAL'`, distinct from `MITA`, so raw MITA punch counts are never inflated.
- **Q: What if two HR staff submit the same correction twice?**  
  **A:** The unique `idempotencyKey` returns `ALREADY_EXISTS` and prevents double-counting.
- **Q: What happens when a `LOCKED` month has an approved correction?**  
  **A:** The locked month's snapshot and checksum never change. The correction posts as a `RETRO` line inside the next `OPEN` month via `vw_AttendancePayrollPayable`.
- **Q: What error codes should I expect?**  
  - `51100`: Tried to `UPDATE`/`DELETE` `tbl_AttendanceRiskDisposition`.  
  - `51110` / `51111`: Tried to `UPDATE`/`DELETE` adjustment request/event tables.  
  - `51121`–`51123`: Period-lock protection (`VERIFIED`/`LOCKED` target period).  
  - `51126`–`51128`: Maker-checker SoD violation or duplicate approver.  
  - `51130`: Tried to apply before reaching required `1` or `2` approvals.
