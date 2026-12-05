"""Vectorized NumPy batch pricing engine for high-throughput portfolio valuation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Optional

import numpy as np

from src.conventions import (
    DEFAULT_CALENDAR,
    BondSpec,
    DayCountConvention,
    Frequency,
    HolidayCalendar,
)
from src.day_count import year_fraction
from src.market_data import MarketSnapshot, ZeroCurve
from src.pricing import _future_cash_flows, _period_units_from_settlement
from src.schedule import accrued_interest, generate_schedule


@dataclass(frozen=True)
class BatchValuationResult:
    """Vectorized valuation outputs aligned index-for-index with input specs."""

    bond_ids: tuple[str, ...]
    dirty_prices: np.ndarray
    clean_prices: np.ndarray
    accrued_interests: np.ndarray
    modified_durations: np.ndarray
    convexities: np.ndarray
    dv01s: np.ndarray


def _interp_curve_vectorized(
    times: np.ndarray,
    tenors: np.ndarray,
    zero_rates: np.ndarray,
    interpolation: str,
    spread_bps: np.ndarray,
) -> np.ndarray:
    """Compute discount factors for a 2D array of payment times (N x M)."""
    # Flatten for np.interp then reshape
    flat_t = times.ravel()
    if interpolation == "linear_zero":
        r_interp = np.interp(flat_t, tenors, zero_rates)
        r_mat = r_interp.reshape(times.shape) + spread_bps[:, None] * 1e-4
        return np.exp(-r_mat * times)

    # log_linear_df: linear interpolation in ln(DF) = -r * t, anchored at (0, 0)
    # so 0 <= t <= tenors[0] yields flat short-end zero rate r(t) = zero_rates[0].
    ln_df_knots = -zero_rates * tenors
    if tenors[0] > 0.0:
        knots_t = np.concatenate(([0.0], tenors))
        knots_ln_df = np.concatenate(([0.0], ln_df_knots))
    else:
        knots_t = tenors
        knots_ln_df = ln_df_knots

    ln_df_interp = np.interp(flat_t, knots_t, knots_ln_df)
    # Tail beyond max tenor uses flat last zero rate
    over_mask = flat_t > tenors[-1]
    if np.any(over_mask):
        ln_df_interp[over_mask] = -zero_rates[-1] * flat_t[over_mask]
    ln_df_mat = ln_df_interp.reshape(times.shape) - (spread_bps[:, None] * 1e-4) * times
    return np.exp(ln_df_mat)


@dataclass(frozen=True)
class PreparedBatchPortfolio:
    """Pre-packed dense cash-flow matrices ready for vectorized curve repricing."""

    bond_ids: tuple[str, ...]
    t_mat: np.ndarray
    cf_mat: np.ndarray
    accrued_arr: np.ndarray
    spreads: np.ndarray


def prepare_batch_portfolio(
    specs: list[BondSpec],
    market: MarketSnapshot,
    *,
    z_spreads_bps: Optional[list[float]] = None,
    calendar: HolidayCalendar = DEFAULT_CALENDAR,
    settlement_date: Optional[date] = None,
) -> PreparedBatchPortfolio:
    """Generate schedules once and pack padded NumPy (N x M) matrices."""
    n = len(specs)
    spreads = np.array(
        z_spreads_bps if z_spreads_bps is not None else [0.0] * n,
        dtype=np.float64,
    )
    if spreads.shape != (n,):
        raise ValueError(f"Expected {n} z_spreads_bps, got shape {spreads.shape}")

    if n == 0:
        empty1 = np.array([], dtype=np.float64)
        empty2 = np.zeros((0, 0), dtype=np.float64)
        return PreparedBatchPortfolio((), empty2, empty2, empty1, empty1)

    per_bond_t: list[list[float]] = []
    per_bond_cf: list[list[float]] = []
    accrued_arr = np.zeros(n, dtype=np.float64)
    max_len = 0

    for i, spec in enumerate(specs):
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

        t_list = [(p.payment_date - settle).days / 365.0 for p in future]
        cf_list = [float(p.total_cash_flow) for p in future]
        per_bond_t.append(t_list)
        per_bond_cf.append(cf_list)
        accrued_arr[i] = float(accrued_interest(spec, sched, settle))
        if len(cf_list) > max_len:
            max_len = len(cf_list)

    t_mat = np.zeros((n, max_len), dtype=np.float64)
    cf_mat = np.zeros((n, max_len), dtype=np.float64)
    for i in range(n):
        m_i = len(per_bond_cf[i])
        t_mat[i, :m_i] = per_bond_t[i]
        cf_mat[i, :m_i] = per_bond_cf[i]

    return PreparedBatchPortfolio(
        bond_ids=tuple(s.bond_id for s in specs),
        t_mat=t_mat,
        cf_mat=cf_mat,
        accrued_arr=accrued_arr,
        spreads=spreads,
    )


def reprice_prepared_batch(
    prepared: PreparedBatchPortfolio,
    curve: ZeroCurve,
) -> BatchValuationResult:
    """Vectorized NumPy pricing + +/-1bp bump sensitivities on prepared cash-flow matrices."""
    if len(prepared.bond_ids) == 0:
        empty = np.array([], dtype=np.float64)
        return BatchValuationResult((), empty, empty, empty, empty, empty, empty)

    tenors = np.array(curve.tenors_years, dtype=np.float64)
    rates = np.array(curve.zero_rates, dtype=np.float64)
    interp = curve.interpolation

    df_base = _interp_curve_vectorized(prepared.t_mat, tenors, rates, interp, prepared.spreads)
    dirty = np.sum(prepared.cf_mat * df_base, axis=1)
    clean = dirty - prepared.accrued_arr

    bump_bps = 1.0
    dy = bump_bps * 1e-4
    df_up = _interp_curve_vectorized(prepared.t_mat, tenors, rates + dy, interp, prepared.spreads)
    df_dn = _interp_curve_vectorized(prepared.t_mat, tenors, rates - dy, interp, prepared.spreads)
    p_up = np.sum(prepared.cf_mat * df_up, axis=1)
    p_dn = np.sum(prepared.cf_mat * df_dn, axis=1)

    eff_dur = (p_dn - p_up) / (2.0 * dirty * dy)
    eff_conv = (p_dn + p_up - 2.0 * dirty) / (dirty * dy * dy)
    dv01 = dirty * eff_dur * 1e-4

    return BatchValuationResult(
        bond_ids=prepared.bond_ids,
        dirty_prices=dirty,
        clean_prices=clean,
        accrued_interests=prepared.accrued_arr,
        modified_durations=eff_dur,
        convexities=eff_conv,
        dv01s=dv01,
    )


def price_portfolio_curve_batch(
    specs: list[BondSpec],
    market: MarketSnapshot,
    *,
    z_spreads_bps: Optional[list[float]] = None,
    calendar: HolidayCalendar = DEFAULT_CALENDAR,
    settlement_date: Optional[date] = None,
) -> BatchValuationResult:
    """Vectorized NumPy curve pricing + bump sensitivities across N bonds."""
    prepared = prepare_batch_portfolio(
        specs,
        market,
        z_spreads_bps=z_spreads_bps,
        calendar=calendar,
        settlement_date=settlement_date,
    )
    return reprice_prepared_batch(prepared, market.discount_curve)


@dataclass(frozen=True)
class BucketedBatchPortfolio:
    """Length-bucketed cash-flow matrices eliminating dense padding bloat."""

    bond_ids: tuple[str, ...]
    total_bonds: int
    buckets: tuple[tuple[np.ndarray, PreparedBatchPortfolio], ...]


def prepare_bucketed_batch_portfolio(
    specs: list[BondSpec],
    market: MarketSnapshot,
    *,
    z_spreads_bps: Optional[list[float]] = None,
    calendar: HolidayCalendar = DEFAULT_CALENDAR,
    settlement_date: Optional[date] = None,
) -> BucketedBatchPortfolio:
    """Group bonds by cash-flow length bucket before packing into NumPy arrays."""
    n = len(specs)
    spreads = z_spreads_bps if z_spreads_bps is not None else [0.0] * n
    if len(spreads) != n:
        raise ValueError(f"Expected {n} z_spreads_bps, got {len(spreads)}")

    edges = (8, 32, 64, 128, 10_000)
    bucket_indices: dict[int, list[int]] = {e: [] for e in edges}
    bucket_t: dict[int, list[list[float]]] = {e: [] for e in edges}
    bucket_cf: dict[int, list[list[float]]] = {e: [] for e in edges}
    bucket_accr: dict[int, list[float]] = {e: [] for e in edges}
    bucket_sp: dict[int, list[float]] = {e: [] for e in edges}

    for i, spec in enumerate(specs):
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

        t_list = [(p.payment_date - settle).days / 365.0 for p in future]
        cf_list = [float(p.total_cash_flow) for p in future]
        m_len = len(cf_list)
        b_key = next(e for e in edges if m_len <= e)
        bucket_indices[b_key].append(i)
        bucket_t[b_key].append(t_list)
        bucket_cf[b_key].append(cf_list)
        bucket_accr[b_key].append(float(accrued_interest(spec, sched, settle)))
        bucket_sp[b_key].append(float(spreads[i]))

    packed: list[tuple[np.ndarray, PreparedBatchPortfolio]] = []
    for b_key in edges:
        idxs = bucket_indices[b_key]
        if not idxs:
            continue
        m_max = max(len(x) for x in bucket_cf[b_key])
        bn = len(idxs)
        t_mat = np.zeros((bn, m_max), dtype=np.float64)
        cf_mat = np.zeros((bn, m_max), dtype=np.float64)
        for row, (tl, cfl) in enumerate(zip(bucket_t[b_key], bucket_cf[b_key])):
            t_mat[row, : len(cfl)] = tl
            cf_mat[row, : len(cfl)] = cfl

        prep = PreparedBatchPortfolio(
            bond_ids=tuple(specs[idx].bond_id for idx in idxs),
            t_mat=t_mat,
            cf_mat=cf_mat,
            accrued_arr=np.array(bucket_accr[b_key], dtype=np.float64),
            spreads=np.array(bucket_sp[b_key], dtype=np.float64),
        )
        packed.append((np.array(idxs, dtype=np.int64), prep))

    return BucketedBatchPortfolio(
        bond_ids=tuple(s.bond_id for s in specs),
        total_bonds=n,
        buckets=tuple(packed),
    )


def reprice_bucketed_batch(
    bucketed: BucketedBatchPortfolio,
    curve: ZeroCurve,
) -> BatchValuationResult:
    """Reprice length-bucketed matrices and scatter back in original order."""
    n = bucketed.total_bonds
    if n == 0:
        empty = np.array([], dtype=np.float64)
        return BatchValuationResult((), empty, empty, empty, empty, empty, empty)

    dirty = np.empty(n, dtype=np.float64)
    clean = np.empty(n, dtype=np.float64)
    accrued = np.empty(n, dtype=np.float64)
    mod_dur = np.empty(n, dtype=np.float64)
    conv = np.empty(n, dtype=np.float64)
    dv01 = np.empty(n, dtype=np.float64)

    for idxs, prep in bucketed.buckets:
        res = reprice_prepared_batch(prep, curve)
        dirty[idxs] = res.dirty_prices
        clean[idxs] = res.clean_prices
        accrued[idxs] = res.accrued_interests
        mod_dur[idxs] = res.modified_durations
        conv[idxs] = res.convexities
        dv01[idxs] = res.dv01s

    return BatchValuationResult(
        bond_ids=bucketed.bond_ids,
        dirty_prices=dirty,
        clean_prices=clean,
        accrued_interests=accrued,
        modified_durations=mod_dur,
        convexities=conv,
        dv01s=dv01,
    )


def price_portfolio_ytm_batch(
    specs: list[BondSpec],
    ytms: list[float],
    settlement_date: date,
    *,
    calendar: HolidayCalendar = DEFAULT_CALENDAR,
    reference_rates: Optional[dict[str, float]] = None,
) -> BatchValuationResult:
    """Vectorized NumPy YTM pricing and analytic sensitivities across N bonds."""
    n = len(specs)
    if n != len(ytms):
        raise ValueError("specs and ytms must have equal length")
    if n == 0:
        empty = np.array([], dtype=np.float64)
        return BatchValuationResult((), empty, empty, empty, empty, empty, empty)

    ytm_arr = np.asarray(ytms, dtype=np.float64)
    freq_arr = np.array(
        [int(s.frequency) if s.frequency != Frequency.ZERO else 1 for s in specs],
        dtype=np.float64,
    )
    base = 1.0 + ytm_arr / freq_arr
    if np.any(base <= 0.0):
        raise ValueError("One or more yields violate 1 + y/m > 0")

    per_bond_u: list[list[float]] = []
    per_bond_cf: list[list[float]] = []
    accrued_arr = np.zeros(n, dtype=np.float64)
    max_len = 0

    for i, spec in enumerate(specs):
        sched = generate_schedule(spec, calendar=calendar, reference_rates=reference_rates)
        future = _future_cash_flows(sched, settlement_date)
        if not future:
            raise ValueError(f"Bond {spec.bond_id} has no remaining cash flows after {settlement_date}")
        u_vals, cfs, _ = _period_units_from_settlement(spec, future, settlement_date)
        per_bond_u.append(u_vals)
        per_bond_cf.append(cfs)
        accrued_arr[i] = float(accrued_interest(spec, sched, settlement_date))
        if len(cfs) > max_len:
            max_len = len(cfs)

    u_mat = np.zeros((n, max_len), dtype=np.float64)
    cf_mat = np.zeros((n, max_len), dtype=np.float64)
    for i in range(n):
        m_i = len(per_bond_cf[i])
        u_mat[i, :m_i] = per_bond_u[i]
        cf_mat[i, :m_i] = per_bond_cf[i]

    df_mat = np.power(base[:, None], -u_mat)
    pv_mat = cf_mat * df_mat
    dirty = np.sum(pv_mat, axis=1)
    clean = dirty - accrued_arr

    inv_m = 1.0 / freq_arr
    dp = -np.sum(pv_mat * (u_mat * inv_m[:, None]), axis=1) / base
    d2p = np.sum(pv_mat * (u_mat * (u_mat + 1.0) * (inv_m * inv_m)[:, None]), axis=1) / (base * base)

    mod_dur = -dp / dirty
    conv = d2p / dirty
    dv01 = dirty * mod_dur * 1e-4

    return BatchValuationResult(
        bond_ids=tuple(s.bond_id for s in specs),
        dirty_prices=dirty,
        clean_prices=clean,
        accrued_interests=accrued_arr,
        modified_durations=mod_dur,
        convexities=conv,
        dv01s=dv01,
    )
