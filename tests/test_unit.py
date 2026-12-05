"""Unit tests for day-count conventions, calendars, schedules, pricing, and elasticity."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from src.conventions import (
    AmortizationStep,
    BondSpec,
    BusinessDayConvention,
    DayCountConvention,
    Frequency,
    HolidayCalendar,
    StepCoupon,
)
from src.day_count import year_fraction
from src.elasticity import DemandCurve, DemandTier, analyze_demand_elasticity, clear_bond_issuance
from src.market_data import MarketSnapshot, ZeroCurve
from src.pricing import (
    price_bond_from_curve,
    price_bond_from_ytm,
    solve_ytm,
    solve_z_spread_bps,
    value_bond,
)
from src.schedule import accrued_interest, generate_schedule


def test_day_count_conventions_exact() -> None:
    d1, d2 = date(2024, 1, 15), date(2024, 7, 15)  # 2024 is leap year; 182 days
    assert year_fraction(d1, d2, DayCountConvention.ACT_360) == Decimal("182") / Decimal("360")
    assert year_fraction(d1, d2, DayCountConvention.ACT_365F) == Decimal("182") / Decimal("365")
    assert year_fraction(d1, d2, DayCountConvention.ACT_ACT_ISDA) == Decimal("182") / Decimal("366")
    assert year_fraction(
        d1, d2, DayCountConvention.ACT_ACT_ICMA, frequency=Frequency.SEMI_ANNUAL, ref_start=d1, ref_end=d2
    ) == Decimal("0.5")
    assert year_fraction(d1, d2, DayCountConvention.THIRTY_360_US) == Decimal("0.5")
    assert year_fraction(date(2025, 1, 31), date(2025, 3, 31), DayCountConvention.THIRTY_E_360) == Decimal("60") / Decimal("360")


def test_business_day_roll_and_settlement() -> None:
    cal = HolidayCalendar([date(2026, 8, 17)])  # Monday holiday
    sat = date(2026, 8, 15)
    assert cal.adjust(sat, BusinessDayConvention.FOLLOWING) == date(2026, 8, 18)
    assert cal.adjust(sat, BusinessDayConvention.PRECEDING) == date(2026, 8, 14)

    # Month-end Saturday -> FOLLOWING enters next month, MODIFIED_FOLLOWING rolls back
    aug_30_2025 = date(2025, 8, 30)  # Saturday
    assert cal.adjust(aug_30_2025, BusinessDayConvention.FOLLOWING) == date(2025, 9, 1)
    assert cal.adjust(aug_30_2025, BusinessDayConvention.MODIFIED_FOLLOWING) == date(2025, 8, 29)
    assert cal.add_business_days(date(2026, 8, 14), 1) == date(2026, 8, 18)


def test_par_bond_theorem_on_coupon_date() -> None:
    spec = BondSpec(
        bond_id="PAR-TEST",
        issue_date=date(2025, 6, 15),
        maturity_date=date(2030, 6, 15),
        coupon_rate=Decimal("0.08"),
        notional=Decimal("1000"),
        frequency=Frequency.SEMI_ANNUAL,
        day_count=DayCountConvention.ACT_ACT_ICMA,
    )
    clean, dirty, accr = price_bond_from_ytm(spec, 0.08, date(2026, 6, 15))
    assert accr == pytest.approx(0.0, abs=1e-12)
    assert clean == pytest.approx(1000.0, abs=1e-9)
    assert dirty == pytest.approx(1000.0, abs=1e-9)


def test_mid_period_accrued_interest() -> None:
    spec = BondSpec(
        bond_id="ACCR-TEST",
        issue_date=date(2026, 1, 1),
        maturity_date=date(2028, 1, 1),
        coupon_rate=Decimal("0.06"),
        notional=Decimal("1000"),
        frequency=Frequency.SEMI_ANNUAL,
        day_count=DayCountConvention.THIRTY_360_US,
    )
    sched = generate_schedule(spec)
    # 3 months into first 6-month coupon period -> half of 30 = 15
    accr = accrued_interest(spec, sched, date(2026, 4, 1))
    assert accr == Decimal("15.00000000000000000000000000") or float(accr) == pytest.approx(15.0, abs=1e-12)


def test_step_up_and_amortizing_and_frn_schedules() -> None:
    step_spec = BondSpec(
        bond_id="STEP-1",
        issue_date=date(2025, 1, 15),
        maturity_date=date(2028, 1, 15),
        coupon_rate=Decimal("0.06"),
        frequency=Frequency.ANNUAL,
        day_count=DayCountConvention.THIRTY_360_US,
        step_schedule=(
            StepCoupon(date(2025, 1, 15), Decimal("0.06")),
            StepCoupon(date(2027, 1, 15), Decimal("0.08")),
        ),
    )
    s_sched = generate_schedule(step_spec)
    assert [p.coupon_rate for p in s_sched] == [Decimal("0.06"), Decimal("0.06"), Decimal("0.08")]

    amort_spec = BondSpec(
        bond_id="AMORT-1",
        issue_date=date(2025, 1, 15),
        maturity_date=date(2028, 1, 15),
        coupon_rate=Decimal("0.10"),
        notional=Decimal("1000"),
        frequency=Frequency.ANNUAL,
        day_count=DayCountConvention.THIRTY_360_US,
        amortization_schedule=(
            AmortizationStep(date(2026, 1, 15), Decimal("0.25")),
            AmortizationStep(date(2027, 1, 15), Decimal("0.25")),
        ),
    )
    a_sched = generate_schedule(amort_spec)
    assert [p.beginning_notional for p in a_sched] == [Decimal("1000"), Decimal("750"), Decimal("500")]
    assert [p.principal_amount for p in a_sched] == [Decimal("250"), Decimal("250"), Decimal("500")]

    frn_spec = BondSpec(
        bond_id="FRN-1",
        issue_date=date(2026, 1, 15),
        maturity_date=date(2027, 1, 15),
        coupon_rate=Decimal("0.05"),
        frequency=Frequency.QUARTERLY,
        day_count=DayCountConvention.ACT_360,
        is_floating=True,
        reference_index="SOFR",
        floating_spread_bps=Decimal("200"),
        rate_floor=Decimal("0.06"),
        rate_cap=Decimal("0.08"),
    )
    f_sched_capped = generate_schedule(frn_spec, reference_rates={"SOFR": 0.075})  # 9.5% -> capped 8%
    assert all(p.coupon_rate == Decimal("0.08") for p in f_sched_capped)
    f_sched_floored = generate_schedule(frn_spec, reference_rates={"SOFR": 0.01})  # 3% -> floored 6%
    assert all(p.coupon_rate == Decimal("0.06") for p in f_sched_floored)


def test_curve_z_spread_round_trip() -> None:
    val_date = date(2026, 6, 15)
    curve = ZeroCurve(
        valuation_date=val_date,
        tenors_years=(0.5, 1.0, 2.0, 5.0, 10.0),
        zero_rates=(0.06, 0.062, 0.065, 0.069, 0.072),
    )
    market = MarketSnapshot(val_date, curve)
    spec = BondSpec(
        bond_id="Z-ROUND",
        issue_date=date(2025, 6, 15),
        maturity_date=date(2031, 6, 15),
        coupon_rate=Decimal("0.075"),
        frequency=Frequency.SEMI_ANNUAL,
    )
    _, dirty, _ = price_bond_from_curve(spec, curve, val_date, z_spread_bps=125.0)
    solved_z = solve_z_spread_bps(spec, curve, dirty, val_date)
    assert solved_z == pytest.approx(125.0, abs=1e-6)

    full = value_bond(spec, market, z_spread_bps=125.0, verify_decimal_parity=True)
    assert full.effective_duration is not None and full.effective_duration > 0.0
    assert full.decimal_dirty_parity_diff is not None and full.decimal_dirty_parity_diff < 1e-10


def test_demand_elasticity_and_clearing() -> None:
    demand = DemandCurve.isoelastic(base_quantity=10000.0, reference_price=1000.0, elasticity=2.0)
    assert demand.point_elasticity(1000.0) == pytest.approx(-2.0, abs=1e-12)
    assert demand.quantity_at(1000.0) == pytest.approx(10000.0, abs=1e-12)

    spec = BondSpec(
        bond_id="ISSUE-1",
        issue_date=date(2026, 6, 15),
        maturity_date=date(2031, 6, 15),
        coupon_rate=Decimal("0.075"),
    )
    # Supply 10000 at ref 1000 -> clears right at 1000.0; supply 8100 -> Q(P)=10000*(1000/P)^2=8100 -> P=1111.111...
    p_clear = clear_bond_issuance(spec, date(2026, 6, 15), 8100.0, demand)
    assert p_clear == pytest.approx(1000.0 / 0.9, rel=1e-7)

    book = DemandCurve(
        tiers=(
            DemandTier("Anchor", 6000.0, 1000.0, 0.8, max_price=1150.0),
            DemandTier("Retail", 4000.0, 1000.0, 3.0, max_price=1050.0),
        )
    )
    analysis = analyze_demand_elasticity(spec, date(2026, 6, 15), 8000.0, book)
    assert analysis.clearing_clean_price > 1000.0
    assert len(analysis.shock_grid) == 9
    assert solve_ytm(spec, analysis.clearing_clean_price, date(2026, 6, 15)) == pytest.approx(
        analysis.clearing_ytm, abs=1e-10
    )
