"""Deterministic synthetic bond portfolio generator for stress tests and benchmarks."""

from __future__ import annotations

import random
from datetime import date, timedelta
from decimal import Decimal

from src.conventions import (
    AmortizationStep,
    BondSpec,
    BusinessDayConvention,
    DayCountConvention,
    Frequency,
    StepCoupon,
    StubType,
)
from src.market_data import MarketSnapshot, ZeroCurve


def make_default_market(valuation_date: date = date(2026, 6, 15)) -> MarketSnapshot:
    """Create a realistic upward-sloping sovereign/credit zero curve snapshot."""
    curve = ZeroCurve(
        valuation_date=valuation_date,
        tenors_years=(0.25, 0.5, 1.0, 2.0, 3.0, 5.0, 7.0, 10.0, 15.0, 20.0, 30.0),
        zero_rates=(0.0625, 0.0635, 0.0650, 0.0670, 0.0685, 0.0705, 0.0720, 0.0735, 0.0750, 0.0758, 0.0762),
        interpolation="log_linear_df",
    )
    return MarketSnapshot(
        valuation_date=valuation_date,
        discount_curve=curve,
        reference_index_rates={"MIBOR": 0.0655, "SOFR": 0.0440},
    )


def generate_synthetic_bonds(
    count: int,
    *,
    seed: int = 42,
    valuation_date: date = date(2026, 6, 15),
) -> list[BondSpec]:
    """Generate count deterministic, diverse BondSpec instruments."""
    rng = random.Random(seed)
    day_counts = list(DayCountConvention)
    bdcs = list(BusinessDayConvention)
    freqs = [Frequency.ANNUAL, Frequency.SEMI_ANNUAL, Frequency.QUARTERLY, Frequency.MONTHLY]

    bonds: list[BondSpec] = []
    for i in range(count):
        # Issue 0..5 years prior, mature 1..15 years forward
        issue_offset_days = rng.randint(30, 1500)
        tenor_years = rng.choice([2, 3, 5, 7, 10, 12, 15])
        issue_d = valuation_date - timedelta(days=issue_offset_days)
        mat_d = date(issue_d.year + tenor_years, issue_d.month, min(issue_d.day, 28))
        if mat_d <= valuation_date + timedelta(days=60):
            mat_d = valuation_date + timedelta(days=365 * 3)

        mode = i % 10
        freq = Frequency.ZERO if mode == 9 else rng.choice(freqs)
        dc = rng.choice(day_counts)
        if freq == Frequency.ZERO and dc == DayCountConvention.ACT_ACT_ICMA:
            dc = DayCountConvention.ACT_365F

        coupon = Decimal("0") if freq == Frequency.ZERO else Decimal(str(round(rng.uniform(0.045, 0.115), 4)))
        notional = Decimal(str(rng.choice([100, 1000, 10000])))

        step_sched: tuple[StepCoupon, ...] = ()
        amort_sched: tuple[AmortizationStep, ...] = ()
        stub = StubType.NONE

        if mode == 7 and freq != Frequency.ZERO:
            mid_d = date(issue_d.year + max(1, tenor_years // 2), issue_d.month, min(issue_d.day, 28))
            step_sched = (
                StepCoupon(effective_date=issue_d, rate=coupon),
                StepCoupon(effective_date=mid_d, rate=coupon + Decimal("0.0125")),
            )
        elif mode == 8 and tenor_years >= 3:
            a1 = date(issue_d.year + 1, issue_d.month, min(issue_d.day, 28))
            a2 = date(issue_d.year + 2, issue_d.month, min(issue_d.day, 28))
            if a1 < mat_d and a2 < mat_d:
                amort_sched = (
                    AmortizationStep(payment_date=a1, principal_fraction=Decimal("0.25")),
                    AmortizationStep(payment_date=a2, principal_fraction=Decimal("0.25")),
                )
        elif mode == 6:
            stub = StubType.SHORT_FIRST

        bonds.append(
            BondSpec(
                bond_id=f"SYNTH-{i:05d}",
                issue_date=issue_d,
                maturity_date=mat_d,
                coupon_rate=coupon,
                notional=notional,
                frequency=freq,
                day_count=dc,
                bdc=rng.choice(bdcs),
                settlement_days=rng.choice([1, 2]),
                end_of_month=rng.choice([True, False]),
                stub_type=stub,
                step_schedule=step_sched,
                amortization_schedule=amort_sched,
            )
        )
    return bonds
