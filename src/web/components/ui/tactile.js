/**
 * Tactile 3D Hardware UI helpers:
 * - CSS 3D perspective card tilt on KPI cards
 * - Animated tabular-numeral counters
 * - Theme & layout mode persistence
 */

export function bindTactileTiltCards(selector = ".tilt-card") {
  document.querySelectorAll(selector).forEach((card) => {
    if (card.dataset.tiltBound) return;
    card.dataset.tiltBound = "1";
    card.addEventListener("pointermove", (e) => {
      const r = card.getBoundingClientRect();
      const nx = ((e.clientX - r.left) / r.width - 0.5) * 2;
      const ny = ((e.clientY - r.top) / r.height - 0.5) * 2;
      card.style.transform = `perspective(900px) rotateX(${(-ny * 5).toFixed(2)}deg) rotateY(${(nx * 6).toFixed(2)}deg) translateY(-2px)`;
    });
    card.addEventListener("pointerleave", () => {
      card.style.transform = "";
    });
  });
}

export function animateTabularCounter(el, targetValue, formatFn, durationMs = 420) {
  if (!el) return;
  const start = performance.now();
  const prev = Number(el.dataset.lastVal ?? 0);
  const safeTarget = Number.isFinite(targetValue) ? targetValue : 0;
  el.dataset.lastVal = String(safeTarget);

  function frame(now) {
    const t = Math.min(1, (now - start) / durationMs);
    const eased = 1 - Math.pow(1 - t, 3);
    const cur = prev + (safeTarget - prev) * eased;
    el.textContent = formatFn(cur);
    if (t < 1) requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);
}

export function applyWorkspaceTheme(themeName, scenes = []) {
  const valid = ["obsidian", "titanium", "amber"].includes(themeName) ? themeName : "obsidian";
  document.documentElement.setAttribute("data-theme", valid);
  localStorage.setItem("yieldforge_theme", valid);

  const metaColors = {
    obsidian: "#0D1117",
    titanium: "#F1F5F9",
    amber: "#0A0A0A",
  };
  const metaTag = document.querySelector('meta[name="theme-color"]');
  if (metaTag) metaTag.setAttribute("content", metaColors[valid]);

  scenes.forEach((sc) => {
    if (sc && typeof sc.setTheme === "function") sc.setTheme(valid);
  });
  return valid;
}

export function applyWorkspaceLayout(layoutName, scenes = []) {
  const valid = ["compact", "showcase", "split"].includes(layoutName) ? layoutName : "compact";
  document.documentElement.setAttribute("data-layout", valid);
  localStorage.setItem("yieldforge_layout", valid);
  setTimeout(() => {
    scenes.forEach((sc) => {
      if (sc && typeof sc.resize === "function") sc.resize();
    });
  }, 40);
  return valid;
}
