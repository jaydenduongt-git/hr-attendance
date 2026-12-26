-- Final attendance payroll export query
SELECT
    attendanceDate                          AS 'Ngày Làm',
    branch                                  AS 'Chi Nhánh',
    deviceEmployeeCode                      AS 'Mã Chấm Công',
    employeeNum                             AS 'Mã Nhân Viên',
    employeeName                            AS 'Tên Nhân Viên',
    deptName                                AS 'Phòng Ban',
    title                                   AS 'Chức Vụ',
    shiftAssigned                           AS 'Ca',
    shiftStartTime                          AS 'Giờ Ca Bắt Đầu',
    shiftEndTime                            AS 'Giờ Ca Kết Thúc',
    clock1Adj                               AS 'Chấm Lần 1',
    clock2Adj                               AS 'Chấm Lần 2',
    clock3Adj                               AS 'Chấm Lần 3',
    clock4Adj                               AS 'Chấm Lần 4',
    clockInLateAdj                          AS 'Vào Trễ',
    clockOutEarlyAdj                        AS 'Ra Sớm',
    [totalWorkingMinutesAdj]                AS 'Tổng Số Phút Làm',
    [totalOtMinutesAdj]                     AS 'Tổng Số Phút OT',
    [dayMinutesAdj]                         AS 'Tổng Số Phút - Ca Ngày',
    [nightMinutesAdj]                       AS 'Tổng Số Phút - Ca Đêm',
    [totalManDay]                           AS 'Công'
FROM [dbo].[tbl_AttendancePayrollFinal]
WHERE branch IS NOT NULL
ORDER BY
    employeeName,
    attendanceDate;
