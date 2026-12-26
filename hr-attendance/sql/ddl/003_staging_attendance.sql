-- 003_staging_attendance.sql
-- Idempotent DDL for attendance calculation staging tables.

IF OBJECT_ID('dbo.stg_AttendanceBase', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.stg_AttendanceBase (
        attendanceRowId INT PRIMARY KEY,
        employeeNum VARCHAR(50),
        employeeName NVARCHAR(100),
        employeeNickName NVARCHAR(100),
        deviceEmployeeCode VARCHAR(50),
        deptName NVARCHAR(100),
        title NVARCHAR(100),
        branch NVARCHAR(100),
        attendanceDate DATE,
        dayOfWeekName NVARCHAR(20),
        shiftAssigned VARCHAR(50),
        shiftStartTime TIME,
        shiftEndTime TIME,
        isScheduledShift INT,
        allowCheckOutEarly INT,
        allowCheckInEarly INT,
        allowCheckOutLate INT,
        allowMissingTime INT,
        employeeHireDate DATE,
        isTemporarilyInactive INT,
        companyCode VARCHAR(50),
        holidayName NVARCHAR(100),
        holidayOtMultiplier DECIMAL(10,2),
        isPublicHoliday INT,
        isWeekend INT,
        totalShiftsWorked INT,
        shiftCountFlag VARCHAR(20),
        timeTrackingSystem VARCHAR(50),
        extractedDate DATETIME,
        BaseStartDT DATETIME,
        BaseEndDT DATETIME
    );
END;
GO

IF OBJECT_ID('dbo.stg_AttendanceProcessedPunches', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.stg_AttendanceProcessedPunches (
        attendanceRowId INT PRIMARY KEY,
        employeeNum VARCHAR(50),
        employeeName NVARCHAR(100),
        employeeNickName NVARCHAR(100),
        deviceEmployeeCode VARCHAR(50),
        deptName NVARCHAR(100),
        title NVARCHAR(100),
        branch NVARCHAR(100),
        attendanceDate DATE,
        dayOfWeekName NVARCHAR(20),
        shiftAssigned VARCHAR(50),
        shiftStartTime TIME,
        shiftEndTime TIME,
        totalShiftsWorked INT,
        allowCheckInEarly INT,
        allowCheckOutLate INT,
        clock1 TIME,
        clock1Adj TIME,
        clock2 TIME,
        clock2Adj TIME,
        clock3 TIME,
        clock3Adj TIME,
        clock4 TIME,
        clock4Adj TIME,
        punchStatusFlag VARCHAR(50)
    );
END;
GO

IF OBJECT_ID('dbo.stg_AttendanceTimeCalcs', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.stg_AttendanceTimeCalcs (
        attendanceRowId INT PRIMARY KEY,
        employeeNum VARCHAR(50),
        employeeName NVARCHAR(100),
        employeeNickName NVARCHAR(100),
        deviceEmployeeCode VARCHAR(50),
        deptName NVARCHAR(100),
        title NVARCHAR(100),
        branch NVARCHAR(100),
        attendanceDate DATE,
        dayOfWeekName NVARCHAR(20),
        shiftAssigned VARCHAR(50),
        shiftStartTime TIME,
        shiftEndTime TIME,
        totalShiftsWorked INT,
        allowCheckInEarly INT,
        allowCheckOutLate INT,
        clock1 TIME,
        clock1Adj TIME,
        clock2 TIME,
        clock2Adj TIME,
        clock3 TIME,
        clock3Adj TIME,
        clock4 TIME,
        clock4Adj TIME,
        punchStatusFlag VARCHAR(50),
        RowTotalWorkingTimeRaw INT,
        RowTotalWorkingTimeAdj INT,
        RowDayMinutesRaw INT,
        RowDayMinutesAdj INT,
        RowNightMinutesRaw INT,
        RowNightMinutesAdj INT,
        clockInLate INT,
        clockInLateAdj INT,
        clockOutEarly INT,
        clockOutEarlyAdj INT,
        clockOutLate INT,
        clockOutLateAdj INT
    );
END;
GO

IF OBJECT_ID('dbo.stg_AttendanceDailyCumulative', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.stg_AttendanceDailyCumulative (
        attendanceRowId INT PRIMARY KEY,
        employeeNum VARCHAR(50),
        employeeName NVARCHAR(100),
        employeeNickName NVARCHAR(100),
        deviceEmployeeCode VARCHAR(50),
        deptName NVARCHAR(100),
        title NVARCHAR(100),
        branch NVARCHAR(100),
        attendanceDate DATE,
        dayOfWeekName NVARCHAR(20),
        shiftAssigned VARCHAR(50),
        shiftStartTime TIME,
        shiftEndTime TIME,
        totalShiftsWorked INT,
        allowCheckInEarly INT,
        allowCheckOutLate INT,
        clock1 TIME,
        clock1Adj TIME,
        clock2 TIME,
        clock2Adj TIME,
        clock3 TIME,
        clock3Adj TIME,
        clock4 TIME,
        clock4Adj TIME,
        punchStatusFlag VARCHAR(50),
        RowTotalWorkingTimeRaw INT,
        RowTotalWorkingTimeAdj INT,
        RowDayMinutesRaw INT,
        RowDayMinutesAdj INT,
        RowNightMinutesRaw INT,
        RowNightMinutesAdj INT,
        clockInLate INT,
        clockInLateAdj INT,
        clockOutEarly INT,
        clockOutEarlyAdj INT,
        clockOutLate INT,
        clockOutLateAdj INT,
        CumDayMinutesAdj INT,
        PreviousCumDayMinutesAdj INT,
        CumDayMinutesRaw INT,
        PreviousCumDayMinutesRaw INT,
        CumTotalTimeAdj INT,
        PreviousCumTotalTimeAdj INT,
        CumTotalTimeRaw INT,
        PreviousCumTotalTimeRaw INT
    );
END;
GO
