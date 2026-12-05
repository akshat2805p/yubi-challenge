"""Deterministic cash-flow schedule and accrued interest generator."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Optional

from src.conventions import (
    DEFAULT_CALENDAR,
    BondSpec,
    Frequency,
    HolidayCalendar,
    StubType,
)
from src.day_count import _add_months_unadjusted, year_fraction


@dataclass(frozen=True)
class CashFlowPeriod:
    """Single deterministic accrual and payment period in a bond schedule."""

    period_index: int
    accrual_start: date
    accrual_end: date
    payment_date: date
    ref_start: date
    ref_end: date
    day_count_fraction: Decimal
    coupon_rate: Decimal
    beginning_notional: Decimal
    coupon_amount: Decimal
    principal_amount: Decimal
    total_cash_flow: Decimal


def _build_unadjusted_dates(spec: BondSpec) -> list[tuple[date, date, date, date]]:
    """Return list of (accrual_start, accrual_end, ref_start, ref_end) tuples."""
    if spec.frequency == Frequency.ZERO:
        return [(spec.issue_date, spec.maturity_date, spec.issue_date, spec.maturity_date)]

    step = spec.frequency.months_per_period
    issue = spec.issue_date
    maturity = spec.maturity_date

    # Case 1: Explicit stub dates provided on the term sheet
    if spec.first_coupon_date is not None or spec.penultimate_coupon_date is not None:
        dates: list[date] = [issue]
        anchor_start = spec.first_coupon_date or issue
        anchor_end = spec.penultimate_coupon_date or maturity

        if spec.first_coupon_date is not None and spec.first_coupon_date > issue:
            dates.append(spec.first_coupon_date)

        # Build regular grid between anchor_start and anchor_end backwards from anchor_end
        interior: list[date] = []
        k = 1
        while True:
            cand = _add_months_unadjusted(anchor_end, -k * step, eom=spec.end_of_month)
            if cand <= anchor_start:
                break
            interior.append(cand)
            k += 1
        interior.reverse()
        dates.extend(interior)

        if anchor_end > dates[-1]:
            dates.append(anchor_end)
        if maturity > dates[-1]:
            dates.append(maturity)

        periods = []
        for idx in range(len(dates) - 1):
            a_start, a_end = dates[idx], dates[idx + 1]
            # First period uses backward notional ref; last period uses forward notional ref
            if idx == 0 and spec.first_coupon_date is not None:
                r_end = a_end
                r_start = _add_months_unadjusted(r_end, -step, eom=spec.end_of_month)
            elif idx == len(dates) - 2 and spec.penultimate_coupon_date is not None:
                r_start = a_start
                r_end = _add_months_unadjusted(r_start, step, eom=spec.end_of_month)
            else:
                r_start, r_end = a_start, a_end
            periods.append((a_start, a_end, r_start, r_end))
        return periods

    # Case 2: Forward generation for explicit SHORT_LAST / LONG_LAST
    if spec.stub_type in (StubType.SHORT_LAST, StubType.LONG_LAST):
        grid = [issue]
        k = 1
        while True:
            nxt = _add_months_unadjusted(issue, k * step, eom=spec.end_of_month)
            if nxt >= maturity:
                break
            grid.append(nxt)
            k += 1
        if spec.stub_type == StubType.LONG_LAST and len(grid) >= 2:
            grid.pop()
        grid.append(maturity)
        periods = []
        for idx in range(len(grid) - 1):
            a_start, a_end = grid[idx], grid[idx + 1]
            if idx == len(grid) - 2:
                r_start = a_start
                r_end = _add_months_unadjusted(r_start, step, eom=spec.end_of_month)
            else:
                r_start, r_end = a_start, a_end
            periods.append((a_start, a_end, r_start, r_end))
        return periods

    # Case 3: Standard backward generation from maturity (handles NONE, SHORT_FIRST, LONG_FIRST)
    rev_dates = [maturity]
    k = 1
    while True:
        prev = _add_months_unadjusted(maturity, -k * step, eom=spec.end_of_month)
        if prev <= issue:
            break
        rev_dates.append(prev)
        k += 1

    if spec.stub_type == StubType.LONG_FIRST and len(rev_dates) >= 2:
        rev_dates.pop()  # merge the short front stub into a long first period

    rev_dates.append(issue)
    dates = list(reversed(rev_dates))

    periods = []
    for idx in range(len(dates) - 1):
        a_start, a_end = dates[idx], dates[idx + 1]
        if idx == 0:
            r_end = a_end
            r_start = _add_months_unadjusted(r_end, -step, eom=spec.end_of_month)
        else:
            r_start, r_end = a_start, a_end
        periods.append((a_start, a_end, r_start, r_end))
    return periods


def _effective_coupon_rate(
    spec: BondSpec,
    accrual_start: date,
    reference_rates: Optional[dict[str, float]],
) -> Decimal:
    """Resolve coupon rate for a period considering step-ups and floating caps/floors."""
    if spec.frequency == Frequency.ZERO:
        return Decimal("0")

    if spec.is_floating:
        ref_val = Decimal("0")
        if reference_rates and spec.reference_index in reference_rates:
            ref_val = Decimal(str(reference_rates[spec.reference_index]))
        else:
            ref_val = spec.coupon_rate
        rate = ref_val + spec.floating_spread_bps * Decimal("1e-4")
        if spec.rate_floor is not None:
            rate = max(rate, spec.rate_floor)
        if spec.rate_cap is not None:
            rate = min(rate, spec.rate_cap)
        return max(rate, Decimal("0"))

    rate = spec.coupon_rate
    for step_item in spec.step_schedule:
        if accrual_start >= step_item.effective_date:
            rate = step_item.rate
    return rate


def generate_schedule(
    spec: BondSpec,
    calendar: HolidayCalendar = DEFAULT_CALENDAR,
    reference_rates: Optional[dict[str, float]] = None,
) -> tuple[CashFlowPeriod, ...]:
    """Generate the full deterministic cash-flow schedule from issue to maturity."""
    raw_periods = _build_unadjusted_dates(spec)

    # Map amortization schedule onto periods so principal repayments sum exactly to notional
    amort_remaining = list(spec.amortization_schedule)
    amort_cursor = 0
    remaining_notional = spec.notional
    principal_paid_total = Decimal("0")

    result: list[CashFlowPeriod] = []
    total_periods = len(raw_periods)

    for idx, (a_start, a_end, r_start, r_end) in enumerate(raw_periods):
        pay_date = calendar.adjust(a_end, spec.bdc)
        dcf = year_fraction(
            a_start,
            a_end,
            spec.day_count,
            frequency=spec.frequency,
            ref_start=r_start,
            ref_end=r_end,
        )
        rate = _effective_coupon_rate(spec, a_start, reference_rates)
        coupon_amt = remaining_notional * rate * dcf

        if idx == total_periods - 1:
            principal_amt = spec.notional - principal_paid_total
        else:
            frac = Decimal("0")
            while amort_cursor < len(amort_remaining):
                step_a = amort_remaining[amort_cursor]
                if step_a.payment_date <= a_end:
                    frac += step_a.principal_fraction
                    amort_cursor += 1
                else:
                    break
            principal_amt = min(remaining_notional, spec.notional * frac)

        principal_paid_total += principal_amt
        total_cf = coupon_amt + principal_amt

        result.append(
            CashFlowPeriod(
                period_index=idx + 1,
                accrual_start=a_start,
                accrual_end=a_end,
                payment_date=pay_date,
                ref_start=r_start,
                ref_end=r_end,
                day_count_fraction=dcf,
                coupon_rate=rate,
                beginning_notional=remaining_notional,
                coupon_amount=coupon_amt,
                principal_amount=principal_amt,
                total_cash_flow=total_cf,
            )
        )
        remaining_notional = max(Decimal("0"), remaining_notional - principal_amt)

    return tuple(result)


def accrued_interest(
    spec: BondSpec,
    schedule: tuple[CashFlowPeriod, ...],
    settlement_date: date,
) -> Decimal:
    """Compute exact Decimal accrued interest as of settlement_date."""
    if spec.frequency == Frequency.ZERO:
        return Decimal("0")
    if settlement_date <= spec.issue_date or settlement_date >= spec.maturity_date:
        return Decimal("0")

    for period in schedule:
        if period.accrual_start <= settlement_date < period.accrual_end:
            if settlement_date == period.accrual_start:
                return Decimal("0")
            accrued_dcf = year_fraction(
                period.accrual_start,
                settlement_date,
                spec.day_count,
                frequency=spec.frequency,
                ref_start=period.ref_start,
                ref_end=period.ref_end,
            )
            return period.beginning_notional * period.coupon_rate * accrued_dcf

    return Decimal("0")
