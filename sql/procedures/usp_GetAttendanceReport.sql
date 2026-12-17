CREATE OR ALTER PROCEDURE dbo.usp_GetAttendanceReport
    @ReportDate DATE = NULL,
    @RunMode VARCHAR(10) = 'FINAL' -- 'PRELIM' or 'FINAL'
AS
BEGIN
    SET NOCOUNT ON;

    DECLARE @TargetTable VARCHAR(100) = CASE WHEN @RunMode = 'PRELIM' THEN 'dbo.tbl_AttendancePayrollPrelim' ELSE 'dbo.tbl_AttendancePayrollFinal' END;
    DECLARE @SQL NVARCHAR(MAX) = N'';

    SET @SQL = @SQL + N'
    WITH CTE_AllDates AS (
        SELECT CAST(@ReportDate AS DATE) AS attendanceDate
    ),
    CTE_AllEmployees AS (
        SELECT nv.MaNhanVien, nv.TenNhanVien, nv.MaChamCong, nv.ChucVu, nv.MaKhuVuc, nv.MaPhongBan, pb.TenPhongBan, kv.TenKhuVuc
        FROM [dbo].[NHANVIEN] nv
        LEFT JOIN [dbo].[PHONGBAN] pb ON nv.MaPhongBan = pb.MaPhongBan
        LEFT JOIN [dbo].[KHUVUC] kv ON nv.MaKhuVuc = kv.MaKhuVuc
        WHERE ISNULL(nv.NghiViecTamThoi, 0) = 0
    ),
    CTE_EmployeeDateGrid AS (
        SELECT d.attendanceDate, e.MaNhanVien, e.TenNhanVien, e.MaChamCong, e.TenPhongBan, e.TenKhuVuc
        FROM CTE_AllDates d
        CROSS JOIN CTE_AllEmployees e
    )
    SELECT
        g.MaNhanVien AS [Mã Nhân Viên],
        g.TenNhanVien AS [Tên Nhân Viên],
        t1.employeeNickName AS [Tên Thường Gọi],
        CONVERT(VARCHAR(10), g.attendanceDate, 23) AS [Ngày Làm Việc],
        g.TenKhuVuc AS [Chi Nhánh Mặc Định],
        g.TenPhongBan AS [Phòng Ban],
        CASE WHEN t1.shiftAssigned LIKE ''PHAT_SINH%'' THEN g.TenKhuVuc ELSE PARSENAME(REPLACE(t1.shiftAssigned, ''_'', ''.''), 3) END AS [Chi Nhánh làm việc],
        CASE WHEN t1.shiftAssigned IS NOT NULL AND t1.shiftAssigned NOT LIKE ''PHAT_SINH%'' AND UPPER(TRIM(PARSENAME(REPLACE(t1.shiftAssigned, ''_'', ''.''), 3))) <> UPPER(TRIM(g.TenKhuVuc)) THEN N''Làm ở chi nhánh khác với chi nhánh mặc định'' ELSE N'''' END AS [Cảnh Báo Chi Nhánh],
        t1.shiftAssigned AS [Ca Làm Việc],
        CASE PARSENAME(REPLACE(t1.shiftAssigned, ''_'', ''.''), 2)
            WHEN ''KH''   THEN N''KHO HÀNG''
            WHEN ''XLDH'' THEN N''XỬ LÝ ĐƠN HÀNG''
            WHEN ''TN''   THEN N''THU NGÂN''
            WHEN ''TX''   THEN N''TÀI XẾ''
            WHEN ''SH''   THEN N''SOẠN HÀNG''
            WHEN ''TLVH'' THEN N''Trợ Lý Vận Hành''
            ELSE PARSENAME(REPLACE(t1.shiftAssigned, ''_'', ''.''), 2)
        END AS [Vị Trí Làm Việc],
        CONVERT(CHAR(5), t1.shiftStartTime, 108) AS [Giờ Bắt Đầu Vào],
        CONVERT(CHAR(5), t1.shiftEndTime, 108) AS [Giờ Kết Thúc Ca],
        COALESCE(CONVERT(CHAR(5), t1.clock1Adj, 108), N'''') AS [Chấm Lần 1],
        COALESCE(CONVERT(CHAR(5), t1.clock2Adj, 108), N'''') AS [Chấm Lần 2],
        COALESCE(CONVERT(CHAR(5), t1.clock3Adj, 108), N'''') AS [Chấm Lần 3],
        COALESCE(CONVERT(CHAR(5), t1.clock4Adj, 108), N'''') AS [Chấm Lần 4],
        t1.clockInLateAdj AS [Số Phút Vào Trễ],
        t1.clockOutEarlyAdj AS [Số Phút Ra Sớm],
        t1.clockOutLateAdj AS [Số Phút Ra Trễ],
    ';

    SET @SQL = @SQL + N'
        CASE
            WHEN t1.employeeNum IS NULL AND t2.MaChamCong IS NOT NULL THEN N''Có Quẹt Thẻ Nhưng Không Lịch''
            WHEN t1.employeeNum IS NULL THEN N''Không Có Lịch Làm Việc''
            WHEN UPPER(TRIM(t1.employeeNum)) NOT LIKE ''PMK%'' AND UPPER(TRIM(t1.employeeNum)) NOT LIKE ''FM%'' THEN N''Mã NV không bắt đầu từ PMK hoặc FM''
            WHEN t1.totalShiftsWorked > 2 AND (t1.punchStatusFlag = ''Overlapping Shifts'' OR t1.punchStatusFlag = ''> 2 Shifts'') THEN N''Vượt quá 2 ca và trùng giờ''
            WHEN t1.totalShiftsWorked > 2 THEN N''Vượt quá 2 ca''
            WHEN t1.punchStatusFlag = ''Overlapping Shifts'' THEN N''Trùng giờ giữa các ca''
            WHEN t1.punchStatusFlag = ''Excess Punches'' THEN N''Dư Lần Chấm Công''
            WHEN t1.punchStatusFlag IN (''Paired Punches'', ''4 Punches'') THEN N''Đủ''
            WHEN t1.punchStatusFlag = ''Missed Clock In'' THEN N''Thiếu Chấm Vào''
            WHEN t1.punchStatusFlag = ''Missed Clock Out'' THEN N''Thiếu Chấm Ra''
            WHEN t1.punchStatusFlag = ''Missed Mid-Shift Punch'' THEN N''Thiếu Chấm Vào Lần 2''
            WHEN t1.punchStatusFlag = ''No Punch'' THEN N''Thiếu Chấm Vào và Ra''
            ELSE CAST(t1.punchStatusFlag AS NVARCHAR(100))
        END AS [Trạng Thái Chấm Công],

        COALESCE(t1.deviceEmployeeCode, CAST(g.MaChamCong AS VARCHAR(50))) AS deviceEmployeeCode,
        PARSENAME(REPLACE(t1.shiftAssigned, ''_'', ''.''), 1) AS [Tên Ca Làm Việc],
        t1.dayOfWeekName AS [Thứ],
        t1.totalShiftsWorked AS [Số Ca Làm Việc],
        t1.totalWorkingMinutesAdj AS [Tổng Phut Làm],
        t1.nightMinutesAdj AS [Tổng Phut Ca Đêm],
        t1.dayMinutesAdj AS [Tổng Phut Ca Ngày],
        t1.totalOtMinutesAdj AS [Tổng Phút OT],
        CASE WHEN t1.employeeNum IS NULL THEN 0.00 ELSE t1.totalManDay END AS [Công],
    ';

    SET @SQL = @SQL + N'
        CASE WHEN (t1.employeeNum IS NULL AND t2.MaChamCong IS NOT NULL)
               OR (t1.punchStatusFlag IN (''Missed Clock In'', ''Missed Clock Out'', ''Missed Mid-Shift Punch'', ''No Punch'', ''Overlapping Shifts'', ''> 2 Shifts'', ''Excess Punches''))
               OR (t1.totalShiftsWorked > 2 AND t1.shiftAssigned NOT LIKE ''PHAT_SINH%'')
               OR (UPPER(TRIM(t1.employeeNum)) NOT LIKE ''PMK%'' AND UPPER(TRIM(t1.employeeNum)) NOT LIKE ''FM%'')
               OR (ex.HasCandidate = 1)
        THEN 1 ELSE 0 END AS [Exception Review],

        CASE WHEN t1.employeeNum IS NOT NULL THEN 1 ELSE 0 END AS [Trạng Thái Lịch Làm Việc],
        COALESCE(ex.CandidateSummary, N'''') AS [Ca Phát Sinh]
    FROM CTE_EmployeeDateGrid g
    LEFT JOIN ' + @TargetTable + N' t1
        ON g.attendanceDate = t1.attendanceDate AND LTRIM(RTRIM(UPPER(g.MaNhanVien))) = LTRIM(RTRIM(UPPER(t1.employeeNum)))
    LEFT JOIN (
        SELECT
            LTRIM(RTRIM(UPPER(employeeNum))) AS empKey,
            attendanceDate,
            1 AS HasCandidate,
            MAX(CASE WHEN isPaired = 1
                     THEN N''⚠ '' + CONVERT(CHAR(5), clockInDate, 108) + N''-'' + CONVERT(CHAR(5), clockOutDate, 108) + N'' ('' + CAST(candidateMinutes AS NVARCHAR(10)) + N''p)''
                     ELSE N''Ca Phát Sinh thiếu chấm'' END) AS CandidateSummary
        FROM dbo.tbl_AttendanceExtraShiftCandidate
        WHERE runMode = ''' + @RunMode + N'''
        GROUP BY LTRIM(RTRIM(UPPER(employeeNum))), attendanceDate
    ) ex
        ON ex.empKey = LTRIM(RTRIM(UPPER(g.MaNhanVien))) AND ex.attendanceDate = g.attendanceDate
    LEFT JOIN (SELECT DISTINCT MaChamCong, CAST(NgayCham AS DATE) AS NgayCham FROM [dbo].[CheckInOut]) t2
        ON CAST(t2.MaChamCong AS VARCHAR(50)) = CAST(g.MaChamCong AS VARCHAR(50)) AND t2.NgayCham = g.attendanceDate
    ORDER BY g.attendanceDate DESC, g.TenKhuVuc, g.TenPhongBan, g.TenNhanVien, t1.shiftAssigned;
    ';

    EXEC sp_executesql @SQL, N'@ReportDate DATE', @ReportDate;
END;
GO
