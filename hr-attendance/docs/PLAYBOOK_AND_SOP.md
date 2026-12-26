# PMK HR Attendance — Complete Playbook & Standard Operating Procedure (SOP)

> **Purpose:** Single source of truth for onboarding, daily operations, HR exception review, monthly payroll closing, and incident troubleshooting for `hr-attendance`.

---

## 1. System Overview & Architecture

`hr-attendance` turns weekly schedule images, biometric machine punches (`dbo.CheckInOut`), shift rules (`Ca Lam Viec` on Google Drive), and HR-reviewed Google Sheets into verified monthly payroll (`dbo.tbl_AttendancePayrollFinal`) and formatted Excel workbooks.

```text
[Weekly Schedule Images] --(Gemini OCR: extractScheduleFromPic.py)--> dbo.tbl_weeklyAttendancePicExtract
                                                                              |
[Google Drive: Ca Lam Viec] --(SCD2: syncShiftPunchRules.py)                  v (08:30 Morning)
        |                                                       syncDailyReviewGsheet.py
        v                                                       (writes dbo.tbl_attendanceSchedDailyReview)
dbo.tbl_ShiftPunchRules                                                       |
        |                                                                     +--> Google Sheet: Sheet1 + Prelim Review
        |                                                                     |    (HR reviews & approves -> "Reviewed" tab)
        +--------------------> usp_RefreshAttendancePayroll <-----------------+
                               (@RunMode = 'PRELIM' / 'FINAL')                v (17:30 Evening)
                                       |                        ingestReviewedToMssql.py
                                       v                        (writes dbo.tbl_attendanceSchedDailyApproved)
                dbo.tbl_AttendancePayrollPrelim / Final <---------------------+
                (Protected by tbl_AttendancePayrollPeriod + Triggers + FK TRUNCATE Guards)
                                       |
                                       v
                         exportPayrollReport.py (.xlsx)
```

### Key Components
| Layer | File / Object | Role |
|---|---|---|
| **Orchestrator** | `src/runAttendanceDaily.py` | Runs `--phase morning`, `evening`, or `all`; writes `logs/daily_status.json`. |
| **OCR Extraction** | `src/extractScheduleFromPic.py` | Extracts schedule tables from images via Gemini (`IMAGE_FOLDER`), skips unchanged files via `.processed_images.json`. |
| **Shift Rules (SCD2)** | `src/syncShiftPunchRules.py` + `sql/ddl/005_shift_punch_rules.sql` | Syncs 12 columns (including `Số lần chấm ra/vào`) from Google Drive (`12LWCHHx6oaEgrIzmAgLbJ5RRj3KKdbrs`, `'Ca Lam Viec'`) into `dbo.tbl_ShiftPunchRules` on every `PRELIM` and `FINAL` run. |
| **Morning Sync** | `src/syncDailyReviewGsheet.py` | Inserts new unreviewed rows at **row 2** of `Sheet1` (`tbl_attendanceSchedDailyReview`), refreshes `PRELIM` for yesterday, and writes `Prelim Review` (`usp_GetAttendanceReport @RunMode='PRELIM'`). |
| **Evening Ingest** | `src/ingestReviewedToMssql.py` | Reads `Reviewed` tab (last `SYNC_DAYS=90` days unless `--all`), validates shifts against `dbo.CaLamViecNew`, writes `Sync Errors`, updates `dbo.tbl_attendanceSchedDailyApproved`, syncs shift rules, and runs `FINAL` payroll refresh. |
| **Payroll Engine** | `sql/procedures/usp_RefreshAttendancePayroll.sql` | Atomic (`SET XACT_ABORT ON; BEGIN TRAN` + `sp_getapplock` `AttendancePayrollMutex`) calculation for `OPEN`/`REOPENED` dates only. |
| **Period Control** | `sql/ddl/006_payroll_period_control.sql` + `sql/procedures/usp_PayrollPeriodLifecycle.sql` | Locks verified months (`OPEN -> VERIFIED -> LOCKED -> REOPENED -> VERIFIED`), captures immutable snapshots, blocks `TRUNCATE`/DML on closed months, and verifies SHA-256 checksums. |
| **Excel Report** | `src/exportPayrollReport.py` | Exports `Summary by Employee`, `Detail by Employee`, `Tổng Công` (one tab per month), `Daily Detail`, `Action Items`, `Dashboard`, plus hidden `Quy Tắc Nghiệp Vụ`. |

---

## 2. Daily Operating Schedule & SOP

### Automated `launchd` Jobs (macOS) vs Manual `make`
- `ops/launchd/*.plist` invoke `/Library/Developer/CommandLineTools/usr/bin/python3` directly at **08:30** (`morning`) and **17:30** (`evening`), logging to `logs/launchd_*.out.log` and `logs/launchd_*.err.log`.
- Manual CLI runs via `Makefile` (`make daily-morning`, `make daily-evening`, `make daily`) use `.venv/bin/python`.

| Time | Phase | What It Does |
|---|---|---|
| **08:30** | `morning` | 1. OCR new/changed schedule images (`extractScheduleFromPic.py`). If OCR fails, the morning job stops before syncing Sheets.<br>2. Sync `tbl_ShiftPunchRules` from Google Drive (warns and uses cached DB rules if Drive is unreachable).<br>3. Refresh `PRELIM` for **yesterday** and push new rows to `Sheet1` (row 2) + full `Prelim Review`. |
| **17:30** | `evening` | 1. Read `Reviewed` tab rows within `SYNC_DAYS=90` days (only rows with non-blank `Người Cập Nhật`).<br>2. Validate rows (write any failures to `Sync Errors`). If 0 valid rows remain, `FINAL` refresh is skipped.<br>3. Sync `tbl_ShiftPunchRules` from Google Drive.<br>4. Refresh `FINAL` for the **last 7 days** (skipping any `VERIFIED`/`LOCKED` dates). |

### HR Daily SOP (Between 08:30 and 17:30)
1. Open the Google Sheet (`REVIEW_SHEET_ID`) → check **`Prelim Review`** (active employees `NghiViecTamThoi = 0` only):
   - Filter **`Exception Review = 1`** to resolve:
     - `Có Quẹt Thẻ Nhưng Không Lịch`
     - `Thiếu Chấm Vào` / `Thiếu Chấm Ra` / `Thiếu Chấm Vào Lần 2` / `Thiếu Chấm Vào và Ra`
     - `Vượt quá 2 ca` / `Trùng giờ giữa các ca` / `Vượt quá 2 ca và trùng giờ`
     - **`Dư Lần Chấm Công`** (punches > shift's `Số lần chấm ra/vào`)
     - `Mã NV không bắt đầu từ PMK hoặc FM`
2. Approve/fix schedules on **`Sheet1`**, fill **`Người Cập Nhật`** (required—blank `Người Cập Nhật` rows are ignored), and move approved rows to **`Reviewed`**.
3. **Important `Reviewed` Rules:**
   - **Duplicates:** If the same `(employee, date, shift)` appears twice in `Reviewed`, the **later** row wins and the earlier one is logged in `Sync Errors`.
   - **Employee-Day Holdback:** If **any** row for an `(employee, date)` fails validation, **all** rows for that employee-day are held back until fixed.
   - **Deleting / Changing Shifts:** Deleting a row or changing a shift code in `Reviewed` does **not** remove the old approved row from SQL by default. To soft-delete omitted shifts for represented employee-days, run `ingestReviewedToMssql` with `--allow-soft-delete` (add `--force` if `> 300` rows).
   - **Driver `_TX_` Flags:** Shifts containing `_TX_` honor the `allowCheckInEarly` / `allowCheckOutLate` values entered in Google Sheets (no automatic override to `1/1`).

---

## 3. Business & Payroll Calculation Rules

### A. Punch Windowing, Cross-Day Sequencing & Pairing (`usp_RefreshAttendancePayroll.sql`)

1. **Cross-Day Shift Sequencing (`#ShiftEdges` / `CTE_Windows`):**
   - Isolated shifts collect punches from `[ShiftStartDT - 300m, ShiftEndDT + 300m]` (`±5h`). Unscheduled `AUTO_10H` rows strictly use `[00:00, 24:00)` of `attendanceDate`.
   - Adjacent shifts on the **same day** OR **across days within `<= 600` minutes (`10h`)** split the gap cleanly (`GioCham > WindowStart AND GioCham <= WindowEnd`) so a punch cannot belong to two shifts:
     - **Gap `> 120m` (and `<= 600m` across days):** split at the exact **midpoint** (`PrevEnd + gap/2` / `ShiftEnd + gap/2`).
     - **Gap `<= 120m` (back-to-back):** `WindowStart = ShiftStartDT - 60m`, `WindowEnd = ShiftEndDT + 60m`.
   - **Example (`PMK00034`, `12-05` → `12-06`):** Shift ends `22:00` on `12-05` and next shift starts `03:00` on `12-06` (`300m <= 600m`). Midpoint = `00:30` on `12-06`. A `22:00:20` checkout on `12-05` stays strictly in `12-05` instead of leaking into `12-06`.

2. **Unified Option C Burst Debounce (`900s`), 3-Punch Culling & Flag-Aware Outer Selection:**
   - When `TotalPunches = 3` and a neighboring shift exists, `HasNext = 1` drops `clock3` only if `clock3_dt > ShiftEndDT` and it is **strictly closer to `NextShiftStartDT` than to `ShiftEndDT`** (or `>= ShiftEndDT - 90m` when `NextShiftStartDT = ShiftEndDT`). `HasPrev` is symmetric.
   - For non-`AUTO_10H`, non-`PHAT_SINH%`, non-touching shifts with `expectedPunches IN (2, 4)`, `HasNext = 0 AND HasPrev = 0`, and `TotalPunches > expectedPunches` (using the same detached pre-shift filter as `CTE_RawPunches`), punches in `(WindowStart, WindowEnd]` are clustered by `> 900s` (15m):
     - **IN cluster (`in_cid`):** latest cluster with `c_min <= ShiftStartDT` (fallback cluster `1`). Tap: `c_min` if `allowCheckInEarly = 1`, else closest to `ShiftStartDT`.
     - **OUT cluster (`out_cid`):** earliest cluster `> in_cid` with `c_max >= ShiftEndDT` **within `<= 60m` after `ShiftEndDT` when `allowCheckOutLate = 0`** (unrestricted inside window when `allowCheckOutLate = 1`); falls back to last eligible cluster `> in_cid`. Tap: `c_max` if `allowCheckOutLate = 1`, else closest to `ShiftEndDT`. No `+120m` override on the unified `expectedPunches = 2` path.
     - **Middle clusters (`expectedPunches = 4`):** paired conservatively (earliest OUT / latest IN) **only when exactly `2` middle clusters exist** (`4 Punches`). Otherwise, IN/OUT are still preserved (never drops trailing OUT) and the row stays flagged `Excess Punches` (`BR-00.2 FAIL`).
   - **Examples:**
     - `PMK00016` `12-03` (`CN2_KH_CA3`, 3 punches): `HasNext = 0`, pairs `03:23:54 → 07:42:03` (`4.20h`).
     - `PMK00165` `12-19` (`CN2_XLDH_CA3`, `09:00–18:00`, `exp=4`, `early=0, late=0`, 5 clusters): picks `08:55:58→09:00:00`, `11:30:16`, `12:29:25`, `18:00:13→18:00:00` = **`481m` (`8.02h`, `4 Punches`)**.

3. **Schedule Clamping (`DATETIME`) & Symmetric Midnight Rollover Guard:**
   - `clock1Adj` clamps up to `shiftStartTime` using **full `DATETIME`** (`f.c1_dt < f.ShiftStartDT`) unless `allowCheckInEarly = 1`; final checkout (`clock2Adj` or `clock4Adj`) clamps down to `shiftEndTime` using `c2_dt > ShiftEndDT` / `c4_dt > ShiftEndDT` unless `allowCheckOutLate = 1`.
   - For 4-punch shifts (`clock1..clock4` all present), both `p1_a`/`p2_a` **and** `p1_r`/`p2_r` guard `+86400s` rollover with `(shiftEndTime < shiftStartTime OR shiftStartTime IS NULL)`. For 2-punch shifts, `+86400s` applies when the shift crosses midnight, `shiftStartTime IS NULL`, or raw `clock2 < clock1` with wrapped duration `<= 57,600s` (`16h`). Otherwise, inverted clamped punches evaluate to **`0`** instead of `~24h`.
   - **Examples:**
     - *Legitimate midnight OT:* `12:00–22:00` clocking out at `02:55:13` (`clock2 < clock1`, `14.92h <= 16h`) → **`895` min** preserved.
     - *Clamping inversion:* `03:23:54 → 03:29:39` on a `03:30–07:30` shift clamps to `03:30:00 → 03:29:39` (`clock2 >= clock1` raw) → **`0` min** (never `1,440` min).

4. **4-Punch Split Intervals (Real Unpaid Break) & Invalid Punch States:**
   - 4-punch shifts split work into **`[clock1 → clock2] + [clock3 → clock4]`** (subtracting the actual mid-shift break rather than paying continuously through lunch).
   - `No Punch`, `Missed Clock In`, `Missed Clock Out`, `Missed Final Clock Out`, `> 2 Shifts`, and `Overlapping Shifts` (same-day or cross-day) set `isValid = 0` (`0` minutes) until resolved by HR. *(Same-day touching 2-shift pairs with `gap = 0` deduct a fixed `60m` break per `BR-01`; gapped pairs with `BlockTotal = 2` and `S1.late = 1 AND S2.early = 1` bridge the gap with no deduction per `BR-01.3`.)*

5. **Ad-Hoc Callback Sessions (`Ca Phát Sinh`, `007_adhoc_sessions.sql`):**
   - Unallocated punch pairs (`>= 30` min) outside scheduled shift windows are recorded in `dbo.tbl_AttendanceExtraShiftCandidate`, surfaced in `Prelim Review` (`[Ca Phát Sinh]`, `Exception Review = 1`), and queued to `Sheet1` as `PHAT_SINH_HHMM`.
   - HR approves by setting **`Ca Phát Sinh = 1`** in `Reviewed` (blank/`0` = unpaid or revokes previous approval), paying exact worked minutes under the `480m/day` rule while isolating cross-day boundaries.
   - Independently, the **pre-shift detached-session guard** (`#EmployeePunches`) prevents stray `D-1` unscheduled punches (e.g., `PMK00087` `20:00:03 → 22:00:58` on `12-04`) from leaking into `D`'s `03:00` shift even before HR approves `Ca Phát Sinh`.

### B. Special Attendance & Overtime Rules (`usp_RefreshAttendancePayroll.sql`)
1. **Flat 10-Hour Employees (`PMK00018`, `PMK00062`):**
   - On any day they have a punch in `dbo.CheckInOut` (inside the shift window on scheduled days, or any punch on unscheduled `AUTO_10H` days `[00:00, 24:00)`), they receive **600 minutes** (480 regular day + 120 OT, `1.00` Công, `nightMinutesAdj = 0`).
   - **Example (`PMK00018`, `12-01`):** Punches `04:45:01 → 15:59:03` (`11.23h` actual) → paid **`10.00h` (`600` min)** per flat-10h driver rule.
2. **Driver Shifts (`%TX%`):**
   - Any `%TX%` shift with **`DailyRawPunchCount >= 4`** and daily total `< 600` minutes is topped up to **600 minutes** (480 regular + 120 OT, `1.00` Công) on `LongestShiftSeq = 1`. Days with `< 4` raw punches pay actual worked time (no `600m` floor), and `%TX%` honors the Google Sheet `allowCheckInEarly` / `allowCheckOutLate` flags.
3. **Daily Bucket Split:**
   - Regular: first `480` minutes (`8h`); OT: minutes `> 480`; Night: `22:00`–`06:00`; `Công = ROUND(MIN(1.00, dailyMins / 480.0), 2)`.

### C. Excel Report (`exportPayrollReport.py`) & `Tổng Công` Color Legend
- **Tabs:** `Summary by Employee`, `Detail by Employee` (2-decimal hours), `Tổng Công` (one sheet per month in range), `Daily Detail`, `Action Items`, `Dashboard`, and hidden `Quy Tắc Nghiệp Vụ`. *(Note: `DETAIL_SQL` filters `WHERE branch IS NOT NULL` — employees missing from `dbo.NHANVIEN` such as `PMK00201` have `branch = NULL` and are excluded until added to `dbo.NHANVIEN`.)*
- **`Tổng Công` Cell Highlights (`F:AJ`):**
  - **Yellow Fill (`#FEF08A`):** `Vào Trễ >= 5` minutes (`Đi trễ >= 5p`).
  - **Blue Fill (`#CFE2FF`):** Punched at `>= 2` distinct non-blank `TenMay` devices in `dbo.CheckInOut` that day (`Chấm >= 2 chi nhánh`).
  - **Blue Fill + Medium Yellow Border (`#EAB308`):** Both late `>= 5` minutes **and** `>= 2` branches (`Trễ >= 5p & >= 2 CN`).

---

## 4. Monthly Period Close & Lock SOP

### Period State Machine (`dbo.tbl_AttendancePayrollPeriod`)
```text
OPEN  --(usp_VerifyPayrollPeriod)-->  VERIFIED  --(usp_LockPayrollPeriod)-->  LOCKED
  ^                                      |                                       |
  |                                      +--(usp_ReopenPayrollPeriod)------------+
  +---------------------(usp_VerifyPayrollPeriod)--- REOPENED <------------------+
```
- **Rolling protection:** `usp_RefreshAttendancePayroll` (`@AllowLockedOverride = 0`) automatically **skips** any `VERIFIED`/`LOCKED` month during rolling runs and logs `REFRESH_SKIPPED_LOCKED` to `dbo.tbl_AttendancePayrollPeriodAudit`.
- **Engine-level immutability:** DML triggers block direct `INSERT`/`UPDATE`/`DELETE` on `VERIFIED`/`LOCKED` months, and FK guard tables block `TRUNCATE TABLE` on `Prelim`, `Final`, `Snapshot`, and `Audit`.

### Month-End Closing Steps
1. **Refresh full-month `PRELIM` & `FINAL`, then export workbook:**
   ```sql
   EXEC dbo.usp_RefreshAttendancePayroll @startDate = '2026-12-01', @endDate = '2026-12-31', @RunMode = 'PRELIM';
   ```
   ```bash
   .venv/bin/python -m src.ingestReviewedToMssql 0 2026-12-01 2026-12-31 --all
   .venv/bin/python -m src.exportPayrollReport 2026-12-01 2026-12-31 -o attendance_payroll_2026-12.xlsx
   ```
2. **Verify (`OPEN`/`REOPENED` → `VERIFIED`):**
   ```sql
   EXEC dbo.usp_VerifyPayrollPeriod
       @PeriodMonth = '2026-12-01',
       @VerifiedBy = N'<HR_Reviewer_Name>',
       @AllowPrelimDiff = 0; -- set 1 only after reviewing Prelim vs Final diffs
   ```
3. **Lock (`VERIFIED` → `LOCKED`, captures immutable snapshot in `tbl_AttendancePayrollSnapshot`):**
   ```sql
   EXEC dbo.usp_LockPayrollPeriod
       @PeriodMonth = '2026-12-01',
       @LockedBy = N'Founder'; -- must differ from @VerifiedBy unless @RequireDistinctApprover = 0
   ```
4. **Integrity Check:**
   ```sql
   EXEC dbo.usp_CheckLockedPayrollChecksums; -- all LOCKED months must show 'OK'
   ```
5. **Authorized Historical Correction:**
   ```sql
   EXEC dbo.usp_ReopenPayrollPeriod
       @PeriodMonth = '2026-12-01',
       @ReopenedBy = N'Founder',
       @ReopenReason = N'<Ticket / Approved Reason>';
   -- Re-run ingest (--all if > 90 days) + refresh, then Verify + Lock again (lockVersion increments).
   ```

---

## 5. Manual Commands & Troubleshooting Runbook

| Scenario | Command / Action |
|---|---|
| **Run unit tests & lint** | `make check` (`ruff` + `py_compile` + `unittest`) |
| **Dry-run shift rules sync** | `.venv/bin/python -m src.syncShiftPunchRules --dry-run` |
| **Recover from OCR failure** | Re-run `make pic-extract` and inspect `Sanity_Checks_Log.xlsx` (`ISSUES_EXCEL`). |
| **Manual backfill > 7 / > 90 days** | `.venv/bin/python -m src.ingestReviewedToMssql 0 YYYY-MM-DD YYYY-MM-DD --all` |
| **Apply deleted/changed shifts** | Add `--allow-soft-delete` (and `--force` if `> 300` rows) to `ingestReviewedToMssql`. |
| **Export monthly report** | `.venv/bin/python -m src.exportPayrollReport YYYY-MM-01 YYYY-MM-DD -o attendance_payroll_YYYY-MM.xlsx` |
| **Check `launchd` logs** | `tail -n 100 logs/launchd_morning.out.log logs/launchd_morning.err.log logs/launchd_evening.out.log logs/launchd_evening.err.log` and `logs/daily_status.json` *(note: `daily_status.json` records `passed` on exit code `2` partial ingest)*. |

### SQL Error Code Reference
| Code | Source | Meaning |
|---|---|---|
| `51001`–`51002` | `ingestReviewedToMssql.py` | Missing required fields or >300 soft-delete guard in `Reviewed` ingest. |
| `51003` | `ingestReviewedToMssql.py` **or** `TR_tbl_AttendancePayrollPrelim_LockGuard` | Duplicate target rows during ingest **or** write attempted on `VERIFIED`/`LOCKED` `Prelim` period. |
| `51001` / `51002` / `51004` / `51005` | Period-control triggers (`006`) | Invalid period transition/delete (`51001`), snapshot tamper (`51002`), `Final` lock guard (`51004`), or audit tamper (`51005`). |
| `51010`–`51019`, `51025` | `usp_PayrollPeriodLifecycle.sql` | Missing params (`51010`/`51014`/`51017`), invalid status (`51011`/`51015`/`51018`), 0 Final rows (`51012`), Prelim/Final diff (`51013`), same approver (`51016`), lock timeout (`51019`), snapshot checksum mismatch (`51025`). |
| `51020`–`51024` | `usp_RefreshAttendancePayroll.sql` | Invalid `@RunMode` (`51020`), missing `@startDate` (`51021`), `@startDate > @endDate` (`51022`), lock timeout (`51023`), override attempted without `usp_ReopenPayrollPeriod` (`51024`). |

---

## 6. SQL & Schema Conventions (Mandatory)
- **Timestamp columns:** Every new or modified timestamp column must end with `...Date` (e.g., `sourceUpdatedDate`, `verifiedDate`, `lockedDate`, `eventDate`), never `...At`.
- **No `SELECT *` or `TRUNCATE` on payroll tables:** Always use explicit column lists and date-scoped `DELETE`/`INSERT` inside `SET XACT_ABORT ON; BEGIN TRAN`.
