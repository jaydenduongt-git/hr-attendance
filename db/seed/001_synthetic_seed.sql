-- 001_synthetic_seed.sql
-- Synthetic local development data ONLY (zero real PMK employee PII).

INSERT INTO hr."coreBranch" ("branchCode", "branchName") VALUES
    ('CN1', 'Chi nhánh 1'),
    ('CN2', 'Chi nhánh 2'),
    ('CN3', 'Chi nhánh 3'),
    ('CN4', 'Chi nhánh 4')
ON CONFLICT ("branchCode") DO NOTHING;

INSERT INTO hr."coreShiftTemplate" ("shiftCode", "startLocal", "durationMin", "expectedPunches", "isNightEligible") VALUES
    ('DEMO_CA1', '08:00', 480, 2, FALSE),
    ('DEMO_CA2', '09:00', 540, 4, FALSE),
    ('DEMO_CA3', '18:00', 480, 2, TRUE)
ON CONFLICT ("shiftCode") DO NOTHING;

INSERT INTO hr."coreEmployee" ("employeeCode", "deviceEmployeeCode", "displayName", "branchId", "deptName", "title")
SELECT v."code", v."dev", v."name", b."branchId", v."dept", v."title"
FROM (VALUES
    ('DEMO001', '9001', 'Nguyễn Văn A (Demo)', 'CN1', 'Kho', 'Nhân viên kho'),
    ('DEMO002', '9002', 'Trần Thị B (Demo)',   'CN2', 'Sơ chế', 'Tổ trưởng'),
    ('DEMO003', '9003', 'Lê Minh C (Demo)',    'CN3', 'Vận chuyển', 'Tài xế')
) AS v("code", "dev", "name", "bc", "dept", "title")
JOIN hr."coreBranch" b ON b."branchCode" = v."bc"
ON CONFLICT ("employeeCode") DO NOTHING;

INSERT INTO hr."corePayrollPeriod" ("periodMonth", "periodStatus")
VALUES ('2026-12-01', 'OPEN')
ON CONFLICT ("periodMonth") DO NOTHING;

INSERT INTO hr."corePunch" ("punchHash", "deviceEmployeeCode", "punchDate", "deviceName", "punchSource")
VALUES
    (encode(digest('DEMO001|2026-12-01T07:58:00+07:00|CN1_DEMO', 'sha256'), 'hex'), '9001', '2026-12-01 07:58:00+07', 'CN1_DEMO', 'MITA'),
    (encode(digest('DEMO001|2026-12-01T16:02:00+07:00|CN1_DEMO', 'sha256'), 'hex'), '9001', '2026-12-01 16:02:00+07', 'CN1_DEMO', 'MITA')
ON CONFLICT ("punchHash") DO NOTHING;

INSERT INTO hr."corePayrollFinal" ("employeeId", "attendanceDate", "shiftCode", "totalWorkingMin", "dayMin", "nightMin", "otMin", "totalManDay", "punchStatusFlag")
SELECT e."employeeId", '2026-12-01', 'DEMO_CA1', 480, 480, 0, 0, 1.00, 'Paired Punches'
FROM hr."coreEmployee" e WHERE e."employeeCode" = 'DEMO001'
ON CONFLICT ("employeeId", "attendanceDate", "shiftCode") DO NOTHING;
