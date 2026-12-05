/**
 * Dedicated Web Worker executing 1,000 - 50,000 synthetic bond valuations off the 3D UI thread.
 */

import { priceBondFromYtmJS } from "./bondEngine.js";

function mulberry32(seed) {
  let a = seed >>> 0;
  return function () {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

self.onmessage = (evt) => {
  const { count = 5000, seed = 42 } = evt.data || {};
  const rng = mulberry32(seed);
  const dcs = ["ACT/365F", "ACT/360", "30/360_US", "ACT/ACT_ISDA", "ACT/ACT_ICMA"];
  const freqs = [1, 2, 4, 0];

  const specs = new Array(count);
  const ytms = new Array(count);
  for (let i = 0; i < count; i++) {
    const freq = freqs[i % freqs.length];
    const tenorYears = 2 + Math.floor(rng() * 12);
    const matYear = 2026 + tenorYears;
    specs[i] = {
      bond_id: `WK-${i}`,
      issue_date: "2024-06-15",
      maturity_date: `${matYear}-06-15`,
      coupon_rate: freq === 0 ? 0 : 0.05 + rng() * 0.055,
      notional: 1000,
      frequency: freq,
      day_count: dcs[i % dcs.length],
      bdc: "MODIFIED_FOLLOWING",
    };
    ytms[i] = 0.045 + rng() * 0.06;
  }

  const latenciesUs = new Float64Array(count);
  let checksum = 0;
  const tStart = performance.now();
  const reportStep = Math.max(250, Math.floor(count / 10));

  for (let i = 0; i < count; i++) {
    const s0 = performance.now();
    const res = priceBondFromYtmJS(specs[i], ytms[i], "2026-06-17");
    const s1 = performance.now();
    latenciesUs[i] = Math.max(0.5, (s1 - s0) * 1000.0);
    checksum += res.dirty_price;

    if ((i + 1) % reportStep === 0) {
      self.postMessage({ type: "progress", done: i + 1, total: count });
    }
  }

  const totalMs = performance.now() - tStart;
  const sorted = Float64Array.from(latenciesUs).sort();
  const pct = (p) => sorted[Math.min(count - 1, Math.floor((p / 100) * count))];

  // Build 10-bin latency histogram up to 99th percentile
  const maxBin = Math.max(10, pct(99) * 1.15);
  const bins = new Array(10).fill(0);
  const binWidth = maxBin / 10;
  for (let i = 0; i < count; i++) {
    const idx = Math.min(9, Math.floor(latenciesUs[i] / binWidth));
    bins[idx] += 1;
  }

  self.postMessage({
    type: "done",
    count,
    total_ms: totalMs,
    throughput_bps: (count / totalMs) * 1000.0,
    p50_us: pct(50),
    p95_us: pct(95),
    p99_us: pct(99),
    histogram: bins.map((cnt, bIdx) => ({
      label: `${(bIdx * binWidth).toFixed(0)}-${((bIdx + 1) * binWidth).toFixed(0)}us`,
      count: cnt,
    })),
    checksum,
  });
};
