/**
 * YieldForge Pure Deterministic Bond Pricing, Day-Count, Elasticity & Invariant Engine (ESM).
 * Runs identically in browser main thread, Web Worker, and Node.js.
 */

export function isLeapYear(year) {
  return (year % 4 === 0 && year % 100 !== 0) || year % 400 === 0;
}

export function parseISODate(iso) {
  const [y, m, d] = String(iso).split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d));
}

export function formatISODate(dt) {
  const y = dt.getUTCFullYear();
  const m = String(dt.getUTCMonth() + 1).padStart(2, "0");
  const d = String(dt.getUTCDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

export function diffDays(d1, d2) {
  return Math.round((d2.getTime() - d1.getTime()) / 86400000);
}

function daysInMonth(year, month1To12) {
  return new Date(Date.UTC(year, month1To12, 0)).getUTCDate();
}

export function addMonthsUnadjusted(dt, months, eom = true) {
  const y0 = dt.getUTCFullYear();
  const m0 = dt.getUTCMonth();
  const d0 = dt.getUTCDate();
  const total = y0 * 12 + m0 + months;
  const year = Math.floor(total / 12);
  const monthZero = ((total % 12) + 12) % 12;
  const month = monthZero + 1;
  const lastDay = daysInMonth(year, month);
  const origLast = daysInMonth(y0, m0 + 1);
  const day = eom && d0 === origLast ? lastDay : Math.min(d0, lastDay);
  return new Date(Date.UTC(year, monthZero, day));
}

export function adjustBusinessDay(dt, bdc) {
  if (bdc === "UNADJUSTED") return dt;
  const isBiz = (d) => d.getUTCDay() !== 0 && d.getUTCDay() !== 6;
  if (isBiz(dt)) return dt;

  if (bdc === "FOLLOWING") {
    let cur = new Date(dt.getTime());
    while (!isBiz(cur)) cur = new Date(cur.getTime() + 86400000);
    return cur;
  }
  if (bdc === "PRECEDING") {
    let cur = new Date(dt.getTime());
    while (!isBiz(cur)) cur = new Date(cur.getTime() - 86400000);
    return cur;
  }
  // MODIFIED_FOLLOWING
  let cur = new Date(dt.getTime());
  while (!isBiz(cur)) cur = new Date(cur.getTime() + 86400000);
  if (cur.getUTCMonth() !== dt.getUTCMonth()) {
    cur = new Date(dt.getTime());
    while (!isBiz(cur)) cur = new Date(cur.getTime() - 86400000);
  }
  return cur;
}

export function yearFraction(d1, d2, convention, frequency = 2, refStart = null, refEnd = null) {
  if (d2 < d1) throw new Error("end_date precedes start_date");
  if (d1.getTime() === d2.getTime()) return 0.0;

  if (convention === "ACT/360") return diffDays(d1, d2) / 360.0;
  if (convention === "ACT/365F" || convention === "ACT/365") return diffDays(d1, d2) / 365.0;

  if (convention === "ACT/ACT_ISDA" || convention === "ACT/ACT") {
    const y1 = d1.getUTCFullYear();
    const y2 = d2.getUTCFullYear();
    if (y1 === y2) {
      return diffDays(d1, d2) / (isLeapYear(y1) ? 366.0 : 365.0);
    }
    const y1End = new Date(Date.UTC(y1 + 1, 0, 1));
    const y2Start = new Date(Date.UTC(y2, 0, 1));
    const part1 = diffDays(d1, y1End) / (isLeapYear(y1) ? 366.0 : 365.0);
    const full = y2 - y1 - 1;
    const part2 = diffDays(y2Start, d2) / (isLeapYear(y2) ? 366.0 : 365.0);
    return part1 + full + part2;
  }

  if (convention === "ACT/ACT_ICMA") {
    const freq = frequency > 0 ? frequency : 1;
    const step = 12 / freq;
    const rEnd = refEnd || d2;
    const rStart = refStart || addMonthsUnadjusted(rEnd, -step, false);
    if (d1 >= rStart && d2 <= rEnd) {
      return diffDays(d1, d2) / (freq * diffDays(rStart, rEnd));
    }
    let total = 0.0;
    let curEnd = d2;
    while (curEnd > d1) {
      const nStart = addMonthsUnadjusted(curEnd, -step, false);
      const segStart = d1 > nStart ? d1 : nStart;
      total += diffDays(segStart, curEnd) / (freq * diffDays(nStart, curEnd));
      curEnd = nStart;
    }
    return total;
  }

  if (convention === "30/360_US" || convention === "30/360") {
    const y1 = d1.getUTCFullYear(), m1 = d1.getUTCMonth() + 1;
    const y2 = d2.getUTCFullYear(), m2 = d2.getUTCMonth() + 1;
    let day1 = d1.getUTCDate(), day2 = d2.getUTCDate();
    const isFebEom = (d) => d.getUTCMonth() === 1 && d.getUTCDate() === (isLeapYear(d.getUTCFullYear()) ? 29 : 28);
    if (isFebEom(d1) && isFebEom(d2)) day2 = 30;
    if (isFebEom(d1)) day1 = 30;
    if (day2 === 31 && (day1 === 30 || day1 === 31)) day2 = 30;
    if (day1 === 31) day1 = 30;
    return ((y2 - y1) * 360 + (m2 - m1) * 30 + (day2 - day1)) / 360.0;
  }

  if (convention === "30E/360") {
    const y1 = d1.getUTCFullYear(), m1 = d1.getUTCMonth() + 1;
    const y2 = d2.getUTCFullYear(), m2 = d2.getUTCMonth() + 1;
    const day1 = d1.getUTCDate() === 31 ? 30 : d1.getUTCDate();
    const day2 = d2.getUTCDate() === 31 ? 30 : d2.getUTCDate();
    return ((y2 - y1) * 360 + (m2 - m1) * 30 + (day2 - day1)) / 360.0;
  }

  throw new Error(`Unsupported convention: ${convention}`);
}

export function generateScheduleJS(spec) {
  const issue = parseISODate(spec.issue_date);
  const maturity = parseISODate(spec.maturity_date);
  const freq = Number(spec.frequency ?? 2);
  const notional = Number(spec.notional ?? 1000);
  const couponRate = Number(spec.coupon_rate ?? 0);
  const dayCount = spec.day_count || "ACT/ACT_ICMA";
  const bdc = spec.bdc || "MODIFIED_FOLLOWING";
  const stubType = spec.stub_type || "NONE";
  const eom = spec.end_of_month !== false;

  if (maturity <= issue) throw new Error("maturity_date must be after issue_date");
  if (notional <= 0) throw new Error("notional must be positive");

  let rawPeriods = [];
  if (freq === 0) {
    rawPeriods = [[issue, maturity, issue, maturity]];
  } else {
    const step = Math.round(12 / freq);
    if (stubType === "SHORT_LAST" || stubType === "LONG_LAST") {
      const grid = [issue];
      let k = 1;
      while (true) {
        const nxt = addMonthsUnadjusted(issue, k * step, eom);
        if (nxt >= maturity) break;
        grid.push(nxt);
        k += 1;
      }
      if (stubType === "LONG_LAST" && grid.length >= 2) grid.pop();
      grid.push(maturity);
      for (let i = 0; i < grid.length - 1; i++) {
        const aStart = grid[i], aEnd = grid[i + 1];
        const rStart = aStart;
        const rEnd = i === grid.length - 2 ? addMonthsUnadjusted(aStart, step, eom) : aEnd;
        rawPeriods.push([aStart, aEnd, rStart, rEnd]);
      }
    } else {
      const rev = [maturity];
      let k = 1;
      while (true) {
        const prev = addMonthsUnadjusted(maturity, -k * step, eom);
        if (prev <= issue) break;
        rev.push(prev);
        k += 1;
      }
      if (stubType === "LONG_FIRST" && rev.length >= 2) rev.pop();
      rev.push(issue);
      const dates = rev.reverse();
      for (let i = 0; i < dates.length - 1; i++) {
        const aStart = dates[i], aEnd = dates[i + 1];
        const rEnd = aEnd;
        const rStart = i === 0 ? addMonthsUnadjusted(rEnd, -step, eom) : aStart;
        rawPeriods.push([aStart, aEnd, rStart, rEnd]);
      }
    }
  }

  return rawPeriods.map(([aStart, aEnd, rStart, rEnd], idx) => {
    const payDate = adjustBusinessDay(aEnd, bdc);
    const dcf = yearFraction(aStart, aEnd, dayCount, freq, rStart, rEnd);
    const coupon = freq === 0 ? 0.0 : notional * couponRate * dcf;
    const principal = idx === rawPeriods.length - 1 ? notional : 0.0;
    return {
      period_index: idx + 1,
      accrual_start: formatISODate(aStart),
      accrual_end: formatISODate(aEnd),
      payment_date: formatISODate(payDate),
      _aStart: aStart,
      _aEnd: aEnd,
      _payDate: payDate,
      _rStart: rStart,
      _rEnd: rEnd,
      day_count_fraction: dcf,
      coupon_rate: freq === 0 ? 0.0 : couponRate,
      beginning_notional: notional,
      coupon_amount: coupon,
      principal_amount: principal,
      total_cash_flow: coupon + principal,
    };
  });
}

export function accruedInterestJS(spec, sched, settleDt) {
  const freq = Number(spec.frequency ?? 2);
  if (freq === 0) return 0.0;
  const issue = parseISODate(spec.issue_date);
  const maturity = parseISODate(spec.maturity_date);
  if (settleDt <= issue || settleDt >= maturity) return 0.0;

  const dayCount = spec.day_count || "ACT/ACT_ICMA";
  for (const p of sched) {
    if (p._aStart <= settleDt && settleDt < p._aEnd) {
      if (settleDt.getTime() === p._aStart.getTime()) return 0.0;
      const accDcf = yearFraction(p._aStart, settleDt, dayCount, freq, p._rStart, p._rEnd);
      return p.beginning_notional * p.coupon_rate * accDcf;
    }
  }
  return 0.0;
}

function periodUnitsFromSettlement(spec, future, settleDt) {
  const freq = Number(spec.frequency ?? 2);
  const compFreq = freq === 0 ? 1 : freq;
  const dayCount = spec.day_count || "ACT/ACT_ICMA";
  const uVals = [];
  const cfs = [];

  if (freq === 0) {
    for (const p of future) {
      uVals.push(yearFraction(settleDt, p._aEnd, dayCount, 1, p._rStart, p._rEnd));
      cfs.push(p.total_cash_flow);
    }
    return { uVals, cfs, compFreq: 1 };
  }

  for (let i = 0; i < future.length; i++) {
    const p = future[i];
    if (i === 0) {
      uVals.push(yearFraction(settleDt, p._aEnd, dayCount, freq, p._rStart, p._rEnd) * compFreq);
    } else {
      uVals.push(uVals[uVals.length - 1] + p.day_count_fraction * compFreq);
    }
    cfs.push(p.total_cash_flow);
  }
  return { uVals, cfs, compFreq };
}

function pvAndDerivatives(uVals, cfs, compFreq, ytm) {
  const base = 1.0 + ytm / compFreq;
  if (base <= 0.0) throw new Error("Yield violates 1 + y/m > 0");
  let pv = 0.0, dp = 0.0, d2p = 0.0;
  const invM = 1.0 / compFreq;
  const invM2 = invM * invM;
  for (let i = 0; i < cfs.length; i++) {
    const u = uVals[i], cf = cfs[i];
    const df = Math.pow(base, -u);
    const pvI = cf * df;
    pv += pvI;
    dp -= pvI * (u * invM) / base;
    d2p += pvI * (u * (u + 1.0) * invM2) / (base * base);
  }
  return { pv, dp, d2p };
}

export function priceBondFromYtmJS(spec, ytm, settlementIso) {
  const settleDt = parseISODate(settlementIso);
  const sched = generateScheduleJS(spec);
  const future = sched.filter((p) => p._payDate > settleDt);
  if (!future.length) throw new Error("No future cash flows after settlement date");

  const { uVals, cfs, compFreq } = periodUnitsFromSettlement(spec, future, settleDt);
  const { pv, dp, d2p } = pvAndDerivatives(uVals, cfs, compFreq, ytm);
  const accrued = accruedInterestJS(spec, sched, settleDt);
  const clean = pv - accrued;
  const modDur = -dp / pv;
  const macDur = modDur * (1.0 + ytm / compFreq);
  const convexity = d2p / pv;
  const dv01 = pv * modDur * 1e-4;

  const enrichedSched = sched.map((p) => {
    const idx = future.indexOf(p);
    const isFuture = idx >= 0;
    const df = isFuture ? Math.pow(1.0 + ytm / compFreq, -uVals[idx]) : 0.0;
    return {
      period_index: p.period_index,
      accrual_start: p.accrual_start,
      accrual_end: p.accrual_end,
      payment_date: p.payment_date,
      day_count_fraction: p.day_count_fraction,
      coupon_rate: p.coupon_rate,
      beginning_notional: p.beginning_notional,
      coupon_amount: p.coupon_amount,
      principal_amount: p.principal_amount,
      total_cash_flow: p.total_cash_flow,
      is_future: isFuture,
      discount_factor: df,
      present_value: p.total_cash_flow * df,
    };
  });

  return {
    bond_id: spec.bond_id || "BOND-1",
    settlement_date: settlementIso,
    clean_price: clean,
    dirty_price: pv,
    accrued_interest: accrued,
    ytm,
    macaulay_duration: macDur,
    modified_duration: modDur,
    convexity,
    dv01,
    schedule: enrichedSched,
  };
}

export function solveYtmJS(spec, targetPrice, settlementIso, isClean = true) {
  const settleDt = parseISODate(settlementIso);
  const sched = generateScheduleJS(spec);
  const future = sched.filter((p) => p._payDate > settleDt);
  if (!future.length) throw new Error("No future cash flows after settlement date");

  const accrued = accruedInterestJS(spec, sched, settleDt);
  const targetDirty = isClean ? targetPrice + accrued : targetPrice;
  if (targetDirty <= 0) throw new Error("Target dirty price must be positive");

  const { uVals, cfs, compFreq } = periodUnitsFromSettlement(spec, future, settleDt);
  let lo = -0.9 * compFreq + 1e-4;
  let hi = 0.25;

  const evalFn = (y) => {
    const { pv, dp } = pvAndDerivatives(uVals, cfs, compFreq, y);
    return { f: pv - targetDirty, df: dp };
  };

  let fLo = evalFn(lo).f;
  for (let i = 0; i < 30 && fLo < 0; i++) {
    lo = lo - 0.5 * (compFreq + lo);
    fLo = evalFn(lo).f;
  }
  let fHi = evalFn(hi).f;
  for (let i = 0; i < 40 && fHi > 0; i++) {
    hi *= 2.0;
    fHi = evalFn(hi).f;
  }
  if (fLo < 0 || fHi > 0) throw new Error("Unable to bracket YTM for target price");

  let y = Number(spec.coupon_rate ?? 0.07);
  if (!(y > lo && y < hi)) y = 0.5 * (lo + hi);

  for (let iter = 0; iter < 100; iter++) {
    const { f, df } = evalFn(y);
    if (Math.abs(f) <= 1e-12) return y;
    if (f > 0) lo = y;
    else hi = y;
    if (Math.abs(hi - lo) <= 1e-12 * Math.max(1, Math.abs(y))) return 0.5 * (lo + hi);
    if (Math.abs(df) > 1e-16) {
      const cand = y - f / df;
      if (cand > lo && cand < hi) {
        y = cand;
        continue;
      }
    }
    y = 0.5 * (lo + hi);
  }
  return 0.5 * (lo + hi);
}

export function buildElasticitySurfaceJS(spec, settlementIso, baseYtm, supplyUnits, demandShockPct = 0, elasticityScale = 1.0) {
  const shocksBps = [-200, -150, -100, -50, 0, 50, 100, 150, 200];
  const elastGrid = [0.6, 1.0, 1.4, 1.8, 2.2, 2.6, 3.0].map((e) => Number((e * elasticityScale).toFixed(2)));
  const baseVal = priceBondFromYtmJS(spec, baseYtm, settlementIso);
  const pRef = baseVal.clean_price;
  const q0 = supplyUnits * (1.0 + demandShockPct / 100.0) * 1.15;

  const surface = [];
  for (const e of elastGrid) {
    const row = [];
    for (const s of shocksBps) {
      const y = Math.max(-0.08, baseYtm + s * 1e-4);
      const val = priceBondFromYtmJS(spec, y, settlementIso);
      const q = q0 * Math.pow(val.clean_price / pRef, -e);
      row.push({
        shock_bps: s,
        ytm: y,
        price: val.clean_price,
        elasticity: e,
        demand: q,
        fill_ratio: Math.min(1, q / supplyUnits),
      });
    }
    surface.push(row);
  }

  // Mid cross-section at e_mid = 1.8 * elasticityScale
  const midIdx = Math.floor(elastGrid.length / 2);
  const crossSection = surface[midIdx];
  const eMid = elastGrid[midIdx];
  const clearingPrice = pRef * Math.pow(supplyUnits / q0, -1.0 / eMid);
  const clearingYtm = solveYtmJS(spec, clearingPrice, settlementIso, true);

  return {
    shocksBps,
    elastGrid,
    surface,
    crossSection,
    clearingPrice,
    clearingYtm,
    supplyUnits,
    pointElasticity: -eMid,
  };
}

export function runClientInvariantsJS(spec, ytm, settlementIso) {
  const t0 = performance.now();

  // 1. Price-yield monotonicity
  const yields = [-0.08, 0.0, 0.05, 0.12, 0.25];
  let monoViol = 0;
  let prevP = Infinity;
  for (const y of yields) {
    const v = priceBondFromYtmJS(spec, y, settlementIso);
    if (!(v.dirty_price < prevP)) monoViol += 1;
    prevP = v.dirty_price;
  }

  // 2. |Dirty - (Clean + Accrued)| < 1e-9
  const cur = priceBondFromYtmJS(spec, ytm, settlementIso);
  const identityErr = Math.abs(cur.dirty_price - (cur.clean_price + cur.accrued_interest));

  // 3. Par-pricing parity when coupon == yield on coupon date
  const parSpec = {
    bond_id: "PAR-CTRL",
    issue_date: "2025-06-15",
    maturity_date: "2030-06-15",
    coupon_rate: 0.075,
    notional: 1000,
    frequency: 2,
    day_count: "ACT/ACT_ICMA",
    bdc: "UNADJUSTED",
  };
  const parVal = priceBondFromYtmJS(parSpec, 0.075, "2026-06-15");
  const parErr = Math.max(Math.abs(parVal.clean_price - 1000.0), Math.abs(parVal.accrued_interest));

  // 4. Non-negative cash flows & zero NaN/Inf
  const sched = generateScheduleJS(spec);
  const negFlows = sched.filter((p) => p.coupon_amount < 0 || p.principal_amount < 0).length;
  const nonFinite = [cur.clean_price, cur.dirty_price, cur.accrued_interest, cur.ytm, cur.modified_duration, cur.convexity, cur.dv01]
    .filter((x) => !Number.isFinite(x)).length;

  // 5. Bit-for-bit determinism
  const runB = priceBondFromYtmJS(spec, ytm, settlementIso);
  const detDiff = Math.abs(cur.dirty_price - runB.dirty_price) + Math.abs(cur.dv01 - runB.dv01);

  return {
    all_passed: monoViol === 0 && identityErr < 1e-9 && parErr < 1e-9 && negFlows === 0 && nonFinite === 0 && detDiff === 0,
    elapsed_ms: performance.now() - t0,
    checks: [
      { key: "mono", name: "Price–Yield Strict Monotonicity", passed: monoViol === 0, measured_value: `${monoViol} violations`, threshold: "0 violations", details: "Verified across -8% to +25% yields" },
      { key: "parity", name: "|Dirty - (Clean + Accrued)| < 1e-9", passed: identityErr < 1e-9, measured_value: identityErr.toExponential(2), threshold: "< 1.00e-09", details: "Exact clean/dirty/accrued accounting split" },
      { key: "par", name: "Par-Pricing Parity (Coupon == Yield)", passed: parErr < 1e-9, measured_value: parErr.toExponential(2), threshold: "< 1.00e-09", details: "Coupon == YTM on coupon date => Clean == 1000" },
      { key: "nonneg", name: "Non-Negative Cash Flows & Finite", passed: negFlows === 0 && nonFinite === 0, measured_value: `${negFlows} neg | ${nonFinite} NaN`, threshold: "0 violations", details: `${sched.length} periods checked` },
      { key: "det", name: "Bit-for-Bit Determinism", passed: detDiff === 0, measured_value: detDiff.toExponential(2), threshold: "0.00e+00", details: "Repeated evaluations produce identical IEEE-754 bits" },
    ],
  };
}
