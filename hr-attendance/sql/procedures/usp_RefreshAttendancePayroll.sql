CREATE OR ALTER PROCEDURE dbo.usp_RefreshAttendancePayroll
    @startDate DATE = NULL,
    @endDate DATE = NULL,
    @RunMode VARCHAR(10) = 'FINAL',
    @AllowLockedOverride BIT = 0
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;

    DECLARE @RunId UNIQUEIDENTIFIER = NEWID();
    IF @RunMode IS NULL OR @RunMode NOT IN ('PRELIM', 'FINAL')
        THROW 51020, '@RunMode must be ''PRELIM'' or ''FINAL''.', 1;

    IF @startDate IS NULL
        THROW 51021, '@startDate is required; full-table TRUNCATE refresh is disabled.', 1;

    IF @endDate IS NULL
        SET @endDate = @startDate;

    IF @startDate > @endDate
        THROW 51022, '@startDate cannot be after @endDate.', 1;

    BEGIN TRAN;

    DECLARE @LockResult INT;
    EXEC @LockResult = sp_getapplock
        @Resource = 'AttendancePayrollMutex',
        @LockMode = 'Exclusive',
        @LockOwner = 'Transaction',
        @LockTimeout = 15000;
    IF @LockResult < 0
        THROW 51023, 'Could not acquire AttendancePayrollMutex exclusive lock.', 1;

    CREATE TABLE #RequestedDates (
        attendanceDate DATE NOT NULL PRIMARY KEY,
        periodMonth DATE NOT NULL
    );

    ;WITH CTE_DateSpan AS (
        SELECT @startDate AS dt
        UNION ALL
        SELECT DATEADD(DAY, 1, dt) FROM CTE_DateSpan WHERE dt < @endDate
    )
    INSERT INTO #RequestedDates (attendanceDate, periodMonth)
    SELECT dt, DATEFROMPARTS(YEAR(dt), MONTH(dt), 1)
    FROM CTE_DateSpan
    OPTION (MAXRECURSION 400);

    -- Auto-register any unseen OPEN month so period tracking is always populated
    INSERT INTO dbo.tbl_AttendancePayrollPeriod (periodMonth, periodStatus, createdDate, updatedDate)
    SELECT DISTINCT r.periodMonth, 'OPEN', GETDATE(), GETDATE()
    FROM #RequestedDates r
    WHERE NOT EXISTS (
        SELECT 1 FROM dbo.tbl_AttendancePayrollPeriod p WHERE p.periodMonth = r.periodMonth
    );

    -- Check locked/verified months in the requested window
    IF ISNULL(@AllowLockedOverride, 0) = 1 AND EXISTS (
        SELECT 1
        FROM (SELECT DISTINCT periodMonth FROM #RequestedDates) r
        JOIN dbo.tbl_AttendancePayrollPeriod p ON p.periodMonth = r.periodMonth
        WHERE p.periodStatus IN ('VERIFIED', 'LOCKED')
    )
    BEGIN
        THROW 51024, 'Period is VERIFIED or LOCKED. Call dbo.usp_ReopenPayrollPeriod with a reason before refreshing.', 1;
    END;

    -- Log any VERIFIED/LOCKED months that are skipped by default rolling runs
    INSERT INTO dbo.tbl_AttendancePayrollPeriodAudit (periodMonth, eventType, runMode, reason, details, eventDate)
    SELECT DISTINCT
        r.periodMonth,
        'REFRESH_SKIPPED_LOCKED',
        @RunMode,
        N'Skipped verified/locked period during rolling refresh',
        CONCAT(N'requested=', CONVERT(VARCHAR(10), @startDate, 23), N'..', CONVERT(VARCHAR(10), @endDate, 23), N'; status=', p.periodStatus),
        GETDATE()
    FROM #RequestedDates r
    JOIN dbo.tbl_AttendancePayrollPeriod p ON p.periodMonth = r.periodMonth
    WHERE p.periodStatus IN ('VERIFIED', 'LOCKED');

    CREATE TABLE #EligibleDates (
        attendanceDate DATE NOT NULL PRIMARY KEY
    );
    INSERT INTO #EligibleDates (attendanceDate)
    SELECT r.attendanceDate
    FROM #RequestedDates r
    JOIN dbo.tbl_AttendancePayrollPeriod p ON p.periodMonth = r.periodMonth
    WHERE p.periodStatus IN ('OPEN', 'REOPENED');

    IF NOT EXISTS (SELECT 1 FROM #EligibleDates)
    BEGIN
        COMMIT TRAN;
        RETURN;
    END;

    /* Clear only eligible target dates inside transaction */
    IF @RunMode = 'PRELIM'
        DELETE t
        FROM dbo.tbl_AttendancePayrollPrelim t
        INNER JOIN #EligibleDates e ON e.attendanceDate = t.attendanceDate;
    ELSE
        DELETE t
        FROM dbo.tbl_AttendancePayrollFinal t
        INNER JOIN #EligibleDates e ON e.attendanceDate = t.attendanceDate;

    /* 1. STAGE: BASE ATTENDANCE DATA */
    TRUNCATE TABLE dbo.stg_AttendanceBase;

    IF @RunMode = 'PRELIM'
    BEGIN
        INSERT INTO dbo.stg_AttendanceBase
        SELECT
            ROW_NUMBER() OVER(ORDER BY tc.attendanceDate, tc.employeeNum, tc.shiftAssigned) AS attendanceRowId,
            tc.employeeNum, tc.employeeName, tc.employeeNickName,
            COALESCE(CAST(nv.MaChamCong AS VARCHAR(50)), tc.employeeNum) AS deviceEmployeeCode,
            ISNULL(pb.TenPhongBan, '') AS deptName,
            nv.ChucVu AS title, kv.TenKhuVuc AS branch,
            CAST(tc.attendanceDate AS DATE) AS attendanceDate, tc.dayOfWeek AS dayOfWeekName, tc.shiftAssigned,
            CAST(ca.GioVaoLamViec AS TIME) AS shiftStartTime, CAST(ca.GioKetThucLamViec AS TIME) AS shiftEndTime,
            CASE WHEN tc.shiftAssigned IS NOT NULL AND tc.shiftAssigned <> '' THEN 1 ELSE 0 END AS isScheduledShift,
            0 AS allowCheckOutEarly, ISNULL(tc.allowCheckInEarly, 0) AS allowCheckInEarly, ISNULL(tc.allowCheckOutLate, 0) AS allowCheckOutLate, 0 AS allowMissingTime,
            nv.NgayVaoLamViec AS employeeHireDate, nv.NghiViecTamThoi AS isTemporarilyInactive, nv.MaCongTy AS companyCode,
            nl.TenNgayLe AS holidayName, nl.HeSo AS holidayOtMultiplier, CASE WHEN nl.MaNgayLe IS NOT NULL THEN 1 ELSE 0 END AS isPublicHoliday,
            CASE WHEN wf.Chon = 1 THEN 1 ELSE 0 END AS isWeekend, ISNULL(sc.NumShifts, 1) AS totalShiftsWorked,
            CASE WHEN ISNULL(sc.NumShifts, 1) > 1 THEN CAST(sc.NumShifts AS VARCHAR(10)) + ' Shifts' ELSE '1 Shift' END AS shiftCountFlag,
            'tbl_attendanceSched-System' AS timeTrackingSystem, GETDATE() AS extractedDate,
            DATEADD(MINUTE, DATEDIFF(MINUTE, CAST('00:00:00' AS TIME), CAST(ca.GioVaoLamViec AS TIME)), CAST(CAST(tc.attendanceDate AS DATE) AS DATETIME)) AS BaseStartDT,
            CASE WHEN CAST(ca.GioKetThucLamViec AS TIME) < CAST(ca.GioVaoLamViec AS TIME)
                 THEN DATEADD(DAY, 1, DATEADD(MINUTE, DATEDIFF(MINUTE, CAST('00:00:00' AS TIME), CAST(ca.GioKetThucLamViec AS TIME)), CAST(CAST(tc.attendanceDate AS DATE) AS DATETIME)))
                 ELSE DATEADD(MINUTE, DATEDIFF(MINUTE, CAST('00:00:00' AS TIME), CAST(ca.GioKetThucLamViec AS TIME)), CAST(CAST(tc.attendanceDate AS DATE) AS DATETIME)) END AS BaseEndDT
        FROM dbo.tbl_attendanceSchedDailyReview tc
        OUTER APPLY (SELECT TOP 1 n.MaChamCong, n.MaCongTy, n.MaKhuVuc, n.MaPhongBan, n.MaChucVu, n.ChucVu, n.NgayVaoLamViec, n.NghiViecTamThoi FROM dbo.NHANVIEN n WHERE n.MaNhanVien = tc.employeeNum OR CAST(n.MaChamCong AS VARCHAR(50)) = tc.employeeNum ORDER BY CASE WHEN n.MaNhanVien = tc.employeeNum THEN 0 ELSE 1 END) nv
        OUTER APPLY (SELECT TOP 1 s.GioVaoLamViec, s.GioKetThucLamViec FROM dbo.CaLamViecNew s WHERE s.CaLamViec = tc.shiftAssigned ORDER BY s.MaCaLamViec) ca
        OUTER APPLY (SELECT TOP 1 p.TenPhongBan FROM dbo.PHONGBAN p WHERE p.MaPhongBan = nv.MaPhongBan) pb
        OUTER APPLY (SELECT TOP 1 k.TenKhuVuc FROM dbo.KHUVUC k WHERE k.MaKhuVuc = nv.MaKhuVuc) kv
        OUTER APPLY (SELECT TOP 1 h.TenNgayLe, h.HeSo, h.MaNgayLe FROM dbo.NGAYLE h WHERE CAST(h.Ngay AS DATE) = CAST(tc.attendanceDate AS DATE)) nl
        OUTER APPLY (SELECT TOP 1 w.Chon FROM dbo.NGAYCUOITUAN w WHERE w.Thu = tc.dayOfWeek) wf
        OUTER APPLY (SELECT COUNT(1) AS NumShifts FROM dbo.tbl_attendanceSchedDailyReview s2 WHERE s2.employeeNum = tc.employeeNum AND s2.attendanceDate = tc.attendanceDate) sc
        WHERE EXISTS (SELECT 1 FROM #EligibleDates e WHERE e.attendanceDate = tc.attendanceDate);
    END
    ELSE
    BEGIN
        INSERT INTO dbo.stg_AttendanceBase
        SELECT
            ROW_NUMBER() OVER(ORDER BY tc.attendanceDate, tc.employeeNum, tc.shiftAssigned) AS attendanceRowId,
            tc.employeeNum, tc.employeeName, tc.employeeNickName,
            COALESCE(CAST(nv.MaChamCong AS VARCHAR(50)), tc.employeeNum) AS deviceEmployeeCode,
            ISNULL(pb.TenPhongBan, '') AS deptName,
            nv.ChucVu AS title, kv.TenKhuVuc AS branch,
            CAST(tc.attendanceDate AS DATE) AS attendanceDate, tc.dayOfWeek AS dayOfWeekName, tc.shiftAssigned,
            CAST(ca.GioVaoLamViec AS TIME) AS shiftStartTime, CAST(ca.GioKetThucLamViec AS TIME) AS shiftEndTime,
            CASE WHEN tc.shiftAssigned IS NOT NULL AND tc.shiftAssigned <> '' THEN 1 ELSE 0 END AS isScheduledShift,
            0 AS allowCheckOutEarly, ISNULL(tc.allowCheckInEarly, 0) AS allowCheckInEarly, ISNULL(tc.allowCheckOutLate, 0) AS allowCheckOutLate, 0 AS allowMissingTime,
            nv.NgayVaoLamViec AS employeeHireDate, nv.NghiViecTamThoi AS isTemporarilyInactive, nv.MaCongTy AS companyCode,
            nl.TenNgayLe AS holidayName, nl.HeSo AS holidayOtMultiplier, CASE WHEN nl.MaNgayLe IS NOT NULL THEN 1 ELSE 0 END AS isPublicHoliday,
            CASE WHEN wf.Chon = 1 THEN 1 ELSE 0 END AS isWeekend, ISNULL(sc.NumShifts, 1) AS totalShiftsWorked,
            CASE WHEN ISNULL(sc.NumShifts, 1) > 1 THEN CAST(sc.NumShifts AS VARCHAR(10)) + ' Shifts' ELSE '1 Shift' END AS shiftCountFlag,
            'tbl_attendanceSched-System' AS timeTrackingSystem, GETDATE() AS extractedDate,
            DATEADD(MINUTE, DATEDIFF(MINUTE, CAST('00:00:00' AS TIME), CAST(ca.GioVaoLamViec AS TIME)), CAST(CAST(tc.attendanceDate AS DATE) AS DATETIME)) AS BaseStartDT,
            CASE WHEN CAST(ca.GioKetThucLamViec AS TIME) < CAST(ca.GioVaoLamViec AS TIME)
                 THEN DATEADD(DAY, 1, DATEADD(MINUTE, DATEDIFF(MINUTE, CAST('00:00:00' AS TIME), CAST(ca.GioKetThucLamViec AS TIME)), CAST(CAST(tc.attendanceDate AS DATE) AS DATETIME)))
                 ELSE DATEADD(MINUTE, DATEDIFF(MINUTE, CAST('00:00:00' AS TIME), CAST(ca.GioKetThucLamViec AS TIME)), CAST(CAST(tc.attendanceDate AS DATE) AS DATETIME)) END AS BaseEndDT
        FROM dbo.tbl_attendanceSchedDailyApproved tc
        OUTER APPLY (SELECT TOP 1 n.MaChamCong, n.MaCongTy, n.MaKhuVuc, n.MaPhongBan, n.MaChucVu, n.ChucVu, n.NgayVaoLamViec, n.NghiViecTamThoi FROM dbo.NHANVIEN n WHERE n.MaNhanVien = tc.employeeNum OR CAST(n.MaChamCong AS VARCHAR(50)) = tc.employeeNum ORDER BY CASE WHEN n.MaNhanVien = tc.employeeNum THEN 0 ELSE 1 END) nv
        OUTER APPLY (SELECT TOP 1 s.GioVaoLamViec, s.GioKetThucLamViec FROM dbo.CaLamViecNew s WHERE s.CaLamViec = tc.shiftAssigned ORDER BY s.MaCaLamViec) ca
        OUTER APPLY (SELECT TOP 1 p.TenPhongBan FROM dbo.PHONGBAN p WHERE p.MaPhongBan = nv.MaPhongBan) pb
        OUTER APPLY (SELECT TOP 1 k.TenKhuVuc FROM dbo.KHUVUC k WHERE k.MaKhuVuc = nv.MaKhuVuc) kv
        OUTER APPLY (SELECT TOP 1 h.TenNgayLe, h.HeSo, h.MaNgayLe FROM dbo.NGAYLE h WHERE CAST(h.Ngay AS DATE) = CAST(tc.attendanceDate AS DATE)) nl
        OUTER APPLY (SELECT TOP 1 w.Chon FROM dbo.NGAYCUOITUAN w WHERE w.Thu = tc.dayOfWeek) wf
        OUTER APPLY (SELECT COUNT(1) AS NumShifts FROM dbo.tbl_attendanceSchedDailyApproved s2 WHERE s2.employeeNum = tc.employeeNum AND s2.attendanceDate = tc.attendanceDate AND ISNULL(s2.IsDeleted,0) = 0) sc
        WHERE ISNULL(tc.IsDeleted, 0) = 0
          AND EXISTS (SELECT 1 FROM #EligibleDates e WHERE e.attendanceDate = tc.attendanceDate);
    END

    /* 1b. RULE 1: UNSCHEDULED PUNCH DAYS FOR SPECIAL EMPLOYEES (PMK00018, PMK00062) */
    DECLARE @BaseMaxRowId INT = (SELECT ISNULL(MAX(attendanceRowId), 0) FROM dbo.stg_AttendanceBase);
    ;WITH CTE_SpecialPunchDays AS (
        SELECT n.MaNhanVien AS employeeNum,
               MAX(n.TenNhanVien) AS employeeName,
               MAX(n.TenChamCong) AS employeeNickName,
               MAX(COALESCE(CAST(n.MaChamCong AS VARCHAR(50)), n.MaNhanVien)) AS deviceEmployeeCode,
               MAX(ISNULL(pb.TenPhongBan, '')) AS deptName,
               MAX(n.ChucVu) AS title,
               MAX(ISNULL(kv.TenKhuVuc, 'CN2')) AS branch,
               CAST(c.GioCham AS DATE) AS attendanceDate,
               MAX(n.NgayVaoLamViec) AS employeeHireDate,
               MAX(CAST(n.NghiViecTamThoi AS INT)) AS isTemporarilyInactive,
               MAX(n.MaCongTy) AS companyCode
        FROM dbo.CheckInOut c
        INNER JOIN dbo.NHANVIEN n
            ON CAST(n.MaChamCong AS VARCHAR(50)) = CAST(c.MaChamCong AS VARCHAR(50))
        OUTER APPLY (SELECT TOP 1 p.TenPhongBan FROM dbo.PHONGBAN p WHERE p.MaPhongBan = n.MaPhongBan) pb
        OUTER APPLY (SELECT TOP 1 k.TenKhuVuc FROM dbo.KHUVUC k WHERE k.MaKhuVuc = n.MaKhuVuc) kv
        WHERE n.MaNhanVien IN ('PMK00018', 'PMK00062')
          AND EXISTS (SELECT 1 FROM #EligibleDates e WHERE e.attendanceDate = CAST(c.GioCham AS DATE))
          AND NOT EXISTS (
              SELECT 1 FROM dbo.stg_AttendanceBase b
              WHERE b.employeeNum = n.MaNhanVien
                AND b.attendanceDate = CAST(c.GioCham AS DATE)
          )
        GROUP BY n.MaNhanVien, CAST(c.GioCham AS DATE)
    )
    INSERT INTO dbo.stg_AttendanceBase
    SELECT
        @BaseMaxRowId + ROW_NUMBER() OVER (ORDER BY s.attendanceDate, s.employeeNum) AS attendanceRowId,
        s.employeeNum, s.employeeName, s.employeeNickName, s.deviceEmployeeCode,
        s.deptName, s.title, s.branch, s.attendanceDate,
        CASE DATEPART(WEEKDAY, s.attendanceDate)
            WHEN 1 THEN N'Chủ nhật' WHEN 2 THEN N'Thứ hai' WHEN 3 THEN N'Thứ ba'
            WHEN 4 THEN N'Thứ tư' WHEN 5 THEN N'Thứ năm' WHEN 6 THEN N'Thứ sáu'
            ELSE N'Thứ bảy' END AS dayOfWeekName,
        'AUTO_10H' AS shiftAssigned,
        NULL AS shiftStartTime, NULL AS shiftEndTime, 0 AS isScheduledShift,
        0 AS allowCheckOutEarly, 1 AS allowCheckInEarly, 1 AS allowCheckOutLate, 0 AS allowMissingTime,
        s.employeeHireDate, s.isTemporarilyInactive, s.companyCode,
        nl.TenNgayLe AS holidayName, nl.HeSo AS holidayOtMultiplier,
        CASE WHEN nl.MaNgayLe IS NOT NULL THEN 1 ELSE 0 END AS isPublicHoliday,
        0 AS isWeekend, 1 AS totalShiftsWorked, '1 Shift' AS shiftCountFlag,
        'CheckInOut-Auto10H' AS timeTrackingSystem, GETDATE() AS extractedDate,
        DATEADD(HOUR, 5, CAST(s.attendanceDate AS DATETIME)) AS BaseStartDT,
        DATEADD(HOUR, 19, CAST(s.attendanceDate AS DATETIME)) AS BaseEndDT
    FROM CTE_SpecialPunchDays s
    OUTER APPLY (SELECT TOP 1 h.TenNgayLe, h.HeSo, h.MaNgayLe FROM dbo.NGAYLE h WHERE CAST(h.Ngay AS DATE) = s.attendanceDate) nl;

    /* 1c. APPROVED AD-HOC CALLBACK SESSIONS (PHAT_SINH) */
    DECLARE @BaseMaxRowId2 INT = (SELECT ISNULL(MAX(attendanceRowId), 0) FROM dbo.stg_AttendanceBase);
    INSERT INTO dbo.stg_AttendanceBase
    SELECT
        @BaseMaxRowId2 + ROW_NUMBER() OVER (ORDER BY a.attendanceDate, a.employeeNum, a.startDate) AS attendanceRowId,
        a.employeeNum,
        COALESCE(NULLIF(LTRIM(RTRIM(a.employeeName)), N''), nv.TenNhanVien) AS employeeName,
        COALESCE(NULLIF(LTRIM(RTRIM(a.employeeNickName)), N''), nv.TenChamCong) AS employeeNickName,
        COALESCE(CAST(nv.MaChamCong AS VARCHAR(50)), a.employeeNum) AS deviceEmployeeCode,
        ISNULL(pb.TenPhongBan, '') AS deptName,
        nv.ChucVu AS title,
        kv.TenKhuVuc AS branch,
        a.attendanceDate,
        CASE DATEPART(WEEKDAY, a.attendanceDate)
            WHEN 1 THEN N'Chủ nhật' WHEN 2 THEN N'Thứ hai' WHEN 3 THEN N'Thứ ba'
            WHEN 4 THEN N'Thứ tư' WHEN 5 THEN N'Thứ năm' WHEN 6 THEN N'Thứ sáu'
            ELSE N'Thứ bảy' END AS dayOfWeekName,
        'PHAT_SINH_' + REPLACE(CONVERT(VARCHAR(5), CAST(a.startDate AS TIME), 108), ':', '') AS shiftAssigned,
        CAST(a.startDate AS TIME) AS shiftStartTime,
        CAST(a.endDate AS TIME) AS shiftEndTime,
        1 AS isScheduledShift,
        0 AS allowCheckOutEarly,
        a.allowCheckInEarly,
        a.allowCheckOutLate,
        0 AS allowMissingTime,
        nv.NgayVaoLamViec AS employeeHireDate,
        nv.NghiViecTamThoi AS isTemporarilyInactive,
        nv.MaCongTy AS companyCode,
        nl.TenNgayLe AS holidayName,
        nl.HeSo AS holidayOtMultiplier,
        CASE WHEN nl.MaNgayLe IS NOT NULL THEN 1 ELSE 0 END AS isPublicHoliday,
        0 AS isWeekend,
        1 AS totalShiftsWorked,
        '1 Shift' AS shiftCountFlag,
        'AdhocApproved-System' AS timeTrackingSystem,
        GETDATE() AS extractedDate,
        a.startDate AS BaseStartDT,
        a.endDate AS BaseEndDT
    FROM dbo.tbl_AttendanceExtraShiftApproved a
    OUTER APPLY (SELECT TOP 1 n.MaChamCong, n.TenNhanVien, n.TenChamCong, n.MaCongTy, n.MaKhuVuc, n.MaPhongBan, n.ChucVu, n.NgayVaoLamViec, n.NghiViecTamThoi FROM dbo.NHANVIEN n WHERE n.MaNhanVien = a.employeeNum OR CAST(n.MaChamCong AS VARCHAR(50)) = a.employeeNum ORDER BY CASE WHEN n.MaNhanVien = a.employeeNum THEN 0 ELSE 1 END) nv
    OUTER APPLY (SELECT TOP 1 p.TenPhongBan FROM dbo.PHONGBAN p WHERE p.MaPhongBan = nv.MaPhongBan) pb
    OUTER APPLY (SELECT TOP 1 k.TenKhuVuc FROM dbo.KHUVUC k WHERE k.MaKhuVuc = nv.MaKhuVuc) kv
    OUTER APPLY (SELECT TOP 1 h.TenNgayLe, h.HeSo, h.MaNgayLe FROM dbo.NGAYLE h WHERE CAST(h.Ngay AS DATE) = a.attendanceDate) nl
    WHERE ISNULL(a.IsDeleted, 0) = 0
      AND EXISTS (SELECT 1 FROM #EligibleDates e WHERE e.attendanceDate = a.attendanceDate);

    /* 2. STAGE: PROCESSED PUNCHES */
    TRUNCATE TABLE dbo.stg_AttendanceProcessedPunches;
    CREATE TABLE #NeighborDates (
        attendanceDate DATE NOT NULL PRIMARY KEY
    );
    INSERT INTO #NeighborDates (attendanceDate)
    SELECT DISTINCT d.dt
    FROM #EligibleDates e
    CROSS APPLY (VALUES (DATEADD(DAY, -1, e.attendanceDate)), (DATEADD(DAY, 1, e.attendanceDate))) d(dt)
    WHERE NOT EXISTS (SELECT 1 FROM #EligibleDates e2 WHERE e2.attendanceDate = d.dt);

    CREATE TABLE #ShiftEdges (
        attendanceRowId INT NULL,
        employeeNum VARCHAR(50) NOT NULL,
        attendanceDate DATE NOT NULL,
        BaseStartDT DATETIME NOT NULL,
        BaseEndDT DATETIME NOT NULL,
        allowCheckInEarly BIT NOT NULL DEFAULT 0,
        allowCheckOutLate BIT NOT NULL DEFAULT 0
    );
    INSERT INTO #ShiftEdges (attendanceRowId, employeeNum, attendanceDate, BaseStartDT, BaseEndDT, allowCheckInEarly, allowCheckOutLate)
    SELECT attendanceRowId, employeeNum, CAST(attendanceDate AS DATE), BaseStartDT, BaseEndDT, ISNULL(allowCheckInEarly, 0), ISNULL(allowCheckOutLate, 0)
    FROM dbo.stg_AttendanceBase
    WHERE shiftAssigned <> 'AUTO_10H' AND BaseStartDT IS NOT NULL AND BaseEndDT IS NOT NULL;

    IF @RunMode = 'PRELIM'
        INSERT INTO #ShiftEdges (attendanceRowId, employeeNum, attendanceDate, BaseStartDT, BaseEndDT, allowCheckInEarly, allowCheckOutLate)
        SELECT NULL,
               tc.employeeNum,
               CAST(tc.attendanceDate AS DATE),
               DATEADD(MINUTE, DATEDIFF(MINUTE, CAST('00:00:00' AS TIME), CAST(ca.GioVaoLamViec AS TIME)), CAST(CAST(tc.attendanceDate AS DATE) AS DATETIME)),
               CASE WHEN CAST(ca.GioKetThucLamViec AS TIME) < CAST(ca.GioVaoLamViec AS TIME)
                    THEN DATEADD(DAY, 1, DATEADD(MINUTE, DATEDIFF(MINUTE, CAST('00:00:00' AS TIME), CAST(ca.GioKetThucLamViec AS TIME)), CAST(CAST(tc.attendanceDate AS DATE) AS DATETIME)))
                    ELSE DATEADD(MINUTE, DATEDIFF(MINUTE, CAST('00:00:00' AS TIME), CAST(ca.GioKetThucLamViec AS TIME)), CAST(CAST(tc.attendanceDate AS DATE) AS DATETIME)) END,
               ISNULL(tc.allowCheckInEarly, 0),
               ISNULL(tc.allowCheckOutLate, 0)
        FROM dbo.tbl_attendanceSchedDailyReview tc
        OUTER APPLY (SELECT TOP 1 s.GioVaoLamViec, s.GioKetThucLamViec FROM dbo.CaLamViecNew s WHERE s.CaLamViec = tc.shiftAssigned ORDER BY s.MaCaLamViec) ca
        WHERE tc.shiftAssigned <> 'AUTO_10H'
          AND EXISTS (SELECT 1 FROM #NeighborDates n WHERE n.attendanceDate = CAST(tc.attendanceDate AS DATE))
          AND ca.GioVaoLamViec IS NOT NULL AND ca.GioKetThucLamViec IS NOT NULL;
    ELSE
        INSERT INTO #ShiftEdges (attendanceRowId, employeeNum, attendanceDate, BaseStartDT, BaseEndDT, allowCheckInEarly, allowCheckOutLate)
        SELECT NULL,
               tc.employeeNum,
               CAST(tc.attendanceDate AS DATE),
               DATEADD(MINUTE, DATEDIFF(MINUTE, CAST('00:00:00' AS TIME), CAST(ca.GioVaoLamViec AS TIME)), CAST(CAST(tc.attendanceDate AS DATE) AS DATETIME)),
               CASE WHEN CAST(ca.GioKetThucLamViec AS TIME) < CAST(ca.GioVaoLamViec AS TIME)
                    THEN DATEADD(DAY, 1, DATEADD(MINUTE, DATEDIFF(MINUTE, CAST('00:00:00' AS TIME), CAST(ca.GioKetThucLamViec AS TIME)), CAST(CAST(tc.attendanceDate AS DATE) AS DATETIME)))
                    ELSE DATEADD(MINUTE, DATEDIFF(MINUTE, CAST('00:00:00' AS TIME), CAST(ca.GioKetThucLamViec AS TIME)), CAST(CAST(tc.attendanceDate AS DATE) AS DATETIME)) END,
               ISNULL(tc.allowCheckInEarly, 0),
               ISNULL(tc.allowCheckOutLate, 0)
        FROM dbo.tbl_attendanceSchedDailyApproved tc
        OUTER APPLY (SELECT TOP 1 s.GioVaoLamViec, s.GioKetThucLamViec FROM dbo.CaLamViecNew s WHERE s.CaLamViec = tc.shiftAssigned ORDER BY s.MaCaLamViec) ca
        WHERE ISNULL(tc.IsDeleted, 0) = 0
          AND tc.shiftAssigned <> 'AUTO_10H'
          AND EXISTS (SELECT 1 FROM #NeighborDates n WHERE n.attendanceDate = CAST(tc.attendanceDate AS DATE))
          AND ca.GioVaoLamViec IS NOT NULL AND ca.GioKetThucLamViec IS NOT NULL;

    INSERT INTO #ShiftEdges (attendanceRowId, employeeNum, attendanceDate, BaseStartDT, BaseEndDT, allowCheckInEarly, allowCheckOutLate)
    SELECT NULL, a.employeeNum, a.attendanceDate, a.startDate, a.endDate, ISNULL(a.allowCheckInEarly, 1), ISNULL(a.allowCheckOutLate, 1)
    FROM dbo.tbl_AttendanceExtraShiftApproved a
    WHERE ISNULL(a.IsDeleted, 0) = 0
      AND EXISTS (SELECT 1 FROM #NeighborDates n WHERE n.attendanceDate = a.attendanceDate);

    DECLARE @MinPunchDate DATETIME = (SELECT DATEADD(DAY, -1, MIN(CAST(attendanceDate AS DATETIME))) FROM #EligibleDates);
    DECLARE @MaxPunchDate DATETIME = (SELECT DATEADD(DAY, 2, MAX(CAST(attendanceDate AS DATETIME))) FROM #EligibleDates);

    SELECT CAST(c.MaChamCong AS VARCHAR(50)) AS deviceCode,
           c.GioCham,
           LAG(c.GioCham) OVER (PARTITION BY CAST(c.MaChamCong AS VARCHAR(50)) ORDER BY c.GioCham) AS PrevPunchDT,
           LEAD(c.GioCham) OVER (PARTITION BY CAST(c.MaChamCong AS VARCHAR(50)) ORDER BY c.GioCham) AS NextPunchDT
    INTO #EmployeePunches
    FROM dbo.CheckInOut c
    WHERE c.GioCham >= @MinPunchDate AND c.GioCham < @MaxPunchDate;

    WITH CTE_Seq AS (
        SELECT e.attendanceRowId, e.employeeNum, e.attendanceDate, e.BaseStartDT, e.BaseEndDT,
               LEAD(e.BaseStartDT) OVER (PARTITION BY e.employeeNum ORDER BY e.BaseStartDT, e.BaseEndDT, ISNULL(e.attendanceRowId, 0)) AS nStart,
               LEAD(e.attendanceDate) OVER (PARTITION BY e.employeeNum ORDER BY e.BaseStartDT, e.BaseEndDT, ISNULL(e.attendanceRowId, 0)) AS nDate,
               LEAD(e.allowCheckInEarly) OVER (PARTITION BY e.employeeNum ORDER BY e.BaseStartDT, e.BaseEndDT, ISNULL(e.attendanceRowId, 0)) AS nEarly,
               LAG(e.BaseEndDT) OVER (PARTITION BY e.employeeNum ORDER BY e.BaseStartDT, e.BaseEndDT, ISNULL(e.attendanceRowId, 0)) AS pEnd,
               LAG(e.attendanceDate) OVER (PARTITION BY e.employeeNum ORDER BY e.BaseStartDT, e.BaseEndDT, ISNULL(e.attendanceRowId, 0)) AS pDate,
               LAG(e.allowCheckOutLate) OVER (PARTITION BY e.employeeNum ORDER BY e.BaseStartDT, e.BaseEndDT, ISNULL(e.attendanceRowId, 0)) AS pLate
        FROM #ShiftEdges e
    ),
    CTE_Sequence AS (
        SELECT b.*, b.BaseStartDT AS ShiftStartDT, b.BaseEndDT AS ShiftEndDT,
               CASE WHEN s.nStart IS NOT NULL AND (s.nDate = b.attendanceDate OR DATEDIFF(MINUTE, b.BaseEndDT, s.nStart) <= 600) THEN s.nStart END AS NextShiftStartDT,
               CASE WHEN s.pEnd IS NOT NULL AND (s.pDate = b.attendanceDate OR DATEDIFF(MINUTE, s.pEnd, b.BaseStartDT) <= 600) THEN s.pEnd END AS PrevShiftEndDT,
               ISNULL(s.nEarly, 0) AS NextAllowCheckInEarly,
               ISNULL(s.pLate, 0) AS PrevAllowCheckOutLate
        FROM dbo.stg_AttendanceBase b
        LEFT JOIN CTE_Seq s ON s.attendanceRowId = b.attendanceRowId
    ),
    CTE_Windows AS (
        SELECT s.*,
               ISNULL(CASE WHEN s.PrevShiftEndDT IS NOT NULL AND s.ShiftStartDT >= s.PrevShiftEndDT
                           THEN CASE WHEN DATEDIFF(MINUTE, s.PrevShiftEndDT, s.ShiftStartDT) <= 120 THEN DATEADD(MINUTE, -60, s.ShiftStartDT)
                                     WHEN s.PrevAllowCheckOutLate = 1 AND ISNULL(s.allowCheckInEarly, 0) = 0 AND DATEDIFF(MINUTE, s.PrevShiftEndDT, s.ShiftStartDT) > 60 THEN DATEADD(MINUTE, -30, s.ShiftStartDT)
                                     ELSE DATEADD(SECOND, DATEDIFF(SECOND, s.PrevShiftEndDT, s.ShiftStartDT) / 2, s.PrevShiftEndDT) END
                           ELSE DATEADD(MINUTE, -300, s.ShiftStartDT) END, CAST(s.attendanceDate AS DATETIME)) AS WindowStart,
               ISNULL(CASE WHEN s.NextShiftStartDT IS NOT NULL AND s.NextShiftStartDT >= s.ShiftEndDT
                           THEN CASE WHEN DATEDIFF(MINUTE, s.ShiftEndDT, s.NextShiftStartDT) <= 120 THEN DATEADD(MINUTE, 60, s.ShiftEndDT)
                                     WHEN ISNULL(s.allowCheckOutLate, 0) = 1 AND s.NextAllowCheckInEarly = 0 AND DATEDIFF(MINUTE, s.ShiftEndDT, s.NextShiftStartDT) > 60 THEN DATEADD(MINUTE, -30, s.NextShiftStartDT)
                                     ELSE DATEADD(SECOND, DATEDIFF(SECOND, s.ShiftEndDT, s.NextShiftStartDT) / 2, s.ShiftEndDT) END
                           ELSE DATEADD(MINUTE, 300, s.ShiftEndDT) END, DATEADD(DAY, 1, CAST(s.attendanceDate AS DATETIME))) AS WindowEnd
        FROM CTE_Sequence s
    ),
    CTE_TouchingMeta AS (
        /* Pool punches across same-day touching pairs (gap = 0, any >=2 punches)
           AND same-day gapped pairs (0 < gap <= 120m, strictly when BlockTotal = 2 outer punches only,
           e.g. PMK00184 Dec 3: 03:00-11:00 + 12:00-15:00 with [02:59, 14:59]).
           Also allow a manual approved PHAT_SINH_* (never PHAT_SINH_AUTO_*) to touch 1 main shift at gap = 0
           with early=0, late=0 (Option B for PMK00182 Dec 17-18).
           When Shift1.allowCheckOutLate=1 AND Shift2.allowCheckInEarly=1 on a gapped pair with BlockTotal=2,
           bridge the gap as continuous work (Shift1 ends at Shift2.start, no lunch subtraction). */
        SELECT w.*,
               CASE WHEN (
                         (w.shiftAssigned <> 'AUTO_10H' AND w.shiftAssigned NOT LIKE 'PHAT_SINH%'
                          AND w.totalShiftsWorked = 2
                          AND w.NextShiftStartDT >= w.ShiftEndDT
                          AND DATEDIFF(MINUTE, w.ShiftEndDT, w.NextShiftStartDT) <= 120)
                         OR (COALESCE(w.shiftAssigned, '') <> 'AUTO_10H'
                             AND COALESCE(w.shiftAssigned, '') NOT LIKE 'PHAT\_SINH\_AUTO\_%' ESCAPE '\'
                             AND SUM(CASE WHEN COALESCE(w.shiftAssigned, '') <> 'AUTO_10H' AND COALESCE(w.shiftAssigned, '') NOT LIKE 'PHAT\_SINH\_AUTO\_%' ESCAPE '\' THEN 1 ELSE 0 END) OVER (PARTITION BY w.employeeNum, w.attendanceDate) = 2
                             AND DATEDIFF(MINUTE, w.ShiftEndDT, w.NextShiftStartDT) = 0
                             AND ISNULL(w.allowCheckOutLate, 0) = 0
                             AND ISNULL(w.NextAllowCheckInEarly, 0) = 0)
                    )
                    AND LEAD(w.attendanceDate) OVER (PARTITION BY w.employeeNum, w.attendanceDate ORDER BY w.ShiftStartDT, w.ShiftEndDT, ISNULL(w.attendanceRowId, 0)) = w.attendanceDate
                    THEN 1 ELSE 0 END AS IsTouchFirst,
               CASE WHEN (
                         (w.shiftAssigned <> 'AUTO_10H' AND w.shiftAssigned NOT LIKE 'PHAT_SINH%'
                          AND w.totalShiftsWorked = 2
                          AND w.PrevShiftEndDT <= w.ShiftStartDT
                          AND DATEDIFF(MINUTE, w.PrevShiftEndDT, w.ShiftStartDT) <= 120)
                         OR (COALESCE(w.shiftAssigned, '') <> 'AUTO_10H'
                             AND COALESCE(w.shiftAssigned, '') NOT LIKE 'PHAT\_SINH\_AUTO\_%' ESCAPE '\'
                             AND SUM(CASE WHEN COALESCE(w.shiftAssigned, '') <> 'AUTO_10H' AND COALESCE(w.shiftAssigned, '') NOT LIKE 'PHAT\_SINH\_AUTO\_%' ESCAPE '\' THEN 1 ELSE 0 END) OVER (PARTITION BY w.employeeNum, w.attendanceDate) = 2
                             AND DATEDIFF(MINUTE, w.PrevShiftEndDT, w.ShiftStartDT) = 0
                             AND ISNULL(w.PrevAllowCheckOutLate, 0) = 0
                             AND ISNULL(w.allowCheckInEarly, 0) = 0)
                    )
                    AND LAG(w.attendanceDate) OVER (PARTITION BY w.employeeNum, w.attendanceDate ORDER BY w.ShiftStartDT, w.ShiftEndDT, ISNULL(w.attendanceRowId, 0)) = w.attendanceDate
                    THEN 1 ELSE 0 END AS IsTouchSecond,
               CASE WHEN w.NextShiftStartDT > w.ShiftEndDT OR w.PrevShiftEndDT < w.ShiftStartDT THEN 1 ELSE 0 END AS IsGappedPair,
               CASE WHEN (w.NextShiftStartDT > w.ShiftEndDT AND ISNULL(w.allowCheckOutLate, 0) = 1 AND ISNULL(w.NextAllowCheckInEarly, 0) = 1)
                      OR (w.PrevShiftEndDT < w.ShiftStartDT AND ISNULL(w.PrevAllowCheckOutLate, 0) = 1 AND ISNULL(w.allowCheckInEarly, 0) = 1)
                    THEN 1 ELSE 0 END AS IsLunchBridge,
               LAG(w.WindowStart) OVER (PARTITION BY w.employeeNum, w.attendanceDate ORDER BY w.ShiftStartDT, w.ShiftEndDT, ISNULL(w.attendanceRowId, 0)) AS PrevWinStart,
               LEAD(w.WindowEnd) OVER (PARTITION BY w.employeeNum, w.attendanceDate ORDER BY w.ShiftStartDT, w.ShiftEndDT, ISNULL(w.attendanceRowId, 0)) AS NextWinEnd
        FROM CTE_Windows w
    ),
    CTE_RawPunches AS (
        SELECT p.*, p4.clock1_raw, p4.clock2_raw, p4.clock3_raw, p4.clock4_raw, p4.last_raw, p4.clock1_dt, p4.clock2_dt, p4.clock3_dt, p4.clock4_dt, p4.last_dt, ne.nearest_end_raw, ne.nearest_end_dt, ISNULL(p4.TotalPunches, 0) AS TotalPunches,
               bp.BlockFirstDT, bp.BlockLastDT, bp.BlockFirstTime, bp.BlockLastTime, ISNULL(bp.BlockTotal, 0) AS BlockTotal,
               CASE WHEN p.IsTouchFirst = 1 THEN CASE WHEN p.IsGappedPair = 1 AND p.IsLunchBridge = 1 THEN p.NextShiftStartDT ELSE p.ShiftEndDT END
                    WHEN p.IsTouchSecond = 1 THEN p.ShiftStartDT END AS BlockBoundaryDT,
               CASE WHEN p.IsTouchFirst = 1 THEN CASE WHEN p.IsGappedPair = 1 AND p.IsLunchBridge = 1 THEN CAST(p.NextShiftStartDT AS TIME) ELSE p.shiftEndTime END
                    WHEN p.IsTouchSecond = 1 THEN p.shiftStartTime END AS BlockBoundaryTime
        FROM CTE_TouchingMeta p
        OUTER APPLY (
            SELECT TRY_CAST(MAX(CASE WHEN x.rn = 1 THEN x.GioCham END) AS TIME) AS clock1_raw,
                   TRY_CAST(MAX(CASE WHEN x.rn = 2 THEN x.GioCham END) AS TIME) AS clock2_raw,
                   TRY_CAST(MAX(CASE WHEN x.rn = 3 THEN x.GioCham END) AS TIME) AS clock3_raw,
                   TRY_CAST(MAX(CASE WHEN x.rn = 4 THEN x.GioCham END) AS TIME) AS clock4_raw,
                   TRY_CAST(MAX(x.GioCham) AS TIME) AS last_raw,
                   MAX(CASE WHEN x.rn = 1 THEN x.GioCham END) AS clock1_dt,
                   MAX(CASE WHEN x.rn = 2 THEN x.GioCham END) AS clock2_dt,
                   MAX(CASE WHEN x.rn = 3 THEN x.GioCham END) AS clock3_dt,
                   MAX(CASE WHEN x.rn = 4 THEN x.GioCham END) AS clock4_dt,
                   MAX(x.GioCham) AS last_dt,
                   MAX(x.rn) AS TotalPunches
            FROM (
                SELECT c.GioCham, ROW_NUMBER() OVER (ORDER BY c.GioCham ASC) AS rn
                FROM #EmployeePunches c
                WHERE c.deviceCode = p.deviceEmployeeCode
                  AND (
                      (p.shiftAssigned = 'AUTO_10H' AND c.GioCham >= CAST(p.attendanceDate AS DATETIME) AND c.GioCham < DATEADD(DAY, 1, CAST(p.attendanceDate AS DATETIME)))
                      OR (
                          p.shiftAssigned <> 'AUTO_10H'
                          AND c.GioCham > p.WindowStart AND c.GioCham <= p.WindowEnd
                          AND NOT (
                              c.GioCham < p.ShiftStartDT
                              AND c.PrevPunchDT IS NOT NULL AND c.PrevPunchDT <= p.WindowStart
                              AND c.NextPunchDT IS NOT NULL AND c.NextPunchDT <= p.WindowEnd
                              AND DATEDIFF(SECOND, c.PrevPunchDT, c.GioCham) < DATEDIFF(SECOND, c.GioCham, c.NextPunchDT)
                              AND ABS(DATEDIFF(SECOND, c.NextPunchDT, p.ShiftStartDT)) < ABS(DATEDIFF(SECOND, c.GioCham, p.ShiftStartDT))
                          )
                      )
                  )
            ) x
        ) p4
        OUTER APPLY (
            SELECT TOP 1 c.GioCham AS nearest_end_dt, TRY_CAST(c.GioCham AS TIME) AS nearest_end_raw
            FROM #EmployeePunches c
            WHERE c.deviceCode = p.deviceEmployeeCode
              AND p.shiftAssigned <> 'AUTO_10H'
              AND c.GioCham > p.WindowStart AND c.GioCham <= p.WindowEnd
              AND c.GioCham > p.ShiftStartDT
            ORDER BY ABS(DATEDIFF(SECOND, c.GioCham, p.ShiftEndDT)), c.GioCham ASC
        ) ne
        OUTER APPLY (
            SELECT MIN(bc.GioCham) AS BlockFirstDT,
                   MAX(bc.GioCham) AS BlockLastDT,
                   TRY_CAST(MIN(bc.GioCham) AS TIME) AS BlockFirstTime,
                   TRY_CAST(MAX(bc.GioCham) AS TIME) AS BlockLastTime,
                   COUNT(*) AS BlockTotal
            FROM #EmployeePunches bc
            WHERE (p.IsTouchFirst = 1 OR p.IsTouchSecond = 1)
              AND bc.deviceCode = p.deviceEmployeeCode
              AND bc.GioCham > (CASE WHEN p.IsTouchFirst = 1 THEN p.WindowStart ELSE p.PrevWinStart END)
              AND bc.GioCham <= (CASE WHEN p.IsTouchFirst = 1 THEN p.NextWinEnd ELSE p.WindowEnd END)
        ) bp
    ),
    CTE_Culled AS (
        SELECT p.*,
               CASE WHEN (p.IsTouchFirst = 1 OR p.IsTouchSecond = 1)
                         AND (
                             (p.IsGappedPair = 0 AND p.BlockTotal >= 2 AND p.BlockFirstDT < p.BlockBoundaryDT AND p.BlockLastDT > p.BlockBoundaryDT)
                             OR (p.IsGappedPair = 1 AND p.BlockTotal = 2 AND p.BlockFirstDT < (CASE WHEN p.IsTouchFirst = 1 THEN p.ShiftEndDT ELSE p.PrevShiftEndDT END)
                                                                       AND p.BlockLastDT > (CASE WHEN p.IsTouchFirst = 1 THEN p.NextShiftStartDT ELSE p.ShiftStartDT END))
                         )
                    THEN 1 ELSE 0 END AS UseTouchBlock,
               CASE WHEN p.TotalPunches = 3 AND p.NextShiftStartDT IS NOT NULL
                         AND (
                             (p.clock3_dt > p.ShiftEndDT AND DATEDIFF(SECOND, p.ShiftEndDT, p.clock3_dt) > DATEDIFF(SECOND, p.clock3_dt, p.NextShiftStartDT))
                             OR (p.NextShiftStartDT = p.ShiftEndDT AND p.clock3_dt >= DATEADD(MINUTE, -90, p.ShiftEndDT))
                         )
                    THEN 1 ELSE 0 END AS HasNext,
               CASE WHEN p.TotalPunches = 3 AND p.PrevShiftEndDT IS NOT NULL
                         AND (
                             (p.clock1_dt < p.ShiftStartDT AND DATEDIFF(SECOND, p.PrevShiftEndDT, p.clock1_dt) < DATEDIFF(SECOND, p.clock1_dt, p.ShiftStartDT))
                             OR (p.PrevShiftEndDT = p.ShiftStartDT AND p.clock1_dt <= DATEADD(MINUTE, 90, p.ShiftStartDT))
                         )
                    THEN 1 ELSE 0 END AS HasPrev
        FROM CTE_RawPunches p
    ),
    CTE_FinalPunches AS (
        SELECT c.*,
               spr.expectedPunches,
               db4.clusterCnt AS dbClusterCnt,
               db4.midCnt AS dbMidCnt,
               db4.preClusterCnt AS dbPreClusterCnt,
               db4.hasUni AS dbHasUni,
               CASE WHEN c.UseTouchBlock = 1 AND c.IsTouchFirst = 1 THEN c.BlockFirstTime
                    WHEN c.UseTouchBlock = 1 AND c.IsTouchSecond = 1 THEN c.BlockBoundaryTime
                    WHEN db4.hasUni = 1 THEN TRY_CAST(db4.db1_dt AS TIME)
                    WHEN c.HasNext = 1 THEN c.clock1_raw WHEN c.HasPrev = 1 THEN c.clock2_raw ELSE c.clock1_raw END AS c1,
               CASE WHEN c.UseTouchBlock = 1 AND c.IsTouchFirst = 1 THEN c.BlockBoundaryTime
                    WHEN c.UseTouchBlock = 1 AND c.IsTouchSecond = 1 THEN c.BlockLastTime
                    WHEN db4.hasUni = 1 AND spr.expectedPunches = 4 AND db4.midCnt = 2 THEN TRY_CAST(db4.db2_dt AS TIME)
                    WHEN db4.hasUni = 1 AND spr.expectedPunches = 4 THEN TRY_CAST(db4.db4_dt AS TIME)
                    WHEN db4.hasUni = 1 AND spr.expectedPunches = 2 THEN TRY_CAST(db4.db4_dt AS TIME)
                    WHEN c.shiftAssigned <> 'AUTO_10H' AND spr.expectedPunches = 2 AND c.HasNext = 0 AND c.HasPrev = 0 AND c.TotalPunches > 2
                        THEN CASE WHEN (ISNULL(c.allowCheckOutLate, 0) = 0 OR c.last_dt >= DATEADD(MINUTE, 120, c.ShiftEndDT)) AND c.nearest_end_raw IS NOT NULL AND c.nearest_end_dt < c.last_dt THEN c.nearest_end_raw ELSE c.last_raw END
                    WHEN c.HasNext = 1 THEN c.clock2_raw WHEN c.HasPrev = 1 THEN c.clock3_raw ELSE c.clock2_raw END AS c2,
               CASE WHEN c.UseTouchBlock = 1 THEN NULL
                    WHEN db4.hasUni = 1 AND spr.expectedPunches = 4 AND db4.midCnt = 2 THEN TRY_CAST(db4.db3_dt AS TIME)
                    WHEN db4.hasUni = 1 THEN NULL
                    WHEN c.shiftAssigned <> 'AUTO_10H' AND spr.expectedPunches = 2 AND c.HasNext = 0 AND c.HasPrev = 0 AND c.TotalPunches > 2 THEN NULL
                    WHEN c.HasNext = 1 THEN NULL WHEN c.HasPrev = 1 THEN c.clock4_raw ELSE c.clock3_raw END AS c3,
               CASE WHEN c.UseTouchBlock = 1 THEN NULL
                    WHEN db4.hasUni = 1 AND spr.expectedPunches = 4 AND db4.midCnt = 2 THEN TRY_CAST(db4.db4_dt AS TIME)
                    WHEN db4.hasUni = 1 THEN NULL
                    WHEN c.shiftAssigned <> 'AUTO_10H' AND spr.expectedPunches = 2 AND c.HasNext = 0 AND c.HasPrev = 0 AND c.TotalPunches > 2 THEN NULL
                    WHEN c.HasNext = 1 THEN NULL WHEN c.HasPrev = 1 THEN NULL ELSE c.clock4_raw END AS c4,
               CASE WHEN c.UseTouchBlock = 1 THEN c.BlockTotal
                    WHEN db4.hasUni = 1 AND spr.expectedPunches = 4 AND db4.midCnt = 2 THEN 4
                    WHEN db4.hasUni = 1 THEN c.TotalPunches
                    WHEN c.HasNext = 1 OR c.HasPrev = 1 THEN 2 ELSE c.TotalPunches END AS cTotal,
               CASE WHEN c.UseTouchBlock = 1 AND c.IsTouchFirst = 1 THEN c.BlockFirstDT
                    WHEN c.UseTouchBlock = 1 AND c.IsTouchSecond = 1 THEN c.BlockBoundaryDT
                    WHEN db4.hasUni = 1 THEN db4.db1_dt
                    WHEN c.HasPrev = 1 THEN c.clock2_dt ELSE c.clock1_dt END AS c1_dt,
               CASE WHEN c.UseTouchBlock = 1 AND c.IsTouchFirst = 1 THEN c.BlockBoundaryDT
                    WHEN c.UseTouchBlock = 1 AND c.IsTouchSecond = 1 THEN c.BlockLastDT
                    WHEN db4.hasUni = 1 AND spr.expectedPunches = 4 AND db4.midCnt = 2 THEN db4.db2_dt
                    WHEN db4.hasUni = 1 AND spr.expectedPunches = 4 THEN db4.db4_dt
                    WHEN db4.hasUni = 1 AND spr.expectedPunches = 2 THEN db4.db4_dt
                    WHEN c.shiftAssigned <> 'AUTO_10H' AND spr.expectedPunches = 2 AND c.HasNext = 0 AND c.HasPrev = 0 AND c.TotalPunches > 2
                        THEN CASE WHEN (ISNULL(c.allowCheckOutLate, 0) = 0 OR c.last_dt >= DATEADD(MINUTE, 120, c.ShiftEndDT)) AND c.nearest_end_dt IS NOT NULL AND c.nearest_end_dt < c.last_dt THEN c.nearest_end_dt ELSE c.last_dt END
                    WHEN c.HasNext = 1 THEN c.clock2_dt WHEN c.HasPrev = 1 THEN c.clock3_dt ELSE c.clock2_dt END AS c2_dt,
               CASE WHEN c.UseTouchBlock = 1 THEN NULL
                    WHEN db4.hasUni = 1 AND spr.expectedPunches = 4 AND db4.midCnt = 2 THEN db4.db3_dt
                    WHEN db4.hasUni = 1 THEN NULL
                    WHEN c.HasNext = 1 THEN c.clock2_dt WHEN c.HasPrev = 1 THEN c.clock3_dt ELSE c.clock3_dt END AS c3_dt,
               CASE WHEN c.UseTouchBlock = 1 THEN NULL
                    WHEN db4.hasUni = 1 AND spr.expectedPunches = 4 AND db4.midCnt = 2 THEN db4.db4_dt
                    WHEN db4.hasUni = 1 THEN NULL
                    WHEN c.HasNext = 1 THEN NULL WHEN c.HasPrev = 1 THEN NULL ELSE c.clock4_dt END AS c4_dt
        FROM CTE_Culled c
        OUTER APPLY (
            SELECT TOP 1 r.expectedPunches
            FROM dbo.tbl_ShiftPunchRules r
            WHERE r.isCurrent = 1
              AND UPPER(LTRIM(RTRIM(r.shiftCode))) COLLATE SQL_Latin1_General_CP1_CI_AI
                = UPPER(LTRIM(RTRIM(REPLACE(REPLACE(REPLACE(c.shiftAssigned, N'Đ', 'D'), N'đ', 'd'), N'Ð', 'D')))) COLLATE SQL_Latin1_General_CP1_CI_AI
            ORDER BY r.effectiveFrom DESC
        ) spr
        OUTER APPLY (
            /* Option C: Unified non-destructive 15m (900s) burst debounce + flag-aware outer selection
               for both expectedPunches=2 (when HasNext=0, HasPrev=0) and expectedPunches=4 shifts with excess punches.
               - IN cluster: latest cluster with c_min <= ShiftStartDT (fallback cluster 1).
                 Within IN cluster: earliest tap if allowCheckInEarly=1, else closest to ShiftStartDT.
               - OUT cluster: earliest cluster > in_cid with c_max >= ShiftEndDT (fallback last cluster > in_cid).
                 Within OUT cluster: latest tap if allowCheckOutLate=1, else closest to ShiftEndDT.
               - Middle clusters (exp=4): pair only when exactly 2 clusters sit between IN and OUT (conservative earliest OUT / latest IN).
                 If middle cluster count <> 2, preserve IN/OUT (never drop trailing OUT) and keep Excess Punches flag. */
            SELECT
                CASE WHEN MAX(cl.in_cid) IS NOT NULL AND MAX(cl.out_cid) IS NOT NULL THEN 1 ELSE 0 END AS hasUni,
                MAX(cl.clusterCnt) AS clusterCnt,
                MAX(cl.preClusterCnt) AS preClusterCnt,
                MAX(cl.midCnt) AS midCnt,
                CASE WHEN ISNULL(c.allowCheckInEarly, 0) = 1
                     THEN MAX(CASE WHEN cl.clusterId = cl.in_cid THEN cl.c_min END)
                     ELSE MAX(CASE WHEN cl.clusterId = cl.in_cid THEN cl.c_near_start END) END AS db1_dt,
                MAX(CASE WHEN cl.clusterId > cl.in_cid AND cl.clusterId < cl.out_cid AND cl.mid_rn = 1 THEN cl.c_min END) AS db2_dt,
                MAX(CASE WHEN cl.clusterId > cl.in_cid AND cl.clusterId < cl.out_cid AND cl.mid_rn = 2 THEN cl.c_max END) AS db3_dt,
                CASE WHEN ISNULL(c.allowCheckOutLate, 0) = 1
                     THEN MAX(CASE WHEN cl.clusterId = cl.out_cid THEN cl.c_max END)
                     ELSE MAX(CASE WHEN cl.clusterId = cl.out_cid THEN cl.c_near_end END) END AS db4_dt
            FROM (
                SELECT b2.*,
                       CASE WHEN b2.clusterId > b2.in_cid AND b2.clusterId < b2.out_cid
                            THEN ROW_NUMBER() OVER (ORDER BY CASE WHEN b2.clusterId > b2.in_cid AND b2.clusterId < b2.out_cid THEN 0 ELSE 1 END, b2.clusterId ASC)
                            ELSE 0 END AS mid_rn,
                       SUM(CASE WHEN b2.clusterId > b2.in_cid AND b2.clusterId < b2.out_cid THEN 1 ELSE 0 END) OVER () AS midCnt
                FROM (
                    SELECT b1.*,
                           COALESCE(
                               MIN(CASE WHEN b1.clusterId > b1.in_cid
                                             AND b1.c_max >= b1.shift_end_dt
                                             AND (b1.allow_late = 1 OR DATEDIFF(MINUTE, b1.shift_end_dt, b1.c_max) <= 60)
                                        THEN b1.clusterId END) OVER (),
                               MAX(CASE WHEN b1.clusterId > b1.in_cid
                                             AND (b1.allow_late = 1 OR DATEDIFF(MINUTE, b1.shift_end_dt, b1.c_max) <= 60)
                                        THEN b1.clusterId END) OVER (),
                               MAX(CASE WHEN b1.clusterId > b1.in_cid THEN b1.clusterId END) OVER ()
                           ) AS out_cid
                    FROM (
                        SELECT agg.clusterId,
                               agg.c_min,
                               agg.c_max,
                               agg.c_near_start,
                               agg.c_near_end,
                               agg.shift_start_dt,
                               agg.shift_end_dt,
                               agg.allow_late,
                               COUNT(*) OVER () AS clusterCnt,
                               SUM(CASE WHEN agg.c_min <= agg.shift_start_dt THEN 1 ELSE 0 END) OVER () AS preClusterCnt,
                               COALESCE(MAX(CASE WHEN agg.c_min <= agg.shift_start_dt THEN agg.clusterId END) OVER (), 1) AS in_cid
                        FROM (
                            SELECT g.clusterId,
                                   MIN(g.GioCham) AS c_min,
                                   MAX(g.GioCham) AS c_max,
                                   MAX(CASE WHEN g.rn_start = 1 THEN g.GioCham END) AS c_near_start,
                                   MAX(CASE WHEN g.rn_end = 1 THEN g.GioCham END) AS c_near_end,
                                   MAX(g.shift_start_dt) AS shift_start_dt,
                                   MAX(g.shift_end_dt) AS shift_end_dt,
                                   MAX(g.allow_late) AS allow_late
                            FROM (
                                SELECT s.GioCham, s.clusterId, s.shift_start_dt, s.shift_end_dt, s.allow_late,
                                       ROW_NUMBER() OVER (PARTITION BY s.clusterId ORDER BY ABS(DATEDIFF(SECOND, s.GioCham, s.shift_start_dt)) ASC, s.GioCham DESC) AS rn_start,
                                       ROW_NUMBER() OVER (PARTITION BY s.clusterId ORDER BY ABS(DATEDIFF(SECOND, s.GioCham, s.shift_end_dt)) ASC, s.GioCham ASC) AS rn_end
                                FROM (
                                    SELECT x.GioCham, x.shift_start_dt, x.shift_end_dt, x.allow_late,
                                           SUM(CASE WHEN x.prev_dt IS NULL OR DATEDIFF(SECOND, x.prev_dt, x.GioCham) > 900 THEN 1 ELSE 0 END)
                                               OVER (ORDER BY x.GioCham ASC ROWS UNBOUNDED PRECEDING) AS clusterId
                                    FROM (
                                        SELECT ep.GioCham,
                                               c.ShiftStartDT AS shift_start_dt,
                                               c.ShiftEndDT AS shift_end_dt,
                                               CAST(ISNULL(c.allowCheckOutLate, 0) AS INT) AS allow_late,
                                               LAG(ep.GioCham) OVER (ORDER BY ep.GioCham ASC) AS prev_dt
                                        FROM #EmployeePunches ep
                                        WHERE ep.deviceCode = c.deviceEmployeeCode
                                          AND c.shiftAssigned <> 'AUTO_10H'
                                          AND c.shiftAssigned NOT LIKE 'PHAT_SINH%'
                                          AND c.UseTouchBlock = 0
                                          AND c.HasNext = 0
                                          AND c.HasPrev = 0
                                          AND spr.expectedPunches IN (2, 4)
                                          AND c.TotalPunches > spr.expectedPunches
                                          AND ep.GioCham > c.WindowStart AND ep.GioCham <= c.WindowEnd
                                          AND NOT (
                                              ep.GioCham < c.ShiftStartDT
                                              AND ep.PrevPunchDT IS NOT NULL AND ep.PrevPunchDT <= c.WindowStart
                                              AND ep.NextPunchDT IS NOT NULL AND ep.NextPunchDT <= c.WindowEnd
                                              AND DATEDIFF(SECOND, ep.PrevPunchDT, ep.GioCham) < DATEDIFF(SECOND, ep.GioCham, ep.NextPunchDT)
                                              AND ABS(DATEDIFF(SECOND, ep.NextPunchDT, c.ShiftStartDT)) < ABS(DATEDIFF(SECOND, ep.GioCham, c.ShiftStartDT))
                                          )
                                    ) x
                                ) s
                            ) g
                            GROUP BY g.clusterId
                        ) agg
                    ) b1
                ) b2
            ) cl
        ) db4
    )
    INSERT INTO dbo.stg_AttendanceProcessedPunches
    SELECT f.attendanceRowId, f.employeeNum, f.employeeName, f.employeeNickName, f.deviceEmployeeCode, f.deptName, f.title, f.branch, f.attendanceDate, f.dayOfWeekName, f.shiftAssigned, f.shiftStartTime, f.shiftEndTime, f.totalShiftsWorked, f.allowCheckInEarly, f.allowCheckOutLate,
           f.c1,
           CASE WHEN f.shiftStartTime IS NOT NULL AND f.c1_dt IS NOT NULL AND f.c1_dt < f.ShiftStartDT THEN CASE WHEN ISNULL(f.allowCheckInEarly, 0) = 1 THEN f.c1 ELSE f.shiftStartTime END ELSE f.c1 END,
           f.c2,
           CASE WHEN f.shiftEndTime IS NOT NULL AND f.c2 IS NOT NULL AND CASE WHEN (f.cTotal = 3 AND f.c3 IS NOT NULL AND ABS(DATEDIFF(SECOND, f.c3_dt, f.ShiftEndDT)) < ABS(DATEDIFF(SECOND, f.c3_dt, f.ShiftStartDT))) THEN NULL ELSE f.c3 END IS NULL AND f.c2_dt > f.ShiftEndDT AND ISNULL(f.allowCheckOutLate, 0) <> 1 THEN f.shiftEndTime ELSE f.c2 END,
           CASE WHEN (f.cTotal = 3 AND f.c3 IS NOT NULL AND ABS(DATEDIFF(SECOND, f.c3_dt, f.ShiftEndDT)) < ABS(DATEDIFF(SECOND, f.c3_dt, f.ShiftStartDT))) THEN NULL ELSE f.c3 END,
           CASE WHEN (f.cTotal = 3 AND f.c3 IS NOT NULL AND ABS(DATEDIFF(SECOND, f.c3_dt, f.ShiftEndDT)) < ABS(DATEDIFF(SECOND, f.c3_dt, f.ShiftStartDT))) THEN NULL ELSE f.c3 END,
           CASE WHEN (f.cTotal = 3 AND f.c3 IS NOT NULL AND ABS(DATEDIFF(SECOND, f.c3_dt, f.ShiftEndDT)) < ABS(DATEDIFF(SECOND, f.c3_dt, f.ShiftStartDT))) THEN f.c3 ELSE f.c4 END,
           CASE WHEN f.shiftEndTime IS NOT NULL AND (CASE WHEN (f.cTotal = 3 AND f.c3 IS NOT NULL AND ABS(DATEDIFF(SECOND, f.c3_dt, f.ShiftEndDT)) < ABS(DATEDIFF(SECOND, f.c3_dt, f.ShiftStartDT))) THEN f.c3_dt ELSE f.c4_dt END) > f.ShiftEndDT AND ISNULL(f.allowCheckOutLate, 0) <> 1 THEN f.shiftEndTime ELSE CASE WHEN (f.cTotal = 3 AND f.c3 IS NOT NULL AND ABS(DATEDIFF(SECOND, f.c3_dt, f.ShiftEndDT)) < ABS(DATEDIFF(SECOND, f.c3_dt, f.ShiftStartDT))) THEN f.c3 ELSE f.c4 END END,
           CASE WHEN f.totalShiftsWorked > 2 AND f.shiftAssigned NOT LIKE 'PHAT_SINH%' THEN '> 2 Shifts'
                WHEN f.NextShiftStartDT < f.ShiftEndDT OR f.PrevShiftEndDT > f.ShiftStartDT THEN 'Overlapping Shifts'
                WHEN f.UseTouchBlock = 1 AND f.BlockTotal >= 4 THEN '4 Punches'
                WHEN f.UseTouchBlock = 1 AND f.BlockTotal IN (2, 3) THEN 'Paired Punches'
                WHEN f.shiftAssigned <> 'AUTO_10H' AND f.shiftAssigned NOT LIKE 'PHAT_SINH%' AND f.expectedPunches IS NOT NULL AND f.cTotal > f.expectedPunches THEN 'Excess Punches'
                WHEN f.cTotal >= 4 THEN '4 Punches'
                WHEN f.cTotal = 3 THEN CASE WHEN ABS(DATEDIFF(SECOND, f.c3_dt, f.ShiftEndDT)) < ABS(DATEDIFF(SECOND, f.c3_dt, f.ShiftStartDT)) THEN 'Missed Mid-Shift Punch' ELSE 'Missed Final Clock Out' END
                WHEN f.cTotal = 2 THEN 'Paired Punches'
                WHEN f.cTotal = 1 THEN CASE WHEN ABS(DATEDIFF(SECOND, f.c1_dt, f.ShiftStartDT)) <= ABS(DATEDIFF(SECOND, f.c1_dt, f.ShiftEndDT)) THEN 'Missed Clock Out' ELSE 'Missed Clock In' END
                ELSE 'No Punch' END
    FROM CTE_FinalPunches f;

    /* 2b. DETECT UNALLOCATED EXTRA SHIFT CANDIDATES (CA PHAT SINH >= 30 MIN) */
    DELETE c
    FROM dbo.tbl_AttendanceExtraShiftCandidate c
    INNER JOIN #EligibleDates e ON e.attendanceDate = c.attendanceDate
    WHERE c.runMode = @RunMode;

    ;WITH CTE_EmpDay AS (
        SELECT DISTINCT employeeNum, deviceEmployeeCode, attendanceDate
        FROM dbo.stg_AttendanceBase
        WHERE shiftAssigned <> 'AUTO_10H'
    ),
    CTE_ClaimedPunches AS (
        SELECT DISTINCT p.deviceEmployeeCode, p.attendanceDate, t.punchTime
        FROM dbo.stg_AttendanceProcessedPunches p
        CROSS APPLY (VALUES (p.clock1), (p.clock2), (p.clock3), (p.clock4)) t(punchTime)
        WHERE t.punchTime IS NOT NULL
    ),
    CTE_Leftover AS (
        SELECT ed.employeeNum,
               ed.attendanceDate,
               ep.GioCham,
               ROW_NUMBER() OVER (PARTITION BY ed.employeeNum, ed.attendanceDate ORDER BY ep.GioCham) AS rn
        FROM CTE_EmpDay ed
        INNER JOIN #EmployeePunches ep
            ON ep.deviceCode = ed.deviceEmployeeCode
           AND CAST(ep.GioCham AS DATE) = ed.attendanceDate
        WHERE NOT EXISTS (
            SELECT 1 FROM CTE_ClaimedPunches cp
            WHERE cp.deviceEmployeeCode = ed.deviceEmployeeCode
              AND cp.attendanceDate = ed.attendanceDate
              AND ABS(DATEDIFF(SECOND, cp.punchTime, CAST(ep.GioCham AS TIME))) <= 2
        )
          AND NOT EXISTS (
            SELECT 1 FROM dbo.stg_AttendanceProcessedPunches p
            WHERE p.deviceEmployeeCode = ed.deviceEmployeeCode
              AND p.attendanceDate = ed.attendanceDate
              AND p.clock1 IS NOT NULL
              AND COALESCE(p.clock4, p.clock2) IS NOT NULL
              AND COALESCE(p.clock4, p.clock2) >= p.clock1
              AND CAST(ep.GioCham AS TIME) >= p.clock1
              AND CAST(ep.GioCham AS TIME) <= COALESCE(p.clock4, p.clock2)
        )
    ),
    CTE_Paired AS (
        SELECT l1.employeeNum,
               l1.attendanceDate,
               (l1.rn + 1) / 2 AS seq,
               l1.GioCham AS clockInDate,
               l2.GioCham AS clockOutDate,
               CASE WHEN l2.GioCham IS NOT NULL THEN DATEDIFF(MINUTE, l1.GioCham, l2.GioCham) ELSE 0 END AS mins,
               CASE WHEN l2.GioCham IS NOT NULL THEN DATEDIFF(SECOND, l1.GioCham, l2.GioCham) ELSE 0 END AS secs
        FROM CTE_Leftover l1
        LEFT JOIN CTE_Leftover l2
            ON l2.employeeNum = l1.employeeNum
           AND l2.attendanceDate = l1.attendanceDate
           AND l2.rn = l1.rn + 1
        WHERE l1.rn % 2 = 1
    )
    INSERT INTO dbo.tbl_AttendanceExtraShiftCandidate (
        employeeNum, attendanceDate, seq, clockInDate, clockOutDate, candidateMinutes, isPaired, candidateStatus, runMode
    )
    SELECT p.employeeNum,
           p.attendanceDate,
           p.seq,
           p.clockInDate,
           p.clockOutDate,
           p.mins,
           CASE WHEN p.clockOutDate IS NOT NULL AND p.secs >= 1800 THEN 1 ELSE 0 END,
           CASE WHEN p.clockOutDate IS NULL THEN 'INCOMPLETE' ELSE 'ELIGIBLE' END,
           @RunMode
    FROM CTE_Paired p
    WHERE p.clockOutDate IS NULL OR p.secs >= 1800;

    /* 2c. AUTO-ADD LEFTOVER PUNCH PAIRS WHEN 'Ca Phát Sinh' = 1 ON REGULAR SCHEDULE ROW
       (Manual PHAT_SINH rows always win and skip auto-pairing for that employee-day.) */
    IF COL_LENGTH('dbo.tbl_attendanceSchedDailyApproved', 'extraShiftFlag') IS NOT NULL
    BEGIN
        INSERT INTO dbo.stg_AttendanceProcessedPunches
        SELECT
            900000000 + ROW_NUMBER() OVER (ORDER BY c.attendanceDate, c.employeeNum, c.clockInDate) AS attendanceRowId,
            c.employeeNum,
            nv.TenNhanVien AS employeeName,
            nv.TenChamCong AS employeeNickName,
            CAST(nv.MaChamCong AS VARCHAR(50)) AS deviceEmployeeCode,
            pb.TenPhongBan AS deptName,
            nv.ChucVu AS title,
            kv.TenKhuVuc AS branch,
            c.attendanceDate,
            DATENAME(WEEKDAY, c.attendanceDate) AS dayOfWeekName,
            CONCAT('PHAT_SINH_AUTO_', REPLACE(CONVERT(VARCHAR(5), c.clockInDate, 108), ':', '')) AS shiftAssigned,
            CAST(c.clockInDate AS TIME) AS shiftStartTime,
            CAST(c.clockOutDate AS TIME) AS shiftEndTime,
            1 AS totalShiftsWorked,
            1 AS allowCheckInEarly,
            1 AS allowCheckOutLate,
            CAST(c.clockInDate AS TIME) AS clock1,
            CAST(c.clockInDate AS TIME) AS clock1Adj,
            CAST(c.clockOutDate AS TIME) AS clock2,
            CAST(c.clockOutDate AS TIME) AS clock2Adj,
            NULL AS clock3, NULL AS clock3Adj,
            NULL AS clock4, NULL AS clock4Adj,
            'Paired Punches' AS punchStatusFlag
        FROM dbo.tbl_AttendanceExtraShiftCandidate c
        INNER JOIN #EligibleDates ed ON ed.attendanceDate = c.attendanceDate
        INNER JOIN (
            SELECT employeeNum, CAST(attendanceDate AS DATE) AS attendanceDate
            FROM dbo.tbl_attendanceSchedDailyApproved
            WHERE ISNULL(IsDeleted, 0) = 0
              AND ISNULL(extraShiftFlag, 0) = 1
            GROUP BY employeeNum, CAST(attendanceDate AS DATE)
        ) fl ON fl.employeeNum = c.employeeNum AND fl.attendanceDate = c.attendanceDate
        OUTER APPLY (
            SELECT TOP 1 n.MaChamCong, n.TenNhanVien, n.TenChamCong, n.MaKhuVuc, n.MaPhongBan, n.ChucVu
            FROM dbo.NHANVIEN n
            WHERE n.MaNhanVien = c.employeeNum
            ORDER BY CASE WHEN n.MaNhanVien = c.employeeNum THEN 0 ELSE 1 END
        ) nv
        LEFT JOIN dbo.PHONGBAN pb ON pb.MaPhongBan = nv.MaPhongBan
        LEFT JOIN dbo.KHUVUC kv ON kv.MaKhuVuc = nv.MaKhuVuc
        WHERE c.runMode = @RunMode
          AND c.isPaired = 1
          AND c.candidateStatus = 'ELIGIBLE'
          AND c.candidateMinutes BETWEEN 30 AND 960
          AND NOT EXISTS (
              SELECT 1 FROM dbo.stg_AttendanceProcessedPunches existing
              WHERE existing.employeeNum = c.employeeNum
                AND existing.attendanceDate = c.attendanceDate
                AND existing.shiftAssigned LIKE 'PHAT_SINH%'
          );
    END;

    /* 3. STAGE: TIME CALCS */
    TRUNCATE TABLE dbo.stg_AttendanceTimeCalcs;
    WITH CTE_Intervals AS (
        SELECT p.*,
               DATEADD(HOUR, 6, CAST(p.attendanceDate AS DATETIME)) AS d1_start,
               DATEADD(HOUR, 22, CAST(p.attendanceDate AS DATETIME)) AS d1_end,
               DATEADD(HOUR, 30, CAST(p.attendanceDate AS DATETIME)) AS d2_start,
               DATEADD(HOUR, 46, CAST(p.attendanceDate AS DATETIME)) AS d2_end,
               CASE WHEN p.clock1Adj IS NOT NULL AND p.clock2Adj IS NOT NULL AND p.clock3Adj IS NOT NULL AND p.clock4Adj IS NOT NULL
                    THEN CASE WHEN p.clock2Adj < p.clock1Adj THEN CASE WHEN p.clock2 < p.clock1 AND (p.shiftEndTime < p.shiftStartTime OR p.shiftStartTime IS NULL) THEN DATEDIFF(SECOND, p.clock1Adj, p.clock2Adj) + 86400 ELSE 0 END ELSE DATEDIFF(SECOND, p.clock1Adj, p.clock2Adj) END
                    WHEN p.clock1Adj IS NOT NULL AND COALESCE(p.clock4Adj, p.clock2Adj) IS NOT NULL THEN CASE WHEN COALESCE(p.clock4Adj, p.clock2Adj) < p.clock1Adj THEN CASE WHEN (p.shiftEndTime < p.shiftStartTime OR p.shiftStartTime IS NULL OR (COALESCE(p.clock4, p.clock2) < p.clock1 AND DATEDIFF(SECOND, p.clock1Adj, COALESCE(p.clock4Adj, p.clock2Adj)) + 86400 <= 57600)) THEN DATEDIFF(SECOND, p.clock1Adj, COALESCE(p.clock4Adj, p.clock2Adj)) + 86400 ELSE 0 END ELSE DATEDIFF(SECOND, p.clock1Adj, COALESCE(p.clock4Adj, p.clock2Adj)) END ELSE 0 END AS p1_a,
               CASE WHEN p.clock1Adj IS NOT NULL AND p.clock2Adj IS NOT NULL AND p.clock3Adj IS NOT NULL AND p.clock4Adj IS NOT NULL
                    THEN CASE WHEN p.clock4Adj < p.clock3Adj THEN CASE WHEN p.clock4 < p.clock3 AND (p.shiftEndTime < p.shiftStartTime OR p.shiftStartTime IS NULL) THEN DATEDIFF(SECOND, p.clock3Adj, p.clock4Adj) + 86400 ELSE 0 END ELSE DATEDIFF(SECOND, p.clock3Adj, p.clock4Adj) END
                    ELSE 0 END AS p2_a,
               CASE WHEN p.clock1 IS NOT NULL AND p.clock2 IS NOT NULL AND p.clock3 IS NOT NULL AND p.clock4 IS NOT NULL
                    THEN CASE WHEN p.clock2 < p.clock1 THEN CASE WHEN (p.shiftEndTime < p.shiftStartTime OR p.shiftStartTime IS NULL) THEN DATEDIFF(SECOND, p.clock1, p.clock2) + 86400 ELSE 0 END ELSE DATEDIFF(SECOND, p.clock1, p.clock2) END
                    WHEN p.clock1 IS NOT NULL AND COALESCE(p.clock4, p.clock2) IS NOT NULL THEN CASE WHEN COALESCE(p.clock4, p.clock2) < p.clock1 THEN CASE WHEN (p.shiftEndTime < p.shiftStartTime OR p.shiftStartTime IS NULL OR DATEDIFF(SECOND, p.clock1, COALESCE(p.clock4, p.clock2)) + 86400 <= 57600) THEN DATEDIFF(SECOND, p.clock1, COALESCE(p.clock4, p.clock2)) + 86400 ELSE 0 END ELSE DATEDIFF(SECOND, p.clock1, COALESCE(p.clock4, p.clock2)) END ELSE 0 END AS p1_r,
               CASE WHEN p.clock1 IS NOT NULL AND p.clock2 IS NOT NULL AND p.clock3 IS NOT NULL AND p.clock4 IS NOT NULL
                    THEN CASE WHEN p.clock4 < p.clock3 THEN CASE WHEN (p.shiftEndTime < p.shiftStartTime OR p.shiftStartTime IS NULL) THEN DATEDIFF(SECOND, p.clock3, p.clock4) + 86400 ELSE 0 END ELSE DATEDIFF(SECOND, p.clock3, p.clock4) END
                    ELSE 0 END AS p2_r,
               DATEADD(SECOND, DATEDIFF(SECOND, '00:00:00', p.clock1Adj), CAST(p.attendanceDate AS DATETIME)) AS dt1_a,
               CASE WHEN p.clock1Adj IS NOT NULL AND p.clock2Adj IS NOT NULL AND p.clock3Adj IS NOT NULL AND p.clock4Adj IS NOT NULL
                    THEN DATEADD(SECOND, DATEDIFF(SECOND, '00:00:00', p.clock2Adj) + CASE WHEN p.clock2Adj < p.clock1Adj THEN 86400 ELSE 0 END, CAST(p.attendanceDate AS DATETIME))
                    ELSE DATEADD(SECOND, DATEDIFF(SECOND, '00:00:00', COALESCE(p.clock4Adj, p.clock2Adj)) + CASE WHEN COALESCE(p.clock4Adj, p.clock2Adj) < p.clock1Adj AND (p.shiftEndTime < p.shiftStartTime OR p.shiftStartTime IS NULL OR (COALESCE(p.clock4, p.clock2) < p.clock1 AND DATEDIFF(SECOND, p.clock1Adj, COALESCE(p.clock4Adj, p.clock2Adj)) + 86400 <= 57600)) THEN 86400 ELSE 0 END, CAST(p.attendanceDate AS DATETIME)) END AS dt2_a,
               CASE WHEN p.clock1Adj IS NOT NULL AND p.clock2Adj IS NOT NULL AND p.clock3Adj IS NOT NULL AND p.clock4Adj IS NOT NULL
                    THEN DATEADD(SECOND, DATEDIFF(SECOND, '00:00:00', p.clock3Adj) + CASE WHEN p.clock3Adj < p.clock1Adj THEN 86400 ELSE 0 END, CAST(p.attendanceDate AS DATETIME))
                    ELSE CAST(NULL AS DATETIME) END AS dt3_a,
               CASE WHEN p.clock1Adj IS NOT NULL AND p.clock2Adj IS NOT NULL AND p.clock3Adj IS NOT NULL AND p.clock4Adj IS NOT NULL
                    THEN DATEADD(SECOND, DATEDIFF(SECOND, '00:00:00', p.clock4Adj) + CASE WHEN p.clock4Adj < p.clock1Adj THEN 86400 ELSE 0 END, CAST(p.attendanceDate AS DATETIME))
                    ELSE CAST(NULL AS DATETIME) END AS dt4_a,
               DATEADD(SECOND, DATEDIFF(SECOND, '00:00:00', p.clock1), CAST(p.attendanceDate AS DATETIME)) AS dt1_r,
               CASE WHEN p.clock1 IS NOT NULL AND p.clock2 IS NOT NULL AND p.clock3 IS NOT NULL AND p.clock4 IS NOT NULL
                    THEN DATEADD(SECOND, DATEDIFF(SECOND, '00:00:00', p.clock2) + CASE WHEN p.clock2 < p.clock1 THEN 86400 ELSE 0 END, CAST(p.attendanceDate AS DATETIME))
                    ELSE DATEADD(SECOND, DATEDIFF(SECOND, '00:00:00', COALESCE(p.clock4, p.clock2)) + CASE WHEN COALESCE(p.clock4, p.clock2) < p.clock1 AND (p.shiftEndTime < p.shiftStartTime OR p.shiftStartTime IS NULL OR DATEDIFF(SECOND, p.clock1, COALESCE(p.clock4, p.clock2)) + 86400 <= 57600) THEN 86400 ELSE 0 END, CAST(p.attendanceDate AS DATETIME)) END AS dt2_r,
               CASE WHEN p.clock1 IS NOT NULL AND p.clock2 IS NOT NULL AND p.clock3 IS NOT NULL AND p.clock4 IS NOT NULL
                    THEN DATEADD(SECOND, DATEDIFF(SECOND, '00:00:00', p.clock3) + CASE WHEN p.clock3 < p.clock1 THEN 86400 ELSE 0 END, CAST(p.attendanceDate AS DATETIME))
                    ELSE CAST(NULL AS DATETIME) END AS dt3_r,
               CASE WHEN p.clock1 IS NOT NULL AND p.clock2 IS NOT NULL AND p.clock3 IS NOT NULL AND p.clock4 IS NOT NULL
                    THEN DATEADD(SECOND, DATEDIFF(SECOND, '00:00:00', p.clock4) + CASE WHEN p.clock4 < p.clock1 THEN 86400 ELSE 0 END, CAST(p.attendanceDate AS DATETIME))
                    ELSE CAST(NULL AS DATETIME) END AS dt4_r,
               CASE WHEN p.punchStatusFlag IN ('Paired Punches', '4 Punches', 'Missed Mid-Shift Punch', 'Excess Punches') THEN 1 ELSE 0 END AS isValid
        FROM dbo.stg_AttendanceProcessedPunches p
    ),
    CTE_Overlap AS (
        SELECT v.*,
               CASE WHEN v.p1_a > 0 AND v.dt1_a < v.d1_end AND v.dt2_a > v.d1_start THEN DATEDIFF(SECOND, CASE WHEN v.dt1_a > v.d1_start THEN v.dt1_a ELSE v.d1_start END, CASE WHEN v.dt2_a < v.d1_end THEN v.dt2_a ELSE v.d1_end END) ELSE 0 END AS o1_d1_a,
               CASE WHEN v.p1_a > 0 AND v.dt1_a < v.d2_end AND v.dt2_a > v.d2_start THEN DATEDIFF(SECOND, CASE WHEN v.dt1_a > v.d2_start THEN v.dt1_a ELSE v.d2_start END, CASE WHEN v.dt2_a < v.d2_end THEN v.dt2_a ELSE v.d2_end END) ELSE 0 END AS o1_d2_a,
               CASE WHEN v.p2_a > 0 AND v.dt3_a < v.d1_end AND v.dt4_a > v.d1_start THEN DATEDIFF(SECOND, CASE WHEN v.dt3_a > v.d1_start THEN v.dt3_a ELSE v.d1_start END, CASE WHEN v.dt4_a < v.d1_end THEN v.dt4_a ELSE v.d1_end END) ELSE 0 END AS o2_d1_a,
               CASE WHEN v.p2_a > 0 AND v.dt3_a < v.d2_end AND v.dt4_a > v.d2_start THEN DATEDIFF(SECOND, CASE WHEN v.dt3_a > v.d2_start THEN v.dt3_a ELSE v.d2_start END, CASE WHEN v.dt4_a < v.d2_end THEN v.dt4_a ELSE v.d2_end END) ELSE 0 END AS o2_d2_a,
               CASE WHEN v.p1_r > 0 AND v.dt1_r < v.d1_end AND v.dt2_r > v.d1_start THEN DATEDIFF(SECOND, CASE WHEN v.dt1_r > v.d1_start THEN v.dt1_r ELSE v.d1_start END, CASE WHEN v.dt2_r < v.d1_end THEN v.dt2_r ELSE v.d1_end END) ELSE 0 END AS o1_d1_r,
               CASE WHEN v.p1_r > 0 AND v.dt1_r < v.d2_end AND v.dt2_r > v.d2_start THEN DATEDIFF(SECOND, CASE WHEN v.dt1_r > v.d2_start THEN v.dt1_r ELSE v.d2_start END, CASE WHEN v.dt2_r < v.d2_end THEN v.dt2_r ELSE v.d2_end END) ELSE 0 END AS o1_d2_r,
               CASE WHEN v.p2_r > 0 AND v.dt3_r < v.d1_end AND v.dt4_r > v.d1_start THEN DATEDIFF(SECOND, CASE WHEN v.dt3_r > v.d1_start THEN v.dt3_r ELSE v.d1_start END, CASE WHEN v.dt4_r < v.d1_end THEN v.dt4_r ELSE v.d1_end END) ELSE 0 END AS o2_d1_r,
               CASE WHEN v.p2_r > 0 AND v.dt3_r < v.d2_end AND v.dt4_r > v.d2_start THEN DATEDIFF(SECOND, CASE WHEN v.dt3_r > v.d2_start THEN v.dt3_r ELSE v.d2_start END, CASE WHEN v.dt4_r < v.d2_end THEN v.dt4_r ELSE v.d2_end END) ELSE 0 END AS o2_d2_r
        FROM CTE_Intervals v
    ),
    CTE_Totals AS (
        SELECT o.*,
               CASE WHEN o.isValid = 1 THEN o.p1_a + o.p2_a ELSE 0 END AS TotalSecAdj,
               CASE WHEN o.isValid = 1 THEN o.p1_r + o.p2_r ELSE 0 END AS TotalSecRaw,
               CASE WHEN o.isValid = 1 THEN o.o1_d1_a + o.o1_d2_a + o.o2_d1_a + o.o2_d2_a ELSE 0 END AS DaySecAdj,
               CASE WHEN o.isValid = 1 THEN o.o1_d1_r + o.o1_d2_r + o.o2_d1_r + o.o2_d2_r ELSE 0 END AS DaySecRaw,
               DATEDIFF(SECOND, '00:00:00', o.shiftStartTime) AS StartSec,
               CASE WHEN o.shiftEndTime < o.shiftStartTime THEN DATEDIFF(SECOND, '00:00:00', o.shiftEndTime) + 86400 ELSE DATEDIFF(SECOND, '00:00:00', o.shiftEndTime) END AS EndSec,
               CASE WHEN o.clock1Adj IS NOT NULL THEN DATEDIFF(SECOND, '00:00:00', o.clock1Adj) END AS InSecAdj,
               CASE WHEN COALESCE(o.clock4Adj, o.clock2Adj) IS NULL THEN NULL WHEN COALESCE(o.clock4Adj, o.clock2Adj) < o.clock1Adj AND (o.shiftEndTime < o.shiftStartTime OR o.shiftStartTime IS NULL OR (COALESCE(o.clock4, o.clock2) < o.clock1 AND DATEDIFF(SECOND, o.clock1Adj, COALESCE(o.clock4Adj, o.clock2Adj)) + 86400 <= 57600)) THEN DATEDIFF(SECOND, '00:00:00', COALESCE(o.clock4Adj, o.clock2Adj)) + 86400 ELSE DATEDIFF(SECOND, '00:00:00', COALESCE(o.clock4Adj, o.clock2Adj)) END AS OutSecAdj,
               CASE WHEN o.clock1 IS NOT NULL THEN DATEDIFF(SECOND, '00:00:00', o.clock1) END AS InSecRaw,
               CASE WHEN COALESCE(o.clock4, o.clock2) IS NULL THEN NULL WHEN COALESCE(o.clock4, o.clock2) < o.clock1 AND (o.shiftEndTime < o.shiftStartTime OR o.shiftStartTime IS NULL OR DATEDIFF(SECOND, o.clock1, COALESCE(o.clock4, o.clock2)) + 86400 <= 57600) THEN DATEDIFF(SECOND, '00:00:00', COALESCE(o.clock4, o.clock2)) + 86400 ELSE DATEDIFF(SECOND, '00:00:00', COALESCE(o.clock4, o.clock2)) END AS OutSecRaw
        FROM CTE_Overlap o
    )
    INSERT INTO dbo.stg_AttendanceTimeCalcs
    SELECT t.attendanceRowId, t.employeeNum, t.employeeName, t.employeeNickName, t.deviceEmployeeCode, t.deptName, t.title, t.branch, t.attendanceDate, t.dayOfWeekName, t.shiftAssigned, t.shiftStartTime, t.shiftEndTime, t.totalShiftsWorked, t.allowCheckInEarly, t.allowCheckOutLate, t.clock1, t.clock1Adj, t.clock2, t.clock2Adj, t.clock3, t.clock3Adj, t.clock4, t.clock4Adj, t.punchStatusFlag,
           rnd.TotalRaw, rnd.TotalAdj, rnd.DayRaw, rnd.DayAdj, (rnd.TotalRaw - rnd.DayRaw), (rnd.TotalAdj - rnd.DayAdj),
           CASE WHEN t.isValid = 1 AND t.InSecRaw > t.StartSec THEN CAST(ROUND((t.InSecRaw - t.StartSec) / 60.0, 0) AS INT) ELSE 0 END,
           CASE WHEN t.isValid = 1 AND t.InSecAdj > t.StartSec THEN CAST(ROUND((t.InSecAdj - t.StartSec) / 60.0, 0) AS INT) ELSE 0 END,
           CASE WHEN t.isValid = 1 AND t.OutSecRaw < t.EndSec THEN CAST(ROUND((t.EndSec - t.OutSecRaw) / 60.0, 0) AS INT) ELSE 0 END,
           CASE WHEN t.isValid = 1 AND t.OutSecAdj < t.EndSec THEN CAST(ROUND((t.EndSec - t.OutSecAdj) / 60.0, 0) AS INT) ELSE 0 END,
           CASE WHEN t.isValid = 1 AND t.OutSecRaw > t.EndSec THEN CAST(ROUND((t.OutSecRaw - t.EndSec) / 60.0, 0) AS INT) ELSE 0 END,
           CASE WHEN t.isValid = 1 AND t.OutSecAdj > t.EndSec THEN CAST(ROUND((t.OutSecAdj - t.EndSec) / 60.0, 0) AS INT) ELSE 0 END
    FROM CTE_Totals t
    CROSS APPLY (
        SELECT CAST(ROUND(t.TotalSecRaw / 60.0, 0) AS INT) AS TotalRaw,
               CAST(ROUND(t.TotalSecAdj / 60.0, 0) AS INT) AS TotalAdj,
               CASE WHEN CAST(ROUND(t.DaySecRaw / 60.0, 0) AS INT) > CAST(ROUND(t.TotalSecRaw / 60.0, 0) AS INT) THEN CAST(ROUND(t.TotalSecRaw / 60.0, 0) AS INT) ELSE CAST(ROUND(t.DaySecRaw / 60.0, 0) AS INT) END AS DayRaw,
               CASE WHEN CAST(ROUND(t.DaySecAdj / 60.0, 0) AS INT) > CAST(ROUND(t.TotalSecAdj / 60.0, 0) AS INT) THEN CAST(ROUND(t.TotalSecAdj / 60.0, 0) AS INT) ELSE CAST(ROUND(t.DaySecAdj / 60.0, 0) AS INT) END AS DayAdj
    ) rnd;

    /* 4. STAGE: DAILY CUMULATIVE CALCULATIONS */
    TRUNCATE TABLE dbo.stg_AttendanceDailyCumulative;
    INSERT INTO dbo.stg_AttendanceDailyCumulative
    SELECT r.*,
           SUM(r.RowDayMinutesAdj) OVER (PARTITION BY r.employeeNum, r.attendanceDate ORDER BY r.clock1Adj, r.attendanceRowId ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW),
           ISNULL(SUM(r.RowDayMinutesAdj) OVER (PARTITION BY r.employeeNum, r.attendanceDate ORDER BY r.clock1Adj, r.attendanceRowId ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING), 0),
           SUM(r.RowDayMinutesRaw) OVER (PARTITION BY r.employeeNum, r.attendanceDate ORDER BY r.clock1Adj, r.attendanceRowId ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW),
           ISNULL(SUM(r.RowDayMinutesRaw) OVER (PARTITION BY r.employeeNum, r.attendanceDate ORDER BY r.clock1Adj, r.attendanceRowId ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING), 0),
           SUM(r.RowTotalWorkingTimeAdj) OVER (PARTITION BY r.employeeNum, r.attendanceDate ORDER BY r.clock1Adj, r.attendanceRowId ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW),
           ISNULL(SUM(r.RowTotalWorkingTimeAdj) OVER (PARTITION BY r.employeeNum, r.attendanceDate ORDER BY r.clock1Adj, r.attendanceRowId ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING), 0),
           SUM(r.RowTotalWorkingTimeRaw) OVER (PARTITION BY r.employeeNum, r.attendanceDate ORDER BY r.clock1Adj, r.attendanceRowId ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW),
           ISNULL(SUM(r.RowTotalWorkingTimeRaw) OVER (PARTITION BY r.employeeNum, r.attendanceDate ORDER BY r.clock1Adj, r.attendanceRowId ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING), 0)
    FROM dbo.stg_AttendanceTimeCalcs r;

    /* 5. STAGE: FINAL ATTENDANCE PAYROLL BUILD (SHARED ACROSS PRELIM & FINAL) */
    ;WITH CTE_DailyPunchCounts AS (
        SELECT deviceCode, CAST(GioCham AS DATE) AS punchDate, COUNT(*) AS rawPunchCount
        FROM #EmployeePunches
        GROUP BY deviceCode, CAST(GioCham AS DATE)
    ),
    CTE_DailyFlags AS (
        SELECT d.*,
               ISNULL(dpc.rawPunchCount, 0) AS DailyRawPunchCount,
               SUM(d.RowTotalWorkingTimeAdj) OVER (PARTITION BY d.employeeNum, d.attendanceDate) AS DailyTotalTimeAdj,
               SUM(d.RowTotalWorkingTimeRaw) OVER (PARTITION BY d.employeeNum, d.attendanceDate) AS DailyTotalTimeRaw,
               MAX(CASE WHEN d.punchStatusFlag <> 'No Punch' OR d.clock1 IS NOT NULL THEN 1 ELSE 0 END)
                   OVER (PARTITION BY d.employeeNum, d.attendanceDate) AS HasAnyPunch,
               MAX(CASE WHEN d.shiftAssigned LIKE '%TX%' THEN 1 ELSE 0 END)
                   OVER (PARTITION BY d.employeeNum, d.attendanceDate) AS HasTxShift,
               CASE WHEN d.employeeNum IN ('PMK00018', 'PMK00062') THEN 1 ELSE 0 END AS IsFixed10hEmp,
               SUM(CASE WHEN d.shiftAssigned NOT LIKE 'PHAT_SINH%' AND d.shiftAssigned <> 'AUTO_10H' THEN 1 ELSE 0 END)
                   OVER (PARTITION BY d.employeeNum, d.attendanceDate) AS MainShiftCount,
               SUM(CASE WHEN d.shiftAssigned LIKE 'PHAT_SINH%' THEN d.RowTotalWorkingTimeAdj ELSE 0 END)
                   OVER (PARTITION BY d.employeeNum, d.attendanceDate) AS ExtraShiftMinsAdj,
               MIN(CASE WHEN d.shiftAssigned NOT LIKE 'PHAT_SINH%' AND d.shiftAssigned <> 'AUTO_10H' THEN d.shiftEndTime END)
                   OVER (PARTITION BY d.employeeNum, d.attendanceDate) AS MinMainEnd,
               MAX(CASE WHEN d.shiftAssigned NOT LIKE 'PHAT_SINH%' AND d.shiftAssigned <> 'AUTO_10H' THEN d.shiftStartTime END)
                   OVER (PARTITION BY d.employeeNum, d.attendanceDate) AS MaxMainStart,
               MIN(CASE WHEN d.shiftAssigned NOT LIKE 'PHAT_SINH%' AND d.shiftAssigned <> 'AUTO_10H' THEN d.clock1Adj END)
                   OVER (PARTITION BY d.employeeNum, d.attendanceDate) AS FirstMainInAdj,
               MAX(CASE WHEN d.shiftAssigned NOT LIKE 'PHAT_SINH%' AND d.shiftAssigned <> 'AUTO_10H' THEN COALESCE(d.clock4Adj, d.clock2Adj) END)
                   OVER (PARTITION BY d.employeeNum, d.attendanceDate) AS LastMainOutAdj,
               MAX(CASE WHEN d.shiftAssigned NOT LIKE 'PHAT_SINH%' AND d.shiftAssigned <> 'AUTO_10H' AND ISNULL(d.allowCheckOutLate, 0) = 1 AND d.clock2Adj > d.shiftEndTime THEN 1 ELSE 0 END)
                   OVER (PARTITION BY d.employeeNum, d.attendanceDate) AS HasLateFlagExtended,
               MAX(CASE WHEN d.shiftAssigned NOT LIKE 'PHAT_SINH%' AND d.shiftAssigned <> 'AUTO_10H' AND ISNULL(d.allowCheckInEarly, 0) = 1 THEN 1 ELSE 0 END)
                   OVER (PARTITION BY d.employeeNum, d.attendanceDate) AS HasEarlyFlagOnMain,
               SUM(CASE WHEN COALESCE(d.shiftAssigned, '') <> 'AUTO_10H' AND COALESCE(d.shiftAssigned, '') NOT LIKE 'PHAT\_SINH\_AUTO\_%' ESCAPE '\' THEN 1 ELSE 0 END)
                   OVER (PARTITION BY d.employeeNum, d.attendanceDate) AS TouchingPairCount,
               SUM(CASE WHEN COALESCE(d.shiftAssigned, '') <> 'AUTO_10H' AND COALESCE(d.shiftAssigned, '') NOT LIKE 'PHAT\_SINH\_AUTO\_%' ESCAPE '\' THEN d.RowTotalWorkingTimeAdj ELSE 0 END)
                   OVER (PARTITION BY d.employeeNum, d.attendanceDate) AS PairTotalTimeAdj,
               MIN(CASE WHEN COALESCE(d.shiftAssigned, '') <> 'AUTO_10H' AND COALESCE(d.shiftAssigned, '') NOT LIKE 'PHAT\_SINH\_AUTO\_%' ESCAPE '\' THEN d.shiftEndTime END)
                   OVER (PARTITION BY d.employeeNum, d.attendanceDate) AS MinPairEnd,
               MAX(CASE WHEN COALESCE(d.shiftAssigned, '') <> 'AUTO_10H' AND COALESCE(d.shiftAssigned, '') NOT LIKE 'PHAT\_SINH\_AUTO\_%' ESCAPE '\' THEN d.shiftStartTime END)
                   OVER (PARTITION BY d.employeeNum, d.attendanceDate) AS MaxPairStart,
               ROW_NUMBER() OVER (
                   PARTITION BY d.employeeNum, d.attendanceDate
                   ORDER BY CASE WHEN COALESCE(d.shiftAssigned, '') LIKE 'PHAT\_SINH\_AUTO\_%' ESCAPE '\' THEN 1 ELSE 0 END ASC,
                            d.RowTotalWorkingTimeAdj DESC, d.clock1Adj ASC, d.attendanceRowId ASC
               ) AS LongestShiftSeq
        FROM dbo.stg_AttendanceDailyCumulative d
        LEFT JOIN CTE_DailyPunchCounts dpc
            ON dpc.deviceCode = d.deviceEmployeeCode
           AND dpc.punchDate = d.attendanceDate
    ),
    CTE_BreakFlagged AS (
        SELECT f.*,
               CASE WHEN f.IsFixed10hEmp = 0
                         AND f.HasAnyPunch = 1
                         AND f.HasTxShift = 0
                         AND f.PairTotalTimeAdj >= 60
                         AND (
                             (f.MainShiftCount = 2 AND f.MinMainEnd = f.MaxMainStart)
                             OR (f.TouchingPairCount = 2 AND f.MinPairEnd = f.MaxPairStart)
                         )
                    THEN 1 ELSE 0 END AS IsTouchingBreakDay,
               CASE WHEN f.IsFixed10hEmp = 0
                         AND f.HasAnyPunch = 1
                         AND f.HasTxShift = 0
                         AND f.PairTotalTimeAdj >= 60
                         AND (
                             (f.MainShiftCount = 2 AND f.MinMainEnd = f.MaxMainStart)
                             OR (f.TouchingPairCount = 2 AND f.MinPairEnd = f.MaxPairStart)
                         )
                    THEN 60 ELSE 0 END AS TouchBreakDeductMin
        FROM CTE_DailyFlags f
    ),
    CTE_AdjustedRows AS (
        SELECT f.*,
               CASE
                   WHEN f.IsFixed10hEmp = 1 AND f.HasAnyPunch = 1 THEN CASE WHEN f.LongestShiftSeq = 1 THEN 600 ELSE 0 END
                   WHEN f.IsTouchingBreakDay = 1 AND f.LongestShiftSeq = 1
                       THEN CASE WHEN f.RowTotalWorkingTimeAdj >= f.TouchBreakDeductMin THEN f.RowTotalWorkingTimeAdj - f.TouchBreakDeductMin ELSE 0 END
                   WHEN f.HasTxShift = 1 AND f.DailyRawPunchCount >= 4 AND f.DailyTotalTimeAdj < 600
                       THEN f.RowTotalWorkingTimeAdj + CASE WHEN f.LongestShiftSeq = 1 THEN 600 - f.DailyTotalTimeAdj ELSE 0 END
                   ELSE f.RowTotalWorkingTimeAdj
               END AS EffRowTotalAdj,
               CASE
                   WHEN f.IsFixed10hEmp = 1 AND f.HasAnyPunch = 1 THEN CASE WHEN f.LongestShiftSeq = 1 THEN 600 ELSE 0 END
                   WHEN f.IsTouchingBreakDay = 1 AND f.LongestShiftSeq = 1
                       THEN CASE WHEN f.RowTotalWorkingTimeRaw >= f.TouchBreakDeductMin THEN f.RowTotalWorkingTimeRaw - f.TouchBreakDeductMin ELSE 0 END
                   WHEN f.HasTxShift = 1 AND f.DailyRawPunchCount >= 4 AND f.DailyTotalTimeRaw < 600
                       THEN f.RowTotalWorkingTimeRaw + CASE WHEN f.LongestShiftSeq = 1 THEN 600 - f.DailyTotalTimeRaw ELSE 0 END
                   ELSE f.RowTotalWorkingTimeRaw
               END AS EffRowTotalRaw,
               CASE
                   WHEN f.IsFixed10hEmp = 1 AND f.HasAnyPunch = 1 THEN CASE WHEN f.LongestShiftSeq = 1 THEN 600 ELSE 0 END
                   WHEN f.IsTouchingBreakDay = 1 AND f.LongestShiftSeq = 1
                       THEN CASE WHEN f.RowDayMinutesAdj >= f.TouchBreakDeductMin THEN f.RowDayMinutesAdj - f.TouchBreakDeductMin ELSE 0 END
                   WHEN f.HasTxShift = 1 AND f.DailyRawPunchCount >= 4 AND f.DailyTotalTimeAdj < 600
                       THEN f.RowDayMinutesAdj + CASE WHEN f.LongestShiftSeq = 1 THEN 600 - f.DailyTotalTimeAdj ELSE 0 END
                   ELSE f.RowDayMinutesAdj
               END AS EffRowDayBaseAdj,
               CASE
                   WHEN f.IsFixed10hEmp = 1 AND f.HasAnyPunch = 1 THEN CASE WHEN f.LongestShiftSeq = 1 THEN 600 ELSE 0 END
                   WHEN f.IsTouchingBreakDay = 1 AND f.LongestShiftSeq = 1
                       THEN CASE WHEN f.RowDayMinutesRaw >= f.TouchBreakDeductMin THEN f.RowDayMinutesRaw - f.TouchBreakDeductMin ELSE 0 END
                   WHEN f.HasTxShift = 1 AND f.DailyRawPunchCount >= 4 AND f.DailyTotalTimeRaw < 600
                       THEN f.RowDayMinutesRaw + CASE WHEN f.LongestShiftSeq = 1 THEN 600 - f.DailyTotalTimeRaw ELSE 0 END
                   ELSE f.RowDayMinutesRaw
               END AS EffRowDayBaseRaw,
               CASE
                   WHEN f.IsFixed10hEmp = 1 AND f.HasAnyPunch = 1 THEN 0
                   ELSE f.RowNightMinutesAdj
               END AS EffRowNightAdj,
               CASE
                   WHEN f.IsFixed10hEmp = 1 AND f.HasAnyPunch = 1 THEN 0
                   ELSE f.RowNightMinutesRaw
               END AS EffRowNightRaw,
               CASE
                   WHEN f.IsFixed10hEmp = 1 AND f.HasAnyPunch = 1 THEN 600
                   WHEN f.IsTouchingBreakDay = 1 THEN f.DailyTotalTimeAdj - f.TouchBreakDeductMin
                   WHEN f.HasTxShift = 1 AND f.DailyRawPunchCount >= 4 AND f.DailyTotalTimeAdj < 600 THEN 600
                   ELSE f.DailyTotalTimeAdj
               END AS EffDailyTotalTimeAdj
        FROM CTE_BreakFlagged f
    ),
    CTE_EffCumulative AS (
        SELECT a.*,
               SUM(a.EffRowTotalAdj) OVER (PARTITION BY a.employeeNum, a.attendanceDate ORDER BY a.clock1Adj, a.attendanceRowId ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS EffCumTotalAdj,
               ISNULL(SUM(a.EffRowTotalAdj) OVER (PARTITION BY a.employeeNum, a.attendanceDate ORDER BY a.clock1Adj, a.attendanceRowId ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING), 0) AS EffPrevCumTotalAdj,
               SUM(a.EffRowTotalRaw) OVER (PARTITION BY a.employeeNum, a.attendanceDate ORDER BY a.clock1Adj, a.attendanceRowId ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS EffCumTotalRaw,
               ISNULL(SUM(a.EffRowTotalRaw) OVER (PARTITION BY a.employeeNum, a.attendanceDate ORDER BY a.clock1Adj, a.attendanceRowId ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING), 0) AS EffPrevCumTotalRaw
        FROM CTE_AdjustedRows a
    ),
    CTE_FinalBuckets AS (
        SELECT d.*,
               CASE WHEN d.EffCumTotalAdj <= 480 THEN 0 WHEN d.EffPrevCumTotalAdj >= 480 THEN d.EffRowTotalAdj ELSE d.EffCumTotalAdj - 480 END AS RowOTAdj,
               CASE WHEN d.EffCumTotalRaw <= 480 THEN 0 WHEN d.EffPrevCumTotalRaw >= 480 THEN d.EffRowTotalRaw ELSE d.EffCumTotalRaw - 480 END AS RowOTRaw
        FROM CTE_EffCumulative d
    )
    SELECT employeeNum, employeeName, employeeNickName, deviceEmployeeCode, deptName, title, branch, attendanceDate, dayOfWeekName, shiftAssigned, shiftStartTime, shiftEndTime, totalShiftsWorked, clock1, clock1Adj, clock2, clock2Adj, clock3, clock3Adj, clock4, clock4Adj, clockInLate, clockInLateAdj, clockOutEarly, clockOutEarlyAdj, clockOutLate, clockOutLateAdj,
           EffRowTotalRaw AS RowTotalWorkingTimeRaw, EffRowTotalAdj AS RowTotalWorkingTimeAdj,
           RowOTRaw, RowOTAdj,
           CASE WHEN EffRowDayBaseRaw >= RowOTRaw THEN EffRowDayBaseRaw - RowOTRaw ELSE 0 END AS RowDayMinutesRaw,
           CASE WHEN EffRowDayBaseAdj >= RowOTAdj THEN EffRowDayBaseAdj - RowOTAdj ELSE 0 END AS RowDayMinutesAdj,
           EffRowNightRaw AS RowNightMinutesRaw, EffRowNightAdj AS RowNightMinutesAdj,
           CASE WHEN LongestShiftSeq = 1 THEN CAST(ROUND(CASE WHEN EffDailyTotalTimeAdj >= 480 THEN 1.00 ELSE EffDailyTotalTimeAdj / 480.0 END, 2) AS DECIMAL(10,2)) ELSE 0.00 END AS totalManDay,
           punchStatusFlag,
           MainShiftCount, ExtraShiftMinsAdj, IsTouchingBreakDay, TouchBreakDeductMin, DailyTotalTimeAdj, EffDailyTotalTimeAdj, IsFixed10hEmp, MinMainEnd, MaxMainStart, FirstMainInAdj, LastMainOutAdj,
           CASE WHEN MainShiftCount = 2 AND MinMainEnd < MaxMainStart AND DATEDIFF(MINUTE, MinMainEnd, MaxMainStart) <= 120 AND HasLateFlagExtended = 1 AND HasEarlyFlagOnMain = 1 THEN 1 ELSE 0 END AS IsLunchBridgeDay,
           CASE WHEN MainShiftCount = 2 AND MinMainEnd < MaxMainStart AND DATEDIFF(MINUTE, MinMainEnd, MaxMainStart) <= 120 AND HasLateFlagExtended = 1 AND HasEarlyFlagOnMain = 1 THEN DATEDIFF(MINUTE, MinMainEnd, MaxMainStart) ELSE 0 END AS LunchBridgeGapMin
    INTO #FinalPayrollRows
    FROM CTE_FinalBuckets;

    IF @RunMode = 'PRELIM'
        INSERT INTO dbo.tbl_AttendancePayrollPrelim (
            employeeNum, employeeName, employeeNickName, deviceEmployeeCode, deptName, title, branch,
            attendanceDate, dayOfWeekName, shiftAssigned, shiftStartTime, shiftEndTime, totalShiftsWorked,
            clock1, clock1Adj, clock2, clock2Adj, clock3, clock3Adj, clock4, clock4Adj,
            clockInLate, clockInLateAdj, clockOutEarly, clockOutEarlyAdj, clockOutLate, clockOutLateAdj,
            totalWorkingMinutes, totalWorkingMinutesAdj, totalOtMinutes, totalOtMinutesAdj,
            dayMinutes, dayMinutesAdj, nightMinutes, nightMinutesAdj, totalManDay, punchStatusFlag
        )
        SELECT
            employeeNum, employeeName, employeeNickName, deviceEmployeeCode, deptName, title, branch,
            attendanceDate, dayOfWeekName, shiftAssigned, shiftStartTime, shiftEndTime, totalShiftsWorked,
            clock1, clock1Adj, clock2, clock2Adj, clock3, clock3Adj, clock4, clock4Adj,
            clockInLate, clockInLateAdj, clockOutEarly, clockOutEarlyAdj, clockOutLate, clockOutLateAdj,
            RowTotalWorkingTimeRaw, RowTotalWorkingTimeAdj, RowOTRaw, RowOTAdj,
            RowDayMinutesRaw, RowDayMinutesAdj, RowNightMinutesRaw, RowNightMinutesAdj, totalManDay, punchStatusFlag
        FROM #FinalPayrollRows;
    ELSE
        INSERT INTO dbo.tbl_AttendancePayrollFinal (
            employeeNum, employeeName, employeeNickName, deviceEmployeeCode, deptName, title, branch,
            attendanceDate, dayOfWeekName, shiftAssigned, shiftStartTime, shiftEndTime, totalShiftsWorked,
            clock1, clock1Adj, clock2, clock2Adj, clock3, clock3Adj, clock4, clock4Adj,
            clockInLate, clockInLateAdj, clockOutEarly, clockOutEarlyAdj, clockOutLate, clockOutLateAdj,
            totalWorkingMinutes, totalWorkingMinutesAdj, totalOtMinutes, totalOtMinutesAdj,
            dayMinutes, dayMinutesAdj, nightMinutes, nightMinutesAdj, totalManDay, punchStatusFlag
        )
        SELECT
            employeeNum, employeeName, employeeNickName, deviceEmployeeCode, deptName, title, branch,
            attendanceDate, dayOfWeekName, shiftAssigned, shiftStartTime, shiftEndTime, totalShiftsWorked,
            clock1, clock1Adj, clock2, clock2Adj, clock3, clock3Adj, clock4, clock4Adj,
            clockInLate, clockInLateAdj, clockOutEarly, clockOutEarlyAdj, clockOutLate, clockOutLateAdj,
            RowTotalWorkingTimeRaw, RowTotalWorkingTimeAdj, RowOTRaw, RowOTAdj,
            RowDayMinutesRaw, RowDayMinutesAdj, RowNightMinutesRaw, RowNightMinutesAdj, totalManDay, punchStatusFlag
        FROM #FinalPayrollRows;

    /* 6. STAGE: RULE TRACEABILITY (BR-01..BR-03, 1 row per employee x date x ruleId) */
    IF OBJECT_ID('dbo.tbl_AttendanceRuleTrace', 'U') IS NOT NULL
    BEGIN
        ;WITH DaySummary AS (
            SELECT
                employeeNum,
                attendanceDate,
                CASE WHEN MIN(shiftAssigned) = MAX(shiftAssigned) THEN MIN(shiftAssigned) ELSE CONCAT(MIN(shiftAssigned), N', ', MAX(shiftAssigned)) END AS shifts,
                MAX(MainShiftCount) AS mainCnt,
                MAX(ExtraShiftMinsAdj) AS extraMin,
                MAX(IsTouchingBreakDay) AS isTouchBreak,
                MAX(TouchBreakDeductMin) AS deductMin,
                MAX(DailyTotalTimeAdj) AS beforeMin,
                MAX(EffDailyTotalTimeAdj) AS finalMin,
                MAX(IsFixed10hEmp) AS isFixed10h,
                CONVERT(VARCHAR(5), MIN(MinMainEnd), 108) AS mainEnd1,
                CONVERT(VARCHAR(5), MAX(MaxMainStart), 108) AS mainStart2,
                CONVERT(VARCHAR(5), MIN(FirstMainInAdj), 108) AS firstIn,
                CONVERT(VARCHAR(5), MAX(LastMainOutAdj), 108) AS lastOut,
                MAX(IsLunchBridgeDay) AS isLunchBridge,
                MAX(LunchBridgeGapMin) AS lunchBridgeGapMin
            FROM #FinalPayrollRows
            GROUP BY employeeNum, attendanceDate
        )
        INSERT INTO dbo.tbl_AttendanceRuleTrace (
            runId, runMode, employeeNum, attendanceDate, ruleId, ruleVersion, status,
            inputJson, reason, beforeMinutes, deltaMinutes, afterMinutes, formula, finalMinutes
        )
        SELECT @RunId, @RunMode, d.employeeNum, d.attendanceDate, r.ruleId, 'v1.0', r.status,
               CONCAT('{"shifts":"', REPLACE(d.shifts, '"', ''), '","in":"', ISNULL(d.firstIn, ''), '","out":"', ISNULL(d.lastOut, ''), '","mainCnt":', d.mainCnt, ',"extraMin":', d.extraMin, '}'),
               r.reason, r.beforeMin, r.deltaMin, r.afterMin, r.formula, d.finalMin
        FROM DaySummary d
        OUTER APPLY (
            SELECT COUNT(*) AS rawCnt
            FROM dbo.CheckInOut cio
            JOIN dbo.NHANVIEN nv ON CAST(nv.MaChamCong AS VARCHAR(50)) = CAST(cio.MaChamCong AS VARCHAR(50))
            WHERE nv.MaNhanVien = d.employeeNum
              AND CAST(cio.GioCham AS DATE) = d.attendanceDate
        ) rp
        OUTER APPLY (
            SELECT MAX(CAST(ISNULL(sc.extraShiftFlag, 0) AS INT)) AS hasExtraFlag
            FROM dbo.tbl_attendanceSchedDailyApproved sc
            WHERE sc.employeeNum = d.employeeNum
              AND CAST(sc.attendanceDate AS DATE) = d.attendanceDate
              AND ISNULL(sc.IsDeleted, 0) = 0
        ) ef
        CROSS APPLY (
            SELECT
                'BR-00.1' AS ruleId,
                CASE WHEN ISNULL(rp.rawCnt, 0) >= 2 AND d.finalMin = 0 THEN 'FAIL'
                     WHEN d.finalMin > 960 AND d.isFixed10h = 0 THEN 'FAIL'
                     WHEN ISNULL(rp.rawCnt, 0) >= 2 THEN 'PASS'
                     ELSE 'N/A' END AS status,
                CASE WHEN ISNULL(rp.rawCnt, 0) >= 2 AND d.finalMin = 0 THEN CONCAT(N'CẢNH BÁO: Có ', rp.rawCnt, N' lần chấm nhưng 0 phút tính lương!')
                     WHEN d.finalMin > 960 AND d.isFixed10h = 0 THEN CONCAT(N'CẢNH BÁO: Tổng giờ bất thường > 16h (', d.finalMin, N' phút) — kiểm tra tràn qua nửa đêm!')
                     WHEN ISNULL(rp.rawCnt, 0) >= 2 THEN CONCAT(N'Có ', rp.rawCnt, N' lần chấm và ', d.finalMin, N' phút tính lương.')
                     ELSE CONCAT(N'Chỉ có ', ISNULL(rp.rawCnt, 0), N' lần chấm gốc.') END AS reason,
                d.finalMin AS beforeMin, 0 AS deltaMin, d.finalMin AS afterMin,
                N'rawPunchCount>=2 => 0<finalMinutes<=960' AS formula
            UNION ALL
            SELECT
                'BR-00.2',
                CASE WHEN ISNULL(rp.rawCnt, 0) > 4 AND d.mainCnt = 1 AND EXISTS (SELECT 1 FROM #FinalPayrollRows fr WHERE fr.employeeNum = d.employeeNum AND fr.attendanceDate = d.attendanceDate AND fr.punchStatusFlag = '4 Punches') THEN 'PASS'
                     WHEN ISNULL(rp.rawCnt, 0) > 4 AND d.mainCnt = 1 AND EXISTS (SELECT 1 FROM #FinalPayrollRows fr WHERE fr.employeeNum = d.employeeNum AND fr.attendanceDate = d.attendanceDate AND fr.punchStatusFlag = 'Excess Punches') THEN 'FAIL'
                     ELSE 'N/A' END,
                CASE WHEN ISNULL(rp.rawCnt, 0) > 4 AND d.mainCnt = 1 AND EXISTS (SELECT 1 FROM #FinalPayrollRows fr WHERE fr.employeeNum = d.employeeNum AND fr.attendanceDate = d.attendanceDate AND fr.punchStatusFlag = '4 Punches')
                         THEN CONCAT(N'Gộp trùng punch (raw=', rp.rawCnt, N' -> cụm 15p; ngoài: theo cờ sớm/muộn, giữa: sớm OUT/muộn IN).')
                     WHEN ISNULL(rp.rawCnt, 0) > 4 AND d.mainCnt = 1 AND EXISTS (SELECT 1 FROM #FinalPayrollRows fr WHERE fr.employeeNum = d.employeeNum AND fr.attendanceDate = d.attendanceDate AND fr.punchStatusFlag = 'Excess Punches')
                         THEN CONCAT(N'Vẫn dư punch sau gộp 15p (raw=', rp.rawCnt, N') — giữ IN/OUT, cần HR kiểm tra thủ công.')
                     ELSE N'Không phát sinh gộp trùng 4-punch.' END,
                d.finalMin, 0, d.finalMin, N'burst<=900s -> unified IN/OUT (flag-aware), mid=conservative (exp=4, midCnt=2)'
            UNION ALL
            SELECT
                'BR-01.1' AS ruleId,
                CASE WHEN d.isFixed10h = 1 THEN 'N/A' WHEN d.mainCnt = 2 AND d.mainEnd1 = d.mainStart2 THEN 'PASS' ELSE 'FAIL' END AS status,
                CASE WHEN d.isFixed10h = 1 THEN N'NV cố định 10h (AUTO_10H) — không áp dụng.'
                     WHEN d.mainCnt = 2 AND d.mainEnd1 = d.mainStart2 THEN CONCAT(N'Hai ca liên tiếp: ', d.mainEnd1, N' = ', d.mainStart2)
                     ELSE CONCAT(N'Số ca chính = ', d.mainCnt, N', không có biên liền kề.') END AS reason,
                d.beforeMin AS beforeMin, 0 AS deltaMin, d.beforeMin AS afterMin,
                N'mainCnt=2 AND shift1End=shift2Start' AS formula
            UNION ALL
            SELECT
                'BR-01.2',
                CASE WHEN d.isFixed10h = 1 THEN 'N/A' WHEN d.isTouchBreak = 1 THEN 'PASS' ELSE 'FAIL' END,
                CASE WHEN d.isFixed10h = 1 THEN N'AUTO_10H — không trừ nghỉ.'
                     WHEN d.isTouchBreak = 1 THEN N'Chưa trừ giờ nghỉ tự nhiên (gap=0); áp dụng trừ 60 phút một lần.'
                     ELSE N'Không thuộc diện trừ nghỉ cố định 60 phút.' END,
                d.beforeMin, 0, d.beforeMin, N'naturalGap=0 -> deduct=MAX(0, 60-gap)'
            UNION ALL
            SELECT
                'BR-01.3',
                CASE WHEN d.isLunchBridge = 1 THEN 'PASS' ELSE 'N/A' END,
                CASE WHEN d.isLunchBridge = 1 THEN CONCAT(N'Làm xuyên trưa (2 ca có khoảng nghỉ ', d.lunchBridgeGapMin, N'p, S1 Về Trễ=1 & S2 Vào Sớm=1, chỉ 2 lần chấm) — nối ca không trừ 1 tiếng.')
                     ELSE N'Không thuộc diện nối ca xuyên trưa.' END,
                CASE WHEN d.isLunchBridge = 1 THEN d.beforeMin - d.lunchBridgeGapMin ELSE d.beforeMin END,
                CASE WHEN d.isLunchBridge = 1 THEN d.lunchBridgeGapMin ELSE 0 END,
                d.beforeMin,
                N'S1.allowCheckOutLate=1 AND S2.allowCheckInEarly=1 AND BlockTotal=2 -> bridge gap'
            UNION ALL
            SELECT
                'BR-02.1',
                CASE WHEN d.mainCnt = 2 THEN 'PASS' ELSE 'FAIL' END,
                CONCAT(N'Số ca chính trong ngày: ', d.mainCnt, N' (', d.shifts, N')'),
                d.beforeMin, 0, d.beforeMin, N'mainCnt = 2'
            UNION ALL
            SELECT
                'BR-02.2',
                CASE WHEN d.isTouchBreak = 1 THEN 'PASS' ELSE 'N/A' END,
                CASE WHEN d.isTouchBreak = 1 THEN CONCAT(ISNULL(d.lastOut, ''), N' - ', ISNULL(d.firstIn, ''), N' = ', d.beforeMin, N' phút')
                     ELSE N'Tính theo từng ca riêng lẻ.' END,
                d.beforeMin, 0, d.beforeMin, N'lastOut - firstIn (before break)'
            UNION ALL
            SELECT
                'BR-02.3',
                CASE WHEN d.isFixed10h = 1 THEN 'N/A' WHEN d.isTouchBreak = 1 THEN 'PASS' ELSE 'N/A' END,
                CASE WHEN d.isFixed10h = 1 THEN N'AUTO_10H — giữ cố định 600 phút.'
                     WHEN d.isTouchBreak = 1 THEN CONCAT(d.beforeMin, N' - ', d.deductMin, N' = ', d.beforeMin - d.deductMin, N' phút')
                     ELSE N'Không trừ 60 phút.' END,
                d.beforeMin, -d.deductMin, d.beforeMin - d.deductMin, N'beforeMinutes - deductMinutes'
            UNION ALL
            SELECT
                'BR-03.1',
                CASE WHEN d.extraMin > 0 THEN 'PASS'
                     WHEN ISNULL(ef.hasExtraFlag, 0) = 1 THEN 'FAIL'
                     ELSE 'N/A' END,
                CASE WHEN d.extraMin > 0 THEN CONCAT(N'Phát sinh ngoài ca chính: +', d.extraMin, N' phút')
                     WHEN ISNULL(ef.hasExtraFlag, 0) = 1 THEN N'Đã gắn cờ Ca Phát Sinh=1 nhưng không tìm thấy cặp punch hợp lệ (>=30 phút).'
                     ELSE N'Không gắn cờ Ca Phát Sinh.' END,
                d.finalMin - d.extraMin, d.extraMin, d.finalMin, N'mainMinutes + extraMinutes'
        ) r;
    END;

    DROP TABLE #EmployeePunches;
    DROP TABLE #ShiftEdges;
    DROP TABLE #NeighborDates;
    DROP TABLE #FinalPayrollRows;
    DROP TABLE #EligibleDates;
    DROP TABLE #RequestedDates;

    COMMIT TRAN;
END;
GO
