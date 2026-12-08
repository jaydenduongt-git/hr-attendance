# PMK HR Attendance

Attendance schedule extraction (Gemini OCR), daily Google Sheets review sync, and SQL Server payroll calculation pipeline for PMK Foods.

## Structure

- `sql/ddl/` — Idempotent SQL Server table definitions (`001_weekly_pic_extract.sql` .. `004_payroll_prelim_final.sql`)
- `sql/procedures/` — `usp_RefreshAttendancePayroll.sql` and `usp_GetAttendanceReport.sql`
- `sql/reports/` — `final_attendance_payroll.sql`
- `src/common.py` — Shared text normalization, `RunLog` (PostgreSQL `masterRun`), and SQL Server engine helpers
- `src/pic_extract.py` — Weekly schedule image OCR -> `dbo.tbl_weeklyAttendancePicExtract`
- `src/daily_review.py` — Daily schedule review sync -> Google Sheets (`Sheet1`, `Prelim Review`)
- `src/reviewed_to_sql.py` — Reviewed schedule sync -> `dbo.tbl_attendanceSchedDailyApproved` + `FINAL` payroll SP
- `tests/` — Unit tests (`make check`)

## Setup & Verification

1. Copy `.env.example` to `msSQL.env` (or `.env`) and fill in SQL Server, Google Sheets, and Gemini credentials.
2. Install dependencies from `requirements.txt`.
3. Run `make check` to execute `ruff`, `py_compile`, and unit tests.
