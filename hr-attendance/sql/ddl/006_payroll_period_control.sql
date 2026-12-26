-- 006_payroll_period_control.sql
-- World-class payroll period control, immutable snapshots, append-only audit trail,
-- TRUNCATE FK guards, and DML immutability triggers for Prelim & Final payroll tables.

IF OBJECT_ID('dbo.tbl_AttendancePayrollPeriod', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.tbl_AttendancePayrollPeriod (
        periodMonth DATE NOT NULL PRIMARY KEY,
        periodStatus VARCHAR(20) NOT NULL CONSTRAINT DF_AttendancePayrollPeriod_Status DEFAULT 'OPEN',
        lockVersion INT NOT NULL CONSTRAINT DF_AttendancePayrollPeriod_LockVer DEFAULT 0,
        prelimRowCount INT NULL,
        finalRowCount INT NULL,
        finalManDaySum DECIMAL(12,2) NULL,
        finalChecksum CHAR(64) NULL,
        verifiedBy NVARCHAR(100) NULL,
        verifiedDate DATETIME2 NULL,
        lockedBy NVARCHAR(100) NULL,
        lockedDate DATETIME2 NULL,
        reopenedBy NVARCHAR(100) NULL,
        reopenedDate DATETIME2 NULL,
        reopenReason NVARCHAR(500) NULL,
        createdDate DATETIME2 NOT NULL CONSTRAINT DF_AttendancePayrollPeriod_CreatedDate DEFAULT GETDATE(),
        updatedDate DATETIME2 NOT NULL CONSTRAINT DF_AttendancePayrollPeriod_UpdatedDate DEFAULT GETDATE(),
        CONSTRAINT CK_AttendancePayrollPeriod_FirstOfMonth CHECK (DAY(periodMonth) = 1),
        CONSTRAINT CK_AttendancePayrollPeriod_Status CHECK (periodStatus IN ('OPEN', 'VERIFIED', 'LOCKED', 'REOPENED'))
    );
END;
GO

IF OBJECT_ID('dbo.tbl_AttendancePayrollSnapshot', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.tbl_AttendancePayrollSnapshot (
        snapshotId BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        periodMonth DATE NOT NULL,
        lockVersion INT NOT NULL,
        employeeNum VARCHAR(50) NOT NULL,
        employeeName NVARCHAR(100) NULL,
        employeeNickName NVARCHAR(100) NULL,
        deviceEmployeeCode VARCHAR(50) NULL,
        deptName NVARCHAR(100) NULL,
        title NVARCHAR(100) NULL,
        branch NVARCHAR(100) NULL,
        attendanceDate DATE NOT NULL,
        dayOfWeekName NVARCHAR(20) NULL,
        shiftAssigned VARCHAR(50) NOT NULL,
        shiftStartTime TIME NULL,
        shiftEndTime TIME NULL,
        totalShiftsWorked INT NULL,
        clock1 TIME NULL, clock1Adj TIME NULL,
        clock2 TIME NULL, clock2Adj TIME NULL,
        clock3 TIME NULL, clock3Adj TIME NULL,
        clock4 TIME NULL, clock4Adj TIME NULL,
        clockInLate INT NULL, clockInLateAdj INT NULL,
        clockOutEarly INT NULL, clockOutEarlyAdj INT NULL,
        clockOutLate INT NULL, clockOutLateAdj INT NULL,
        totalWorkingMinutes INT NULL, totalWorkingMinutesAdj INT NULL,
        totalOtMinutes INT NULL, totalOtMinutesAdj INT NULL,
        dayMinutes INT NULL, dayMinutesAdj INT NULL,
        nightMinutes INT NULL, nightMinutesAdj INT NULL,
        totalManDay DECIMAL(10,2) NULL,
        punchStatusFlag VARCHAR(50) NULL,
        rowHash CHAR(64) NOT NULL,
        lockedBy NVARCHAR(100) NOT NULL,
        snapshotDate DATETIME2 NOT NULL CONSTRAINT DF_AttendancePayrollSnapshot_Date DEFAULT GETDATE(),
        CONSTRAINT UX_AttendancePayrollSnapshot_Key UNIQUE (periodMonth, lockVersion, attendanceDate, employeeNum, shiftAssigned)
    );
END;
GO

IF OBJECT_ID('dbo.tbl_AttendancePayrollPeriodAudit', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.tbl_AttendancePayrollPeriodAudit (
        auditId BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        periodMonth DATE NOT NULL,
        eventType VARCHAR(40) NOT NULL,
        runMode VARCHAR(20) NULL,
        actorLogin NVARCHAR(128) NOT NULL CONSTRAINT DF_AttendancePayrollAudit_Actor DEFAULT SUSER_SNAME(),
        reason NVARCHAR(500) NULL,
        details NVARCHAR(MAX) NULL,
        eventDate DATETIME2 NOT NULL CONSTRAINT DF_AttendancePayrollAudit_EventDate DEFAULT GETDATE()
    );
END;
GO

-- Empty FK guard tables: SQL Server TRUNCATE TABLE bypasses triggers,
-- so referencing FKs block accidental TRUNCATE on Prelim, Final, Snapshot, and Audit tables.
IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID('dbo.tbl_AttendancePayrollPrelim') AND (is_primary_key = 1 OR is_unique = 1)
)
BEGIN
    ALTER TABLE dbo.tbl_AttendancePayrollPrelim
        ADD CONSTRAINT UQ_tbl_AttendancePayrollPrelim_Key UNIQUE (attendanceDate, employeeNum, shiftAssigned);
END;
GO

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID('dbo.tbl_AttendancePayrollFinal') AND (is_primary_key = 1 OR is_unique = 1)
)
BEGIN
    ALTER TABLE dbo.tbl_AttendancePayrollFinal
        ADD CONSTRAINT UQ_tbl_AttendancePayrollFinal_Key UNIQUE (attendanceDate, employeeNum, shiftAssigned);
END;
GO

IF OBJECT_ID('dbo.tbl_AttendancePayrollPrelimTruncateGuard', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.tbl_AttendancePayrollPrelimTruncateGuard (
        guardId INT NOT NULL PRIMARY KEY,
        attendanceDate DATE NOT NULL,
        employeeNum VARCHAR(50) NOT NULL,
        shiftAssigned VARCHAR(50) NOT NULL,
        CONSTRAINT FK_PrelimTruncateGuard_Prelim FOREIGN KEY (attendanceDate, employeeNum, shiftAssigned)
            REFERENCES dbo.tbl_AttendancePayrollPrelim (attendanceDate, employeeNum, shiftAssigned)
    );
END;
GO

IF OBJECT_ID('dbo.tbl_AttendancePayrollFinalTruncateGuard', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.tbl_AttendancePayrollFinalTruncateGuard (
        guardId INT NOT NULL PRIMARY KEY,
        attendanceDate DATE NOT NULL,
        employeeNum VARCHAR(50) NOT NULL,
        shiftAssigned VARCHAR(50) NOT NULL,
        CONSTRAINT FK_FinalTruncateGuard_Final FOREIGN KEY (attendanceDate, employeeNum, shiftAssigned)
            REFERENCES dbo.tbl_AttendancePayrollFinal (attendanceDate, employeeNum, shiftAssigned)
    );
END;
GO

IF OBJECT_ID('dbo.tbl_AttendancePayrollSnapshotTruncateGuard', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.tbl_AttendancePayrollSnapshotTruncateGuard (
        guardId INT NOT NULL PRIMARY KEY,
        snapshotId BIGINT NOT NULL,
        CONSTRAINT FK_SnapshotTruncateGuard_Snapshot FOREIGN KEY (snapshotId)
            REFERENCES dbo.tbl_AttendancePayrollSnapshot (snapshotId)
    );
END;
GO

IF OBJECT_ID('dbo.tbl_AttendancePayrollAuditTruncateGuard', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.tbl_AttendancePayrollAuditTruncateGuard (
        guardId INT NOT NULL PRIMARY KEY,
        auditId BIGINT NOT NULL,
        CONSTRAINT FK_AuditTruncateGuard_Audit FOREIGN KEY (auditId)
            REFERENCES dbo.tbl_AttendancePayrollPeriodAudit (auditId)
    );
END;
GO

CREATE OR ALTER TRIGGER dbo.TR_tbl_AttendancePayrollPeriod_StateGuard
ON dbo.tbl_AttendancePayrollPeriod
AFTER UPDATE, DELETE
AS
BEGIN
    SET NOCOUNT ON;

    IF EXISTS (SELECT 1 FROM deleted) AND NOT EXISTS (SELECT 1 FROM inserted)
        THROW 51001, 'Deleting payroll period rows is prohibited.', 1;

    IF EXISTS (
        SELECT 1
        FROM deleted d
        WHERE NOT EXISTS (SELECT 1 FROM inserted i WHERE i.periodMonth = d.periodMonth)
    )
        THROW 51001, 'Mutating periodMonth primary key is prohibited.', 1;

    IF EXISTS (
        SELECT 1
        FROM inserted i
        JOIN deleted d ON d.periodMonth = i.periodMonth
        WHERE d.periodStatus <> i.periodStatus
          AND NOT (
              (d.periodStatus = 'OPEN' AND i.periodStatus = 'VERIFIED')
              OR (d.periodStatus = 'VERIFIED' AND i.periodStatus IN ('LOCKED', 'REOPENED'))
              OR (d.periodStatus = 'LOCKED' AND i.periodStatus = 'REOPENED')
              OR (d.periodStatus = 'REOPENED' AND i.periodStatus = 'VERIFIED')
          )
    )
        THROW 51001, 'Invalid payroll period status transition. Allowed: OPEN->VERIFIED->LOCKED->REOPENED->VERIFIED.', 1;

    IF EXISTS (
        SELECT 1
        FROM inserted i
        JOIN deleted d ON d.periodMonth = i.periodMonth
        WHERE d.periodStatus = 'LOCKED'
          AND i.periodStatus = 'LOCKED'
          AND (
              ISNULL(i.finalChecksum, '') <> ISNULL(d.finalChecksum, '')
              OR i.lockVersion <> d.lockVersion
              OR ISNULL(i.verifiedBy, N'') <> ISNULL(d.verifiedBy, N'')
              OR ISNULL(i.lockedBy, N'') <> ISNULL(d.lockedBy, N'')
          )
    )
        THROW 51001, 'Cannot mutate checksum, lockVersion, or approvers while period is LOCKED.', 1;
END;
GO

CREATE OR ALTER TRIGGER dbo.TR_tbl_AttendancePayrollSnapshot_Immutable
ON dbo.tbl_AttendancePayrollSnapshot
AFTER UPDATE, DELETE
AS
BEGIN
    SET NOCOUNT ON;
    THROW 51002, 'dbo.tbl_AttendancePayrollSnapshot is append-only; updates and deletes are prohibited.', 1;
END;
GO

CREATE OR ALTER TRIGGER dbo.TR_tbl_AttendancePayrollPeriodAudit_Immutable
ON dbo.tbl_AttendancePayrollPeriodAudit
AFTER UPDATE, DELETE
AS
BEGIN
    SET NOCOUNT ON;
    THROW 51005, 'dbo.tbl_AttendancePayrollPeriodAudit is append-only; updates and deletes are prohibited.', 1;
END;
GO

CREATE OR ALTER TRIGGER dbo.TR_tbl_AttendancePayrollPrelim_LockGuard
ON dbo.tbl_AttendancePayrollPrelim
AFTER INSERT, UPDATE, DELETE
AS
BEGIN
    SET NOCOUNT ON;
    IF EXISTS (
        SELECT 1
        FROM (
            SELECT DATEFROMPARTS(YEAR(attendanceDate), MONTH(attendanceDate), 1) AS periodMonth FROM inserted
            UNION
            SELECT DATEFROMPARTS(YEAR(attendanceDate), MONTH(attendanceDate), 1) AS periodMonth FROM deleted
        ) t
        JOIN dbo.tbl_AttendancePayrollPeriod p ON p.periodMonth = t.periodMonth
        WHERE p.periodStatus IN ('VERIFIED', 'LOCKED')
    )
    BEGIN
        THROW 51003, 'Cannot modify dbo.tbl_AttendancePayrollPrelim for a VERIFIED or LOCKED period. Reopen the period first.', 1;
    END;
END;
GO

CREATE OR ALTER TRIGGER dbo.TR_tbl_AttendancePayrollFinal_LockGuard
ON dbo.tbl_AttendancePayrollFinal
AFTER INSERT, UPDATE, DELETE
AS
BEGIN
    SET NOCOUNT ON;
    IF EXISTS (
        SELECT 1
        FROM (
            SELECT DATEFROMPARTS(YEAR(attendanceDate), MONTH(attendanceDate), 1) AS periodMonth FROM inserted
            UNION
            SELECT DATEFROMPARTS(YEAR(attendanceDate), MONTH(attendanceDate), 1) AS periodMonth FROM deleted
        ) t
        JOIN dbo.tbl_AttendancePayrollPeriod p ON p.periodMonth = t.periodMonth
        WHERE p.periodStatus IN ('VERIFIED', 'LOCKED')
    )
    BEGIN
        THROW 51004, 'Cannot modify dbo.tbl_AttendancePayrollFinal for a VERIFIED or LOCKED period. Reopen the period first.', 1;
    END;
END;
GO
