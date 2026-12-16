-- 005_shift_punch_rules.sql
-- Stores expected punch counts ("Số lần chấm ra/vào") per shift code,
-- synced from the Google Drive shift definition workbook.

IF OBJECT_ID('dbo.tbl_ShiftPunchRules', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.tbl_ShiftPunchRules (
        shiftCode VARCHAR(50) NOT NULL PRIMARY KEY,
        expectedPunches INT NOT NULL,
        sourceUpdatedAt DATETIME NOT NULL DEFAULT GETDATE()
    );
END;
GO
