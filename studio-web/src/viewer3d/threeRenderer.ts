/**
 * Three.js rendering backend for Stage M4a (Rough 3D Viewer) & foundation for M4b (ADR-006).
 *
 * Consumes pure renderer-agnostic MeshBatch3D buffers from sceneBuilder.ts and provides
 * Three.js OrbitControls, directional sun + sky hemisphere lighting, Raycaster picking,
 * and 2D HUD anchor projection—ready for M4b toon shaders, reflective water, clouds, and Kuwahara pass.
 */

import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import type { AABB3D, MeshBatch3D, PickableEntity3D, Vec3 } from "./sceneBuilder";

function buildBufferGeometry(batch: MeshBatch3D): THREE.BufferGeometry {
  const geom = new THREE.BufferGeometry();
  const count = batch.vertexCount;
  const positions = new Float32Array(count * 3);
  const normals = new Float32Array(count * 3);
  const colors = new Float32Array(count * 3);

  const src = batch.vertices;
  for (let i = 0; i < count; i++) {
    const base = i * 10;
    const dst = i * 3;
    positions[dst] = src[base];
    positions[dst + 1] = src[base + 1];
    positions[dst + 2] = src[base + 2];

    normals[dst] = src[base + 3];
    normals[dst + 1] = src[base + 4];
    normals[dst + 2] = src[base + 5];

    colors[dst] = src[base + 6];
    colors[dst + 1] = src[base + 7];
    colors[dst + 2] = src[base + 8];
  }

  geom.setAttribute("position", new THREE.BufferAttribute(positions, 3));
  geom.setAttribute("normal", new THREE.BufferAttribute(normals, 3));
  geom.setAttribute("color", new THREE.BufferAttribute(colors, 3));
  geom.setIndex(new THREE.Uint32BufferAttribute(batch.indices, 1));
  geom.computeBoundingSphere();
  return geom;
}

export class ThreeVillageRenderer {
  private renderer: THREE.WebGLRenderer;
  private scene: THREE.Scene;
  private camera: THREE.PerspectiveCamera;
  private controls: OrbitControls;
  private hemiLight: THREE.HemisphereLight;
  private sunLight: THREE.DirectionalLight;
  private fog: THREE.Fog;

  private opaqueMeshObj: THREE.Mesh | null = null;
  private waterMeshObj: THREE.Mesh | null = null;
  private opaqueMat: THREE.MeshLambertMaterial;
  private waterMat: THREE.MeshPhongMaterial;

  private rafId: number | null = null;
  private disposed = false;
  private onCameraChange?: () => void;

  constructor(canvas: HTMLCanvasElement, opts?: { onCameraChange?: () => void }) {
    this.onCameraChange = opts?.onCameraChange;

    this.renderer = new THREE.WebGLRenderer({
      canvas,
      antialias: true,
      powerPreference: "high-performance",
    });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;

    this.scene = new THREE.Scene();
    const initSky = new THREE.Color(0.38, 0.54, 0.72);
    this.scene.background = initSky.clone();
    this.fog = new THREE.Fog(initSky.clone(), 450, 2200);
    this.scene.fog = this.fog;

    // World Studio uses planar metric (x East, y North) and z Elevation (+Z Up)
    this.camera = new THREE.PerspectiveCamera(45, 1.6, 1.5, 6000);
    this.camera.up.set(0, 0, 1);
    this.camera.position.set(-160, -160, 220);

    this.controls = new OrbitControls(this.camera, canvas);
    this.controls.enableDamping = true;
    this.controls.dampingFactor = 0.08;
    this.controls.screenSpacePanning = false;
    this.controls.minDistance = 16;
    this.controls.maxDistance = 4500;
    this.controls.maxPolarAngle = Math.PI * 0.485;
    this.controls.addEventListener("change", () => {
      this.onCameraChange?.();
    });

    this.hemiLight = new THREE.HemisphereLight(0xdbeafe, 0x4b443c, 0.85);
    this.hemiLight.position.set(0, 0, 400);
    this.scene.add(this.hemiLight);

    this.sunLight = new THREE.DirectionalLight(0xfff4dc, 1.35);
    this.sunLight.position.set(180, -100, 320);
    this.scene.add(this.sunLight);

    this.opaqueMat = new THREE.MeshLambertMaterial({
      vertexColors: true,
      side: THREE.DoubleSide,
    });
    this.waterMat = new THREE.MeshPhongMaterial({
      vertexColors: true,
      transparent: true,
      opacity: 0.86,
      shininess: 70,
      specular: new THREE.Color(0xdbeafe),
      depthWrite: false,
      side: THREE.DoubleSide,
    });

    this.startLoop();
  }

  private startLoop(): void {
    const tick = () => {
      if (this.disposed) return;
      this.rafId = window.requestAnimationFrame(tick);
      this.controls.update();
      this.renderer.render(this.scene, this.camera);
    };
    this.rafId = window.requestAnimationFrame(tick);
  }

  setViewportSize(width: number, height: number): void {
    const w = Math.max(1, Math.floor(width));
    const h = Math.max(1, Math.floor(height));
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(w, h, false);
    this.onCameraChange?.();
  }

  setSceneMeshes(opaque: MeshBatch3D, water: MeshBatch3D): void {
    if (this.opaqueMeshObj) {
      this.scene.remove(this.opaqueMeshObj);
      this.opaqueMeshObj.geometry.dispose();
      this.opaqueMeshObj = null;
    }
    if (this.waterMeshObj) {
      this.scene.remove(this.waterMeshObj);
      this.waterMeshObj.geometry.dispose();
      this.waterMeshObj = null;
    }

    if (opaque.vertexCount > 0 && opaque.triangleCount > 0) {
      const geom = buildBufferGeometry(opaque);
      this.opaqueMeshObj = new THREE.Mesh(geom, this.opaqueMat);
      this.scene.add(this.opaqueMeshObj);
    }
    if (water.vertexCount > 0 && water.triangleCount > 0) {
      const geom = buildBufferGeometry(water);
      this.waterMeshObj = new THREE.Mesh(geom, this.waterMat);
      this.waterMeshObj.renderOrder = 1;
      this.scene.add(this.waterMeshObj);
    }
  }

  setSunTime(timeOfDayHours: number, seasonProgress: number): void {
    const dayFrac = THREE.MathUtils.clamp((timeOfDayHours - 5.0) / 14.0, 0.02, 0.98);
    const sunAz = Math.PI * dayFrac; // Morning East (+x) -> Noon -> Evening West (-x)
    const peakAlt = 1.18 + 0.18 * Math.sin(seasonProgress * Math.PI * 2.0);
    const alt = Math.max(0.12, Math.sin(dayFrac * Math.PI) * peakAlt);

    const sx = Math.cos(sunAz) * Math.cos(alt);
    const sy = -0.28 * Math.cos(alt);
    const sz = Math.sin(alt);
    this.sunLight.position.set(sx * 500, sy * 500, sz * 500);

    const noonProximity = 1.0 - THREE.MathUtils.clamp(Math.abs(timeOfDayHours - 12.0) / 6.5, 0, 1);
    const skyColor = new THREE.Color().setRGB(
      0.34 + 0.22 * (1 - noonProximity),
      0.52 + 0.16 * noonProximity,
      0.66 + 0.20 * noonProximity - 0.16 * (1 - noonProximity),
      THREE.SRGBColorSpace,
    );
    const sunColor = new THREE.Color().setRGB(
      1.0,
      0.82 + 0.16 * noonProximity,
      0.64 + 0.32 * noonProximity,
      THREE.SRGBColorSpace,
    );

    this.scene.background = skyColor;
    this.fog.color.copy(skyColor);
    this.hemiLight.color.copy(skyColor);
    this.sunLight.color.copy(sunColor);
    this.sunLight.intensity = 0.85 + 0.7 * noonProximity;
  }

  fitToBounds(bounds: AABB3D): void {
    const cx = 0.5 * (bounds.min[0] + bounds.max[0]);
    const cy = 0.5 * (bounds.min[1] + bounds.max[1]);
    const cz = 0.5 * (bounds.min[2] + bounds.max[2]);
    const spanX = Math.max(32, bounds.max[0] - bounds.min[0]);
    const spanY = Math.max(32, bounds.max[1] - bounds.min[1]);
    const dist = THREE.MathUtils.clamp(0.5 * Math.hypot(spanX, spanY) * 1.65, 60, 4000);

    const az = -Math.PI * 0.62;
    const el = 0.62;
    this.controls.target.set(cx, cy, cz);
    this.camera.position.set(
      cx + dist * Math.cos(el) * Math.cos(az),
      cy + dist * Math.cos(el) * Math.sin(az),
      cz + dist * Math.sin(el),
    );
    this.camera.updateProjectionMatrix();
    this.controls.update();
    this.onCameraChange?.();
  }

  focusOnPoint(target: Vec3, distance = 90): void {
    const offset = this.camera.position.clone().sub(this.controls.target);
    if (offset.lengthSq() < 1e-3) {
      offset.set(-1, -1, 0.9);
    }
    offset.normalize().multiplyScalar(distance);
    this.controls.target.set(target[0], target[1], target[2]);
    this.camera.position.set(target[0] + offset.x, target[1] + offset.y, target[2] + offset.z);
    this.controls.update();
    this.onCameraChange?.();
  }

  pickAtScreenPoint(
    screenX: number,
    screenY: number,
    viewportW: number,
    viewportH: number,
    pickables: PickableEntity3D[],
  ): PickableEntity3D | null {
    const ndc = new THREE.Vector2(
      (screenX / Math.max(1, viewportW)) * 2 - 1,
      -(screenY / Math.max(1, viewportH)) * 2 + 1,
    );
    const raycaster = new THREE.Raycaster();
    raycaster.setFromCamera(ndc, this.camera);

    const hitPt = new THREE.Vector3();
    const box = new THREE.Box3();
    let best: PickableEntity3D | null = null;
    let bestDistSq = Number.POSITIVE_INFINITY;

    for (const p of pickables) {
      box.min.set(p.bounds.min[0], p.bounds.min[1], p.bounds.min[2]);
      box.max.set(p.bounds.max[0], p.bounds.max[1], p.bounds.max[2]);
      const res = raycaster.ray.intersectBox(box, hitPt);
      if (res) {
        const dSq = raycaster.ray.origin.distanceToSquared(hitPt);
        if (dSq < bestDistSq) {
          bestDistSq = dSq;
          best = p;
        }
      }
    }
    return best;
  }

  projectAnchors(
    pickables: PickableEntity3D[],
    viewportW: number,
    viewportH: number,
  ): Array<{ entity: PickableEntity3D; x: number; y: number; depth: number }> {
    this.camera.updateMatrixWorld();
    const v = new THREE.Vector3();
    const out: Array<{ entity: PickableEntity3D; x: number; y: number; depth: number }> = [];
    for (const p of pickables) {
      v.set(p.labelAnchor[0], p.labelAnchor[1], p.labelAnchor[2]);
      v.project(this.camera);
      if (v.z >= -1 && v.z <= 1 && Math.abs(v.x) <= 1.15 && Math.abs(v.y) <= 1.15) {
        out.push({
          entity: p,
          x: (v.x * 0.5 + 0.5) * viewportW,
          y: (0.5 - v.y * 0.5) * viewportH,
          depth: v.z,
        });
      }
    }
    out.sort((a, b) => b.depth - a.depth);
    return out;
  }

  dispose(): void {
    this.disposed = true;
    if (this.rafId !== null) {
      window.cancelAnimationFrame(this.rafId);
      this.rafId = null;
    }
    this.controls.dispose();
    if (this.opaqueMeshObj) {
      this.opaqueMeshObj.geometry.dispose();
    }
    if (this.waterMeshObj) {
      this.waterMeshObj.geometry.dispose();
    }
    this.opaqueMat.dispose();
    this.waterMat.dispose();
    this.renderer.dispose();
  }
}
