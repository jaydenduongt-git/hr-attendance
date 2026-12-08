-- 001_weekly_pic_extract.sql
-- Idempotent DDL for dbo.tbl_weeklyAttendancePicExtract

SET ANSI_NULLS ON;
GO
SET QUOTED_IDENTIFIER ON;
GO

IF OBJECT_ID('dbo.tbl_weeklyAttendancePicExtract', 'U') IS NULL
BEGIN
    CREATE TABLE [dbo].[tbl_weeklyAttendancePicExtract](
        [extractId] [int] IDENTITY(1,1) NOT NULL,
        [branch] [nvarchar](100) NULL,
        [employeeNum] [nvarchar](50) NOT NULL,
        [employeeNickName] [nvarchar](100) NULL,
        [attendanceDate] [date] NOT NULL,
        [breakDuration] [int] NULL, -- Break duration in minutes (e.g., 30, 60)
        [shiftAssigned] [nvarchar](50) NOT NULL,
        [workPosition] [nvarchar](50) NULL,
        [workPeriod] [nvarchar](50) NULL,
        [week] [nvarchar](50) NULL,
        [createdDate] [datetime] NULL CONSTRAINT [DF_tbl_weeklyAttendancePicExtract_createdDate] DEFAULT (GETDATE()),
        [updatedDate] [datetime] NULL,
        [extractedPicName] [nvarchar](100) NULL,
        [executedBy] [nvarchar](100) NULL,
        CONSTRAINT [PK_tbl_weeklyAttendancePicExtract] PRIMARY KEY CLUSTERED
        (
            [employeeNum] ASC,
            [attendanceDate] ASC,
            [shiftAssigned] ASC
        )
    );
END;
GO
