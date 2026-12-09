# PMK HR Attendance

Attendance schedule extraction (Gemini OCR), daily Google Sheets review sync, and SQL Server payroll calculation pipeline for PMK Foods.

## Structure

- `sql/ddl/` — Idempotent SQL Server table definitions (`001_weekly_extractScheduleFromPic.sql` .. `004_payroll_prelim_final.sql`)
- `sql/procedures/` — `usp_RefreshAttendancePayroll.sql` and `usp_GetAttendanceReport.sql`
- `sql/reports/` — `final_attendance_payroll.sql`
- `src/common.py` — Shared text normalization, `RunLog` (PostgreSQL `masterRun`), and SQL Server engine helpers
- `src/extractScheduleFromPic.py` — Weekly schedule image OCR -> `dbo.tbl_weeklyAttendancePicExtract`
- `src/syncDailyReviewGsheet.py` — Daily schedule review sync -> Google Sheets (`Sheet1`, `Prelim Review`)
- `src/ingestReviewedToMssql.py` — Reviewed schedule sync -> `dbo.tbl_attendanceSchedDailyApproved` + `FINAL` payroll SP
- `src/exportPayrollReport.py` — Formatted 3-tab Excel payroll report (`Summary by Employee`, `Detail by Employee`, `Daily Detail`)
- `src/runAttendanceDaily.py` — Flexible daily orchestrator (`--phase morning|evening|all`)
- `ops/launchd/` — macOS `launchd` templates (`08:30` morning, `17:30` evening)
- `tests/` — Unit tests (`make check`)

## Setup & Verification

1. Copy `.env.example` to `msSQL.env` (or `.env`) and fill in SQL Server, Google Sheets, and Gemini credentials.
2. Install dependencies from `requirements.txt`.
3. Run `make check` to execute `ruff`, `py_compile`, and unit tests.

## Daily Schedule (macOS `launchd`)

- `make daily-morning` — runs `extractScheduleFromPic` (auto-skips unchanged images via `.processed_images.json`) + `syncDailyReviewGsheet` for yesterday.
- `make daily-evening` — runs `ingestReviewedToMssql` over the last 7 days + `FINAL` payroll refresh.
- `make daily` — runs both phases sequentially.
- To schedule automatically on macOS, copy `ops/launchd/*.plist` to `~/Library/LaunchAgents/`, create `logs/`, and run `launchctl load ~/Library/LaunchAgents/com.thinhduong.hr-attendance.*.plist` *(ensure `/Library/Developer/CommandLineTools/usr/bin/python3` has Full Disk Access in macOS Privacy & Security)*.
