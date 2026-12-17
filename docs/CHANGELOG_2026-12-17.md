# HR Attendance — Change Log (`2026-12-17`)

> Complete record of code, SQL, Google Sheets, documentation, and live data changes applied on `2026-12-17`.

---

## 1. Code, SQL & Documentation Commits (`hr-attendance`)

| Commit | Summary | Key Files |
|---|---|---|
| `48f9f2a` | Fixed 3-punch `HasNext`/`HasPrev` culling (`clock3_dt > ShiftEndDT` and closer to `NextShiftStartDT`), fixed `expectedPunches = 2` check (`TotalPunches > 2`), guarded `+86400s` rollover against clamping inversions (`<= 57,600s`), tightened `AUTO_10H` to `[00:00, 24:00)`. *(Resolved `PMK00016` Dec 03 `31h` bug and 9 other `22.9h–47.7h` spikes.)* | `sql/procedures/usp_RefreshAttendancePayroll.sql`, `tests/test_attendance.py` |
| `1e8c247` | Restored `IsFixed10hEmp` (`600` min flat rule) for `PMK00018` and `PMK00062`. | `sql/procedures/usp_RefreshAttendancePayroll.sql`, `tests/test_attendance.py` |
| `9c59f91` | Added cross-day `#ShiftEdges` (`±1` day `#NeighborDates`, `attendanceRowId INT NULL`, `<= 600m` neighbor cap) and cross-day `Overlapping Shifts` check to stop `22:00` punch leakage (`PMK00034`, `PMK00010`, `PMK00046`, `PMK00203`). | `sql/procedures/usp_RefreshAttendancePayroll.sql`, `tests/test_attendance.py` |
| `e95bda3` | Documented cross-day sequencing, culling, clamping rollover, and real examples in `Section 3` of the Playbook. | `docs/PLAYBOOK_AND_SOP.md` |
| `99775f9` | Built end-to-end **`Ca Phát Sinh`** pipeline & **pre-shift detached-session guard** (`#EmployeePunches` `LAG`/`LEAD`, `tbl_AttendanceExtraShiftCandidate`, `tbl_AttendanceExtraShiftApproved`, `[Ca Phát Sinh]` in `Prelim Review`, col 14 in `Sheet1`/`Reviewed` with `1` approval & `0`/blank revocation, excluding mid-shift punches from false candidates). | `sql/ddl/007_adhoc_sessions.sql`, `sql/procedures/usp_RefreshAttendancePayroll.sql`, `sql/procedures/usp_GetAttendanceReport.sql`, `src/syncDailyReviewGsheet.py`, `src/ingestReviewedToMssql.py`, `tests/test_attendance.py`, `docs/PLAYBOOK_AND_SOP.md`, `README.md` |
| `ab9bc34` | Wrapped `UNION ALL` in `CTE_SheetRows` inside `syncDailyReviewGsheet.py` so `ORDER BY ... COLLATE Latin1_General_BIN` executes cleanly on SQL Server. | `src/syncDailyReviewGsheet.py` |
| `92d7c35` | Carried `allowCheckInEarly`/`allowCheckOutLate` into `#ShiftEdges` so shifts with `allowCheckOutLate = 1` extend `WindowEnd` to `NextShiftStartDT - 30m` instead of stopping at the 50/50 midpoint. *(Fixed `PMK00152` Dec 07: `4.00h` → `14.27h`.)* | `sql/procedures/usp_RefreshAttendancePayroll.sql`, `tests/test_attendance.py` |
| `8d49fa9` | Formatted `Tổng Công` hour cells to **1 decimal place** (`#,##0.0;(#,##0.0);"-"`) while keeping full-precision underlying formulas. | `src/exportPayrollReport.py` |
| `8a5e6da` | Implemented **Option A (4-punch paid lunch)**: `CTE_Intervals` measures continuous `clock1 → clock4` span (`p2_a = 0`, `p2_r = 0`) without deducting mid-shift break. *(Fixed `PMK00050`, `PMK00165`, `PMK00166` to `8.0h` / `6.0h`.)* | `sql/procedures/usp_RefreshAttendancePayroll.sql`, `docs/PLAYBOOK_AND_SOP.md`, `tests/test_attendance.py` |

---

## 2. Live Database, Google Sheet & Report Outputs
- **SQL Server (`FINAL` refreshed `2026-12-01..2026-12-13`, plus `PRELIM` `2026-12-16`):**
  - Deployed `007_adhoc_sessions.sql`, `usp_RefreshAttendancePayroll.sql`, and `usp_GetAttendanceReport.sql`.
  - Soft-deleted erroneous duplicate shift `scheduleId = 2983` (`PMK00142`, `2026-12-05`, `CN3_XLDH_CA2`) in `dbo.tbl_attendanceSchedDailyApproved` and removed Row `2145` from `Reviewed` tab → `PMK00142` `2026-12-05` now `598` min (`10.0h`, `Paired Punches`).
- **Google Sheet (`REVIEW_SHEET_ID`):** Added column 14 `"Ca Phát Sinh"` to `Sheet1` and `Reviewed`.
- **Generated Workbooks:**
  - `attendance_payroll_2026-12.xlsx` (`896` detail rows, `Tổng Công` 1-decimal format).
  - `hr_discrepancy_report_2026-12.xlsx` (HR comparison report vs. Dec 01–10 live screenshots).
