"""Market instrument yield-curve bootstrapping and non-parallel curve deformations."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from typing import Literal, Sequence

from src.market_data import ZeroCurve


@dataclass(frozen=True)
class BootstrapQuote:
    """Money-market deposit or par swap quote for zero-curve construction."""

    instrument_type: Literal["deposit", "swap"]
    tenor_years: float
    rate: float  # annual decimal rate, e.g. 0.0685 for 6.85%
    payment_frequency: int = 2  # swaps: coupons per year

    def __post_init__(self) -> None:
        if self.instrument_type not in ("deposit", "swap"):
            raise ValueError(f"Unsupported instrument_type: {self.instrument_type}")
        if not math.isfinite(self.tenor_years) or self.tenor_years <= 0.0:
            raise ValueError(f"tenor_years must be positive, got {self.tenor_years}")
        if not math.isfinite(self.rate) or self.rate <= -0.5:
            raise ValueError(f"Invalid quote rate: {self.rate}")
        if self.payment_frequency <= 0:
            raise ValueError("payment_frequency must be positive")


def _interp_df(t: float, tenors: list[float], dfs: list[float]) -> float:
    """Log-linear discount factor interpolation with DF(0) = 1.0."""
    if t <= 0.0:
        return 1.0
    if t <= tenors[0]:
        r0 = -math.log(dfs[0]) / tenors[0]
        return math.exp(-r0 * t)
    if t >= tenors[-1]:
        r_last = -math.log(dfs[-1]) / tenors[-1]
        return math.exp(-r_last * t)
    for k in range(1, len(tenors)):
        if t <= tenors[k]:
            t0, t1 = tenors[k - 1], tenors[k]
            w = (t - t0) / (t1 - t0)
            ln_df = (1.0 - w) * math.log(dfs[k - 1]) + w * math.log(dfs[k])
            return math.exp(ln_df)
    return dfs[-1]


def bootstrap_zero_curve(
    valuation_date: date,
    quotes: Sequence[BootstrapQuote],
    *,
    interpolation: Literal["log_linear_df", "linear_zero"] = "log_linear_df",
) -> ZeroCurve:
    """Sequentially bootstrap a continuous-compounded ZeroCurve from deposit & swap quotes."""
    if not quotes:
        raise ValueError("At least one market quote is required for bootstrapping")

    ordered = sorted(quotes, key=lambda q: q.tenor_years)
    for i in range(1, len(ordered)):
        if ordered[i].tenor_years <= ordered[i - 1].tenor_years:
            raise ValueError("Bootstrap quotes must have strictly increasing tenors")

    tenors: list[float] = []
    dfs: list[float] = []

    for q in ordered:
        t_mat = q.tenor_years
        if q.instrument_type == "deposit":
            df_t = 1.0 / (1.0 + q.rate * t_mat)
            tenors.append(t_mat)
            dfs.append(df_t)
            continue

        # Par swap: sum_{j=1..M} (r / m) * DF(t_j) + DF(t_mat) = 1.0
        freq = q.payment_frequency
        dt = 1.0 / freq
        coupon_dates: list[float] = []
        t_cur = dt
        while t_cur < t_mat - 1e-9:
            coupon_dates.append(t_cur)
            t_cur += dt
        coupon_dates.append(t_mat)

        # Solve DF(t_mat) via bisection so interior dates interpolated up to t_mat match par = 1.0
        lo, hi = 1e-6, 1.5

        def par_swap_error(df_cand: float) -> float:
            trial_tenors = tenors + [t_mat]
            trial_dfs = dfs + [df_cand]
            pv = 0.0
            prev_t = 0.0
            for c_t in coupon_dates:
                tau = c_t - prev_t
                df_c = df_cand if abs(c_t - t_mat) < 1e-9 else _interp_df(c_t, trial_tenors, trial_dfs)
                pv += q.rate * tau * df_c
                prev_t = c_t
            pv += df_cand
            return pv - 1.0

        f_lo = par_swap_error(lo)
        f_hi = par_swap_error(hi)
        if f_lo * f_hi > 0:
            raise ValueError(f"Failed to bracket swap DF at tenor {t_mat}Y")

        for _ in range(80):
            mid = 0.5 * (lo + hi)
            f_mid = par_swap_error(mid)
            if abs(f_mid) <= 1e-13 or (hi - lo) <= 1e-13:
                lo = hi = mid
                break
            if f_mid < 0.0:
                lo = mid
            else:
                hi = mid

        tenors.append(t_mat)
        dfs.append(0.5 * (lo + hi))

    zero_rates = tuple(-math.log(df) / t for t, df in zip(tenors, dfs))
    return ZeroCurve(
        valuation_date=valuation_date,
        tenors_years=tuple(tenors),
        zero_rates=zero_rates,
        interpolation=interpolation,
    )


def verify_bootstrap_par_repricing(
    curve: ZeroCurve,
    quotes: Sequence[BootstrapQuote],
) -> float:
    """Return maximum absolute par-instrument repricing error across all input quotes."""
    max_err = 0.0
    for q in quotes:
        if q.instrument_type == "deposit":
            df = curve.discount_factor(q.tenor_years)
            implied_rate = (1.0 / df - 1.0) / q.tenor_years
            max_err = max(max_err, abs(implied_rate - q.rate))
        else:
            dt = 1.0 / q.payment_frequency
            pv = 0.0
            t_cur = dt
            prev_t = 0.0
            while t_cur < q.tenor_years - 1e-9:
                pv += q.rate * (t_cur - prev_t) * curve.discount_factor(t_cur)
                prev_t = t_cur
                t_cur += dt
            pv += q.rate * (q.tenor_years - prev_t) * curve.discount_factor(q.tenor_years)
            pv += curve.discount_factor(q.tenor_years)
            max_err = max(max_err, abs(pv - 1.0))
    return max_err


def deform_curve_2s10s(
    curve: ZeroCurve,
    short_shift_bps: float,
    long_shift_bps: float,
    pivot_short: float = 2.0,
    pivot_long: float = 10.0,
) -> ZeroCurve:
    """Apply a smooth linear steepener/flattener twist across [pivot_short, pivot_long]."""
    new_rates: list[float] = []
    for t, r in zip(curve.tenors_years, curve.zero_rates):
        if t <= pivot_short:
            bump = short_shift_bps
        elif t >= pivot_long:
            bump = long_shift_bps
        else:
            w = (t - pivot_short) / (pivot_long - pivot_short)
            bump = short_shift_bps + w * (long_shift_bps - short_shift_bps)
        new_rates.append(r + bump * 1e-4)
    return ZeroCurve(
        valuation_date=curve.valuation_date,
        tenors_years=curve.tenors_years,
        zero_rates=tuple(new_rates),
        interpolation=curve.interpolation,
    )
