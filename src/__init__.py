"""High-precision deterministic bond pricing, OAS lattice, and demand elasticity engine."""

from src.bootstrap import (
    BootstrapQuote,
    bootstrap_zero_curve,
    deform_curve_2s10s,
    verify_bootstrap_par_repricing,
)
from src.conventions import (
    AmortizationStep,
    BondSpec,
    BusinessDayConvention,
    CallPutStep,
    DayCountConvention,
    Frequency,
    HolidayCalendar,
    StepCoupon,
    StubType,
)
from src.day_count import year_fraction, year_fraction_float
from src.elasticity import (
    DemandCurve,
    DemandTier,
    ElasticityAnalysis,
    analyze_demand_elasticity,
    clear_bond_issuance,
)
from src.market_data import MarketSnapshot, ZeroCurve
from src.oas_tree import OASValuation, ShortRateLattice, build_bdt_tree, price_bond_oas_tree
from src.pricing import (
    BondValuation,
    price_bond_from_curve,
    price_bond_from_ytm,
    solve_ytm,
    solve_z_spread_bps,
    value_bond,
)
from src.risk import (
    KeyRateProfile,
    PortfolioRiskReport,
    analyze_portfolio_risk,
    compute_key_rate_durations,
)
from src.schedule import CashFlowPeriod, accrued_interest, generate_schedule

__all__ = [
    "AmortizationStep",
    "BondSpec",
    "BondValuation",
    "BootstrapQuote",
    "BusinessDayConvention",
    "CallPutStep",
    "CashFlowPeriod",
    "DayCountConvention",
    "DemandCurve",
    "DemandTier",
    "ElasticityAnalysis",
    "Frequency",
    "HolidayCalendar",
    "KeyRateProfile",
    "MarketSnapshot",
    "OASValuation",
    "PortfolioRiskReport",
    "ShortRateLattice",
    "StepCoupon",
    "StubType",
    "ZeroCurve",
    "accrued_interest",
    "analyze_demand_elasticity",
    "analyze_portfolio_risk",
    "bootstrap_zero_curve",
    "build_bdt_tree",
    "clear_bond_issuance",
    "compute_key_rate_durations",
    "deform_curve_2s10s",
    "generate_schedule",
    "price_bond_from_curve",
    "price_bond_from_ytm",
    "price_bond_oas_tree",
    "solve_ytm",
    "solve_z_spread_bps",
    "value_bond",
    "verify_bootstrap_par_repricing",
    "year_fraction",
    "year_fraction_float",
]
