-- 007_adhoc_sessions.sql
-- Idempotent DDL for ad-hoc / callback extra shift candidates and HR approvals.

IF OBJECT_ID('dbo.tbl_AttendanceExtraShiftCandidate', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.tbl_AttendanceExtraShiftCandidate (
        candidateId INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        employeeNum VARCHAR(50) NOT NULL,
        attendanceDate DATE NOT NULL,
        seq INT NOT NULL,
        clockInDate DATETIME NULL,
        clockOutDate DATETIME NULL,
        candidateMinutes INT NOT NULL DEFAULT 0,
        isPaired BIT NOT NULL DEFAULT 0,
        candidateStatus VARCHAR(30) NOT NULL,
        runMode VARCHAR(10) NOT NULL,
        createdDate DATETIME NOT NULL DEFAULT GETDATE()
    );
    CREATE INDEX IX_tbl_AttendanceExtraShiftCandidate_Lookup
        ON dbo.tbl_AttendanceExtraShiftCandidate (runMode, attendanceDate, employeeNum);
END;
GO

IF OBJECT_ID('dbo.tbl_AttendanceExtraShiftApproved', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.tbl_AttendanceExtraShiftApproved (
        extraShiftId INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        employeeNum VARCHAR(50) NOT NULL,
        employeeName NVARCHAR(255) NULL,
        employeeNickName NVARCHAR(255) NULL,
        attendanceDate DATE NOT NULL,
        startDate DATETIME NOT NULL,
        endDate DATETIME NOT NULL,
        allowCheckInEarly BIT NOT NULL DEFAULT 1,
        allowCheckOutLate BIT NOT NULL DEFAULT 1,
        approvedBy NVARCHAR(255) NULL,
        reviewedBy NVARCHAR(255) NULL,
        notes NVARCHAR(1000) NULL,
        IsDeleted BIT NOT NULL DEFAULT 0,
        updatedDate DATETIME NOT NULL DEFAULT GETDATE(),
        CONSTRAINT UQ_tbl_AttendanceExtraShiftApproved_EmpDateStart
            UNIQUE (employeeNum, attendanceDate, startDate)
    );
END;
GO
