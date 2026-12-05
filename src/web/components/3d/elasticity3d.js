/**
 * Interactive Three.js 3D Yield - Price - Demand Elasticity Terrain Surface
 * Visualizes demand volume Q(P, elasticity) across yield shock scenarios with clearing plane.
 */

import * as THREE from "three";
import { OrbitControls } from "../../vendor/OrbitControls.js";

const THEME_PALETTES = {
  obsidian: { bg: 0x0b0f14, grid1: 0x1e293b, grid2: 0x131b26, wire: 0x0f172a, supply: 0xf59e0b, low: 0x06b6d4, high: 0x10b981 },
  titanium: { bg: 0xe8edf4, grid1: 0xcbd5e1, grid2: 0xdbe3ee, wire: 0x334155, supply: 0xd97706, low: 0x0284c7, high: 0x059669 },
  amber: { bg: 0x070707, grid1: 0x262626, grid2: 0x161616, wire: 0x1c1917, supply: 0x22c55e, low: 0xb45309, high: 0xf59e0b },
};

export class Elasticity3DScene {
  constructor(container, tooltipEl) {
    this.container = container;
    this.tooltipEl = tooltipEl;
    this.theme = "obsidian";
    this.data = null;
    this.mesh = null;

    this.scene = new THREE.Scene();
    const w = Math.max(220, container.clientWidth || 320);
    const h = Math.max(210, container.clientHeight || 260);

    this.camera = new THREE.PerspectiveCamera(42, w / h, 0.1, 200);
    this.camera.position.set(10.5, 8.2, 11.5);

    this.renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: "high-performance" });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.renderer.setSize(w, h);
    this.renderer.domElement.style.display = "block";
    this.renderer.domElement.style.maxWidth = "100%";
    container.innerHTML = "";
    container.appendChild(this.renderer.domElement);

    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    this.controls.dampingFactor = 0.08;
    this.controls.maxPolarAngle = Math.PI / 2 - 0.05;
    this.controls.minDistance = 5;
    this.controls.maxDistance = 30;

    this.scene.add(new THREE.AmbientLight(0xffffff, 0.82));
    const dir = new THREE.DirectionalLight(0xffffff, 1.25);
    dir.position.set(10, 16, 8);
    this.scene.add(dir);

    this.rootGroup = new THREE.Group();
    this.scene.add(this.rootGroup);
    this.raycaster = new THREE.Raycaster();
    this.pointer = new THREE.Vector2(-99, -99);

    this._bindEvents();
    this._applyTheme();
    this._animate();
  }

  _bindEvents() {
    this._ro = new ResizeObserver(() => this.resize());
    this._ro.observe(this.container);
    this.renderer.domElement.addEventListener("pointermove", (e) => {
      const rect = this.renderer.domElement.getBoundingClientRect();
      this.pointer.x = ((e.clientX - rect.left) / rect.width) * 2 - 1;
      this.pointer.y = -((e.clientY - rect.top) / rect.height) * 2 + 1;
      this._updateHover(e.clientX - rect.left, e.clientY - rect.top);
    });
    this.renderer.domElement.addEventListener("pointerleave", () => {
      if (this.tooltipEl) this.tooltipEl.classList.add("hidden");
    });
  }

  _updateHover(px, py) {
    if (!this.tooltipEl || !this.mesh || !this.data) return;
    this.raycaster.setFromCamera(this.pointer, this.camera);
    const hits = this.raycaster.intersectObject(this.mesh, false);
    if (!hits.length) {
      this.tooltipEl.classList.add("hidden");
      return;
    }
    const pt = hits[0].point;
    // Map world X, Z back to nearest grid cell
    const rows = this.data.surface.length;
    const cols = this.data.surface[0].length;
    const colIdx = Math.max(0, Math.min(cols - 1, Math.round(((pt.x + 6) / 12) * (cols - 1))));
    const rowIdx = Math.max(0, Math.min(rows - 1, Math.round(((pt.z + 5) / 10) * (rows - 1))));
    const cell = this.data.surface[rowIdx][colIdx];
    this.tooltipEl.innerHTML =
      `<strong>Shock ${cell.shock_bps > 0 ? "+" : ""}${cell.shock_bps} bps | &epsilon;=${cell.elasticity}</strong><br/>` +
      `Price: $${cell.price.toFixed(2)} | YTM: ${(cell.ytm * 100).toFixed(2)}%<br/>` +
      `Demand: ${Math.round(cell.demand).toLocaleString()} (${(cell.fill_ratio * 100).toFixed(1)}% fill)`;
    this.tooltipEl.style.left = `${px + 14}px`;
    this.tooltipEl.style.top = `${Math.max(8, py - 18)}px`;
    this.tooltipEl.classList.remove("hidden");
  }

  setTheme(theme) {
    this.theme = THEME_PALETTES[theme] ? theme : "obsidian";
    this._applyTheme();
    if (this.data) this.setSurfaceData(this.data);
  }

  _applyTheme() {
    this.scene.background = new THREE.Color(THEME_PALETTES[this.theme].bg);
  }

  resetCamera() {
    this.camera.position.set(10.5, 8.2, 11.5);
    this.controls.target.set(0, 1.5, 0);
    this.controls.update();
  }

  resize() {
    const w = Math.max(220, this.container.clientWidth || 320);
    const h = Math.max(210, this.container.clientHeight || 240);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(w, h);
  }

  setSurfaceData(surfaceData) {
    this.data = surfaceData;
    while (this.rootGroup.children.length) {
      const ch = this.rootGroup.children.pop();
      if (ch.geometry) ch.geometry.dispose();
      if (ch.material) ch.material.dispose();
    }
    this.mesh = null;

    const pal = THEME_PALETTES[this.theme];
    const grid = new THREE.GridHelper(16, 16, pal.grid1, pal.grid2);
    this.rootGroup.add(grid);

    if (!surfaceData || !surfaceData.surface?.length) return;

    const rows = surfaceData.surface.length;
    const cols = surfaceData.surface[0].length;
    const allQ = surfaceData.surface.flat().map((c) => c.demand);
    const maxQ = Math.max(...allQ, surfaceData.supplyUnits * 1.2, 1);

    const geom = new THREE.BufferGeometry();
    const positions = [];
    const colors = [];
    const indices = [];

    const cLow = new THREE.Color(pal.low);
    const cHigh = new THREE.Color(pal.high);
    const maxH = 5.5;

    for (let r = 0; r < rows; r++) {
      for (let c = 0; c < cols; c++) {
        const cell = surfaceData.surface[r][c];
        const x = -6 + (c / (cols - 1)) * 12;
        const z = -5 + (r / (rows - 1)) * 10;
        const norm = Math.min(1, Math.max(0, cell.demand / maxQ));
        const y = 0.1 + norm * maxH;
        positions.push(x, y, z);

        const col = cLow.clone().lerp(cHigh, norm);
        colors.push(col.r, col.g, col.b);
      }
    }

    for (let r = 0; r < rows - 1; r++) {
      for (let c = 0; c < cols - 1; c++) {
        const a = r * cols + c;
        const b = a + 1;
        const d = (r + 1) * cols + c;
        const e = d + 1;
        indices.push(a, d, b, b, d, e);
      }
    }

    geom.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
    geom.setAttribute("color", new THREE.Float32BufferAttribute(colors, 3));
    geom.setIndex(indices);
    geom.computeVertexNormals();

    const mat = new THREE.MeshStandardMaterial({
      vertexColors: true,
      side: THREE.DoubleSide,
      roughness: 0.42,
      metalness: 0.15,
    });
    this.mesh = new THREE.Mesh(geom, mat);
    this.rootGroup.add(this.mesh);

    // Crisp wireframe overlay
    const wire = new THREE.LineSegments(
      new THREE.WireframeGeometry(geom),
      new THREE.LineBasicMaterial({ color: pal.wire })
    );
    wire.position.y = 0.01;
    this.rootGroup.add(wire);

    // Solid wireframe Supply Clearing Plane frame at y = supply height
    const supY = 0.1 + Math.min(1, surfaceData.supplyUnits / maxQ) * maxH;
    const planeEdges = new THREE.EdgesGeometry(new THREE.BoxGeometry(12.2, 0.04, 10.2));
    const supFrame = new THREE.LineSegments(
      planeEdges,
      new THREE.LineBasicMaterial({ color: pal.supply })
    );
    supFrame.position.set(0, supY, 0);
    this.rootGroup.add(supFrame);
  }

  _animate() {
    this._raf = requestAnimationFrame(() => this._animate());
    this.controls.update();
    this.renderer.render(this.scene, this.camera);
  }

  dispose() {
    cancelAnimationFrame(this._raf);
    if (this._ro) this._ro.disconnect();
    this.controls.dispose();
    this.renderer.dispose();
  }
}
