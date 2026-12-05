"""Calibrated Black-Derman-Toy (BDT) short-rate lattice for callable/puttable OAS pricing."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from typing import Optional

from src.conventions import (
    DEFAULT_CALENDAR,
    BondSpec,
    HolidayCalendar,
)
from src.market_data import MarketSnapshot, ZeroCurve
from src.pricing import _future_cash_flows
from src.schedule import accrued_interest, generate_schedule


@dataclass(frozen=True)
class ShortRateLattice:
    """Recombining lognormal short-rate binomial tree calibrated to ZeroCurve."""

    valuation_date: date
    dt: float
    steps: int
    sigma: float
    drifts: tuple[float, ...]  # u_i at step i; r_{i,j} = u_i * exp(2*j*sigma*sqrt(dt))

    def rate_at(self, step: int, state: int) -> float:
        return self.drifts[step] * math.exp(2.0 * state * self.sigma * math.sqrt(self.dt))


@dataclass(frozen=True)
class OASValuation:
    """Embedded-option lattice valuation, OAS, option cost, and OAS sensitivities."""

    bond_id: str
    oas_bps: float
    sigma: float
    straight_dirty_price: float
    option_adjusted_dirty_price: float
    option_adjusted_clean_price: float
    embedded_option_value: float  # >= 0: value of embedded call (to issuer) or put (to holder)
    oas_effective_duration: float
    oas_effective_convexity: float


def build_bdt_tree(
    curve: ZeroCurve,
    maturity_years: float,
    *,
    steps: int = 60,
    sigma: float = 0.15,
) -> ShortRateLattice:
    """Calibrate recombining BDT lattice drifts via Arrow-Debreu state prices."""
    if maturity_years <= 0.0:
        raise ValueError("maturity_years must be positive")
    if steps < 4:
        raise ValueError("steps must be >= 4")
    if sigma < 0.0:
        raise ValueError("sigma cannot be negative")

    dt = maturity_years / steps
    sqrt_dt = math.sqrt(dt)
    drifts: list[float] = []
    q_states = [1.0]  # Arrow-Debreu state prices Q_{i, j}

    for i in range(steps):
        target_df = curve.discount_factor((i + 1) * dt)
        exp_factors = [math.exp(2.0 * j * sigma * sqrt_dt) for j in range(i + 1)]

        def df_err_and_deriv(u: float) -> tuple[float, float]:
            pv = 0.0
            dpv = 0.0
            for q, mult in zip(q_states, exp_factors):
                r = u * mult
                disc = math.exp(-r * dt)
                pv += q * disc
                dpv -= q * disc * mult * dt
            return pv - target_df, dpv

        lo, hi = 1e-6, 1.0
        while df_err_and_deriv(hi)[0] > 0.0 and hi < 20.0:
            hi *= 2.0

        u = max(1e-4, min(0.5 * (lo + hi), curve.zero_rate((i + 1) * dt)))
        if u <= lo or u >= hi:
            u = 0.5 * (lo + hi)

        for _ in range(40):
            err, deriv = df_err_and_deriv(u)
            if abs(err) <= 1e-13:
                break
            if err > 0.0:
                lo = u
            else:
                hi = u
            if abs(deriv) > 1e-15:
                cand = u - err / deriv
                if lo < cand < hi:
                    u = cand
                    continue
            u = 0.5 * (lo + hi)

        drifts.append(u)

        # Forward-propagate Arrow-Debreu state prices to step i+1
        next_q = [0.0] * (i + 2)
        for j, (q, mult) in enumerate(zip(q_states, exp_factors)):
            disc = math.exp(-(u * mult) * dt)
            half_q = 0.5 * q * disc
            next_q[j] += half_q
            next_q[j + 1] += half_q
        q_states = next_q

    return ShortRateLattice(
        valuation_date=curve.valuation_date,
        dt=dt,
        steps=steps,
        sigma=sigma,
        drifts=tuple(drifts),
    )


def _price_on_lattice(
    spec: BondSpec,
    lattice: ShortRateLattice,
    settlement_date: date,
    *,
    oas_bps: float = 0.0,
    include_options: bool = True,
    calendar: HolidayCalendar = DEFAULT_CALENDAR,
    reference_rates: Optional[dict[str, float]] = None,
) -> float:
    """Backward-induction valuation on a calibrated ShortRateLattice."""
    sched = generate_schedule(spec, calendar=calendar, reference_rates=reference_rates)
    future = _future_cash_flows(sched, settlement_date)
    if not future:
        raise ValueError("No future cash flows after settlement_date")

    dt = lattice.dt
    n = lattice.steps
    oas_dec = oas_bps * 1e-4

    # Map cash flows onto discrete lattice steps
    cf_at_step: dict[int, float] = {}
    for p in future:
        t_y = (p.payment_date - settlement_date).days / 365.0
        step_idx = max(1, min(n, round(t_y / dt)))
        cf_at_step[step_idx] = cf_at_step.get(step_idx, 0.0) + float(p.total_cash_flow)

    call_at_step: dict[int, float] = {}
    put_at_step: dict[int, float] = {}
    if include_options:
        for c in spec.call_schedule:
            if c.exercise_date > settlement_date:
                t_y = (c.exercise_date - settlement_date).days / 365.0
                s_idx = max(1, min(n - 1, round(t_y / dt)))
                accr = float(accrued_interest(spec, sched, c.exercise_date))
                dirty_strike = float(c.clean_strike) + accr
                call_at_step[s_idx] = (
                    min(call_at_step[s_idx], dirty_strike)
                    if s_idx in call_at_step
                    else dirty_strike
                )
        for p_opt in spec.put_schedule:
            if p_opt.exercise_date > settlement_date:
                t_y = (p_opt.exercise_date - settlement_date).days / 365.0
                s_idx = max(1, min(n - 1, round(t_y / dt)))
                accr = float(accrued_interest(spec, sched, p_opt.exercise_date))
                dirty_strike = float(p_opt.clean_strike) + accr
                put_at_step[s_idx] = (
                    max(put_at_step[s_idx], dirty_strike)
                    if s_idx in put_at_step
                    else dirty_strike
                )

    term_cf = cf_at_step.get(n, 0.0)
    values = [term_cf] * (n + 1)
    sqrt_dt = math.sqrt(dt)
    sigma = lattice.sigma

    for i in range(n - 1, -1, -1):
        u_i = lattice.drifts[i]
        step_cf = cf_at_step.get(i, 0.0)
        c_strike = call_at_step.get(i)
        p_strike = put_at_step.get(i)

        next_vals = [0.0] * (i + 1)
        for j in range(i + 1):
            r_ij = u_i * math.exp(2.0 * j * sigma * sqrt_dt)
            disc = math.exp(-(r_ij + oas_dec) * dt)
            hold_ex_coupon = 0.5 * (values[j + 1] + values[j]) * disc
            if c_strike is not None:
                hold_ex_coupon = min(hold_ex_coupon, c_strike)
            if p_strike is not None:
                hold_ex_coupon = max(hold_ex_coupon, p_strike)
            next_vals[j] = hold_ex_coupon + step_cf
        values = next_vals

    return values[0]


def price_bond_oas_tree(
    spec: BondSpec,
    market: MarketSnapshot,
    *,
    oas_bps: float = 0.0,
    sigma: float = 0.15,
    steps: int = 60,
    calendar: HolidayCalendar = DEFAULT_CALENDAR,
    settlement_date: Optional[date] = None,
) -> OASValuation:
    """Compute callable/puttable OAS price, option value, and OAS duration/convexity."""
    settle = (
        settlement_date
        if settlement_date is not None
        else calendar.add_business_days(market.valuation_date, spec.settlement_days)
    )
    if settle < spec.issue_date:
        settle = spec.issue_date

    mat_years = max(0.05, (spec.maturity_date - settle).days / 365.0)
    tree = build_bdt_tree(market.discount_curve, mat_years, steps=steps, sigma=sigma)

    straight_dirty = _price_on_lattice(
        spec,
        tree,
        settle,
        oas_bps=oas_bps,
        include_options=False,
        calendar=calendar,
        reference_rates=market.reference_index_rates,
    )
    opt_dirty = _price_on_lattice(
        spec,
        tree,
        settle,
        oas_bps=oas_bps,
        include_options=True,
        calendar=calendar,
        reference_rates=market.reference_index_rates,
    )

    sched = generate_schedule(spec, calendar=calendar, reference_rates=market.reference_index_rates)
    accr = float(accrued_interest(spec, sched, settle))
    opt_clean = opt_dirty - accr
    option_val = abs(straight_dirty - opt_dirty)

    # OAS Effective Duration & Convexity via +/- 25 bps parallel curve shift
    bump_bps = 25.0
    dy = bump_bps * 1e-4
    tree_up = build_bdt_tree(market.discount_curve.shifted(bump_bps), mat_years, steps=steps, sigma=sigma)
    tree_dn = build_bdt_tree(market.discount_curve.shifted(-bump_bps), mat_years, steps=steps, sigma=sigma)
    p_up = _price_on_lattice(
        spec, tree_up, settle, oas_bps=oas_bps, include_options=True,
        calendar=calendar, reference_rates=market.reference_index_rates,
    )
    p_dn = _price_on_lattice(
        spec, tree_dn, settle, oas_bps=oas_bps, include_options=True,
        calendar=calendar, reference_rates=market.reference_index_rates,
    )
    eff_dur = (p_dn - p_up) / (2.0 * opt_dirty * dy)
    eff_conv = (p_dn + p_up - 2.0 * opt_dirty) / (opt_dirty * dy * dy)

    return OASValuation(
        bond_id=spec.bond_id,
        oas_bps=oas_bps,
        sigma=sigma,
        straight_dirty_price=straight_dirty,
        option_adjusted_dirty_price=opt_dirty,
        option_adjusted_clean_price=opt_clean,
        embedded_option_value=option_val,
        oas_effective_duration=eff_dur,
        oas_effective_convexity=eff_conv,
    )
