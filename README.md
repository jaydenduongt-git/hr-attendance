# PMK HR Attendance

Attendance schedule extraction (Gemini OCR), daily Google Sheets review sync, and SQL Server payroll calculation pipeline for PMK Foods.

## Structure

- `sql/ddl/` — Idempotent SQL Server table definitions (`001_weekly_pic_extract.sql` .. `011_hr_adjustment_ledger.sql`: integrity risk views & append-only HR adjustment ledger)
- `sql/procedures/` — `usp_RefreshAttendancePayroll.sql` (Option C unified `900s` burst-debounced flag-aware punch selection, `BR-00..BR-03` rule trace, `DATETIME` clamps, `<= 60m` `late=0` OUT cap), `usp_AttendanceAdjustments.sql` (maker-checker SoD, dual approval, `RETRO` for `LOCKED` periods), `usp_GetAttendanceReport.sql`, and `usp_PayrollPeriodLifecycle.sql`
- `sql/reports/` — `final_attendance_payroll.sql`
- `src/common.py` — Shared text normalization, `RunLog` (PostgreSQL `masterRun`), and SQL Server engine helpers
- `src/extractScheduleFromPic.py` — Weekly schedule image OCR -> `dbo.tbl_weeklyAttendancePicExtract`
- `src/syncDailyReviewGsheet.py` — Daily schedule review sync -> Google Sheets (`Sheet1`, `Prelim Review`)
- `src/syncShiftPunchRules.py` — SCD Type 2 sync of `'Ca Lam Viec'` shift punch rules -> `dbo.tbl_ShiftPunchRules`
- `src/ingestReviewedToMssql.py` — Reviewed schedule sync -> `dbo.tbl_attendanceSchedDailyApproved` + `FINAL` payroll SP
- `src/exportPayrollReport.py` — Formatted multi-tab Excel payroll report (`Summary by Employee`, `Detail by Employee`, `Tổng Công`, `Daily Detail`, `Action Items`, `Dashboard`, `Rule Trace`, plus hidden `Quy Tắc Nghiệp Vụ`)
- `src/runAttendanceDaily.py` — Flexible daily orchestrator (`--phase morning|evening|all`)
- `src/checkDataQuality.py` — Read-only completeness & accuracy scorecard (`make dq-check`, add `STRICT=1` for month-end lock gate)
- `ops/launchd/` — macOS `launchd` templates (`08:30` morning, `17:30` evening)
- `tests/` — Unit tests (`make check`)
- `docs/PLAYBOOK_AND_SOP.md` — Complete training playbook, business rules, month-close SOP, and troubleshooting runbook
- `docs/BRD_VA_HUONG_DAN_REVIEW_HR.md` — Vietnamese BRD, changelog of all 14 fixes (`417b273..80c0af8`), and HR `Reviewed` tab guide
- `docs/FRAUD_VIEW_AND_HR_ADJUSTMENT_GUIDE.md` — Complete guide & training manual for `vw_AttendanceIntegrityRisk`, `vw_AttendanceIntegrityRisk30d`, `vw_CheckInOutEffective`, and the append-only HR Adjustment Layer
- `docs/GCP_HR_PORTAL_ARCHITECTURE.md` — Full Google Cloud (`Cloud Run + Cloud SQL PostgreSQL`) HR Portal spec: 12-week rule-based scheduler, time requests, daily reporting, HR & payroll phases, 1-way LAN ingest hardening, PDPL, cutover/rollback, and FinOps guardrails

## Setup & Verification

1. Copy `.env.example` to `msSQL.env` (or `.env`) and fill in SQL Server, Google Sheets, and Gemini credentials.
2. Install dependencies from `requirements.txt`.
3. Run `make check` to execute `ruff`, `py_compile`, and unit tests.

## Daily Schedule (macOS `launchd`)

- `make daily-morning` — runs `extractScheduleFromPic` (auto-skips unchanged images via `.processed_images.json`) + `syncDailyReviewGsheet` for yesterday.
- `make daily-evening` — runs `ingestReviewedToMssql` over the last 7 days + `FINAL` payroll refresh.
- `make daily` — runs both phases sequentially.
- To schedule automatically on macOS, copy `ops/launchd/*.plist` to `~/Library/LaunchAgents/`, create `logs/`, and run `launchctl load ~/Library/LaunchAgents/com.thinhduong.hr-attendance.*.plist` *(ensure `/Library/Developer/CommandLineTools/usr/bin/python3` has Full Disk Access in macOS Privacy & Security)*.
