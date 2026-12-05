"""Term-sheet conventions, business-day calendars, and bond specification types."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from enum import Enum, IntEnum
from typing import Iterable, Optional


class DayCountConvention(str, Enum):
    """Supported institutional fixed-income day-count conventions."""

    ACT_360 = "ACT/360"
    ACT_365F = "ACT/365F"
    ACT_ACT_ISDA = "ACT/ACT_ISDA"
    ACT_ACT_ICMA = "ACT/ACT_ICMA"
    THIRTY_360_US = "30/360_US"
    THIRTY_E_360 = "30E/360"


class BusinessDayConvention(str, Enum):
    """Date adjustment rules when a scheduled date falls on a holiday/weekend."""

    UNADJUSTED = "UNADJUSTED"
    FOLLOWING = "FOLLOWING"
    MODIFIED_FOLLOWING = "MODIFIED_FOLLOWING"
    PRECEDING = "PRECEDING"


class Frequency(IntEnum):
    """Coupon payment frequency per year."""

    ZERO = 0
    ANNUAL = 1
    SEMI_ANNUAL = 2
    QUARTERLY = 4
    MONTHLY = 12

    @property
    def months_per_period(self) -> int:
        if self == Frequency.ZERO:
            return 0
        return 12 // int(self)


class StubType(str, Enum):
    """Irregular coupon period placement rules."""

    NONE = "NONE"
    SHORT_FIRST = "SHORT_FIRST"
    LONG_FIRST = "LONG_FIRST"
    SHORT_LAST = "SHORT_LAST"
    LONG_LAST = "LONG_LAST"


class HolidayCalendar:
    """Deterministic business-day calendar supporting weekends and explicit holidays."""

    def __init__(self, holidays: Iterable[date] = ()) -> None:
        self._holidays: frozenset[date] = frozenset(holidays)

    @property
    def holidays(self) -> frozenset[date]:
        return self._holidays

    def is_business_day(self, day: date) -> bool:
        return day.weekday() < 5 and day not in self._holidays

    def adjust(self, day: date, bdc: BusinessDayConvention) -> date:
        if bdc == BusinessDayConvention.UNADJUSTED or self.is_business_day(day):
            return day

        if bdc == BusinessDayConvention.FOLLOWING:
            cur = day
            while not self.is_business_day(cur):
                cur += timedelta(days=1)
            return cur

        if bdc == BusinessDayConvention.PRECEDING:
            cur = day
            while not self.is_business_day(cur):
                cur -= timedelta(days=1)
            return cur

        if bdc == BusinessDayConvention.MODIFIED_FOLLOWING:
            cur = day
            while not self.is_business_day(cur):
                cur += timedelta(days=1)
            if cur.month != day.month:
                cur = day
                while not self.is_business_day(cur):
                    cur -= timedelta(days=1)
            return cur

        raise ValueError(f"Unsupported business day convention: {bdc}")

    def add_business_days(self, start: date, n: int) -> date:
        if n == 0:
            return start
        step = 1 if n > 0 else -1
        remaining = abs(n)
        cur = start
        while remaining > 0:
            cur += timedelta(days=step)
            if self.is_business_day(cur):
                remaining -= 1
        return cur


DEFAULT_CALENDAR = HolidayCalendar()


@dataclass(frozen=True)
class StepCoupon:
    """Coupon rate change taking effect on or after effective_date."""

    effective_date: date
    rate: Decimal

    def __post_init__(self) -> None:
        if not isinstance(self.rate, Decimal):
            object.__setattr__(self, "rate", Decimal(str(self.rate)))
        if self.rate < Decimal("0"):
            raise ValueError(f"Step coupon rate cannot be negative: {self.rate}")


@dataclass(frozen=True)
class AmortizationStep:
    """Scheduled principal repayment expressed as fraction of original notional."""

    payment_date: date
    principal_fraction: Decimal

    def __post_init__(self) -> None:
        if not isinstance(self.principal_fraction, Decimal):
            object.__setattr__(
                self, "principal_fraction", Decimal(str(self.principal_fraction))
            )
        if self.principal_fraction < Decimal("0") or self.principal_fraction > Decimal("1"):
            raise ValueError(
                f"Amortization fraction must lie in [0, 1], got {self.principal_fraction}"
            )


@dataclass(frozen=True)
class CallPutStep:
    """Embedded call or put exercise date and clean strike price (in currency units)."""

    exercise_date: date
    clean_strike: Decimal

    def __post_init__(self) -> None:
        if not isinstance(self.clean_strike, Decimal):
            object.__setattr__(self, "clean_strike", Decimal(str(self.clean_strike)))
        if self.clean_strike <= Decimal("0"):
            raise ValueError(f"clean_strike must be positive, got {self.clean_strike}")


@dataclass(frozen=True)
class BondSpec:
    """Immutable fixed-income instrument term-sheet specification."""

    bond_id: str
    issue_date: date
    maturity_date: date
    coupon_rate: Decimal
    notional: Decimal = Decimal("1000")
    frequency: Frequency = Frequency.SEMI_ANNUAL
    day_count: DayCountConvention = DayCountConvention.ACT_ACT_ICMA
    bdc: BusinessDayConvention = BusinessDayConvention.MODIFIED_FOLLOWING
    settlement_days: int = 2
    end_of_month: bool = True
    stub_type: StubType = StubType.NONE
    first_coupon_date: Optional[date] = None
    penultimate_coupon_date: Optional[date] = None
    step_schedule: tuple[StepCoupon, ...] = field(default_factory=tuple)
    amortization_schedule: tuple[AmortizationStep, ...] = field(default_factory=tuple)
    is_floating: bool = False
    reference_index: str = "SOFR"
    floating_spread_bps: Decimal = Decimal("0")
    rate_floor: Optional[Decimal] = None
    rate_cap: Optional[Decimal] = None
    call_schedule: tuple[CallPutStep, ...] = field(default_factory=tuple)
    put_schedule: tuple[CallPutStep, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if not isinstance(self.coupon_rate, Decimal):
            object.__setattr__(self, "coupon_rate", Decimal(str(self.coupon_rate)))
        if not isinstance(self.notional, Decimal):
            object.__setattr__(self, "notional", Decimal(str(self.notional)))
        if not isinstance(self.floating_spread_bps, Decimal):
            object.__setattr__(
                self, "floating_spread_bps", Decimal(str(self.floating_spread_bps))
            )
        if self.rate_floor is not None and not isinstance(self.rate_floor, Decimal):
            object.__setattr__(self, "rate_floor", Decimal(str(self.rate_floor)))
        if self.rate_cap is not None and not isinstance(self.rate_cap, Decimal):
            object.__setattr__(self, "rate_cap", Decimal(str(self.rate_cap)))

        if not self.bond_id.strip():
            raise ValueError("bond_id must be non-empty")
        if self.maturity_date <= self.issue_date:
            raise ValueError(
                f"maturity_date ({self.maturity_date}) must be after issue_date ({self.issue_date})"
            )
        if self.notional <= Decimal("0"):
            raise ValueError(f"notional must be positive, got {self.notional}")
        if self.coupon_rate < Decimal("0"):
            raise ValueError(f"coupon_rate cannot be negative, got {self.coupon_rate}")
        if self.settlement_days < 0:
            raise ValueError(f"settlement_days cannot be negative, got {self.settlement_days}")
        if self.frequency == Frequency.ZERO and self.coupon_rate != Decimal("0"):
            raise ValueError("Zero-coupon bond (frequency=0) must have coupon_rate=0")
        if self.first_coupon_date is not None:
            if not (self.issue_date < self.first_coupon_date <= self.maturity_date):
                raise ValueError("first_coupon_date must lie in (issue_date, maturity_date]")
        if self.penultimate_coupon_date is not None:
            if not (self.issue_date <= self.penultimate_coupon_date < self.maturity_date):
                raise ValueError(
                    "penultimate_coupon_date must lie in [issue_date, maturity_date)"
                )
        if (
            self.first_coupon_date is not None
            and self.penultimate_coupon_date is not None
            and self.first_coupon_date > self.penultimate_coupon_date
        ):
            raise ValueError("first_coupon_date cannot exceed penultimate_coupon_date")
        if self.rate_floor is not None and self.rate_cap is not None:
            if self.rate_floor > self.rate_cap:
                raise ValueError("rate_floor cannot exceed rate_cap")

        if self.step_schedule:
            sorted_steps = tuple(sorted(self.step_schedule, key=lambda s: s.effective_date))
            object.__setattr__(self, "step_schedule", sorted_steps)

        if self.amortization_schedule:
            sorted_amort = tuple(
                sorted(self.amortization_schedule, key=lambda a: a.payment_date)
            )
            total_frac = sum(a.principal_fraction for a in sorted_amort)
            if total_frac > Decimal("1") + Decimal("1e-12"):
                raise ValueError(
                    f"Amortization fractions sum to {total_frac}, exceeding 1.0"
                )
            for a in sorted_amort:
                if not (self.issue_date < a.payment_date <= self.maturity_date):
                    raise ValueError(
                        f"Amortization date {a.payment_date} outside (issue_date, maturity_date]"
                    )
            object.__setattr__(self, "amortization_schedule", sorted_amort)

        if self.call_schedule:
            sorted_calls = tuple(sorted(self.call_schedule, key=lambda c: c.exercise_date))
            for c in sorted_calls:
                if not (self.issue_date < c.exercise_date <= self.maturity_date):
                    raise ValueError(f"Call date {c.exercise_date} outside (issue_date, maturity_date]")
            object.__setattr__(self, "call_schedule", sorted_calls)

        if self.put_schedule:
            sorted_puts = tuple(sorted(self.put_schedule, key=lambda p: p.exercise_date))
            for p in sorted_puts:
                if not (self.issue_date < p.exercise_date <= self.maturity_date):
                    raise ValueError(f"Put date {p.exercise_date} outside (issue_date, maturity_date]")
            object.__setattr__(self, "put_schedule", sorted_puts)
