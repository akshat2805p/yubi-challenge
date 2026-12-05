/**
 * Interactive Tactile 3D Guided Tour Controller
 * Highlights target UI panels cleanly (no blur) and switches tabs automatically per step.
 */

const TOUR_STEPS = [
  {
    title: "1. Unified Hardware Control Bar",
    target: ".hw-header-shell",
    view: "view-pricer",
    body: "Switch live between Obsidian Hardware, Titanium Daylight, and Bloomberg Amber themes, change UI layout density (Compact / Showcase / Split-Screen), install as an offline PWA, or sign in to your account.",
  },
  {
    title: "2. Term-Sheet & Inverse YTM Pricer",
    target: ".inputs-panel",
    view: "view-pricer",
    body: "Configure Face Value, Coupon, Frequency, Day-Count (ACT/365, ACT/360, 30/360, ACT/ACT), and Business-Day Roll. Toggle Inverse Mode to solve YTM from a market price, or press Ctrl+Enter to recalculate.",
  },
  {
    title: "3. Tactile 3D KPI Cards & Skyline",
    target: "#pricer-kpis",
    view: "view-pricer",
    body: "View real-time Dirty Price, Clean Price, Accrued Interest, YTM, Macaulay/Modified Duration, Convexity, and DV01 with animated tabular counters and subtle 3D tilt.",
  },
  {
    title: "4. Interactive 3D Cash-Flow Skyline",
    target: "#webgl-cf-full",
    view: "view-cashflows",
    body: "Drag to rotate and scroll to zoom the Three.js 3D Cash-Flow Skyline comparing nominal Coupon + Principal columns against Discounted Present Value (PV). Export schedules as CSV or JSON.",
  },
  {
    title: "5. 3D Yield–Price–Demand Surface",
    target: "#webgl-el-3d",
    view: "view-elasticity",
    body: "Explore how bond price, yield shocks, and buyer demand interact across a 3D Three.js mesh terrain. Adjust yield, elasticity, and supply sliders to compute market-clearing prices live.",
  },
  {
    title: "6. Web Worker Batch Engine (1k–50k Bonds)",
    target: "#view-batch .hw-panel",
    view: "view-batch",
    body: "Run 1,000 to 50,000 synthetic bond valuations off the main thread in a dedicated Web Worker with live throughput (bonds/sec) and p50/p95/p99 latency histograms.",
  },
  {
    title: "7. Live Invariant Suite & Docs",
    target: "#inv-led-grid",
    view: "view-invariants",
    body: "Verify all 5 deterministic mathematical guarantees with green/red hardware LEDs, and open Tab 6 (Docs & Formulas) anytime for equations, API routes, and keyboard shortcuts.",
  },
];

export class GuidedTour {
  constructor(switchViewFn) {
    this.switchViewFn = switchViewFn;
    this.index = 0;
    this.activeEl = null;

    this.card = document.getElementById("tour-popover");
    this.titleEl = document.getElementById("tour-title");
    this.bodyEl = document.getElementById("tour-body");
    this.stepEl = document.getElementById("tour-step-meta");
    this.prevBtn = document.getElementById("btn-tour-prev");
    this.nextBtn = document.getElementById("btn-tour-next");
    this.closeBtn = document.getElementById("btn-tour-close");

    this.prevBtn.addEventListener("click", () => this.go(this.index - 1));
    this.nextBtn.addEventListener("click", () => {
      if (this.index >= TOUR_STEPS.length - 1) this.stop();
      else this.go(this.index + 1);
    });
    this.closeBtn.addEventListener("click", () => this.stop());
  }

  start() {
    this.go(0);
  }

  go(idx) {
    this.clearHighlight();
    this.index = Math.max(0, Math.min(TOUR_STEPS.length - 1, idx));
    const step = TOUR_STEPS[this.index];
    this.switchViewFn(step.view);

    this.titleEl.textContent = step.title;
    this.bodyEl.textContent = step.body;
    this.stepEl.textContent = `Step ${this.index + 1} of ${TOUR_STEPS.length}`;
    this.prevBtn.disabled = this.index === 0;
    this.nextBtn.textContent = this.index === TOUR_STEPS.length - 1 ? "Finish Tour" : "Next Step";
    this.card.classList.remove("hidden");

    setTimeout(() => {
      const hdr = document.getElementById("hw-header-shell");
      if (hdr) hdr.classList.toggle("is-open", this.index === 0);
      const target = document.querySelector(step.target);
      if (target) {
        this.activeEl = target;
        target.classList.add("tour-highlight");
        target.scrollIntoView({ behavior: "smooth", block: "nearest" });
      }
    }, 60);
  }

  clearHighlight() {
    if (this.activeEl) {
      this.activeEl.classList.remove("tour-highlight");
      this.activeEl = null;
    }
  }

  stop() {
    this.clearHighlight();
    document.getElementById("hw-header-shell")?.classList.remove("is-open");
    this.card.classList.add("hidden");
    localStorage.setItem("yieldforge_tour_seen", "1");
  }
}
