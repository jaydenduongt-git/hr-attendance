-- 011_hr_adjustment_ledger.sql
-- Phase 2: Immutable, append-only HR Adjustment / Override Layer.
-- Preserves 3 independently reconcilable layers WITHOUT EVER touching dbo.CheckInOut (MITA):
--   1. MITA raw evidence       -> dbo.CheckInOut (immutable)
--   2. Effective punches view  -> dbo.vw_CheckInOutEffective (MITA + HR_VIRTUAL - SUPPRESS)
--   3. Payable payroll view    -> dbo.vw_AttendancePayrollPayable (Final + Type C MINUTE_DELTA)
-- All timestamp columns follow the mandatory ...Date naming convention.

IF OBJECT_ID('dbo.tbl_AttendanceAdjustmentRequest', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.tbl_AttendanceAdjustmentRequest (
        adjustmentId BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        idempotencyKey VARCHAR(100) NOT NULL,
        adjType VARCHAR(20) NOT NULL,
        actionCode VARCHAR(20) NOT NULL,
        employeeNum VARCHAR(50) NOT NULL,
        deviceEmployeeCode VARCHAR(50) NULL,
        attendanceDate DATE NOT NULL,
        shiftAssigned VARCHAR(50) NULL,
        targetPeriodMonth DATE NOT NULL,
        postingPeriodMonth DATE NOT NULL,
        reasonCode VARCHAR(40) NOT NULL,
        evidenceRef NVARCHAR(300) NOT NULL,
        -- Optional virtual punch / suppress hash fields (Type B: PUNCH_OVERRIDE)
        virtualPunchDate DATETIME2 NULL,
        suppressedPunchHash CHAR(64) NULL,
        -- Signed minute deltas (Type C: MINUTE_DELTA)
        deltaTotalMinutes INT NOT NULL CONSTRAINT DF_AdjReq_DeltaTotal DEFAULT 0,
        deltaDayMinutes INT NOT NULL CONSTRAINT DF_AdjReq_DeltaDay DEFAULT 0,
        deltaNightMinutes INT NOT NULL CONSTRAINT DF_AdjReq_DeltaNight DEFAULT 0,
        deltaOtMinutes INT NOT NULL CONSTRAINT DF_AdjReq_DeltaOt DEFAULT 0,
        payloadJson NVARCHAR(MAX) NULL,
        supersedesAdjustmentId BIGINT NULL,
        requiresDualApproval BIT NOT NULL CONSTRAINT DF_AdjReq_Dual DEFAULT 0,
        requestedBy NVARCHAR(100) NOT NULL,
        requestedDate DATETIME2 NOT NULL CONSTRAINT DF_AdjReq_RequestedDate DEFAULT GETDATE(),
        CONSTRAINT UX_AdjReq_IdempotencyKey UNIQUE (idempotencyKey),
        CONSTRAINT CK_AdjReq_Type CHECK (adjType IN ('SCHED_FLAG', 'PUNCH_OVERRIDE', 'MINUTE_DELTA')),
        CONSTRAINT CK_AdjReq_Action CHECK (actionCode IN ('ADD', 'SUPPRESS', 'UPDATE', 'DELTA', 'REVERSE')),
        CONSTRAINT CK_AdjReq_TargetFirstOfMonth CHECK (DAY(targetPeriodMonth) = 1),
        CONSTRAINT CK_AdjReq_PostingFirstOfMonth CHECK (DAY(postingPeriodMonth) = 1),
        CONSTRAINT CK_AdjReq_ReasonCode CHECK (reasonCode IN (
            'SCHEDULE_ERROR', 'FLAG_ERROR', 'SHIFT_SWAP', 'OFFSITE_DUTY',
            'DEVICE_FAULT', 'FORGOT_PUNCH',
            'RULE_DEFECT', 'RETRO_CORRECTION', 'DISCIPLINARY', 'FRAUD_CLAWBACK', 'REVERSAL'
        )),
        CONSTRAINT CK_AdjReq_PunchFields CHECK (
            (adjType <> 'PUNCH_OVERRIDE')
            OR (actionCode = 'ADD' AND virtualPunchDate IS NOT NULL)
            OR (actionCode = 'SUPPRESS' AND suppressedPunchHash IS NOT NULL)
            OR (actionCode = 'REVERSE')
        )
    );
END;
GO

IF OBJECT_ID('dbo.tbl_AttendanceAdjustmentEvent', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.tbl_AttendanceAdjustmentEvent (
        eventId BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        adjustmentId BIGINT NOT NULL,
        eventStatus VARCHAR(20) NOT NULL,
        actor NVARCHAR(100) NOT NULL,
        actorRole VARCHAR(30) NULL,
        note NVARCHAR(500) NULL,
        beforeMinutes INT NULL,
        afterMinutes INT NULL,
        deltaMinutes INT NULL,
        eventDate DATETIME2 NOT NULL CONSTRAINT DF_AdjEvt_EventDate DEFAULT GETDATE(),
        CONSTRAINT FK_AdjEvt_Request FOREIGN KEY (adjustmentId)
            REFERENCES dbo.tbl_AttendanceAdjustmentRequest (adjustmentId),
        CONSTRAINT CK_AdjEvt_Status CHECK (
            eventStatus IN ('SUBMITTED', 'APPROVED', 'REJECTED', 'APPLIED', 'REVERSED')
        )
    );
END;
GO

CREATE OR ALTER TRIGGER dbo.TR_tbl_AttendanceAdjustmentRequest_AppendOnly
ON dbo.tbl_AttendanceAdjustmentRequest
INSTEAD OF UPDATE, DELETE
AS
BEGIN
    SET NOCOUNT ON;
    RAISERROR('51110: tbl_AttendanceAdjustmentRequest is immutable append-only. Submit a new request with supersedesAdjustmentId instead.', 16, 1);
END;
GO

CREATE OR ALTER TRIGGER dbo.TR_tbl_AttendanceAdjustmentEvent_AppendOnly
ON dbo.tbl_AttendanceAdjustmentEvent
INSTEAD OF UPDATE, DELETE
AS
BEGIN
    SET NOCOUNT ON;
    RAISERROR('51111: tbl_AttendanceAdjustmentEvent is immutable append-only. Insert a new workflow event instead.', 16, 1);
END;
GO

CREATE OR ALTER VIEW dbo.vw_AttendanceAdjustmentStatus
AS
WITH EventStats AS (
    SELECT
        e.adjustmentId,
        COUNT(DISTINCT CASE WHEN e.eventStatus = 'APPROVED' THEN e.actor END) AS approvalCount,
        MAX(CASE WHEN e.eventStatus = 'APPLIED' THEN 1 ELSE 0 END) AS isApplied,
        MAX(CASE WHEN e.eventStatus = 'REJECTED' THEN 1 ELSE 0 END) AS isRejected,
        MAX(CASE WHEN e.eventStatus = 'REVERSED' THEN 1 ELSE 0 END) AS isReversed,
        MAX(e.eventId) AS latestEventId
    FROM dbo.tbl_AttendanceAdjustmentEvent e
    GROUP BY e.adjustmentId
)
SELECT
    r.adjustmentId,
    r.idempotencyKey,
    r.adjType,
    r.actionCode,
    r.employeeNum,
    r.deviceEmployeeCode,
    r.attendanceDate,
    r.shiftAssigned,
    r.targetPeriodMonth,
    r.postingPeriodMonth,
    r.reasonCode,
    r.evidenceRef,
    r.virtualPunchDate,
    r.suppressedPunchHash,
    r.deltaTotalMinutes,
    r.deltaDayMinutes,
    r.deltaNightMinutes,
    r.deltaOtMinutes,
    r.requiresDualApproval,
    r.requestedBy,
    r.requestedDate,
    r.supersedesAdjustmentId,
    ISNULL(es.approvalCount, 0) AS approvalCount,
    CASE WHEN r.requiresDualApproval = 1 THEN 2 ELSE 1 END AS requiredApprovals,
    le.eventStatus AS latestStatus,
    le.actor AS latestActor,
    le.eventDate AS latestEventDate,
    ISNULL(es.isApplied, 0) AS isApplied,
    ISNULL(es.isRejected, 0) AS isRejected,
    ISNULL(es.isReversed, 0) AS isReversed
FROM dbo.tbl_AttendanceAdjustmentRequest r
LEFT JOIN EventStats es ON es.adjustmentId = r.adjustmentId
LEFT JOIN dbo.tbl_AttendanceAdjustmentEvent le ON le.eventId = es.latestEventId;
GO

CREATE OR ALTER VIEW dbo.vw_CheckInOutEffective
AS
WITH SuppressedHashes AS (
    SELECT DISTINCT s.suppressedPunchHash
    FROM dbo.vw_AttendanceAdjustmentStatus s
    WHERE s.adjType = 'PUNCH_OVERRIDE'
      AND s.actionCode = 'SUPPRESS'
      AND s.isApplied = 1
      AND s.isReversed = 0
      AND s.suppressedPunchHash IS NOT NULL
),
MitaRows AS (
    SELECT
        CAST(cio.MaChamCong AS VARCHAR(50)) AS deviceEmployeeCode,
        cio.GioCham AS punchDate,
        cio.TenMay AS deviceName,
        'MITA' AS punchSource,
        CONVERT(CHAR(64), HASHBYTES('SHA2_256',
            CONCAT(CAST(cio.MaChamCong AS VARCHAR(50)), '|', CONVERT(VARCHAR(19), cio.GioCham, 120), '|', ISNULL(LTRIM(RTRIM(cio.TenMay)), N''))
        ), 2) AS punchHash,
        CAST(NULL AS BIGINT) AS adjustmentId
    FROM dbo.CheckInOut cio
)
SELECT
    m.deviceEmployeeCode,
    m.punchDate,
    m.deviceName,
    m.punchSource,
    m.punchHash,
    m.adjustmentId
FROM MitaRows m
WHERE NOT EXISTS (
    SELECT 1 FROM SuppressedHashes sh WHERE sh.suppressedPunchHash = m.punchHash
)
UNION ALL
SELECT
    s.deviceEmployeeCode,
    CAST(s.virtualPunchDate AS DATETIME) AS punchDate,
    N'HR_VIRTUAL' AS deviceName,
    'HR_VIRTUAL' AS punchSource,
    CONVERT(CHAR(64), HASHBYTES('SHA2_256',
        CONCAT('HR_VIRTUAL|', s.adjustmentId, '|', CONVERT(VARCHAR(19), s.virtualPunchDate, 120))
    ), 2) AS punchHash,
    s.adjustmentId
FROM dbo.vw_AttendanceAdjustmentStatus s
WHERE s.adjType = 'PUNCH_OVERRIDE'
  AND s.actionCode = 'ADD'
  AND s.isApplied = 1
  AND s.isReversed = 0
  AND s.deviceEmployeeCode IS NOT NULL
  AND s.virtualPunchDate IS NOT NULL;
GO

CREATE OR ALTER VIEW dbo.vw_AttendancePayrollPayable
AS
WITH DeltaByEmpMonth AS (
    SELECT
        s.employeeNum,
        s.postingPeriodMonth AS periodMonth,
        COUNT(*) AS adjustmentCount,
        SUM(s.deltaTotalMinutes) AS adjTotalMinutes,
        SUM(s.deltaDayMinutes) AS adjDayMinutes,
        SUM(s.deltaNightMinutes) AS adjNightMinutes,
        SUM(s.deltaOtMinutes) AS adjOtMinutes,
        SUM(CASE WHEN s.targetPeriodMonth <> s.postingPeriodMonth THEN s.deltaTotalMinutes ELSE 0 END) AS retroMinutes
    FROM dbo.vw_AttendanceAdjustmentStatus s
    WHERE s.adjType = 'MINUTE_DELTA'
      AND s.isApplied = 1
      AND s.isReversed = 0
    GROUP BY s.employeeNum, s.postingPeriodMonth
),
BaseByEmpMonth AS (
    SELECT
        f.employeeNum,
        DATEFROMPARTS(YEAR(f.attendanceDate), MONTH(f.attendanceDate), 1) AS periodMonth,
        MAX(f.employeeName) AS employeeName,
        MAX(f.deptName) AS deptName,
        MAX(f.branch) AS branch,
        COUNT(DISTINCT f.attendanceDate) AS workDays,
        SUM(ISNULL(f.totalWorkingMinutesAdj, 0)) AS baseTotalMinutes,
        SUM(ISNULL(f.dayMinutesAdj, 0)) AS baseDayMinutes,
        SUM(ISNULL(f.nightMinutesAdj, 0)) AS baseNightMinutes,
        SUM(ISNULL(f.totalOtMinutesAdj, 0)) AS baseOtMinutes
    FROM dbo.tbl_AttendancePayrollFinal f
    GROUP BY f.employeeNum, DATEFROMPARTS(YEAR(f.attendanceDate), MONTH(f.attendanceDate), 1)
)
SELECT
    COALESCE(b.periodMonth, d.periodMonth) AS periodMonth,
    COALESCE(b.employeeNum, d.employeeNum) AS employeeNum,
    b.employeeName,
    b.deptName,
    b.branch,
    ISNULL(b.workDays, 0) AS workDays,
    ISNULL(b.baseTotalMinutes, 0) AS baseTotalMinutes,
    ISNULL(d.adjTotalMinutes, 0) AS adjTotalMinutes,
    ISNULL(d.retroMinutes, 0) AS retroMinutes,
    ISNULL(b.baseTotalMinutes, 0) + ISNULL(d.adjTotalMinutes, 0) AS payableTotalMinutes,
    ISNULL(b.baseDayMinutes, 0) + ISNULL(d.adjDayMinutes, 0) AS payableDayMinutes,
    ISNULL(b.baseNightMinutes, 0) + ISNULL(d.adjNightMinutes, 0) AS payableNightMinutes,
    ISNULL(b.baseOtMinutes, 0) + ISNULL(d.adjOtMinutes, 0) AS payableOtMinutes,
    ISNULL(d.adjustmentCount, 0) AS appliedAdjustmentCount
FROM BaseByEmpMonth b
FULL OUTER JOIN DeltaByEmpMonth d
  ON d.employeeNum = b.employeeNum
 AND d.periodMonth = b.periodMonth;
GO
