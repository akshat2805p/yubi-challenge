"""Live mathematical invariant verification runner for API and CLI inspection."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Optional

from src.conventions import BondSpec, DayCountConvention, Frequency, HolidayCalendar
from src.market_data import MarketSnapshot
from src.pricing import price_bond_from_ytm, value_bond
from src.schedule import generate_schedule


@dataclass(frozen=True)
class InvariantCheckResult:
    """Result of a single mathematical invariant verification."""

    key: str
    name: str
    passed: bool
    measured_value: str
    threshold: str
    details: str


@dataclass(frozen=True)
class InvariantSuiteReport:
    """Aggregated live invariant verification report."""

    all_passed: bool
    passed_count: int
    total_count: int
    elapsed_ms: float
    checks: tuple[InvariantCheckResult, ...]


def run_live_invariants(
    positions: list[tuple[BondSpec, float, float, Optional[float]]],
    market: MarketSnapshot,
    calendar: HolidayCalendar,
) -> InvariantSuiteReport:
    """Execute live invariant proofs across the active portfolio and edge controls."""
    t0 = time.perf_counter()
    checks: list[InvariantCheckResult] = []

    # 1. Price-Yield Strict Monotonicity: y1 < y2 => P(y1) > P(y2)
    mono_violations = 0
    test_yields = (-0.08, 0.0, 0.05, 0.12, 0.25)
    for spec, _u, _z, _q in positions:
        settle = calendar.add_business_days(market.valuation_date, spec.settlement_days)
        if settle < spec.issue_date:
            settle = spec.issue_date
        if settle >= spec.maturity_date:
            continue
        prev_p = float("inf")
        for y in test_yields:
            _, p_dirty, _ = price_bond_from_ytm(
                spec, y, settle, calendar=calendar, reference_rates=market.reference_index_rates
            )
            if not (p_dirty < prev_p):
                mono_violations += 1
            prev_p = p_dirty
    checks.append(
        InvariantCheckResult(
            key="monotonicity",
            name="Price–Yield Strict Monotonicity",
            passed=mono_violations == 0,
            measured_value=f"{mono_violations} violations",
            threshold="0 violations",
            details=f"Tested {len(positions)} bonds across yields -8% to +25%",
        )
    )

    # 2. Dirty == Clean + Accrued Identity + Zero NaN/Inf + Decimal Parity
    max_identity_err = 0.0
    max_decimal_err = 0.0
    non_finite_count = 0
    vals_a = []
    for spec, _u, z_bps, q_ytm in positions:
        v = value_bond(
            spec,
            market,
            ytm=q_ytm,
            z_spread_bps=z_bps,
            calendar=calendar,
            verify_decimal_parity=True,
        )
        vals_a.append(v)
        max_identity_err = max(max_identity_err, abs((v.clean_price + v.accrued_interest) - v.dirty_price))
        if v.decimal_dirty_parity_diff is not None:
            max_decimal_err = max(max_decimal_err, v.decimal_dirty_parity_diff)
        for num in (v.clean_price, v.dirty_price, v.accrued_interest, v.ytm, v.modified_duration, v.convexity, v.dv01):
            if not math.isfinite(num):
                non_finite_count += 1

    checks.append(
        InvariantCheckResult(
            key="dirty_clean_parity",
            name="Dirty == Clean + Accrued Parity",
            passed=max_identity_err <= 1e-9 and max_decimal_err <= 1e-9,
            measured_value=f"{max(max_identity_err, max_decimal_err):.2e}",
            threshold="<= 1.00e-09",
            details=f"Identity err {max_identity_err:.2e}; 34-digit Decimal audit diff {max_decimal_err:.2e}",
        )
    )

    # 3. Par-Pricing Parity (Coupon == Yield on regular coupon date => Clean == Face Value)
    par_spec = BondSpec(
        bond_id="INV-PAR-CTRL",
        issue_date=date(2025, 6, 15),
        maturity_date=date(2030, 6, 15),
        coupon_rate=Decimal("0.075"),
        notional=Decimal("1000"),
        frequency=Frequency.SEMI_ANNUAL,
        day_count=DayCountConvention.ACT_ACT_ICMA,
    )
    par_clean, _, par_accr = price_bond_from_ytm(par_spec, 0.075, date(2026, 6, 15))
    par_err = max(abs(par_clean - 1000.0), abs(par_accr))
    checks.append(
        InvariantCheckResult(
            key="par_parity",
            name="Par-Pricing Parity (Coupon == YTM)",
            passed=par_err <= 1e-9,
            measured_value=f"{par_err:.2e}",
            threshold="<= 1.00e-09",
            details="Clean == Face Value (1000.0) & Accrued == 0 on coupon date",
        )
    )

    # 4. Zero NaN / Inf Safety & Principal Conservation
    principal_err = Decimal("0")
    for spec, _u, _z, _q in positions:
        sched = generate_schedule(spec, calendar=calendar, reference_rates=market.reference_index_rates)
        p_sum = sum((p.principal_amount for p in sched), Decimal("0"))
        principal_err = max(principal_err, abs(p_sum - spec.notional))

    checks.append(
        InvariantCheckResult(
            key="zero_nan_inf",
            name="Zero NaN/Inf & Principal Conservation",
            passed=non_finite_count == 0 and principal_err == Decimal("0"),
            measured_value=f"{non_finite_count} NaN/Inf | {float(principal_err):.1e}",
            threshold="0 non-finite | 0 diff",
            details="All outputs finite; Decimal principal repayments sum exactly to face value",
        )
    )

    # 5. Bit-for-Bit Determinism Across Repeated Runs
    vals_b = [
        value_bond(
            spec,
            market,
            ytm=q_ytm,
            z_spread_bps=z_bps,
            calendar=calendar,
            verify_decimal_parity=True,
        )
        for spec, _u, z_bps, q_ytm in positions
    ]
    det_diff = max(
        (abs(a.dirty_price - b.dirty_price) + abs(a.ytm - b.ytm) + abs(a.dv01 - b.dv01))
        for a, b in zip(vals_a, vals_b)
    ) if vals_a else 0.0
    checks.append(
        InvariantCheckResult(
            key="determinism",
            name="Bit-for-Bit Determinism",
            passed=vals_a == vals_b and det_diff == 0.0,
            measured_value=f"{det_diff:.2e}",
            threshold="0.00e+00",
            details="Repeated full-portfolio evaluations match bit-for-bit",
        )
    )

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    passed_count = sum(1 for c in checks if c.passed)
    return InvariantSuiteReport(
        all_passed=passed_count == len(checks),
        passed_count=passed_count,
        total_count=len(checks),
        elapsed_ms=elapsed_ms,
        checks=tuple(checks),
    )
