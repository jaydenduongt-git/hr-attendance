-- usp_AttendanceAdjustments.sql
-- Controlled stored procedures for the append-only HR Adjustment / Override Layer.
-- Enforces maker-checker SoD, dual-approval thresholds, idempotency, and period locks.
-- Zero modifications to dbo.CheckInOut (MITA raw evidence).

CREATE OR ALTER PROCEDURE dbo.usp_SubmitAttendanceAdjustment
    @IdempotencyKey VARCHAR(100),
    @AdjType VARCHAR(20),
    @ActionCode VARCHAR(20),
    @EmployeeNum VARCHAR(50),
    @AttendanceDate DATE,
    @ShiftAssigned VARCHAR(50) = NULL,
    @PostingPeriodMonth DATE = NULL,
    @ReasonCode VARCHAR(40),
    @EvidenceRef NVARCHAR(300),
    @RequestedBy NVARCHAR(100),
    @VirtualPunchDate DATETIME2 = NULL,
    @SuppressedPunchHash CHAR(64) = NULL,
    @DeltaTotalMinutes INT = 0,
    @DeltaDayMinutes INT = 0,
    @DeltaNightMinutes INT = 0,
    @DeltaOtMinutes INT = 0,
    @PayloadJson NVARCHAR(MAX) = NULL,
    @SupersedesAdjustmentId BIGINT = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;

    IF NULLIF(LTRIM(RTRIM(@IdempotencyKey)), '') IS NULL
       OR NULLIF(LTRIM(RTRIM(@EmployeeNum)), '') IS NULL
       OR NULLIF(LTRIM(RTRIM(@EvidenceRef)), N'') IS NULL
       OR NULLIF(LTRIM(RTRIM(@RequestedBy)), N'') IS NULL
        THROW 51120, 'IdempotencyKey, EmployeeNum, EvidenceRef, and RequestedBy are required.', 1;

    -- Idempotent return if already submitted
    DECLARE @ExistingId BIGINT = (
        SELECT adjustmentId FROM dbo.tbl_AttendanceAdjustmentRequest WHERE idempotencyKey = @IdempotencyKey
    );
    IF @ExistingId IS NOT NULL
    BEGIN
        SELECT @ExistingId AS adjustmentId, 'ALREADY_EXISTS' AS status;
        RETURN;
    END;

    DECLARE @TargetPeriodMonth DATE = DATEFROMPARTS(YEAR(@AttendanceDate), MONTH(@AttendanceDate), 1);
    DECLARE @EffectivePostingMonth DATE = COALESCE(@PostingPeriodMonth, @TargetPeriodMonth);
    IF DAY(@EffectivePostingMonth) <> 1
        SET @EffectivePostingMonth = DATEFROMPARTS(YEAR(@EffectivePostingMonth), MONTH(@EffectivePostingMonth), 1);

    DECLARE @TargetStatus VARCHAR(20) = ISNULL(
        (SELECT periodStatus FROM dbo.tbl_AttendancePayrollPeriod WHERE periodMonth = @TargetPeriodMonth),
        'OPEN'
    );

    -- Enforce period rules: Type A/B require OPEN or REOPENED; Type C posts retro to next OPEN period if LOCKED
    IF @AdjType IN ('SCHED_FLAG', 'PUNCH_OVERRIDE') AND @TargetStatus IN ('VERIFIED', 'LOCKED')
        THROW 51121, 'SCHED_FLAG and PUNCH_OVERRIDE require target period OPEN or REOPENED. Use MINUTE_DELTA with an OPEN PostingPeriodMonth for LOCKED retro adjustments.', 1;

    IF @AdjType = 'MINUTE_DELTA' AND @TargetStatus = 'VERIFIED'
        THROW 51122, 'Cannot post adjustment against a VERIFIED period until it is REOPENED or LOCKED (retro).', 1;

    IF @AdjType = 'MINUTE_DELTA' AND @TargetStatus = 'LOCKED' AND @EffectivePostingMonth = @TargetPeriodMonth
        THROW 51123, 'LOCKED period requires a different OPEN PostingPeriodMonth for RETRO adjustments.', 1;

    DECLARE @DeviceCode VARCHAR(50) = (
        SELECT TOP 1 CAST(MaChamCong AS VARCHAR(50))
        FROM dbo.NHANVIEN
        WHERE MaNhanVien = @EmployeeNum
    );

    DECLARE @RequiresDual BIT = CASE
        WHEN @ActionCode = 'SUPPRESS' THEN 1
        WHEN @EffectivePostingMonth <> @TargetPeriodMonth THEN 1
        WHEN ABS(ISNULL(@DeltaTotalMinutes, 0)) > 120 THEN 1
        WHEN @ReasonCode = 'FRAUD_CLAWBACK' THEN 1
        ELSE 0
    END;

    BEGIN TRAN;

    INSERT INTO dbo.tbl_AttendanceAdjustmentRequest (
        idempotencyKey, adjType, actionCode, employeeNum, deviceEmployeeCode,
        attendanceDate, shiftAssigned, targetPeriodMonth, postingPeriodMonth,
        reasonCode, evidenceRef, virtualPunchDate, suppressedPunchHash,
        deltaTotalMinutes, deltaDayMinutes, deltaNightMinutes, deltaOtMinutes,
        payloadJson, supersedesAdjustmentId, requiresDualApproval, requestedBy
    )
    VALUES (
        @IdempotencyKey, @AdjType, @ActionCode, @EmployeeNum, @DeviceCode,
        @AttendanceDate, @ShiftAssigned, @TargetPeriodMonth, @EffectivePostingMonth,
        @ReasonCode, @EvidenceRef, @VirtualPunchDate, @SuppressedPunchHash,
        ISNULL(@DeltaTotalMinutes, 0), ISNULL(@DeltaDayMinutes, 0), ISNULL(@DeltaNightMinutes, 0), ISNULL(@DeltaOtMinutes, 0),
        @PayloadJson, @SupersedesAdjustmentId, @RequiresDual, @RequestedBy
    );

    DECLARE @NewId BIGINT = SCOPE_IDENTITY();

    INSERT INTO dbo.tbl_AttendanceAdjustmentEvent (
        adjustmentId, eventStatus, actor, actorRole, note, deltaMinutes
    )
    VALUES (
        @NewId, 'SUBMITTED', @RequestedBy, 'MAKER',
        CONCAT('Submitted ', @AdjType, '/', @ActionCode, ' (', @ReasonCode, ')'),
        ISNULL(@DeltaTotalMinutes, 0)
    );

    COMMIT TRAN;

    SELECT @NewId AS adjustmentId, 'SUBMITTED' AS status, @RequiresDual AS requiresDualApproval;
END;
GO

CREATE OR ALTER PROCEDURE dbo.usp_ApproveAttendanceAdjustment
    @AdjustmentId BIGINT,
    @Approver NVARCHAR(100),
    @ApproverRole VARCHAR(30) = 'CHECKER',
    @Note NVARCHAR(500) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;

    DECLARE @ReqBy NVARCHAR(100), @EmpNum VARCHAR(50), @IsRejected BIT, @IsReversed BIT, @IsApplied BIT;
    SELECT
        @ReqBy = requestedBy,
        @EmpNum = employeeNum,
        @IsRejected = isRejected,
        @IsReversed = isReversed,
        @IsApplied = isApplied
    FROM dbo.vw_AttendanceAdjustmentStatus
    WHERE adjustmentId = @AdjustmentId;

    IF @ReqBy IS NULL
        THROW 51124, 'Adjustment request not found.', 1;
    IF @IsRejected = 1 OR @IsReversed = 1 OR @IsApplied = 1
        THROW 51125, 'Adjustment request is already closed (APPLIED/REJECTED/REVERSED).', 1;

    -- Maker-checker Segregation of Duties (SoD)
    IF LOWER(LTRIM(RTRIM(@Approver))) = LOWER(LTRIM(RTRIM(@ReqBy)))
        THROW 51126, 'SoD violation: Approver cannot be the same as RequestedBy.', 1;
    IF LOWER(LTRIM(RTRIM(@Approver))) = LOWER(LTRIM(RTRIM(@EmpNum)))
        THROW 51127, 'SoD violation: Approver cannot be the beneficiary employee.', 1;

    IF EXISTS (
        SELECT 1 FROM dbo.tbl_AttendanceAdjustmentEvent
        WHERE adjustmentId = @AdjustmentId AND eventStatus = 'APPROVED'
          AND LOWER(LTRIM(RTRIM(actor))) = LOWER(LTRIM(RTRIM(@Approver)))
    )
        THROW 51128, 'Duplicate approval: This actor already approved this adjustment.', 1;

    INSERT INTO dbo.tbl_AttendanceAdjustmentEvent (
        adjustmentId, eventStatus, actor, actorRole, note
    )
    VALUES (
        @AdjustmentId, 'APPROVED', @Approver, @ApproverRole, ISNULL(@Note, N'Approved')
    );

    SELECT adjustmentId, approvalCount, requiredApprovals,
           CASE WHEN approvalCount >= requiredApprovals THEN 'READY_TO_APPLY' ELSE 'PENDING_SECOND_APPROVAL' END AS nextState
    FROM dbo.vw_AttendanceAdjustmentStatus
    WHERE adjustmentId = @AdjustmentId;
END;
GO

CREATE OR ALTER PROCEDURE dbo.usp_RejectAttendanceAdjustment
    @AdjustmentId BIGINT,
    @Actor NVARCHAR(100),
    @Note NVARCHAR(500)
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;

    IF NULLIF(LTRIM(RTRIM(@Note)), N'') IS NULL
        THROW 51129, 'Rejection note is required.', 1;

    IF NOT EXISTS (SELECT 1 FROM dbo.tbl_AttendanceAdjustmentRequest WHERE adjustmentId = @AdjustmentId)
        THROW 51124, 'Adjustment request not found.', 1;

    IF EXISTS (
        SELECT 1 FROM dbo.vw_AttendanceAdjustmentStatus
        WHERE adjustmentId = @AdjustmentId AND (isApplied = 1 OR isReversed = 1 OR isRejected = 1)
    )
        THROW 51125, 'Adjustment request is already closed.', 1;

    INSERT INTO dbo.tbl_AttendanceAdjustmentEvent (
        adjustmentId, eventStatus, actor, actorRole, note
    )
    VALUES (@AdjustmentId, 'REJECTED', @Actor, 'CHECKER', @Note);

    SELECT @AdjustmentId AS adjustmentId, 'REJECTED' AS status;
END;
GO

CREATE OR ALTER PROCEDURE dbo.usp_ApplyAttendanceAdjustment
    @AdjustmentId BIGINT,
    @AppliedBy NVARCHAR(100),
    @Note NVARCHAR(500) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;

    DECLARE @ApprovalCount INT, @RequiredApprovals INT, @IsApplied BIT, @IsRejected BIT, @IsReversed BIT,
            @AdjType VARCHAR(20), @EmpNum VARCHAR(50), @AttDate DATE, @PostingMonth DATE, @DeltaMin INT;

    SELECT
        @ApprovalCount = approvalCount,
        @RequiredApprovals = requiredApprovals,
        @IsApplied = isApplied,
        @IsRejected = isRejected,
        @IsReversed = isReversed,
        @AdjType = adjType,
        @EmpNum = employeeNum,
        @AttDate = attendanceDate,
        @PostingMonth = postingPeriodMonth,
        @DeltaMin = deltaTotalMinutes
    FROM dbo.vw_AttendanceAdjustmentStatus
    WHERE adjustmentId = @AdjustmentId;

    IF @AdjType IS NULL
        THROW 51124, 'Adjustment request not found.', 1;
    IF @IsApplied = 1 OR @IsRejected = 1 OR @IsReversed = 1
        THROW 51125, 'Adjustment request is already closed.', 1;
    IF @ApprovalCount < @RequiredApprovals
        THROW 51130, 'Insufficient approvals. Dual approval is required for SUPPRESS, RETRO, |delta|>120m, or FRAUD_CLAWBACK.', 1;

    DECLARE @BeforeMin INT = ISNULL((
        SELECT SUM(totalWorkingMinutesAdj)
        FROM dbo.tbl_AttendancePayrollFinal
        WHERE employeeNum = @EmpNum AND attendanceDate = @AttDate
    ), 0);

    INSERT INTO dbo.tbl_AttendanceAdjustmentEvent (
        adjustmentId, eventStatus, actor, actorRole, note,
        beforeMinutes, afterMinutes, deltaMinutes
    )
    VALUES (
        @AdjustmentId, 'APPLIED', @AppliedBy, 'PAYROLL_APPLY',
        ISNULL(@Note, CONCAT('Applied ', @AdjType, ' to posting period ', CONVERT(VARCHAR(10), @PostingMonth, 23))),
        @BeforeMin,
        @BeforeMin + CASE WHEN @AdjType = 'MINUTE_DELTA' THEN ISNULL(@DeltaMin, 0) ELSE 0 END,
        CASE WHEN @AdjType = 'MINUTE_DELTA' THEN ISNULL(@DeltaMin, 0) ELSE 0 END
    );

    SELECT @AdjustmentId AS adjustmentId, 'APPLIED' AS status, @PostingMonth AS postingPeriodMonth;
END;
GO

CREATE OR ALTER PROCEDURE dbo.usp_ReverseAttendanceAdjustment
    @AdjustmentId BIGINT,
    @ReversedBy NVARCHAR(100),
    @Note NVARCHAR(500)
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;

    IF NULLIF(LTRIM(RTRIM(@Note)), N'') IS NULL
        THROW 51131, 'Reversal reason note is required.', 1;

    IF NOT EXISTS (
        SELECT 1 FROM dbo.vw_AttendanceAdjustmentStatus
        WHERE adjustmentId = @AdjustmentId AND isApplied = 1 AND isReversed = 0
    )
        THROW 51132, 'Only an APPLIED, non-reversed adjustment can be reversed.', 1;

    INSERT INTO dbo.tbl_AttendanceAdjustmentEvent (
        adjustmentId, eventStatus, actor, actorRole, note
    )
    VALUES (@AdjustmentId, 'REVERSED', @ReversedBy, 'PAYROLL_REVERSE', @Note);

    SELECT @AdjustmentId AS adjustmentId, 'REVERSED' AS status;
END;
GO
