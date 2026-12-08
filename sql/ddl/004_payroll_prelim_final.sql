-- 004_payroll_prelim_final.sql
-- Idempotent DDL for Prelim and Final attendance payroll tables with PKs.

IF OBJECT_ID('dbo.tbl_AttendancePayrollPrelim', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.tbl_AttendancePayrollPrelim (
        employeeNum VARCHAR(50) NOT NULL,
        employeeName NVARCHAR(100) NULL,
        employeeNickName NVARCHAR(100) NULL,
        deviceEmployeeCode VARCHAR(50) NULL,
        deptName NVARCHAR(100) NULL,
        title NVARCHAR(100) NULL,
        branch NVARCHAR(100) NULL,
        attendanceDate DATE NOT NULL,
        dayOfWeekName NVARCHAR(20) NULL,
        shiftAssigned VARCHAR(50) NOT NULL,
        shiftStartTime TIME NULL,
        shiftEndTime TIME NULL,
        totalShiftsWorked INT NULL,
        clock1 TIME NULL, clock1Adj TIME NULL,
        clock2 TIME NULL, clock2Adj TIME NULL,
        clock3 TIME NULL, clock3Adj TIME NULL,
        clock4 TIME NULL, clock4Adj TIME NULL,
        clockInLate INT NULL, clockInLateAdj INT NULL,
        clockOutEarly INT NULL, clockOutEarlyAdj INT NULL,
        clockOutLate INT NULL, clockOutLateAdj INT NULL,
        totalWorkingMinutes INT NULL, totalWorkingMinutesAdj INT NULL,
        totalOtMinutes INT NULL, totalOtMinutesAdj INT NULL,
        dayMinutes INT NULL, dayMinutesAdj INT NULL,
        nightMinutes INT NULL, nightMinutesAdj INT NULL,
        totalManDay DECIMAL(10,2) NULL,
        punchStatusFlag VARCHAR(50) NULL,
        CONSTRAINT PK_tbl_AttendancePayrollPrelim PRIMARY KEY CLUSTERED
        (
            attendanceDate ASC,
            employeeNum ASC,
            shiftAssigned ASC
        )
    );
END;
GO

IF OBJECT_ID('dbo.tbl_AttendancePayrollFinal', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.tbl_AttendancePayrollFinal (
        employeeNum VARCHAR(50) NOT NULL,
        employeeName NVARCHAR(100) NULL,
        employeeNickName NVARCHAR(100) NULL,
        deviceEmployeeCode VARCHAR(50) NULL,
        deptName NVARCHAR(100) NULL,
        title NVARCHAR(100) NULL,
        branch NVARCHAR(100) NULL,
        attendanceDate DATE NOT NULL,
        dayOfWeekName NVARCHAR(20) NULL,
        shiftAssigned VARCHAR(50) NOT NULL,
        shiftStartTime TIME NULL,
        shiftEndTime TIME NULL,
        totalShiftsWorked INT NULL,
        clock1 TIME NULL,
        clock1Adj TIME NULL,
        clock2 TIME NULL,
        clock2Adj TIME NULL,
        clock3 TIME NULL,
        clock3Adj TIME NULL,
        clock4 TIME NULL,
        clock4Adj TIME NULL,
        clockInLate INT NULL,
        clockInLateAdj INT NULL,
        clockOutEarly INT NULL,
        clockOutEarlyAdj INT NULL,
        clockOutLate INT NULL,
        clockOutLateAdj INT NULL,
        totalWorkingMinutes INT NULL,
        totalWorkingMinutesAdj INT NULL,
        totalOtMinutes INT NULL,
        totalOtMinutesAdj INT NULL,
        dayMinutes INT NULL,
        dayMinutesAdj INT NULL,
        nightMinutes INT NULL,
        nightMinutesAdj INT NULL,
        totalManDay DECIMAL(10,2) NULL,
        punchStatusFlag VARCHAR(50) NULL,
        CONSTRAINT PK_tbl_AttendancePayrollFinal PRIMARY KEY CLUSTERED
        (
            attendanceDate ASC,
            employeeNum ASC,
            shiftAssigned ASC
        )
    );
END;
GO
