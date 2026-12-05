"""Market data primitives: zero-coupon curves and reference rate snapshots."""

from __future__ import annotations

import bisect
import math
from dataclasses import dataclass, field
from datetime import date
from typing import Literal


InterpolationMethod = Literal["log_linear_df", "linear_zero"]


@dataclass(frozen=True)
class ZeroCurve:
    """Deterministic zero-coupon yield curve with arbitrage-safe interpolation."""

    valuation_date: date
    tenors_years: tuple[float, ...]
    zero_rates: tuple[float, ...]
    interpolation: InterpolationMethod = "log_linear_df"

    def __post_init__(self) -> None:
        if len(self.tenors_years) != len(self.zero_rates):
            raise ValueError("tenors_years and zero_rates must have equal length")
        if not self.tenors_years:
            raise ValueError("ZeroCurve requires at least one tenor point")
        for i, (t, r) in enumerate(zip(self.tenors_years, self.zero_rates)):
            if not math.isfinite(t) or t < 0.0:
                raise ValueError(f"Invalid tenor at index {i}: {t}")
            if not math.isfinite(r) or r <= -0.95:
                raise ValueError(f"Invalid zero rate at index {i}: {r}")
            if i > 0 and t <= self.tenors_years[i - 1]:
                raise ValueError("tenors_years must be strictly increasing")
        if self.interpolation not in ("log_linear_df", "linear_zero"):
            raise ValueError(f"Unsupported interpolation method: {self.interpolation}")

    def zero_rate(self, t: float) -> float:
        """Continuously compounded annual zero rate at maturity t >= 0."""
        if not math.isfinite(t) or t < 0.0:
            raise ValueError(f"Time t must be finite and non-negative, got {t}")
        if t == 0.0:
            return self.zero_rates[0]

        tenors = self.tenors_years
        rates = self.zero_rates

        if t <= tenors[0]:
            return rates[0]
        if t >= tenors[-1]:
            if self.interpolation == "linear_zero":
                return rates[-1]
            # Flat-forward tail extension from last bucket
            return rates[-1]

        idx = bisect.bisect_right(tenors, t)
        t0, t1 = tenors[idx - 1], tenors[idx]
        r0, r1 = rates[idx - 1], rates[idx]
        w = (t - t0) / (t1 - t0)

        if self.interpolation == "linear_zero":
            return r0 + w * (r1 - r0)

        # log_linear_df: interpolate ln(DF(t)) = -r(t)*t linearly -> constant forward
        ln_df0 = -r0 * t0
        ln_df1 = -r1 * t1
        ln_df = ln_df0 + w * (ln_df1 - ln_df0)
        return -ln_df / t

    def discount_factor(self, t: float, spread_bps: float = 0.0) -> float:
        """Present value factor exp(-(r(t) + spread) * t), strictly positive."""
        if t < 0.0 or not math.isfinite(t):
            raise ValueError(f"Time t must be non-negative and finite, got {t}")
        if not math.isfinite(spread_bps):
            raise ValueError(f"spread_bps must be finite, got {spread_bps}")
        if t == 0.0:
            return 1.0
        r = self.zero_rate(t) + spread_bps * 1e-4
        return math.exp(-r * t)

    def forward_rate(self, t1: float, t2: float) -> float:
        """Continuously compounded forward rate over [t1, t2]."""
        if t2 <= t1 or t1 < 0.0:
            raise ValueError(f"Require 0 <= t1 < t2, got t1={t1}, t2={t2}")
        df1 = self.discount_factor(t1)
        df2 = self.discount_factor(t2)
        return math.log(df1 / df2) / (t2 - t1)

    def shifted(self, parallel_bps: float) -> ZeroCurve:
        """Return a new ZeroCurve shifted in parallel by parallel_bps basis points."""
        shift = parallel_bps * 1e-4
        return ZeroCurve(
            valuation_date=self.valuation_date,
            tenors_years=self.tenors_years,
            zero_rates=tuple(r + shift for r in self.zero_rates),
            interpolation=self.interpolation,
        )


@dataclass(frozen=True)
class MarketSnapshot:
    """Consistent market snapshot containing discount curve and index fixings."""

    valuation_date: date
    discount_curve: ZeroCurve
    reference_index_rates: dict[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.discount_curve.valuation_date != self.valuation_date:
            raise ValueError(
                "MarketSnapshot valuation_date must match discount_curve.valuation_date"
            )
        for idx_name, rate in self.reference_index_rates.items():
            if not math.isfinite(rate):
                raise ValueError(f"Non-finite reference rate for {idx_name}: {rate}")
