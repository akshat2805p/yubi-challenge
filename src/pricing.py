"""High-precision bond pricing, safeguarded YTM/Z-spread solvers, and risk metrics."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext
from typing import Optional

from src.conventions import (
    DEFAULT_CALENDAR,
    BondSpec,
    DayCountConvention,
    Frequency,
    HolidayCalendar,
)
from src.day_count import year_fraction
from src.market_data import MarketSnapshot, ZeroCurve
from src.schedule import CashFlowPeriod, accrued_interest, generate_schedule


@dataclass(frozen=True)
class BondValuation:
    """Complete deterministic pricing and risk output for one bond."""

    bond_id: str
    valuation_date: date
    settlement_date: date
    clean_price: float
    dirty_price: float
    accrued_interest: float
    ytm: float
    macaulay_duration: float
    modified_duration: float
    dv01: float
    convexity: float
    z_spread_bps: Optional[float] = None
    effective_duration: Optional[float] = None
    effective_convexity: Optional[float] = None
    decimal_dirty_parity_diff: Optional[float] = None


def _future_cash_flows(
    schedule: tuple[CashFlowPeriod, ...],
    settlement_date: date,
) -> list[CashFlowPeriod]:
    return [p for p in schedule if p.payment_date > settlement_date]


def _period_units_from_settlement(
    spec: BondSpec,
    future_periods: list[CashFlowPeriod],
    settlement_date: date,
) -> tuple[list[float], list[float], int]:
    """Compute (period_units_u, cash_flows_float, compounding_frequency)."""
    comp_freq = int(spec.frequency) if spec.frequency != Frequency.ZERO else 1
    u_values: list[float] = []
    cfs: list[float] = []

    if spec.frequency == Frequency.ZERO:
        for p in future_periods:
            t_years = float(
                year_fraction(
                    settlement_date,
                    p.accrual_end,
                    spec.day_count,
                    frequency=Frequency.ANNUAL,
                    ref_start=p.ref_start,
                    ref_end=p.ref_end,
                )
            )
            u_values.append(t_years)
            cfs.append(float(p.total_cash_flow))
        return u_values, cfs, 1

    for idx, p in enumerate(future_periods):
        if idx == 0:
            rem_dcf = float(
                year_fraction(
                    settlement_date,
                    p.accrual_end,
                    spec.day_count,
                    frequency=spec.frequency,
                    ref_start=p.ref_start,
                    ref_end=p.ref_end,
                )
            )
            u_prev = rem_dcf * comp_freq
        else:
            u_prev = u_values[-1] + float(p.day_count_fraction) * comp_freq
        u_values.append(u_prev)
        cfs.append(float(p.total_cash_flow))

    return u_values, cfs, comp_freq


def _pv_and_derivatives(
    u_values: list[float],
    cfs: list[float],
    comp_freq: int,
    ytm: float,
) -> tuple[float, float, float]:
    """Return (dirty_price, dP/dy, d2P/dy2) at yield ytm."""
    base = 1.0 + ytm / comp_freq
    if base <= 0.0:
        raise ValueError(f"Yield {ytm} violates 1 + y/m > 0 for frequency {comp_freq}")

    pv = 0.0
    dp = 0.0
    d2p = 0.0
    inv_m = 1.0 / comp_freq
    inv_m2 = inv_m * inv_m

    for u, cf in zip(u_values, cfs):
        df = math.pow(base, -u)
        pv_i = cf * df
        pv += pv_i
        dp -= pv_i * (u * inv_m) / base
        d2p += pv_i * (u * (u + 1.0) * inv_m2) / (base * base)

    return pv, dp, d2p


def price_bond_from_ytm(
    spec: BondSpec,
    ytm: float,
    settlement_date: date,
    *,
    schedule: Optional[tuple[CashFlowPeriod, ...]] = None,
    calendar: HolidayCalendar = DEFAULT_CALENDAR,
    reference_rates: Optional[dict[str, float]] = None,
) -> tuple[float, float, float]:
    """Return (clean_price, dirty_price, accrued_interest) from yield-to-maturity."""
    if not math.isfinite(ytm):
        raise ValueError(f"ytm must be finite, got {ytm}")
    if settlement_date >= spec.maturity_date:
        raise ValueError(
            f"settlement_date ({settlement_date}) must precede maturity ({spec.maturity_date})"
        )

    sched = schedule or generate_schedule(spec, calendar=calendar, reference_rates=reference_rates)
    future = _future_cash_flows(sched, settlement_date)
    if not future:
        raise ValueError("No future cash flows remain after settlement_date")

    u_values, cfs, comp_freq = _period_units_from_settlement(spec, future, settlement_date)
    dirty, _, _ = _pv_and_derivatives(u_values, cfs, comp_freq, ytm)
    accrued = float(accrued_interest(spec, sched, settlement_date))
    clean = dirty - accrued
    return clean, dirty, accrued


def price_bond_from_ytm_exact_decimal(
    spec: BondSpec,
    ytm: Decimal,
    settlement_date: date,
    *,
    schedule: Optional[tuple[CashFlowPeriod, ...]] = None,
    calendar: HolidayCalendar = DEFAULT_CALENDAR,
    reference_rates: Optional[dict[str, float]] = None,
) -> tuple[Decimal, Decimal, Decimal]:
    """Audit-grade 28-digit Decimal pricing from YTM for numerical parity checks."""
    sched = schedule or generate_schedule(spec, calendar=calendar, reference_rates=reference_rates)
    future = _future_cash_flows(sched, settlement_date)
    if not future:
        raise ValueError("No future cash flows remain after settlement_date")

    comp_freq = int(spec.frequency) if spec.frequency != Frequency.ZERO else 1
    with localcontext() as ctx:
        ctx.prec = 34
        m_dec = Decimal(comp_freq)
        base = Decimal("1") + (ytm / m_dec)
        if base <= Decimal("0"):
            raise ValueError("Yield violates 1 + y/m > 0")

        u_acc = Decimal("0")
        dirty = Decimal("0")
        for idx, p in enumerate(future):
            if spec.frequency == Frequency.ZERO:
                u_acc = year_fraction(
                    settlement_date,
                    p.accrual_end,
                    spec.day_count,
                    frequency=Frequency.ANNUAL,
                    ref_start=p.ref_start,
                    ref_end=p.ref_end,
                )
            elif idx == 0:
                u_acc = (
                    year_fraction(
                        settlement_date,
                        p.accrual_end,
                        spec.day_count,
                        frequency=spec.frequency,
                        ref_start=p.ref_start,
                        ref_end=p.ref_end,
                    )
                    * m_dec
                )
            else:
                u_acc = u_acc + p.day_count_fraction * m_dec

            # Exact real power via Decimal ln/exp
            df = (-u_acc * base.ln()).exp()
            dirty += p.total_cash_flow * df

        accrued = accrued_interest(spec, sched, settlement_date)
        clean = dirty - accrued
        return clean, dirty, accrued


def solve_ytm(
    spec: BondSpec,
    target_price: float,
    settlement_date: date,
    *,
    is_clean: bool = True,
    schedule: Optional[tuple[CashFlowPeriod, ...]] = None,
    calendar: HolidayCalendar = DEFAULT_CALENDAR,
    reference_rates: Optional[dict[str, float]] = None,
    tol: float = 1e-12,
    max_iter: int = 100,
) -> float:
    """Safeguarded Newton-Raphson + bisection solver for yield-to-maturity."""
    if not math.isfinite(target_price) or target_price <= 0.0:
        raise ValueError(f"target_price must be positive and finite, got {target_price}")
    if settlement_date >= spec.maturity_date:
        raise ValueError("settlement_date must precede maturity_date")

    sched = schedule or generate_schedule(spec, calendar=calendar, reference_rates=reference_rates)
    future = _future_cash_flows(sched, settlement_date)
    if not future:
        raise ValueError("No future cash flows remain after settlement_date")

    accrued = float(accrued_interest(spec, sched, settlement_date))
    target_dirty = target_price + accrued if is_clean else target_price
    if target_dirty <= 0.0:
        raise ValueError(f"Implied dirty price must be positive, got {target_dirty}")

    u_values, cfs, comp_freq = _period_units_from_settlement(spec, future, settlement_date)

    # Establish strict bracket [lo, hi] where f(y) = PV(y) - target_dirty changes sign
    lo = -0.90 * comp_freq + 1e-4
    if lo <= -comp_freq:
        lo = -0.95 * comp_freq
    hi = 0.25

    def f_and_df(y: float) -> tuple[float, float]:
        pv, dp, _ = _pv_and_derivatives(u_values, cfs, comp_freq, y)
        return pv - target_dirty, dp

    f_lo, _ = f_and_df(lo)
    f_hi, _ = f_and_df(hi)

    expand_steps = 0
    while f_lo < 0.0 and expand_steps < 30:
        # Need lower yield to raise PV
        lo = lo - 0.5 * (comp_freq + lo)
        f_lo, _ = f_and_df(lo)
        expand_steps += 1

    expand_steps = 0
    while f_hi > 0.0 and expand_steps < 40:
        hi *= 2.0
        f_hi, _ = f_and_df(hi)
        expand_steps += 1

    if f_lo < 0.0 or f_hi > 0.0:
        raise ValueError(
            f"Unable to bracket YTM for target_dirty={target_dirty} (f_lo={f_lo}, f_hi={f_hi})"
        )

    # Start near coupon rate clamped inside [lo, hi]
    guess = float(spec.coupon_rate)
    if not (lo < guess < hi):
        guess = 0.5 * (lo + hi)

    y = guess
    for _ in range(max_iter):
        fy, dfy = f_and_df(y)
        if abs(fy) <= tol:
            return y
        if fy > 0.0:
            lo = y
        else:
            hi = y

        if abs(hi - lo) <= tol * max(1.0, abs(y)):
            return 0.5 * (lo + hi)

        # Try Newton step; fall back to bisection if outside bracket or flat slope
        if abs(dfy) > 1e-16:
            cand = y - fy / dfy
            if lo < cand < hi:
                y = cand
                continue
        y = 0.5 * (lo + hi)

    return 0.5 * (lo + hi)


def price_bond_from_curve(
    spec: BondSpec,
    curve: ZeroCurve,
    settlement_date: date,
    *,
    z_spread_bps: float = 0.0,
    schedule: Optional[tuple[CashFlowPeriod, ...]] = None,
    calendar: HolidayCalendar = DEFAULT_CALENDAR,
    reference_rates: Optional[dict[str, float]] = None,
) -> tuple[float, float, float]:
    """Discount scheduled cash flows against a ZeroCurve (+ optional Z-spread)."""
    if settlement_date >= spec.maturity_date:
        raise ValueError("settlement_date must precede maturity_date")

    sched = schedule or generate_schedule(spec, calendar=calendar, reference_rates=reference_rates)
    future = _future_cash_flows(sched, settlement_date)
    if not future:
        raise ValueError("No future cash flows remain after settlement_date")

    dirty = 0.0
    for p in future:
        t_years = (p.payment_date - settlement_date).days / 365.0
        df = curve.discount_factor(t_years, spread_bps=z_spread_bps)
        dirty += float(p.total_cash_flow) * df

    accrued = float(accrued_interest(spec, sched, settlement_date))
    clean = dirty - accrued
    return clean, dirty, accrued


def solve_z_spread_bps(
    spec: BondSpec,
    curve: ZeroCurve,
    target_dirty_price: float,
    settlement_date: date,
    *,
    schedule: Optional[tuple[CashFlowPeriod, ...]] = None,
    calendar: HolidayCalendar = DEFAULT_CALENDAR,
    reference_rates: Optional[dict[str, float]] = None,
    tol: float = 1e-9,
    max_iter: int = 80,
) -> float:
    """Solve constant Z-spread (in basis points) matching target_dirty_price on curve."""
    if not math.isfinite(target_dirty_price) or target_dirty_price <= 0.0:
        raise ValueError("target_dirty_price must be positive and finite")

    sched = schedule or generate_schedule(spec, calendar=calendar, reference_rates=reference_rates)
    lo, hi = -2000.0, 5000.0

    def err(spread_bps: float) -> float:
        _, dirty, _ = price_bond_from_curve(
            spec,
            curve,
            settlement_date,
            z_spread_bps=spread_bps,
            schedule=sched,
            calendar=calendar,
            reference_rates=reference_rates,
        )
        return dirty - target_dirty_price

    f_lo, f_hi = err(lo), err(hi)
    if f_lo < 0.0 or f_hi > 0.0:
        raise ValueError("Unable to bracket Z-spread within [-2000, +5000] bps")

    for _ in range(max_iter):
        mid = 0.5 * (lo + hi)
        f_mid = err(mid)
        if abs(f_mid) <= tol or (hi - lo) <= 1e-9:
            return mid
        if f_mid > 0.0:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def value_bond(
    spec: BondSpec,
    market: MarketSnapshot,
    *,
    ytm: Optional[float] = None,
    z_spread_bps: float = 0.0,
    calendar: HolidayCalendar = DEFAULT_CALENDAR,
    settlement_date: Optional[date] = None,
    verify_decimal_parity: bool = False,
) -> BondValuation:
    """Full end-to-end deterministic valuation and sensitivity computation."""
    settle = (
        settlement_date
        if settlement_date is not None
        else calendar.add_business_days(market.valuation_date, spec.settlement_days)
    )
    if settle < spec.issue_date:
        settle = spec.issue_date

    sched = generate_schedule(
        spec,
        calendar=calendar,
        reference_rates=market.reference_index_rates,
    )
    future = _future_cash_flows(sched, settle)
    if not future:
        raise ValueError(f"Bond {spec.bond_id} has no remaining cash flows after {settle}")

    eff_dur: Optional[float] = None
    eff_conv: Optional[float] = None
    solved_z: Optional[float] = None

    if ytm is not None:
        clean, dirty, accrued = price_bond_from_ytm(
            spec,
            ytm,
            settle,
            schedule=sched,
            calendar=calendar,
            reference_rates=market.reference_index_rates,
        )
        eff_ytm = ytm
        solved_z = solve_z_spread_bps(
            spec,
            market.discount_curve,
            dirty,
            settle,
            schedule=sched,
            calendar=calendar,
            reference_rates=market.reference_index_rates,
        )
    else:
        clean, dirty, accrued = price_bond_from_curve(
            spec,
            market.discount_curve,
            settle,
            z_spread_bps=z_spread_bps,
            schedule=sched,
            calendar=calendar,
            reference_rates=market.reference_index_rates,
        )
        solved_z = z_spread_bps
        eff_ytm = solve_ytm(
            spec,
            dirty,
            settle,
            is_clean=False,
            schedule=sched,
            calendar=calendar,
            reference_rates=market.reference_index_rates,
        )

        # Effective duration and convexity from +/- 1 bp parallel curve bump
        bump_bps = 1.0
        dy = bump_bps * 1e-4
        _, p_up, _ = price_bond_from_curve(
            spec,
            market.discount_curve.shifted(bump_bps),
            settle,
            z_spread_bps=z_spread_bps,
            schedule=sched,
            calendar=calendar,
            reference_rates=market.reference_index_rates,
        )
        _, p_dn, _ = price_bond_from_curve(
            spec,
            market.discount_curve.shifted(-bump_bps),
            settle,
            z_spread_bps=z_spread_bps,
            schedule=sched,
            calendar=calendar,
            reference_rates=market.reference_index_rates,
        )
        eff_dur = (p_dn - p_up) / (2.0 * dirty * dy)
        eff_conv = (p_dn + p_up - 2.0 * dirty) / (dirty * dy * dy)

    u_values, cfs, comp_freq = _period_units_from_settlement(spec, future, settle)
    pv_chk, dp, d2p = _pv_and_derivatives(u_values, cfs, comp_freq, eff_ytm)
    mod_dur = -dp / pv_chk
    mac_dur = mod_dur * (1.0 + eff_ytm / comp_freq)
    convexity = d2p / pv_chk
    dv01 = pv_chk * mod_dur * 1e-4

    parity_diff: Optional[float] = None
    if verify_decimal_parity:
        _, dec_dirty, _ = price_bond_from_ytm_exact_decimal(
            spec,
            Decimal(str(eff_ytm)),
            settle,
            schedule=sched,
            calendar=calendar,
            reference_rates=market.reference_index_rates,
        )
        parity_diff = abs(pv_chk - float(dec_dirty))

    return BondValuation(
        bond_id=spec.bond_id,
        valuation_date=market.valuation_date,
        settlement_date=settle,
        clean_price=clean,
        dirty_price=dirty,
        accrued_interest=accrued,
        ytm=eff_ytm,
        macaulay_duration=mac_dur,
        modified_duration=mod_dur,
        dv01=dv01,
        convexity=convexity,
        z_spread_bps=solved_z,
        effective_duration=eff_dur,
        effective_convexity=eff_conv,
        decimal_dirty_parity_diff=parity_diff,
    )
