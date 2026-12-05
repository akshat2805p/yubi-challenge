"""Command-line interface for pricing, OAS lattice, KRDs, elasticity, and web server."""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from pathlib import Path
from typing import Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


class _CliStyle:
    """Safe ANSI + Unicode box-drawing styling with TTY and encoding fallbacks."""

    def __init__(self) -> None:
        self.color = bool(sys.stdout.isatty() and not os.environ.get("NO_COLOR"))
        enc = (getattr(sys.stdout, "encoding", "") or "").lower()
        self.utf = "utf" in enc
        if self.utf:
            self.h, self.v = "─", "│"
            self.tl, self.tr, self.bl, self.br = "┌", "┐", "└", "┘"
            self.dl, self.dr, self.dh, self.dv = "╔", "╗", "═", "║"
            self.dbl, self.dbr = "╚", "╝"
            self.fill, self.empty = "█", "░"
        else:
            self.h, self.v = "-", "|"
            self.tl, self.tr, self.bl, self.br = "+", "+", "+", "+"
            self.dl, self.dr, self.dh, self.dv = "+", "+", "=", "|"
            self.dbl, self.dbr = "+", "+"
            self.fill, self.empty = "#", "."

    def c(self, code: str, text: str) -> str:
        if not self.color:
            return text
        return f"\x1b[{code}m{text}\x1b[0m"

    def banner(self, title: str, subtitle: str) -> None:
        width = 92
        print(self.c("36", f"{self.dl}{self.dh * width}{self.dr}"))
        print(self.c("36", self.dv) + self.c("1;36", f" {title:<{width - 1}}") + self.c("36", self.dv))
        print(self.c("36", self.dv) + self.c("2", f" {subtitle:<{width - 1}}") + self.c("36", self.dv))
        print(self.c("36", f"{self.dbl}{self.dh * width}{self.dbr}"))

    def section(self, title: str) -> None:
        line = f" {title} "
        pad = max(2, 92 - len(line))
        print("\n" + self.c("36", f"{self.tl}{self.h * 2}{line}{self.h * pad}{self.tr}"))

    def end_section(self) -> None:
        print(self.c("36", f"{self.bl}{self.h * 94}{self.br}"))

    def bar(self, ratio: float, width: int = 14) -> str:
        clamped = max(0.0, min(1.0, ratio))
        n = int(round(clamped * width))
        return self.fill * n + self.empty * (width - n)

from src.benchmark import run_benchmark  # noqa: E402
from src.bootstrap import BootstrapQuote, verify_bootstrap_par_repricing  # noqa: E402
from src.elasticity import analyze_demand_elasticity  # noqa: E402
from src.io_schema import (  # noqa: E402
    load_market_snapshot,
    load_portfolio_bundle,
    to_json_compatible,
)
from src.market_data import MarketSnapshot  # noqa: E402
from src.oas_tree import OASValuation, price_bond_oas_tree  # noqa: E402
from src.pricing import price_bond_from_curve  # noqa: E402
from src.risk import analyze_portfolio_risk  # noqa: E402
from src.schedule import generate_schedule  # noqa: E402


def _resolve_repo_path(path_str: str) -> Path:
    p = Path(path_str)
    if p.exists():
        return p
    candidate = REPO_ROOT / path_str
    return candidate if candidate.exists() else p


def _run_pipeline(
    input_path: str,
    curve_path: str,
    output_path: Optional[str],
    benchmark_count: int,
) -> int:
    resolved_curve = _resolve_repo_path(curve_path)
    resolved_input = _resolve_repo_path(input_path)

    raw_curve = json.loads(resolved_curve.read_text(encoding="utf-8"))
    bootstrap_err = 0.0
    if raw_curve.get("bootstrap_quotes"):
        quotes = [
            BootstrapQuote(
                instrument_type=q["instrument_type"],
                tenor_years=float(q["tenor_years"]),
                rate=float(q["rate"]),
                payment_frequency=int(q.get("payment_frequency", 2)),
            )
            for q in raw_curve["bootstrap_quotes"]
        ]
    else:
        quotes = []

    market, calendar = load_market_snapshot(resolved_curve)
    if quotes:
        bootstrap_err = verify_bootstrap_par_repricing(market.discount_curve, quotes)

    bonds, demand_books = load_portfolio_bundle(resolved_input)

    # Full Portfolio Valuation, Key-Rate Durations & 7 Macro Stress Scenarios
    valuations, krd_profiles, port_risk = analyze_portfolio_risk(
        bonds, market, calendar=calendar
    )

    # Runtime invariant checks on every bond
    for val in valuations:
        assert math.isfinite(val.dirty_price) and val.dirty_price > 0.0
        assert abs((val.clean_price + val.accrued_interest) - val.dirty_price) <= 1e-9
        assert val.decimal_dirty_parity_diff is not None and val.decimal_dirty_parity_diff <= 1e-9

    st = _CliStyle()
    st.banner(
        "YIELDFORGE // HIGH-PRECISION BOND PRICING ENGINE",
        f"ValDate: {market.valuation_date} | Bootstrap Err: {bootstrap_err:.2e} | Invariants: [PASS {len(valuations)}/{len(valuations)}]",
    )
    st.section("1. BOND VALUATIONS & DECIMAL PARITY AUDIT")
    print(
        st.c(
            "1",
            f"  {'Bond ID':<16} {'Clean':>10} {'Dirty':>10} {'Accrued':>8} "
            f"{'YTM(%)':>8} {'ModDur':>7} {'Conv':>7} {'DV01':>7} {'Z-Sprd':>7} {'DecDiff':>9}",
        )
    )
    print("  " + st.h * 92)
    for val in valuations:
        z_str = f"{val.z_spread_bps:7.2f}" if val.z_spread_bps is not None else "    N/A"
        print(
            f"  {st.c('36', f'{val.bond_id:<16}')} {val.clean_price:10.4f} {st.c('32', f'{val.dirty_price:10.4f}')} "
            f"{val.accrued_interest:8.4f} {st.c('33', f'{val.ytm * 100:8.4f}')} {val.modified_duration:7.3f} "
            f"{val.convexity:7.2f} {val.dv01:7.4f} {z_str:>7} {st.c('32', f'{val.decimal_dirty_parity_diff:9.2e}')}"
        )
    st.end_section()

    # Embedded Option BDT Lattice OAS Valuations
    oas_valuations: list[OASValuation] = []
    oas_convexity_curve: list[dict[str, float]] = []
    first_callable = None
    first_callable_z = 0.0
    for spec, _units, z_bps, _q_ytm in bonds:
        if spec.call_schedule or spec.put_schedule:
            oas_res = price_bond_oas_tree(spec, market, oas_bps=z_bps, sigma=0.15, steps=60, calendar=calendar)
            oas_valuations.append(oas_res)
            if spec.call_schedule and first_callable is None:
                first_callable = spec
                first_callable_z = z_bps

    if first_callable is not None:
        for sbps in (-250.0, -200.0, -150.0, -100.0, -50.0, 0.0, 50.0, 100.0, 150.0, 200.0, 250.0):
            s_mkt = MarketSnapshot(
                market.valuation_date,
                market.discount_curve.shifted(sbps),
                market.reference_index_rates,
            )
            ov = price_bond_oas_tree(
                first_callable, s_mkt, oas_bps=first_callable_z, sigma=0.15, steps=48, calendar=calendar
            )
            oas_convexity_curve.append(
                {
                    "shock_bps": sbps,
                    "straight_price": ov.straight_dirty_price,
                    "callable_price": ov.option_adjusted_dirty_price,
                }
            )

    if oas_valuations:
        st.section("2. EMBEDDED OPTION LATTICE (BDT TREE, 60 STEPS, SIGMA=15%)")
        print(
            st.c(
                "1",
                f"  {'Bond ID':<16} {'Straight':>11} {'OAS Dirty':>11} {'Opt Val':>10} {'OAS Dur':>9} {'OAS Conv':>10}",
            )
        )
        print("  " + st.h * 72)
        for o in oas_valuations:
            print(
                f"  {st.c('36', f'{o.bond_id:<16}')} {o.straight_dirty_price:11.4f} {st.c('32', f'{o.option_adjusted_dirty_price:11.4f}')} "
                f"{o.embedded_option_value:10.4f} {o.oas_effective_duration:9.3f} {o.oas_effective_convexity:10.2f}"
            )
        st.end_section()

    # Portfolio KRD Ladder & Stress Summary
    st.section(
        f"3. PORTFOLIO RISK | MV: ${port_risk.total_market_value:,.2f} | "
        f"YTM: {port_risk.weighted_ytm*100:.3f}% | ModDur: {port_risk.portfolio_modified_duration:.3f} | "
        f"DV01: ${port_risk.total_dv01:,.2f}"
    )
    max_krd = max((abs(k) for k in port_risk.portfolio_krd_ladder), default=1.0) or 1.0
    for t, k in zip(port_risk.krd_tenors, port_risk.portfolio_krd_ladder):
        print(f"  KRD {t:4g}Y  [{st.c('36', st.bar(abs(k) / max_krd, 18))}]  {k:6.3f}")
    print("  " + st.h * 90)
    for sc in port_risk.stress_scenarios:
        pnl_col = "32" if sc.pnl_absolute >= 0 else "31"
        pnl_str = st.c(pnl_col, f"{sc.pnl_absolute:+11,.2f} ({sc.pnl_pct:+6.2f}%)")
        print(f"  {sc.scenario_name:<32} -> MV=${sc.total_dirty_value:13,.2f} | PnL={pnl_str}")
    st.end_section()

    # Primary Issuance Clearing & Demand Elasticity
    elasticity_reports = []
    for spec, _u, _z, _q in bonds:
        if spec.bond_id in demand_books:
            supply_units, demand_curve = demand_books[spec.bond_id]
            val_match = next(v for v in valuations if v.bond_id == spec.bond_id)
            e_res = analyze_demand_elasticity(
                spec,
                val_match.settlement_date,
                supply_units,
                demand_curve,
                calendar=calendar,
                reference_rates=market.reference_index_rates,
            )
            elasticity_reports.append(e_res)

    if elasticity_reports:
        st.section("4. PRIMARY ISSUANCE CLEARING & DEMAND ELASTICITY SUMMARY")
        for rep in elasticity_reports:
            print(
                f"  Bond: {st.c('36', rep.bond_id)} | Supply: {rep.supply_units:,.0f} | "
                f"Clearing Clean: {st.c('32', f'{rep.clearing_clean_price:.4f}')} (YTM {rep.clearing_ytm*100:.4f}%) | "
                f"Ed: {rep.point_elasticity_at_clearing:.3f} | Bid-to-Cover@Par: {rep.bid_to_cover_at_par:.2f}x"
            )
            for s in rep.shock_grid:
                bar_str = st.c("32" if s.fill_ratio >= 1.0 else "33", st.bar(s.fill_ratio / 1.5, 10))
                print(
                    f"    {s.yield_shock_bps:+5.0f} bps | P={s.shocked_clean_price:8.3f} | "
                    f"Q={s.demanded_units:9.1f} | Fill={s.fill_ratio*100:6.2f}% [{bar_str}] | "
                    f"Proceeds=${s.issuer_proceeds:13,.2f}"
                )
        st.end_section()

    bench = None
    if benchmark_count > 0:
        bench = run_benchmark(bond_count=benchmark_count)
        st.section(f"5. BENCHMARK ({bench.bond_count:,} SYNTHETIC BONDS) | {bench.os_platform}")
        top_bps = max(
            bench.cold_scalar_throughput_bps,
            bench.warm_scalar_throughput_bps,
            bench.batch_reprice_throughput_bps,
            bench.bucketed_reprice_throughput_bps,
            1.0,
        )
        print(
            f"  Cold Scalar (Sched+Price)  : [{st.bar(bench.cold_scalar_throughput_bps / top_bps, 14)}] "
            f"{bench.cold_scalar_throughput_bps:10,.1f} b/s ({bench.cold_scalar_total_ms:.1f} ms)"
        )
        print(
            f"  Warm Scalar Curve Reprice  : [{st.bar(bench.warm_scalar_throughput_bps / top_bps, 14)}] "
            f"{bench.warm_scalar_throughput_bps:10,.1f} b/s | p50={bench.warm_scalar_p50_us:.1f}us p95={bench.warm_scalar_p95_us:.1f}us p99={bench.warm_scalar_p99_us:.1f}us"
        )
        print(
            f"  Dense Vectorized Batch     : [{st.c('36', st.bar(bench.batch_reprice_throughput_bps / top_bps, 14))}] "
            f"{bench.batch_reprice_throughput_bps:10,.1f} b/s ({bench.batch_reprice_ms:.2f} ms, {bench.batch_reprice_speedup_vs_warm_scalar:.1f}x)"
        )
        print(
            f"  Bucketed Vectorized Batch  : [{st.c('32', st.bar(bench.bucketed_reprice_throughput_bps / top_bps, 14))}] "
            f"{st.c('32', f'{bench.bucketed_reprice_throughput_bps:10,.1f} b/s')} ({bench.bucketed_reprice_ms:.2f} ms, "
            f"{bench.bucketed_speedup_vs_warm_scalar:.1f}x) | Diff={bench.max_batch_scalar_parity_diff:.2e}"
        )
        st.end_section()

    # Build schedules & instantaneous forward curve for dashboard payload
    schedules_map = {
        spec.bond_id: to_json_compatible(
            generate_schedule(spec, calendar=calendar, reference_rates=market.reference_index_rates)
        )
        for spec, _, _, _ in bonds
    }
    pos_units_map = {spec.bond_id: units for spec, units, _, _ in bonds}

    tenors = market.discount_curve.tenors_years
    forwards: list[float] = []
    for idx, t in enumerate(tenors):
        t_prev = 0.0 if idx == 0 else tenors[idx - 1]
        forwards.append(market.discount_curve.forward_rate(t_prev, t))

    payload = {
        "valuation_date": market.valuation_date.isoformat(),
        "bootstrap_max_error": bootstrap_err,
        "curve": to_json_compatible(market.discount_curve),
        "curve_forwards": forwards,
        "position_units": pos_units_map,
        "valuations": to_json_compatible(valuations),
        "krd_profiles": to_json_compatible(krd_profiles),
        "portfolio_risk": to_json_compatible(port_risk),
        "oas_valuations": to_json_compatible(oas_valuations),
        "oas_convexity_curve": oas_convexity_curve,
        "schedules": schedules_map,
        "elasticity_analyses": to_json_compatible(elasticity_reports),
        "benchmark": to_json_compatible(bench) if bench else None,
    }

    st.section("6. ARTIFACTS & TACTILE 3D PWA WORKSTATION")
    if output_path:
        out_file = Path(output_path)
        if not out_file.is_absolute() and not Path("data").exists():
            out_file = REPO_ROOT / out_file
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(f"  JSON Report       : {st.c('32', str(out_file))}")

    print(f"  Dynamic Web UI    : {st.c('36', 'Run `python src/main.py serve` -> http://127.0.0.1:8000')}")
    st.end_section()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="yubi-bond",
        description="Deterministic high-precision bond pricing, OAS lattice, KRD & elasticity CLI",
    )
    sub = parser.add_subparsers(dest="command")

    run_cmd = sub.add_parser("run", help="Run end-to-end portfolio valuation, KRDs, OAS, elasticity & benchmark")
    run_cmd.add_argument("--input", default="data/sample_portfolio.json", help="Portfolio JSON path")
    run_cmd.add_argument("--curve", default="data/sample_curve.json", help="Market curve JSON path")
    run_cmd.add_argument("--output", default="artifacts/pricing_report.json", help="Output JSON path")
    run_cmd.add_argument(
        "--benchmark-count", type=int, default=2000, help="Synthetic bonds to benchmark (0 to skip)"
    )

    bench_cmd = sub.add_parser("benchmark", help="Run throughput and latency percentile benchmark")
    bench_cmd.add_argument("--count", type=int, default=10000, help="Number of synthetic bonds")
    bench_cmd.add_argument("--seed", type=int, default=42, help="Deterministic PRNG seed")

    serve_cmd = sub.add_parser("serve", help="Launch live FastAPI dynamic workstation & REST API")
    serve_cmd.add_argument("--host", default=None, help="Bind host (defaults to 0.0.0.0 if PORT is set, else 127.0.0.1)")
    serve_cmd.add_argument("--port", type=int, default=None, help="Bind port (defaults to $PORT or 8000)")
    serve_cmd.add_argument("--input", default="data/sample_portfolio.json", help="Portfolio JSON path")
    serve_cmd.add_argument("--curve", default="data/sample_curve.json", help="Market curve JSON path")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    import os

    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        return _run_pipeline(
            "data/sample_portfolio.json",
            "data/sample_curve.json",
            "artifacts/pricing_report.json",
            2000,
        )
    if args.command == "run":
        return _run_pipeline(args.input, args.curve, args.output, args.benchmark_count)
    if args.command == "benchmark":
        rep = run_benchmark(bond_count=args.count, seed=args.seed)
        print(json.dumps(to_json_compatible(rep), indent=2))
        return 0
    if args.command == "serve":
        import uvicorn
        from src.api import create_app

        env_port = os.environ.get("PORT")
        host = args.host or ("0.0.0.0" if env_port else "127.0.0.1")
        port = args.port or int(env_port or "8000")
        app = create_app(portfolio_path=args.input, curve_path=args.curve)
        print(f"\nStarting dynamic workstation at http://{host}:{port} (API docs: /docs)")
        uvicorn.run(app, host=host, port=port)
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
