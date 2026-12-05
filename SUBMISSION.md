**Submission Header:** Problem 1 – High-Precision Bond Pricing Engine  
**Candidate Name:** Akshat Pandey  
**Institution & Roll Identifier:** VIT Bhopal University | `23BCE11570`  
**GitHub Repository Link:** https://github.com/akshat2805p/yubi-challenge  
**Target Commit Hash:** `<TARGET_COMMIT_SHA>`

---

## 1. Problem Definition
Fixed-income desks require deterministic valuation across heterogeneous term sheets without rounding drift or solver failure. The engine must bootstrap raw market quotes into zero curves, generate exact schedules across six day-count conventions and embedded options, compute key-rate and option-adjusted risks, and model primary-issuance demand elasticity under yield shocks.

## 2. Solution Approach with Usecase
An analyst or issuance desk feeds market quotes (`sample_curve.json`) and portfolio specs (`sample_portfolio.json`):
1. Bootstrap deposit and par-swap quotes into a continuous zero curve (`bootstrap_zero_curve`), verifying par repricing error `< 1e-13`.
2. Build exact `Decimal` schedules and accrued interest for bullets, step-ups, amortizers, FRNs, stubs, zero-coupons, and callable/puttable bonds.
3. Value each bond via curve discounting, safeguarded YTM/Z-spread solvers, 60-step BDT option lattice (`price_bond_oas_tree`), and KRD ladders (`0.5Y..30Y`), cross-checked against a 34-digit `Decimal` audit path.
4. Solve clearing prices, proceeds-optimal levels, and `±200 bps` shock fill ratios for demand books, then emit structured reports to both CLI and the interactive Tactile 3D PWA.
5. **Key Trade-off:** Separating static `Decimal` schedule construction from `float64`/NumPy lattice and curve math prevents penny-drift while delivering high-throughput vectorized batch repricing.

## 3. User Interface Design
- **Interactive Unicode/ANSI CLI (`python src/main.py`):** Runs all 32 pytest tests and outputs framed Unicode/ANSI tables for bond valuations, BDT lattice OAS, visual KRD bars, stress P&L, demand clearing, and benchmark bars in one command.
- **Tactile 3D PWA & Web CLI (`python src/main.py serve`):** Offline-installable solid-matte workstation (`src/web/`) with zero glassmorphism, hover-on-reveal navbar, 3 live themes (*Obsidian*, *Titanium*, *Bloomberg Amber*), 3D Three.js intro splash, 7-step guided tour, WebGL Cash-Flow Skyline & Elasticity Surface, Web Worker 1k–50k batcher, interactive Web CLI console, SQLite auth, and in-page technical docs.

## 4. System Architecture & Technical Approach
- **Curve & Schedules (`bootstrap.py`, `day_count.py`, `schedule.py`):** Sequential log-linear DF bootstrapping; `Decimal` year fractions (`ACT/360`, `ACT/365F`, `ACT/ACT_ISDA`, `ACT/ACT_ICMA` long-stub splitting, `30/360_US`, `30E/360`); EOM preservation.
- **Pricing & OAS Lattice (`pricing.py`, `oas_tree.py`):** Analytic `dP/dy` Newton-Raphson safeguarded inside `[lo, hi]` with bisection fallback across `-12%` to `+175%` yields; Arrow-Debreu calibrated lognormal BDT lattice pricing call/put exercise boundaries and negative convexity.
- **Risk & Bucketed Batch (`risk.py`, `batch.py`):** Localized tent-function KRDs summing to Effective Duration; length-bucketed NumPy `(N_b × M_b)` matrices eliminating zero-padding waste.
- **Elasticity & Offline Engine (`elasticity.py`, `bondEngine.js`):** Multi-tier `DemandCurve` aggregation with reservation caps, bisection clearing, shock-grid fill evaluation, and mirrored deterministic JavaScript Web Worker math (`bondEngine.test.mjs`).

## 5. Invariants, Concurrency & Edge Conditions
32 Python tests (`tests/`) + 2 Node.js tests verify:
- **Exactness:** Bootstrap par repricing `< 1e-10`; `sum(principal) == notional` in `Decimal`; `|float - decimal| <= 1e-9`; `|bucketed - scalar| <= 1e-10`.
- **Risk & Option Bounds:** `|sum(KRD) - EffDur| < 5e-4`; `P_callable <= P_straight <= P_puttable`; callable negative convexity near strike; monotonic price-yield and demand curves; SQLite workspace isolation.
- **Safety & UI Guardrails:** Immutable dataclasses ensure thread/process safety; automated tests enforce presence of PWA/3D assets and zero `backdrop-filter` or `blur(`.
- **Edge Cases:** Leap `2024` vs non-leap `2100`, Feb EOM rolls, long/short stubs, 1-day maturity, negative/zero/175% yields, and demand reservation cliffs.

## 6. Empirical Benchmarks & Performance Metrics
Measured on **Windows 11 (AMD64), Python 3.12.10, NumPy 1.26.4** (`seed=42`):
- **2,000 Bonds (`src/main.py`):** Cold scalar `1,607.2 bonds/s` (`1,244.4 ms`); warm scalar `12,546.3 bonds/s` (`p50=36.5 us`, `p95=342.1 us`, `p99=507.5 us`); dense batch `66,046.7 bonds/s` (`5.3x`); **bucketed batch `270,958.7 bonds/s` (`7.38 ms`, `21.6x` speedup)**, max diff **`7.28e-12`**.

## 7. Trade-Off Analysis & Scalability Limits
Dense `(N × M_max)` padding spills L3 cache at large bond counts compared to length-bucketed NumPy tensors. At **10x scale** (100,000 bonds), two bottlenecks remain:
1. Single-core Python `Decimal` schedule construction.
2. Serial 60-step BDT lattice calibration for large callable universes.
**Remediation:** Shard cold schedule generation and BDT tree pricing across `multiprocessing` workers (safe because `BondSpec` is immutable), or compile inner loops via `pybind11`.

## 8. AI Assistance Audit Log (Mandatory)
- **Tools Used:** Gemini / Antigravity (module scaffolding, test generation, UI & CLI engineering).
- **Bugs Caught & Fixed:** First, `batch.py`'s `np.interp` on `log_linear_df` omitted a `(0.0, 0.0)` knot anchor, clamping `0 < t < 0.25` cash flows to `ln DF(0.25)` (`0.4238` error caught by `test_invariant_decimal_float_and_batch_parity`; fixed to `7.28e-12`). Second, `oas_tree.py` bumps were widened to `25 bps` to avoid discrete lattice-node stepping artifacts on near-ATM callables (`-54.51` OAS convexity on `CALL-INFRA-33`). Third, Three.js mobile container minimum widths (`320px`) were constrained to `220px` with `min-width: 0` grid rules to eliminate phone viewport horizontal overflow.
