"""Week 2: PostgreSQL 18 / Python parity port of PMK's live payroll engine (HEAD 8caf0ac).

Mirrors usp_RefreshAttendancePayroll.sql rule-for-rule using exact Decimal ROUND_HALF_UP
arithmetic and timezone-aware Asia/Ho_Chi_Minh datetimes:
  * Option C unified 15m (900s) burst debounce & flag-aware IN/OUT selection
  * <= 60m post-shift OUT cap when allowCheckOutLate = False
  * Full DATETIME clamping for both IN and OUT
  * 4-punch split intervals [c1->c2] + [c3->c4] (real unpaid lunch break)
  * BR-01 touching 2-shift fixed 60m break deduction
  * BR-01.3 gapped 2-shift lunch bridge (S1.late & S2.early & BlockTotal=2)
  * %TX% driver rule: >= 4 raw punches -> 600m floor; < 4 -> actual time
  * Fixed 10h override for configured employees (default: PMK00018, PMK00062)
  * Day / Night (22:00-06:00) / OT (> 480m) bucket split (total is never double-paid)
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
DEFAULT_FIXED_10H_EMPLOYEES = frozenset({"PMK00018", "PMK00062"})
DEBOUNCE_SECONDS = 900
OUT_CAP_MINUTES_LATE_FALSE = 60
TX_FLOOR_MINUTES = 600
OT_THRESHOLD_MINUTES = 480


def round_half_up_minutes(seconds: int | float) -> int:
    """Match T-SQL ROUND(seconds / 60.0, 0) — half away from zero, never banker's rounding."""
    if seconds <= 0:
        return 0
    val = (Decimal(str(seconds)) / Decimal(60)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return int(val)


def round_man_day(minutes: int) -> Decimal:
    """ROUND(MIN(1.00, minutes / 480.0), 2) half away from zero."""
    if minutes <= 0:
        return Decimal("0.00")
    if minutes >= OT_THRESHOLD_MINUTES:
        return Decimal("1.00")
    return (Decimal(minutes) / Decimal(OT_THRESHOLD_MINUTES)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _to_vn(dt: datetime.datetime) -> datetime.datetime:
    return dt.replace(tzinfo=VN_TZ) if dt.tzinfo is None else dt.astimezone(VN_TZ)


def cluster_punches_900s(punches: list[datetime.datetime]) -> list[list[datetime.datetime]]:
    """Collapse punch bursts where consecutive gaps are <= 900s (15m)."""
    ordered = sorted(_to_vn(p) for p in punches)
    if not ordered:
        return []
    clusters: list[list[datetime.datetime]] = [[ordered[0]]]
    for p in ordered[1:]:
        if (p - clusters[-1][-1]).total_seconds() > DEBOUNCE_SECONDS:
            clusters.append([p])
        else:
            clusters[-1].append(p)
    return clusters


def _closest_to(cluster: list[datetime.datetime], target: datetime.datetime, *, prefer_later_tie: bool) -> datetime.datetime:
    return min(
        cluster,
        key=lambda p: (abs((p - target).total_seconds()), -p.timestamp() if prefer_later_tie else p.timestamp()),
    )


def select_option_c_punches(
    *,
    punches: list[datetime.datetime],
    shift_start: datetime.datetime,
    shift_end: datetime.datetime,
    expected_punches: int,
    allow_early: bool,
    allow_late: bool,
) -> tuple[list[datetime.datetime], str]:
    """Unified Option C flag-aware burst-debounced punch selector."""
    start = _to_vn(shift_start)
    end = _to_vn(shift_end)
    ordered = sorted(_to_vn(p) for p in punches)
    n = len(ordered)
    if n == 0:
        return [], "No Punch"
    if n == 1:
        flag = "Missed Clock Out" if abs((ordered[0] - start).total_seconds()) <= abs((ordered[0] - end).total_seconds()) else "Missed Clock In"
        return ordered, flag
    if n == expected_punches:
        flag = "4 Punches" if expected_punches == 4 else "Paired Punches"
        return ordered, flag

    clusters = cluster_punches_900s(ordered)
    if len(clusters) == 1:
        return [ordered[0], ordered[-1]], "Excess Punches"

    pre_indices = [i for i, cl in enumerate(clusters) if cl[0] <= start]
    in_idx = max(pre_indices) if pre_indices else 0

    def _within_out_cap(cl: list[datetime.datetime]) -> bool:
        return allow_late or ((cl[-1] - end).total_seconds() <= OUT_CAP_MINUTES_LATE_FALSE * 60)

    post_eligible = [i for i, cl in enumerate(clusters) if i > in_idx and cl[-1] >= end and _within_out_cap(cl)]
    cap_eligible = [i for i, cl in enumerate(clusters) if i > in_idx and _within_out_cap(cl)]
    if post_eligible:
        out_idx = min(post_eligible)
    elif cap_eligible:
        out_idx = max(cap_eligible)
    else:
        out_idx = len(clusters) - 1 if len(clusters) - 1 > in_idx else in_idx

    in_punch = clusters[in_idx][0] if allow_early else _closest_to(clusters[in_idx], start, prefer_later_tie=True)
    out_punch = clusters[out_idx][-1] if allow_late else _closest_to(clusters[out_idx], end, prefer_later_tie=False)

    if expected_punches == 4:
        mid_clusters = clusters[in_idx + 1 : out_idx]
        if len(mid_clusters) == 2:
            return [in_punch, mid_clusters[0][0], mid_clusters[1][-1], out_punch], "4 Punches"
        return [in_punch, out_punch], "Excess Punches"

    return [in_punch, out_punch], "Excess Punches"


def _overlap_seconds(a_start: datetime.datetime, a_end: datetime.datetime, b_start: datetime.datetime, b_end: datetime.datetime) -> int:
    lo = max(a_start, b_start)
    hi = min(a_end, b_end)
    return max(0, int((hi - lo).total_seconds()))


def _day_seconds(attendance_date: datetime.date, p_start: datetime.datetime, p_end: datetime.datetime) -> int:
    base = datetime.datetime(attendance_date.year, attendance_date.month, attendance_date.day, tzinfo=VN_TZ)
    d1_start = base + datetime.timedelta(hours=6)
    d1_end = base + datetime.timedelta(hours=22)
    d2_start = base + datetime.timedelta(hours=30)
    d2_end = base + datetime.timedelta(hours=46)
    return _overlap_seconds(p_start, p_end, d1_start, d1_end) + _overlap_seconds(p_start, p_end, d2_start, d2_end)


@dataclass(frozen=True)
class ShiftInput:
    shift_code: str
    shift_start: datetime.datetime
    shift_end: datetime.datetime
    expected_punches: int = 2
    allow_early: bool = False
    allow_late: bool = False


@dataclass(frozen=True)
class PayrollDayResult:
    total_working_min: int
    day_min: int
    night_min: int
    ot_min: int
    man_day: Decimal
    punch_status_flag: str
    selected_punches: tuple[datetime.datetime, ...]


def calculate_shift_day(
    *,
    employee_code: str,
    attendance_date: datetime.date,
    shifts: list[ShiftInput],
    raw_punches: list[datetime.datetime],
    fixed_10h_employees: frozenset[str] = DEFAULT_FIXED_10H_EMPLOYEES,
) -> PayrollDayResult:
    """Compute adjusted daily payroll minutes matching live T-SQL 8caf0ac."""
    punches = sorted(_to_vn(p) for p in raw_punches)
    if not punches:
        return PayrollDayResult(0, 0, 0, 0, Decimal("0.00"), "No Punch", ())

    if employee_code in fixed_10h_employees:
        return PayrollDayResult(TX_FLOOR_MINUTES, 480, 0, 120, Decimal("1.00"), "Paired Punches", tuple(punches))

    has_tx = any("TX" in s.shift_code.upper() for s in shifts)
    ordered_shifts = sorted(shifts, key=lambda s: (_to_vn(s.shift_start), _to_vn(s.shift_end)))

    # 2-shift pair handling (BR-01 touching deduction or BR-01.3 lunch bridge)
    if len(ordered_shifts) == 2:
        s1, s2 = ordered_shifts
        s1_start, s1_end = _to_vn(s1.shift_start), _to_vn(s1.shift_end)
        s2_start, s2_end = _to_vn(s2.shift_start), _to_vn(s2.shift_end)
        gap_min = int((s2_start - s1_end).total_seconds() // 60)

        if gap_min == 0 and len(punches) >= 2:
            c1 = punches[0] if s1.allow_early or punches[0] >= s1_start else s1_start
            c2 = punches[-1] if s2.allow_late or punches[-1] <= s2_end else s2_end
            total_sec = max(0, int((c2 - c1).total_seconds()))
            day_sec = _day_seconds(attendance_date, c1, c2)
            raw_total = round_half_up_minutes(total_sec)
            raw_day = min(raw_total, round_half_up_minutes(day_sec))
            night = max(0, raw_total - raw_day)
            if not has_tx and raw_total >= 60:
                raw_total -= 60
                raw_day = max(0, raw_day - 60)
            ot = max(0, raw_total - OT_THRESHOLD_MINUTES)
            day_final = max(0, raw_day - ot)
            flag = "4 Punches" if len(punches) >= 4 else "Paired Punches"
            return PayrollDayResult(raw_total, day_final, night, ot, round_man_day(raw_total), flag, (c1, c2))

        if 0 < gap_min <= 120 and len(punches) == 2 and s1.allow_late and s2.allow_early:
            # BR-01.3 lunch bridge: no 1h subtraction
            c1 = punches[0] if s1.allow_early or punches[0] >= s1_start else s1_start
            c2 = punches[-1] if s2.allow_late or punches[-1] <= s2_end else s2_end
            total_sec = max(0, int((c2 - c1).total_seconds()))
            day_sec = _day_seconds(attendance_date, c1, c2)
            total = round_half_up_minutes(total_sec)
            day = min(total, round_half_up_minutes(day_sec))
            night = max(0, total - day)
            ot = max(0, total - OT_THRESHOLD_MINUTES)
            return PayrollDayResult(total, max(0, day - ot), night, ot, round_man_day(total), "Paired Punches", (c1, c2))

    # Single-shift Option C calculation
    s = ordered_shifts[0]
    s_start, s_end = _to_vn(s.shift_start), _to_vn(s.shift_end)
    selected, flag = select_option_c_punches(
        punches=punches,
        shift_start=s_start,
        shift_end=s_end,
        expected_punches=s.expected_punches,
        allow_early=s.allow_early,
        allow_late=s.allow_late,
    )
    if len(selected) not in (2, 4):
        return PayrollDayResult(0, 0, 0, 0, Decimal("0.00"), flag, tuple(selected))

    if len(selected) == 4:
        c1, c2, c3, c4 = selected
        c1a = c1 if s.allow_early or c1 >= s_start else s_start
        c4a = c4 if s.allow_late or c4 <= s_end else s_end
        p1 = max(0, int((c2 - c1a).total_seconds()))
        p2 = max(0, int((c4a - c3).total_seconds()))
        total_sec = p1 + p2
        day_sec = (_day_seconds(attendance_date, c1a, c2) if p1 > 0 else 0) + (
            _day_seconds(attendance_date, c3, c4a) if p2 > 0 else 0
        )
    else:
        c1, c2 = selected
        c1a = c1 if s.allow_early or c1 >= s_start else s_start
        c2a = c2 if s.allow_late or c2 <= s_end else s_end
        total_sec = max(0, int((c2a - c1a).total_seconds()))
        day_sec = _day_seconds(attendance_date, c1a, c2a) if total_sec > 0 else 0

    total_min = round_half_up_minutes(total_sec)
    day_base = min(total_min, round_half_up_minutes(day_sec))
    night_min = max(0, total_min - day_base)

    # %TX% driver rule: >= 4 raw punches unlocks 600m floor; < 4 pays actual
    if has_tx and len(punches) >= 4 and total_min < TX_FLOOR_MINUTES:
        diff = TX_FLOOR_MINUTES - total_min
        total_min = TX_FLOOR_MINUTES
        day_base += diff

    ot_min = max(0, total_min - OT_THRESHOLD_MINUTES)
    day_min = max(0, day_base - ot_min)
    return PayrollDayResult(total_min, day_min, night_min, ot_min, round_man_day(total_min), flag, tuple(selected))
