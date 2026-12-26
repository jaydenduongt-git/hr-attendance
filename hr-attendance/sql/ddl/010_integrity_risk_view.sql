-- 010_integrity_risk_view.sql
-- Phase 1: Read-only Fraud, Gaming & Error Detection views mapped directly to PMK's
-- live payroll rules (HEAD 80c0af8), plus append-only risk disposition ledger.
-- Zero modifications to dbo.CheckInOut (MITA raw evidence remains 100% immutable).
-- All timestamp columns follow the mandatory ...Date naming convention.

IF OBJECT_ID('dbo.tbl_AttendanceRiskDisposition', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.tbl_AttendanceRiskDisposition (
        dispositionId BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        employeeNum VARCHAR(50) NOT NULL,
        attendanceDate DATE NOT NULL,
        shiftAssigned VARCHAR(50) NOT NULL,
        signalCodes NVARCHAR(400) NOT NULL,
        dispositionStatus VARCHAR(30) NOT NULL,
        decisionNote NVARCHAR(1000) NOT NULL,
        evidenceRef NVARCHAR(300) NULL,
        decidedBy NVARCHAR(100) NOT NULL,
        decidedDate DATETIME2 NOT NULL CONSTRAINT DF_AttendanceRiskDisp_DecidedDate DEFAULT GETDATE(),
        CONSTRAINT CK_AttendanceRiskDisp_Status CHECK (
            dispositionStatus IN ('CLEARED_LEGIT', 'ERROR_FIXED', 'CONFIRMED_VIOLATION', 'ESCALATED_HR', 'CLAWBACK_OPENED')
        )
    );
END;
GO

CREATE OR ALTER TRIGGER dbo.TR_tbl_AttendanceRiskDisposition_AppendOnly
ON dbo.tbl_AttendanceRiskDisposition
INSTEAD OF UPDATE, DELETE
AS
BEGIN
    SET NOCOUNT ON;
    RAISERROR('51100: tbl_AttendanceRiskDisposition is append-only. Insert a new disposition row instead of updating or deleting.', 16, 1);
END;
GO

CREATE OR ALTER VIEW dbo.vw_AttendanceIntegrityRisk
AS
WITH EmpDayRaw AS (
    SELECT
        p.employeeNum,
        p.deviceEmployeeCode,
        p.attendanceDate,
        COUNT(c.ID) AS rawPunchCount,
        MIN(c.GioCham) AS firstRawDT,
        MAX(c.GioCham) AS lastRawDT,
        CASE WHEN COUNT(c.ID) >= 2 THEN DATEDIFF(MINUTE, MIN(c.GioCham), MAX(c.GioCham)) ELSE 0 END AS rawSpanMin,
        COUNT(DISTINCT NULLIF(LTRIM(RTRIM(c.TenMay)), N'')) AS distinctDeviceCount,
        MAX(CASE WHEN c.prev_dt IS NOT NULL
                  AND DATEDIFF(SECOND, c.prev_dt, c.GioCham) BETWEEN 901 AND 1080
                 THEN 1 ELSE 0 END) AS hasDebounceEdge,
        MAX(CASE WHEN c.prev_dt IS NOT NULL
                  AND NULLIF(LTRIM(RTRIM(c.TenMay)), N'') IS NOT NULL
                  AND NULLIF(LTRIM(RTRIM(c.prev_dev)), N'') IS NOT NULL
                  AND LTRIM(RTRIM(c.TenMay)) <> LTRIM(RTRIM(c.prev_dev))
                  AND DATEDIFF(SECOND, c.prev_dt, c.GioCham) BETWEEN 0 AND 300
                 THEN 1 ELSE 0 END) AS hasDeviceVelocity,
        MAX(CASE WHEN c.prev_dt IS NOT NULL
                  AND DATEDIFF(SECOND, c.prev_dt, c.GioCham) BETWEEN 120 AND 1800
                 THEN 1 ELSE 0 END) AS hasShortExtraGap
    FROM (
        SELECT DISTINCT employeeNum, deviceEmployeeCode, attendanceDate
        FROM dbo.tbl_AttendancePayrollFinal
    ) p
    LEFT JOIN (
        SELECT
            CAST(cio.MaChamCong AS VARCHAR(50)) AS deviceCode,
            CAST(cio.GioCham AS DATE) AS punchDate,
            cio.ID,
            cio.GioCham,
            cio.TenMay,
            LAG(cio.GioCham) OVER (PARTITION BY cio.MaChamCong, CAST(cio.GioCham AS DATE) ORDER BY cio.GioCham, cio.ID) AS prev_dt,
            LAG(cio.TenMay) OVER (PARTITION BY cio.MaChamCong, CAST(cio.GioCham AS DATE) ORDER BY cio.GioCham, cio.ID) AS prev_dev
        FROM dbo.CheckInOut cio
    ) c
      ON c.deviceCode = p.deviceEmployeeCode
     AND c.punchDate = p.attendanceDate
    GROUP BY p.employeeNum, p.deviceEmployeeCode, p.attendanceDate
),
CoPunchDay AS (
    SELECT DISTINCT
        CAST(a.MaChamCong AS VARCHAR(50)) AS deviceCode,
        CAST(a.GioCham AS DATE) AS punchDate
    FROM dbo.CheckInOut a
    INNER JOIN dbo.CheckInOut b
      ON b.TenMay = a.TenMay
     AND NULLIF(LTRIM(RTRIM(a.TenMay)), N'') IS NOT NULL
     AND b.MaChamCong <> a.MaChamCong
     AND CAST(b.GioCham AS DATE) = CAST(a.GioCham AS DATE)
     AND ABS(DATEDIFF(SECOND, a.GioCham, b.GioCham)) <= 10
),
RuleFlags AS (
    SELECT
        t.employeeNum,
        t.attendanceDate,
        MAX(CASE WHEN t.ruleId = 'BR-00.1' AND t.status = 'FAIL' THEN 1 ELSE 0 END) AS br001Fail,
        MAX(CASE WHEN t.ruleId = 'BR-00.2' AND t.status = 'FAIL' THEN 1 ELSE 0 END) AS br002Fail,
        MAX(CASE WHEN t.ruleId = 'BR-01.3' AND t.status = 'PASS' THEN 1 ELSE 0 END) AS br013Bridge
    FROM dbo.vw_AttendanceRuleTraceCurrent t
    GROUP BY t.employeeNum, t.attendanceDate
),
ManualOverrideDay AS (
    SELECT
        a.employeeNum,
        a.attendanceDate,
        COUNT(*) AS manualExtraCount
    FROM dbo.tbl_AttendanceExtraShiftApproved a
    WHERE ISNULL(a.IsDeleted, 0) = 0
    GROUP BY a.employeeNum, a.attendanceDate
),
SchedFlags AS (
    SELECT
        s.employeeNum,
        s.attendanceDate,
        s.shiftAssigned,
        MAX(ISNULL(s.allowCheckInEarly, 0)) AS allowEarly,
        MAX(ISNULL(s.allowCheckOutLate, 0)) AS allowLate
    FROM dbo.tbl_attendanceSchedDailyApproved s
    WHERE ISNULL(s.IsDeleted, 0) = 0
    GROUP BY s.employeeNum, s.attendanceDate, s.shiftAssigned
),
BaseSignals AS (
    SELECT
        f.employeeNum,
        f.employeeName,
        f.deptName,
        f.branch,
        f.attendanceDate,
        f.shiftAssigned,
        f.shiftStartTime,
        f.shiftEndTime,
        f.punchStatusFlag,
        ISNULL(sf.allowEarly, 0) AS allowEarly,
        ISNULL(sf.allowLate, 0) AS allowLate,
        ISNULL(r.rawPunchCount, 0) AS rawPunchCount,
        ISNULL(r.rawSpanMin, 0) AS rawSpanMin,
        ISNULL(r.distinctDeviceCount, 0) AS distinctDeviceCount,
        ISNULL(f.totalWorkingMinutesAdj, 0) AS paidMin,
        ISNULL(f.totalOtMinutesAdj, 0) AS paidOtMin,
        ISNULL(mo.manualExtraCount, 0) AS manualExtraCount,
        -- Fraud / Gaming signals
        CASE WHEN f.shiftAssigned LIKE '%TX%'
              AND f.employeeNum NOT IN ('PMK00018', 'PMK00062')
              AND ISNULL(r.rawPunchCount, 0) IN (4, 5)
              AND ISNULL(f.totalWorkingMinutesAdj, 0) >= 600
              AND (ISNULL(r.rawSpanMin, 0) < 450 OR ISNULL(r.hasShortExtraGap, 0) = 1)
             THEN 1 ELSE 0 END AS sig_tx_punch_padding,
        CASE WHEN ISNULL(r.hasDebounceEdge, 0) = 1 THEN 1 ELSE 0 END AS sig_debounce_edge,
        CASE WHEN ISNULL(r.hasDeviceVelocity, 0) = 1 THEN 1 ELSE 0 END AS sig_device_velocity,
        CASE WHEN cp.deviceCode IS NOT NULL THEN 1 ELSE 0 END AS sig_co_punch_pair,
        CASE WHEN ISNULL(sf.allowLate, 0) = 0
              AND f.shiftEndTime IS NOT NULL
              AND r.lastRawDT IS NOT NULL
              AND f.shiftEndTime > f.shiftStartTime
              AND DATEDIFF(MINUTE,
                    DATEADD(SECOND, DATEDIFF(SECOND, '00:00:00', f.shiftEndTime), CAST(f.attendanceDate AS DATETIME)),
                    r.lastRawDT) > 60
             THEN 1 ELSE 0 END AS sig_out_cap_pressure,
        CASE WHEN ISNULL(rf.br013Bridge, 0) = 1 THEN 1 ELSE 0 END AS sig_lunch_bridge,
        CASE WHEN f.employeeNum IN ('PMK00018', 'PMK00062')
              AND ISNULL(f.totalWorkingMinutesAdj, 0) >= 600
              AND (ISNULL(r.rawPunchCount, 0) <= 1 OR ISNULL(r.rawSpanMin, 0) < 240)
             THEN 1 ELSE 0 END AS sig_fixed10h_thin,
        CASE WHEN ISNULL(mo.manualExtraCount, 0) > 0 OR f.shiftAssigned LIKE 'PHAT_SINH%' THEN 1 ELSE 0 END AS sig_manual_override,
        CASE WHEN ISNULL(sf.allowEarly, 0) = 1
              AND f.shiftStartTime IS NOT NULL
              AND r.firstRawDT IS NOT NULL
              AND DATEDIFF(MINUTE, r.firstRawDT,
                    DATEADD(SECOND, DATEDIFF(SECOND, '00:00:00', f.shiftStartTime), CAST(f.attendanceDate AS DATETIME))) >= 60
             THEN 1 ELSE 0 END AS sig_early_spike,
        -- Error / Data-quality signals
        CASE WHEN ISNULL(rf.br001Fail, 0) = 1 THEN 1 ELSE 0 END AS sig_zero_pay_trap,
        CASE WHEN ISNULL(rf.br002Fail, 0) = 1
               OR f.punchStatusFlag IN ('Excess Punches', 'Missed Clock In', 'Missed Clock Out', 'Missed Final Clock Out', 'Overlapping Shifts', '> 2 Shifts')
               OR (ISNULL(r.rawPunchCount, 0) = 0 AND ISNULL(f.totalWorkingMinutesAdj, 0) > 0)
             THEN 1 ELSE 0 END AS sig_punch_error,
        r.firstRawDT,
        r.lastRawDT
    FROM dbo.tbl_AttendancePayrollFinal f
    LEFT JOIN EmpDayRaw r
      ON r.employeeNum = f.employeeNum
     AND r.attendanceDate = f.attendanceDate
    LEFT JOIN CoPunchDay cp
      ON cp.deviceCode = f.deviceEmployeeCode
     AND cp.punchDate = f.attendanceDate
    LEFT JOIN RuleFlags rf
      ON rf.employeeNum = f.employeeNum
     AND rf.attendanceDate = f.attendanceDate
    LEFT JOIN ManualOverrideDay mo
      ON mo.employeeNum = f.employeeNum
     AND mo.attendanceDate = f.attendanceDate
    LEFT JOIN SchedFlags sf
      ON sf.employeeNum = f.employeeNum
     AND sf.attendanceDate = f.attendanceDate
     AND sf.shiftAssigned = f.shiftAssigned
),
Scored AS (
    SELECT
        b.*,
        CASE WHEN (b.sig_tx_punch_padding * 30
                 + b.sig_debounce_edge * 15
                 + b.sig_device_velocity * 35
                 + b.sig_co_punch_pair * 20
                 + b.sig_out_cap_pressure * 10
                 + b.sig_lunch_bridge * 15
                 + b.sig_fixed10h_thin * 30
                 + b.sig_early_spike * 20
                 + b.sig_zero_pay_trap * 25
                 + b.sig_punch_error * 20) > 100
             THEN 100
             ELSE (b.sig_tx_punch_padding * 30
                 + b.sig_debounce_edge * 15
                 + b.sig_device_velocity * 35
                 + b.sig_co_punch_pair * 20
                 + b.sig_out_cap_pressure * 10
                 + b.sig_lunch_bridge * 15
                 + b.sig_fixed10h_thin * 30
                 + b.sig_early_spike * 20
                 + b.sig_zero_pay_trap * 25
                 + b.sig_punch_error * 20)
        END AS riskScore,
        STUFF(
            CASE WHEN b.sig_tx_punch_padding = 1 THEN ',TX_PUNCH_PADDING' ELSE '' END +
            CASE WHEN b.sig_debounce_edge = 1 THEN ',DEBOUNCE_EDGE' ELSE '' END +
            CASE WHEN b.sig_device_velocity = 1 THEN ',DEVICE_VELOCITY' ELSE '' END +
            CASE WHEN b.sig_co_punch_pair = 1 THEN ',CO_PUNCH_PAIR' ELSE '' END +
            CASE WHEN b.sig_out_cap_pressure = 1 THEN ',OUT_CAP_PRESSURE' ELSE '' END +
            CASE WHEN b.sig_lunch_bridge = 1 THEN ',LUNCH_BRIDGE' ELSE '' END +
            CASE WHEN b.sig_fixed10h_thin = 1 THEN ',FIXED10H_THIN' ELSE '' END +
            CASE WHEN b.sig_manual_override = 1 THEN ',MANUAL_OVERRIDE' ELSE '' END +
            CASE WHEN b.sig_early_spike = 1 THEN ',EARLY_SPIKE' ELSE '' END +
            CASE WHEN b.sig_zero_pay_trap = 1 THEN ',ZERO_PAY_TRAP' ELSE '' END +
            CASE WHEN b.sig_punch_error = 1 THEN ',BR002_EXCESS_OR_MISSING' ELSE '' END,
            1, 1, ''
        ) AS signalCodes
    FROM BaseSignals b
)
SELECT
    s.employeeNum,
    s.employeeName,
    s.deptName,
    s.branch,
    s.attendanceDate,
    s.shiftAssigned,
    s.shiftStartTime,
    s.shiftEndTime,
    s.punchStatusFlag,
    s.allowEarly,
    s.allowLate,
    s.rawPunchCount,
    s.rawSpanMin,
    s.distinctDeviceCount,
    s.paidMin,
    s.paidOtMin,
    CASE WHEN s.paidMin > s.rawSpanMin THEN s.paidMin - s.rawSpanMin ELSE 0 END AS estimatedBenefitMin,
    s.riskScore,
    CASE WHEN s.riskScore >= 60 THEN 'HIGH'
         WHEN s.riskScore >= 30 THEN 'MED'
         WHEN s.riskScore > 0 THEN 'LOW'
         ELSE 'NONE' END AS riskTier,
    CASE WHEN (s.sig_tx_punch_padding + s.sig_debounce_edge + s.sig_device_velocity + s.sig_co_punch_pair + s.sig_early_spike + s.sig_lunch_bridge) > 0
         THEN 'FRAUD_REVIEW'
         WHEN s.sig_fixed10h_thin = 1 THEN 'POLICY_REVIEW'
         WHEN (s.sig_zero_pay_trap + s.sig_punch_error) > 0 THEN 'ERROR'
         ELSE 'CLEAN' END AS riskClass,
    s.signalCodes,
    CONCAT(
        '{"firstRaw":"', ISNULL(CONVERT(VARCHAR(19), s.firstRawDT, 120), ''),
        '","lastRaw":"', ISNULL(CONVERT(VARCHAR(19), s.lastRawDT, 120), ''),
        '","rawCount":', s.rawPunchCount,
        ',"rawSpanMin":', s.rawSpanMin,
        ',"devices":', s.distinctDeviceCount,
        ',"paidMin":', s.paidMin, '}'
    ) AS evidenceJson,
    disp.dispositionStatus,
    disp.decidedBy AS dispositionBy,
    disp.decidedDate AS dispositionDate
FROM Scored s
OUTER APPLY (
    SELECT TOP 1 d.dispositionStatus, d.decidedBy, d.decidedDate
    FROM dbo.tbl_AttendanceRiskDisposition d
    WHERE d.employeeNum = s.employeeNum
      AND d.attendanceDate = s.attendanceDate
      AND d.shiftAssigned = s.shiftAssigned
    ORDER BY d.dispositionId DESC
) disp
WHERE s.riskScore > 0;
GO

CREATE OR ALTER VIEW dbo.vw_AttendanceIntegrityRisk30d
AS
WITH Anchor AS (
    SELECT MAX(attendanceDate) AS asOfDate
    FROM dbo.tbl_AttendancePayrollFinal
),
Eligible30 AS (
    SELECT
        f.employeeNum,
        COUNT(DISTINCT f.attendanceDate) AS eligibleWorkdays30d,
        MAX(f.employeeName) AS employeeName,
        MAX(f.deptName) AS deptName,
        MAX(f.branch) AS branch
    FROM dbo.tbl_AttendancePayrollFinal f
    CROSS JOIN Anchor a
    WHERE f.attendanceDate BETWEEN DATEADD(DAY, -29, a.asOfDate) AND a.asOfDate
    GROUP BY f.employeeNum
),
Risk30 AS (
    SELECT
        r.employeeNum,
        COUNT(DISTINCT r.attendanceDate) AS flaggedDays30d,
        COUNT(*) AS flaggedRows30d,
        SUM(CASE WHEN r.riskTier = 'HIGH' THEN 1 ELSE 0 END) AS highRows30d,
        SUM(CASE WHEN r.riskClass = 'FRAUD_REVIEW' THEN 1 ELSE 0 END) AS fraudReviewRows30d,
        SUM(CASE WHEN r.riskClass = 'ERROR' THEN 1 ELSE 0 END) AS errorRows30d,
        SUM(CASE WHEN r.riskTier = 'HIGH' AND r.dispositionStatus IS NULL THEN 1 ELSE 0 END) AS unresolvedHighRows30d,
        SUM(r.estimatedBenefitMin) AS totalEstimatedBenefitMin30d,
        MAX(r.riskScore) AS maxRiskScore30d
    FROM dbo.vw_AttendanceIntegrityRisk r
    CROSS JOIN Anchor a
    WHERE r.attendanceDate BETWEEN DATEADD(DAY, -29, a.asOfDate) AND a.asOfDate
    GROUP BY r.employeeNum
)
SELECT
    e.employeeNum,
    e.employeeName,
    e.deptName,
    e.branch,
    a.asOfDate,
    e.eligibleWorkdays30d,
    ISNULL(r.flaggedDays30d, 0) AS flaggedDays30d,
    CAST(ROUND(100.0 * ISNULL(r.flaggedDays30d, 0) / NULLIF(e.eligibleWorkdays30d, 0), 1) AS DECIMAL(5,1)) AS flaggedDayPct30d,
    ISNULL(r.highRows30d, 0) AS highRows30d,
    ISNULL(r.fraudReviewRows30d, 0) AS fraudReviewRows30d,
    ISNULL(r.errorRows30d, 0) AS errorRows30d,
    ISNULL(r.unresolvedHighRows30d, 0) AS unresolvedHighRows30d,
    ISNULL(r.totalEstimatedBenefitMin30d, 0) AS totalEstimatedBenefitMin30d,
    ISNULL(r.maxRiskScore30d, 0) AS maxRiskScore30d,
    CASE
        WHEN ISNULL(r.highRows30d, 0) >= 2 AND ISNULL(r.fraudReviewRows30d, 0) >= 2 THEN 'P1_ESCALATE'
        WHEN ISNULL(r.flaggedDays30d, 0) >= 3
             AND (1.0 * ISNULL(r.flaggedDays30d, 0) / NULLIF(e.eligibleWorkdays30d, 0)) >= 0.20 THEN 'P2_PATTERN'
        WHEN ISNULL(r.flaggedRows30d, 0) > 0 THEN 'P3_ISOLATED'
        ELSE 'CLEAN'
    END AS escalationTier30d
FROM Eligible30 e
CROSS JOIN Anchor a
LEFT JOIN Risk30 r ON r.employeeNum = e.employeeNum
WHERE ISNULL(r.flaggedRows30d, 0) > 0;
GO
