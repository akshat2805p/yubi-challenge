/**
 * Interactive Three.js 3D Extruded Cash-Flow Skyline
 * Displays Coupon, Principal, and Present Value (PV) 3D columns with OrbitControls & raycasting.
 */

import * as THREE from "three";
import { OrbitControls } from "../../vendor/OrbitControls.js";

const THEME_PALETTES = {
  obsidian: {
    bg: 0x0b0f14,
    grid1: 0x1e293b,
    grid2: 0x131b26,
    coupon: 0x10b981,
    principal: 0x06b6d4,
    pv: 0xf59e0b,
    base: 0x161b22,
  },
  titanium: {
    bg: 0xe8edf4,
    grid1: 0xcbd5e1,
    grid2: 0xdbe3ee,
    coupon: 0x059669,
    principal: 0x0284c7,
    pv: 0xd97706,
    base: 0xffffff,
  },
  amber: {
    bg: 0x070707,
    grid1: 0x262626,
    grid2: 0x161616,
    coupon: 0x22c55e,
    principal: 0xf59e0b,
    pv: 0xfbbf24,
    base: 0x121212,
  },
};

export class CashFlow3DScene {
  constructor(container, tooltipEl) {
    this.container = container;
    this.tooltipEl = tooltipEl;
    this.theme = "obsidian";
    this.schedule = [];
    this.pickables = [];

    this.scene = new THREE.Scene();
    const w = Math.max(220, container.clientWidth || 320);
    const h = Math.max(210, container.clientHeight || 260);

    this.camera = new THREE.PerspectiveCamera(42, w / h, 0.1, 200);
    this.camera.position.set(11, 8.5, 13);

    this.renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: "high-performance" });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.renderer.setSize(w, h);
    this.renderer.domElement.style.display = "block";
    this.renderer.domElement.style.maxWidth = "100%";
    this.renderer.shadowMap.enabled = true;
    this.renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    container.innerHTML = "";
    container.appendChild(this.renderer.domElement);

    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    this.controls.dampingFactor = 0.08;
    this.controls.maxPolarAngle = Math.PI / 2 - 0.05;
    this.controls.minDistance = 5;
    this.controls.maxDistance = 35;

    // Hardware studio directional lights
    this.ambient = new THREE.AmbientLight(0xffffff, 0.72);
    this.scene.add(this.ambient);

    this.dirLight = new THREE.DirectionalLight(0xffffff, 1.35);
    this.dirLight.position.set(12, 18, 10);
    this.dirLight.castShadow = true;
    this.scene.add(this.dirLight);

    this.rimLight = new THREE.DirectionalLight(0x06b6d4, 0.55);
    this.rimLight.position.set(-10, 8, -8);
    this.scene.add(this.rimLight);

    this.rootGroup = new THREE.Group();
    this.scene.add(this.rootGroup);

    this.raycaster = new THREE.Raycaster();
    this.pointer = new THREE.Vector2(-99, -99);

    this._bindEvents();
    this._applyThemeScene();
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
    if (!this.tooltipEl || !this.pickables.length) return;
    this.raycaster.setFromCamera(this.pointer, this.camera);
    const hits = this.raycaster.intersectObjects(this.pickables, false);
    if (!hits.length) {
      this.tooltipEl.classList.add("hidden");
      return;
    }
    const meta = hits[0].object.userData;
    this.tooltipEl.innerHTML =
      `<strong>#${meta.period_index} (${meta.payment_date})</strong><br/>` +
      `${meta.kind}: <strong>$${meta.value.toFixed(2)}</strong><br/>` +
      `Total CF: $${meta.total_cash_flow.toFixed(2)} | PV: $${meta.present_value.toFixed(2)}`;
    this.tooltipEl.style.left = `${px + 14}px`;
    this.tooltipEl.style.top = `${Math.max(8, py - 18)}px`;
    this.tooltipEl.classList.remove("hidden");
  }

  setTheme(theme) {
    this.theme = THEME_PALETTES[theme] ? theme : "obsidian";
    this._applyThemeScene();
    this.setSchedule(this.schedule);
  }

  _applyThemeScene() {
    const pal = THEME_PALETTES[this.theme];
    this.scene.background = new THREE.Color(pal.bg);
    this.rimLight.color.setHex(pal.principal);
  }

  resetCamera() {
    this.camera.position.set(11, 8.5, 13);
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

  setSchedule(schedule) {
    this.schedule = Array.isArray(schedule) ? schedule : [];
    while (this.rootGroup.children.length) {
      const child = this.rootGroup.children.pop();
      if (child.geometry) child.geometry.dispose();
      if (child.material) child.material.dispose();
    }
    this.pickables = [];

    const pal = THEME_PALETTES[this.theme];
    const grid = new THREE.GridHelper(22, 22, pal.grid1, pal.grid2);
    this.rootGroup.add(grid);

    if (!this.schedule.length) return;

    // Group or show up to 36 periods cleanly across X axis
    const items = this.schedule.slice(0, 40);
    const n = items.length;
    const maxVal = Math.max(...items.map((p) => p.total_cash_flow), 1);
    const maxHeight = 6.2;
    const spacing = Math.min(0.95, 16 / Math.max(n, 4));
    const barW = spacing * 0.56;
    const startX = -((n - 1) * spacing) / 2;

    const cpnMat = new THREE.MeshStandardMaterial({ color: pal.coupon, roughness: 0.35, metalness: 0.2 });
    const prinMat = new THREE.MeshStandardMaterial({ color: pal.principal, roughness: 0.3, metalness: 0.25 });
    const pvMat = new THREE.MeshStandardMaterial({ color: pal.pv, roughness: 0.35, metalness: 0.2 });

    items.forEach((p, i) => {
      const x = startX + i * spacing;
      const hCpn = Math.max(0.05, (p.coupon_amount / maxVal) * maxHeight);
      const hPrin = (p.principal_amount / maxVal) * maxHeight;
      const hPv = Math.max(0.04, (p.present_value / maxVal) * maxHeight);

      // Back row: Nominal Coupon + Principal
      if (p.coupon_amount > 0) {
        const gC = new THREE.BoxGeometry(barW, hCpn, barW);
        const mC = new THREE.Mesh(gC, cpnMat);
        mC.position.set(x, hCpn / 2, -0.55);
        mC.castShadow = true;
        mC.userData = { ...p, kind: "Nominal Coupon", value: p.coupon_amount };
        this.rootGroup.add(mC);
        this.pickables.push(mC);
      }

      if (hPrin > 0.01) {
        const gP = new THREE.BoxGeometry(barW, hPrin, barW);
        const mP = new THREE.Mesh(gP, prinMat);
        mP.position.set(x, hCpn + hPrin / 2, -0.55);
        mP.castShadow = true;
        mP.userData = { ...p, kind: "Principal Redemption", value: p.principal_amount };
        this.rootGroup.add(mP);
        this.pickables.push(mP);
      }

      // Front row: Discounted Present Value (PV)
      if (p.present_value > 0) {
        const gV = new THREE.BoxGeometry(barW * 0.86, hPv, barW * 0.86);
        const mV = new THREE.Mesh(gV, pvMat);
        mV.position.set(x, hPv / 2, 0.55);
        mV.castShadow = true;
        mV.userData = { ...p, kind: "Discounted PV", value: p.present_value };
        this.rootGroup.add(mV);
        this.pickables.push(mV);
      }
    });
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
