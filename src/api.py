"""Production FastAPI server for YieldForge with SQLite User Auth & Per-User Workspaces."""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Literal, Optional

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from src.auth import AuthStore, UserProfile
from src.benchmark import BenchmarkReport, run_benchmark
from src.bootstrap import (
    BootstrapQuote,
    bootstrap_zero_curve,
    deform_curve_2s10s,
    verify_bootstrap_par_repricing,
)
from src.conventions import BondSpec, DayCountConvention, Frequency, HolidayCalendar
from src.day_count import year_fraction
from src.elasticity import DemandCurve, DemandTier, analyze_demand_elasticity
from src.forecast import compute_horizon_forecasts
from src.invariants import run_live_invariants
from src.io_schema import (
    load_market_snapshot,
    load_portfolio_bundle,
    parse_bond_spec,
    parse_csv_portfolio,
    to_json_compatible,
)
from src.market_data import MarketSnapshot
from src.oas_tree import price_bond_oas_tree
from src.pricing import price_bond_from_ytm, solve_ytm, value_bond
from src.risk import analyze_portfolio_risk
from src.schedule import generate_schedule

REPO_ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = Path(__file__).resolve().parent / "web"


class SignupRequest(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=80)
    email: str = Field(..., min_length=5, max_length=120)
    password: str = Field(..., min_length=6, max_length=128)
    role: str = Field("Portfolio Manager", max_length=60)
    organization: str = Field("Fixed Income Desk", max_length=80)


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=120)
    password: str = Field(..., min_length=1, max_length=128)


class ProfileUpdateRequest(BaseModel):
    full_name: Optional[str] = Field(None, min_length=2, max_length=80)
    role: Optional[str] = Field(None, max_length=60)
    organization: Optional[str] = Field(None, max_length=80)


class QuoteInput(BaseModel):
    instrument_type: str = Field(..., pattern="^(deposit|swap)$")
    tenor_years: float = Field(..., gt=0.0, le=100.0)
    rate: float = Field(..., gt=-0.5, lt=2.0)
    payment_frequency: int = Field(2, ge=1, le=12)


class BootstrapRequest(BaseModel):
    quotes: list[QuoteInput]
    interpolation: str = Field("log_linear_df", pattern="^(log_linear_df|linear_zero)$")


class AddBondRequest(BaseModel):
    bond: dict[str, Any]
    position_units: float = Field(1000.0, gt=0.0)
    z_spread_bps: float = 0.0
    quote_ytm: Optional[float] = None
    pricing_mode: Literal["curve", "ytm", "inverse"] = "curve"
    target_price: Optional[float] = Field(None, gt=0.0)
    target_is_clean: bool = True
    settlement_date: Optional[str] = None


class TierInput(BaseModel):
    cohort_name: str = Field(..., min_length=1)
    base_quantity: float = Field(..., ge=0.0)
    reference_price: float = Field(..., gt=0.0)
    price_elasticity: float = Field(..., ge=0.0)
    max_price: Optional[float] = Field(None, gt=0.0)


class ElasticityRequest(BaseModel):
    bond_id: str
    supply_units: float = Field(..., gt=0.0)
    tiers: list[TierInput] = Field(..., min_length=1)


class PortfolioUploadRequest(BaseModel):
    bonds: list[dict[str, Any]]


class CsvUploadRequest(BaseModel):
    csv_text: str = Field(..., min_length=1)


@dataclass
class EngineState:
    market: MarketSnapshot
    calendar: HolidayCalendar
    quotes: list[BootstrapQuote]
    bootstrap_err: float
    bonds: list[tuple[BondSpec, float, float, Optional[float]]]
    demand_books: dict[str, tuple[float, DemandCurve]]
    last_benchmark: Optional[BenchmarkReport] = None


def _build_discounted_schedule(
    spec: BondSpec,
    market: MarketSnapshot,
    calendar: HolidayCalendar,
    settlement_date: date,
    *,
    z_spread_bps: float = 0.0,
    quote_ytm: Optional[float] = None,
) -> list[dict[str, Any]]:
    sched = generate_schedule(
        spec,
        calendar=calendar,
        reference_rates=market.reference_index_rates,
    )
    rows: list[dict[str, Any]] = []
    comp_freq = int(spec.frequency) if spec.frequency != Frequency.ZERO else 1
    u_acc = 0.0

    for p in sched:
        is_future = p.payment_date > settlement_date
        if not is_future:
            df = 0.0
            pv = 0.0
        elif quote_ytm is not None:
            if spec.frequency == Frequency.ZERO:
                u_acc = float(
                    year_fraction(
                        settlement_date,
                        p.accrual_end,
                        spec.day_count,
                        frequency=Frequency.ANNUAL,
                        ref_start=p.ref_start,
                        ref_end=p.ref_end,
                    )
                )
            elif u_acc == 0.0:
                u_acc = (
                    float(
                        year_fraction(
                            settlement_date,
                            p.accrual_end,
                            spec.day_count,
                            frequency=spec.frequency,
                            ref_start=p.ref_start,
                            ref_end=p.ref_end,
                        )
                    )
                    * comp_freq
                )
            else:
                u_acc += float(p.day_count_fraction) * comp_freq
            df = pow(1.0 + quote_ytm / comp_freq, -u_acc)
            pv = float(p.total_cash_flow) * df
        else:
            t_y = (p.payment_date - settlement_date).days / 365.0
            df = market.discount_curve.discount_factor(t_y, spread_bps=z_spread_bps)
            pv = float(p.total_cash_flow) * df

        item = to_json_compatible(p)
        item["is_future"] = is_future
        item["discount_factor"] = df
        item["present_value"] = pv
        rows.append(item)
    return rows


def _load_initial_state(portfolio_path: Path, curve_path: Path) -> EngineState:
    raw_curve = json.loads(curve_path.read_text(encoding="utf-8"))
    quotes = [
        BootstrapQuote(
            instrument_type=q["instrument_type"],
            tenor_years=float(q["tenor_years"]),
            rate=float(q["rate"]),
            payment_frequency=int(q.get("payment_frequency", 2)),
        )
        for q in raw_curve.get("bootstrap_quotes", [])
    ]
    market, calendar = load_market_snapshot(curve_path)
    err = verify_bootstrap_par_repricing(market.discount_curve, quotes) if quotes else 0.0
    bonds, demand_books = load_portfolio_bundle(portfolio_path)
    return EngineState(
        market=market,
        calendar=calendar,
        quotes=quotes,
        bootstrap_err=err,
        bonds=bonds,
        demand_books=demand_books,
        last_benchmark=None,
    )


def _serialize_engine_state(state: EngineState) -> str:
    bonds_json = []
    for spec, units, z_bps, q_ytm in state.bonds:
        b_dict = to_json_compatible(spec)
        b_dict["frequency"] = int(spec.frequency)
        b_dict["day_count"] = spec.day_count.value
        b_dict["bdc"] = spec.bdc.value
        b_dict["stub_type"] = spec.stub_type.value
        b_dict["position_units"] = units
        b_dict["z_spread_bps"] = z_bps
        b_dict["quote_ytm"] = q_ytm
        if spec.bond_id in state.demand_books:
            sup, dc = state.demand_books[spec.bond_id]
            b_dict["demand_book"] = {
                "supply_units": sup,
                "tiers": to_json_compatible(dc.tiers),
            }
        bonds_json.append(b_dict)

    return json.dumps(
        {
            "interpolation": state.market.discount_curve.interpolation,
            "quotes": to_json_compatible(state.quotes),
            "bonds": bonds_json,
        }
    )


def _deserialize_engine_state(
    raw_json: str, base_portfolio_path: Path, base_curve_path: Path
) -> EngineState:
    base = _load_initial_state(base_portfolio_path, base_curve_path)
    data = json.loads(raw_json)
    quotes = [
        BootstrapQuote(
            instrument_type=q["instrument_type"],
            tenor_years=float(q["tenor_years"]),
            rate=float(q["rate"]),
            payment_frequency=int(q.get("payment_frequency", 2)),
        )
        for q in data.get("quotes", [])
    ]
    if quotes:
        curve = bootstrap_zero_curve(
            base.market.valuation_date,
            quotes,
            interpolation=data.get("interpolation", "log_linear_df"),
        )
        err = verify_bootstrap_par_repricing(curve, quotes)
        base.market = MarketSnapshot(
            valuation_date=base.market.valuation_date,
            discount_curve=curve,
            reference_index_rates=base.market.reference_index_rates,
        )
        base.quotes = quotes
        base.bootstrap_err = err

    parsed_bonds: list[tuple[BondSpec, float, float, Optional[float]]] = []
    parsed_books: dict[str, tuple[float, DemandCurve]] = {}
    for item in data.get("bonds", []):
        spec = parse_bond_spec(item)
        units = float(item.get("position_units", 100.0))
        z_bps = float(item.get("z_spread_bps", 0.0))
        q_ytm = float(item["quote_ytm"]) if item.get("quote_ytm") is not None else None
        parsed_bonds.append((spec, units, z_bps, q_ytm))
        if item.get("demand_book"):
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
            parsed_books[spec.bond_id] = (float(db["supply_units"]), DemandCurve(tiers))

    if parsed_bonds:
        base.bonds = parsed_bonds
        base.demand_books = parsed_books
    return base


def _compute_full_state_payload(
    state: EngineState,
    *,
    sigma: float = 0.15,
    user: Optional[UserProfile] = None,
) -> dict[str, Any]:
    valuations, krd_profiles, port_risk = analyze_portfolio_risk(
        state.bonds, state.market, calendar=state.calendar
    )
    forecasts = compute_horizon_forecasts(state.bonds, state.market, calendar=state.calendar)
    invariants = run_live_invariants(state.bonds, state.market, state.calendar)

    oas_valuations = []
    oas_convexity_curve = []
    first_callable = None
    first_callable_z = 0.0

    for spec, _units, z_bps, _q_ytm in state.bonds:
        if spec.call_schedule or spec.put_schedule:
            oas_res = price_bond_oas_tree(
                spec,
                state.market,
                oas_bps=z_bps,
                sigma=sigma,
                steps=60,
                calendar=state.calendar,
            )
            oas_valuations.append(oas_res)
            if spec.call_schedule and first_callable is None:
                first_callable = spec
                first_callable_z = z_bps

    if first_callable is not None:
        for sbps in (-250.0, -200.0, -150.0, -100.0, -50.0, 0.0, 50.0, 100.0, 150.0, 200.0, 250.0):
            s_mkt = MarketSnapshot(
                state.market.valuation_date,
                state.market.discount_curve.shifted(sbps),
                state.market.reference_index_rates,
            )
            ov = price_bond_oas_tree(
                first_callable,
                s_mkt,
                oas_bps=first_callable_z,
                sigma=sigma,
                steps=48,
                calendar=state.calendar,
            )
            oas_convexity_curve.append(
                {
                    "shock_bps": sbps,
                    "straight_price": ov.straight_dirty_price,
                    "callable_price": ov.option_adjusted_dirty_price,
                }
            )

    elasticity_reports = []
    demand_books_meta: dict[str, Any] = {}
    for spec, _u, _z, _q in state.bonds:
        if spec.bond_id in state.demand_books:
            supply_units, demand_curve = state.demand_books[spec.bond_id]
            val_match = next(v for v in valuations if v.bond_id == spec.bond_id)
            e_res = analyze_demand_elasticity(
                spec,
                val_match.settlement_date,
                supply_units,
                demand_curve,
                calendar=state.calendar,
                reference_rates=state.market.reference_index_rates,
            )
            elasticity_reports.append(e_res)
            demand_books_meta[spec.bond_id] = {
                "supply_units": supply_units,
                "tiers": to_json_compatible(demand_curve.tiers),
            }

    schedules_map = {}
    for (spec, _u, z_bps, q_ytm), val in zip(state.bonds, valuations):
        schedules_map[spec.bond_id] = _build_discounted_schedule(
            spec,
            state.market,
            state.calendar,
            val.settlement_date,
            z_spread_bps=val.z_spread_bps if val.z_spread_bps is not None else z_bps,
            quote_ytm=q_ytm,
        )

    pos_units_map = {spec.bond_id: units for spec, units, _, _ in state.bonds}
    tenors = state.market.discount_curve.tenors_years
    forwards = [
        state.market.discount_curve.forward_rate(0.0 if i == 0 else tenors[i - 1], t)
        for i, t in enumerate(tenors)
    ]

    if state.last_benchmark is None:
        state.last_benchmark = run_benchmark(bond_count=1000, seed=42)

    return {
        "user": to_json_compatible(user) if user else None,
        "valuation_date": state.market.valuation_date.isoformat(),
        "bootstrap_quotes": to_json_compatible(state.quotes),
        "bootstrap_max_error": state.bootstrap_err,
        "curve": to_json_compatible(state.market.discount_curve),
        "curve_forwards": forwards,
        "position_units": pos_units_map,
        "valuations": to_json_compatible(valuations),
        "krd_profiles": to_json_compatible(krd_profiles),
        "portfolio_risk": to_json_compatible(port_risk),
        "forecasts": to_json_compatible(forecasts),
        "invariants": to_json_compatible(invariants),
        "oas_valuations": to_json_compatible(oas_valuations),
        "oas_convexity_curve": oas_convexity_curve,
        "schedules": schedules_map,
        "elasticity_analyses": to_json_compatible(elasticity_reports),
        "demand_books": demand_books_meta,
        "benchmark": to_json_compatible(state.last_benchmark),
    }


def _extract_bearer(authorization: Optional[str]) -> Optional[str]:
    if not authorization:
        return None
    parts = authorization.strip().split(" ", 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return authorization.strip()


def create_app(
    portfolio_path: str = "data/sample_portfolio.json",
    curve_path: str = "data/sample_curve.json",
    db_path: str | Path | None = None,
) -> FastAPI:
    """Build dynamic, CORS-enabled, auth-backed FastAPI YieldForge app."""
    app = FastAPI(
        title="YieldForge | High-Precision Bond Pricing Engine",
        version="3.1.0",
        description="Deterministic bond pricing, user authentication, per-user workspaces, BDT OAS lattice, KRDs & demand elasticity.",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    p_path = Path(portfolio_path)
    if not p_path.exists():
        p_path = REPO_ROOT / portfolio_path
    c_path = Path(curve_path)
    if not c_path.exists():
        c_path = REPO_ROOT / curve_path

    auth_store = AuthStore(db_path or (REPO_ROOT / "artifacts" / "yieldforge.db"))
    lock = threading.RLock()
    guest_state = _load_initial_state(p_path, c_path)
    user_states: dict[int, EngineState] = {}

    def resolve_context(authorization: Optional[str]) -> tuple[Optional[UserProfile], EngineState]:
        token = _extract_bearer(authorization)
        user = auth_store.get_user_by_token(token)
        if user is None:
            return None, guest_state
        if user.user_id not in user_states:
            saved_raw = auth_store.load_workspace_json(user.user_id)
            if saved_raw:
                user_states[user.user_id] = _deserialize_engine_state(saved_raw, p_path, c_path)
            else:
                user_states[user.user_id] = _load_initial_state(p_path, c_path)
                auth_store.save_workspace_json(user.user_id, _serialize_engine_state(user_states[user.user_id]))
        return user, user_states[user.user_id]

    def persist_if_user(user: Optional[UserProfile], state: EngineState) -> None:
        if user is not None:
            auth_store.save_workspace_json(user.user_id, _serialize_engine_state(state))

    if WEB_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")
        for sub_dir in ("assets", "vendor", "engine", "components"):
            target = WEB_DIR / sub_dir
            if target.exists():
                app.mount(f"/{sub_dir}", StaticFiles(directory=str(target)), name=sub_dir)
        icons_dir = WEB_DIR / "public" / "icons"
        if icons_dir.exists():
            app.mount("/icons", StaticFiles(directory=str(icons_dir)), name="icons")

    @app.get("/")
    @app.get("/index.html")
    def index() -> FileResponse:
        index_file = WEB_DIR / "index.html"
        if not index_file.exists():
            raise HTTPException(status_code=404, detail="Frontend index.html not found")
        return FileResponse(index_file)

    @app.get("/manifest.webmanifest")
    def pwa_manifest() -> FileResponse:
        mf = WEB_DIR / "public" / "manifest.webmanifest"
        if not mf.exists():
            raise HTTPException(status_code=404, detail="manifest.webmanifest not found")
        return FileResponse(mf, media_type="application/manifest+json")

    @app.get("/sw.js")
    def pwa_sw() -> FileResponse:
        sw = WEB_DIR / "public" / "sw.js"
        if not sw.exists():
            raise HTTPException(status_code=404, detail="sw.js not found")
        return FileResponse(
            sw,
            media_type="application/javascript",
            headers={"Service-Worker-Allowed": "/"},
        )

    @app.get("/styles.css")
    def root_css() -> FileResponse:
        css_file = WEB_DIR / "styles.css"
        if not css_file.exists():
            raise HTTPException(status_code=404, detail="styles.css not found")
        return FileResponse(css_file, media_type="text/css")

    @app.get("/app.js")
    def root_js() -> FileResponse:
        js_file = WEB_DIR / "app.js"
        if not js_file.exists():
            raise HTTPException(status_code=404, detail="app.js not found")
        return FileResponse(js_file, media_type="application/javascript")

    # --- Auth Endpoints ---
    @app.post("/api/auth/signup")
    def auth_signup(req: SignupRequest) -> dict[str, Any]:
        try:
            user, token = auth_store.create_user(
                email=req.email,
                full_name=req.full_name,
                password=req.password,
                role=req.role,
                organization=req.organization,
            )
            with lock:
                user_states[user.user_id] = _load_initial_state(p_path, c_path)
                auth_store.save_workspace_json(user.user_id, _serialize_engine_state(user_states[user.user_id]))
            return {"token": token, "user": to_json_compatible(user)}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/auth/login")
    def auth_login(req: LoginRequest) -> dict[str, Any]:
        try:
            user, token = auth_store.authenticate(req.email, req.password)
            return {"token": token, "user": to_json_compatible(user)}
        except ValueError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc

    @app.post("/api/auth/logout")
    def auth_logout(authorization: Optional[str] = Header(None)) -> dict[str, str]:
        auth_store.revoke_token(_extract_bearer(authorization))
        return {"status": "logged_out"}

    @app.get("/api/auth/me")
    def auth_me(authorization: Optional[str] = Header(None)) -> dict[str, Any]:
        user = auth_store.get_user_by_token(_extract_bearer(authorization))
        if user is None:
            raise HTTPException(status_code=401, detail="Not authenticated")
        return {"user": to_json_compatible(user)}

    @app.patch("/api/auth/profile")
    def auth_update_profile(
        req: ProfileUpdateRequest,
        authorization: Optional[str] = Header(None),
    ) -> dict[str, Any]:
        user = auth_store.get_user_by_token(_extract_bearer(authorization))
        if user is None:
            raise HTTPException(status_code=401, detail="Not authenticated")
        updated = auth_store.update_profile(
            user.user_id,
            full_name=req.full_name,
            role=req.role,
            organization=req.organization,
        )
        return {"user": to_json_compatible(updated)}

    @app.get("/api/health")
    def health(authorization: Optional[str] = Header(None)) -> dict[str, Any]:
        with lock:
            user, state = resolve_context(authorization)
            return {
                "status": "ok",
                "engine": "YieldForge",
                "authenticated": user is not None,
                "valuation_date": state.market.valuation_date.isoformat(),
                "bond_count": len(state.bonds),
            }

    @app.get("/api/state")
    def get_state(
        sigma: float = Query(0.15, ge=0.01, le=0.60),
        authorization: Optional[str] = Header(None),
    ) -> dict[str, Any]:
        with lock:
            user, state = resolve_context(authorization)
            return _compute_full_state_payload(state, sigma=sigma, user=user)

    @app.get("/api/invariants")
    def verify_invariants(authorization: Optional[str] = Header(None)) -> dict[str, Any]:
        with lock:
            _u, state = resolve_context(authorization)
            rep = run_live_invariants(state.bonds, state.market, state.calendar)
            return to_json_compatible(rep)

    @app.get("/api/daycount")
    def calc_daycount(
        start_date: str,
        end_date: str,
        convention: str = "ACT/ACT_ICMA",
        frequency: int = 2,
    ) -> dict[str, Any]:
        try:
            d1 = date.fromisoformat(start_date)
            d2 = date.fromisoformat(end_date)
            conv = DayCountConvention(convention)
            freq = Frequency(frequency)
            dcf = year_fraction(d1, d2, conv, frequency=freq)
            return {
                "start_date": start_date,
                "end_date": end_date,
                "convention": convention,
                "actual_days": (d2 - d1).days,
                "year_fraction": float(dcf),
                "year_fraction_exact": str(dcf),
            }
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/export")
    def export_report(
        token: Optional[str] = Query(None),
        authorization: Optional[str] = Header(None),
    ) -> JSONResponse:
        with lock:
            user, state = resolve_context(authorization or (f"Bearer {token}" if token else None))
            payload = _compute_full_state_payload(state, user=user)
        return JSONResponse(
            content=payload,
            headers={"Content-Disposition": "attachment; filename=yieldforge_audit_report.json"},
        )

    @app.post("/api/reset")
    def reset_state(authorization: Optional[str] = Header(None)) -> dict[str, Any]:
        nonlocal guest_state
        with lock:
            user, state = resolve_context(authorization)
            fresh = _load_initial_state(p_path, c_path)
            fresh.last_benchmark = state.last_benchmark
            if user is not None:
                user_states[user.user_id] = fresh
                persist_if_user(user, fresh)
            else:
                guest_state = fresh
            return _compute_full_state_payload(fresh, user=user)

    @app.post("/api/portfolio/add")
    def add_bond(
        req: AddBondRequest,
        authorization: Optional[str] = Header(None),
    ) -> dict[str, Any]:
        with lock:
            user, state = resolve_context(authorization)
            try:
                spec = parse_bond_spec(req.bond)
                settle = date.fromisoformat(req.settlement_date) if req.settlement_date else None
                eff_ytm = req.quote_ytm if req.pricing_mode == "ytm" else None
                if req.pricing_mode == "inverse":
                    if req.target_price is None:
                        raise ValueError("target_price is required in inverse pricing mode")
                    s_date = settle or state.calendar.add_business_days(
                        state.market.valuation_date, spec.settlement_days
                    )
                    eff_ytm = solve_ytm(
                        spec,
                        req.target_price,
                        s_date,
                        is_clean=req.target_is_clean,
                        calendar=state.calendar,
                        reference_rates=state.market.reference_index_rates,
                    )
                value_bond(
                    spec,
                    state.market,
                    ytm=eff_ytm,
                    z_spread_bps=req.z_spread_bps,
                    calendar=state.calendar,
                    settlement_date=settle,
                    verify_decimal_parity=True,
                )
            except Exception as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

            state.bonds = [b for b in state.bonds if b[0].bond_id != spec.bond_id]
            state.bonds.append((spec, req.position_units, req.z_spread_bps, eff_ytm))
            persist_if_user(user, state)
            return _compute_full_state_payload(state, user=user)

    @app.delete("/api/portfolio/{bond_id}")
    def remove_bond(
        bond_id: str,
        authorization: Optional[str] = Header(None),
    ) -> dict[str, Any]:
        with lock:
            user, state = resolve_context(authorization)
            remaining = [b for b in state.bonds if b[0].bond_id != bond_id]
            if len(remaining) == len(state.bonds):
                raise HTTPException(status_code=404, detail=f"Bond '{bond_id}' not found")
            if not remaining:
                raise HTTPException(status_code=400, detail="Portfolio must keep at least one bond")
            state.bonds = remaining
            state.demand_books.pop(bond_id, None)
            persist_if_user(user, state)
            return _compute_full_state_payload(state, user=user)

    @app.post("/api/portfolio/upload")
    def upload_portfolio(
        req: PortfolioUploadRequest,
        authorization: Optional[str] = Header(None),
    ) -> dict[str, Any]:
        if not req.bonds:
            raise HTTPException(status_code=400, detail="Uploaded portfolio must contain at least one bond")
        with lock:
            user, state = resolve_context(authorization)
            parsed_bonds: list[tuple[BondSpec, float, float, Optional[float]]] = []
            parsed_books: dict[str, tuple[float, DemandCurve]] = {}
            try:
                for item in req.bonds:
                    spec = parse_bond_spec(item)
                    units = float(item.get("position_units", 100.0))
                    z_bps = float(item.get("z_spread_bps", 0.0))
                    q_ytm = float(item["quote_ytm"]) if item.get("quote_ytm") is not None else None
                    value_bond(spec, state.market, ytm=q_ytm, z_spread_bps=z_bps, calendar=state.calendar)
                    parsed_bonds.append((spec, units, z_bps, q_ytm))
                    if item.get("demand_book"):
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
                        parsed_books[spec.bond_id] = (float(db["supply_units"]), DemandCurve(tiers))
            except Exception as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

            state.bonds = parsed_bonds
            state.demand_books = parsed_books
            persist_if_user(user, state)
            return _compute_full_state_payload(state, user=user)

    @app.post("/api/portfolio/upload-csv")
    def upload_portfolio_csv(
        req: CsvUploadRequest,
        authorization: Optional[str] = Header(None),
    ) -> dict[str, Any]:
        try:
            items = parse_csv_portfolio(req.csv_text)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return upload_portfolio(PortfolioUploadRequest(bonds=items), authorization=authorization)

    @app.post("/api/curve/bootstrap")
    def rebootstrap_curve(
        req: BootstrapRequest,
        authorization: Optional[str] = Header(None),
    ) -> dict[str, Any]:
        with lock:
            user, state = resolve_context(authorization)
            try:
                quotes = [
                    BootstrapQuote(
                        instrument_type=q.instrument_type,  # type: ignore[arg-type]
                        tenor_years=q.tenor_years,
                        rate=q.rate,
                        payment_frequency=q.payment_frequency,
                    )
                    for q in req.quotes
                ]
                curve = bootstrap_zero_curve(
                    state.market.valuation_date,
                    quotes,
                    interpolation=req.interpolation,  # type: ignore[arg-type]
                )
                err = verify_bootstrap_par_repricing(curve, quotes)
                state.market = MarketSnapshot(
                    valuation_date=state.market.valuation_date,
                    discount_curve=curve,
                    reference_index_rates=state.market.reference_index_rates,
                )
                state.quotes = quotes
                state.bootstrap_err = err
                persist_if_user(user, state)
                return _compute_full_state_payload(state, user=user)
            except Exception as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/shock")
    def shock_portfolio(
        parallel_bps: float = Query(0.0, ge=-500.0, le=500.0),
        twist_bps: float = Query(0.0, ge=-300.0, le=300.0),
        sigma: float = Query(0.15, ge=0.01, le=0.60),
        authorization: Optional[str] = Header(None),
    ) -> dict[str, Any]:
        with lock:
            _u, state = resolve_context(authorization)
            twisted = deform_curve_2s10s(
                state.market.discount_curve.shifted(parallel_bps),
                short_shift_bps=-0.5 * twist_bps,
                long_shift_bps=0.5 * twist_bps,
            )
            s_mkt = MarketSnapshot(
                valuation_date=state.market.valuation_date,
                discount_curve=twisted,
                reference_index_rates=state.market.reference_index_rates,
            )
            total_mv = 0.0
            total_dv01 = 0.0
            oas_results = []
            bond_deltas = []
            for spec, units, z_bps, _ in state.bonds:
                val = value_bond(spec, s_mkt, z_spread_bps=z_bps, calendar=state.calendar)
                total_mv += units * val.dirty_price
                total_dv01 += units * val.dv01
                bond_deltas.append(
                    {
                        "bond_id": spec.bond_id,
                        "clean_price": val.clean_price,
                        "dirty_price": val.dirty_price,
                        "ytm": val.ytm,
                        "modified_duration": val.modified_duration,
                    }
                )
                if spec.call_schedule or spec.put_schedule:
                    oas_results.append(
                        to_json_compatible(
                            price_bond_oas_tree(
                                spec, s_mkt, oas_bps=z_bps, sigma=sigma, steps=48, calendar=state.calendar
                            )
                        )
                    )
            return {
                "parallel_bps": parallel_bps,
                "twist_bps": twist_bps,
                "sigma": sigma,
                "total_market_value": total_mv,
                "total_dv01": total_dv01,
                "curve": to_json_compatible(twisted),
                "bonds": bond_deltas,
                "oas_valuations": oas_results,
            }

    @app.get("/api/oas-profile")
    def oas_profile(
        bond_id: str,
        sigma: float = Query(0.15, ge=0.01, le=0.60),
        authorization: Optional[str] = Header(None),
    ) -> dict[str, Any]:
        with lock:
            _u, state = resolve_context(authorization)
            match = next((b for b in state.bonds if b[0].bond_id == bond_id), None)
            if match is None:
                raise HTTPException(status_code=404, detail=f"Bond '{bond_id}' not found")
            spec, _u2, z_bps, _q = match
            base_oas = price_bond_oas_tree(
                spec, state.market, oas_bps=z_bps, sigma=sigma, steps=60, calendar=state.calendar
            )
            pts = []
            for sbps in (-250.0, -200.0, -150.0, -100.0, -50.0, 0.0, 50.0, 100.0, 150.0, 200.0, 250.0):
                s_mkt = MarketSnapshot(
                    state.market.valuation_date,
                    state.market.discount_curve.shifted(sbps),
                    state.market.reference_index_rates,
                )
                ov = price_bond_oas_tree(
                    spec, s_mkt, oas_bps=z_bps, sigma=sigma, steps=48, calendar=state.calendar
                )
                pts.append(
                    {
                        "shock_bps": sbps,
                        "straight_price": ov.straight_dirty_price,
                        "callable_price": ov.option_adjusted_dirty_price,
                    }
                )
            return {
                "valuation": to_json_compatible(base_oas),
                "convexity_curve": pts,
            }

    @app.post("/api/elasticity/analyze")
    def run_elasticity(
        req: ElasticityRequest,
        authorization: Optional[str] = Header(None),
    ) -> dict[str, Any]:
        with lock:
            user, state = resolve_context(authorization)
            match = next((b for b in state.bonds if b[0].bond_id == req.bond_id), None)
            if match is None:
                raise HTTPException(status_code=404, detail=f"Bond '{req.bond_id}' not found")
            spec, _u, z_bps, q_ytm = match
            try:
                tiers = tuple(
                    DemandTier(
                        cohort_name=t.cohort_name,
                        base_quantity=t.base_quantity,
                        reference_price=t.reference_price,
                        price_elasticity=t.price_elasticity,
                        max_price=t.max_price,
                    )
                    for t in req.tiers
                )
                demand = DemandCurve(tiers)
                val = value_bond(spec, state.market, ytm=q_ytm, z_spread_bps=z_bps, calendar=state.calendar)
                analysis = analyze_demand_elasticity(
                    spec,
                    val.settlement_date,
                    req.supply_units,
                    demand,
                    calendar=state.calendar,
                    reference_rates=state.market.reference_index_rates,
                )
                state.demand_books[spec.bond_id] = (req.supply_units, demand)
                persist_if_user(user, state)
                return to_json_compatible(analysis)
            except Exception as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/price")
    def price_single(
        req: AddBondRequest,
        authorization: Optional[str] = Header(None),
    ) -> dict[str, Any]:
        with lock:
            _u, state = resolve_context(authorization)
            try:
                spec = parse_bond_spec(req.bond)
                settle = (
                    date.fromisoformat(req.settlement_date)
                    if req.settlement_date
                    else state.calendar.add_business_days(
                        state.market.valuation_date, spec.settlement_days
                    )
                )
                if settle < spec.issue_date:
                    settle = spec.issue_date

                eff_ytm = req.quote_ytm if req.pricing_mode == "ytm" else None
                if req.pricing_mode == "inverse":
                    if req.target_price is None:
                        raise ValueError("target_price is required in inverse pricing mode")
                    eff_ytm = solve_ytm(
                        spec,
                        req.target_price,
                        settle,
                        is_clean=req.target_is_clean,
                        calendar=state.calendar,
                        reference_rates=state.market.reference_index_rates,
                    )

                val = value_bond(
                    spec,
                    state.market,
                    ytm=eff_ytm,
                    z_spread_bps=req.z_spread_bps,
                    calendar=state.calendar,
                    settlement_date=settle,
                    verify_decimal_parity=True,
                )
                sched_rows = _build_discounted_schedule(
                    spec,
                    state.market,
                    state.calendar,
                    val.settlement_date,
                    z_spread_bps=val.z_spread_bps if val.z_spread_bps is not None else req.z_spread_bps,
                    quote_ytm=eff_ytm,
                )
                shock_pnl = []
                for sbps in (-200.0, -100.0, -50.0, 0.0, 50.0, 100.0, 200.0):
                    y_s = val.ytm + sbps * 1e-4
                    m = int(spec.frequency) if int(spec.frequency) > 0 else 1
                    if 1.0 + y_s / m <= 1e-4:
                        continue
                    c_s, d_s, _ = price_bond_from_ytm(
                        spec,
                        y_s,
                        val.settlement_date,
                        calendar=state.calendar,
                        reference_rates=state.market.reference_index_rates,
                    )
                    shock_pnl.append(
                        {
                            "shock_bps": sbps,
                            "ytm": y_s,
                            "clean_price": c_s,
                            "dirty_price": d_s,
                            "pnl_per_bond": d_s - val.dirty_price,
                            "pnl_pct": (d_s - val.dirty_price) / val.dirty_price * 100.0,
                        }
                    )
                res = to_json_compatible(val)
                res["schedule"] = sched_rows
                res["shock_pnl"] = shock_pnl
                return res
            except Exception as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/benchmark")
    def trigger_benchmark(
        count: int = Query(2000, ge=100, le=100000),
        seed: int = Query(42),
        authorization: Optional[str] = Header(None),
    ) -> dict[str, Any]:
        rep = run_benchmark(bond_count=count, seed=seed)
        with lock:
            _u, state = resolve_context(authorization)
            state.last_benchmark = rep
        return to_json_compatible(rep)

    return app


app = create_app()
