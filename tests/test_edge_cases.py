"""Edge-case and adversarial input tests: stubs, leap/century years, extreme yields."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from src.conventions import (
    AmortizationStep,
    BondSpec,
    DayCountConvention,
    Frequency,
    StubType,
)
from src.day_count import is_leap_year, year_fraction
from src.elasticity import DemandCurve, clear_bond_issuance
from src.market_data import ZeroCurve
from src.pricing import price_bond_from_ytm, solve_ytm
from src.schedule import generate_schedule


def test_leap_year_and_century_non_leap_rules() -> None:
    assert is_leap_year(2024) is True
    assert is_leap_year(2025) is False
    assert is_leap_year(2000) is True
    assert is_leap_year(2100) is False  # Gregorian 400-year rule

    # Spanning across 2024 leap year and 2025 non-leap year under ACT/ACT ISDA
    dcf = year_fraction(date(2024, 7, 1), date(2025, 7, 1), DayCountConvention.ACT_ACT_ISDA)
    expected = Decimal("184") / Decimal("366") + Decimal("181") / Decimal("365")
    assert dcf == expected

    # US 30/360 Feb 28/29 EOM rule
    assert year_fraction(date(2024, 2, 29), date(2024, 3, 31), DayCountConvention.THIRTY_360_US) == Decimal("30") / Decimal("360")


def test_eom_preservation_february() -> None:
    spec = BondSpec(
        bond_id="EOM-FEB",
        issue_date=date(2023, 8, 31),
        maturity_date=date(2025, 8, 31),
        coupon_rate=Decimal("0.06"),
        frequency=Frequency.SEMI_ANNUAL,
        end_of_month=True,
    )
    sched = generate_schedule(spec)
    ends = [p.accrual_end for p in sched]
    assert ends == [
        date(2024, 2, 29),
        date(2024, 8, 31),
        date(2025, 2, 28),
        date(2025, 8, 31),
    ]


def test_stub_schedules_short_and_long() -> None:
    short_first = BondSpec(
        bond_id="STUB-SF",
        issue_date=date(2026, 2, 1),
        maturity_date=date(2027, 6, 15),
        coupon_rate=Decimal("0.07"),
        frequency=Frequency.SEMI_ANNUAL,
        stub_type=StubType.SHORT_FIRST,
    )
    sf_sched = generate_schedule(short_first)
    assert sf_sched[0].accrual_start == date(2026, 2, 1)
    assert sf_sched[0].accrual_end == date(2026, 6, 15)
    assert len(sf_sched) == 3

    long_first = BondSpec(
        bond_id="STUB-LF",
        issue_date=date(2026, 2, 1),
        maturity_date=date(2027, 6, 15),
        coupon_rate=Decimal("0.07"),
        frequency=Frequency.SEMI_ANNUAL,
        stub_type=StubType.LONG_FIRST,
    )
    lf_sched = generate_schedule(long_first)
    assert lf_sched[0].accrual_start == date(2026, 2, 1)
    assert lf_sched[0].accrual_end == date(2026, 12, 15)
    assert len(lf_sched) == 2

    explicit = BondSpec(
        bond_id="STUB-EXP",
        issue_date=date(2026, 1, 10),
        maturity_date=date(2027, 8, 20),
        coupon_rate=Decimal("0.07"),
        frequency=Frequency.SEMI_ANNUAL,
        first_coupon_date=date(2026, 6, 30),
        penultimate_coupon_date=date(2027, 6, 30),
    )
    ex_sched = generate_schedule(explicit)
    assert ex_sched[0].accrual_end == date(2026, 6, 30)
    assert ex_sched[-1].accrual_start == date(2027, 6, 30)
    assert ex_sched[-1].accrual_end == date(2027, 8, 20)


@pytest.mark.parametrize("target_ytm", [-0.12, -0.02, 0.0, 0.0001, 0.85, 1.75])
def test_extreme_and_negative_yield_convergence(target_ytm: float) -> None:
    spec = BondSpec(
        bond_id="EXTREME-Y",
        issue_date=date(2025, 1, 15),
        maturity_date=date(2030, 1, 15),
        coupon_rate=Decimal("0.065"),
        frequency=Frequency.SEMI_ANNUAL,
        day_count=DayCountConvention.ACT_ACT_ICMA,
    )
    settle = date(2026, 3, 10)
    clean, dirty, _ = price_bond_from_ytm(spec, target_ytm, settle)
    if target_ytm == 0.0:
        sched = generate_schedule(spec)
        total_future_cf = sum(float(p.total_cash_flow) for p in sched if p.payment_date > settle)
        assert dirty == pytest.approx(total_future_cf, abs=1e-10)
    recovered = solve_ytm(spec, clean, settle, is_clean=True)
    assert recovered == pytest.approx(target_ytm, abs=1e-9)


def test_single_day_to_maturity_and_zero_coupon() -> None:
    spec = BondSpec(
        bond_id="ZCB-1D",
        issue_date=date(2021, 6, 15),
        maturity_date=date(2026, 6, 15),
        coupon_rate=Decimal("0"),
        notional=Decimal("1000"),
        frequency=Frequency.ZERO,
        day_count=DayCountConvention.ACT_365F,
    )
    clean, dirty, accr = price_bond_from_ytm(spec, 0.07, date(2026, 6, 14))
    assert accr == 0.0
    assert clean == dirty
    assert 999.0 < clean < 1000.0
    assert solve_ytm(spec, clean, date(2026, 6, 14)) == pytest.approx(0.07, abs=1e-8)


def test_elasticity_reservation_cliff_and_undersubscription() -> None:
    spec = BondSpec(
        bond_id="CLIFF",
        issue_date=date(2026, 1, 1),
        maturity_date=date(2030, 1, 1),
        coupon_rate=Decimal("0.07"),
    )
    # Max demand even at floor price 200 is less than supply 50000 -> clears at floor
    demand = DemandCurve.isoelastic(base_quantity=1000.0, reference_price=1000.0, elasticity=1.5, max_price=1050.0)
    assert demand.quantity_at(1050.01) == 0.0
    p_under = clear_bond_issuance(spec, date(2026, 6, 15), 50000.0, demand, min_clean_price=200.0)
    assert p_under == pytest.approx(200.0, abs=1e-9)

    # Multi-tier cliff: clearing right at a cohort max_price must not overshoot into partial fill
    from src.elasticity import DemandTier
    cliff_book = DemandCurve(
        tiers=(
            DemandTier("Anchor", 25000.0, 1000.0, 0.85, max_price=1120.0),
            DemandTier("MF", 22000.0, 1000.0, 2.40, max_price=1065.0),
            DemandTier("Retail", 15000.0, 1000.0, 3.80, max_price=1035.0),
        )
    )
    p_cliff = clear_bond_issuance(spec, date(2026, 6, 15), 50000.0, cliff_book)
    assert cliff_book.quantity_at(p_cliff) >= 50000.0 - 1e-6


def test_invalid_inputs_rejected() -> None:
    with pytest.raises(ValueError):
        BondSpec("BAD-1", date(2026, 1, 1), date(2025, 1, 1), Decimal("0.05"))
    with pytest.raises(ValueError):
        BondSpec("BAD-2", date(2025, 1, 1), date(2028, 1, 1), Decimal("0.05"), notional=Decimal("-100"))
    with pytest.raises(ValueError):
        BondSpec("BAD-3", date(2025, 1, 1), date(2028, 1, 1), Decimal("0.05"), frequency=Frequency.ZERO)
    with pytest.raises(ValueError):
        BondSpec(
            "BAD-4",
            date(2025, 1, 1),
            date(2028, 1, 1),
            Decimal("0.05"),
            amortization_schedule=(
                AmortizationStep(date(2026, 1, 1), Decimal("0.6")),
                AmortizationStep(date(2027, 1, 1), Decimal("0.5")),
            ),
        )
    with pytest.raises(ValueError):
        ZeroCurve(date(2026, 1, 1), (1.0, 1.0), (0.05, 0.06))
    with pytest.raises(ValueError):
        ZeroCurve(date(2026, 1, 1), (1.0, 2.0), (0.05, float("nan")))
