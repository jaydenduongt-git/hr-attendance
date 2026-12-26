-- 002_portal_views.sql
-- Week 3 Read-Only Portal Views & Dedicated Read-Only Login Role (PostgreSQL 18).
-- Naming contract: single schema hr, quoted camelCase vw* prefix (zero underscores), ...Date timestamps.
-- NOTE: compose.yaml initdb.d only runs on an empty volume; apply this file explicitly with psql -f.

-- Dedicated non-owner LOGIN role inheriting hr_app (NOLOGIN) with read-only transactions.
-- Password is set out-of-band (local env / Secret Manager), NEVER committed in SQL.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hr_portal_ro') THEN
        CREATE ROLE hr_portal_ro LOGIN INHERIT IN ROLE hr_app;
    END IF;
END $$;

ALTER ROLE hr_portal_ro SET default_transaction_read_only = on;

-- 1. Founder Cockpit summary (explicitly separates raw MITA punches from calculated payroll rows)
CREATE OR REPLACE VIEW hr."vwFounderCockpit" AS
SELECT
    (SELECT COUNT(*)::INTEGER FROM hr."coreBranch" WHERE "isActive" = TRUE) AS "branchCount",
    (SELECT COUNT(*)::INTEGER FROM hr."coreEmployee" WHERE "isActive" = TRUE) AS "activeEmployeeCount",
    (SELECT COUNT(*)::INTEGER FROM hr."coreEmployee" WHERE "isActive" = TRUE AND "employeeCode" LIKE 'DEMO%') AS "syntheticEmployeeCount",
    (SELECT COUNT(*)::INTEGER FROM hr."corePunch" WHERE "punchSource" = 'MITA' AND "deviceEmployeeCode" NOT LIKE '900%') AS "rawMitaPunchCount",
    (SELECT COUNT(*)::INTEGER FROM hr."corePunch" WHERE "deviceEmployeeCode" LIKE '900%') AS "syntheticPunchCount",
    (SELECT COUNT(*)::INTEGER FROM hr."corePayrollFinal") AS "calculatedPayrollRows",
    (SELECT COUNT(*)::INTEGER FROM hr."corePayrollFinal"
      WHERE "punchStatusFlag" IS NOT NULL AND "punchStatusFlag" <> 'Paired Punches') AS "flaggedRiskCount",
    (SELECT COUNT(*)::INTEGER FROM hr."corePayrollPeriod" WHERE "periodStatus" = 'OPEN') AS "openPeriodCount",
    (SELECT MAX("reportedDate") FROM hr."coreAgentHeartbeat") AS "latestHeartbeatDate",
    (SELECT "status" FROM hr."coreAgentHeartbeat" ORDER BY "reportedDate" DESC, "heartbeatId" DESC LIMIT 1) AS "latestHeartbeatStatus",
    NOW() AS "snapshotDate";

-- 2. Payroll period lifecycle status
CREATE OR REPLACE VIEW hr."vwPayrollPeriodStatus" AS
SELECT
    "periodMonth",
    "periodStatus",
    "lockVersion",
    "verifiedBy",
    "verifiedDate",
    "lockedBy",
    "lockedDate",
    "updatedDate"
FROM hr."corePayrollPeriod"
ORDER BY "periodMonth" DESC;

-- 3. Ingest agent heartbeat log (latest 20)
CREATE OR REPLACE VIEW hr."vwAgentHeartbeat" AS
SELECT
    "heartbeatId",
    "agentName",
    "watermarkDate",
    "pushedCount",
    "status",
    "reportedDate"
FROM hr."coreAgentHeartbeat"
ORDER BY "reportedDate" DESC, "heartbeatId" DESC
LIMIT 20;

-- 4. Risk queue derived from punchStatusFlag on calculated payroll rows
CREATE OR REPLACE VIEW hr."vwRiskQueue" AS
SELECT
    p."payrollFinalId" AS "riskRowId",
    p."attendanceDate",
    e."employeeCode",
    e."displayName",
    b."branchCode",
    p."shiftCode",
    p."totalWorkingMin",
    p."punchStatusFlag",
    CASE
        WHEN e."employeeCode" LIKE 'DEMO%' THEN 'DEMO'
        ELSE 'PAYROLL'
    END AS "dataKind",
    p."calculatedDate"
FROM hr."corePayrollFinal" p
JOIN hr."coreEmployee" e ON e."employeeId" = p."employeeId"
LEFT JOIN hr."coreBranch" b ON b."branchId" = e."branchId"
WHERE p."punchStatusFlag" IS NOT NULL
  AND p."punchStatusFlag" <> 'Paired Punches';

-- 5. Adjustment inbox placeholder (typed empty view until Phase 2 adjustment ledger table lands)
CREATE OR REPLACE VIEW hr."vwAdjustmentInbox" AS
SELECT
    NULL::BIGINT AS "requestId",
    NULL::DATE AS "attendanceDate",
    NULL::VARCHAR(50) AS "employeeCode",
    NULL::VARCHAR(40) AS "requestType",
    NULL::VARCHAR(20) AS "statusCode",
    NULL::TIMESTAMPTZ AS "requestedDate"
WHERE FALSE;

-- Grant hr_owner read access on referenced core tables so view execution works as hr_owner
GRANT USAGE ON SCHEMA hr TO hr_owner;
GRANT SELECT ON
    hr."coreBranch",
    hr."coreEmployee",
    hr."corePunch",
    hr."corePayrollFinal",
    hr."corePayrollPeriod",
    hr."coreAgentHeartbeat"
TO hr_owner;

-- Assign view ownership to hr_owner (least-privilege non-superuser owner)
ALTER VIEW hr."vwFounderCockpit" OWNER TO hr_owner;
ALTER VIEW hr."vwPayrollPeriodStatus" OWNER TO hr_owner;
ALTER VIEW hr."vwAgentHeartbeat" OWNER TO hr_owner;
ALTER VIEW hr."vwRiskQueue" OWNER TO hr_owner;
ALTER VIEW hr."vwAdjustmentInbox" OWNER TO hr_owner;

-- Grant SELECT on read-only views ONLY to hr_app (default-deny on all core*/pii* tables)
GRANT SELECT ON
    hr."vwFounderCockpit",
    hr."vwPayrollPeriodStatus",
    hr."vwAgentHeartbeat",
    hr."vwRiskQueue",
    hr."vwAdjustmentInbox"
TO hr_app;
