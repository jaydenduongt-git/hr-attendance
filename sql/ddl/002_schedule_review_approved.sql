-- 002_schedule_review_approved.sql
-- Idempotent DDL for Review and Approved schedule buffer tables with PK/unique constraints.

IF OBJECT_ID('dbo.tbl_attendanceSchedDailyReview', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.tbl_attendanceSchedDailyReview (
        employeeNum VARCHAR(50) NOT NULL,
        employeeName NVARCHAR(255) NULL,
        employeeNickName NVARCHAR(255) NULL,
        attendanceDate DATE NOT NULL,
        dayOfWeek NVARCHAR(50) NULL,
        shiftAssigned VARCHAR(100) NOT NULL,
        shiftStartTime TIME NULL,
        shiftEndTime TIME NULL,
        allowCheckInEarly BIT DEFAULT 0,
        allowCheckOutLate BIT DEFAULT 0,
        approvedBy NVARCHAR(255) NULL,
        reviewedBy NVARCHAR(255) NULL,
        notes NVARCHAR(1000) NULL,
        CONSTRAINT PK_tbl_attendanceSchedDailyReview PRIMARY KEY CLUSTERED
        (
            employeeNum ASC,
            attendanceDate ASC,
            shiftAssigned ASC
        )
    );
END;
GO

IF OBJECT_ID('dbo.tbl_attendanceSchedDailyApproved', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.tbl_attendanceSchedDailyApproved (
        employeeNum VARCHAR(50) NOT NULL,
        employeeName NVARCHAR(255) NULL,
        employeeNickName NVARCHAR(255) NULL,
        attendanceDate DATE NOT NULL,
        dayOfWeek NVARCHAR(50) NULL,
        shiftAssigned VARCHAR(100) NOT NULL,
        shiftStartTime TIME NULL,
        shiftEndTime TIME NULL,
        allowCheckInEarly BIT DEFAULT 0,
        allowCheckOutLate BIT DEFAULT 0,
        approvedBy NVARCHAR(255) NULL,
        reviewedBy NVARCHAR(255) NULL,
        notes NVARCHAR(1000) NULL,
        IsDeleted BIT DEFAULT 0,
        updatedDate DATETIME DEFAULT GETDATE(),
        CONSTRAINT PK_tbl_attendanceSchedDailyApproved PRIMARY KEY CLUSTERED
        (
            employeeNum ASC,
            attendanceDate ASC,
            shiftAssigned ASC
        )
    );
END;
GO
