/**
 * Three.js 3D Animated YieldForge Logo Splash
 * Renders 3 metallic yield pillars, circular base pedestal, edge highlights, and orbiting gyro ring.
 * Includes ResizeObserver + inline SVG hardware emblem fallback if WebGL context is unavailable.
 */

import * as THREE from "three";

const LOGO_THEMES = {
  obsidian: { bg: 0x090d12, pad: 0x161b22, bar1: 0x06b6d4, bar2: 0x10b981, bar3: 0x34d399, ring: 0x22d3ee },
  titanium: { bg: 0xe2e8f0, pad: 0xffffff, bar1: 0x0284c7, bar2: 0x059669, bar3: 0x0f766e, ring: 0x0f172a },
  amber: { bg: 0x050505, pad: 0x141414, bar1: 0xd97706, bar2: 0xf59e0b, bar3: 0x22c55e, ring: 0xfbbf24 },
};

export class Logo3DSplash {
  constructor(container, theme = "obsidian") {
    this.container = container;
    this.theme = LOGO_THEMES[theme] ? theme : "obsidian";
    this.disposed = false;
    this.bars = [];
    this.edges = [];
    this.ring = null;
    this.pedestal = null;
    this.renderer = null;
    this._ro = null;

    const pal = LOGO_THEMES[this.theme];
    const w = Math.max(220, container.clientWidth || 340);
    const h = Math.max(190, container.clientHeight || 220);

    try {
      this.scene = new THREE.Scene();
      this.scene.background = new THREE.Color(pal.bg);

      this.camera = new THREE.PerspectiveCamera(40, w / h, 0.1, 100);
      this.camera.position.set(0, 1.35, 6.9);
      this.camera.lookAt(0, 0.15, 0);

      this.renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: "high-performance" });
      this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
      this.renderer.setSize(w, h);
      this.renderer.domElement.style.display = "block";
      this.renderer.domElement.style.maxWidth = "100%";
      container.innerHTML = "";
      container.appendChild(this.renderer.domElement);

      this.scene.add(new THREE.AmbientLight(0xffffff, 1.05));
      const key = new THREE.DirectionalLight(0xffffff, 1.7);
      key.position.set(6, 10, 8);
      this.scene.add(key);

      const rim = new THREE.DirectionalLight(pal.bar1, 1.15);
      rim.position.set(-6, 5, -5);
      this.scene.add(rim);

      this.logoGroup = new THREE.Group();
      this.scene.add(this.logoGroup);

      // Matte Machined Pedestal Platter
      const pedGeom = new THREE.CylinderGeometry(2.05, 2.2, 0.24, 36);
      const pedMat = new THREE.MeshStandardMaterial({
        color: pal.pad,
        roughness: 0.45,
        metalness: 0.4,
      });
      this.pedestal = new THREE.Mesh(pedGeom, pedMat);
      this.pedestal.position.set(0, -1.2, 0);
      this.logoGroup.add(this.pedestal);

      // 3 Rising YieldForge 3D Pillars + Glowing Edge Wireframes
      const specs = [
        { x: -1.05, h: 1.45, color: pal.bar1 },
        { x: 0.0, h: 2.25, color: pal.bar2 },
        { x: 1.05, h: 3.05, color: pal.bar3 },
      ];
      this.bars = specs.map((s) => {
        const geom = new THREE.BoxGeometry(0.68, s.h, 0.68);
        const mat = new THREE.MeshStandardMaterial({
          color: s.color,
          emissive: s.color,
          emissiveIntensity: 0.22,
          roughness: 0.22,
          metalness: 0.42,
        });
        const mesh = new THREE.Mesh(geom, mat);
        mesh.position.set(s.x, -1.08 + s.h * 0.5, 0);
        mesh.scale.y = 0.25;

        const edgeGeom = new THREE.EdgesGeometry(geom);
        const edgeMat = new THREE.LineBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0.35 });
        const wire = new THREE.LineSegments(edgeGeom, edgeMat);
        mesh.add(wire);
        this.edges.push({ edgeGeom, edgeMat });

        this.logoGroup.add(mesh);
        return mesh;
      });

      // Orbiting Precision Gyro Ring
      const torusGeom = new THREE.TorusGeometry(2.3, 0.06, 16, 80);
      const torusMat = new THREE.MeshStandardMaterial({
        color: pal.ring,
        emissive: pal.ring,
        emissiveIntensity: 0.3,
        roughness: 0.2,
        metalness: 0.7,
      });
      this.ring = new THREE.Mesh(torusGeom, torusMat);
      this.ring.rotation.x = Math.PI * 0.36;
      this.ring.rotation.y = Math.PI * 0.14;
      this.logoGroup.add(this.ring);

      this._ro = new ResizeObserver(() => this.resize());
      this._ro.observe(this.container);

      this.startTime = performance.now();
      this._animate();
    } catch (_) {
      this._renderSvgFallback();
    }
  }

  _renderSvgFallback() {
    this.container.innerHTML = `
      <div class="splash-svg-fallback">
        <svg viewBox="0 0 120 120" width="120" height="120" aria-hidden="true">
          <rect x="8" y="8" width="104" height="104" rx="22" fill="#161B22" stroke="#06B6D4" stroke-width="3"/>
          <rect x="25" y="60" width="16" height="36" rx="3" fill="#06B6D4"/>
          <rect x="52" y="42" width="16" height="54" rx="3" fill="#10B981"/>
          <rect x="79" y="24" width="16" height="72" rx="3" fill="#34D399"/>
          <ellipse cx="60" cy="60" rx="48" ry="18" fill="none" stroke="#22D3EE" stroke-width="2.5" transform="rotate(-24 60 60)"/>
        </svg>
      </div>`;
  }

  resize() {
    if (!this.renderer || this.disposed) return;
    const w = Math.max(200, this.container.clientWidth || 300);
    const h = Math.max(180, this.container.clientHeight || 220);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(w, h);
  }

  _animate() {
    if (this.disposed || !this.renderer) return;
    this._raf = requestAnimationFrame(() => this._animate());

    const elapsed = (performance.now() - this.startTime) / 1000;
    this.bars.forEach((bar, i) => {
      const t = Math.min(1, Math.max(0, (elapsed - i * 0.1) / 0.5));
      const eased = 1 - Math.pow(1 - t, 3);
      bar.scale.y = Math.max(0.25, eased);
    });

    this.logoGroup.rotation.y = Math.sin(elapsed * 1.15) * 0.4 + elapsed * 0.65;
    this.ring.rotation.z = elapsed * 1.05;
    this.renderer.render(this.scene, this.camera);
  }

  dispose() {
    this.disposed = true;
    if (this._raf) cancelAnimationFrame(this._raf);
    if (this._ro) this._ro.disconnect();
    this.bars.forEach((b) => {
      b.geometry.dispose();
      b.material.dispose();
    });
    this.edges.forEach((e) => {
      e.edgeGeom.dispose();
      e.edgeMat.dispose();
    });
    if (this.pedestal) {
      this.pedestal.geometry.dispose();
      this.pedestal.material.dispose();
    }
    if (this.ring) {
      this.ring.geometry.dispose();
      this.ring.material.dispose();
    }
    if (this.renderer) this.renderer.dispose();
  }
}
