"""Reproducible latency percentile and throughput benchmark runner."""

from __future__ import annotations

import os
import platform
import time
from dataclasses import dataclass

import numpy as np

from src.batch import (
    prepare_batch_portfolio,
    prepare_bucketed_batch_portfolio,
    reprice_bucketed_batch,
    reprice_prepared_batch,
)
from src.data_gen import generate_synthetic_bonds, make_default_market
from src.pricing import price_bond_from_curve, value_bond
from src.schedule import generate_schedule


@dataclass(frozen=True)
class BenchmarkReport:
    """Empirical latency and throughput statistics plus runtime environment metadata."""

    bond_count: int
    python_version: str
    numpy_version: str
    os_platform: str
    cpu_count: int
    cold_scalar_total_ms: float
    cold_scalar_throughput_bps: float
    warm_scalar_total_ms: float
    warm_scalar_throughput_bps: float
    warm_scalar_p50_us: float
    warm_scalar_p95_us: float
    warm_scalar_p99_us: float
    full_val_total_ms: float
    full_val_throughput_bps: float
    batch_prepare_ms: float
    batch_reprice_ms: float
    batch_reprice_throughput_bps: float
    batch_reprice_speedup_vs_warm_scalar: float
    bucketed_reprice_ms: float
    bucketed_reprice_throughput_bps: float
    bucketed_speedup_vs_warm_scalar: float
    max_batch_scalar_parity_diff: float


def run_benchmark(bond_count: int = 5000, seed: int = 42) -> BenchmarkReport:
    """Measure cold schedule+price, warm scalar repricing, and vectorized NumPy repricing."""
    market = make_default_market()
    specs = generate_synthetic_bonds(bond_count, seed=seed, valuation_date=market.valuation_date)
    spreads = [(i % 9) * 15.0 for i in range(bond_count)]
    settle = market.valuation_date

    # Warmup
    for spec in specs[:25]:
        price_bond_from_curve(spec, market.discount_curve, settle, z_spread_bps=50.0)

    # Cap scalar timing slice at 5,000 bonds when benchmarking 25k-100k+ universes
    scalar_n = min(bond_count, 5000)

    # 1. Cold scalar pricing (schedule generation + curve discounting)
    t_cold0 = time.perf_counter()
    schedules = []
    for spec, sp in zip(specs[:scalar_n], spreads[:scalar_n]):
        sched = generate_schedule(spec, reference_rates=market.reference_index_rates)
        schedules.append(sched)
        price_bond_from_curve(spec, market.discount_curve, settle, z_spread_bps=sp, schedule=sched)
    t_cold1 = time.perf_counter()
    cold_s = t_cold1 - t_cold0

    # 2. Warm scalar repricing (pre-generated schedule -> realistic intraday curve tick path)
    latencies_ns: list[int] = []
    scalar_dirty: list[float] = []
    t_warm0 = time.perf_counter()
    for spec, sched, sp in zip(specs[:scalar_n], schedules, spreads[:scalar_n]):
        s0 = time.perf_counter_ns()
        _, dirty, _ = price_bond_from_curve(
            spec, market.discount_curve, settle, z_spread_bps=sp, schedule=sched
        )
        s1 = time.perf_counter_ns()
        latencies_ns.append(s1 - s0)
        scalar_dirty.append(dirty)
    t_warm1 = time.perf_counter()
    warm_s = t_warm1 - t_warm0
    warm_bps = scalar_n / warm_s

    lat_us = np.array(latencies_ns, dtype=np.float64) / 1000.0
    p50_us = float(np.percentile(lat_us, 50))
    p95_us = float(np.percentile(lat_us, 95))
    p99_us = float(np.percentile(lat_us, 99))

    # 3. Full valuation (schedule + curve price + YTM solve + analytic & bump sensitivities)
    val_subset = min(bond_count, 1000)
    t_full0 = time.perf_counter()
    for spec, sp in zip(specs[:val_subset], spreads[:val_subset]):
        value_bond(spec, market, z_spread_bps=sp, settlement_date=settle)
    t_full1 = time.perf_counter()
    full_val_s = t_full1 - t_full0

    # 4. Vectorized NumPy batch prepare + warm repricing across full bond_count
    t_prep0 = time.perf_counter()
    prepared = prepare_batch_portfolio(
        specs, market, z_spreads_bps=spreads, settlement_date=settle
    )
    t_prep1 = time.perf_counter()

    t_vec0 = time.perf_counter()
    batch_res = reprice_prepared_batch(prepared, market.discount_curve)
    t_vec1 = time.perf_counter()

    # 5. Length-bucketed NumPy batch repricing (eliminates zero-padding bloat)
    bucketed = prepare_bucketed_batch_portfolio(
        specs, market, z_spreads_bps=spreads, settlement_date=settle
    )
    t_bkt0 = time.perf_counter()
    bucket_res = reprice_bucketed_batch(bucketed, market.discount_curve)
    t_bkt1 = time.perf_counter()

    prep_s = t_prep1 - t_prep0
    vec_s = t_vec1 - t_vec0
    bkt_s = t_bkt1 - t_bkt0
    max_parity_diff = float(
        max(
            np.max(np.abs(batch_res.dirty_prices[:scalar_n] - np.array(scalar_dirty))),
            np.max(np.abs(bucket_res.dirty_prices[:scalar_n] - np.array(scalar_dirty))),
        )
    )

    dense_bps = bond_count / vec_s if vec_s > 0 else 0.0
    bkt_bps = bond_count / bkt_s if bkt_s > 0 else 0.0

    return BenchmarkReport(
        bond_count=bond_count,
        python_version=platform.python_version(),
        numpy_version=np.__version__,
        os_platform=f"{platform.system()} {platform.release()} ({platform.machine()})",
        cpu_count=os.cpu_count() or 1,
        cold_scalar_total_ms=cold_s * 1000.0,
        cold_scalar_throughput_bps=scalar_n / cold_s,
        warm_scalar_total_ms=warm_s * 1000.0,
        warm_scalar_throughput_bps=warm_bps,
        warm_scalar_p50_us=p50_us,
        warm_scalar_p95_us=p95_us,
        warm_scalar_p99_us=p99_us,
        full_val_total_ms=full_val_s * 1000.0,
        full_val_throughput_bps=val_subset / full_val_s,
        batch_prepare_ms=prep_s * 1000.0,
        batch_reprice_ms=vec_s * 1000.0,
        batch_reprice_throughput_bps=dense_bps,
        batch_reprice_speedup_vs_warm_scalar=dense_bps / warm_bps if warm_bps > 0 else 0.0,
        bucketed_reprice_ms=bkt_s * 1000.0,
        bucketed_reprice_throughput_bps=bkt_bps,
        bucketed_speedup_vs_warm_scalar=bkt_bps / warm_bps if warm_bps > 0 else 0.0,
        max_batch_scalar_parity_diff=max_parity_diff,
    )
