"""Advanced institutional invariant tests: bootstrap, BDT OAS tree, KRDs, bucketed batch, API."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import numpy as np
import pytest
from fastapi.testclient import TestClient

from src.api import create_app
from src.batch import (
    prepare_bucketed_batch_portfolio,
    price_portfolio_curve_batch,
    reprice_bucketed_batch,
)
from src.bootstrap import (
    BootstrapQuote,
    bootstrap_zero_curve,
    verify_bootstrap_par_repricing,
)
from src.conventions import BondSpec, CallPutStep, DayCountConvention, Frequency
from src.data_gen import generate_synthetic_bonds, make_default_market
from src.market_data import MarketSnapshot
from src.oas_tree import build_bdt_tree, price_bond_oas_tree
from src.pricing import price_bond_from_curve
from src.risk import analyze_portfolio_risk, compute_key_rate_durations


def test_invariant_bootstrap_par_repricing() -> None:
    val_date = date(2026, 6, 15)
    quotes = [
        BootstrapQuote("deposit", 0.25, 0.0610),
        BootstrapQuote("deposit", 0.50, 0.0625),
        BootstrapQuote("deposit", 1.00, 0.0645),
        BootstrapQuote("swap", 2.0, 0.0670, 2),
        BootstrapQuote("swap", 5.0, 0.0710, 2),
        BootstrapQuote("swap", 10.0, 0.0742, 2),
        BootstrapQuote("swap", 20.0, 0.0765, 2),
    ]
    curve = bootstrap_zero_curve(val_date, quotes)
    err = verify_bootstrap_par_repricing(curve, quotes)
    assert err < 1e-10


def test_invariant_krd_partition_of_unity() -> None:
    market = make_default_market()
    bonds = generate_synthetic_bonds(15, seed=314, valuation_date=market.valuation_date)
    for spec in bonds:
        krd = compute_key_rate_durations(spec, market, z_spread_bps=60.0)
        assert abs(krd.krd_sum - krd.parallel_effective_duration) < 5e-4


def test_invariant_bdt_tree_option_dominance_and_negative_convexity() -> None:
    market = make_default_market()
    settle = market.valuation_date
    tree = build_bdt_tree(market.discount_curve, 5.0, steps=40, sigma=0.15)
    assert len(tree.drifts) == 40 and all(u > 0.0 for u in tree.drifts)

    # Low-vol straight parity check
    straight = BondSpec(
        bond_id="STR-5Y",
        issue_date=settle,
        maturity_date=date(2031, 6, 15),
        coupon_rate=Decimal("0.0725"),
        frequency=Frequency.SEMI_ANNUAL,
        day_count=DayCountConvention.ACT_365F,
    )
    oas_low_vol = price_bond_oas_tree(straight, market, sigma=1e-4, steps=120, settlement_date=settle)
    _, curve_dirty, _ = price_bond_from_curve(straight, market.discount_curve, settle)
    assert abs(oas_low_vol.straight_dirty_price - curve_dirty) < 0.75

    # Callable dominance: P_callable <= P_straight and convexity compression (C_call < C_straight)
    callable_itm = BondSpec(
        bond_id="CALL-ITM",
        issue_date=settle,
        maturity_date=date(2032, 6, 15),
        coupon_rate=Decimal("0.0825"),  # near-ATM against ~7.2% curve -> strong call inflection
        frequency=Frequency.SEMI_ANNUAL,
        call_schedule=(
            CallPutStep(date(2028, 6, 15), Decimal("1000")),
            CallPutStep(date(2029, 6, 15), Decimal("1000")),
            CallPutStep(date(2030, 6, 15), Decimal("1000")),
        ),
    )
    c_res = price_bond_oas_tree(callable_itm, market, sigma=0.18, steps=60, settlement_date=settle)
    straight_equiv = BondSpec(
        bond_id="CALL-STR",
        issue_date=settle,
        maturity_date=date(2032, 6, 15),
        coupon_rate=Decimal("0.0825"),
        frequency=Frequency.SEMI_ANNUAL,
    )
    s_res = price_bond_oas_tree(straight_equiv, market, sigma=0.18, steps=60, settlement_date=settle)
    assert c_res.option_adjusted_dirty_price <= c_res.straight_dirty_price + 1e-9
    assert c_res.embedded_option_value > 1.0
    assert c_res.oas_effective_convexity < s_res.oas_effective_convexity
    assert c_res.oas_effective_convexity < 0.0

    # Puttable dominance: P_puttable >= P_straight
    puttable = BondSpec(
        bond_id="PUT-OTM",
        issue_date=settle,
        maturity_date=date(2032, 6, 15),
        coupon_rate=Decimal("0.0550"),  # below curve -> put option valuable
        frequency=Frequency.SEMI_ANNUAL,
        put_schedule=(
            CallPutStep(date(2028, 6, 15), Decimal("1000")),
            CallPutStep(date(2029, 6, 15), Decimal("1000")),
        ),
    )
    p_res = price_bond_oas_tree(puttable, market, sigma=0.18, steps=60, settlement_date=settle)
    assert p_res.option_adjusted_dirty_price >= p_res.straight_dirty_price - 1e-9
    assert p_res.embedded_option_value > 1.0


def test_invariant_bucketed_batch_parity() -> None:
    market = make_default_market()
    bonds = generate_synthetic_bonds(120, seed=88, valuation_date=market.valuation_date)
    spreads = [(i % 5) * 25.0 for i in range(len(bonds))]

    dense = price_portfolio_curve_batch(bonds, market, z_spreads_bps=spreads)
    bucketed_prep = prepare_bucketed_batch_portfolio(bonds, market, z_spreads_bps=spreads)
    bucketed = reprice_bucketed_batch(bucketed_prep, market.discount_curve)

    assert np.max(np.abs(dense.dirty_prices - bucketed.dirty_prices)) <= 1e-10
    assert np.max(np.abs(dense.dv01s - bucketed.dv01s)) <= 1e-10


def test_invariant_portfolio_risk_and_stress_monotonicity() -> None:
    market = make_default_market()
    bonds = generate_synthetic_bonds(6, seed=19, valuation_date=market.valuation_date)
    positions = [(b, 100.0 * (i + 1), i * 20.0, None) for i, b in enumerate(bonds)]
    vals, _krds, report = analyze_portfolio_risk(positions, market)

    sum_dv01 = sum(u * v.dv01 for (_, u, _, _), v in zip(positions, vals))
    assert report.total_dv01 == pytest.approx(sum_dv01, rel=1e-10)
    by_name = {s.scenario_name: s for s in report.stress_scenarios}
    assert by_name["Parallel -100 bps"].pnl_absolute > 0.0
    assert by_name["Parallel +100 bps"].pnl_absolute < 0.0
    assert by_name["Parallel +200 bps"].pnl_absolute < by_name["Parallel +100 bps"].pnl_absolute


def test_fastapi_endpoints_smoke() -> None:
    app = create_app()
    client = TestClient(app)

    # Static separated frontend + PWA + Three.js offline assets
    assert client.get("/").status_code == 200
    assert client.get("/styles.css").status_code == 200
    assert client.get("/app.js").status_code == 200
    assert client.get("/manifest.webmanifest").status_code == 200
    assert client.get("/sw.js").status_code == 200
    assert client.get("/icons/icon-192.png").status_code == 200
    assert client.get("/icons/icon-512.png").status_code == 200
    assert client.get("/vendor/three.module.min.js").status_code == 200
    assert client.get("/vendor/OrbitControls.js").status_code == 200
    assert client.get("/engine/bondEngine.js").status_code == 200
    assert client.get("/engine/batch.worker.js").status_code == 200
    assert client.get("/components/3d/cashflow3d.js").status_code == 200
    assert client.get("/components/3d/elasticity3d.js").status_code == 200
    assert client.get("/components/3d/logoSplash3d.js").status_code == 200
    assert client.get("/components/ui/tour.js").status_code == 200
    assert client.get("/components/ui/cliConsole.js").status_code == 200
    assert client.get("/sw.js").status_code == 200

    html_text = client.get("/").text
    assert "view-docs" in html_text
    assert "splash-overlay" in html_text
    assert "tour-popover" in html_text
    assert "cli-terminal-panel" in html_text
    assert "hw-nav-drawer" in html_text

    # Strictly NO glassmorphism in styles.css
    css_text = client.get("/styles.css").text
    assert "backdrop-filter" not in css_text
    assert "blur(" not in css_text

    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    assert r_health.json()["bond_count"] == 8

    r_state = client.get("/api/state")
    assert r_state.status_code == 200
    state_json = r_state.json()
    assert len(state_json["valuations"]) == 8
    assert len(state_json["forecasts"]["horizon_trajectory"]) == 5
    assert state_json["benchmark"]["bucketed_reprice_throughput_bps"] > 0.0
    assert state_json["invariants"]["all_passed"] is True
    assert state_json["invariants"]["passed_count"] == 5
    # Verify discounted PV schedule enrichment
    first_sched = next(iter(state_json["schedules"].values()))
    assert "present_value" in first_sched[0] and "discount_factor" in first_sched[0]

    # Verify live invariants & day-count endpoints
    r_inv = client.get("/api/invariants")
    assert r_inv.status_code == 200 and r_inv.json()["all_passed"] is True
    r_dc = client.get("/api/daycount?start_date=2024-01-15&end_date=2024-07-15&convention=ACT/ACT_ISDA")
    assert r_dc.status_code == 200 and r_dc.json()["actual_days"] == 182

    # Verify Inverse Pricer (solve YTM from target clean price)
    r_inv_price = client.post(
        "/api/price",
        json={
            "bond": {
                "bond_id": "INV-PRICE-TEST",
                "issue_date": "2025-06-15",
                "maturity_date": "2030-06-15",
                "coupon_rate": "0.075",
                "frequency": 2,
                "day_count": "ACT/ACT_ICMA",
            },
            "pricing_mode": "inverse",
            "target_price": 985.50,
            "target_is_clean": True,
        },
    )
    assert r_inv_price.status_code == 200
    inv_data = r_inv_price.json()
    assert inv_data["clean_price"] == pytest.approx(985.50, abs=1e-6)
    assert len(inv_data["schedule"]) == 10
    assert len(inv_data["shock_pnl"]) == 7

    # Verify CSV upload & reset
    csv_body = (
        "bond_id,issue_date,maturity_date,coupon_rate,notional,frequency,day_count,position_units\n"
        "CSV-TEST-1,2025-06-15,2030-06-15,7.25,1000,2,ACT/ACT_ICMA,500\n"
    )
    r_csv = client.post("/api/portfolio/upload-csv", json={"csv_text": csv_body})
    assert r_csv.status_code == 200 and len(r_csv.json()["valuations"]) == 1
    assert client.post("/api/reset").status_code == 200


def test_user_auth_and_workspace_isolation(tmp_path) -> None:
    db_file = tmp_path / "test_auth.db"
    app = create_app(db_path=db_file)
    client = TestClient(app)

    # Sign up two separate users
    r_a = client.post(
        "/api/auth/signup",
        json={
            "full_name": "Alice Quant",
            "email": "alice@desk.io",
            "password": "secretpassword",
            "role": "Portfolio Manager",
            "organization": "Alpha Desk",
        },
    )
    assert r_a.status_code == 200
    tok_a = r_a.json()["token"]
    hdr_a = {"Authorization": f"Bearer {tok_a}"}

    r_b = client.post(
        "/api/auth/signup",
        json={
            "full_name": "Bob Syndicate",
            "email": "bob@desk.io",
            "password": "anotherpassword",
            "role": "Primary Syndicate",
            "organization": "DCM Desk",
        },
    )
    assert r_b.status_code == 200
    tok_b = r_b.json()["token"]
    hdr_b = {"Authorization": f"Bearer {tok_b}"}

    # User A adds a custom bond; User B must NOT see it
    r_add = client.post(
        "/api/portfolio/add",
        headers=hdr_a,
        json={
            "bond": {
                "bond_id": "ALICE-ONLY-31",
                "issue_date": "2025-06-15",
                "maturity_date": "2031-06-15",
                "coupon_rate": "0.081",
                "frequency": 2,
                "day_count": "ACT/ACT_ICMA",
            },
            "position_units": 900.0,
        },
    )
    assert r_add.status_code == 200
    assert any(v["bond_id"] == "ALICE-ONLY-31" for v in r_add.json()["valuations"])

    state_b = client.get("/api/state", headers=hdr_b).json()
    assert not any(v["bond_id"] == "ALICE-ONLY-31" for v in state_b["valuations"])

    # Profile update + invalid login + logout + restart persistence
    r_prof = client.patch("/api/auth/profile", headers=hdr_a, json={"role": "Head of Rates"})
    assert r_prof.status_code == 200 and r_prof.json()["user"]["role"] == "Head of Rates"

    assert client.post("/api/auth/login", json={"email": "alice@desk.io", "password": "wrong"}).status_code == 401
    r_login = client.post("/api/auth/login", json={"email": "alice@desk.io", "password": "secretpassword"})
    assert r_login.status_code == 200
    tok_a2 = r_login.json()["token"]

    # Restart app on same SQLite DB -> Alice's custom bond is still persisted
    app2 = create_app(db_path=db_file)
    client2 = TestClient(app2)
    persisted = client2.get("/api/state", headers={"Authorization": f"Bearer {tok_a2}"}).json()
    assert any(v["bond_id"] == "ALICE-ONLY-31" for v in persisted["valuations"])

    # Logout invalidates token
    assert client2.post("/api/auth/logout", headers={"Authorization": f"Bearer {tok_a2}"}).status_code == 200
    assert client2.get("/api/auth/me", headers={"Authorization": f"Bearer {tok_a2}"}).status_code == 401

    r_export = client.get("/api/export")
    assert r_export.status_code == 200
    assert "attachment" in r_export.headers.get("content-disposition", "")

    # Dynamic portfolio add + delete
    r_add = client.post(
        "/api/portfolio/add",
        json={
            "bond": {
                "bond_id": "DYN-TEST-30",
                "issue_date": "2025-06-15",
                "maturity_date": "2030-06-15",
                "coupon_rate": "0.078",
                "frequency": 2,
                "day_count": "ACT/ACT_ICMA",
            },
            "position_units": 500.0,
            "z_spread_bps": 65.0,
        },
    )
    assert r_add.status_code == 200
    assert len(r_add.json()["valuations"]) == 9

    r_del = client.delete("/api/portfolio/DYN-TEST-30")
    assert r_del.status_code == 200
    assert len(r_del.json()["valuations"]) == 8

    # Dynamic curve re-bootstrapping
    r_boot = client.post(
        "/api/curve/bootstrap",
        json={
            "interpolation": "log_linear_df",
            "quotes": [
                {"instrument_type": "deposit", "tenor_years": 0.5, "rate": 0.064, "payment_frequency": 2},
                {"instrument_type": "swap", "tenor_years": 2.0, "rate": 0.069, "payment_frequency": 2},
                {"instrument_type": "swap", "tenor_years": 5.0, "rate": 0.073, "payment_frequency": 2},
                {"instrument_type": "swap", "tenor_years": 10.0, "rate": 0.076, "payment_frequency": 2},
            ],
        },
    )
    assert r_boot.status_code == 200
    assert r_boot.json()["bootstrap_max_error"] < 1e-10

    # Dynamic demand elasticity solve
    r_el = client.post(
        "/api/elasticity/analyze",
        json={
            "bond_id": "IN-GSEC-2031",
            "supply_units": 40000.0,
            "tiers": [
                {"cohort_name": "Ins", "base_quantity": 30000, "reference_price": 1000, "price_elasticity": 1.2, "max_price": 1100},
                {"cohort_name": "MF", "base_quantity": 20000, "reference_price": 1000, "price_elasticity": 2.5, "max_price": 1050},
            ],
        },
    )
    assert r_el.status_code == 200
    assert r_el.json()["clearing_clean_price"] > 0.0

    r_shock = client.get("/api/shock?parallel_bps=50&twist_bps=25&sigma=0.15")
    assert r_shock.status_code == 200
    assert r_shock.json()["total_market_value"] > 0.0

    r_oas = client.get("/api/oas-profile?bond_id=CALL-INFRA-33&sigma=0.20")
    assert r_oas.status_code == 200
    assert len(r_oas.json()["convexity_curve"]) == 11

    r_reset = client.post("/api/reset")
    assert r_reset.status_code == 200
    assert len(r_reset.json()["valuations"]) == 8
