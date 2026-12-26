-- 001_init_hr.sql
-- Week 1 Foundation for PMK Foods hrPortal (PostgreSQL 18, Cloud SQL–compatible).
-- Naming contract (Founder DEC):
--   * ONE schema: hr
--   * 3 quoted camelCase prefixes (Core · Private · Views), NO underscores in table/view names:
--       hr."core*"  -> everyday HR work (punches, org, schedules, requests, payroll)
--       hr."pii*"   -> restricted private data (national ID, bank, DOB, phone, salary)
--       hr."vw*"    -> read-only report / portal / BI views (no sensitive PII)
--   * All timestamp columns end with ...Date (timestamptz, displayed in Asia/Ho_Chi_Minh).
--   * Explicit ICU collation ("vi-x-icu") on Vietnamese text columns for consistent sorting.

CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS btree_gist;

CREATE SCHEMA IF NOT EXISTS hr;

-- Non-superuser, default-deny RBAC roles (idempotent)
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hr_owner') THEN
        CREATE ROLE hr_owner NOLOGIN;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hr_ingest') THEN
        CREATE ROLE hr_ingest NOLOGIN;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hr_app') THEN
        CREATE ROLE hr_app NOLOGIN;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hr_pii') THEN
        CREATE ROLE hr_pii NOLOGIN;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hr_payroll') THEN
        CREATE ROLE hr_payroll NOLOGIN;
    END IF;
END $$;

REVOKE ALL ON SCHEMA hr FROM PUBLIC;
ALTER DEFAULT PRIVILEGES IN SCHEMA hr REVOKE ALL ON TABLES FROM PUBLIC;
ALTER DEFAULT PRIVILEGES IN SCHEMA hr REVOKE ALL ON SEQUENCES FROM PUBLIC;
ALTER DEFAULT PRIVILEGES IN SCHEMA hr REVOKE ALL ON FUNCTIONS FROM PUBLIC;

GRANT USAGE ON SCHEMA hr TO hr_ingest, hr_app, hr_pii, hr_payroll;

-- ============================================================================
-- CORE TABLES (hr."core*")
-- ============================================================================

CREATE TABLE IF NOT EXISTS hr."coreBranch" (
    "branchId"       SERIAL PRIMARY KEY,
    "branchCode"     VARCHAR(20) NOT NULL UNIQUE,
    "branchName"     TEXT COLLATE "vi-x-icu" NOT NULL,
    "isActive"       BOOLEAN NOT NULL DEFAULT TRUE,
    "createdDate"    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS hr."coreEmployee" (
    "employeeId"         BIGSERIAL PRIMARY KEY,
    "employeeCode"       VARCHAR(50) NOT NULL UNIQUE,
    "deviceEmployeeCode" VARCHAR(50) UNIQUE,
    "displayName"        TEXT COLLATE "vi-x-icu" NOT NULL,
    "nickName"           TEXT COLLATE "vi-x-icu",
    "branchId"           INTEGER REFERENCES hr."coreBranch" ("branchId"),
    "deptName"           TEXT COLLATE "vi-x-icu",
    "title"              TEXT COLLATE "vi-x-icu",
    "hireDate"           DATE,
    "isActive"           BOOLEAN NOT NULL DEFAULT TRUE,
    "createdDate"        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    "updatedDate"        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS hr."coreEmployeeCert" (
    "certId"         BIGSERIAL PRIMARY KEY,
    "employeeId"     BIGINT NOT NULL REFERENCES hr."coreEmployee" ("employeeId"),
    "certCode"       VARCHAR(40) NOT NULL,
    "validFrom"      DATE NOT NULL,
    "validTo"        DATE NOT NULL,
    "createdDate"    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK ("validTo" >= "validFrom")
);

CREATE TABLE IF NOT EXISTS hr."corePortalUser" (
    "portalUserId"   BIGSERIAL PRIMARY KEY,
    "email"          VARCHAR(200) NOT NULL UNIQUE,
    "employeeId"     BIGINT REFERENCES hr."coreEmployee" ("employeeId"),
    "roleCode"       VARCHAR(30) NOT NULL CHECK ("roleCode" IN ('EMPLOYEE', 'HR', 'OPS_PAYROLL', 'FOUNDER')),
    "branchScope"    VARCHAR(100),
    "isActive"       BOOLEAN NOT NULL DEFAULT TRUE,
    "createdDate"    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    "updatedDate"    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 1-way immutable MITA raw punches (NEVER edited or deleted)
CREATE TABLE IF NOT EXISTS hr."corePunch" (
    "punchId"            BIGSERIAL PRIMARY KEY,
    "punchHash"          CHAR(64) NOT NULL UNIQUE,
    "sourceRowId"        BIGINT,
    "deviceEmployeeCode" VARCHAR(50) NOT NULL,
    "punchDate"          TIMESTAMPTZ NOT NULL,
    "deviceName"         TEXT COLLATE "vi-x-icu",
    "deviceNumber"       INTEGER,
    "punchType"          VARCHAR(20),
    "punchSource"        VARCHAR(20) NOT NULL DEFAULT 'MITA' CHECK ("punchSource" IN ('MITA', 'HR_VIRTUAL')),
    "ingestedDate"       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS "idxCorePunchEmpDate"
    ON hr."corePunch" ("deviceEmployeeCode", "punchDate");

CREATE TABLE IF NOT EXISTS hr."coreAgentHeartbeat" (
    "heartbeatId"    BIGSERIAL PRIMARY KEY,
    "agentName"      VARCHAR(60) NOT NULL,
    "watermarkDate"  TIMESTAMPTZ,
    "pushedCount"    INTEGER NOT NULL DEFAULT 0,
    "status"         VARCHAR(20) NOT NULL CHECK ("status" IN ('OK', 'WARN', 'ERROR')),
    "reportedDate"   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 12-week advance rule-based scheduler
CREATE TABLE IF NOT EXISTS hr."coreShiftTemplate" (
    "templateId"       SERIAL PRIMARY KEY,
    "shiftCode"        VARCHAR(50) NOT NULL UNIQUE,
    "startLocal"       TIME NOT NULL,
    "durationMin"      INTEGER NOT NULL CHECK ("durationMin" > 0 AND "durationMin" <= 960),
    "expectedPunches"  INTEGER NOT NULL CHECK ("expectedPunches" IN (2, 4)),
    "isNightEligible"  BOOLEAN NOT NULL DEFAULT FALSE,
    "effectiveFrom"    DATE NOT NULL DEFAULT CURRENT_DATE,
    "effectiveTo"      DATE,
    "isCurrent"        BOOLEAN NOT NULL DEFAULT TRUE,
    "createdDate"      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS hr."coreHolidayCalendar" (
    "holidayId"      SERIAL PRIMARY KEY,
    "holidayDate"    DATE NOT NULL,
    "branchId"       INTEGER REFERENCES hr."coreBranch" ("branchId"),
    "holidayName"    TEXT COLLATE "vi-x-icu" NOT NULL,
    "otMultiplier"   NUMERIC(5,2) NOT NULL DEFAULT 3.00,
    "actionCode"     VARCHAR(20) NOT NULL DEFAULT 'HOLIDAY' CHECK ("actionCode" IN ('HOLIDAY', 'MAKEUP_WORK')),
    "createdDate"    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS hr."coreSchedVersion" (
    "versionId"      BIGSERIAL PRIMARY KEY,
    "branchId"       INTEGER NOT NULL REFERENCES hr."coreBranch" ("branchId"),
    "periodStart"    DATE NOT NULL,
    "status"         VARCHAR(20) NOT NULL DEFAULT 'DRAFT' CHECK ("status" IN ('DRAFT', 'PUBLISHED', 'LOCKED')),
    "supersedesId"   BIGINT REFERENCES hr."coreSchedVersion" ("versionId"),
    "publishedBy"    VARCHAR(100),
    "publishedDate"  TIMESTAMPTZ,
    "createdDate"    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX IF NOT EXISTS "uxCoreSchedPublished"
    ON hr."coreSchedVersion" ("branchId", "periodStart")
    WHERE "status" = 'PUBLISHED';

CREATE TABLE IF NOT EXISTS hr."coreShiftAssignment" (
    "assignmentId"   BIGSERIAL PRIMARY KEY,
    "versionId"      BIGINT NOT NULL REFERENCES hr."coreSchedVersion" ("versionId"),
    "employeeId"     BIGINT NOT NULL REFERENCES hr."coreEmployee" ("employeeId"),
    "templateId"     INTEGER NOT NULL REFERENCES hr."coreShiftTemplate" ("templateId"),
    "attendanceDate" DATE NOT NULL,
    "period"         TSTZRANGE NOT NULL,
    "restBlock"      TSTZRANGE NOT NULL,
    "origin"         VARCHAR(20) NOT NULL DEFAULT 'ROTATION'
                     CHECK ("origin" IN ('ROTATION', 'SWAP', 'OPEN_PICKUP', 'EXTRA', 'OVERRIDE')),
    "createdDate"    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    -- Single DB constraint covering BOTH no-overlap AND >= 12h inter-shift rest
    CONSTRAINT "exCoreShiftRestBlock" EXCLUDE USING gist (
        "versionId" WITH =,
        "employeeId" WITH =,
        "restBlock" WITH &&
    )
);

CREATE OR REPLACE FUNCTION hr."fnSetRestBlock"()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    NEW."restBlock" := tstzrange(lower(NEW."period"), upper(NEW."period") + INTERVAL '12 hours', '[)');
    RETURN NEW;
END $$;

DROP TRIGGER IF EXISTS "trCoreShiftAssignmentRestBlock" ON hr."coreShiftAssignment";
CREATE TRIGGER "trCoreShiftAssignmentRestBlock"
    BEFORE INSERT OR UPDATE OF "period" ON hr."coreShiftAssignment"
    FOR EACH ROW EXECUTE FUNCTION hr."fnSetRestBlock"();

-- Payroll period lifecycle & final output
CREATE TABLE IF NOT EXISTS hr."corePayrollPeriod" (
    "periodMonth"    DATE PRIMARY KEY CHECK (EXTRACT(DAY FROM "periodMonth") = 1),
    "periodStatus"   VARCHAR(20) NOT NULL DEFAULT 'OPEN'
                     CHECK ("periodStatus" IN ('OPEN', 'VERIFIED', 'LOCKED', 'REOPENED')),
    "lockVersion"    INTEGER NOT NULL DEFAULT 0,
    "finalChecksum"  CHAR(64),
    "verifiedBy"     VARCHAR(100),
    "verifiedDate"   TIMESTAMPTZ,
    "lockedBy"       VARCHAR(100),
    "lockedDate"     TIMESTAMPTZ,
    "createdDate"    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    "updatedDate"    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS hr."corePayrollFinal" (
    "payrollFinalId"     BIGSERIAL PRIMARY KEY,
    "employeeId"         BIGINT NOT NULL REFERENCES hr."coreEmployee" ("employeeId"),
    "attendanceDate"     DATE NOT NULL,
    "shiftCode"          VARCHAR(50) NOT NULL,
    "totalWorkingMin"    INTEGER NOT NULL DEFAULT 0,
    "dayMin"             INTEGER NOT NULL DEFAULT 0,
    "nightMin"           INTEGER NOT NULL DEFAULT 0,
    "otMin"              INTEGER NOT NULL DEFAULT 0,
    "totalManDay"        NUMERIC(10,2) NOT NULL DEFAULT 0.00,
    "punchStatusFlag"    VARCHAR(50),
    "calculatedDate"     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE ("employeeId", "attendanceDate", "shiftCode")
);

-- ============================================================================
-- PRIVATE / PII TABLES (hr."pii*" — strictly isolated to hr_pii role!)
-- ============================================================================

CREATE TABLE IF NOT EXISTS hr."piiEmployee" (
    "employeeId"     BIGINT PRIMARY KEY REFERENCES hr."coreEmployee" ("employeeId"),
    "nationalId"     VARCHAR(50),
    "dateOfBirth"    DATE,
    "phoneNumber"    VARCHAR(40),
    "homeAddress"    TEXT COLLATE "vi-x-icu",
    "bankAccount"    VARCHAR(60),
    "bankName"       TEXT COLLATE "vi-x-icu",
    "baseSalary"     NUMERIC(14,2),
    "updatedDate"    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ============================================================================
-- READ-ONLY SAFE VIEWS (hr."vw*" — zero sensitive PII!)
-- ============================================================================

CREATE OR REPLACE VIEW hr."vwEmployeeDirectory" AS
SELECT
    e."employeeId",
    e."employeeCode",
    e."displayName",
    e."nickName",
    b."branchCode",
    b."branchName",
    e."deptName",
    e."title",
    e."hireDate",
    e."isActive"
FROM hr."coreEmployee" e
LEFT JOIN hr."coreBranch" b ON b."branchId" = e."branchId";

CREATE OR REPLACE VIEW hr."vwDailyAttendance" AS
SELECT
    p."attendanceDate",
    e."employeeCode",
    e."displayName",
    b."branchCode",
    p."shiftCode",
    p."totalWorkingMin",
    p."dayMin",
    p."nightMin",
    p."otMin",
    p."totalManDay",
    p."punchStatusFlag",
    p."calculatedDate"
FROM hr."corePayrollFinal" p
JOIN hr."coreEmployee" e ON e."employeeId" = p."employeeId"
LEFT JOIN hr."coreBranch" b ON b."branchId" = e."branchId";

-- ============================================================================
-- PER-OBJECT LEAST-PRIVILEGE GRANTS (Default-Deny!)
-- ============================================================================

-- hr_ingest: append-only raw punches + heartbeats
GRANT INSERT, SELECT ON hr."corePunch", hr."coreAgentHeartbeat" TO hr_ingest;
GRANT USAGE, SELECT ON SEQUENCE hr."corePunch_punchId_seq", hr."coreAgentHeartbeat_heartbeatId_seq" TO hr_ingest;

-- hr_app: read-only on safe views ONLY (cannot read hr."pii*" or raw tables!)
GRANT SELECT ON hr."vwEmployeeDirectory", hr."vwDailyAttendance" TO hr_app;

-- hr_pii: ONLY role allowed to read/write private personal info
GRANT SELECT, INSERT, UPDATE ON hr."piiEmployee" TO hr_pii;

-- hr_payroll: payroll calculations & period status
GRANT SELECT, INSERT, UPDATE ON hr."corePayrollPeriod", hr."corePayrollFinal" TO hr_payroll;
GRANT USAGE, SELECT ON SEQUENCE hr."corePayrollFinal_payrollFinalId_seq" TO hr_payroll;
