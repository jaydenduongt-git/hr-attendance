-- 005_shift_punch_rules.sql
-- SCD Type 2 table storing all shift definitions and expected punch counts
-- ("Số lần chấm ra/vào") synced from the Google Drive 'Ca Lam Viec' workbook.

IF OBJECT_ID('dbo.tbl_ShiftPunchRules', 'U') IS NOT NULL
   AND COL_LENGTH('dbo.tbl_ShiftPunchRules', 'isCurrent') IS NULL
BEGIN
    BEGIN TRAN;
    CREATE TABLE dbo.tbl_ShiftPunchRules_SCD2 (
        ruleId BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        shiftCode VARCHAR(50) NOT NULL,
        rawShiftCode NVARCHAR(50) NOT NULL,
        deptName NVARCHAR(100) NULL,
        roleCode NVARCHAR(50) NULL,
        branchCode NVARCHAR(50) NULL,
        shiftShortName NVARCHAR(50) NULL,
        shiftDescription NVARCHAR(255) NULL,
        shiftStartTime VARCHAR(10) NULL,
        shiftEndTime VARCHAR(10) NULL,
        expectedPunches INT NOT NULL,
        breakMinutes DECIMAL(10,2) NULL,
        paidHours DECIMAL(10,2) NULL,
        notes NVARCHAR(500) NULL,
        rowHash CHAR(64) NOT NULL,
        effectiveFrom DATETIME2 NOT NULL,
        effectiveTo DATETIME2 NULL,
        isCurrent BIT NOT NULL CONSTRAINT DF_tbl_ShiftPunchRules_IsCurrent DEFAULT 1,
        sourceUpdatedDate DATETIME2 NOT NULL CONSTRAINT DF_tbl_ShiftPunchRules_UpdatedDate DEFAULT GETDATE()
    );
    INSERT INTO dbo.tbl_ShiftPunchRules_SCD2 (
        shiftCode, rawShiftCode, expectedPunches, rowHash, effectiveFrom, effectiveTo, isCurrent, sourceUpdatedDate
    )
    SELECT
        shiftCode,
        shiftCode,
        expectedPunches,
        LOWER(CONVERT(CHAR(64), HASHBYTES('SHA2_256', CONCAT(shiftCode, '|', expectedPunches)), 2)),
        GETDATE(),
        NULL,
        1,
        GETDATE()
    FROM dbo.tbl_ShiftPunchRules;
    DROP TABLE dbo.tbl_ShiftPunchRules;
    EXEC sp_rename 'dbo.tbl_ShiftPunchRules_SCD2', 'tbl_ShiftPunchRules';
    COMMIT TRAN;
END;
GO

IF OBJECT_ID('dbo.tbl_ShiftPunchRules', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.tbl_ShiftPunchRules (
        ruleId BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        shiftCode VARCHAR(50) NOT NULL,
        rawShiftCode NVARCHAR(50) NOT NULL,
        deptName NVARCHAR(100) NULL,
        roleCode NVARCHAR(50) NULL,
        branchCode NVARCHAR(50) NULL,
        shiftShortName NVARCHAR(50) NULL,
        shiftDescription NVARCHAR(255) NULL,
        shiftStartTime VARCHAR(10) NULL,
        shiftEndTime VARCHAR(10) NULL,
        expectedPunches INT NOT NULL,
        breakMinutes DECIMAL(10,2) NULL,
        paidHours DECIMAL(10,2) NULL,
        notes NVARCHAR(500) NULL,
        rowHash CHAR(64) NOT NULL,
        effectiveFrom DATETIME2 NOT NULL,
        effectiveTo DATETIME2 NULL,
        isCurrent BIT NOT NULL CONSTRAINT DF_tbl_ShiftPunchRules_IsCurrent DEFAULT 1,
        sourceUpdatedDate DATETIME2 NOT NULL CONSTRAINT DF_tbl_ShiftPunchRules_UpdatedDate DEFAULT GETDATE()
    );
END;
GO

IF COL_LENGTH('dbo.tbl_ShiftPunchRules', 'sourceUpdatedAt') IS NOT NULL
   AND COL_LENGTH('dbo.tbl_ShiftPunchRules', 'sourceUpdatedDate') IS NULL
BEGIN
    EXEC sp_rename 'dbo.tbl_ShiftPunchRules.sourceUpdatedAt', 'sourceUpdatedDate', 'COLUMN';
END;
GO

IF NOT EXISTS (
    SELECT 1
    FROM sys.indexes
    WHERE name = 'UX_tbl_ShiftPunchRules_Current'
      AND object_id = OBJECT_ID('dbo.tbl_ShiftPunchRules')
)
BEGIN
    CREATE UNIQUE INDEX UX_tbl_ShiftPunchRules_Current
        ON dbo.tbl_ShiftPunchRules (shiftCode)
        WHERE isCurrent = 1;
END;
GO
