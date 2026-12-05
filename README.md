# YieldForge — High-Precision Bond Pricing Engine

> **Yubi Wealth Engineering Campus Challenge — Round 1 (Problem 1)**  
> **Candidate:** Akshat Pandey (`akshat2805p`) · VIT Bhopal  
> **Stack:** Python 3.12 · NumPy · FastAPI · SQLite · Three.js WebGL · Offline PWA · Unicode/ANSI CLI

Deterministic fixed-income valuation, OAS lattice pricing, demand elasticity modeling, and vectorized batch benchmarking — delivered through a tactile 3D workstation, an interactive CLI terminal, and a hardened FastAPI + SQLite backend.

---

## Quick Start

```bash
# 1. Run all tests, invariants, valuation pipeline & 2,000-bond benchmark
python src/main.py

# 2. Launch the live Tactile 3D PWA, REST API & Interactive Web CLI
python src/main.py serve
# Open http://127.0.0.1:8000  (API Docs: http://127.0.0.1:8000/docs)
```

<details>
<summary><strong>Docker &amp; Individual Test Commands</strong></summary>

```bash
# Batch grading container (runs pytest + CLI pipeline)
docker build -t yubi-bond-engine . && docker run --rm yubi-bond-engine

# Hosted web container
docker run -p 8000:8000 yubi-bond-engine uvicorn src.api:app --host 0.0.0.0 --port 8000

# Individual verification suites & custom 10k benchmark
python -m pytest -v
node --test src/web/engine/bondEngine.test.mjs
python -m src.cli benchmark --count 10000 --seed 42
```

</details>

---

## Execution Flow

```text
  Market Quotes & Portfolio (data/sample_curve.json, data/sample_portfolio.json)
        │
        ▼
  Zero-Curve Bootstrap (bootstrap.py) ──► Decimal Day-Count & Schedules (day_count.py, schedule.py)
        │
        ├──► Safeguarded YTM / Inverse / 34-digit Audit (pricing.py)
        ├──► 60-Step Calibrated BDT Option Lattice (oas_tree.py)
        ├──► KRD Ladder (0.5Y–30Y) & Macro Stress Matrix (risk.py)
        ├──► Demand Elasticity & Clearing Solver (elasticity.py)
        └──► Length-Bucketed NumPy Batch Engine (batch.py)
        │
        ▼
  Outputs ──► Framed ANSI/Unicode CLI + JSON Artifact (cli.py)
          ──► Offline Tactile 3D PWA + Live Web CLI + SQLite Auth (api.py, src/web/)
```

---

## Core Capabilities

| Module | Highlights & Precision Guarantees |
| :--- | :--- |
| **Curve & Schedules** | Log-linear DF swap/deposit bootstrapping (`< 1e-13` error); exact `Decimal` schedules across 6 day-count conventions (`ACT/360`, `ACT/365F`, `ACT/ACT_ISDA`, `ACT/ACT_ICMA`, `30/360_US`, `30E/360`), stubs, step-ups, amortizers & FRNs. |
| **Pricing & Risk** | Safeguarded Newton-Raphson + bisection YTM (`-12%` to `+175%`), Clean/Dirty/Accrued (`<= 1e-9` parity diff), Z-spread, Macaulay/Modified Duration, Convexity, DV01, KRDs, and 60-step BDT callable/puttable OAS. |
| **Elasticity & Batch** | Multi-tier auction clearing solver & `±200 bps` fill grids; length-bucketed NumPy repricing reaching **325,998.4 bonds/s** (2,000-bond warm batch in `6.13 ms`, max diff `7.28e-12`). |
| **Tactile 3D PWA & CLI** | Solid-matte zero-glassmorphism UI, 3 themes (*Obsidian*, *Titanium*, *Amber*), hover-on-reveal navbar, Three.js 3D Cash-Flow Skyline & Elasticity Surface, 3D logo splash, 7-step guided tour, Web Worker batcher (1k–50k), interactive CLI terminal, and installable offline Service Worker (`sw.js`). |

---

## Verification

| Suite | Scope | Command |
| :--- | :--- | :--- |
| **Python Unit, Edge & Invariants** | 32 tests covering conventions, conservation, BDT bounds, API & auth isolation | `python -m pytest -v` |
| **Offline JS Engine** | 2 tests covering leap years, par theorem & inverse YTM parity | `node --test src/web/engine/bondEngine.test.mjs` |

---

## Repository Structure

```text
yubi-challenge-akshat2805p/
├── README.md                  # Quick start, architecture flow & guide
├── SUBMISSION.md              # Engineering write-up & benchmark analysis (<= 800 words)
├── Dockerfile                 # Unified batch evaluation & web container
├── pyproject.toml             # Pinned Python configuration & metadata
├── requirements.txt           # Pinned Python dependencies
├── package.json               # Pinned Three.js dependency (0.170.0)
├── Makefile                   # run / test / bench shortcuts
├── data/                      # Sample curve & multi-convention bond portfolio
├── src/
│   ├── main.py                # Single-command runner (pytest + CLI / serve)
│   ├── cli.py                 # ANSI/Unicode CLI & benchmark runner
│   ├── api.py & auth.py       # FastAPI workstation & SQLite user workspaces
│   ├── *.py                   # Quantitative core (pricing, bootstrap, oas_tree, risk, batch, elasticity)
│   └── web/                   # Modular Tactile 3D PWA, Three.js scenes, Web Worker & Web CLI
└── tests/                     # 32 automated Python tests (unit, edge-case, invariant, API)
```
