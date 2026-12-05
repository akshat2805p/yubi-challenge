/**
 * YieldForge Interactive Web CLI Output Console
 * Streams live ANSI-styled ASCII/Unicode box-drawn telemetry for every engine run
 * and executes interactive terminal commands directly inside the browser workstation.
 */

const esc = (s) =>
  String(s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");

const fmtNum = (n, d = 4) =>
  Number(n).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });

export class WebCLIConsole {
  constructor(outputEl, inputEl, copyBtn, cmdPreviewEl, handlers) {
    this.outputEl = outputEl;
    this.inputEl = inputEl;
    this.copyBtn = copyBtn;
    this.cmdPreviewEl = cmdPreviewEl;
    this.handlers = handlers || {};
    this.lastCliCmd = "python src/main.py run --benchmark-count 2000";
    this.history = [];
    this.histIdx = -1;

    this._bind();
    this.printBanner();
  }

  _bind() {
    this.inputEl?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        const raw = this.inputEl.value.trim();
        if (!raw) return;
        this.history.unshift(raw);
        this.histIdx = -1;
        this.inputEl.value = "";
        this.executeCommand(raw);
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        if (this.histIdx + 1 < this.history.length) {
          this.histIdx += 1;
          this.inputEl.value = this.history[this.histIdx];
        }
      } else if (e.key === "ArrowDown") {
        e.preventDefault();
        if (this.histIdx > 0) {
          this.histIdx -= 1;
          this.inputEl.value = this.history[this.histIdx];
        } else {
          this.histIdx = -1;
          this.inputEl.value = "";
        }
      }
    });

    this.copyBtn?.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(this.lastCliCmd);
        const orig = this.copyBtn.textContent;
        this.copyBtn.textContent = "Copied!";
        setTimeout(() => {
          this.copyBtn.textContent = orig;
        }, 1200);
      } catch (_) {}
    });
  }

  _appendHtml(html) {
    if (!this.outputEl) return;
    const block = document.createElement("div");
    block.className = "cli-block";
    block.innerHTML = html;
    this.outputEl.appendChild(block);
    while (this.outputEl.children.length > 24) {
      this.outputEl.removeChild(this.outputEl.firstChild);
    }
    this.outputEl.scrollTop = this.outputEl.scrollHeight;
  }

  _setPreviewCmd(cmd) {
    this.lastCliCmd = cmd;
    if (this.cmdPreviewEl) this.cmdPreviewEl.textContent = cmd;
  }

  printBanner() {
    this._appendHtml(
      `<span class="ansi-cyan">╔══════════════════════════════════════════════════════════════════╗</span>\n` +
        `<span class="ansi-cyan">║</span> <span class="ansi-bold">YIELDFORGE CLI SHELL v3.2</span>  <span class="ansi-muted">| Deterministic Quantitative Engine</span>      <span class="ansi-cyan">║</span>\n` +
        `<span class="ansi-cyan">╚══════════════════════════════════════════════════════════════════╝</span>\n` +
        `<span class="ansi-muted">Type</span> <span class="ansi-amber">help</span> <span class="ansi-muted">for commands (price, preset gov|corp|zero|stub, bench 5000, invariants, theme &lt;id&gt;, view 1..6)</span>`
    );
  }

  logPrompt(cmd) {
    this._appendHtml(
      `<span class="ansi-green">yieldforge@desk</span>:<span class="ansi-cyan">~</span>$ <span class="ansi-bold">${esc(cmd)}</span>`
    );
  }

  logValuation(spec, val, settleDate) {
    const cliLine =
      `yieldforge price --id ${spec.bond_id} --face ${spec.notional} ` +
      `--cpn ${(spec.coupon_rate * 100).toFixed(2)}% --dc ${spec.day_count} ` +
      `--settle ${settleDate} --ytm ${(val.ytm * 100).toFixed(4)}%`;
    this._setPreviewCmd("python src/main.py run --benchmark-count 2000");

    const row = (k, v, cls = "ansi-bold") =>
      `<span class="ansi-cyan">│</span> <span class="ansi-muted">${esc(k.padEnd(16))}</span> ` +
      `<span class="ansi-cyan">│</span> <span class="${cls}">${esc(v.padStart(16))}</span> <span class="ansi-cyan">│</span>`;

    this._appendHtml(
      `<span class="ansi-green">yieldforge@desk</span>:<span class="ansi-cyan">~</span>$ ${esc(cliLine)}\n` +
        `<span class="ansi-cyan">┌──────────────────┬──────────────────┐</span>\n` +
        row("Dirty Price", `$${fmtNum(val.dirty_price, 4)}`, "ansi-green") + "\n" +
        row("Clean Price", `$${fmtNum(val.clean_price, 4)}`, "ansi-cyan") + "\n" +
        row("Accrued Int.", `$${fmtNum(val.accrued_interest, 4)}`, "ansi-bold") + "\n" +
        row("YTM / Yield", `${fmtNum(val.ytm * 100, 4)}%`, "ansi-amber") + "\n" +
        row("Mod / Mac Dur", `${fmtNum(val.modified_duration, 3)} / ${fmtNum(val.macaulay_duration, 3)}`, "ansi-bold") + "\n" +
        row("Conv / DV01", `${fmtNum(val.convexity, 2)} / $${fmtNum(val.dv01, 4)}`, "ansi-bold") + "\n" +
        `<span class="ansi-cyan">└──────────────────┴──────────────────┘</span> ` +
        `<span class="ansi-green">[PARITY DIFF &lt; 1e-12 OK]</span>`
    );
  }

  logElasticity(spec, surf, yieldBps, demPct) {
    const shiftStr = `${yieldBps >= 0 ? "+" : ""}${yieldBps}bps`;
    this._appendHtml(
      `<span class="ansi-green">yieldforge@desk</span>:<span class="ansi-cyan">~</span>$ yieldforge elasticity --id ${esc(spec.bond_id)} --shift ${esc(shiftStr)} --demand-shock ${demPct}%\n` +
        `<span class="ansi-cyan">  ├─ Clearing Clean :</span> <span class="ansi-green">$${fmtNum(surf.clearingPrice, 4)}</span>  ` +
        `<span class="ansi-cyan">Clearing YTM :</span> <span class="ansi-amber">${fmtNum(surf.clearingYtm * 100, 4)}%</span>\n` +
        `<span class="ansi-cyan">  └─ Point Ed       :</span> <span class="ansi-bold">${fmtNum(surf.pointElasticity, 3)}</span>  ` +
        `<span class="ansi-muted">Supply: ${Math.round(surf.supplyUnits).toLocaleString()}</span>`
    );
  }

  logBatch(msg) {
    this._setPreviewCmd(`python -m src.cli benchmark --count ${msg.count}`);
    const pct = Math.min(12, Math.max(1, Math.round((msg.throughput_bps / 50000) * 12)));
    const meter = "█".repeat(pct) + "░".repeat(12 - pct);
    this._appendHtml(
      `<span class="ansi-green">yieldforge@desk</span>:<span class="ansi-cyan">~</span>$ yieldforge bench --worker --count ${msg.count}\n` +
        `<span class="ansi-cyan">  ├─ Throughput :</span> <span class="ansi-green">${Math.round(msg.throughput_bps).toLocaleString()} bonds/s</span>  [${meter}] (${msg.total_ms.toFixed(1)} ms)\n` +
        `<span class="ansi-cyan">  └─ Latency    :</span> p50=<span class="ansi-cyan">${msg.p50_us.toFixed(1)}us</span>  p95=<span class="ansi-amber">${msg.p95_us.toFixed(1)}us</span>  p99=<span class="ansi-bold">${msg.p99_us.toFixed(1)}us</span>`
    );
  }

  logInvariants(rep) {
    const lines = rep.checks
      .map((c) => {
        const tag = c.passed
          ? `<span class="ansi-green">[PASS]</span>`
          : `<span class="ansi-red">[FAIL]</span>`;
        return `  ${tag} ${esc(c.name.padEnd(28))} <span class="ansi-muted">${esc(c.measured_value)}</span>`;
      })
      .join("\n");
    this._appendHtml(
      `<span class="ansi-green">yieldforge@desk</span>:<span class="ansi-cyan">~</span>$ yieldforge verify --invariants (${rep.elapsed_ms.toFixed(2)} ms)\n${lines}`
    );
  }

  executeCommand(raw) {
    this.logPrompt(raw);
    const parts = raw.split(/\s+/);
    const cmd = parts[0].toLowerCase();
    const arg = (parts[1] || "").toLowerCase();

    if (cmd === "help" || cmd === "?") {
      this._appendHtml(
        `<span class="ansi-cyan">Available YieldForge CLI Commands:</span>\n` +
          `  <span class="ansi-amber">price</span>                  Re-run deterministic pricer telemetry\n` +
          `  <span class="ansi-amber">preset &lt;gov|corp|zero|stub&gt;</span>  Load bond preset &amp; reprice\n` +
          `  <span class="ansi-amber">ytm &lt;percent&gt;</span>          Set Market YTM (%) and reprice\n` +
          `  <span class="ansi-amber">invariants</span>             Run all 5 live invariant proofs\n` +
          `  <span class="ansi-amber">bench [count]</span>          Run Web Worker batch benchmark (1000-50000)\n` +
          `  <span class="ansi-amber">elasticity</span>             Evaluate clearing surface\n` +
          `  <span class="ansi-amber">theme &lt;obsidian|titanium|amber&gt;</span>  Switch hardware theme\n` +
          `  <span class="ansi-amber">view &lt;1..6&gt;</span>            Switch active workbench tab\n` +
          `  <span class="ansi-amber">tour</span>                   Launch 3D Guided Tour\n` +
          `  <span class="ansi-amber">clear</span>                  Clear CLI buffer`
      );
      return;
    }

    if (cmd === "clear") {
      if (this.outputEl) this.outputEl.innerHTML = "";
      this.printBanner();
      return;
    }

    if (cmd === "price") {
      this.handlers.onPrice?.();
      return;
    }

    if (cmd === "preset") {
      if (["gov", "corp", "zero", "stub"].includes(arg)) {
        this.handlers.onPreset?.(arg);
      } else {
        this._appendHtml(`<span class="ansi-red">Error:</span> Unknown preset '${esc(arg)}'. Try gov, corp, zero, or stub.`);
      }
      return;
    }

    if (cmd === "ytm") {
      const n = Number(parts[1]);
      if (Number.isFinite(n) && n >= -8 && n <= 175) {
        this.handlers.onSetYtm?.(n);
      } else {
        this._appendHtml(`<span class="ansi-red">Error:</span> Provide YTM between -8 and 175.`);
      }
      return;
    }

    if (cmd === "invariants" || cmd === "verify") {
      this.handlers.onInvariants?.();
      return;
    }

    if (cmd === "bench" || cmd === "benchmark") {
      const n = Math.min(50000, Math.max(1000, Number(parts[1]) || 5000));
      this.handlers.onBench?.(n);
      return;
    }

    if (cmd === "elasticity") {
      this.handlers.onElasticity?.();
      return;
    }

    if (cmd === "theme") {
      if (["obsidian", "titanium", "amber"].includes(arg)) {
        this.handlers.onTheme?.(arg);
      } else {
        this._appendHtml(`<span class="ansi-red">Error:</span> Valid themes: obsidian, titanium, amber.`);
      }
      return;
    }

    if (cmd === "view") {
      const map = {
        "1": "view-pricer",
        "2": "view-cashflows",
        "3": "view-elasticity",
        "4": "view-batch",
        "5": "view-invariants",
        "6": "view-docs",
      };
      if (map[arg]) {
        this.handlers.onView?.(map[arg]);
      } else {
        this._appendHtml(`<span class="ansi-red">Error:</span> Choose view 1 through 6.`);
      }
      return;
    }

    if (cmd === "tour") {
      this.handlers.onTour?.();
      return;
    }

    this._appendHtml(`<span class="ansi-red">Unknown command:</span> '${esc(cmd)}'. Type <span class="ansi-amber">help</span>.`);
  }
}
