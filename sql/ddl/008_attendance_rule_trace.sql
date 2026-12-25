-- 008_attendance_rule_trace.sql
-- Idempotent DDL for per-employee, per-day Business Rule Traceability (BR-01..BR-03).
-- Never JOIN directly onto payroll fact rows (1 employee-day has multiple Rule IDs).

IF OBJECT_ID('dbo.tbl_AttendanceRuleTrace', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.tbl_AttendanceRuleTrace (
        runId          UNIQUEIDENTIFIER NOT NULL,
        runMode        VARCHAR(10)      NOT NULL,
        employeeNum    VARCHAR(50)      NOT NULL,
        attendanceDate DATE             NOT NULL,
        ruleId         VARCHAR(20)      NOT NULL,
        ruleVersion    VARCHAR(20)      NOT NULL CONSTRAINT DF_RuleTrace_Version DEFAULT 'v1.0',
        status         VARCHAR(10)      NOT NULL, -- 'PASS', 'FAIL', 'N/A'
        inputJson      NVARCHAR(MAX)    NULL,
        reason         NVARCHAR(500)    NOT NULL,
        beforeMinutes  INT              NOT NULL CONSTRAINT DF_RuleTrace_Before DEFAULT 0,
        deltaMinutes   INT              NOT NULL CONSTRAINT DF_RuleTrace_Delta  DEFAULT 0,
        afterMinutes   INT              NOT NULL CONSTRAINT DF_RuleTrace_After  DEFAULT 0,
        formula        NVARCHAR(300)    NULL,
        finalMinutes   INT              NOT NULL CONSTRAINT DF_RuleTrace_Final  DEFAULT 0,
        createdDate    DATETIME2(3)     NOT NULL CONSTRAINT DF_RuleTrace_Created DEFAULT SYSDATETIME(),
        CONSTRAINT PK_tbl_AttendanceRuleTrace PRIMARY KEY CLUSTERED
        (
            runId ASC,
            runMode ASC,
            employeeNum ASC,
            attendanceDate ASC,
            ruleId ASC
        ),
        CONSTRAINT CK_RuleTrace_RunMode CHECK (runMode IN ('PRELIM', 'FINAL')),
        CONSTRAINT CK_RuleTrace_Status  CHECK (status IN ('PASS', 'FAIL', 'N/A'))
    );
END;
GO

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID('dbo.tbl_AttendanceRuleTrace')
      AND name = 'IX_RuleTrace_Lookup'
)
BEGIN
    CREATE NONCLUSTERED INDEX IX_RuleTrace_Lookup
        ON dbo.tbl_AttendanceRuleTrace (runMode, attendanceDate, employeeNum, ruleId)
        INCLUDE (status, beforeMinutes, deltaMinutes, afterMinutes, finalMinutes, createdDate);
END;
GO

CREATE OR ALTER VIEW dbo.vw_AttendanceRuleTraceCurrent
AS
WITH LatestPerDay AS (
    SELECT
        t.*,
        DENSE_RANK() OVER (
            PARTITION BY t.runMode, t.employeeNum, t.attendanceDate
            ORDER BY t.createdDate DESC, t.runId DESC
        ) AS rn
    FROM dbo.tbl_AttendanceRuleTrace t
)
SELECT
    runId,
    runMode,
    employeeNum,
    attendanceDate,
    ruleId,
    ruleVersion,
    status,
    inputJson,
    reason,
    beforeMinutes,
    deltaMinutes,
    afterMinutes,
    formula,
    finalMinutes,
    createdDate
FROM LatestPerDay
WHERE rn = 1;
GO
