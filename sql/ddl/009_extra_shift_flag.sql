-- 009_extra_shift_flag.sql
-- Idempotent DDL adding day-level extraShiftFlag (from Google Sheet 'Ca Phát Sinh' = 1)
-- on dbo.tbl_attendanceSchedDailyApproved.

IF COL_LENGTH('dbo.tbl_attendanceSchedDailyApproved', 'extraShiftFlag') IS NULL
BEGIN
    ALTER TABLE dbo.tbl_attendanceSchedDailyApproved
        ADD extraShiftFlag BIT NOT NULL
            CONSTRAINT DF_SchedApproved_ExtraShiftFlag DEFAULT 0;
END;
GO
