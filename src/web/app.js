/**
 * YieldForge Tactile 3D PWA Application Controller
 * - Pure deterministic offline/online bond engine + Three.js 3D Cash-Flow Skyline & Elasticity Surface
 * - Dedicated Web Worker for 1,000 - 50,000 bond batching
 * - Live Theme (Obsidian / Titanium / Amber) & Layout (Compact / Showcase / Split) switchers
 * - Installable PWA (Service Worker + beforeinstallprompt) & SQLite Auth
 */

import {
  buildElasticitySurfaceJS,
  priceBondFromYtmJS,
  runClientInvariantsJS,
  solveYtmJS,
} from "./engine/bondEngine.js";
import { CashFlow3DScene } from "./components/3d/cashflow3d.js";
import { Elasticity3DScene } from "./components/3d/elasticity3d.js";
import { Logo3DSplash } from "./components/3d/logoSplash3d.js";
import { GuidedTour } from "./components/ui/tour.js";
import { WebCLIConsole } from "./components/ui/cliConsole.js";
import {
  animateTabularCounter,
  applyWorkspaceLayout,
  applyWorkspaceTheme,
  bindTactileTiltCards,
} from "./components/ui/tactile.js";

const PRESETS = {
  gov: {
    bond_id: "US-GOV-10Y",
    notional: 1000,
    coupon_pct: 6.85,
    frequency: 2,
    issue_date: "2024-06-15",
    settlement_date: "2026-06-17",
    maturity_date: "2034-06-15",
    day_count: "ACT/ACT_ICMA",
    bdc: "MODIFIED_FOLLOWING",
    stub_type: "NONE",
    ytm_pct: 6.95,
  },
  corp: {
    bond_id: "CORP-AA-5Y",
    notional: 1000,
    coupon_pct: 8.40,
    frequency: 2,
    issue_date: "2025-02-28",
    settlement_date: "2026-06-17",
    maturity_date: "2031-02-28",
    day_count: "30/360_US",
    bdc: "MODIFIED_FOLLOWING",
    stub_type: "NONE",
    ytm_pct: 8.65,
  },
  zero: {
    bond_id: "ZERO-STRIP-10Y",
    notional: 1000,
    coupon_pct: 0.0,
    frequency: 0,
    issue_date: "2026-01-01",
    settlement_date: "2026-06-17",
    maturity_date: "2036-01-01",
    day_count: "ACT/ACT_ISDA",
    bdc: "UNADJUSTED",
    stub_type: "NONE",
    ytm_pct: 7.45,
  },
  stub: {
    bond_id: "EURO-STUB-28",
    notional: 1000,
    coupon_pct: 6.80,
    frequency: 2,
    issue_date: "2026-01-10",
    settlement_date: "2026-06-17",
    maturity_date: "2028-11-30",
    day_count: "30E/360",
    bdc: "PRECEDING",
    stub_type: "LONG_FIRST",
    ytm_pct: 7.60,
  },
};

let API_BASE = "";
let AUTH_TOKEN = localStorage.getItem("yieldforge_token") || "";
let DEFERRED_INSTALL_PROMPT = null;
let CURRENT_VAL = null;
let CURRENT_SPEC = null;
let CF_REVERSED = false;
let PORTFOLIO_BOOK = [];

let cfSceneWorkbench = null;
let cfSceneFull = null;
let elScene3d = null;
let splashScene = null;
let splashTimer = null;
let guidedTour = null;
let cliConsole = null;
let batchWorker = null;

const fmt = (n, d = 2) =>
  Number(n).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });

function showError(msg) {
  const el = document.getElementById("error-banner");
  if (!msg) { el.classList.add("hidden"); el.textContent = ""; return; }
  el.textContent = msg;
  el.classList.remove("hidden");
}

const VIEW_LABELS = {
  "view-pricer": "[1] Pricer",
  "view-cashflows": "[2] Cash Flows",
  "view-elasticity": "[3] Elasticity",
  "view-batch": "[4] Batch",
  "view-invariants": "[5] Invariants",
  "view-docs": "[6] Docs",
};

function switchView(viewId) {
  document.querySelectorAll(".hw-nav .hw-tab").forEach((t) => t.classList.toggle("active", t.dataset.view === viewId));
  document.querySelectorAll(".hw-view").forEach((v) => v.classList.toggle("active", v.id === viewId));
  const pill = document.getElementById("active-tab-pill");
  if (pill && VIEW_LABELS[viewId]) pill.textContent = VIEW_LABELS[viewId];
  // Auto-collapse mobile drawer after selecting a tab
  const hdr = document.getElementById("hw-header-shell");
  if (window.innerWidth <= 720 && hdr) {
    hdr.classList.remove("is-open");
    document.getElementById("btn-toggle-nav")?.setAttribute("aria-expanded", "false");
  }
  setTimeout(() => {
    cfSceneWorkbench?.resize();
    cfSceneFull?.resize();
    elScene3d?.resize();
  }, 40);
}

function readSpecFromForm() {
  return {
    bond_id: document.getElementById("p-id").value.trim() || "BOND-1",
    notional: Number(document.getElementById("p-face").value),
    coupon_rate: Number(document.getElementById("p-coupon").value) / 100.0,
    frequency: Number(document.getElementById("p-freq").value),
    issue_date: document.getElementById("p-issue").value,
    maturity_date: document.getElementById("p-maturity").value,
    day_count: document.getElementById("p-dc").value,
    bdc: document.getElementById("p-bdc").value,
    stub_type: document.getElementById("p-stub").value,
  };
}

function calculatePricer() {
  showError("");
  try {
    const spec = readSpecFromForm();
    const settle = document.getElementById("p-settle").value;
    const isInverse = document.getElementById("p-inverse-toggle").checked;
    let ytm;
    if (isInverse) {
      const targetPrice = Number(document.getElementById("p-target-price").value);
      ytm = solveYtmJS(spec, targetPrice, settle, true);
      document.getElementById("p-ytm").value = (ytm * 100).toFixed(4);
    } else {
      ytm = Number(document.getElementById("p-ytm").value) / 100.0;
    }

    const val = priceBondFromYtmJS(spec, ytm, settle);
    CURRENT_SPEC = spec;
    CURRENT_VAL = val;

    renderKpiCards(val);
    renderCashFlowTable(val.schedule);
    cfSceneWorkbench?.setSchedule(val.schedule);
    cfSceneFull?.setSchedule(val.schedule);
    recalcElasticity(false);
    runInvariantsUI(false);
    cliConsole?.logValuation(spec, val, settle);
    document.getElementById("engine-led").classList.remove("fail");
  } catch (err) {
    document.getElementById("engine-led").classList.add("fail");
    showError(err.message);
  }
}

function renderKpiCards(val) {
  const specs = [
    ["Dirty Price", val.dirty_price, (v) => `$${fmt(v, 4)}`, "PV of all future flows"],
    ["Clean Price", val.clean_price, (v) => `$${fmt(v, 4)}`, "Dirty minus accrued"],
    ["Accrued Interest", val.accrued_interest, (v) => `$${fmt(v, 4)}`, "Settlement accrual"],
    ["Yield (YTM)", val.ytm * 100, (v) => `${fmt(v, 4)}%`, "Annualized yield"],
    ["Macaulay Dur", val.macaulay_duration, (v) => `${fmt(v, 3)} yrs`, "Weighted cash-flow time"],
    ["Modified Dur", val.modified_duration, (v) => `${fmt(v, 3)} yrs`, "Price sensitivity"],
    ["Convexity", val.convexity, (v) => fmt(v, 2), "2nd-order curvature"],
    ["DV01", val.dv01, (v) => `$${fmt(v, 4)}`, "Value of 1 bp shift"],
  ];

  const grid = document.getElementById("pricer-kpis");
  if (!grid.children.length) {
    grid.innerHTML = specs
      .map(
        ([lbl, _v, _f, sub], i) => `
      <div class="tilt-card">
        <div class="kpi-lbl">${lbl}</div>
        <div class="kpi-val mono" id="kpi-v-${i}">--</div>
        <div class="kpi-sub">${sub}</div>
      </div>`
      )
      .join("");
    bindTactileTiltCards("#pricer-kpis .tilt-card");
  }

  specs.forEach(([_l, target, fn], i) => {
    animateTabularCounter(document.getElementById(`kpi-v-${i}`), target, fn);
  });
}

function renderCashFlowTable(schedule) {
  const rows = CF_REVERSED ? [...schedule].reverse() : schedule;
  document.querySelector("#cf-table tbody").innerHTML = rows
    .map(
      (p) => `
    <tr>
      <td class="mono">${p.period_index}</td>
      <td class="mono">${p.accrual_start}</td>
      <td class="mono">${p.accrual_end}</td>
      <td class="mono">${p.payment_date}</td>
      <td class="mono">${fmt(p.day_count_fraction, 6)}</td>
      <td class="mono">${fmt(p.coupon_rate * 100, 3)}%</td>
      <td class="mono">${fmt(p.coupon_amount, 4)}</td>
      <td class="mono">${fmt(p.principal_amount, 2)}</td>
      <td class="mono">${fmt(p.total_cash_flow, 4)}</td>
      <td class="mono">${p.is_future ? fmt(p.discount_factor, 6) : "Settled"}</td>
      <td class="mono pos">${p.is_future ? fmt(p.present_value, 4) : "0.0000"}</td>
    </tr>`
    )
    .join("");
}

function renderBookTable() {
  document.getElementById("book-count-meta").textContent = `${PORTFOLIO_BOOK.length} instruments`;
  const tbody = document.querySelector("#book-table tbody");
  tbody.innerHTML = PORTFOLIO_BOOK.map(
    (entry, idx) => `
    <tr class="selectable" data-book-idx="${idx}">
      <td class="mono" style="color:var(--accent);font-weight:700;">${entry.spec.bond_id}</td>
      <td class="mono">${fmt(entry.spec.notional, 0)}</td>
      <td class="mono">${fmt(entry.spec.coupon_rate * 100, 2)}%</td>
      <td class="mono">${entry.spec.frequency}</td>
      <td class="mono">${entry.spec.day_count}</td>
      <td class="mono">${fmt(entry.val.clean_price, 3)}</td>
      <td class="mono">${fmt(entry.val.dirty_price, 3)}</td>
      <td class="mono">${fmt(entry.val.ytm * 100, 3)}%</td>
      <td class="mono">${fmt(entry.val.modified_duration, 3)}</td>
      <td class="mono">${fmt(entry.val.dv01, 4)}</td>
      <td><button type="button" class="hw-btn hw-btn-sm" data-del-idx="${idx}">Del</button></td>
    </tr>`
  ).join("");

  tbody.querySelectorAll("tr.selectable").forEach((row) => {
    row.addEventListener("click", (e) => {
      if (e.target.dataset.delIdx !== undefined) return;
      const entry = PORTFOLIO_BOOK[Number(row.dataset.bookIdx)];
      if (!entry) return;
      loadSpecIntoForm(entry.spec, entry.val.ytm * 100);
      calculatePricer();
    });
  });
  tbody.querySelectorAll("[data-del-idx]").forEach((btn) => {
    btn.addEventListener("click", () => {
      PORTFOLIO_BOOK.splice(Number(btn.dataset.delIdx), 1);
      renderBookTable();
    });
  });
}

function loadSpecIntoForm(spec, ytmPct = 7.25) {
  document.getElementById("p-id").value = spec.bond_id;
  document.getElementById("p-face").value = spec.notional;
  document.getElementById("p-coupon").value = (spec.coupon_rate * 100).toFixed(2);
  document.getElementById("p-freq").value = String(spec.frequency);
  document.getElementById("p-issue").value = spec.issue_date;
  document.getElementById("p-maturity").value = spec.maturity_date;
  document.getElementById("p-dc").value = spec.day_count;
  document.getElementById("p-bdc").value = spec.bdc || "MODIFIED_FOLLOWING";
  document.getElementById("p-stub").value = spec.stub_type || "NONE";
  document.getElementById("p-ytm").value = Number(ytmPct).toFixed(2);
}

/* --- Price Elasticity 3D & 2D Cross-Section --- */
function recalcElasticity(logToCli = true) {
  if (!CURRENT_SPEC || !CURRENT_VAL) return;
  const yieldBps = Number(document.getElementById("el-sld-yield").value);
  const elScale = Number(document.getElementById("el-sld-scale").value);
  const demPct = Number(document.getElementById("el-sld-dem").value);
  const supply = Number(document.getElementById("el-sld-sup").value);

  document.getElementById("el-lbl-yield").textContent = `${yieldBps > 0 ? "+" : ""}${yieldBps} bps`;
  document.getElementById("el-lbl-scale").textContent = `${elScale.toFixed(1)}x`;
  document.getElementById("el-lbl-dem").textContent = `${demPct > 0 ? "+" : ""}${demPct}%`;
  document.getElementById("el-lbl-sup").textContent = fmt(supply, 0);

  const shiftedYtm = Math.max(-0.08, CURRENT_VAL.ytm + yieldBps * 1e-4);
  const surf = buildElasticitySurfaceJS(
    CURRENT_SPEC,
    CURRENT_VAL.settlement_date,
    shiftedYtm,
    supply,
    demPct,
    elScale
  );

  document.getElementById("el-clearing-readout").textContent =
    `Clearing Clean: $${fmt(surf.clearingPrice, 3)} | Clearing YTM: ${fmt(surf.clearingYtm * 100, 3)}% | Supply: ${fmt(supply, 0)}`;
  document.getElementById("el-point-badge").textContent = `E_d = ${fmt(surf.pointElasticity, 2)}`;

  elScene3d?.setSurfaceData(surf);
  draw2DElasticitySVG(surf);

  document.querySelector("#el-shock-table tbody").innerHTML = surf.crossSection
    .map(
      (c) => `
    <tr>
      <td class="mono">${c.shock_bps > 0 ? "+" : ""}${c.shock_bps} bps</td>
      <td class="mono">${fmt(c.ytm * 100, 2)}%</td>
      <td class="mono">$${fmt(c.price, 2)}</td>
      <td class="mono">${fmt(c.demand, 0)}</td>
      <td class="mono ${c.fill_ratio >= 1 ? "pos" : "neg"}">${fmt(c.fill_ratio * 100, 1)}%</td>
    </tr>`
    )
    .join("");
  if (logToCli) cliConsole?.logElasticity(CURRENT_SPEC, surf, yieldBps, demPct);
}

function draw2DElasticitySVG(surf) {
  const W = 520, H = 200, pad = { l: 54, r: 16, t: 18, b: 28 };
  const pts = surf.crossSection.map((c) => [c.price, c.demand]).sort((a, b) => a[0] - b[0]);
  const xMin = Math.min(...pts.map((p) => p[0])), xMax = Math.max(...pts.map((p) => p[0]));
  const yMin = 0, yMax = Math.max(...pts.map((p) => p[1]), surf.supplyUnits) * 1.12;
  const sx = (x) => pad.l + ((x - xMin) / (xMax - xMin || 1)) * (W - pad.l - pad.r);
  const sy = (y) => H - pad.b - ((y - yMin) / (yMax - yMin || 1)) * (H - pad.t - pad.b);
  const gridCol = getComputedStyle(document.documentElement).getPropertyValue("--grid-svg").trim() || "#232B36";

  let svg = "";
  for (let i = 0; i <= 4; i++) {
    const yv = (i / 4) * yMax, yp = sy(yv);
    svg += `<line x1="${pad.l}" y1="${yp}" x2="${W - pad.r}" y2="${yp}" stroke="${gridCol}" />`;
    svg += `<text x="${pad.l - 6}" y="${yp + 4}" text-anchor="end">${(yv / 1000).toFixed(0)}k</text>`;
  }
  const supY = sy(surf.supplyUnits);
  svg += `<line x1="${pad.l}" y1="${supY}" x2="${W - pad.r}" y2="${supY}" stroke="#F59E0B" stroke-dasharray="5,4" stroke-width="1.8" />`;
  const pathD = pts.map((p, idx) => `${idx === 0 ? "M" : "L"}${sx(p[0]).toFixed(1)},${sy(p[1]).toFixed(1)}`).join(" ");
  svg += `<path d="${pathD}" fill="none" stroke="#10B981" stroke-width="2.4" />`;
  pts.forEach((p) => {
    svg += `<circle cx="${sx(p[0]).toFixed(1)}" cy="${sy(p[1]).toFixed(1)}" r="3.5" fill="#06B6D4"><title>P=$${p[0].toFixed(2)} | Q=${Math.round(p[1])}</title></circle>`;
  });
  document.getElementById("el-2d-svg").innerHTML = `<svg viewBox="0 0 ${W} ${H}" width="100%" height="${H}">${svg}</svg>`;
}

/* --- Web Worker 1,000 - 50,000 Batch Engine --- */
function runWebWorkerBatch() {
  const count = Number(document.getElementById("wk-count").value);
  const prog = document.getElementById("wk-progress");
  prog.style.width = "4%";

  if (batchWorker) batchWorker.terminate();
  batchWorker = new Worker("./engine/batch.worker.js", { type: "module" });
  batchWorker.onmessage = (evt) => {
    const msg = evt.data;
    if (msg.type === "progress") {
      prog.style.width = `${Math.round((msg.done / msg.total) * 100)}%`;
      return;
    }
    if (msg.type === "done") {
      prog.style.width = "100%";
      document.getElementById("wk-metrics-grid").innerHTML = [
        ["Throughput", `${fmt(msg.throughput_bps, 0)} b/s`, `${fmt(msg.count, 0)} bonds in ${fmt(msg.total_ms, 1)} ms`],
        ["p50 Latency", `${fmt(msg.p50_us, 1)} us`, "Median single-bond price"],
        ["p95 Latency", `${fmt(msg.p95_us, 1)} us`, "95th percentile"],
        ["p99 Latency", `${fmt(msg.p99_us, 1)} us`, "Tail latency"],
      ]
        .map(
          ([l, v, s]) => `
        <div class="tilt-card">
          <div class="kpi-lbl">${l}</div>
          <div class="kpi-val mono">${v}</div>
          <div class="kpi-sub">${s}</div>
        </div>`
        )
        .join("");
      bindTactileTiltCards("#wk-metrics-grid .tilt-card");
      document.getElementById("wk-hist-meta").textContent = `Total ${fmt(msg.total_ms, 1)} ms | Checksum ${msg.checksum.toFixed(2)}`;
      drawHistogramSVG(msg.histogram);
      cliConsole?.logBatch(msg);
    }
  };
  batchWorker.postMessage({ count, seed: 42 });
}

function drawHistogramSVG(bins) {
  const W = 520, H = 200, pad = { l: 46, r: 14, t: 16, b: 32 };
  const yMax = Math.max(...bins.map((b) => b.count), 1) * 1.15;
  const bw = (W - pad.l - pad.r) / bins.length;
  let svg = "";
  bins.forEach((b, i) => {
    const h = (b.count / yMax) * (H - pad.t - pad.b);
    const x = pad.l + i * bw + bw * 0.14;
    const y = H - pad.b - h;
    svg += `<rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${(bw * 0.72).toFixed(1)}" height="${h.toFixed(1)}" fill="#06B6D4" rx="2"><title>${b.label}: ${b.count} bonds</title></rect>`;
    if (i % 2 === 0) svg += `<text x="${(x + bw * 0.36).toFixed(1)}" y="${H - 10}" text-anchor="middle">${b.label.split("-")[0]}us</text>`;
  });
  document.getElementById("wk-hist-svg").innerHTML = `<svg viewBox="0 0 ${W} ${H}" width="100%" height="${H}">${svg}</svg>`;
}

/* --- Invariant Verification Suite --- */
function runInvariantsUI(logToCli = true) {
  if (!CURRENT_SPEC || !CURRENT_VAL) return;
  const rep = runClientInvariantsJS(CURRENT_SPEC, CURRENT_VAL.ytm, CURRENT_VAL.settlement_date);
  document.getElementById("inv-summary-meta").textContent =
    `${rep.checks.filter((c) => c.passed).length}/${rep.checks.length} PASSED in ${rep.elapsed_ms.toFixed(2)} ms`;
  document.getElementById("engine-led").classList.toggle("fail", !rep.all_passed);

  document.getElementById("inv-led-grid").innerHTML = rep.checks
    .map(
      (c) => `
    <div class="inv-hw-card">
      <div class="inv-hw-top">
        <span>${c.name}</span>
        <span class="led-pill ${c.passed ? "pass" : "fail"}">
          <span class="hw-led ${c.passed ? "ok" : "fail"}" style="width:9px;height:9px;"></span>
          ${c.passed ? "PASS" : "FAIL"}
        </span>
      </div>
      <div class="mono" style="margin-top:8px;font-size:12px;">Measured: <strong>${c.measured_value}</strong> (${c.threshold})</div>
      <div class="muted" style="margin-top:4px;">${c.details}</div>
    </div>`
    )
    .join("");
  if (logToCli) cliConsole?.logInvariants(rep);
}

/* --- Optional FastAPI Backend Sync (Online Enhancements + Auth) --- */
async function detectApiBase() {
  const candidates = window.location.protocol.startsWith("http") ? ["", "http://127.0.0.1:8000"] : ["http://127.0.0.1:8000"];
  for (const base of candidates) {
    try {
      const r = await fetch(`${base}/api/health`);
      if (r.ok) {
        API_BASE = base;
        return true;
      }
    } catch (_) {}
  }
  return false;
}

async function apiJson(url, options = {}) {
  const headers = { "Content-Type": "application/json", ...(options.headers || {}) };
  if (AUTH_TOKEN) headers["Authorization"] = `Bearer ${AUTH_TOKEN}`;
  const res = await fetch(`${API_BASE}${url}`, { ...options, headers });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || `Error ${res.status}`);
  return data;
}

function updateUserBadge(user) {
  const badge = document.getElementById("user-badge");
  const loggedPanel = document.getElementById("logged-in-panel");
  if (user) {
    badge.textContent = `${user.full_name} (${user.role})`;
    document.getElementById("logged-in-info").textContent = `Signed in as ${user.full_name} <${user.email}> — ${user.organization}`;
    loggedPanel.classList.remove("hidden");
  } else {
    badge.textContent = "Guest Desk";
    loggedPanel.classList.add("hidden");
  }
}

/* --- 3D Logo Intro Splash Helpers --- */
function dismissSplash(startTour = false) {
  if (splashTimer) {
    clearTimeout(splashTimer);
    splashTimer = null;
  }
  const overlay = document.getElementById("splash-overlay");
  if (overlay && !overlay.classList.contains("hidden")) {
    overlay.classList.add("hidden");
  }
  if (splashScene) {
    splashScene.dispose();
    splashScene = null;
  }
  if (startTour && guidedTour) {
    guidedTour.start();
  }
}

function openSplashLogo(theme, autoDismiss = false) {
  const overlay = document.getElementById("splash-overlay");
  const canvasHost = document.getElementById("splash-3d-canvas");
  if (!overlay || !canvasHost) return;

  if (splashTimer) {
    clearTimeout(splashTimer);
    splashTimer = null;
  }
  if (splashScene) {
    splashScene.dispose();
    splashScene = null;
  }

  overlay.classList.remove("hidden");
  const activeTheme = theme || document.documentElement.dataset.theme || "obsidian";
  splashScene = new Logo3DSplash(canvasHost, activeTheme);

  if (autoDismiss) {
    splashTimer = setTimeout(() => {
      dismissSplash(false);
    }, 2600);
  }
}

/* --- PWA Service Worker & Install Prompt --- */
function setupPWA() {
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker
      .register("./sw.js")
      .then(() => {
        const el = document.getElementById("sw-status-line");
        if (el) el.textContent = "Service Worker: Active (100% Offline Cache Ready)";
      })
      .catch(() => {
        const el = document.getElementById("sw-status-line");
        if (el) el.textContent = "Service Worker: Available over HTTPS or localhost";
      });
  }

  window.addEventListener("beforeinstallprompt", (e) => {
    e.preventDefault();
    DEFERRED_INSTALL_PROMPT = e;
    document.getElementById("btn-install-pwa").classList.remove("hidden");
  });

  document.getElementById("btn-install-pwa").addEventListener("click", async () => {
    if (!DEFERRED_INSTALL_PROMPT) return;
    DEFERRED_INSTALL_PROMPT.prompt();
    await DEFERRED_INSTALL_PROMPT.userChoice;
    DEFERRED_INSTALL_PROMPT = null;
    document.getElementById("btn-install-pwa").classList.add("hidden");
  });
}

function bindEvents() {
  document.querySelectorAll(".hw-nav .hw-tab").forEach((t) => {
    t.addEventListener("click", () => switchView(t.dataset.view));
  });

  // Theme & Layout live UI switchers
  document.getElementById("theme-switcher").addEventListener("change", (e) => {
    applyWorkspaceTheme(e.target.value, [cfSceneWorkbench, cfSceneFull, elScene3d]);
  });
  document.getElementById("layout-switcher").addEventListener("change", (e) => {
    applyWorkspaceLayout(e.target.value, [cfSceneWorkbench, cfSceneFull, elScene3d]);
  });

  // Inverse toggle
  document.getElementById("p-inverse-toggle").addEventListener("change", (e) => {
    const inv = e.target.checked;
    document.getElementById("wrap-ytm").classList.toggle("hidden", inv);
    document.getElementById("wrap-target-price").classList.toggle("hidden", !inv);
  });

  document.getElementById("pricer-form").addEventListener("submit", (e) => {
    e.preventDefault();
    calculatePricer();
  });

  document.getElementById("btn-save-bond").addEventListener("click", () => {
    calculatePricer();
    if (!CURRENT_SPEC || !CURRENT_VAL) return;
    PORTFOLIO_BOOK = PORTFOLIO_BOOK.filter((x) => x.spec.bond_id !== CURRENT_SPEC.bond_id);
    PORTFOLIO_BOOK.push({ spec: { ...CURRENT_SPEC }, val: { ...CURRENT_VAL } });
    renderBookTable();
  });

  document.querySelectorAll(".preset-btn").forEach((b) => {
    b.addEventListener("click", () => {
      const p = PRESETS[b.dataset.preset];
      if (!p) return;
      document.getElementById("p-id").value = p.bond_id;
      document.getElementById("p-face").value = p.notional;
      document.getElementById("p-coupon").value = p.coupon_pct;
      document.getElementById("p-freq").value = String(p.frequency);
      document.getElementById("p-issue").value = p.issue_date;
      document.getElementById("p-settle").value = p.settlement_date;
      document.getElementById("p-maturity").value = p.maturity_date;
      document.getElementById("p-dc").value = p.day_count;
      document.getElementById("p-bdc").value = p.bdc;
      document.getElementById("p-stub").value = p.stub_type;
      document.getElementById("p-ytm").value = p.ytm_pct;
      document.getElementById("p-inverse-toggle").checked = false;
      document.getElementById("p-inverse-toggle").dispatchEvent(new Event("change"));
      calculatePricer();
    });
  });

  document.getElementById("btn-reset-cf-cam").addEventListener("click", () => cfSceneWorkbench?.resetCamera());
  document.getElementById("btn-reset-cf-cam2").addEventListener("click", () => cfSceneFull?.resetCamera());
  document.getElementById("btn-reset-el-cam").addEventListener("click", () => elScene3d?.resetCamera());

  document.getElementById("btn-sort-cf").addEventListener("click", () => {
    CF_REVERSED = !CF_REVERSED;
    if (CURRENT_VAL) renderCashFlowTable(CURRENT_VAL.schedule);
  });

  document.getElementById("btn-export-cf-csv").addEventListener("click", () => {
    if (!CURRENT_VAL) return;
    const hdr = "period,accrual_start,accrual_end,payment_date,dcf,rate,coupon,principal,total_cf,df,pv\n";
    const rows = CURRENT_VAL.schedule
      .map((p) => [p.period_index, p.accrual_start, p.accrual_end, p.payment_date, p.day_count_fraction, p.coupon_rate, p.coupon_amount, p.principal_amount, p.total_cash_flow, p.discount_factor, p.present_value].join(","))
      .join("\n");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([hdr + rows], { type: "text/csv" }));
    a.download = `${CURRENT_VAL.bond_id}_cashflows.csv`;
    a.click();
  });

  document.getElementById("btn-export-cf-json").addEventListener("click", () => {
    if (!CURRENT_VAL) return;
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([JSON.stringify(CURRENT_VAL, null, 2)], { type: "application/json" }));
    a.download = `${CURRENT_VAL.bond_id}_valuation.json`;
    a.click();
  });

  ["el-sld-yield", "el-sld-scale", "el-sld-dem", "el-sld-sup"].forEach((id) => {
    const sld = document.getElementById(id);
    sld.addEventListener("input", () => recalcElasticity(false));
    sld.addEventListener("change", () => recalcElasticity(true));
  });

  document.getElementById("btn-run-worker").addEventListener("click", runWebWorkerBatch);
  document.getElementById("btn-run-invariants").addEventListener("click", () => runInvariantsUI(true));

  document.getElementById("btn-run-server-bench").addEventListener("click", async () => {
    const count = Number(document.getElementById("wk-count").value);
    const box = document.getElementById("py-bench-box");
    box.textContent = "Running Python vectorized NumPy benchmark...";
    try {
      const b = await apiJson(`/api/benchmark?count=${count}`, { method: "POST" });
      box.innerHTML = `
        <table>
          <tr><th>Engine Mode</th><th>Throughput</th><th>Timing</th></tr>
          <tr><td>Warm Scalar</td><td class="mono">${fmt(b.warm_scalar_throughput_bps, 1)} b/s</td><td class="mono">p50=${fmt(b.warm_scalar_p50_us, 1)}us</td></tr>
          <tr><td>Dense NumPy Batch</td><td class="mono">${fmt(b.batch_reprice_throughput_bps, 1)} b/s</td><td class="mono">${fmt(b.batch_reprice_ms, 2)} ms</td></tr>
          <tr><td>Bucketed NumPy Batch</td><td class="mono pos">${fmt(b.bucketed_reprice_throughput_bps, 1)} b/s</td><td class="mono pos">${fmt(b.bucketed_reprice_ms, 2)} ms (${fmt(b.bucketed_speedup_vs_warm_scalar, 1)}x)</td></tr>
          <tr><td>Parity Max Diff</td><td class="mono pos" colspan="2">${b.max_batch_scalar_parity_diff.toExponential(2)}</td></tr>
        </table>`;
    } catch (err) {
      box.innerHTML = `<p class="muted">Offline or server unavailable (${err.message}). In-browser Web Worker remains active.</p>`;
    }
  });

  // Upload JSON or CSV directly into local book
  document.getElementById("upload-input").addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    try {
      const text = await file.text();
      let items = [];
      if (file.name.toLowerCase().endsWith(".csv")) {
        const lines = text.trim().split(/\r?\n/);
        const headers = lines[0].split(",").map((h) => h.trim().toLowerCase());
        items = lines.slice(1).filter(Boolean).map((line, i) => {
          const cols = line.split(",").map((c) => c.trim());
          const obj = {};
          headers.forEach((h, idx) => (obj[h] = cols[idx] || ""));
          const rawCpn = Number(obj.coupon_rate || 0);
          return {
            bond_id: obj.bond_id || `CSV-${i + 1}`,
            issue_date: obj.issue_date || "2025-06-15",
            maturity_date: obj.maturity_date || "2030-06-15",
            coupon_rate: rawCpn > 1 ? rawCpn / 100 : rawCpn,
            notional: Number(obj.notional || obj.face_value || 1000),
            frequency: Number(obj.frequency || 2),
            day_count: obj.day_count || "ACT/ACT_ICMA",
            bdc: obj.bdc || "MODIFIED_FOLLOWING",
            ytm: Number(obj.quote_ytm || 0.075),
          };
        });
      } else {
        const parsed = JSON.parse(text);
        items = Array.isArray(parsed) ? parsed : parsed.bonds || [];
      }
      PORTFOLIO_BOOK = items.map((item) => {
        const spec = {
          bond_id: item.bond_id,
          issue_date: item.issue_date,
          maturity_date: item.maturity_date,
          coupon_rate: Number(item.coupon_rate),
          notional: Number(item.notional || 1000),
          frequency: Number(item.frequency ?? 2),
          day_count: item.day_count || "ACT/ACT_ICMA",
          bdc: item.bdc || "MODIFIED_FOLLOWING",
          stub_type: item.stub_type || "NONE",
        };
        const val = priceBondFromYtmJS(spec, Number(item.quote_ytm ?? item.ytm ?? 0.075), document.getElementById("p-settle").value);
        return { spec, val };
      });
      renderBookTable();
      if (PORTFOLIO_BOOK.length) {
        loadSpecIntoForm(PORTFOLIO_BOOK[0].spec, PORTFOLIO_BOOK[0].val.ytm * 100);
        calculatePricer();
      }
    } catch (err) {
      showError(`Upload failed: ${err.message}`);
    } finally {
      e.target.value = "";
    }
  });

  // Modals & Auth
  document.getElementById("btn-ios-help").addEventListener("click", () => document.getElementById("pwa-modal").classList.remove("hidden"));
  document.getElementById("btn-close-pwa").addEventListener("click", () => document.getElementById("pwa-modal").classList.add("hidden"));
  document.getElementById("btn-open-auth").addEventListener("click", () => document.getElementById("auth-modal").classList.remove("hidden"));
  document.getElementById("btn-close-auth").addEventListener("click", () => document.getElementById("auth-modal").classList.add("hidden"));

  document.querySelectorAll("[data-auth-tab]").forEach((b) => {
    b.addEventListener("click", () => {
      const m = b.dataset.authTab;
      document.querySelectorAll("[data-auth-tab]").forEach((x) => x.classList.toggle("active", x.dataset.authTab === m));
      document.getElementById("login-form").classList.toggle("hidden", m !== "login");
      document.getElementById("signup-form").classList.toggle("hidden", m !== "signup");
    });
  });

  document.getElementById("login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errEl = document.getElementById("auth-error");
    errEl.classList.add("hidden");
    try {
      const res = await apiJson("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({
          email: document.getElementById("login-email").value.trim(),
          password: document.getElementById("login-password").value,
        }),
      });
      AUTH_TOKEN = res.token;
      localStorage.setItem("yieldforge_token", AUTH_TOKEN);
      updateUserBadge(res.user);
      document.getElementById("auth-modal").classList.add("hidden");
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove("hidden");
    }
  });

  document.getElementById("signup-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errEl = document.getElementById("auth-error");
    errEl.classList.add("hidden");
    try {
      const res = await apiJson("/api/auth/signup", {
        method: "POST",
        body: JSON.stringify({
          full_name: document.getElementById("reg-name").value.trim(),
          email: document.getElementById("reg-email").value.trim(),
          organization: document.getElementById("reg-org").value.trim(),
          password: document.getElementById("reg-pass").value,
        }),
      });
      AUTH_TOKEN = res.token;
      localStorage.setItem("yieldforge_token", AUTH_TOKEN);
      updateUserBadge(res.user);
      document.getElementById("auth-modal").classList.add("hidden");
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove("hidden");
    }
  });

  document.getElementById("btn-logout").addEventListener("click", async () => {
    try { await apiJson("/api/auth/logout", { method: "POST" }); } catch (_) {}
    AUTH_TOKEN = "";
    localStorage.removeItem("yieldforge_token");
    updateUserBadge(null);
  });

  document.getElementById("btn-splash-enter")?.addEventListener("click", () => dismissSplash(false));
  document.getElementById("btn-splash-tour")?.addEventListener("click", () => dismissSplash(true));
  document.getElementById("btn-replay-logo")?.addEventListener("click", () => openSplashLogo(null, false));
  document.getElementById("btn-start-tour")?.addEventListener("click", () => {
    dismissSplash(false);
    guidedTour?.start();
  });

  const toggleNavDrawer = () => {
    const hdr = document.getElementById("hw-header-shell");
    const btn = document.getElementById("btn-toggle-nav");
    if (!hdr) return;
    const isOpen = hdr.classList.toggle("is-open");
    if (btn) {
      btn.setAttribute("aria-expanded", String(isOpen));
      btn.innerHTML = isOpen ? "Menu &#9652;" : "Menu &#9662;";
    }
  };
  document.getElementById("btn-toggle-nav")?.addEventListener("click", toggleNavDrawer);
  document.querySelector(".hw-reveal-strip")?.addEventListener("click", toggleNavDrawer);

  document.getElementById("btn-focus-cli")?.addEventListener("click", () => {
    document.getElementById("cli-terminal-panel")?.scrollIntoView({ behavior: "smooth", block: "center" });
    document.getElementById("cli-prompt-input")?.focus();
  });
  document.getElementById("btn-cli-clear")?.addEventListener("click", () => {
    cliConsole?.executeCommand("clear");
  });

  // Keyboard Shortcuts: Ctrl+Enter recalculate, keys 1-6 switch views
  window.addEventListener("keydown", (e) => {
    if (e.ctrlKey && e.key === "Enter") {
      e.preventDefault();
      calculatePricer();
      return;
    }
    if (e.target && ["INPUT", "SELECT", "TEXTAREA"].includes(e.target.tagName)) return;
    const viewMap = {
      "1": "view-pricer",
      "2": "view-cashflows",
      "3": "view-elasticity",
      "4": "view-batch",
      "5": "view-invariants",
      "6": "view-docs",
    };
    if (viewMap[e.key]) switchView(viewMap[e.key]);
  });
}

async function init() {
  const savedTheme = localStorage.getItem("yieldforge_theme") || "obsidian";
  const savedLayout = localStorage.getItem("yieldforge_layout") || "compact";
  document.getElementById("theme-switcher").value = savedTheme;
  document.getElementById("layout-switcher").value = savedLayout;

  cfSceneWorkbench = new CashFlow3DScene(
    document.getElementById("webgl-cf-workbench"),
    document.getElementById("cf-tooltip-workbench")
  );
  cfSceneFull = new CashFlow3DScene(
    document.getElementById("webgl-cf-full"),
    document.getElementById("cf-tooltip-full")
  );
  elScene3d = new Elasticity3DScene(
    document.getElementById("webgl-el-3d"),
    document.getElementById("el-tooltip-3d")
  );
  guidedTour = new GuidedTour(switchView);
  cliConsole = new WebCLIConsole(
    document.getElementById("cli-output-screen"),
    document.getElementById("cli-prompt-input"),
    document.getElementById("btn-copy-cli"),
    document.getElementById("cli-cmd-preview"),
    {
      onPrice: () => calculatePricer(),
      onPreset: (key) => {
        const btn = document.querySelector(`.preset-btn[data-preset="${key}"]`);
        btn?.click();
      },
      onSetYtm: (pct) => {
        document.getElementById("p-inverse-toggle").checked = false;
        document.getElementById("p-inverse-toggle").dispatchEvent(new Event("change"));
        document.getElementById("p-ytm").value = pct.toFixed(2);
        calculatePricer();
      },
      onInvariants: () => {
        switchView("view-invariants");
        runInvariantsUI(true);
      },
      onBench: (n) => {
        const sel = document.getElementById("wk-count");
        const closest = ["1000", "5000", "10000", "25000", "50000"].reduce((a, b) =>
          Math.abs(Number(b) - n) < Math.abs(Number(a) - n) ? b : a
        );
        sel.value = closest;
        switchView("view-batch");
        runWebWorkerBatch();
      },
      onElasticity: () => {
        switchView("view-elasticity");
        recalcElasticity(true);
      },
      onTheme: (t) => {
        document.getElementById("theme-switcher").value = t;
        applyWorkspaceTheme(t, [cfSceneWorkbench, cfSceneFull, elScene3d]);
      },
      onView: (v) => switchView(v),
      onTour: () => {
        dismissSplash(false);
        guidedTour?.start();
      },
    }
  );

  applyWorkspaceTheme(savedTheme, [cfSceneWorkbench, cfSceneFull, elScene3d]);
  applyWorkspaceLayout(savedLayout, [cfSceneWorkbench, cfSceneFull, elScene3d]);

  setupPWA();
  bindEvents();
  openSplashLogo(savedTheme, true);

  // Populate initial portfolio book from presets
  PORTFOLIO_BOOK = Object.values(PRESETS).map((p) => {
    const spec = {
      bond_id: p.bond_id,
      notional: p.notional,
      coupon_rate: p.coupon_pct / 100,
      frequency: p.frequency,
      issue_date: p.issue_date,
      maturity_date: p.maturity_date,
      day_count: p.day_count,
      bdc: p.bdc,
      stub_type: p.stub_type,
    };
    return { spec, val: priceBondFromYtmJS(spec, p.ytm_pct / 100, p.settlement_date) };
  });
  renderBookTable();
  calculatePricer();

  // Check optional live FastAPI backend & user session
  const online = await detectApiBase();
  if (online && AUTH_TOKEN) {
    try {
      const me = await apiJson("/api/auth/me");
      updateUserBadge(me.user);
    } catch (_) {
      AUTH_TOKEN = "";
      localStorage.removeItem("yieldforge_token");
      updateUserBadge(null);
    }
  } else {
    updateUserBadge(null);
  }
}

init();
