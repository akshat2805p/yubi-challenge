"""Exact day-count fraction calculations across institutional bond conventions."""

from __future__ import annotations

import calendar
from datetime import date
from decimal import Decimal
from typing import Optional

from src.conventions import DayCountConvention, Frequency


def is_leap_year(year: int) -> bool:
    return calendar.isleap(year)


def _is_last_day_of_february(d: date) -> bool:
    if d.month != 2:
        return False
    return d.day == (29 if is_leap_year(d.year) else 28)


def _add_months_unadjusted(anchor: date, months: int, eom: bool = True) -> date:
    """Shift a date by an exact integer number of months, respecting EOM if set."""
    total_months = (anchor.year * 12 + (anchor.month - 1)) + months
    year, month_zero = divmod(total_months, 12)
    month = month_zero + 1
    last_day = calendar.monthrange(year, month)[1]
    if eom and anchor.day == calendar.monthrange(anchor.year, anchor.month)[1]:
        day = last_day
    else:
        day = min(anchor.day, last_day)
    return date(year, month, day)


def _act_act_isda(d1: date, d2: date) -> Decimal:
    """ISDA Actual/Actual splits accrual across leap and non-leap calendar years."""
    if d1 == d2:
        return Decimal("0")
    if d1.year == d2.year:
        denom = Decimal("366") if is_leap_year(d1.year) else Decimal("365")
        return Decimal((d2 - d1).days) / denom

    y1_end = date(d1.year + 1, 1, 1)
    y2_start = date(d2.year, 1, 1)
    denom1 = Decimal("366") if is_leap_year(d1.year) else Decimal("365")
    denom2 = Decimal("366") if is_leap_year(d2.year) else Decimal("365")

    part1 = Decimal((y1_end - d1).days) / denom1
    full_years = Decimal(d2.year - d1.year - 1)
    part2 = Decimal((d2 - y2_start).days) / denom2
    return part1 + full_years + part2


def _act_act_icma(
    d1: date,
    d2: date,
    frequency: Frequency,
    ref_start: Optional[date],
    ref_end: Optional[date],
) -> Decimal:
    """ICMA Actual/Actual using notional coupon period length and payment frequency."""
    if d1 == d2:
        return Decimal("0")
    freq_int = int(frequency) if int(frequency) > 0 else 1
    months_step = 12 // freq_int

    if ref_start is None or ref_end is None:
        # Derive a regular notional period ending at d2 when no explicit stub reference is given
        ref_end = d2
        ref_start = _add_months_unadjusted(ref_end, -months_step, eom=False)

    if ref_end <= ref_start:
        raise ValueError(
            f"ICMA ref_end ({ref_end}) must be strictly after ref_start ({ref_start})"
        )

    # Regular or sub-period accrual fits inside one notional reference period
    if d1 >= ref_start and d2 <= ref_end:
        denom = Decimal(freq_int) * Decimal((ref_end - ref_start).days)
        return Decimal((d2 - d1).days) / denom

    # Long stub spanning multiple notional periods: walk notional sub-periods from ref_end
    total = Decimal("0")
    cur_end = d2
    # Walk backwards from d2 in notional steps of months_step
    while cur_end > d1:
        notional_start = _add_months_unadjusted(cur_end, -months_step, eom=False)
        seg_start = max(d1, notional_start)
        period_days = Decimal((cur_end - notional_start).days)
        total += Decimal((cur_end - seg_start).days) / (Decimal(freq_int) * period_days)
        cur_end = notional_start
    return total


def _thirty_360_us(d1: date, d2: date) -> Decimal:
    """US 30/360 (Bond Basis / NASD) with standard February EOM adjustments."""
    day1, day2 = d1.day, d2.day
    d1_feb_eom = _is_last_day_of_february(d1)
    d2_feb_eom = _is_last_day_of_february(d2)

    if d1_feb_eom and d2_feb_eom:
        day2 = 30
    if d1_feb_eom:
        day1 = 30
    if day2 == 31 and day1 in (30, 31):
        day2 = 30
    if day1 == 31:
        day1 = 30

    days_360 = (d2.year - d1.year) * 360 + (d2.month - d1.month) * 30 + (day2 - day1)
    return Decimal(days_360) / Decimal("360")


def _thirty_e_360(d1: date, d2: date) -> Decimal:
    """Eurobond 30E/360 clamping any 31st day of month to 30."""
    day1 = 30 if d1.day == 31 else d1.day
    day2 = 30 if d2.day == 31 else d2.day
    days_360 = (d2.year - d1.year) * 360 + (d2.month - d1.month) * 30 + (day2 - day1)
    return Decimal(days_360) / Decimal("360")


def year_fraction(
    start_date: date,
    end_date: date,
    convention: DayCountConvention,
    *,
    frequency: Frequency = Frequency.SEMI_ANNUAL,
    ref_start: Optional[date] = None,
    ref_end: Optional[date] = None,
) -> Decimal:
    """Compute exact year fraction between start_date and end_date as a Decimal."""
    if end_date < start_date:
        raise ValueError(f"end_date ({end_date}) precedes start_date ({start_date})")
    if end_date == start_date:
        return Decimal("0")

    if convention == DayCountConvention.ACT_360:
        return Decimal((end_date - start_date).days) / Decimal("360")
    if convention == DayCountConvention.ACT_365F:
        return Decimal((end_date - start_date).days) / Decimal("365")
    if convention == DayCountConvention.ACT_ACT_ISDA:
        return _act_act_isda(start_date, end_date)
    if convention == DayCountConvention.ACT_ACT_ICMA:
        return _act_act_icma(start_date, end_date, frequency, ref_start, ref_end)
    if convention == DayCountConvention.THIRTY_360_US:
        return _thirty_360_us(start_date, end_date)
    if convention == DayCountConvention.THIRTY_E_360:
        return _thirty_e_360(start_date, end_date)

    raise ValueError(f"Unsupported day-count convention: {convention}")


def year_fraction_float(
    start_date: date,
    end_date: date,
    convention: DayCountConvention,
    *,
    frequency: Frequency = Frequency.SEMI_ANNUAL,
    ref_start: Optional[date] = None,
    ref_end: Optional[date] = None,
) -> float:
    """Convenience float64 wrapper around year_fraction."""
    return float(
        year_fraction(
            start_date,
            end_date,
            convention,
            frequency=frequency,
            ref_start=ref_start,
            ref_end=ref_end,
        )
    )
