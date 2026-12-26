-- 003_analytics_and_fraud_views.sql
-- Week 3b: Excel-Parity Summary Views & Fast Indexed Fraud Protection Views (PostgreSQL 18).
-- Single schema hr, quoted camelCase vw* prefix (zero underscores), ...Date timestamps.
-- Zero modifications to hr."corePunch" (raw MITA evidence stays 100% immutable).
-- NOTE: compose.yaml initdb.d only runs on an empty volume; apply explicitly with psql -f.

-- Covering index for fast CO_PUNCH_PAIR (<=10s same deviceName, different badge) without timeout.
CREATE INDEX IF NOT EXISTS "idxCorePunchDeviceDate"
    ON hr."corePunch" ("deviceName", "punchDate")
    INCLUDE ("deviceEmployeeCode");

-- 1. Branch Dashboard Summary (matches attendance_payroll Excel "Dashboard" tab, non-DEMO)
-- Legitimate "4 Punches" shifts are NOT counted as exceptions.
CREATE OR REPLACE VIEW hr."vwBranchSummary" AS
SELECT
    COALESCE(b."branchCode", 'UNASSIGNED') AS "branchCode",
    COALESCE(b."branchName", 'Chưa phân chi nhánh') AS "branchName",
    COUNT(DISTINCT p."employeeId")::INTEGER AS "employeeCount",
    COUNT(*)::INTEGER AS "shiftCount",
    ROUND(COALESCE(SUM(p."totalManDay"), 0), 2) AS "totalManDay",
    ROUND(COALESCE(SUM(p."totalWorkingMin"), 0) / 60.0, 2) AS "workedHours",
    ROUND(COALESCE(SUM(p."dayMin"), 0) / 60.0, 2) AS "dayHours",
    ROUND(COALESCE(SUM(p."nightMin"), 0) / 60.0, 2) AS "nightHours",
    ROUND(COALESCE(SUM(p."otMin"), 0) / 60.0, 2) AS "otHours",
    SUM(
        CASE
            WHEN p."punchStatusFlag" IN (
                'Excess Punches', 'No Punch', 'Missed Clock In',
                'Missed Clock Out', 'Missed Final Clock Out',
                'Overlapping Shifts', '> 2 Shifts'
            ) THEN 1 ELSE 0
        END
    )::INTEGER AS "exceptionCount",
    MAX(p."calculatedDate") AS "latestCalculatedDate"
FROM hr."corePayrollFinal" p
JOIN hr."coreEmployee" e ON e."employeeId" = p."employeeId"
LEFT JOIN hr."coreBranch" b ON b."branchId" = e."branchId"
WHERE e."employeeCode" NOT LIKE 'DEMO%'
GROUP BY COALESCE(b."branchCode", 'UNASSIGNED'), COALESCE(b."branchName", 'Chưa phân chi nhánh');

-- 2. Employee Payroll Summary (matches Excel "Summary by Employee" tab)
CREATE OR REPLACE VIEW hr."vwEmployeeSummary" AS
SELECT
    e."employeeCode",
    e."displayName",
    COALESCE(b."branchCode", '—') AS "branchCode",
    COALESCE(e."deptName", '—') AS "deptName",
    COUNT(*)::INTEGER AS "shiftCount",
    COUNT(DISTINCT p."attendanceDate")::INTEGER AS "workdayCount",
    COALESCE(SUM(p."totalWorkingMin"), 0)::INTEGER AS "totalWorkingMin",
    COALESCE(SUM(p."dayMin"), 0)::INTEGER AS "dayMin",
    COALESCE(SUM(p."nightMin"), 0)::INTEGER AS "nightMin",
    COALESCE(SUM(p."otMin"), 0)::INTEGER AS "otMin",
    ROUND(COALESCE(SUM(p."totalManDay"), 0), 2) AS "totalManDay",
    SUM(
        CASE
            WHEN p."punchStatusFlag" IN (
                'Excess Punches', 'No Punch', 'Missed Clock In',
                'Missed Clock Out', 'Missed Final Clock Out',
                'Overlapping Shifts', '> 2 Shifts'
            ) THEN 1 ELSE 0
        END
    )::INTEGER AS "exceptionCount",
    CASE WHEN e."employeeCode" LIKE 'DEMO%' THEN 'DEMO' ELSE 'PAYROLL' END AS "dataKind",
    MAX(p."calculatedDate") AS "latestCalculatedDate"
FROM hr."corePayrollFinal" p
JOIN hr."coreEmployee" e ON e."employeeId" = p."employeeId"
LEFT JOIN hr."coreBranch" b ON b."branchId" = e."branchId"
GROUP BY
    e."employeeCode",
    e."displayName",
    COALESCE(b."branchCode", '—'),
    COALESCE(e."deptName", '—'),
    CASE WHEN e."employeeCode" LIKE 'DEMO%' THEN 'DEMO' ELSE 'PAYROLL' END;

-- 3. Fraud / Integrity Review Signals (PG 18 port of computable subset of 010_integrity_risk_view.sql)
-- Coverage note (honest, zero fake signals):
--   COMPUTABLE NOW:  DEVICE_VELOCITY (+35), TX_PUNCH_PADDING (+30), FIXED10H_THIN (+30),
--                    CO_PUNCH_PAIR (+20), BR002_EXCESS_OR_MISSING (+20), DEBOUNCE_EDGE (+15)
--   UNAVAILABLE YET: LUNCH_BRIDGE, ZERO_PAY_TRAP, OUT_CAP_PRESSURE, EARLY_SPIKE,
--                    MANUAL_OVERRIDE, disposition ledger (reported as partialCoverage = TRUE).
CREATE OR REPLACE VIEW hr."vwFraudSignals" AS
WITH PunchOrdered AS (
    SELECT
        c."deviceEmployeeCode",
        (c."punchDate" AT TIME ZONE 'Asia/Ho_Chi_Minh')::DATE AS "localDate",
        c."punchId",
        c."punchDate",
        NULLIF(BTRIM(COALESCE(c."deviceName", '')), '') AS "deviceName",
        LAG(c."punchDate") OVER (
            PARTITION BY c."deviceEmployeeCode", (c."punchDate" AT TIME ZONE 'Asia/Ho_Chi_Minh')::DATE
            ORDER BY c."punchDate", c."punchId"
        ) AS "prevPunchDate",
        LAG(NULLIF(BTRIM(COALESCE(c."deviceName", '')), '')) OVER (
            PARTITION BY c."deviceEmployeeCode", (c."punchDate" AT TIME ZONE 'Asia/Ho_Chi_Minh')::DATE
            ORDER BY c."punchDate", c."punchId"
        ) AS "prevDeviceName",
        EXISTS (
            SELECT 1
            FROM hr."corePunch" b
            WHERE NULLIF(BTRIM(COALESCE(c."deviceName", '')), '') IS NOT NULL
              AND b."deviceName" = c."deviceName"
              AND b."deviceEmployeeCode" <> c."deviceEmployeeCode"
              AND b."deviceEmployeeCode" NOT LIKE '900%'
              AND b."punchSource" = 'MITA'
              AND b."punchDate" BETWEEN (c."punchDate" - INTERVAL '10 seconds')
                                    AND (c."punchDate" + INTERVAL '10 seconds')
        ) AS "isCoPunchPair"
    FROM hr."corePunch" c
    WHERE c."punchSource" = 'MITA'
      AND c."deviceEmployeeCode" NOT LIKE '900%'
),
EmpDayRaw AS (
    SELECT
        "deviceEmployeeCode",
        "localDate",
        COUNT(*)::INTEGER AS "rawPunchCount",
        MIN("punchDate") AS "firstRawDate",
        MAX("punchDate") AS "lastRawDate",
        CASE
            WHEN COUNT(*) >= 2 THEN
                (EXTRACT(EPOCH FROM (DATE_TRUNC('minute', MAX("punchDate")) - DATE_TRUNC('minute', MIN("punchDate")))) / 60)::INTEGER
            ELSE 0
        END AS "rawSpanMin",
        COUNT(DISTINCT "deviceName")::INTEGER AS "distinctDeviceCount",
        BOOL_OR(
            "prevPunchDate" IS NOT NULL
            AND EXTRACT(EPOCH FROM ("punchDate" - "prevPunchDate")) BETWEEN 901 AND 1080
        ) AS "hasDebounceEdge",
        BOOL_OR(
            "prevPunchDate" IS NOT NULL
            AND "deviceName" IS NOT NULL
            AND "prevDeviceName" IS NOT NULL
            AND "deviceName" <> "prevDeviceName"
            AND EXTRACT(EPOCH FROM ("punchDate" - "prevPunchDate")) BETWEEN 0 AND 300
        ) AS "hasDeviceVelocity",
        BOOL_OR(
            "prevPunchDate" IS NOT NULL
            AND EXTRACT(EPOCH FROM ("punchDate" - "prevPunchDate")) BETWEEN 120 AND 1800
        ) AS "hasShortExtraGap",
        BOOL_OR("isCoPunchPair") AS "hasCoPunchPair"
    FROM PunchOrdered
    GROUP BY "deviceEmployeeCode", "localDate"
),
BaseSignals AS (
    SELECT
        p."payrollFinalId" AS "signalRowId",
        e."employeeCode",
        e."displayName",
        COALESCE(b."branchCode", '—') AS "branchCode",
        COALESCE(e."deptName", '—') AS "deptName",
        p."attendanceDate",
        p."shiftCode",
        p."punchStatusFlag",
        COALESCE(r."rawPunchCount", 0) AS "rawPunchCount",
        COALESCE(r."rawSpanMin", 0) AS "rawSpanMin",
        COALESCE(r."distinctDeviceCount", 0) AS "distinctDeviceCount",
        p."totalWorkingMin" AS "paidMin",
        p."otMin" AS "paidOtMin",
        CASE
            WHEN p."shiftCode" ILIKE '%TX%'
             AND e."employeeCode" NOT IN ('PMK00018', 'PMK00062')
             AND COALESCE(r."rawPunchCount", 0) IN (4, 5)
             AND p."totalWorkingMin" >= 600
             AND (COALESCE(r."rawSpanMin", 0) < 450 OR COALESCE(r."hasShortExtraGap", FALSE))
            THEN 1 ELSE 0
        END AS "sigTxPunchPadding",
        CASE WHEN COALESCE(r."hasDebounceEdge", FALSE) THEN 1 ELSE 0 END AS "sigDebounceEdge",
        CASE WHEN COALESCE(r."hasDeviceVelocity", FALSE) THEN 1 ELSE 0 END AS "sigDeviceVelocity",
        CASE WHEN COALESCE(r."hasCoPunchPair", FALSE) THEN 1 ELSE 0 END AS "sigCoPunchPair",
        CASE
            WHEN e."employeeCode" IN ('PMK00018', 'PMK00062')
             AND p."totalWorkingMin" >= 600
             AND (
                 e."deviceEmployeeCode" IS NOT NULL
                 AND (COALESCE(r."rawPunchCount", 0) <= 1 OR COALESCE(r."rawSpanMin", 0) < 240)
             )
            THEN 1 ELSE 0
        END AS "sigFixed10hThin",
        CASE
            WHEN p."punchStatusFlag" IN (
                'Excess Punches', 'Missed Clock In', 'Missed Clock Out',
                'Missed Final Clock Out', 'Overlapping Shifts', '> 2 Shifts'
            )
              OR (
                  e."deviceEmployeeCode" IS NOT NULL
                  AND COALESCE(r."rawPunchCount", 0) = 0
                  AND p."totalWorkingMin" > 0
              )
            THEN 1 ELSE 0
        END AS "sigPunchError",
        r."firstRawDate",
        r."lastRawDate"
    FROM hr."corePayrollFinal" p
    JOIN hr."coreEmployee" e ON e."employeeId" = p."employeeId"
    LEFT JOIN hr."coreBranch" b ON b."branchId" = e."branchId"
    LEFT JOIN EmpDayRaw r
      ON r."deviceEmployeeCode" = e."deviceEmployeeCode"
     AND r."localDate" = p."attendanceDate"
    WHERE e."employeeCode" NOT LIKE 'DEMO%'
),
Scored AS (
    SELECT
        bs.*,
        LEAST(
            100,
            bs."sigTxPunchPadding" * 30
            + bs."sigDebounceEdge" * 15
            + bs."sigDeviceVelocity" * 35
            + bs."sigCoPunchPair" * 20
            + bs."sigFixed10hThin" * 30
            + bs."sigPunchError" * 20
        )::INTEGER AS "riskScore",
        ARRAY_TO_STRING(
            ARRAY_REMOVE(ARRAY[
                CASE WHEN bs."sigTxPunchPadding" = 1 THEN 'TX_PUNCH_PADDING' END,
                CASE WHEN bs."sigDebounceEdge" = 1 THEN 'DEBOUNCE_EDGE' END,
                CASE WHEN bs."sigDeviceVelocity" = 1 THEN 'DEVICE_VELOCITY' END,
                CASE WHEN bs."sigCoPunchPair" = 1 THEN 'CO_PUNCH_PAIR' END,
                CASE WHEN bs."sigFixed10hThin" = 1 THEN 'FIXED10H_THIN' END,
                CASE WHEN bs."sigPunchError" = 1 THEN 'BR002_EXCESS_OR_MISSING' END
            ], NULL),
            ','
        ) AS "signalCodes"
    FROM BaseSignals bs
)
SELECT
    s."signalRowId",
    s."employeeCode",
    s."displayName",
    s."branchCode",
    s."deptName",
    s."attendanceDate",
    s."shiftCode",
    s."punchStatusFlag",
    s."rawPunchCount",
    s."rawSpanMin",
    s."distinctDeviceCount",
    s."paidMin",
    s."paidOtMin",
    GREATEST(0, s."paidMin" - s."rawSpanMin")::INTEGER AS "estimatedBenefitMin",
    s."riskScore",
    CASE
        WHEN s."riskScore" >= 60 THEN 'HIGH'
        WHEN s."riskScore" >= 30 THEN 'MED'
        WHEN s."riskScore" > 0 THEN 'LOW'
        ELSE 'NONE'
    END AS "riskTier",
    CASE
        WHEN (s."sigTxPunchPadding" + s."sigDebounceEdge" + s."sigDeviceVelocity" + s."sigCoPunchPair") > 0
            THEN 'FRAUD_REVIEW'
        WHEN s."sigFixed10hThin" = 1
            THEN 'POLICY_REVIEW'
        WHEN s."sigPunchError" = 1
            THEN 'ERROR'
        ELSE 'CLEAN'
    END AS "riskClass",
    s."signalCodes",
    s."firstRawDate",
    s."lastRawDate",
    TRUE AS "partialCoverage"
FROM Scored s
WHERE s."riskScore" > 0;

-- 4. 30-Day Pattern Rollup (P1_ESCALATE / P2_PATTERN / P3_ISOLATED, non-DEMO)
CREATE OR REPLACE VIEW hr."vwFraud30d" AS
WITH Anchor AS (
    SELECT MAX(p."attendanceDate") AS "asOfDate"
    FROM hr."corePayrollFinal" p
    JOIN hr."coreEmployee" e ON e."employeeId" = p."employeeId"
    WHERE e."employeeCode" NOT LIKE 'DEMO%'
),
Eligible30 AS (
    SELECT
        e."employeeCode",
        e."displayName",
        COALESCE(b."branchCode", '—') AS "branchCode",
        COUNT(DISTINCT p."attendanceDate")::INTEGER AS "eligibleWorkdays30d"
    FROM hr."corePayrollFinal" p
    JOIN hr."coreEmployee" e ON e."employeeId" = p."employeeId"
    LEFT JOIN hr."coreBranch" b ON b."branchId" = e."branchId"
    CROSS JOIN Anchor a
    WHERE e."employeeCode" NOT LIKE 'DEMO%'
      AND a."asOfDate" IS NOT NULL
      AND p."attendanceDate" BETWEEN (a."asOfDate" - 29) AND a."asOfDate"
    GROUP BY e."employeeCode", e."displayName", COALESCE(b."branchCode", '—')
),
Risk30 AS (
    SELECT
        f."employeeCode",
        COUNT(DISTINCT f."attendanceDate")::INTEGER AS "flaggedDays30d",
        COUNT(*)::INTEGER AS "flaggedRows30d",
        SUM(CASE WHEN f."riskTier" = 'HIGH' THEN 1 ELSE 0 END)::INTEGER AS "highRows30d",
        SUM(CASE WHEN f."riskClass" = 'FRAUD_REVIEW' THEN 1 ELSE 0 END)::INTEGER AS "fraudReviewRows30d",
        SUM(CASE WHEN f."riskClass" = 'ERROR' THEN 1 ELSE 0 END)::INTEGER AS "errorRows30d",
        SUM(f."estimatedBenefitMin")::INTEGER AS "totalEstimatedBenefitMin30d",
        MAX(f."riskScore")::INTEGER AS "maxRiskScore30d"
    FROM hr."vwFraudSignals" f
    CROSS JOIN Anchor a
    WHERE a."asOfDate" IS NOT NULL
      AND f."attendanceDate" BETWEEN (a."asOfDate" - 29) AND a."asOfDate"
    GROUP BY f."employeeCode"
)
SELECT
    el."employeeCode",
    el."displayName",
    el."branchCode",
    a."asOfDate",
    el."eligibleWorkdays30d",
    r."flaggedDays30d",
    ROUND((100.0 * r."flaggedDays30d") / NULLIF(el."eligibleWorkdays30d", 0), 1) AS "flaggedDayPct30d",
    r."highRows30d",
    r."fraudReviewRows30d",
    r."errorRows30d",
    r."totalEstimatedBenefitMin30d",
    r."maxRiskScore30d",
    CASE
        WHEN r."highRows30d" >= 2 AND r."fraudReviewRows30d" >= 2 THEN 'P1_ESCALATE'
        WHEN r."flaggedDays30d" >= 3
             AND (1.0 * r."flaggedDays30d") / NULLIF(el."eligibleWorkdays30d", 0) >= 0.20
            THEN 'P2_PATTERN'
        ELSE 'P3_ISOLATED'
    END AS "escalationTier30d"
FROM Eligible30 el
CROSS JOIN Anchor a
JOIN Risk30 r ON r."employeeCode" = el."employeeCode";

-- Least-privilege view ownership & grants (hr_owner owns views; hr_app reads views ONLY)
ALTER VIEW hr."vwBranchSummary" OWNER TO hr_owner;
ALTER VIEW hr."vwEmployeeSummary" OWNER TO hr_owner;
ALTER VIEW hr."vwFraudSignals" OWNER TO hr_owner;
ALTER VIEW hr."vwFraud30d" OWNER TO hr_owner;

GRANT SELECT ON
    hr."vwBranchSummary",
    hr."vwEmployeeSummary",
    hr."vwFraudSignals",
    hr."vwFraud30d"
TO hr_app;
