"""Forward horizon carry, roll-down, and scenario total-return predictions."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Optional

from src.conventions import DEFAULT_CALENDAR, BondSpec, HolidayCalendar
from src.market_data import MarketSnapshot
from src.pricing import value_bond
from src.schedule import generate_schedule


@dataclass(frozen=True)
class BondHorizonForecast:
    """Predicted return decomposition for a bond over a forward holding horizon."""

    bond_id: str
    horizon_label: str
    horizon_years: float
    current_dirty_price: float
    projected_base_dirty: float
    coupons_received: float
    carry_return_pct: float
    rolldown_return_pct: float
    total_return_base_pct: float
    total_return_bull_75bp_pct: float
    total_return_bear_75bp_pct: float


@dataclass(frozen=True)
class PortfolioHorizonPoint:
    """Aggregate portfolio projected value trajectory at a future horizon."""

    horizon_label: str
    horizon_years: float
    base_value: float
    bull_75bp_value: float
    bear_75bp_value: float
    cumulative_coupons: float
    expected_return_pct: float


@dataclass(frozen=True)
class ForecastReport:
    """Pre-computed horizon predictions across the portfolio."""

    horizon_trajectory: tuple[PortfolioHorizonPoint, ...]
    bond_1y_forecasts: tuple[BondHorizonForecast, ...]


def _coupons_between(
    spec: BondSpec,
    start_date: date,
    end_date: date,
    calendar: HolidayCalendar,
    reference_rates: dict[str, float],
) -> float:
    sched = generate_schedule(spec, calendar=calendar, reference_rates=reference_rates)
    return sum(
        float(p.total_cash_flow)
        for p in sched
        if start_date < p.payment_date <= end_date
    )


def compute_horizon_forecasts(
    positions: list[tuple[BondSpec, float, float, Optional[float]]],
    market: MarketSnapshot,
    *,
    calendar: HolidayCalendar = DEFAULT_CALENDAR,
    horizons: tuple[tuple[str, float], ...] = (("3M", 0.25), ("6M", 0.5), ("1Y", 1.0), ("2Y", 2.0)),
) -> ForecastReport:
    """Project carry, curve roll-down, and +/-75 bps scenario returns across horizons."""
    base_vals = []
    base_total = 0.0
    for spec, units, z_bps, q_ytm in positions:
        v = value_bond(spec, market, ytm=q_ytm, z_spread_bps=z_bps, calendar=calendar)
        base_vals.append((spec, units, v.z_spread_bps if v.z_spread_bps is not None else z_bps, v))
        base_total += units * v.dirty_price

    trajectory: list[PortfolioHorizonPoint] = [
        PortfolioHorizonPoint(
            horizon_label="Spot (0M)",
            horizon_years=0.0,
            base_value=base_total,
            bull_75bp_value=base_total,
            bear_75bp_value=base_total,
            cumulative_coupons=0.0,
            expected_return_pct=0.0,
        )
    ]

    bond_1y_list: list[BondHorizonForecast] = []

    for label, h_years in horizons:
        h_date = market.valuation_date + timedelta(days=round(365.25 * h_years))
        h_market_base = MarketSnapshot(
            valuation_date=h_date,
            discount_curve=market.discount_curve.shifted(0.0).__class__(
                valuation_date=h_date,
                tenors_years=market.discount_curve.tenors_years,
                zero_rates=market.discount_curve.zero_rates,
                interpolation=market.discount_curve.interpolation,
            ),
            reference_index_rates=market.reference_index_rates,
        )
        h_market_bull = MarketSnapshot(
            valuation_date=h_date,
            discount_curve=h_market_base.discount_curve.shifted(-75.0),
            reference_index_rates=market.reference_index_rates,
        )
        h_market_bear = MarketSnapshot(
            valuation_date=h_date,
            discount_curve=h_market_base.discount_curve.shifted(75.0),
            reference_index_rates=market.reference_index_rates,
        )

        port_base = 0.0
        port_bull = 0.0
        port_bear = 0.0
        port_coupons = 0.0

        for spec, units, eff_z, v_now in base_vals:
            # Cash flows received between now and horizon (plus redemption if matured)
            cf_received = _coupons_between(
                spec,
                v_now.settlement_date,
                h_date,
                calendar,
                market.reference_index_rates,
            )
            port_coupons += units * cf_received

            if spec.maturity_date <= h_date:
                # Matured bond holds cash proceeds with simple reinvestment at short rate
                short_r = market.discount_curve.zero_rate(0.25)
                rem_t = max(0.0, (h_date - spec.maturity_date).days / 365.0)
                terminal_val = cf_received * (1.0 + short_r * rem_t)
                p_base = terminal_val
                p_bull = terminal_val
                p_bear = terminal_val
                roll_pct = ((float(spec.notional) - v_now.dirty_price) / v_now.dirty_price) * 100.0
                carry_pct = (cf_received - float(spec.notional)) / v_now.dirty_price * 100.0
            else:
                v_base = value_bond(
                    spec, h_market_base, z_spread_bps=eff_z, calendar=calendar, settlement_date=h_date
                )
                v_bull = value_bond(
                    spec, h_market_bull, z_spread_bps=eff_z, calendar=calendar, settlement_date=h_date
                )
                v_bear = value_bond(
                    spec, h_market_bear, z_spread_bps=eff_z, calendar=calendar, settlement_date=h_date
                )
                p_base = v_base.dirty_price + cf_received
                p_bull = v_bull.dirty_price + cf_received
                p_bear = v_bear.dirty_price + cf_received

                # Carry = accrued + coupons relative to today's dirty; Roll-down = residual clean appreciation
                carry_pct = ((v_base.accrued_interest + cf_received - v_now.accrued_interest) / v_now.dirty_price) * 100.0
                roll_pct = ((v_base.clean_price - v_now.clean_price) / v_now.dirty_price) * 100.0

            port_base += units * p_base
            port_bull += units * p_bull
            port_bear += units * p_bear

            if label == "1Y":
                tot_base_pct = ((p_base - v_now.dirty_price) / v_now.dirty_price) * 100.0
                tot_bull_pct = ((p_bull - v_now.dirty_price) / v_now.dirty_price) * 100.0
                tot_bear_pct = ((p_bear - v_now.dirty_price) / v_now.dirty_price) * 100.0
                bond_1y_list.append(
                    BondHorizonForecast(
                        bond_id=spec.bond_id,
                        horizon_label=label,
                        horizon_years=h_years,
                        current_dirty_price=v_now.dirty_price,
                        projected_base_dirty=p_base,
                        coupons_received=cf_received,
                        carry_return_pct=carry_pct,
                        rolldown_return_pct=roll_pct,
                        total_return_base_pct=tot_base_pct,
                        total_return_bull_75bp_pct=tot_bull_pct,
                        total_return_bear_75bp_pct=tot_bear_pct,
                    )
                )

        exp_ret = ((port_base - base_total) / base_total * 100.0) if base_total > 0 else 0.0
        trajectory.append(
            PortfolioHorizonPoint(
                horizon_label=label,
                horizon_years=h_years,
                base_value=port_base,
                bull_75bp_value=port_bull,
                bear_75bp_value=port_bear,
                cumulative_coupons=port_coupons,
                expected_return_pct=exp_ret,
            )
        )

    return ForecastReport(
        horizon_trajectory=tuple(trajectory),
        bond_1y_forecasts=tuple(bond_1y_list),
    )
