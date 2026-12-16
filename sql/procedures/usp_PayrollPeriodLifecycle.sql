-- usp_PayrollPeriodLifecycle.sql
-- Lifecycle procedures for payroll month verification, immutable locking,
-- audited reopening, and nightly checksum integrity verification.

CREATE OR ALTER FUNCTION dbo.fn_PayrollRowHash (
    @attendanceDate DATE,
    @employeeNum VARCHAR(50),
    @shiftAssigned VARCHAR(50),
    @totalShiftsWorked INT,
    @clock1Adj TIME,
    @clock2Adj TIME,
    @clock3Adj TIME,
    @clock4Adj TIME,
    @clockInLateAdj INT,
    @clockOutEarlyAdj INT,
    @clockOutLateAdj INT,
    @totalWorkingMinutesAdj INT,
    @totalOtMinutesAdj INT,
    @dayMinutesAdj INT,
    @nightMinutesAdj INT,
    @totalManDay DECIMAL(10,2),
    @punchStatusFlag VARCHAR(50)
)
RETURNS CHAR(64)
WITH SCHEMABINDING
AS
BEGIN
    RETURN LOWER(CONVERT(CHAR(64), HASHBYTES('SHA2_256', CONCAT_WS('|',
        CONVERT(VARCHAR(10), @attendanceDate, 23),
        @employeeNum,
        @shiftAssigned,
        ISNULL(@totalShiftsWorked, 0),
        ISNULL(CONVERT(VARCHAR(8), @clock1Adj, 108), ''),
        ISNULL(CONVERT(VARCHAR(8), @clock2Adj, 108), ''),
        ISNULL(CONVERT(VARCHAR(8), @clock3Adj, 108), ''),
        ISNULL(CONVERT(VARCHAR(8), @clock4Adj, 108), ''),
        ISNULL(@clockInLateAdj, 0),
        ISNULL(@clockOutEarlyAdj, 0),
        ISNULL(@clockOutLateAdj, 0),
        ISNULL(@totalWorkingMinutesAdj, 0),
        ISNULL(@totalOtMinutesAdj, 0),
        ISNULL(@dayMinutesAdj, 0),
        ISNULL(@nightMinutesAdj, 0),
        ISNULL(@totalManDay, 0),
        ISNULL(@punchStatusFlag, '')
    )), 2));
END;
GO

CREATE OR ALTER PROCEDURE dbo.usp_VerifyPayrollPeriod
    @PeriodMonth DATE,
    @VerifiedBy NVARCHAR(100),
    @AllowPrelimDiff BIT = 0
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;

    IF @PeriodMonth IS NULL OR LTRIM(RTRIM(ISNULL(@VerifiedBy, N''))) = N''
        THROW 51010, 'Both @PeriodMonth and @VerifiedBy are required.', 1;

    DECLARE @MonthStart DATE = DATEFROMPARTS(YEAR(@PeriodMonth), MONTH(@PeriodMonth), 1);
    DECLARE @MonthEnd DATE = EOMONTH(@MonthStart);

    BEGIN TRAN;

    DECLARE @LockResult INT;
    EXEC @LockResult = sp_getapplock
        @Resource = 'AttendancePayrollMutex',
        @LockMode = 'Exclusive',
        @LockOwner = 'Transaction',
        @LockTimeout = 15000;
    IF @LockResult < 0
        THROW 51019, 'Could not acquire AttendancePayrollMutex lock.', 1;

    IF NOT EXISTS (SELECT 1 FROM dbo.tbl_AttendancePayrollPeriod WHERE periodMonth = @MonthStart)
    BEGIN
        INSERT INTO dbo.tbl_AttendancePayrollPeriod (periodMonth, periodStatus, createdDate, updatedDate)
        VALUES (@MonthStart, 'OPEN', GETDATE(), GETDATE());
    END;

    DECLARE @CurrentStatus VARCHAR(20);
    SELECT @CurrentStatus = periodStatus
    FROM dbo.tbl_AttendancePayrollPeriod WITH (UPDLOCK, HOLDLOCK)
    WHERE periodMonth = @MonthStart;

    IF @CurrentStatus IS NULL OR @CurrentStatus NOT IN ('OPEN', 'REOPENED')
        THROW 51011, 'Only OPEN or REOPENED periods can be verified.', 1;

    DECLARE @PrelimCount INT = 0, @PrelimManDay DECIMAL(12,2) = 0, @PrelimWorkMins BIGINT = 0, @PrelimOtMins BIGINT = 0;
    DECLARE @FinalCount INT = 0, @FinalManDay DECIMAL(12,2) = 0, @FinalWorkMins BIGINT = 0, @FinalOtMins BIGINT = 0;
    DECLARE @Checksum CHAR(64);

    SELECT
        @PrelimCount = COUNT(*),
        @PrelimManDay = CAST(ISNULL(SUM(ISNULL(totalManDay, 0)), 0) AS DECIMAL(12,2)),
        @PrelimWorkMins = ISNULL(SUM(CAST(ISNULL(totalWorkingMinutesAdj, 0) AS BIGINT)), 0),
        @PrelimOtMins = ISNULL(SUM(CAST(ISNULL(totalOtMinutesAdj, 0) AS BIGINT)), 0)
    FROM dbo.tbl_AttendancePayrollPrelim
    WHERE attendanceDate BETWEEN @MonthStart AND @MonthEnd;

    DECLARE @AggHashes VARCHAR(MAX);

    ;WITH CTE_RowHashes AS (
        SELECT
            attendanceDate,
            employeeNum,
            shiftAssigned,
            totalManDay,
            totalWorkingMinutesAdj,
            totalOtMinutesAdj,
            ROW_NUMBER() OVER (ORDER BY attendanceDate, employeeNum, shiftAssigned) AS rn,
            dbo.fn_PayrollRowHash(
                attendanceDate, employeeNum, shiftAssigned, totalShiftsWorked,
                clock1Adj, clock2Adj, clock3Adj, clock4Adj,
                clockInLateAdj, clockOutEarlyAdj, clockOutLateAdj,
                totalWorkingMinutesAdj, totalOtMinutesAdj, dayMinutesAdj, nightMinutesAdj,
                totalManDay, punchStatusFlag
            ) AS rowHash
        FROM dbo.tbl_AttendancePayrollFinal
        WHERE attendanceDate BETWEEN @MonthStart AND @MonthEnd
    )
    SELECT
        @FinalCount = COUNT(*),
        @FinalManDay = CAST(ISNULL(SUM(ISNULL(totalManDay, 0)), 0) AS DECIMAL(12,2)),
        @FinalWorkMins = ISNULL(SUM(CAST(ISNULL(totalWorkingMinutesAdj, 0) AS BIGINT)), 0),
        @FinalOtMins = ISNULL(SUM(CAST(ISNULL(totalOtMinutesAdj, 0) AS BIGINT)), 0)
    FROM CTE_RowHashes;

    IF @FinalCount = 0
        THROW 51012, 'Cannot verify period: dbo.tbl_AttendancePayrollFinal has 0 rows for this month.', 1;

    CREATE TABLE #VerifyRowHashes (
        bucketId INT NOT NULL,
        attendanceDate DATE NOT NULL,
        employeeNum VARCHAR(50) NOT NULL,
        shiftAssigned VARCHAR(50) NOT NULL,
        rowHash CHAR(64) NOT NULL
    );

    INSERT INTO #VerifyRowHashes (bucketId, attendanceDate, employeeNum, shiftAssigned, rowHash)
    SELECT
        (ROW_NUMBER() OVER (ORDER BY attendanceDate, employeeNum, shiftAssigned) - 1) / 100 AS bucketId,
        attendanceDate,
        employeeNum,
        shiftAssigned,
        dbo.fn_PayrollRowHash(
            attendanceDate, employeeNum, shiftAssigned, totalShiftsWorked,
            clock1Adj, clock2Adj, clock3Adj, clock4Adj,
            clockInLateAdj, clockOutEarlyAdj, clockOutLateAdj,
            totalWorkingMinutesAdj, totalOtMinutesAdj, dayMinutesAdj, nightMinutesAdj,
            totalManDay, punchStatusFlag
        )
    FROM dbo.tbl_AttendancePayrollFinal
    WHERE attendanceDate BETWEEN @MonthStart AND @MonthEnd;

    ;WITH CTE_Buckets AS (
        SELECT DISTINCT bucketId FROM #VerifyRowHashes
    ),
    CTE_BucketHashes AS (
        SELECT
            b.bucketId,
            LOWER(CONVERT(VARCHAR(64), HASHBYTES('SHA2_256',
                ISNULL(STUFF((
                    SELECT '|' + r.rowHash
                    FROM #VerifyRowHashes r
                    WHERE r.bucketId = b.bucketId
                    ORDER BY r.attendanceDate, r.employeeNum, r.shiftAssigned
                    FOR XML PATH(''), TYPE
                ).value('.', 'VARCHAR(MAX)'), 1, 1, ''), '')
            ), 2)) AS bucketHash
        FROM CTE_Buckets b
    )
    SELECT @AggHashes = ISNULL(STUFF((
        SELECT '|' + bh.bucketHash
        FROM CTE_BucketHashes bh
        ORDER BY bh.bucketId
        FOR XML PATH(''), TYPE
    ).value('.', 'VARCHAR(MAX)'), 1, 1, ''), '');

    DROP TABLE #VerifyRowHashes;

    SET @Checksum = LOWER(CONVERT(CHAR(64), HASHBYTES('SHA2_256', ISNULL(@AggHashes, '')), 2));

    IF ISNULL(@AllowPrelimDiff, 0) = 0 AND (
        @PrelimCount <> @FinalCount
        OR @PrelimManDay <> @FinalManDay
        OR @PrelimWorkMins <> @FinalWorkMins
        OR @PrelimOtMins <> @FinalOtMins
    )
    BEGIN
        DECLARE @DiffMsg NVARCHAR(500) = CONCAT(
            N'PRELIM vs FINAL parity mismatch for ', CONVERT(VARCHAR(7), @MonthStart, 120),
            N': Prelim(rows=', @PrelimCount, N', md=', @PrelimManDay, N', work=', @PrelimWorkMins, N', ot=', @PrelimOtMins,
            N') vs Final(rows=', @FinalCount, N', md=', @FinalManDay, N', work=', @FinalWorkMins, N', ot=', @FinalOtMins,
            N'). Review differences or pass @AllowPrelimDiff = 1.'
        );
        THROW 51013, @DiffMsg, 1;
    END;

    UPDATE dbo.tbl_AttendancePayrollPeriod
    SET periodStatus = 'VERIFIED',
        prelimRowCount = @PrelimCount,
        finalRowCount = @FinalCount,
        finalManDaySum = @FinalManDay,
        finalChecksum = @Checksum,
        verifiedBy = LTRIM(RTRIM(@VerifiedBy)),
        verifiedDate = GETDATE(),
        updatedDate = GETDATE()
    WHERE periodMonth = @MonthStart;

    INSERT INTO dbo.tbl_AttendancePayrollPeriodAudit (periodMonth, eventType, runMode, reason, details, eventDate)
    VALUES (
        @MonthStart,
        'PERIOD_VERIFIED',
        'FINAL',
        CASE WHEN ISNULL(@AllowPrelimDiff, 0) = 1 THEN N'Verified with @AllowPrelimDiff=1' ELSE N'Verified with Prelim/Final parity' END,
        CONCAT(N'verifiedBy=', @VerifiedBy, N'; finalRows=', @FinalCount, N'; finalManDay=', @FinalManDay, N'; checksum=', @Checksum),
        GETDATE()
    );

    COMMIT TRAN;
END;
GO

CREATE OR ALTER PROCEDURE dbo.usp_LockPayrollPeriod
    @PeriodMonth DATE,
    @LockedBy NVARCHAR(100),
    @RequireDistinctApprover BIT = 1
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;

    IF @PeriodMonth IS NULL OR LTRIM(RTRIM(ISNULL(@LockedBy, N''))) = N''
        THROW 51014, 'Both @PeriodMonth and @LockedBy are required.', 1;

    DECLARE @MonthStart DATE = DATEFROMPARTS(YEAR(@PeriodMonth), MONTH(@PeriodMonth), 1);
    DECLARE @MonthEnd DATE = EOMONTH(@MonthStart);

    BEGIN TRAN;

    DECLARE @LockResult INT;
    EXEC @LockResult = sp_getapplock
        @Resource = 'AttendancePayrollMutex',
        @LockMode = 'Exclusive',
        @LockOwner = 'Transaction',
        @LockTimeout = 15000;
    IF @LockResult < 0
        THROW 51019, 'Could not acquire AttendancePayrollMutex lock.', 1;

    DECLARE @Status VARCHAR(20), @VerifiedBy NVARCHAR(100), @StoredChecksum CHAR(64), @NextVer INT;
    SELECT
        @Status = periodStatus,
        @VerifiedBy = verifiedBy,
        @StoredChecksum = finalChecksum,
        @NextVer = lockVersion + 1
    FROM dbo.tbl_AttendancePayrollPeriod WITH (UPDLOCK, HOLDLOCK)
    WHERE periodMonth = @MonthStart;

    IF @Status IS NULL OR @Status <> 'VERIFIED'
        THROW 51015, 'Only VERIFIED periods can be locked.', 1;

    IF ISNULL(@RequireDistinctApprover, 1) = 1
       AND LOWER(LTRIM(RTRIM(@LockedBy))) = LOWER(LTRIM(RTRIM(ISNULL(@VerifiedBy, N''))))
        THROW 51016, '@LockedBy must differ from @VerifiedBy (separation of duties), or pass @RequireDistinctApprover = 0.', 1;

    INSERT INTO dbo.tbl_AttendancePayrollSnapshot (
        periodMonth, lockVersion, employeeNum, employeeName, employeeNickName, deviceEmployeeCode,
        deptName, title, branch, attendanceDate, dayOfWeekName, shiftAssigned, shiftStartTime, shiftEndTime,
        totalShiftsWorked, clock1, clock1Adj, clock2, clock2Adj, clock3, clock3Adj, clock4, clock4Adj,
        clockInLate, clockInLateAdj, clockOutEarly, clockOutEarlyAdj, clockOutLate, clockOutLateAdj,
        totalWorkingMinutes, totalWorkingMinutesAdj, totalOtMinutes, totalOtMinutesAdj,
        dayMinutes, dayMinutesAdj, nightMinutes, nightMinutesAdj, totalManDay, punchStatusFlag,
        rowHash, lockedBy, snapshotDate
    )
    SELECT
        @MonthStart, @NextVer, f.employeeNum, f.employeeName, f.employeeNickName, f.deviceEmployeeCode,
        f.deptName, f.title, f.branch, f.attendanceDate, f.dayOfWeekName, f.shiftAssigned, f.shiftStartTime, f.shiftEndTime,
        f.totalShiftsWorked, f.clock1, f.clock1Adj, f.clock2, f.clock2Adj, f.clock3, f.clock3Adj, f.clock4, f.clock4Adj,
        f.clockInLate, f.clockInLateAdj, f.clockOutEarly, f.clockOutEarlyAdj, f.clockOutLate, f.clockOutLateAdj,
        f.totalWorkingMinutes, f.totalWorkingMinutesAdj, f.totalOtMinutes, f.totalOtMinutesAdj,
        f.dayMinutes, f.dayMinutesAdj, f.nightMinutes, f.nightMinutesAdj, f.totalManDay, f.punchStatusFlag,
        dbo.fn_PayrollRowHash(
            f.attendanceDate, f.employeeNum, f.shiftAssigned, f.totalShiftsWorked,
            f.clock1Adj, f.clock2Adj, f.clock3Adj, f.clock4Adj,
            f.clockInLateAdj, f.clockOutEarlyAdj, f.clockOutLateAdj,
            f.totalWorkingMinutesAdj, f.totalOtMinutesAdj, f.dayMinutesAdj, f.nightMinutesAdj,
            f.totalManDay, f.punchStatusFlag
        ),
        LTRIM(RTRIM(@LockedBy)),
        GETDATE()
    FROM dbo.tbl_AttendancePayrollFinal f
    WHERE f.attendanceDate BETWEEN @MonthStart AND @MonthEnd;

    DECLARE @SnapAggHashes VARCHAR(MAX);
    CREATE TABLE #SnapRowHashes (
        bucketId INT NOT NULL,
        attendanceDate DATE NOT NULL,
        employeeNum VARCHAR(50) NOT NULL,
        shiftAssigned VARCHAR(50) NOT NULL,
        rowHash CHAR(64) NOT NULL
    );
    INSERT INTO #SnapRowHashes (bucketId, attendanceDate, employeeNum, shiftAssigned, rowHash)
    SELECT
        (ROW_NUMBER() OVER (ORDER BY attendanceDate, employeeNum, shiftAssigned) - 1) / 100,
        attendanceDate,
        employeeNum,
        shiftAssigned,
        rowHash
    FROM dbo.tbl_AttendancePayrollSnapshot
    WHERE periodMonth = @MonthStart AND lockVersion = @NextVer;

    ;WITH CTE_SnapBuckets AS (
        SELECT DISTINCT bucketId FROM #SnapRowHashes
    ),
    CTE_SnapBucketHashes AS (
        SELECT
            b.bucketId,
            LOWER(CONVERT(VARCHAR(64), HASHBYTES('SHA2_256',
                ISNULL(STUFF((
                    SELECT '|' + r.rowHash
                    FROM #SnapRowHashes r
                    WHERE r.bucketId = b.bucketId
                    ORDER BY r.attendanceDate, r.employeeNum, r.shiftAssigned
                    FOR XML PATH(''), TYPE
                ).value('.', 'VARCHAR(MAX)'), 1, 1, ''), '')
            ), 2)) AS bucketHash
        FROM CTE_SnapBuckets b
    )
    SELECT @SnapAggHashes = ISNULL(STUFF((
        SELECT '|' + bh.bucketHash
        FROM CTE_SnapBucketHashes bh
        ORDER BY bh.bucketId
        FOR XML PATH(''), TYPE
    ).value('.', 'VARCHAR(MAX)'), 1, 1, ''), '');

    DROP TABLE #SnapRowHashes;

    DECLARE @SnapshotChecksum CHAR(64) = LOWER(CONVERT(CHAR(64), HASHBYTES('SHA2_256', ISNULL(@SnapAggHashes, '')), 2));

    IF ISNULL(@SnapshotChecksum, '') <> ISNULL(@StoredChecksum, '')
        THROW 51025, 'Snapshot checksum does not match verified period checksum; aborting lock.', 1;

    UPDATE dbo.tbl_AttendancePayrollPeriod
    SET periodStatus = 'LOCKED',
        lockVersion = @NextVer,
        lockedBy = LTRIM(RTRIM(@LockedBy)),
        lockedDate = GETDATE(),
        updatedDate = GETDATE()
    WHERE periodMonth = @MonthStart;

    INSERT INTO dbo.tbl_AttendancePayrollPeriodAudit (periodMonth, eventType, runMode, reason, details, eventDate)
    VALUES (@MonthStart, 'PERIOD_LOCKED', 'FINAL', N'Immutable snapshot captured', CONCAT(N'lockedBy=', @LockedBy, N'; lockVersion=', @NextVer), GETDATE());

    COMMIT TRAN;
END;
GO

CREATE OR ALTER PROCEDURE dbo.usp_ReopenPayrollPeriod
    @PeriodMonth DATE,
    @ReopenedBy NVARCHAR(100),
    @ReopenReason NVARCHAR(500)
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;

    IF @PeriodMonth IS NULL OR LTRIM(RTRIM(ISNULL(@ReopenedBy, N''))) = N'' OR LTRIM(RTRIM(ISNULL(@ReopenReason, N''))) = N''
        THROW 51017, '@PeriodMonth, @ReopenedBy, and @ReopenReason are all required.', 1;

    DECLARE @MonthStart DATE = DATEFROMPARTS(YEAR(@PeriodMonth), MONTH(@PeriodMonth), 1);

    BEGIN TRAN;

    DECLARE @LockResult INT;
    EXEC @LockResult = sp_getapplock
        @Resource = 'AttendancePayrollMutex',
        @LockMode = 'Exclusive',
        @LockOwner = 'Transaction',
        @LockTimeout = 15000;
    IF @LockResult < 0
        THROW 51019, 'Could not acquire AttendancePayrollMutex lock.', 1;

    DECLARE @Status VARCHAR(20);
    SELECT @Status = periodStatus
    FROM dbo.tbl_AttendancePayrollPeriod WITH (UPDLOCK, HOLDLOCK)
    WHERE periodMonth = @MonthStart;

    IF @Status IS NULL OR @Status NOT IN ('VERIFIED', 'LOCKED')
        THROW 51018, 'Only VERIFIED or LOCKED periods can be reopened.', 1;

    UPDATE dbo.tbl_AttendancePayrollPeriod
    SET periodStatus = 'REOPENED',
        reopenedBy = LTRIM(RTRIM(@ReopenedBy)),
        reopenedDate = GETDATE(),
        reopenReason = LTRIM(RTRIM(@ReopenReason)),
        updatedDate = GETDATE()
    WHERE periodMonth = @MonthStart;

    INSERT INTO dbo.tbl_AttendancePayrollPeriodAudit (periodMonth, eventType, runMode, reason, details, eventDate)
    VALUES (@MonthStart, 'PERIOD_REOPENED', 'FINAL', LTRIM(RTRIM(@ReopenReason)), CONCAT(N'reopenedBy=', @ReopenedBy, N'; priorStatus=', @Status), GETDATE());

    COMMIT TRAN;
END;
GO

CREATE OR ALTER PROCEDURE dbo.usp_CheckLockedPayrollChecksums
AS
BEGIN
    SET NOCOUNT ON;

    CREATE TABLE #LiveCheck (
        periodMonth DATE NOT NULL,
        bucketId INT NOT NULL,
        attendanceDate DATE NOT NULL,
        employeeNum VARCHAR(50) NOT NULL,
        shiftAssigned VARCHAR(50) NOT NULL,
        rowHash CHAR(64) NOT NULL
    );
    INSERT INTO #LiveCheck (periodMonth, bucketId, attendanceDate, employeeNum, shiftAssigned, rowHash)
    SELECT
        DATEFROMPARTS(YEAR(f.attendanceDate), MONTH(f.attendanceDate), 1),
        (ROW_NUMBER() OVER (
            PARTITION BY DATEFROMPARTS(YEAR(f.attendanceDate), MONTH(f.attendanceDate), 1)
            ORDER BY f.attendanceDate, f.employeeNum, f.shiftAssigned
        ) - 1) / 100,
        f.attendanceDate,
        f.employeeNum,
        f.shiftAssigned,
        dbo.fn_PayrollRowHash(
            f.attendanceDate, f.employeeNum, f.shiftAssigned, f.totalShiftsWorked,
            f.clock1Adj, f.clock2Adj, f.clock3Adj, f.clock4Adj,
            f.clockInLateAdj, f.clockOutEarlyAdj, f.clockOutLateAdj,
            f.totalWorkingMinutesAdj, f.totalOtMinutesAdj, f.dayMinutesAdj, f.nightMinutesAdj,
            f.totalManDay, f.punchStatusFlag
        )
    FROM dbo.tbl_AttendancePayrollFinal f
    JOIN dbo.tbl_AttendancePayrollPeriod p
        ON p.periodMonth = DATEFROMPARTS(YEAR(f.attendanceDate), MONTH(f.attendanceDate), 1)
    WHERE p.periodStatus = 'LOCKED';

    CREATE TABLE #SnapCheck (
        periodMonth DATE NOT NULL,
        lockVersion INT NOT NULL,
        bucketId INT NOT NULL,
        attendanceDate DATE NOT NULL,
        employeeNum VARCHAR(50) NOT NULL,
        shiftAssigned VARCHAR(50) NOT NULL,
        rowHash CHAR(64) NOT NULL
    );
    INSERT INTO #SnapCheck (periodMonth, lockVersion, bucketId, attendanceDate, employeeNum, shiftAssigned, rowHash)
    SELECT
        s.periodMonth,
        s.lockVersion,
        (ROW_NUMBER() OVER (
            PARTITION BY s.periodMonth, s.lockVersion
            ORDER BY s.attendanceDate, s.employeeNum, s.shiftAssigned
        ) - 1) / 100,
        s.attendanceDate,
        s.employeeNum,
        s.shiftAssigned,
        s.rowHash
    FROM dbo.tbl_AttendancePayrollSnapshot s
    JOIN dbo.tbl_AttendancePayrollPeriod p
        ON p.periodMonth = s.periodMonth AND p.lockVersion = s.lockVersion
    WHERE p.periodStatus = 'LOCKED';

    ;WITH CTE_LiveBuckets AS (
        SELECT DISTINCT periodMonth, bucketId FROM #LiveCheck
    ),
    CTE_LiveBucketHashes AS (
        SELECT
            b.periodMonth,
            b.bucketId,
            LOWER(CONVERT(VARCHAR(64), HASHBYTES('SHA2_256',
                ISNULL(STUFF((
                    SELECT '|' + r.rowHash
                    FROM #LiveCheck r
                    WHERE r.periodMonth = b.periodMonth AND r.bucketId = b.bucketId
                    ORDER BY r.attendanceDate, r.employeeNum, r.shiftAssigned
                    FOR XML PATH(''), TYPE
                ).value('.', 'VARCHAR(MAX)'), 1, 1, ''), '')
            ), 2)) AS bucketHash
        FROM CTE_LiveBuckets b
    ),
    CTE_LivePeriods AS (
        SELECT DISTINCT periodMonth FROM CTE_LiveBucketHashes
    ),
    CTE_Live AS (
        SELECT
            lp.periodMonth,
            LOWER(CONVERT(CHAR(64), HASHBYTES('SHA2_256',
                ISNULL(STUFF((
                    SELECT '|' + bh.bucketHash
                    FROM CTE_LiveBucketHashes bh
                    WHERE bh.periodMonth = lp.periodMonth
                    ORDER BY bh.bucketId
                    FOR XML PATH(''), TYPE
                ).value('.', 'VARCHAR(MAX)'), 1, 1, ''), '')
            ), 2)) AS liveChecksum
        FROM CTE_LivePeriods lp
    ),
    CTE_SnapBuckets AS (
        SELECT DISTINCT periodMonth, lockVersion, bucketId FROM #SnapCheck
    ),
    CTE_SnapBucketHashes AS (
        SELECT
            b.periodMonth,
            b.lockVersion,
            b.bucketId,
            LOWER(CONVERT(VARCHAR(64), HASHBYTES('SHA2_256',
                ISNULL(STUFF((
                    SELECT '|' + r.rowHash
                    FROM #SnapCheck r
                    WHERE r.periodMonth = b.periodMonth AND r.lockVersion = b.lockVersion AND r.bucketId = b.bucketId
                    ORDER BY r.attendanceDate, r.employeeNum, r.shiftAssigned
                    FOR XML PATH(''), TYPE
                ).value('.', 'VARCHAR(MAX)'), 1, 1, ''), '')
            ), 2)) AS bucketHash
        FROM CTE_SnapBuckets b
    ),
    CTE_SnapPeriods AS (
        SELECT DISTINCT periodMonth, lockVersion FROM CTE_SnapBucketHashes
    ),
    CTE_Snap AS (
        SELECT
            sp.periodMonth,
            sp.lockVersion,
            LOWER(CONVERT(CHAR(64), HASHBYTES('SHA2_256',
                ISNULL(STUFF((
                    SELECT '|' + bh.bucketHash
                    FROM CTE_SnapBucketHashes bh
                    WHERE bh.periodMonth = sp.periodMonth AND bh.lockVersion = sp.lockVersion
                    ORDER BY bh.bucketId
                    FOR XML PATH(''), TYPE
                ).value('.', 'VARCHAR(MAX)'), 1, 1, ''), '')
            ), 2)) AS snapChecksum
        FROM CTE_SnapPeriods sp
    )
    SELECT
        p.periodMonth,
        p.lockVersion,
        p.finalChecksum AS storedChecksum,
        l.liveChecksum,
        sn.snapChecksum,
        CASE WHEN p.finalChecksum = l.liveChecksum AND p.finalChecksum = sn.snapChecksum THEN 'OK' ELSE 'MISMATCH' END AS integrityStatus
    FROM dbo.tbl_AttendancePayrollPeriod p
    LEFT JOIN CTE_Live l ON l.periodMonth = p.periodMonth
    LEFT JOIN CTE_Snap sn ON sn.periodMonth = p.periodMonth AND sn.lockVersion = p.lockVersion
    WHERE p.periodStatus = 'LOCKED'
    ORDER BY p.periodMonth;

    DROP TABLE #LiveCheck;
    DROP TABLE #SnapCheck;
END;
GO
