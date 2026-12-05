"""System-level mathematical, numerical parity, and determinism invariant tests."""

from __future__ import annotations

import math
from datetime import date
from decimal import Decimal

import numpy as np

from src.batch import price_portfolio_curve_batch, price_portfolio_ytm_batch
from src.conventions import DayCountConvention
from src.data_gen import generate_synthetic_bonds, make_default_market
from src.day_count import year_fraction
from src.elasticity import DemandCurve, DemandTier, analyze_demand_elasticity
from src.pricing import (
    price_bond_from_curve,
    price_bond_from_ytm,
    price_bond_from_ytm_exact_decimal,
    solve_ytm,
    value_bond,
)
from src.schedule import generate_schedule


def test_invariant_day_count_additivity_and_non_negativity() -> None:
    triples = [
        (date(2023, 12, 15), date(2024, 2, 29), date(2024, 6, 15)),
        (date(2024, 1, 1), date(2025, 1, 1), date(2026, 3, 17)),
        (date(2099, 11, 20), date(2100, 3, 5), date(2101, 1, 10)),
    ]
    for conv in (
        DayCountConvention.ACT_360,
        DayCountConvention.ACT_365F,
        DayCountConvention.ACT_ACT_ISDA,
    ):
        for a, b, c in triples:
            ab = year_fraction(a, b, conv)
            bc = year_fraction(b, c, conv)
            ac = year_fraction(a, c, conv)
            assert ab >= Decimal("0") and bc >= Decimal("0")
            assert abs((ab + bc) - ac) <= Decimal("1e-26")


def test_invariant_principal_conservation_and_non_negative_cashflows() -> None:
    bonds = generate_synthetic_bonds(200, seed=101)
    for spec in bonds:
        sched = generate_schedule(spec)
        assert len(sched) >= 1
        total_principal = sum((p.principal_amount for p in sched), Decimal("0"))
        assert total_principal == spec.notional
        for p in sched:
            assert p.coupon_amount >= Decimal("0")
            assert p.principal_amount >= Decimal("0")
            assert p.total_cash_flow == p.coupon_amount + p.principal_amount
            assert p.day_count_fraction > Decimal("0")


def test_invariant_decimal_float_and_batch_parity() -> None:
    market = make_default_market()
    bonds = generate_synthetic_bonds(150, seed=77, valuation_date=market.valuation_date)
    settle = market.valuation_date
    spreads = [(i % 7) * 20.0 for i in range(len(bonds))]

    # 1. Curve scalar vs vectorized NumPy batch parity
    batch_curve = price_portfolio_curve_batch(bonds, market, z_spreads_bps=spreads, settlement_date=settle)
    for idx, (spec, sp) in enumerate(zip(bonds, spreads)):
        s_clean, s_dirty, s_accr = price_bond_from_curve(spec, market.discount_curve, settle, z_spread_bps=sp)
        assert abs(s_dirty - batch_curve.dirty_prices[idx]) <= 1e-9
        assert abs(s_clean - batch_curve.clean_prices[idx]) <= 1e-9
        assert abs(s_accr - batch_curve.accrued_interests[idx]) <= 1e-11
        assert abs((s_clean + s_accr) - s_dirty) <= 1e-11

    # 2. YTM Decimal vs float64 vs vectorized batch parity
    ytms = [0.04 + (i % 10) * 0.006 for i in range(len(bonds))]
    batch_ytm = price_portfolio_ytm_batch(bonds, ytms, settle)
    for idx, (spec, y) in enumerate(zip(bonds, ytms)):
        f_clean, f_dirty, f_accr = price_bond_from_ytm(spec, y, settle)
        d_clean, d_dirty, d_accr = price_bond_from_ytm_exact_decimal(spec, Decimal(str(y)), settle)
        assert abs(f_dirty - float(d_dirty)) <= 1e-9
        assert abs(f_clean - float(d_clean)) <= 1e-9
        assert abs(f_accr - float(d_accr)) <= 1e-11
        assert abs(f_dirty - batch_ytm.dirty_prices[idx]) <= 1e-9


def test_invariant_price_yield_monotonicity_convexity_and_sensitivities() -> None:
    market = make_default_market()
    bonds = generate_synthetic_bonds(50, seed=99, valuation_date=market.valuation_date)
    settle = market.valuation_date

    for spec in bonds:
        y1, y2 = 0.03, 0.11
        ym = 0.5 * (y1 + y2)
        _, p1, _ = price_bond_from_ytm(spec, y1, settle)
        _, p2, _ = price_bond_from_ytm(spec, y2, settle)
        _, pm, _ = price_bond_from_ytm(spec, ym, settle)

        # Strict monotonicity and strict convexity for non-negative cash flows
        assert p1 > pm > p2
        assert pm < 0.5 * (p1 + p2)

        # YTM round-trip invertibility
        y_rec = solve_ytm(spec, pm, settle, is_clean=False)
        assert abs(y_rec - ym) <= 1e-10

        # Analytic duration/convexity vs finite-difference verification
        val = value_bond(spec, market, ytm=ym, settlement_date=settle)
        dy = 1e-5
        _, p_up, _ = price_bond_from_ytm(spec, ym + dy, settle)
        _, p_dn, _ = price_bond_from_ytm(spec, ym - dy, settle)
        fd_mod_dur = (p_dn - p_up) / (2.0 * val.dirty_price * dy)
        fd_conv = (p_dn + p_up - 2.0 * val.dirty_price) / (val.dirty_price * dy * dy)
        assert abs(val.modified_duration - fd_mod_dur) <= 1e-5 * max(1.0, val.modified_duration)
        assert abs(val.convexity - fd_conv) <= 1e-3 * max(1.0, val.convexity)


def test_invariant_demand_monotonicity_capacity_and_no_nan() -> None:
    market = make_default_market()
    spec = generate_synthetic_bonds(1, seed=5, valuation_date=market.valuation_date)[0]
    notional = float(spec.notional)

    book = DemandCurve(
        tiers=(
            DemandTier("Inst", 30000.0, notional, 1.1, max_price=1.25 * notional),
            DemandTier("Wealth", 20000.0, notional, 3.4, max_price=1.08 * notional),
        )
    )
    prices = np.linspace(0.6 * notional, 1.4 * notional, 100)
    quantities = [book.quantity_at(float(p)) for p in prices]
    for q_prev, q_curr in zip(quantities, quantities[1:]):
        assert math.isfinite(q_curr) and q_curr >= 0.0
        assert q_curr <= q_prev + 1e-12

    analysis = analyze_demand_elasticity(spec, market.valuation_date, 35000.0, book)
    assert math.isfinite(analysis.clearing_clean_price)
    assert math.isfinite(analysis.clearing_ytm)
    assert analysis.point_elasticity_at_clearing <= 0.0
    for s in analysis.shock_grid:
        assert math.isfinite(s.shocked_clean_price)
        assert 0.0 <= s.filled_units <= analysis.supply_units + 1e-9
        assert 0.0 <= s.fill_ratio <= 1.0 + 1e-9


def test_invariant_bit_for_bit_determinism() -> None:
    market = make_default_market()
    bonds = generate_synthetic_bonds(40, seed=123, valuation_date=market.valuation_date)
    run_a = [value_bond(b, market, z_spread_bps=45.0) for b in bonds]
    run_b = [value_bond(b, market, z_spread_bps=45.0) for b in bonds]
    assert run_a == run_b
