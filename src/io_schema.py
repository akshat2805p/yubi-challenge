"""JSON serialization, curve bootstrap loading, and strict input validation."""

from __future__ import annotations

import csv
import io
import json
from dataclasses import asdict
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from src.bootstrap import BootstrapQuote, bootstrap_zero_curve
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
from src.elasticity import DemandCurve, DemandTier
from src.market_data import MarketSnapshot, ZeroCurve


def _parse_date(val: str) -> date:
    return date.fromisoformat(val)


def load_market_snapshot(path: str | Path) -> tuple[MarketSnapshot, HolidayCalendar]:
    """Load or bootstrap ZeroCurve, reference index fixings, and holiday calendar."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    val_date = _parse_date(raw["valuation_date"])
    interp = raw.get("interpolation", "log_linear_df")

    if "bootstrap_quotes" in raw and raw["bootstrap_quotes"]:
        quotes = [
            BootstrapQuote(
                instrument_type=q["instrument_type"],
                tenor_years=float(q["tenor_years"]),
                rate=float(q["rate"]),
                payment_frequency=int(q.get("payment_frequency", 2)),
            )
            for q in raw["bootstrap_quotes"]
        ]
        curve = bootstrap_zero_curve(val_date, quotes, interpolation=interp)
    else:
        curve = ZeroCurve(
            valuation_date=val_date,
            tenors_years=tuple(float(t) for t in raw["tenors_years"]),
            zero_rates=tuple(float(r) for r in raw["zero_rates"]),
            interpolation=interp,
        )

    ref_rates = {k: float(v) for k, v in raw.get("reference_index_rates", {}).items()}
    holidays = [_parse_date(h) for h in raw.get("holidays", [])]
    return MarketSnapshot(val_date, curve, ref_rates), HolidayCalendar(holidays)


def parse_bond_spec(item: dict[str, Any]) -> BondSpec:
    """Parse and validate a single BondSpec dictionary."""
    steps = tuple(
        StepCoupon(effective_date=_parse_date(s["effective_date"]), rate=Decimal(str(s["rate"])))
        for s in item.get("step_schedule", [])
    )
    amorts = tuple(
        AmortizationStep(
            payment_date=_parse_date(a["payment_date"]),
            principal_fraction=Decimal(str(a["principal_fraction"])),
        )
        for a in item.get("amortization_schedule", [])
    )
    calls = tuple(
        CallPutStep(
            exercise_date=_parse_date(c["exercise_date"]),
            clean_strike=Decimal(str(c["clean_strike"])),
        )
        for c in item.get("call_schedule", [])
    )
    puts = tuple(
        CallPutStep(
            exercise_date=_parse_date(p["exercise_date"]),
            clean_strike=Decimal(str(p["clean_strike"])),
        )
        for p in item.get("put_schedule", [])
    )

    freq_raw = item.get("frequency", 2)
    freq = (
        Frequency(int(freq_raw))
        if isinstance(freq_raw, (int, str)) and str(freq_raw).isdigit()
        else Frequency[str(freq_raw).upper()]
    )

    return BondSpec(
        bond_id=str(item["bond_id"]),
        issue_date=_parse_date(item["issue_date"]),
        maturity_date=_parse_date(item["maturity_date"]),
        coupon_rate=Decimal(str(item["coupon_rate"])),
        notional=Decimal(str(item.get("notional", "1000"))),
        frequency=freq,
        day_count=DayCountConvention(item.get("day_count", "ACT/ACT_ICMA")),
        bdc=BusinessDayConvention(item.get("bdc", "MODIFIED_FOLLOWING")),
        settlement_days=int(item.get("settlement_days", 2)),
        end_of_month=bool(item.get("end_of_month", True)),
        stub_type=StubType(item.get("stub_type", "NONE")),
        first_coupon_date=_parse_date(item["first_coupon_date"])
        if item.get("first_coupon_date")
        else None,
        penultimate_coupon_date=_parse_date(item["penultimate_coupon_date"])
        if item.get("penultimate_coupon_date")
        else None,
        step_schedule=steps,
        amortization_schedule=amorts,
        is_floating=bool(item.get("is_floating", False)),
        reference_index=str(item.get("reference_index", "SOFR")),
        floating_spread_bps=Decimal(str(item.get("floating_spread_bps", "0"))),
        rate_floor=Decimal(str(item["rate_floor"])) if item.get("rate_floor") is not None else None,
        rate_cap=Decimal(str(item["rate_cap"])) if item.get("rate_cap") is not None else None,
        call_schedule=calls,
        put_schedule=puts,
    )


def load_portfolio_bundle(
    path: str | Path,
) -> tuple[
    list[tuple[BondSpec, float, float, float | None]],
    dict[str, tuple[float, DemandCurve]],
]:
    """Load bonds (spec, position_units, z_spread_bps, quote_ytm) and demand books."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    bonds: list[tuple[BondSpec, float, float, float | None]] = []
    demand_books: dict[str, tuple[float, DemandCurve]] = {}

    for item in raw["bonds"]:
        spec = parse_bond_spec(item)
        units = float(item.get("position_units", 100.0))
        z_bps = float(item.get("z_spread_bps", 0.0))
        q_ytm = float(item["quote_ytm"]) if item.get("quote_ytm") is not None else None
        bonds.append((spec, units, z_bps, q_ytm))

        if "demand_book" in item and item["demand_book"] is not None:
            db = item["demand_book"]
            tiers = tuple(
                DemandTier(
                    cohort_name=str(t["cohort_name"]),
                    base_quantity=float(t["base_quantity"]),
                    reference_price=float(t["reference_price"]),
                    price_elasticity=float(t["price_elasticity"]),
                    max_price=float(t["max_price"]) if t.get("max_price") is not None else None,
                )
                for t in db["tiers"]
            )
            demand_books[spec.bond_id] = (float(db["supply_units"]), DemandCurve(tiers))

    return bonds, demand_books


def parse_csv_portfolio(csv_text: str) -> list[dict[str, Any]]:
    """Parse single-bond or multi-bond CSV upload into normalized bond dictionaries."""
    reader = csv.DictReader(io.StringIO(csv_text.strip()))
    if not reader.fieldnames:
        raise ValueError("CSV file is empty or missing header row")

    items: list[dict[str, Any]] = []
    for idx, row in enumerate(reader, start=1):
        clean = {k.strip().lower(): (v.strip() if v is not None else "") for k, v in row.items() if k}
        if not clean.get("bond_id"):
            clean["bond_id"] = f"CSV-BOND-{idx:03d}"
        if not clean.get("issue_date") or not clean.get("maturity_date"):
            raise ValueError(f"Row {idx}: issue_date and maturity_date are required")

        # Accept coupon as either decimal (0.075) or percent (7.5 if > 1)
        raw_cpn = float(clean.get("coupon_rate", "0"))
        cpn_dec = raw_cpn / 100.0 if raw_cpn > 1.0 else raw_cpn

        item: dict[str, Any] = {
            "bond_id": clean["bond_id"],
            "issue_date": clean["issue_date"],
            "maturity_date": clean["maturity_date"],
            "coupon_rate": str(cpn_dec),
            "notional": clean.get("notional") or clean.get("face_value") or "1000",
            "frequency": int(clean.get("frequency") or 2),
            "day_count": clean.get("day_count") or "ACT/ACT_ICMA",
            "bdc": clean.get("bdc") or "MODIFIED_FOLLOWING",
            "stub_type": clean.get("stub_type") or "NONE",
            "position_units": float(clean.get("position_units") or 1000.0),
            "z_spread_bps": float(clean.get("z_spread_bps") or 0.0),
        }
        if clean.get("quote_ytm"):
            qy = float(clean["quote_ytm"])
            item["quote_ytm"] = qy / 100.0 if qy > 1.0 else qy
        if clean.get("call_date") and clean.get("call_strike"):
            item["call_schedule"] = [
                {"exercise_date": clean["call_date"], "clean_strike": clean["call_strike"]}
            ]
        items.append(item)

    if not items:
        raise ValueError("CSV contained no bond rows")
    return items


def to_json_compatible(obj: Any) -> Any:
    """Recursively convert dataclasses, dates, and Decimals to JSON-ready structures."""
    if hasattr(obj, "__dataclass_fields__"):
        return {k: to_json_compatible(v) for k, v in asdict(obj).items()}
    if isinstance(obj, date):
        return obj.isoformat()
    if isinstance(obj, Decimal):
        return float(obj)
    if isinstance(obj, (list, tuple)):
        return [to_json_compatible(x) for x in obj]
    if isinstance(obj, dict):
        return {str(k): to_json_compatible(v) for k, v in obj.items()}
    return obj
