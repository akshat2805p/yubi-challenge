"""Key-Rate Durations (KRDs) and multi-scenario portfolio stress testing."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Optional

from src.bootstrap import deform_curve_2s10s
from src.conventions import DEFAULT_CALENDAR, BondSpec, HolidayCalendar
from src.market_data import MarketSnapshot, ZeroCurve
from src.pricing import BondValuation, price_bond_from_curve, value_bond
from src.schedule import generate_schedule


DEFAULT_KRD_TENORS: tuple[float, ...] = (0.5, 1.0, 2.0, 5.0, 7.0, 10.0, 20.0, 30.0)


@dataclass(frozen=True)
class KeyRateProfile:
    """Partial key-rate duration and DV01 breakdown across standard curve vertices."""

    bond_id: str
    tenors_years: tuple[float, ...]
    krd_by_tenor: tuple[float, ...]
    krd_sum: float
    parallel_effective_duration: float
    dv01_by_tenor: tuple[float, ...]


@dataclass(frozen=True)
class StressScenarioOutcome:
    """Portfolio P&L and risk impact under a macro curve or credit spread shock."""

    scenario_name: str
    total_dirty_value: float
    pnl_absolute: float
    pnl_pct: float
    portfolio_dv01: float


@dataclass(frozen=True)
class PortfolioRiskReport:
    """Aggregated portfolio valuation, KRD ladder, and macro stress matrix."""

    valuation_date: date
    total_market_value: float
    total_clean_value: float
    total_accrued: float
    weighted_ytm: float
    portfolio_modified_duration: float
    portfolio_convexity: float
    total_dv01: float
    krd_tenors: tuple[float, ...]
    portfolio_krd_ladder: tuple[float, ...]
    portfolio_krd_dv01_ladder: tuple[float, ...]
    stress_scenarios: tuple[StressScenarioOutcome, ...]


def _tent_weight(t: float, idx: int, vertices: tuple[float, ...]) -> float:
    """Piecewise-linear tent weight summing to 1.0 across all vertices at every t >= 0."""
    k = vertices[idx]
    if idx == 0:
        if t <= k:
            return 1.0
        nxt = vertices[1]
        return max(0.0, (nxt - t) / (nxt - k)) if t < nxt else 0.0
    if idx == len(vertices) - 1:
        if t >= k:
            return 1.0
        prev = vertices[-2]
        return max(0.0, (t - prev) / (k - prev)) if t > prev else 0.0

    prev, nxt = vertices[idx - 1], vertices[idx + 1]
    if t <= prev or t >= nxt:
        return 0.0
    if t <= k:
        return (t - prev) / (k - prev)
    return (nxt - t) / (nxt - k)


def _perturbed_krd_curve(
    curve: ZeroCurve,
    vertex_idx: int,
    vertices: tuple[float, ...],
    bump_bps: float,
) -> ZeroCurve:
    """Apply localized tent-shaped bump around vertices[vertex_idx] across dense curve grid."""
    # Evaluate on union of curve tenors and KRD vertices so narrow tents are captured exactly
    all_t = sorted(set(curve.tenors_years) | set(vertices))
    new_rates: list[float] = []
    for t in all_t:
        w = _tent_weight(t, vertex_idx, vertices)
        new_rates.append(curve.zero_rate(t) + w * bump_bps * 1e-4)
    return ZeroCurve(
        valuation_date=curve.valuation_date,
        tenors_years=tuple(all_t),
        zero_rates=tuple(new_rates),
        interpolation=curve.interpolation,
    )


def compute_key_rate_durations(
    spec: BondSpec,
    market: MarketSnapshot,
    *,
    z_spread_bps: float = 0.0,
    tenors_years: tuple[float, ...] = DEFAULT_KRD_TENORS,
    bump_bps: float = 1.0,
    calendar: HolidayCalendar = DEFAULT_CALENDAR,
    settlement_date: Optional[date] = None,
) -> KeyRateProfile:
    """Compute partial key-rate durations satisfying sum(KRD_k) == Effective Duration."""
    settle = (
        settlement_date
        if settlement_date is not None
        else calendar.add_business_days(market.valuation_date, spec.settlement_days)
    )
    if settle < spec.issue_date:
        settle = spec.issue_date

    sched = generate_schedule(spec, calendar=calendar, reference_rates=market.reference_index_rates)
    _, base_dirty, _ = price_bond_from_curve(
        spec,
        market.discount_curve,
        settle,
        z_spread_bps=z_spread_bps,
        schedule=sched,
        calendar=calendar,
        reference_rates=market.reference_index_rates,
    )

    dy = bump_bps * 1e-4
    # Parallel effective duration on the same union grid
    _, p_up_all, _ = price_bond_from_curve(
        spec, market.discount_curve.shifted(bump_bps), settle, z_spread_bps=z_spread_bps,
        schedule=sched, calendar=calendar, reference_rates=market.reference_index_rates,
    )
    _, p_dn_all, _ = price_bond_from_curve(
        spec, market.discount_curve.shifted(-bump_bps), settle, z_spread_bps=z_spread_bps,
        schedule=sched, calendar=calendar, reference_rates=market.reference_index_rates,
    )
    eff_dur = (p_dn_all - p_up_all) / (2.0 * base_dirty * dy)

    krds: list[float] = []
    dv01s: list[float] = []
    for idx in range(len(tenors_years)):
        c_up = _perturbed_krd_curve(market.discount_curve, idx, tenors_years, bump_bps)
        c_dn = _perturbed_krd_curve(market.discount_curve, idx, tenors_years, -bump_bps)
        _, p_up, _ = price_bond_from_curve(
            spec, c_up, settle, z_spread_bps=z_spread_bps, schedule=sched,
            calendar=calendar, reference_rates=market.reference_index_rates,
        )
        _, p_dn, _ = price_bond_from_curve(
            spec, c_dn, settle, z_spread_bps=z_spread_bps, schedule=sched,
            calendar=calendar, reference_rates=market.reference_index_rates,
        )
        krd = (p_dn - p_up) / (2.0 * base_dirty * dy)
        krds.append(krd)
        dv01s.append(base_dirty * krd * 1e-4)

    return KeyRateProfile(
        bond_id=spec.bond_id,
        tenors_years=tenors_years,
        krd_by_tenor=tuple(krds),
        krd_sum=sum(krds),
        parallel_effective_duration=eff_dur,
        dv01_by_tenor=tuple(dv01s),
    )


def analyze_portfolio_risk(
    positions: list[tuple[BondSpec, float, float, Optional[float]]],  # (spec, units, z_spread_bps, quote_ytm)
    market: MarketSnapshot,
    *,
    calendar: HolidayCalendar = DEFAULT_CALENDAR,
    tenors_years: tuple[float, ...] = DEFAULT_KRD_TENORS,
) -> tuple[list[BondValuation], list[KeyRateProfile], PortfolioRiskReport]:
    """Aggregate valuations, KRD ladder, and macro scenario P&L across a portfolio."""
    valuations: list[BondValuation] = []
    krd_profiles: list[KeyRateProfile] = []

    total_dirty = 0.0
    total_clean = 0.0
    total_accrued = 0.0
    total_dv01 = 0.0
    weighted_dur_num = 0.0
    weighted_conv_num = 0.0
    weighted_ytm_num = 0.0
    agg_krd_dv01 = [0.0] * len(tenors_years)

    for spec, units, z_bps, q_ytm in positions:
        val = value_bond(
            spec,
            market,
            ytm=q_ytm,
            z_spread_bps=z_bps,
            calendar=calendar,
            verify_decimal_parity=True,
        )
        eff_z = val.z_spread_bps if val.z_spread_bps is not None else z_bps
        krd = compute_key_rate_durations(
            spec,
            market,
            z_spread_bps=eff_z,
            tenors_years=tenors_years,
            calendar=calendar,
            settlement_date=val.settlement_date,
        )
        valuations.append(val)
        krd_profiles.append(krd)

        pos_dirty = units * val.dirty_price
        pos_clean = units * val.clean_price
        pos_accr = units * val.accrued_interest
        pos_dv01 = units * val.dv01

        total_dirty += pos_dirty
        total_clean += pos_clean
        total_accrued += pos_accr
        total_dv01 += pos_dv01
        weighted_dur_num += pos_dirty * val.modified_duration
        weighted_conv_num += pos_dirty * val.convexity
        weighted_ytm_num += pos_dv01 * val.ytm

        for k_idx, k_dv01 in enumerate(krd.dv01_by_tenor):
            agg_krd_dv01[k_idx] += units * k_dv01

    port_mod_dur = weighted_dur_num / total_dirty if total_dirty > 0 else 0.0
    port_conv = weighted_conv_num / total_dirty if total_dirty > 0 else 0.0
    port_ytm = weighted_ytm_num / total_dv01 if total_dv01 > 0 else 0.0
    port_krd_ladder = tuple(
        (dv / 1e-4) / total_dirty if total_dirty > 0 else 0.0 for dv in agg_krd_dv01
    )

    # 7 Macro Stress Scenarios
    scenarios_def: list[tuple[str, ZeroCurve, float]] = [
        ("Base (0 bps)", market.discount_curve, 0.0),
        ("Parallel -100 bps", market.discount_curve.shifted(-100.0), 0.0),
        ("Parallel +100 bps", market.discount_curve.shifted(100.0), 0.0),
        ("Parallel +200 bps", market.discount_curve.shifted(200.0), 0.0),
        ("2s10s Bear Steepener (0/+100)", deform_curve_2s10s(market.discount_curve, 0.0, 100.0), 0.0),
        ("2s10s Bull Flattener (-75/+15)", deform_curve_2s10s(market.discount_curve, -75.0, 15.0), 0.0),
        ("Credit Spread Shock (+150 bps)", market.discount_curve, 150.0),
    ]

    stress_outcomes: list[StressScenarioOutcome] = []
    for name, s_curve, extra_z in scenarios_def:
        s_mkt = MarketSnapshot(
            valuation_date=market.valuation_date,
            discount_curve=s_curve,
            reference_index_rates=market.reference_index_rates,
        )
        s_dirty_sum = 0.0
        s_dv01_sum = 0.0
        for (spec, units, z_bps, q_ytm), base_val in zip(positions, valuations):
            eff_z = (base_val.z_spread_bps if base_val.z_spread_bps is not None else z_bps) + extra_z
            s_val = value_bond(spec, s_mkt, z_spread_bps=eff_z, calendar=calendar)
            s_dirty_sum += units * s_val.dirty_price
            s_dv01_sum += units * s_val.dv01

        pnl = s_dirty_sum - total_dirty
        stress_outcomes.append(
            StressScenarioOutcome(
                scenario_name=name,
                total_dirty_value=s_dirty_sum,
                pnl_absolute=pnl,
                pnl_pct=(pnl / total_dirty * 100.0) if total_dirty > 0 else 0.0,
                portfolio_dv01=s_dv01_sum,
            )
        )

    report = PortfolioRiskReport(
        valuation_date=market.valuation_date,
        total_market_value=total_dirty,
        total_clean_value=total_clean,
        total_accrued=total_accrued,
        weighted_ytm=port_ytm,
        portfolio_modified_duration=port_mod_dur,
        portfolio_convexity=port_conv,
        total_dv01=total_dv01,
        krd_tenors=tenors_years,
        portfolio_krd_ladder=port_krd_ladder,
        portfolio_krd_dv01_ladder=tuple(agg_krd_dv01),
        stress_scenarios=tuple(stress_outcomes),
    )
    return valuations, krd_profiles, report
