"""Price elasticity of demand modeling, issuance clearing, and shock stress grid."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from typing import Optional

from src.conventions import DEFAULT_CALENDAR, BondSpec, HolidayCalendar
from src.pricing import price_bond_from_ytm, solve_ytm


@dataclass(frozen=True)
class DemandTier:
    """Single investor cohort demand curve with reservation price cap."""

    cohort_name: str
    base_quantity: float
    reference_price: float
    price_elasticity: float  # magnitude epsilon >= 0: Q(P) = Q0 * (P / P_ref)^(-epsilon)
    max_price: Optional[float] = None

    def __post_init__(self) -> None:
        if not self.cohort_name.strip():
            raise ValueError("cohort_name must be non-empty")
        if not math.isfinite(self.base_quantity) or self.base_quantity < 0.0:
            raise ValueError(f"Invalid base_quantity: {self.base_quantity}")
        if not math.isfinite(self.reference_price) or self.reference_price <= 0.0:
            raise ValueError(f"Invalid reference_price: {self.reference_price}")
        if not math.isfinite(self.price_elasticity) or self.price_elasticity < 0.0:
            raise ValueError(f"price_elasticity must be >= 0, got {self.price_elasticity}")
        if self.max_price is not None and (
            not math.isfinite(self.max_price) or self.max_price <= 0.0
        ):
            raise ValueError(f"Invalid max_price: {self.max_price}")

    def quantity_at(self, price: float) -> float:
        if not math.isfinite(price) or price <= 0.0:
            raise ValueError(f"price must be positive and finite, got {price}")
        if self.max_price is not None and price > self.max_price:
            return 0.0
        if self.base_quantity == 0.0:
            return 0.0
        return self.base_quantity * math.pow(price / self.reference_price, -self.price_elasticity)

    def d_quantity_d_price(self, price: float) -> float:
        q = self.quantity_at(price)
        if q == 0.0 or self.price_elasticity == 0.0:
            return 0.0
        return -self.price_elasticity * q / price


@dataclass(frozen=True)
class DemandCurve:
    """Aggregate market demand curve composed of one or more investor tiers."""

    tiers: tuple[DemandTier, ...]

    def __post_init__(self) -> None:
        if not self.tiers:
            raise ValueError("DemandCurve requires at least one DemandTier")

    @classmethod
    def isoelastic(
        cls,
        base_quantity: float,
        reference_price: float,
        elasticity: float,
        max_price: Optional[float] = None,
    ) -> DemandCurve:
        return cls(
            tiers=(
                DemandTier(
                    cohort_name="aggregate",
                    base_quantity=base_quantity,
                    reference_price=reference_price,
                    price_elasticity=elasticity,
                    max_price=max_price,
                ),
            )
        )

    def quantity_at(self, price: float) -> float:
        return sum(t.quantity_at(price) for t in self.tiers)

    def point_elasticity(self, price: float) -> float:
        """Signed point price elasticity of demand: (P/Q)*(dQ/dP) <= 0."""
        q = self.quantity_at(price)
        if q <= 0.0:
            return 0.0
        dq_dp = sum(t.d_quantity_d_price(price) for t in self.tiers)
        return (price / q) * dq_dp

    def arc_elasticity(self, price_low: float, price_high: float) -> float:
        """Midpoint arc price elasticity between price_low and price_high."""
        if price_high <= price_low or price_low <= 0.0:
            raise ValueError("Require 0 < price_low < price_high")
        q1 = self.quantity_at(price_low)
        q2 = self.quantity_at(price_high)
        q_mid = 0.5 * (q1 + q2)
        p_mid = 0.5 * (price_low + price_high)
        if q_mid <= 0.0:
            return 0.0
        return ((q2 - q1) / q_mid) / ((price_high - price_low) / p_mid)


@dataclass(frozen=True)
class ShockScenarioResult:
    """Impact of an instantaneous yield shock on bond price, demand, and proceeds."""

    yield_shock_bps: float
    shocked_ytm: float
    shocked_clean_price: float
    shocked_dirty_price: float
    demanded_units: float
    filled_units: float
    fill_ratio: float
    issuer_proceeds: float


@dataclass(frozen=True)
class ElasticityAnalysis:
    """Complete primary clearing and elasticity shock profile for a bond issue."""

    bond_id: str
    supply_units: float
    clearing_clean_price: float
    clearing_dirty_price: float
    clearing_ytm: float
    clearing_proceeds: float
    point_elasticity_at_clearing: float
    arc_elasticity_pm_1pct: float
    bid_to_cover_at_par: float
    revenue_optimal_clean_price: float
    revenue_optimal_proceeds: float
    shock_grid: tuple[ShockScenarioResult, ...]


def clear_bond_issuance(
    spec: BondSpec,
    settlement_date: date,
    supply_units: float,
    demand: DemandCurve,
    *,
    min_clean_price: Optional[float] = None,
    max_clean_price: Optional[float] = None,
    calendar: HolidayCalendar = DEFAULT_CALENDAR,
    reference_rates: Optional[dict[str, float]] = None,
) -> float:
    """Solve the market-clearing clean price where Q(P) matches supply_units."""
    if not math.isfinite(supply_units) or supply_units <= 0.0:
        raise ValueError(f"supply_units must be positive and finite, got {supply_units}")

    # Scale default search bounds relative to bond notional unless explicitly overridden
    notional = float(spec.notional)
    lo = min_clean_price if min_clean_price is not None else 0.1 * notional
    hi = max_clean_price if max_clean_price is not None else 3.0 * notional
    if lo <= 0.0 or hi <= lo:
        raise ValueError(f"Invalid price search bounds [{lo}, {hi}]")

    q_lo = demand.quantity_at(lo)
    q_hi = demand.quantity_at(hi)

    if q_lo < supply_units:
        # Undersubscribed even at floor price: clears at floor price
        return lo
    if q_hi >= supply_units:
        return hi

    for _ in range(90):
        mid = 0.5 * (lo + hi)
        q_mid = demand.quantity_at(mid)
        if abs(q_mid - supply_units) <= 1e-9 * supply_units:
            return mid
        if q_mid >= supply_units:
            lo = mid
        else:
            hi = mid
        if (hi - lo) <= 1e-10:
            break
    # At a reservation-price cliff, prefer lo so fill remains 100% if feasible
    mid = 0.5 * (lo + hi)
    if demand.quantity_at(mid) >= supply_units:
        return mid
    return lo


def analyze_demand_elasticity(
    spec: BondSpec,
    settlement_date: date,
    supply_units: float,
    demand: DemandCurve,
    *,
    shock_bps_grid: tuple[float, ...] = (-200.0, -100.0, -50.0, -25.0, 0.0, 25.0, 50.0, 100.0, 200.0),
    calendar: HolidayCalendar = DEFAULT_CALENDAR,
    reference_rates: Optional[dict[str, float]] = None,
) -> ElasticityAnalysis:
    """Compute clearing price/YTM, local elasticities, optimal revenue price, and shock grid."""
    notional = float(spec.notional)
    clearing_clean = clear_bond_issuance(
        spec,
        settlement_date,
        supply_units,
        demand,
        min_clean_price=0.2 * notional,
        max_clean_price=2.5 * notional,
        calendar=calendar,
        reference_rates=reference_rates,
    )
    clearing_ytm = solve_ytm(
        spec,
        clearing_clean,
        settlement_date,
        is_clean=True,
        calendar=calendar,
        reference_rates=reference_rates,
    )
    _, clearing_dirty, _ = price_bond_from_ytm(
        spec,
        clearing_ytm,
        settlement_date,
        calendar=calendar,
        reference_rates=reference_rates,
    )

    clearing_filled = min(supply_units, demand.quantity_at(clearing_clean))
    clearing_proceeds = clearing_clean * clearing_filled

    pt_elast = demand.point_elasticity(clearing_clean)
    arc_elast = demand.arc_elasticity(0.99 * clearing_clean, 1.01 * clearing_clean)
    bid_to_cover = demand.quantity_at(notional) / supply_units

    # Grid search + local refinement for issuer proceeds max P * min(Q(P), supply_units)
    best_p = clearing_clean
    best_rev = clearing_proceeds
    scan_lo = 0.5 * notional
    scan_hi = 1.6 * notional
    steps = 200
    for i in range(steps + 1):
        p = scan_lo + (scan_hi - scan_lo) * (i / steps)
        rev = p * min(supply_units, demand.quantity_at(p))
        if rev > best_rev:
            best_rev = rev
            best_p = p

    shock_results: list[ShockScenarioResult] = []
    for shock in shock_bps_grid:
        y_shocked = clearing_ytm + shock * 1e-4
        # Keep yield strictly valid for compounding frequency
        m = int(spec.frequency) if int(spec.frequency) > 0 else 1
        if 1.0 + y_shocked / m <= 1e-4:
            continue
        c_p, d_p, _ = price_bond_from_ytm(
            spec,
            y_shocked,
            settlement_date,
            calendar=calendar,
            reference_rates=reference_rates,
        )
        if c_p <= 0.0:
            continue
        q_dem = demand.quantity_at(c_p)
        q_fill = min(supply_units, q_dem)
        shock_results.append(
            ShockScenarioResult(
                yield_shock_bps=shock,
                shocked_ytm=y_shocked,
                shocked_clean_price=c_p,
                shocked_dirty_price=d_p,
                demanded_units=q_dem,
                filled_units=q_fill,
                fill_ratio=q_fill / supply_units,
                issuer_proceeds=c_p * q_fill,
            )
        )

    return ElasticityAnalysis(
        bond_id=spec.bond_id,
        supply_units=supply_units,
        clearing_clean_price=clearing_clean,
        clearing_dirty_price=clearing_dirty,
        clearing_ytm=clearing_ytm,
        clearing_proceeds=clearing_proceeds,
        point_elasticity_at_clearing=pt_elast,
        arc_elasticity_pm_1pct=arc_elast,
        bid_to_cover_at_par=bid_to_cover,
        revenue_optimal_clean_price=best_p,
        revenue_optimal_proceeds=best_rev,
        shock_grid=tuple(shock_results),
    )
