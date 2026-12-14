/**
 * Reusable Painterly 3D Village Asset Kit (ADR-006 / M4b).
 *
 * Adapts the hand-built Three.js objects and geometry utilities from
 * reference/style-test-02-painterly-village.html into reusable asset builders
 * (house, school, granary, trees, crops, people, cart, path, river, terrain & meadow)
 * driven strictly by read-only World Studio scene descriptors.
 */

import * as THREE from "three";
import * as BGU from "three/examples/jsm/utils/BufferGeometryUtils.js";
import {
  type PainterlyMaterialKit,
  col,
  createSeededRng,
  fbm,
  n3,
  sstep,
  vnoise,
} from "./painterlyMaterials";
import type {
  PlacedBuildingAsset,
  PlacedCartAsset,
  PlacedFieldAsset,
  PlacedPathSpline,
  PlacedPersonAsset,
  PlacedRiverAsset,
  PlacedTreeAsset,
  WorldScene3D,
} from "./sceneBuilder";

/* ---------- World (wx, wy, wz) <-> Three.js Y-up (X, Y, Z) ---------- */

export function worldToThree(wx: number, wy: number, wz: number): THREE.Vector3 {
  return new THREE.Vector3(wx, wz, -wy);
}

export function planarDirToThreeYaw(fx: number, fy: number): number {
  return Math.atan2(fx, -fy);
}

/* ---------- Geometry & Vertex-Paint Helpers (from style-test-02) ---------- */

type MatKey = keyof PainterlyMaterialKit["materials"];
type GeomBucket = Partial<Record<MatKey, THREE.BufferGeometry[]>>;

const box = (w: number, h: number, d: number): THREE.BufferGeometry =>
  new THREE.BoxGeometry(w, h, d);

function projUV(g: THREE.BufferGeometry, scale: number, swap = false): THREE.BufferGeometry {
  const p = g.attributes.position;
  const n = g.attributes.normal;
  const uv = new Float32Array(p.count * 2);
  for (let i = 0; i < p.count; i++) {
    const ax = Math.abs(n.getX(i));
    const ay = Math.abs(n.getY(i));
    const az = Math.abs(n.getZ(i));
    let u: number;
    let v: number;
    if (ax >= ay && ax >= az) {
      u = p.getZ(i);
      v = p.getY(i);
    } else if (ay >= az) {
      u = p.getX(i);
      v = p.getZ(i);
    } else {
      u = p.getX(i);
      v = p.getY(i);
    }
    if (swap) [u, v] = [v, u];
    uv[i * 2] = u / scale;
    uv[i * 2 + 1] = v / scale;
  }
  g.setAttribute("uv", new THREE.BufferAttribute(uv, 2));
  return g;
}

export function normalizeGeometryForMerge(
  geom: THREE.BufferGeometry,
  needsVertexColors: boolean,
): THREE.BufferGeometry {
  const g = geom.index ? geom.toNonIndexed() : geom.clone();
  const keep = new Set(["position", "normal", "uv", ...(needsVertexColors ? ["color"] : [])]);
  for (const k of Object.keys(g.attributes)) {
    if (!keep.has(k)) g.deleteAttribute(k);
  }
  if (!g.attributes.normal) {
    g.computeVertexNormals();
  }
  if (!g.attributes.uv) {
    g.setAttribute(
      "uv",
      new THREE.BufferAttribute(new Float32Array(g.attributes.position.count * 2), 2),
    );
  }
  if (needsVertexColors && !g.attributes.color) {
    const c = new Float32Array(g.attributes.position.count * 3).fill(1);
    g.setAttribute("color", new THREE.BufferAttribute(c, 3));
  }
  g.clearGroups();
  return g;
}

export function buildMergedMesh(
  list: THREE.BufferGeometry[] | undefined,
  kit: PainterlyMaterialKit,
  key: MatKey,
  castShadow = true,
): THREE.Mesh | null {
  if (!list || list.length === 0) return null;
  const mat = kit.materials[key];
  const needsColors = Boolean((mat as THREE.Material & { vertexColors?: boolean }).vertexColors);
  const uvScale = kit.uvScales[key];
  const normalized = list.map((raw) => {
    const swap = Boolean(raw.userData?.swap);
    const g = normalizeGeometryForMerge(raw, needsColors);
    if (uvScale) projUV(g, uvScale, swap);
    raw.dispose();
    return g;
  });
  const merged = BGU.mergeGeometries(normalized, false);
  for (const g of normalized) g.dispose();
  if (!merged) return null;
  const mesh = new THREE.Mesh(merged, mat);
  mesh.castShadow = castShadow;
  mesh.receiveShadow = true;
  return mesh;
}

export function paintVertexGradient(
  g: THREE.BufferGeometry,
  cA: THREE.Color,
  cB: THREE.Color,
  offsetSeed: number,
  jitter = 0.25,
): THREE.BufferGeometry {
  const p = g.attributes.position;
  const n = g.attributes.normal;
  const c = new Float32Array(p.count * 3);
  const tmp = new THREE.Color();
  for (let i = 0; i < p.count; i++) {
    const k = Math.min(
      1,
      Math.max(
        0,
        (n.getY(i) * 0.5 + 0.5) * (1 - jitter) +
          vnoise(p.getX(i) * 3 + offsetSeed, p.getZ(i) * 3 + p.getY(i) * 2) * jitter,
      ),
    );
    tmp.copy(cA).lerp(cB, k);
    c.set([tmp.r, tmp.g, tmp.b], i * 3);
  }
  g.setAttribute("color", new THREE.BufferAttribute(c, 3));
  return g;
}

export function makeFoliageBlob(
  radius: number,
  detail: number,
  cA: THREE.Color,
  cB: THREE.Color,
  offsetSeed: number,
  squashY = 1.0,
): THREE.BufferGeometry {
  let g: THREE.BufferGeometry = new THREE.IcosahedronGeometry(radius, detail);
  g.deleteAttribute("normal");
  g.deleteAttribute("uv");
  g = BGU.mergeVertices(g);
  const p = g.attributes.position;
  const v = new THREE.Vector3();
  for (let i = 0; i < p.count; i++) {
    v.fromBufferAttribute(p, i);
    const k =
      1 +
      (n3((v.x * 2.2) / radius + offsetSeed, (v.y * 2.2) / radius, (v.z * 2.2) / radius) - 0.5) *
        0.5;
    p.setXYZ(i, v.x * k, v.y * k * squashY, v.z * k);
  }
  g.computeVertexNormals();
  paintVertexGradient(g, cA, cB, offsetSeed);
  return g;
}

/* ---------- Shared Architectural Sub-Parts (Windows, Shutters, Doors, Pots, Barrels) ---------- */

type WallFace = "front" | "back" | "left" | "right";

function faceMatrix(face: WallFace, W: number, D: number, u: number, y: number): THREE.Matrix4 {
  const m = new THREE.Matrix4();
  const map: Record<WallFace, [[number, number, number], number]> = {
    front: [[u, y, D / 2], 0],
    back: [[-u, y, -D / 2], Math.PI],
    right: [[W / 2, y, -u], Math.PI / 2],
    left: [[-W / 2, y, u], -Math.PI / 2],
  };
  const [pos, rotY] = map[face];
  m.makeRotationY(rotY);
  m.setPosition(pos[0], pos[1], pos[2]);
  return m;
}

function makeArchShape(w: number, h: number, arched: boolean): THREE.Shape {
  const r = w / 2;
  const s = new THREE.Shape();
  s.moveTo(-r, 0);
  s.lineTo(r, 0);
  if (arched) {
    s.lineTo(r, Math.max(0.05, h - r));
    s.absarc(0, Math.max(0.05, h - r), r, 0, Math.PI, false);
  } else {
    s.lineTo(r, h);
    s.lineTo(-r, h);
  }
  s.lineTo(-r, 0);
  return s;
}

const extrudeFlat = (shape: THREE.Shape, depth: number): THREE.ExtrudeGeometry =>
  new THREE.ExtrudeGeometry(shape, { depth, bevelEnabled: false, curveSegments: 12 });

function buildWindowParts(
  w: number,
  h: number,
  flowers: boolean,
  rng: () => number,
): Array<[THREE.BufferGeometry, MatKey]> {
  const R = (a: number, b: number) => a + (b - a) * rng();
  const out: Array<[THREE.BufferGeometry, MatKey]> = [];
  const add = (g: THREE.BufferGeometry, k: MatKey) => out.push([g, k]);

  add(box(w, h, 0.08).translate(0, 0, -0.01), "glass");
  add(box(w, 0.05, 0.05).translate(0, h * 0.1, 0.04), "teal");
  add(box(0.05, h, 0.05).translate(0, 0, 0.04), "teal");
  add(box(w + 0.12, 0.08, 0.08).translate(0, h / 2, 0.03), "teal");
  add(box(w + 0.12, 0.08, 0.08).translate(0, -h / 2, 0.03), "teal");
  add(box(0.08, h, 0.08).translate(-w / 2, 0, 0.03), "teal");
  add(box(0.08, h, 0.08).translate(w / 2, 0, 0.03), "teal");

  const sw = w * 0.52;
  for (const s of [-1, 1]) {
    const g = box(sw, h * 1.04, 0.05);
    g.translate((s * sw) / 2, 0, 0);
    g.rotateY(-s * 0.4);
    g.translate(s * (w / 2 + 0.05), 0, 0.07);
    add(g, "shutter");
  }
  add(box(w + 0.36, 0.1, 0.28).translate(0, -h / 2 - 0.07, 0.1), "trim");
  add(box(w + 0.34, 0.16, 0.1).translate(0, h / 2 + 0.11, 0.02), "wood");

  if (flowers) {
    add(box(w + 0.1, 0.22, 0.26).translate(0, -h / 2 - 0.24, 0.24), "wood");
    for (let i = 0; i < 8; i++) {
      add(
        makeFoliageBlob(R(0.08, 0.13), 1, col("#2f7a33"), col("#6fb446"), R(0, 80)).translate(
          R(-w / 2, w / 2),
          -h / 2 - 0.08,
          R(0.16, 0.34),
        ),
        "leaf",
      );
    }
    const bloomA = rng() < 0.5 ? col("#d63f6e") : col("#e58a2f");
    const bloomB = rng() < 0.5 ? col("#ff94b8") : col("#ffd96a");
    for (let i = 0; i < 10; i++) {
      add(
        makeFoliageBlob(R(0.05, 0.08), 1, bloomA, bloomB, R(0, 80)).translate(
          R(-w / 2, w / 2),
          -h / 2 + R(-0.04, 0.06),
          R(0.14, 0.38),
        ),
        "leaf",
      );
    }
  }
  return out;
}

function buildDoorParts(
  w: number,
  h: number,
  arched: boolean,
): Array<[THREE.BufferGeometry, MatKey]> {
  return [
    [extrudeFlat(makeArchShape(w + 0.36, h + 0.18, arched), 0.07).translate(0, 0, -0.03), "trim"],
    [extrudeFlat(makeArchShape(w, h, arched), 0.1).translate(0, 0, -0.02), "wood"],
    [box(0.08, 0.08, 0.08).translate(w * 0.32, h * 0.45, 0.11), "iron"],
  ];
}

function addTerracottaPot(
  put: (g: THREE.BufferGeometry, k: MatKey) => void,
  x: number,
  z: number,
  scale: number,
  withFlowers: boolean,
  rng: () => number,
): void {
  const R = (a: number, b: number) => a + (b - a) * rng();
  const prof = [
    [0, 0],
    [0.2, 0],
    [0.24, 0.05],
    [0.27, 0.38],
    [0.31, 0.42],
    [0.31, 0.48],
    [0.27, 0.48],
  ].map(([a, b]) => new THREE.Vector2(a * scale, b * scale));
  put(new THREE.LatheGeometry(prof, 12).translate(x, 0, z), "pot");
  for (let i = 0; i < 5; i++) {
    put(
      makeFoliageBlob(R(0.12, 0.19) * scale, 1, col("#2f7a33"), col("#7cbc4c"), R(0, 60)).translate(
        x + R(-0.15, 0.15) * scale,
        (0.54 + R(0, 0.26)) * scale,
        z + R(-0.15, 0.15) * scale,
      ),
      "leaf",
    );
  }
  if (withFlowers) {
    for (let i = 0; i < 8; i++) {
      put(
        makeFoliageBlob(R(0.04, 0.07), 1, col("#d63f6e"), col("#ff9ec0"), R(0, 60)).translate(
          x + R(-0.24, 0.24) * scale,
          (0.68 + R(0, 0.28)) * scale,
          z + R(-0.24, 0.24) * scale,
        ),
        "leaf",
      );
    }
  }
}

function addWoodenBarrel(
  put: (g: THREE.BufferGeometry, k: MatKey) => void,
  x: number,
  y: number,
  z: number,
): void {
  const prof: THREE.Vector2[] = [];
  for (let i = 0; i <= 8; i++) {
    const t = i / 8;
    prof.push(new THREE.Vector2(0.32 + Math.sin(t * Math.PI) * 0.065, t * 0.88));
  }
  put(new THREE.LatheGeometry(prof, 14).translate(x, y, z), "barrel");
  put(new THREE.CylinderGeometry(0.32, 0.32, 0.02, 14).translate(x, y + 0.88, z), "barrel");
  for (const yy of [0.18, 0.7]) {
    put(
      new THREE.TorusGeometry(0.375, 0.02, 4, 18).rotateX(Math.PI / 2).translate(x, y + yy, z),
      "iron",
    );
  }
}

function addGableRoofAndWalls(
  put: (g: THREE.BufferGeometry, k: MatKey) => void,
  W: number,
  D: number,
  Hh: number,
  Rf: number,
  wallMat: "stone" | "wood",
  roofMat: "roof" | "woodRoof",
): void {
  // Foundation plinth (-1.1m..0.55m) always in dressed stone so sloped hillsides never leave gaps
  if (wallMat === "wood") {
    put(box(W + 0.14, 1.55, D + 0.14).translate(0, -0.22, 0), "stone");
    put(box(W, Math.max(0.5, Hh - 0.55), D).translate(0, 0.55 + (Hh - 0.55) / 2, 0), "wood");
    // Timber corner posts & eave beam
    for (const sx of [-1, 1]) {
      for (const sz of [-1, 1]) {
        put(
          box(0.22, Hh - 0.45, 0.22).translate(sx * (W / 2 - 0.06), (Hh + 0.45) / 2, sz * (D / 2 - 0.06)),
          "trim",
        );
      }
    }
  } else {
    put(box(W, Hh + 1.1, D).translate(0, (Hh - 1.1) / 2, 0), "stone");
  }

  const tri = new THREE.Shape([
    new THREE.Vector2(-D / 2, 0),
    new THREE.Vector2(D / 2, 0),
    new THREE.Vector2(0, Rf),
  ]);
  put(
    extrudeFlat(tri, W)
      .rotateY(Math.PI / 2)
      .translate(-W / 2, Hh, 0),
    wallMat === "wood" ? "wood" : "stone",
  );

  const len = Math.hypot(D / 2, Rf);
  const th = Math.atan2(Rf, D / 2);
  const t = 0.2;
  const ov = 0.46;
  const ovx = 0.36;
  const Ls = len + ov + 0.12;
  for (const s of [1, -1]) {
    const dz = D / 2 / len;
    const dy = -Rf / len;
    const nz = Rf / len;
    const ny = D / 2 / len;
    const cz = D / 4 + dz * (ov / 2 - 0.06) + (nz * t) / 2;
    const cy = Hh + Rf / 2 + dy * (ov / 2 - 0.06) + (ny * t) / 2;
    put(box(W + ovx * 2, t, Ls).rotateX(s * th).translate(0, cy, s * cz), roofMat);
  }
  put(
    new THREE.CylinderGeometry(0.15, 0.15, W + ovx * 2 + 0.05, 8)
      .rotateZ(Math.PI / 2)
      .translate(0, Hh + Rf + 0.14, 0),
    "ridge",
  );
}

/* ---------- 1. Reusable House, School & Granary Builders ---------- */

export interface BuiltBuildingResult {
  group: THREE.Group;
  chimneyWorldTop: THREE.Vector3 | null;
}

export function buildCottageAsset(
  spec: PlacedBuildingAsset,
  kit: PainterlyMaterialKit,
  sampleThreeGroundY: (tx: number, tz: number) => number | null,
): BuiltBuildingResult {
  const rng = createSeededRng(spec.seed ^ 0x9e3779b9);
  const R = (a: number, b: number) => a + (b - a) * rng();
  const W = Math.max(4.2, spec.widthM);
  const D = Math.max(3.8, spec.depthM);
  const Hh = Math.max(2.8, spec.wallHeightM);
  const Rf = Math.max(1.35, Math.min(2.4, D * 0.34));

  const G: GeomBucket = {};
  const put = (g: THREE.BufferGeometry, k: MatKey) => (G[k] ||= []).push(g);
  const addParts = (parts: Array<[THREE.BufferGeometry, MatKey]>, mtx: THREE.Matrix4) =>
    parts.forEach(([g, k]) => put(g.applyMatrix4(mtx), k));

  const roofKey: "roof" | "woodRoof" = spec.materialKind === "wood" && rng() < 0.55 ? "woodRoof" : "roof";
  addGableRoofAndWalls(put, W, D, Hh, Rf, spec.materialKind, roofKey);

  // Chimney
  const hasChimney = spec.materialKind === "stone" || rng() < 0.7;
  const chimX = (rng() < 0.5 ? -1 : 1) * W * 0.27;
  const chimZ = -D * 0.18;
  if (hasChimney) {
    put(box(0.75, 1.95, 0.75).translate(chimX, Hh + Rf * 0.58 + 0.45, chimZ), "stone");
    put(box(0.95, 0.14, 0.95).translate(chimX, Hh + Rf * 0.58 + 1.48, chimZ), "trim");
  }

  // Front doorway + 2 stone steps + shuttered windows with flower boxes
  const doorU = Math.min(W * 0.24, 1.15);
  const doorW = 1.02;
  const doorH = Math.min(2.08, Hh - 0.55);
  addParts(buildDoorParts(doorW, doorH, spec.materialKind === "stone"), faceMatrix("front", W, D, doorU, 0));
  const stepMtx = faceMatrix("front", W, D, doorU, 0);
  put(box(doorW + 0.88, 0.22, 0.68).translate(0, -0.04, 0.34).applyMatrix4(stepMtx), "trim");
  put(box(doorW + 1.32, 0.22, 0.68).translate(0, -0.24, 0.92).applyMatrix4(stepMtx), "trim");

  const winY = Math.min(Hh - 0.85, Math.max(1.42, Hh * 0.48));
  addParts(buildWindowParts(0.84, 1.02, true, rng), faceMatrix("front", W, D, -W * 0.24, winY));
  if (Hh >= 4.2) {
    addParts(buildWindowParts(0.76, 0.92, false, rng), faceMatrix("front", W, D, doorU, Hh - 1.05));
    addParts(buildWindowParts(0.76, 0.92, true, rng), faceMatrix("front", W, D, -W * 0.24, Hh - 1.05));
  }
  addParts(buildWindowParts(0.78, 0.96, rng() < 0.5, rng), faceMatrix("left", W, D, 0, winY));
  addParts(buildWindowParts(0.78, 0.96, false, rng), faceMatrix("right", W, D, 0, winY));
  addParts(buildWindowParts(0.78, 0.96, false, rng), faceMatrix("back", W, D, -W * 0.18, winY));

  // Climbing ivy & bougainvillea accents on cottage wall
  const ivySide = rng() < 0.5 ? -1 : 1;
  const ivyCount = 24;
  for (let i = 0; i < ivyCount; i++) {
    const g = makeFoliageBlob(R(0.09, 0.17), 1, col("#2a5f2d"), col("#75ad4c"), R(0, 90));
    const ux = ivySide * W * R(0.32, 0.48);
    const uy = R(0.35, Hh * 0.92);
    g.applyMatrix4(faceMatrix("front", W, D, ux, uy)).translate(0, 0, 0.11);
    put(g, "leaf");
  }
  if (spec.materialKind === "stone" && rng() < 0.75) {
    const bx = -W / 2 - 0.35;
    const bz = D / 2 - 0.35;
    for (let i = 0; i < 16; i++) {
      put(
        makeFoliageBlob(R(0.2, 0.34), 1, col("#2a5f2d"), col("#72a948"), R(0, 90)).translate(
          bx + R(-0.45, 0.45),
          R(0.25, 1.45),
          bz + R(-0.45, 0.45),
        ),
        "leaf",
      );
    }
    for (let i = 0; i < 48; i++) {
      const a = R(0, 6.28);
      const e = R(0.2, 1.25);
      const rr = R(0.45, 0.82);
      put(
        makeFoliageBlob(R(0.05, 0.09), 1, col("#c42d62"), col("#f77aa6"), R(0, 90)).translate(
          bx + Math.cos(a) * rr * 0.85,
          0.2 + e,
          bz + Math.sin(a) * rr * 0.85,
        ),
        "leaf",
      );
    }
  }

  // Front doorstep pots & rain barrel
  addTerracottaPot(put, doorU - 0.95, D / 2 + 0.55, 0.88, true, rng);
  addTerracottaPot(put, doorU + 0.92, D / 2 + 0.52, 0.74, rng() < 0.6, rng);
  addWoodenBarrel(put, -W * 0.38, 0, D / 2 + 0.46);

  const grp = new THREE.Group();
  for (const k of Object.keys(G) as MatKey[]) {
    const m = buildMergedMesh(G[k], kit, k);
    if (m) grp.add(m);
  }

  const rotY = planarDirToThreeYaw(spec.frontDir[0], spec.frontDir[1]);
  const pos3 = worldToThree(spec.x, spec.y, spec.baseZ);
  let base = pos3.y;
  const cosR = Math.cos(rotY);
  const sinR = Math.sin(rotY);
  for (const [lx, lz] of [
    [-W / 2, -D / 2],
    [W / 2, -D / 2],
    [-W / 2, D / 2],
    [W / 2, D / 2],
    [0, 0],
  ]) {
    const tx = pos3.x + lx * cosR + lz * sinR;
    const tz = pos3.z - lx * sinR + lz * cosR;
    const gy = sampleThreeGroundY(tx, tz);
    if (gy !== null) base = Math.min(base, gy);
  }
  grp.position.set(pos3.x, base + 0.02, pos3.z);
  grp.rotation.y = rotY;
  grp.updateMatrixWorld();

  const chimneyWorldTop = hasChimney
    ? new THREE.Vector3(chimX, Hh + Rf * 0.58 + 1.65, chimZ).applyMatrix4(grp.matrixWorld)
    : null;
  return { group: grp, chimneyWorldTop };
}

export function buildSchoolhouseAsset(
  spec: PlacedBuildingAsset,
  kit: PainterlyMaterialKit,
  sampleThreeGroundY: (tx: number, tz: number) => number | null,
): BuiltBuildingResult {
  const rng = createSeededRng(spec.seed ^ 0x517cc1b7);
  const W = Math.max(8.5, spec.widthM);
  const D = Math.max(6.8, spec.depthM);
  const Hh = Math.max(3.8, spec.wallHeightM);
  const Rf = Math.max(2.1, D * 0.31);

  const G: GeomBucket = {};
  const put = (g: THREE.BufferGeometry, k: MatKey) => (G[k] ||= []).push(g);
  const addParts = (parts: Array<[THREE.BufferGeometry, MatKey]>, mtx: THREE.Matrix4) =>
    parts.forEach(([g, k]) => put(g.applyMatrix4(mtx), k));

  addGableRoofAndWalls(put, W, D, Hh, Rf, "stone", "roof");

  // Wide arched double entrance at center + stone steps
  addParts(buildDoorParts(1.65, 2.35, true), faceMatrix("front", W, D, 0, 0));
  const st = faceMatrix("front", W, D, 0, 0);
  put(box(2.7, 0.22, 0.85).translate(0, -0.04, 0.42).applyMatrix4(st), "trim");
  put(box(3.3, 0.22, 0.85).translate(0, -0.24, 1.08).applyMatrix4(st), "trim");

  // Symmetrical shuttered classroom windows
  const winY = Math.min(Hh - 1.0, 1.75);
  for (const s of [-1, 1]) {
    addParts(buildWindowParts(0.95, 1.28, true, rng), faceMatrix("front", W, D, s * W * 0.31, winY));
    addParts(buildWindowParts(0.92, 1.25, false, rng), faceMatrix("back", W, D, s * W * 0.28, winY));
    addParts(buildWindowParts(0.92, 1.25, false, rng), faceMatrix("left", W, D, s * D * 0.23, winY));
    addParts(buildWindowParts(0.92, 1.25, false, rng), faceMatrix("right", W, D, s * D * 0.23, winY));
  }

  // Timber & terracotta roof bell-cupola lantern
  const cupBaseY = Hh + Rf - 0.15;
  put(box(1.55, 0.35, 1.55).translate(0, cupBaseY + 0.15, 0), "trim");
  for (const sx of [-0.55, 0.55]) {
    for (const sz of [-0.55, 0.55]) {
      put(box(0.14, 1.15, 0.14).translate(sx, cupBaseY + 0.85, sz), "wood");
    }
  }
  put(new THREE.ConeGeometry(0.24, 0.34, 10).translate(0, cupBaseY + 0.92, 0), "iron");
  put(
    new THREE.ConeGeometry(1.25, 0.92, 4).rotateY(Math.PI / 4).translate(0, cupBaseY + 1.85, 0),
    "roof",
  );

  addTerracottaPot(put, -1.65, D / 2 + 0.65, 1.0, true, rng);
  addTerracottaPot(put, 1.65, D / 2 + 0.65, 1.0, true, rng);

  const grp = new THREE.Group();
  for (const k of Object.keys(G) as MatKey[]) {
    const m = buildMergedMesh(G[k], kit, k);
    if (m) grp.add(m);
  }

  const rotY = planarDirToThreeYaw(spec.frontDir[0], spec.frontDir[1]);
  const pos3 = worldToThree(spec.x, spec.y, spec.baseZ);
  let base = pos3.y;
  const cosR = Math.cos(rotY);
  const sinR = Math.sin(rotY);
  for (const [lx, lz] of [
    [-W / 2, -D / 2],
    [W / 2, -D / 2],
    [-W / 2, D / 2],
    [W / 2, D / 2],
  ]) {
    const gy = sampleThreeGroundY(pos3.x + lx * cosR + lz * sinR, pos3.z - lx * sinR + lz * cosR);
    if (gy !== null) base = Math.min(base, gy);
  }
  grp.position.set(pos3.x, base + 0.02, pos3.z);
  grp.rotation.y = rotY;
  grp.updateMatrixWorld();
  return { group: grp, chimneyWorldTop: null };
}

export function buildGranaryAsset(
  spec: PlacedBuildingAsset,
  kit: PainterlyMaterialKit,
  sampleThreeGroundY: (tx: number, tz: number) => number | null,
): BuiltBuildingResult {
  const rng = createSeededRng(spec.seed ^ 0x27d4eb2d);
  const R = (a: number, b: number) => a + (b - a) * rng();
  const W = Math.max(6.5, spec.widthM);
  const D = Math.max(6.5, spec.depthM);
  const Hh = Math.max(4.0, spec.wallHeightM);
  const Rf = Math.max(2.0, D * 0.3);

  const G: GeomBucket = {};
  const put = (g: THREE.BufferGeometry, k: MatKey) => (G[k] ||= []).push(g);
  const addParts = (parts: Array<[THREE.BufferGeometry, MatKey]>, mtx: THREE.Matrix4) =>
    parts.forEach(([g, k]) => put(g.applyMatrix4(mtx), k));

  // Raised ventilated stone plinth + corner stone buttresses
  put(box(W + 0.6, 1.35, D + 0.6).translate(0, -0.15, 0), "trim");
  addGableRoofAndWalls(put, W, D, Hh, Rf, "stone", "roof");
  for (const sx of [-1, 1]) {
    for (const sz of [-1, 1]) {
      put(
        box(0.55, Hh * 0.85, 0.55).translate(sx * (W / 2 + 0.08), (Hh * 0.85) / 2, sz * (D / 2 + 0.08)),
        "stone",
      );
    }
  }

  // Heavy double cargo doors + timber loading porch platform + porch awning
  addParts(buildDoorParts(1.85, 2.35, false), faceMatrix("front", W, D, 0, 0.45));
  put(box(W * 0.76, 0.48, 1.75).translate(0, 0.22, D / 2 + 0.86), "wood");
  put(box(2.2, 0.22, 0.65).translate(0, 0.08, D / 2 + 1.98), "trim");
  put(
    box(W * 0.82, 0.14, 1.95)
      .rotateX(0.22)
      .translate(0, 3.15, D / 2 + 0.92),
    "woodRoof",
  );
  for (const sx of [-W * 0.35, W * 0.35]) {
    put(box(0.16, 2.55, 0.16).translate(sx, 1.72, D / 2 + 1.58), "wood");
  }

  // High ventilation shutter louvers
  for (const face of ["left", "right", "back"] as WallFace[]) {
    put(box(1.1, 0.65, 0.1).applyMatrix4(faceMatrix(face, W, D, 0, Hh - 0.95)), "shutter");
  }

  // Diegetic visual storage indicator: stacked woven grain sacks & wooden barrels on the loading porch!
  const ratio = Math.max(0, Math.min(1, spec.storageRatio ?? 0.25));
  const totalSacks = Math.round(ratio * 14);
  const totalBarrels = ratio > 0.04 ? 1 + Math.round(ratio * 4) : 0;

  for (let bi = 0; bi < totalBarrels; bi++) {
    const side = bi % 2 === 0 ? -1 : 1;
    const bx = side * (1.55 + Math.floor(bi / 2) * 0.78);
    const bz = D / 2 + 0.78 + (bi % 3) * 0.28;
    addWoodenBarrel(put, bx, 0.46, bz);
  }
  for (let si = 0; si < totalSacks; si++) {
    const layer = Math.floor(si / 5);
    const slot = si % 5;
    const sx = -1.25 + slot * 0.62 + R(-0.06, 0.06);
    const sz = D / 2 + 0.68 + (slot % 2) * 0.42;
    const sy = 0.66 + layer * 0.36;
    const sack = new THREE.SphereGeometry(0.32, 10, 8);
    sack.scale(1.15, 0.66, 0.88);
    sack.rotateY(R(-0.35, 0.35));
    sack.translate(sx, sy, sz);
    put(sack, "sack");
  }

  const grp = new THREE.Group();
  for (const k of Object.keys(G) as MatKey[]) {
    const m = buildMergedMesh(G[k], kit, k);
    if (m) grp.add(m);
  }

  const rotY = planarDirToThreeYaw(spec.frontDir[0], spec.frontDir[1]);
  const pos3 = worldToThree(spec.x, spec.y, spec.baseZ);
  let base = pos3.y;
  const cosR = Math.cos(rotY);
  const sinR = Math.sin(rotY);
  for (const [lx, lz] of [
    [-W / 2, -D / 2],
    [W / 2, -D / 2],
    [-W / 2, D / 2],
    [W / 2, D / 2],
  ]) {
    const gy = sampleThreeGroundY(pos3.x + lx * cosR + lz * sinR, pos3.z - lx * sinR + lz * cosR);
    if (gy !== null) base = Math.min(base, gy);
  }
  grp.position.set(pos3.x, base + 0.02, pos3.z);
  grp.rotation.y = rotY;
  grp.updateMatrixWorld();
  return { group: grp, chimneyWorldTop: null };
}

/* ---------- 2. Trees (Broadleaf, Cypress, Riparian Palm) & Painted Rocks ---------- */

export function appendTreeGeometries(
  treeSpec: PlacedTreeAsset,
  leafList: THREE.BufferGeometry[],
  barkList: THREE.BufferGeometry[],
  groundY: number,
  highDetail: boolean,
): void {
  const rng = createSeededRng(treeSpec.seed ^ 0x1b873593);
  const R = (a: number, b: number) => a + (b - a) * rng();
  const p3 = worldToThree(treeSpec.x, treeSpec.y, groundY);
  const x = p3.x;
  const z = p3.z;
  const y = groundY - 0.1;
  const s = treeSpec.scale;

  if (treeSpec.style === "cypress") {
    const prof: THREE.Vector2[] = [];
    for (let i = 0; i <= 16; i++) {
      const t = i / 16;
      prof.push(
        new THREE.Vector2(
          Math.max(
            0.001,
            0.8 * s * Math.sin(Math.PI * Math.min(1, t * 1.08 + 0.05)) ** 0.7 * (1 - 0.6 * t),
          ),
          t * 7.0 * s,
        ),
      );
    }
    let g: THREE.BufferGeometry = new THREE.LatheGeometry(prof, 13);
    g.deleteAttribute("normal");
    g.deleteAttribute("uv");
    g = BGU.mergeVertices(g);
    const pos = g.attributes.position;
    const v = new THREE.Vector3();
    for (let i = 0; i < pos.count; i++) {
      v.fromBufferAttribute(pos, i);
      const k = 1 + (n3(v.x * 3, v.y * 1.5, v.z * 3) - 0.5) * 0.55;
      pos.setXYZ(i, v.x * k + x, v.y + y + 0.4 * s, v.z * k + z);
    }
    g.computeVertexNormals();
    paintVertexGradient(g, col("#1f4f2a"), col("#539441"), R(0, 80));
    leafList.push(g);
    barkList.push(
      new THREE.CylinderGeometry(0.1 * s, 0.16 * s, 1.0 * s, 6).translate(x, y + 0.5 * s, z),
    );
    return;
  }

  if (treeSpec.style === "palm") {
    const leanX = R(-0.5, 0.5) * s;
    const leanZ = R(-0.5, 0.5) * s;
    const segs = 5;
    const totalH = 5.4 * s;
    for (let i = 0; i < segs; i++) {
      const t0 = i / segs;
      const t1 = (i + 1) / segs;
      const tm = 0.5 * (t0 + t1);
      const segH = totalH / segs;
      const cx = x + leanX * tm * tm;
      const cz = z + leanZ * tm * tm;
      const rBot = (0.24 - 0.1 * t0) * s;
      const rTop = (0.24 - 0.1 * t1) * s;
      barkList.push(
        new THREE.CylinderGeometry(rTop, rBot, segH * 1.08, 7).translate(
          cx,
          y + (i + 0.5) * segH,
          cz,
        ),
      );
    }
    const topX = x + leanX;
    const topY = y + totalH;
    const topZ = z + leanZ;
    const cDark = col("#28642d");
    const cLight = col("#8bc252");
    for (let f = 0; f < 7; f++) {
      const ang = (f / 7) * Math.PI * 2 + R(-0.2, 0.2);
      for (let step = 1; step <= 3; step++) {
        const dist = step * 0.72 * s;
        const drop = step * step * 0.16 * s;
        leafList.push(
          makeFoliageBlob(
            (0.62 - step * 0.09) * s,
            1,
            cDark,
            cLight,
            R(0, 99),
            0.48,
          ).translate(topX + Math.cos(ang) * dist, topY + 0.25 * s - drop, topZ + Math.sin(ang) * dist),
        );
      }
    }
    return;
  }

  // Classic style-test-02 broadleaf tree: tapered trunk + 3 fork branches + clustered leaf blobs
  barkList.push(
    new THREE.CylinderGeometry(0.16 * s, 0.3 * s, 2.8 * s, 8).translate(x, y + 1.4 * s, z),
  );
  for (let i = 0; i < 3; i++) {
    const a = R(0, 6.28);
    barkList.push(
      new THREE.CylinderGeometry(0.06 * s, 0.11 * s, 1.4 * s, 6)
        .translate(0, 0.7 * s, 0)
        .rotateZ(R(0.5, 0.9))
        .rotateY(a)
        .translate(x, y + R(2.0, 2.6) * s, z),
    );
  }
  const detail = highDetail ? 2 : 1;
  const blobs = highDetail ? 26 : 10;
  const dA = col("#2b5a2a");
  const lB = col("#8dbb55");
  for (let i = 0; i < blobs; i++) {
    const a = R(0, 6.28);
    const r = Math.sqrt(rng()) * 1.5 * s;
    const yy = y + (3.5 + R(-1.0, 1.4)) * s;
    leafList.push(
      makeFoliageBlob(
        R(0.52, 0.86) * s * (blobs > 12 ? 0.9 : 1.25),
        detail,
        dA,
        lB,
        R(0, 99),
        0.85,
      ).translate(x + Math.cos(a) * r, yy, z + Math.sin(a) * r),
    );
  }
}

export function appendRockGeometry(
  rockList: THREE.BufferGeometry[],
  wx: number,
  wy: number,
  groundY: number,
  radius: number,
  seed: number,
): void {
  const rng = createSeededRng(seed);
  const o = rng() * 50;
  const p3 = worldToThree(wx, wy, groundY);
  const g = new THREE.IcosahedronGeometry(radius, 1);
  const pos = g.attributes.position;
  const v = new THREE.Vector3();
  for (let i = 0; i < pos.count; i++) {
    v.fromBufferAttribute(pos, i);
    const k = 1 + (n3((v.x * 2) / radius + o, (v.y * 2) / radius, (v.z * 2) / radius) - 0.5) * 0.55;
    pos.setXYZ(i, v.x * k + p3.x, v.y * k * 0.62 + groundY + radius * 0.15, v.z * k + p3.z);
  }
  g.computeVertexNormals();
  paintVertexGradient(g, col("#bdb6a6"), col("#f1ece0"), o, 0.35);
  rockList.push(g);
}

/* ---------- 3. Cultivated Fields (Paddy Rice Terraces & Upland Cassava Rows) ---------- */

function pointInPolygon2D(px: number, py: number, ring: Array<[number, number]>): boolean {
  let inside = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const [xi, yi] = ring[i];
    const [xj, yj] = ring[j];
    const intersect = yi > py !== yj > py && px < ((xj - xi) * (py - yi)) / (yj - yi) + xi;
    if (intersect) inside = !inside;
  }
  return inside;
}

export function buildCropFieldAsset(
  field: PlacedFieldAsset,
  kit: PainterlyMaterialKit,
  sampleWorldZ: (wx: number, wy: number) => number,
): THREE.Group {
  const rng = createSeededRng(field.seed ^ 0x85ebca6b);
  const R = (a: number, b: number) => a + (b - a) * rng();
  const grp = new THREE.Group();

  const bundGeoms: THREE.BufferGeometry[] = [];
  const cropGeoms: THREE.BufferGeometry[] = [];

  // Low earthen/stone field perimeter bunds along the polygon edges
  const ring = field.ccwRing;
  for (let i = 0; i < ring.length; i++) {
    const [x0, y0] = ring[i];
    const [x1, y1] = ring[(i + 1) % ring.length];
    const segLen = Math.hypot(x1 - x0, y1 - y0);
    if (segLen < 0.2) continue;
    const mx = 0.5 * (x0 + x1);
    const my = 0.5 * (y0 + y1);
    const mz = sampleWorldZ(mx, my);
    const p3 = worldToThree(mx, my, mz);
    const yaw = Math.atan2(-(y1 - y0), x1 - x0);
    const bund = box(segLen + 0.35, 0.32, 0.52);
    bund.rotateY(-yaw);
    bund.translate(p3.x, p3.y + 0.12, p3.z);
    paintVertexGradient(bund, col("#8b7350"), col("#b9a27b"), i * 7.1, 0.2);
    bundGeoms.push(bund);
  }

  // Wetland paddy water sheet inside rice paddies
  if (field.isWetlandPaddy && ring.length >= 3) {
    const waterZ = sampleWorldZ(field.cx, field.cy) + 0.09;
    const shape = new THREE.Shape();
    shape.moveTo(ring[0][0], ring[0][1]);
    for (let i = 1; i < ring.length; i++) shape.lineTo(ring[i][0], ring[i][1]);
    shape.closePath();
    const sGeom = new THREE.ShapeGeometry(shape);
    // Map (wx, wy) -> Three (wx, waterZ, -wy)
    const pos = sGeom.attributes.position;
    const uvs = new Float32Array(pos.count * 2);
    const spanX = Math.max(1, field.maxX - field.minX);
    for (let i = 0; i < pos.count; i++) {
      const wx = pos.getX(i);
      const wy = pos.getY(i);
      pos.setXYZ(i, wx, waterZ, -wy);
      uvs[i * 2] = Math.min(0.92, Math.max(0.08, (wx - field.minX) / spanX));
      uvs[i * 2 + 1] = (wy - field.minY) / Math.max(1, field.maxY - field.minY);
    }
    sGeom.setAttribute("uv", new THREE.BufferAttribute(uvs, 2));
    sGeom.computeVertexNormals();
    const paddyWater = new THREE.Mesh(sGeom, kit.materials.paddyWater);
    paddyWater.renderOrder = 1;
    grp.add(paddyWater);
  }

  // Crop canopy colors driven live by growthProgress, health & ripeness
  const prog = Math.max(0, Math.min(1, field.growthProgress));
  const health = Math.max(0, Math.min(1, field.health));
  const isRipe = field.ripeYieldKg > 1e-3 || prog >= 0.96;

  const baseDark = isRipe ? col("#8c7322") : col("#2f6e2b");
  const baseLight = isRipe
    ? col("#ebc84b")
    : field.isWetlandPaddy
      ? col("#8fd14f")
      : col("#73b848");
  if (health < 0.98) {
    const stress = (1 - health) * 0.7;
    baseDark.lerp(col("#7a5c2e"), stress);
    baseLight.lerp(col("#c29b52"), stress);
  }

  if (field.isWetlandPaddy) {
    // Paddy rice: dense tidy rows of thin, upright, gently arching grass-like stalks (not blobs!)
    if (prog > 0.02) {
      const stalkH = 0.24 + prog * 1.02;
      const tipDroop = isRipe ? 0.16 : 0.05 + prog * 0.06;
      const tuftGeom = buildRiceTuftGeometry(tipDroop);

      const placements: Array<[number, number, number, number, number, number]> = [];
      const rowStep = 0.95;
      const colStep = 0.95;
      for (let wx = field.minX + 0.7; wx <= field.maxX - 0.7; wx += rowStep) {
        for (let wy = field.minY + 0.7; wy <= field.maxY - 0.7; wy += colStep) {
          if (!pointInPolygon2D(wx, wy, ring)) continue;
          // Two slightly offset micro-tufts per rice hill for lush thin-stalk silhouette
          for (let sub = 0; sub < 2; sub++) {
            const jx = wx + R(-0.18, 0.18);
            const jy = wy + R(-0.18, 0.18);
            const gz = sampleWorldZ(jx, jy);
            const hScale = stalkH * R(0.84, 1.16);
            const wScale = R(0.85, 1.18);
            const yaw = R(0, Math.PI * 2);
            placements.push([jx, jy, gz, hScale, wScale, yaw]);
          }
        }
      }

      if (placements.length > 0) {
        const im = new THREE.InstancedMesh(tuftGeom, kit.materials.riceStalk, placements.length);
        const m4 = new THREE.Matrix4();
        const q = new THREE.Quaternion();
        const e = new THREE.Euler();
        const instCol = new THREE.Color();
        const lushA = isRipe ? col("#d4ad3c") : col("#4c9836");
        const lushB = isRipe ? col("#f2d464") : col("#8fd14f");
        if (health < 0.98) {
          const stress = (1 - health) * 0.72;
          lushA.lerp(col("#94763a"), stress);
          lushB.lerp(col("#cbb05c"), stress);
        }

        placements.forEach(([jx, jy, gz, hScale, wScale, yaw], idx) => {
          const p3 = worldToThree(jx, jy, gz + 0.04);
          e.set(R(-0.06, 0.06), yaw, R(-0.06, 0.06));
          q.setFromEuler(e);
          m4.compose(p3, q, new THREE.Vector3(wScale, hScale, wScale));
          im.setMatrixAt(idx, m4);
          instCol.copy(lushA).lerp(lushB, rng());
          im.setColorAt(idx, instCol);
        });
        im.instanceMatrix.needsUpdate = true;
        if (im.instanceColor) im.instanceColor.needsUpdate = true;
        im.castShadow = true;
        im.receiveShadow = true;
        im.frustumCulled = false;
        grp.add(im);
      } else {
        tuftGeom.dispose();
      }
    }
  } else {
    // Upland cultivated crops (e.g. cassava): tilled earth mounds + bushy leafy canopies
    const rowStep = 2.25;
    const plantH = 0.16 + prog * 1.45;
    const plantR = 0.16 + prog * 0.48;

    for (let wx = field.minX + 1.1; wx <= field.maxX - 1.1; wx += rowStep) {
      for (let wy = field.minY + 1.1; wy <= field.maxY - 1.1; wy += rowStep) {
        if (!pointInPolygon2D(wx, wy, ring)) continue;
        const jx = wx + R(-0.28, 0.28);
        const jy = wy + R(-0.28, 0.28);
        const gz = sampleWorldZ(jx, jy);
        const p3 = worldToThree(jx, jy, gz);

        // Warm tilled earth mound for upland cassava
        const mound = makeFoliageBlob(0.42, 0, col("#7d623f"), col("#a98c63"), R(0, 40), 0.35);
        mound.translate(p3.x, p3.y + 0.05, p3.z);
        bundGeoms.push(mound);

        if (prog > 0.02) {
          const crown = makeFoliageBlob(
            plantR * R(0.86, 1.15),
            1,
            baseDark,
            baseLight,
            R(0, 99),
            plantH / Math.max(0.2, plantR * 1.5),
          );
          crown.translate(p3.x, p3.y + plantH * 0.52, p3.z);
          cropGeoms.push(crown);
        }
      }
    }
  }

  const bundMesh = buildMergedMesh(bundGeoms, kit, "rock", false);
  if (bundMesh) grp.add(bundMesh);
  const cropMesh = buildMergedMesh(cropGeoms, kit, "cropStalk", true);
  if (cropMesh) grp.add(cropMesh);
  return grp;
}

/**
 * Build a 5-stalk upright rice micro-tuft geometry (unit height 1.0, thin tapered blades fanning
 * slightly outward with a subtle natural tip droop).
 */
function buildRiceTuftGeometry(tipDroop: number): THREE.BufferGeometry {
  const positions: number[] = [];
  const normals: number[] = [];
  const colors: number[] = [];
  const indices: number[] = [];

  const stalkCount = 5;
  const baseWidth = 0.036;
  const midWidth = 0.026;
  const upperWidth = 0.014;

  for (let s = 0; s < stalkCount; s++) {
    const ang = (s / stalkCount) * Math.PI * 2 + (s % 2 === 0 ? 0.12 : -0.1);
    const cosA = Math.cos(ang);
    const sinA = Math.sin(ang);
    // Perpendicular vector for blade width
    const px = -sinA;
    const pz = cosA;

    const baseOff = 0.045 + (s % 2) * 0.025;
    const hMul = 0.86 + ((s * 37) % 10) * 0.028;
    const lean = 0.14 + (s % 3) * 0.055;

    const r0 = baseOff;
    const r1 = baseOff + lean * 0.36;
    const r2 = baseOff + lean * 0.82;
    const r3 = baseOff + lean + tipDroop;

    const y0 = 0.0;
    const y1 = 0.36 * hMul;
    const y2 = 0.72 * hMul;
    const y3 = (1.0 - tipDroop * 0.35) * hMul;

    const vBase = positions.length / 3;
    const pushV = (x: number, y: number, z: number, shade: number) => {
      positions.push(x, y, z);
      normals.push(cosA * 0.3, 0.95, sinA * 0.3);
      colors.push(shade, shade, shade);
    };

    // Base pair (0, 1)
    pushV(cosA * r0 - px * baseWidth, y0, sinA * r0 - pz * baseWidth, 0.56);
    pushV(cosA * r0 + px * baseWidth, y0, sinA * r0 + pz * baseWidth, 0.56);
    // Mid pair (2, 3)
    pushV(cosA * r1 - px * midWidth, y1, sinA * r1 - pz * midWidth, 0.76);
    pushV(cosA * r1 + px * midWidth, y1, sinA * r1 + pz * midWidth, 0.76);
    // Upper pair (4, 5)
    pushV(cosA * r2 - px * upperWidth, y2, sinA * r2 - pz * upperWidth, 0.92);
    pushV(cosA * r2 + px * upperWidth, y2, sinA * r2 + pz * upperWidth, 0.92);
    // Pointed tip (6)
    pushV(cosA * r3, y3, sinA * r3, 1.04);

    indices.push(
      vBase + 0, vBase + 1, vBase + 2,
      vBase + 1, vBase + 3, vBase + 2,
      vBase + 2, vBase + 3, vBase + 4,
      vBase + 3, vBase + 5, vBase + 4,
      vBase + 4, vBase + 5, vBase + 6,
    );
  }

  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
  g.setAttribute("normal", new THREE.Float32BufferAttribute(normals, 3));
  g.setAttribute("color", new THREE.Float32BufferAttribute(colors, 3));
  g.setIndex(indices);
  return g;
}

/* ---------- 4. People (Style-Test-02 Villagers Scaled by Age) ---------- */

export interface AnimatedVillagerHandle {
  instanceId: string;
  group: THREE.Group;
  torso: THREE.Mesh;
  headGroup: THREE.Group;
  leftLeg: THREE.Mesh;
  rightLeg: THREE.Mesh;
  leftArm: THREE.Mesh;
  rightArm: THREE.Mesh;
  hasBasket: boolean;
  heightScale: number;
  phase: number;
}

const SHIRT_PALETTE = [
  "#efe6d0",
  "#c65a40",
  "#6f9a5a",
  "#4f7fa5",
  "#d99b43",
  "#b85a6a",
  "#528c83",
  "#d8c6a5",
];
const PANTS_PALETTE = ["#56708f", "#4e3b2e", "#6d5440", "#5b4636", "#3f4f5e", "#695545"];
const SKIN_PALETTE = ["#d9a77e", "#c99268", "#e2b48a", "#b87f56", "#efc59c"];
const HAIR_PALETTE = ["#2b211c", "#3b2a20", "#4f3422", "#231c18"];
const HAT_PALETTE = ["#e3c27a", "#d9b56c", "#cfa85c"];

export function buildPersonAsset(
  spec: PlacedPersonAsset,
  kit: PainterlyMaterialKit,
): AnimatedVillagerHandle {
  const rng = createSeededRng(spec.seed ^ 0x45d9f3b);
  const pick = <T,>(arr: T[]): T => arr[(rng() * arr.length) | 0];
  const g = new THREE.Group();
  const mt = kit.getColorToonMaterial;

  const shirt = pick(SHIRT_PALETTE);
  const pants = pick(PANTS_PALETTE);
  const skin = pick(SKIN_PALETTE);
  const hairCol = pick(HAIR_PALETTE);
  const wearsDress = rng() < 0.45;
  const wearsHat = spec.ageYears >= 14 && rng() < 0.48;
  const carriesBasket = spec.ageYears >= 15 && rng() < 0.3;

  const parts: THREE.Mesh[] = [];
  const legGeo = new THREE.CylinderGeometry(0.075, 0.06, 0.82, 7).translate(0, -0.41, 0);
  const L = new THREE.Mesh(legGeo, mt(pants));
  const Rl = new THREE.Mesh(legGeo, mt(pants));
  L.position.set(-0.1, 0.86, 0);
  Rl.position.set(0.1, 0.86, 0);

  const bodyGeo = wearsDress
    ? new THREE.CylinderGeometry(0.16, 0.38, 0.95, 10).translate(0, 0.3, 0)
    : new THREE.CylinderGeometry(0.18, 0.23, 0.72, 9).translate(0, 0.36, 0);
  const body = new THREE.Mesh(bodyGeo, mt(shirt));
  body.position.y = 0.82;

  const armGeo = new THREE.CylinderGeometry(0.052, 0.045, 0.62, 6).translate(0, -0.31, 0);
  const La = new THREE.Mesh(armGeo, mt(shirt));
  const Ra = new THREE.Mesh(armGeo, mt(shirt));
  La.position.set(-0.24, 1.5, 0);
  Ra.position.set(0.24, 1.5, 0);

  const headGroup = new THREE.Group();
  headGroup.position.y = 1.7;

  const head = new THREE.Mesh(new THREE.SphereGeometry(0.135, 14, 10), mt(skin));
  const hair = new THREE.Mesh(
    new THREE.SphereGeometry(0.142, 14, 10, 0, Math.PI * 2, 0, Math.PI * 0.56),
    mt(hairCol),
  );
  hair.position.set(0, 0.01, -0.01);
  hair.rotation.x = -0.3;

  const headParts: THREE.Mesh[] = [head, hair];
  if (wearsHat) {
    const hm = mt(pick(HAT_PALETTE));
    const br = new THREE.Mesh(new THREE.CylinderGeometry(0.27, 0.27, 0.025, 16), hm);
    br.position.y = 0.1;
    const cr = new THREE.Mesh(new THREE.CylinderGeometry(0.13, 0.15, 0.13, 14), hm);
    cr.position.y = 0.16;
    headParts.push(br, cr);
  }
  for (const hp of headParts) {
    hp.castShadow = true;
    hp.receiveShadow = true;
    headGroup.add(hp);
  }
  g.add(headGroup);

  parts.push(L, Rl, body, La, Ra);
  if (carriesBasket) {
    const bk = new THREE.Mesh(new THREE.CylinderGeometry(0.16, 0.12, 0.16, 10), mt("#b98a4e"));
    bk.position.set(0, -0.62, 0.1);
    Ra.add(bk);
  }

  for (const p of parts) {
    p.castShadow = true;
    p.receiveShadow = true;
    g.add(p);
  }

  const p3 = worldToThree(spec.x, spec.y, spec.z);
  g.position.copy(p3);
  g.rotation.y = planarDirToThreeYaw(spec.faceDir[0], spec.faceDir[1]);
  g.scale.setScalar(spec.heightScale);

  return {
    instanceId: spec.instanceId,
    group: g,
    torso: body,
    headGroup,
    leftLeg: L,
    rightLeg: Rl,
    leftArm: La,
    rightArm: Ra,
    hasBasket: carriesBasket,
    heightScale: spec.heightScale,
    phase: rng() * Math.PI * 2,
  };
}

/* ---------- 5. Wooden Hand Cart Asset ---------- */

export function buildCartAsset(spec: PlacedCartAsset, kit: PainterlyMaterialKit): THREE.Group {
  const G: GeomBucket = {};
  const put = (g: THREE.BufferGeometry, k: MatKey) => (G[k] ||= []).push(g);

  // Planked bed + side rails along local Z (pull shafts extending +Z)
  put(box(1.25, 0.1, 1.85).translate(0, 0.58, -0.1), "wood");
  for (const sx of [-0.58, 0.58]) {
    put(box(0.08, 0.42, 1.85).translate(sx, 0.82, -0.1), "wood");
    // Pull shafts
    put(box(0.07, 0.07, 1.15).rotateX(0.16).translate(sx * 0.78, 0.49, 1.28), "wood");
  }
  put(box(1.25, 0.38, 0.08).translate(0, 0.8, -1.0), "wood");
  put(box(0.08, 0.44, 0.08).translate(0, 0.24, 1.38), "wood");
  put(box(1.48, 0.08, 0.08).translate(0, 0.48, -0.12), "iron");

  // Twin spoked wooden wheels with iron tires
  const wheelR = 0.48;
  for (const sx of [-0.7, 0.7]) {
    put(
      new THREE.TorusGeometry(wheelR, 0.045, 6, 20)
        .rotateY(Math.PI / 2)
        .translate(sx, wheelR, -0.12),
      "iron",
    );
    put(
      new THREE.TorusGeometry(wheelR - 0.035, 0.04, 6, 20)
        .rotateY(Math.PI / 2)
        .translate(sx, wheelR, -0.12),
      "wood",
    );
    put(
      new THREE.CylinderGeometry(0.1, 0.1, 0.14, 10)
        .rotateZ(Math.PI / 2)
        .translate(sx, wheelR, -0.12),
      "wood",
    );
    for (let sp = 0; sp < 4; sp++) {
      put(
        box(0.04, wheelR * 1.88, 0.045)
          .rotateX((sp * Math.PI) / 4)
          .translate(sx, wheelR, -0.12),
        "wood",
      );
    }
  }
  // Sack resting in the cart
  const sack = new THREE.SphereGeometry(0.34, 10, 8);
  sack.scale(1.2, 0.65, 0.95);
  sack.translate(-0.1, 0.78, -0.2);
  put(sack, "sack");

  const grp = new THREE.Group();
  for (const k of Object.keys(G) as MatKey[]) {
    const m = buildMergedMesh(G[k], kit, k);
    if (m) grp.add(m);
  }
  const p3 = worldToThree(spec.x, spec.y, spec.z);
  grp.position.copy(p3);
  grp.rotation.y = planarDirToThreeYaw(spec.faceDir[0], spec.faceDir[1]);
  return grp;
}

/* ---------- 6. Cobbled Village Path Stones (from style-test-02) ---------- */

export function buildCobbledPathMesh(
  paths: PlacedPathSpline[],
  kit: PainterlyMaterialKit,
  sampleThreeGroundY: (tx: number, tz: number) => number | null,
  seed: number,
): THREE.InstancedMesh | null {
  if (paths.length === 0) return null;
  const rng = createSeededRng(seed ^ 0x3c6ef372);
  const R = (a: number, b: number) => a + (b - a) * rng();
  const pick = <T,>(arr: T[]): T => arr[(rng() * arr.length) | 0];

  const stones: Array<[number, number, number, number, boolean]> = [];
  for (const spline of paths) {
    if (spline.points.length < 2) continue;
    const isDirt = spline.surface === "dirt";
    const curve = new THREE.CatmullRomCurve3(
      spline.points.map(([wx, wy, wz]) => worldToThree(wx, wy, wz)),
    );
    const len = curve.getLength();
    if (len < 1.0) continue;
    const halfW = spline.widthM * (isDirt ? 0.48 : 0.44);
    const stepD = isDirt ? 0.56 : 0.52;
    const stepO = isDirt ? 0.52 : 0.46;

    for (let d = 0; d < len; d += stepD) {
      const t = d / len;
      const p = curve.getPointAt(t);
      const tan = curve.getTangentAt(t);
      const nx = -tan.z;
      const nz = tan.x;
      for (let o = -halfW; o <= halfW + 0.01; o += stepO) {
        if (rng() < (isDirt ? 0.06 : 0.1)) continue;
        const tx = p.x + nx * (o + R(-0.12, 0.12)) + tan.x * R(-0.14, 0.14);
        const tz = p.z + nz * (o + R(-0.12, 0.12)) + tan.z * R(-0.14, 0.14);
        const gy = sampleThreeGroundY(tx, tz);
        if (gy === null) continue;
        stones.push([tx, gy, tz, isDirt ? R(0.28, 0.42) : R(0.17, 0.27), isDirt]);
      }
    }
  }
  if (stones.length === 0) return null;

  const geo = new THREE.CylinderGeometry(0.92, 1.0, 1.0, 7, 1);
  const im = new THREE.InstancedMesh(geo, kit.materials.cobble, stones.length);
  const cobblePal = ["#efe5cf", "#e4d6ba", "#f4ecdb", "#d8ccb2", "#e9dcc0", "#cfc3ab"].map(col);
  const dirtPal = ["#c9b187", "#bda378", "#b59a6e", "#cfb991", "#c2a97e"].map(col);
  const m4 = new THREE.Matrix4();
  const q = new THREE.Quaternion();
  const e = new THREE.Euler();

  stones.forEach(([tx, gy, tz, r, isDirt], i) => {
    e.set(R(-0.04, 0.04), R(0, 6.28), R(-0.04, 0.04));
    q.setFromEuler(e);
    m4.compose(
      new THREE.Vector3(tx, gy + (isDirt ? 0.01 : 0.015), tz),
      q,
      new THREE.Vector3(r * R(1, 1.35), isDirt ? 0.05 : 0.09, r),
    );
    im.setMatrixAt(i, m4);
    im.setColorAt(i, pick(isDirt ? dirtPal : cobblePal));
  });
  im.instanceMatrix.needsUpdate = true;
  if (im.instanceColor) im.instanceColor.needsUpdate = true;
  im.receiveShadow = true;
  return im;
}

/* ---------- 7. Natural Lowland River, Horizon Continuation, Tapered Ends, Banks & Reeds ---------- */

export interface AuthoredBounds2D {
  minX: number;
  minY: number;
  maxX: number;
  maxY: number;
}

interface RiverRenderSample {
  wx: number;
  wy: number;
  wz: number;
  distAlong: number;
  widthMul: number;
  fade: number;
  isExtension: boolean;
}

function isNearAuthoredEdge(
  wx: number,
  wy: number,
  bounds: AuthoredBounds2D | null,
  marginM = 24.0,
): boolean {
  if (!bounds) return false;
  return (
    wx <= bounds.minX + marginM ||
    wx >= bounds.maxX - marginM ||
    wy <= bounds.minY + marginM ||
    wy >= bounds.maxY - marginM
  );
}

/**
 * Compute visual continuation points extending a river smoothly beyond an outer authored map edge
 * into the distant backdrop, gently meandering and curving out of sight behind horizon hills.
 */
function buildRiverHorizonExtension(
  endPt: [number, number, number],
  prevPt: [number, number, number],
  bendSign: number,
  maxDistM = 380,
): Array<[number, number, number, number]> {
  let dx = endPt[0] - prevPt[0];
  let dy = endPt[1] - prevPt[1];
  const len = Math.max(1e-4, Math.hypot(dx, dy));
  dx /= len;
  dy /= len;

  const out: Array<[number, number, number, number]> = [];
  let cx = endPt[0];
  let cy = endPt[1];
  const cz = endPt[2];
  const stepM = 14.0;
  const steps = Math.ceil(maxDistM / stepM);
  let curAngle = Math.atan2(dy, dx);

  for (let i = 1; i <= steps; i++) {
    const t = i / steps;
    // Gentle organic S-curve bending gradually out of sight behind the rolling horizon hills
    const curveRate = bendSign * (0.045 + 0.055 * t) + Math.sin(t * Math.PI * 2.2) * 0.035;
    curAngle += curveRate;
    cx += Math.cos(curAngle) * stepM;
    cy += Math.sin(curAngle) * stepM;
    // Slight gentle drop so the distant river stays seated in its valley pass
    const wz = cz - t * 1.4;
    out.push([cx, cy, wz, t]);
  }
  return out;
}

export function buildRiverWaterAndBanks(
  rivers: PlacedRiverAsset[],
  kit: PainterlyMaterialKit,
  sampleWorldZ: (wx: number, wy: number) => number | null,
  seed: number,
  authoredBounds: AuthoredBounds2D | null = null,
  showRiparianReeds = true,
): THREE.Group {
  const grp = new THREE.Group();
  const rng = createSeededRng(seed ^ 0xa5a5a5a5);
  const R = (a: number, b: number) => a + (b - a) * rng();
  const bankRocks: THREE.BufferGeometry[] = [];
  const reedPlacements: Array<[number, number, number, number, number, number]> = [];

  for (const riv of rivers) {
    if (riv.points.length < 2) continue;
    const baseHalfW = riv.widthM * 0.54;
    const pts = riv.points;

    const startAtEdge = isNearAuthoredEdge(pts[0][0], pts[0][1], authoredBounds);
    const endAtEdge = isNearAuthoredEdge(
      pts[pts.length - 1][0],
      pts[pts.length - 1][1],
      authoredBounds,
    );

    // Assemble unified river samples: optional start horizon extension + authored reach + optional end extension
    const samples: RiverRenderSample[] = [];
    if (startAtEdge) {
      const extStart = buildRiverHorizonExtension(pts[0], pts[1], -1);
      // Prepend in reverse order so polyline flows continuously from far backdrop -> start edge
      for (let i = extStart.length - 1; i >= 0; i--) {
        const [ex, ey, ez, t] = extStart[i];
        samples.push({
          wx: ex,
          wy: ey,
          wz: ez,
          distAlong: 0,
          widthMul: 1.0 - 0.42 * t,
          fade: 1.0 - sstep(0.32, 0.96, t),
          isExtension: true,
        });
      }
    }

    // Measure total authored length so interior ends can taper smoothly without flat caps
    let authoredLen = 0;
    const authCum: number[] = [0];
    for (let i = 1; i < pts.length; i++) {
      authoredLen += Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]);
      authCum.push(authoredLen);
    }
    const taperLen = Math.min(authoredLen * 0.35, Math.max(8.0, riv.widthM * 1.4));

    for (let i = 0; i < pts.length; i++) {
      const [wx, wy, wz] = pts[i];
      const d = authCum[i];
      // Organic width variation along pools and bends
      let widthMul =
        1.0 + 0.16 * Math.sin(d * 0.042 + 0.6) + 0.08 * Math.cos(d * 0.085 + 1.4);
      let fade = 1.0;

      // If an endpoint sits strictly inside the authored area, taper width & fade gently into bank
      if (!startAtEdge && d < taperLen) {
        const k = sstep(0, taperLen, d);
        widthMul *= 0.08 + 0.92 * Math.sqrt(k);
        fade *= sstep(0.0, 0.35, k);
      }
      if (!endAtEdge && authoredLen - d < taperLen) {
        const k = sstep(0, taperLen, authoredLen - d);
        widthMul *= 0.08 + 0.92 * Math.sqrt(k);
        fade *= sstep(0.0, 0.35, k);
      }

      samples.push({
        wx,
        wy,
        wz,
        distAlong: 0,
        widthMul,
        fade,
        isExtension: false,
      });
    }

    if (endAtEdge) {
      const extEnd = buildRiverHorizonExtension(pts[pts.length - 1], pts[pts.length - 2], 1);
      for (let i = 0; i < extEnd.length; i++) {
        const [ex, ey, ez, t] = extEnd[i];
        samples.push({
          wx: ex,
          wy: ey,
          wz: ez,
          distAlong: 0,
          widthMul: 1.0 - 0.42 * t,
          fade: 1.0 - sstep(0.32, 0.96, t),
          isExtension: true,
        });
      }
    }

    // Recompute continuous arc-length along unified river for smooth downstream flow UVs
    let runningDist = 0;
    for (let i = 0; i < samples.length; i++) {
      if (i > 0) {
        runningDist += Math.hypot(
          samples[i].wx - samples[i - 1].wx,
          samples[i].wy - samples[i - 1].wy,
        );
      }
      samples[i].distAlong = runningDist;
    }

    const positions: number[] = [];
    const uvs: number[] = [];
    const fades: number[] = [];
    const indices: number[] = [];

    for (let i = 0; i < samples.length; i++) {
      const cur = samples[i];
      let txDir = 0;
      let tyDir = 1;
      if (i > 0 && i < samples.length - 1) {
        txDir = samples[i + 1].wx - samples[i - 1].wx;
        tyDir = samples[i + 1].wy - samples[i - 1].wy;
      } else if (i < samples.length - 1) {
        txDir = samples[i + 1].wx - cur.wx;
        tyDir = samples[i + 1].wy - cur.wy;
      } else {
        txDir = cur.wx - samples[i - 1].wx;
        tyDir = cur.wy - samples[i - 1].wy;
      }
      const len = Math.max(1e-4, Math.hypot(txDir, tyDir));
      const nx = -tyDir / len;
      const ny = txDir / len;
      const halfW = baseHalfW * cur.widthMul;

      const left3 = worldToThree(cur.wx - nx * halfW, cur.wy - ny * halfW, cur.wz);
      const right3 = worldToThree(cur.wx + nx * halfW, cur.wy + ny * halfW, cur.wz);
      positions.push(left3.x, left3.y, left3.z, right3.x, right3.y, right3.z);
      uvs.push(0, cur.distAlong / 16.0, 1, cur.distAlong / 16.0);
      fades.push(cur.fade, cur.fade);

      if (i < samples.length - 1) {
        const base = i * 2;
        indices.push(base, base + 2, base + 3, base, base + 3, base + 1);
      }

      // Bank pebbles, boulders & swaying riparian reeds along authored riverbanks
      if (!cur.isExtension) {
        for (const side of [-1, 1]) {
          // Pebbles & mossy river boulders along the waterline
          if (i % 2 === 0 && rng() < 0.65) {
            const bOff = halfW + R(0.15, 2.2);
            const bx = cur.wx + nx * side * bOff + R(-0.9, 0.9);
            const by = cur.wy + ny * side * bOff + R(-0.9, 0.9);
            const bz = sampleWorldZ(bx, by);
            if (bz !== null) {
              appendRockGeometry(
                bankRocks,
                bx,
                by,
                bz,
                R(0.22, 0.68),
                (seed + i * 37 + side * 11) | 0,
              );
            }
          }

          // Reeds & tall riparian grasses clustering naturally along both banks
          if (showRiparianReeds && rng() < 0.78) {
            const clumps = 2 + ((rng() * 3) | 0);
            for (let c = 0; c < clumps; c++) {
              const rOff = halfW + R(-0.25, 2.4);
              const rx = cur.wx + nx * side * rOff + R(-1.6, 1.6);
              const ry = cur.wy + ny * side * rOff + R(-1.6, 1.6);
              const rz = sampleWorldZ(rx, ry);
              if (rz === null) continue;
              reedPlacements.push([rx, ry, rz, R(0.68, 1.42), R(0.9, 1.35), R(0, Math.PI * 2)]);
            }
          }
        }
      }
    }

    const wGeom = new THREE.BufferGeometry();
    wGeom.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
    wGeom.setAttribute("uv", new THREE.Float32BufferAttribute(uvs, 2));
    wGeom.setAttribute("aFade", new THREE.Float32BufferAttribute(fades, 1));
    wGeom.setIndex(indices);
    wGeom.computeVertexNormals();
    const wMesh = new THREE.Mesh(wGeom, kit.materials.water);
    wMesh.renderOrder = 1;
    grp.add(wMesh);
  }

  const rockMesh = buildMergedMesh(bankRocks, kit, "rock");
  if (rockMesh) grp.add(rockMesh);

  // Swaying riparian reeds & sedges along the river margins
  if (reedPlacements.length > 0) {
    const reedGeom = buildRiceTuftGeometry(0.11);
    const im = new THREE.InstancedMesh(reedGeom, kit.materials.riceStalk, reedPlacements.length);
    const m4 = new THREE.Matrix4();
    const q = new THREE.Quaternion();
    const e = new THREE.Euler();
    const reedPal = ["#3c6e32", "#4e7e3a", "#5e8742", "#6c8444", "#466f38", "#7d8b4a"].map(col);
    const pick = <T,>(arr: T[]): T => arr[(rng() * arr.length) | 0];

    reedPlacements.forEach(([rx, ry, rz, hScale, wScale, yaw], idx) => {
      const p3 = worldToThree(rx, ry, rz - 0.04);
      e.set(R(-0.12, 0.12), yaw, R(-0.12, 0.12));
      q.setFromEuler(e);
      m4.compose(p3, q, new THREE.Vector3(wScale, hScale, wScale));
      im.setMatrixAt(idx, m4);
      im.setColorAt(idx, pick(reedPal));
    });
    im.instanceMatrix.needsUpdate = true;
    if (im.instanceColor) im.instanceColor.needsUpdate = true;
    im.castShadow = true;
    im.receiveShadow = true;
    im.frustumCulled = false;
    grp.add(im);
  }

  return grp;
}

/* ---------- 8. Smooth Subdivided Terrain, Distant Hills, Grass Blades & Wildflowers ---------- */

export interface BuiltTerrainAndMeadow {
  group: THREE.Group;
  authoredBounds: AuthoredBounds2D | null;
  sampleThreeGroundY: (tx: number, tz: number) => number | null;
  sampleWorldGroundZ: (wx: number, wy: number) => number | null;
}

export function buildPainterlyTerrainAndMeadow(
  sceneData: WorldScene3D,
  kit: PainterlyMaterialKit,
  opts: {
    chunkSizeM: number;
    activeChunks: Set<string>;
    showMoistureOverlay: boolean;
    showAmbientFlora: boolean;
    prngSeed: number;
  },
): BuiltTerrainAndMeadow {
  const grp = new THREE.Group();
  const rng = createSeededRng(opts.prngSeed ^ 0x6a09e667);
  const R = (a: number, b: number) => a + (b - a) * rng();
  const pick = <T,>(arr: T[]): T => arr[(rng() * arr.length) | 0];

  // Pre-build dense 2D polyline points for cobbled paths & rivers for fast distance queries
  const pathPts2D: Array<[number, number, number]> = [];
  for (const sp of sceneData.placedAssets.paths) {
    if (sp.points.length < 2) continue;
    for (let i = 0; i < sp.points.length - 1; i++) {
      const [x0, y0] = sp.points[i];
      const [x1, y1] = sp.points[i + 1];
      const steps = Math.max(1, Math.ceil(Math.hypot(x1 - x0, y1 - y0) / 1.5));
      for (let s = 0; s <= steps; s++) {
        const t = s / steps;
        pathPts2D.push([x0 + (x1 - x0) * t, y0 + (y1 - y0) * t, sp.widthM * 0.5]);
      }
    }
  }

  const pathClearance = (wx: number, wy: number): number => {
    let minD = 1e9;
    for (const [px, py, hw] of pathPts2D) {
      const d = Math.hypot(wx - px, wy - py) - hw;
      if (d < minD) minD = d;
    }
    return minD;
  };

  const riverClearance = (wx: number, wy: number): number => {
    let minD = 1e9;
    for (const riv of sceneData.placedAssets.rivers) {
      const hw = riv.widthM * 0.5;
      for (const [rx, ry] of riv.points) {
        const d = Math.hypot(wx - rx, wy - ry) - hw;
        if (d < minD) minD = d;
      }
    }
    return minD;
  };

  const inBuildingOrField = (wx: number, wy: number, pad = 0): boolean => {
    for (const b of sceneData.placedAssets.buildings) {
      const rad = 0.5 * Math.hypot(b.widthM, b.depthM) + pad;
      if (Math.hypot(wx - b.x, wy - b.y) < rad) return true;
    }
    for (const f of sceneData.placedAssets.fields) {
      if (
        wx >= f.minX - pad &&
        wx <= f.maxX + pad &&
        wy >= f.minY - pad &&
        wy <= f.maxY + pad
      ) {
        return true;
      }
    }
    for (const fx of sceneData.placedAssets.fixtures) {
      const r = (fx.kind === "well" ? 1.5 : 1.3) + pad;
      if (Math.hypot(wx - fx.x, wy - fx.y) < r) return true;
    }
    return false;
  };

  // Smooth ground height with subtle painterly micro-undulation outside flat footprints/water/paths
  const sampleWorldGroundZ = (wx: number, wy: number): number | null => {
    if (!sceneData.isKnownTerrain(wx, wy)) return null;
    const base = sceneData.sampleTerrainZ(wx, wy);
    if (base === null) return null;
    const dPath = pathClearance(wx, wy);
    const dRiv = riverClearance(wx, wy);
    let flatten = sstep(0.5, 4.0, dPath) * sstep(0.0, 5.0, dRiv);
    for (const b of sceneData.placedAssets.buildings) {
      flatten *= sstep(3.5, 9.5, Math.hypot(wx - b.x, wy - b.y));
    }
    for (const f of sceneData.placedAssets.fields) {
      if (wx >= f.minX - 4 && wx <= f.maxX + 4 && wy >= f.minY - 4 && wy <= f.maxY + 4) {
        flatten *= 0.05;
      }
    }
    const micro = (fbm(wx * 0.048 + 3.1, wy * 0.048 + 7.3) - 0.5) * 0.85 * flatten;
    return base + micro;
  };

  const sampleThreeGroundY = (tx: number, tz: number): number | null =>
    sampleWorldGroundZ(tx, -tz);

  // Build fine subdivided chunk terrain meshes (64x64 quads = 4m resolution per 256m chunk)
  const G1 = col("#5f9c3a");
  const G2 = col("#93bf4c");
  const G3 = col("#c4cf62");
  const G4 = col("#3f7a32");
  const LUSH_DEEP = col("#32722b");
  const DRY_KHAKI = col("#c8be96");
  const DRY_TAN = col("#d1c7a4");
  const DRY_SAGE = col("#9ba474");
  const DIRT = col("#c9b78e");
  const WET_MUD = col("#6b593d");
  const BANK_SAND = col("#b6a27a");
  const HORIZON_MIST = col("#c9e0ec");
  const tmpCol = new THREE.Color();
  const dryGroundCol = new THREE.Color();

  // Map soil_moisture [0..1] to dryness [0..1] (0 = lush monsoon >= 0.56; 1 = dry season <= 0.14)
  const moistureDryness = (moist: number | null): number => {
    if (!opts.showMoistureOverlay || moist === null || !Number.isFinite(moist)) return 0.0;
    return sstep(0.56, 0.14, moist);
  };
  const moistureWetness = (moist: number | null): number => {
    if (!opts.showMoistureOverlay || moist === null || !Number.isFinite(moist)) return 0.0;
    return sstep(0.66, 0.94, moist);
  };

  const sortedChunks = [...opts.activeChunks].sort();
  const terrainGeoms: THREE.BufferGeometry[] = [];
  const subdiv = 64;

  let authMinX = Number.POSITIVE_INFINITY;
  let authMinY = Number.POSITIVE_INFINITY;
  let authMaxX = Number.NEGATIVE_INFINITY;
  let authMaxY = Number.NEGATIVE_INFINITY;
  let moistSum = 0;
  let moistCount = 0;
  let elevSum = 0;
  let elevCount = 0;

  for (const cKey of sortedChunks) {
    const [sx, sy] = cKey.split(":");
    const cx = Number(sx);
    const cy = Number(sy);
    const x0 = cx * opts.chunkSizeM;
    const y0 = cy * opts.chunkSizeM;
    authMinX = Math.min(authMinX, x0);
    authMinY = Math.min(authMinY, y0);
    authMaxX = Math.max(authMaxX, x0 + opts.chunkSizeM);
    authMaxY = Math.max(authMaxY, y0 + opts.chunkSizeM);
    const step = opts.chunkSizeM / subdiv;

    const cols = subdiv + 1;
    const positions = new Float32Array(cols * cols * 3);
    const colors = new Float32Array(cols * cols * 3);
    const validVert = new Uint8Array(cols * cols);

    for (let r = 0; r <= subdiv; r++) {
      for (let c = 0; c <= subdiv; c++) {
        const vIdx = r * cols + c;
        const wx = x0 + c * step;
        const wy = y0 + r * step;
        // Nudge boundary sample 1cm inward when checking chunk validity so outer edge closes cleanly
        const checkX = c === subdiv ? wx - 0.02 : wx + 0.01;
        const checkY = r === subdiv ? wy - 0.02 : wy + 0.01;
        if (!sceneData.isKnownTerrain(checkX, checkY)) continue;
        const wz = sampleWorldGroundZ(wx, wy) ?? sampleWorldGroundZ(checkX, checkY);
        if (wz === null) continue;

        validVert[vIdx] = 1;
        elevSum += wz;
        elevCount++;
        const p3 = worldToThree(wx, wy, wz);
        positions.set([p3.x, p3.y, p3.z], vIdx * 3);

        const n = fbm(wx * 0.11, wy * 0.11);
        const n2 = fbm(wx * 0.42 + 9, wy * 0.42);
        tmpCol
          .copy(G1)
          .lerp(G2, sstep(0.38, 0.7, n))
          .lerp(G3, sstep(0.62, 0.82, n2) * 0.55)
          .lerp(G4, sstep(0.42, 0.2, n) * 0.6);

        if (opts.showMoistureOverlay) {
          const moist = sceneData.sampleMoisture(checkX, checkY);
          if (moist !== null && Number.isFinite(moist)) {
            moistSum += moist;
            moistCount++;
            const dry = moistureDryness(moist);
            const wet = moistureWetness(moist);
            if (dry > 0.001) {
              dryGroundCol
                .copy(DRY_KHAKI)
                .lerp(DRY_TAN, sstep(0.35, 0.76, n))
                .lerp(DRY_SAGE, sstep(0.58, 0.22, n2) * 0.58);
              tmpCol.lerp(dryGroundCol, dry * 0.72);
            }
            if (wet > 0.001) {
              tmpCol.lerp(LUSH_DEEP, wet * 0.36);
            }
          }
        }

        const dp = pathClearance(wx, wy);
        if (dp < 2.2) tmpCol.lerp(DIRT, (1 - sstep(0.1, 2.2, dp)) * 0.82);

        const dr = riverClearance(wx, wy);
        if (dr < 3.6) {
          // Natural riverbank gradient: wet dark mud at waterline -> sandy pebbles -> grassy bank
          const sandW = (1 - sstep(0.2, 3.6, dr)) * 0.72;
          tmpCol.lerp(BANK_SAND, sandW);
          if (dr < 1.35) {
            const mudW = (1 - sstep(-1.2, 1.35, dr)) * 0.78;
            tmpCol.lerp(WET_MUD, mudW);
          }
        }

        for (const b of sceneData.placedAssets.buildings) {
          const bd = Math.hypot(wx - b.x, wy - b.y) - 0.5 * Math.max(b.widthM, b.depthM);
          if (bd < 1.8) tmpCol.lerp(DIRT, (1 - sstep(0.0, 1.8, bd)) * 0.48);
        }

        colors.set([tmpCol.r, tmpCol.g, tmpCol.b], vIdx * 3);
      }
    }

    const indices: number[] = [];
    for (let r = 0; r < subdiv; r++) {
      for (let c = 0; c < subdiv; c++) {
        const i00 = r * cols + c;
        const i10 = i00 + 1;
        const i01 = (r + 1) * cols + c;
        const i11 = i01 + 1;
        if (validVert[i00] && validVert[i10] && validVert[i01] && validVert[i11]) {
          // Winding order for Y-up where +c -> +X and +r -> -Z: (i00, i10, i11) has +Y upward normal!
          indices.push(i00, i10, i11, i00, i11, i01);
        }
      }
    }

    if (indices.length > 0) {
      const g = new THREE.BufferGeometry();
      g.setAttribute("position", new THREE.BufferAttribute(positions, 3));
      g.setAttribute("color", new THREE.BufferAttribute(colors, 3));
      g.setIndex(indices);
      g.computeVertexNormals();
      terrainGeoms.push(g);
    }
  }

  const terrainMesh = buildMergedMesh(terrainGeoms, kit, "ground", false);
  if (terrainMesh) grp.add(terrainMesh);

  const meanMoisture = moistCount > 0 ? moistSum / moistCount : null;
  const meanDryness = moistureDryness(meanMoisture);
  const meanElev = elevCount > 0 ? elevSum / elevCount : sceneData.worldBounds.min[2];

  const authoredBounds: AuthoredBounds2D | null =
    Number.isFinite(authMinX) && Number.isFinite(authMaxX)
      ? { minX: authMinX, minY: authMinY, maxX: authMaxX, maxY: authMaxY }
      : null;

  // Precompute extended horizon river corridor points so the distant skirt carves a natural valley pass
  const horizonRiverPts: Array<[number, number, number]> = [];
  if (authoredBounds) {
    for (const riv of sceneData.placedAssets.rivers) {
      if (riv.points.length < 2) continue;
      const hw = riv.widthM * 0.55;
      if (isNearAuthoredEdge(riv.points[0][0], riv.points[0][1], authoredBounds)) {
        for (const [ex, ey] of buildRiverHorizonExtension(riv.points[0], riv.points[1], -1)) {
          horizonRiverPts.push([ex, ey, hw]);
        }
      }
      const last = riv.points[riv.points.length - 1];
      const prev = riv.points[riv.points.length - 2];
      if (isNearAuthoredEdge(last[0], last[1], authoredBounds)) {
        for (const [ex, ey] of buildRiverHorizonExtension(last, prev, 1)) {
          horizonRiverPts.push([ex, ey, hw]);
        }
      }
    }
  }
  const extendedRiverClearance = (wx: number, wy: number): number => {
    let minD = riverClearance(wx, wy);
    for (const [rx, ry, hw] of horizonRiverPts) {
      const d = Math.hypot(wx - rx, wy - ry) - hw;
      if (d < minD) minD = d;
    }
    return minD;
  };

  // Seamless atmospheric horizon skirt + layered rolling hills beyond the authored area
  // (purely outside authored chunk bounds so ADR-002 interior unknown holes stay untouched)
  if (authoredBounds) {
    const skirtGeoms: THREE.BufferGeometry[] = [];
    const perimSegs = 128;
    const ringDists = [0, 12, 32, 68, 120, 190, 280, 400, 560];
    const midX = 0.5 * (authMinX + authMaxX);
    const midY = 0.5 * (authMinY + authMaxY);

    // Map perimeter fraction u in [0, 1) around the authored rectangle counter-clockwise
    const perimeterPoint = (u: number): [number, number, number, number] => {
      const t = ((u % 1) + 1) % 1;
      const side = Math.floor(t * 4);
      const f = t * 4 - side;
      if (side === 0) {
        return [authMinX + f * (authMaxX - authMinX), authMinY, 0, -1];
      }
      if (side === 1) {
        return [authMaxX, authMinY + f * (authMaxY - authMinY), 1, 0];
      }
      if (side === 2) {
        return [authMaxX - f * (authMaxX - authMinX), authMaxY, 0, 1];
      }
      return [authMinX, authMaxY - f * (authMaxY - authMinY), -1, 0];
    };

    const ringCount = ringDists.length;
    const colsPerRing = perimSegs + 1;
    const sPos = new Float32Array(ringCount * colsPerRing * 3);
    const sCol = new Float32Array(ringCount * colsPerRing * 3);

    const hA = col("#74a348").lerp(col("#b8b38a"), meanDryness * 0.72);
    const hB = col("#b8c85e").lerp(col("#cfc6a0"), meanDryness * 0.74);
    const hC = col("#4f7b3a").lerp(col("#8d946c"), meanDryness * 0.68);

    // Pre-sample edge heights and moistures around the perimeter for seamless attachment
    const edgeHeights = new Float32Array(colsPerRing);
    const edgeDryness = new Float32Array(colsPerRing);
    for (let s = 0; s < colsPerRing; s++) {
      const u = (s % perimSegs) / perimSegs;
      const [bx, by] = perimeterPoint(u);
      const inX = Math.max(authMinX + 0.05, Math.min(authMaxX - 0.05, bx));
      const inY = Math.max(authMinY + 0.05, Math.min(authMaxY - 0.05, by));
      edgeHeights[s] = sampleWorldGroundZ(inX, inY) ?? meanElev;
      edgeDryness[s] = moistureDryness(sceneData.sampleMoisture(inX, inY));
    }

    for (let ri = 0; ri < ringCount; ri++) {
      const dist = ringDists[ri];
      const outBlend = sstep(0, 95, dist);
      const farBlend = sstep(160, 520, dist);
      const mistFade = sstep(240, 540, dist);

      for (let s = 0; s < colsPerRing; s++) {
        const u = (s % perimSegs) / perimSegs;
        const [bx, by] = perimeterPoint(u);
        // Smooth radial outward direction from rectangle center so corners fan out cleanly without overlap
        const dx = bx - midX;
        const dy = by - midY;
        const dLen = Math.max(1e-4, Math.hypot(dx, dy));
        const rx = dx / dLen;
        const ry = dy / dLen;

        // Expand outward smoothly; at dist = 0 we sit flush on the authored edge
        const wx = bx + rx * dist;
        const wy = by + ry * dist;

        const baseZ = edgeHeights[s];
        const f1 = fbm(wx * 0.008 + 2.1, wy * 0.008 + 5.7);
        const f2 = fbm(wx * 0.022 + 9.3, wy * 0.022 + 1.4);
        // Keep river valleys carved below the water surface where extended rivers exit into the backdrop
        const dRiv = extendedRiverClearance(wx, wy);
        const valleyPass = sstep(4.0, 58.0, dRiv);
        const riverTrough = (1.0 - sstep(-2.0, 14.0, dRiv)) * 2.2;
        const foothillH = (f1 * 28.0 + f2 * 10.0 - 6.0) * outBlend * valleyPass;
        const ridgeH = (12.0 + f1 * 48.0) * farBlend * (0.28 + 0.72 * valleyPass);
        const wz = baseZ - (ri === 0 ? 0.12 : 0.0) - riverTrough + foothillH + ridgeH;

        const p3 = worldToThree(wx, wy, wz);
        const vIdx = ri * colsPerRing + s;
        sPos.set([p3.x, p3.y, p3.z], vIdx * 3);

        // Match ground vertex color at dist = 0, then blend into rolling hills & horizon haze
        const localDry = edgeDryness[s] * (1 - outBlend) + meanDryness * outBlend;
        const n = fbm(wx * 0.11, wy * 0.11);
        const n2 = fbm(wx * 0.025, wy * 0.025);
        tmpCol
          .copy(G1)
          .lerp(G2, sstep(0.38, 0.7, n))
          .lerp(G4, sstep(0.42, 0.2, n) * 0.5);
        if (localDry > 0.001) {
          dryGroundCol.copy(DRY_KHAKI).lerp(DRY_TAN, sstep(0.34, 0.76, n));
          tmpCol.lerp(dryGroundCol, localDry * 0.72);
        }
        const stripe = Math.sin(wx * 0.03 + wy * 0.025 + n2 * 6.0) * 0.5 + 0.5;
        dryGroundCol
          .copy(hA)
          .lerp(hB, sstep(0.42, 0.8, stripe) * 0.65)
          .lerp(hC, sstep(0.52, 0.24, n2) * 0.55);
        tmpCol.lerp(dryGroundCol, outBlend * 0.85);
        tmpCol.lerp(HORIZON_MIST, mistFade * 0.78);

        sCol.set([tmpCol.r, tmpCol.g, tmpCol.b], vIdx * 3);
      }
    }

    const sIdx: number[] = [];
    for (let ri = 0; ri < ringCount - 1; ri++) {
      for (let s = 0; s < perimSegs; s++) {
        const a = ri * colsPerRing + s;
        const b = a + 1;
        const c = (ri + 1) * colsPerRing + s;
        const d = c + 1;
        // Counter-clockwise perimeter expanding outward -> (a, c, d, a, d, b) points +Y up in Three.js
        sIdx.push(a, c, d, a, d, b);
      }
    }
    const skirtGeom = new THREE.BufferGeometry();
    skirtGeom.setAttribute("position", new THREE.BufferAttribute(sPos, 3));
    skirtGeom.setAttribute("color", new THREE.BufferAttribute(sCol, 3));
    skirtGeom.setIndex(sIdx);
    skirtGeom.computeVertexNormals();
    skirtGeoms.push(skirtGeom);

    const horizonMesh = buildMergedMesh(skirtGeoms, kit, "ground", false);
    if (horizonMesh) grp.add(horizonMesh);
  }

  // Swaying Instanced Grass Blades & Wildflower Clusters (when Illustrative Vegetation is enabled)
  if (opts.showAmbientFlora && sortedChunks.length > 0) {
    const [focX, focY] = sceneData.villageFocus;
    const bladeGeom = new THREE.BufferGeometry();
    const w = 0.065;
    bladeGeom.setAttribute(
      "position",
      new THREE.Float32BufferAttribute(
        [-w, 0, 0, w, 0, 0, -w * 0.6, 0.5, 0, w * 0.6, 0.5, 0, 0, 1, 0],
        3,
      ),
    );
    bladeGeom.setIndex([0, 1, 2, 1, 3, 2, 2, 3, 4]);
    bladeGeom.setAttribute(
      "normal",
      new THREE.Float32BufferAttribute([0, 1, 0, 0, 1, 0, 0, 1, 0, 0, 1, 0, 0, 1, 0], 3),
    );
    bladeGeom.setAttribute(
      "color",
      new THREE.Float32BufferAttribute(
        [0.55, 0.55, 0.55, 0.55, 0.55, 0.55, 0.8, 0.8, 0.8, 0.8, 0.8, 0.8, 1, 1, 1],
        3,
      ),
    );

    const N = 36000;
    const im = new THREE.InstancedMesh(bladeGeom, kit.materials.grassBlade, N);
    const grassPal = [
      "#679f3c",
      "#7fb044",
      "#98bf4e",
      "#558f37",
      "#adc757",
      "#73a640",
      "#c2cc60",
    ].map(col);
    const dryGrassPal = [
      "#ccc296",
      "#c2b88a",
      "#d5cca4",
      "#a8af7a",
      "#c7bd92",
      "#b7b484",
      "#d0c8a0",
    ].map(col);
    const m4 = new THREE.Matrix4();
    const q = new THREE.Quaternion();
    const e = new THREE.Euler();
    const bladeCol = new THREE.Color();

    let count = 0;
    let guard = 0;
    while (count < N && guard++ < N * 3) {
      const a = R(0, Math.PI * 2);
      const rad = 78 * Math.sqrt(rng());
      const wx = focX + Math.cos(a) * rad;
      const wy = focY + Math.sin(a) * rad;
      const gz = sampleWorldGroundZ(wx, wy);
      if (gz === null) continue;
      if (inBuildingOrField(wx, wy, 0.35)) continue;
      if (riverClearance(wx, wy) < 0.35) continue;
      const dp = pathClearance(wx, wy);
      if (dp < 0.15 && rng() > 0.08) continue;
      if (dp < 0.65 && rng() > 0.45) continue;

      const s = R(0.22, 0.42) * (dp < 0.65 ? 0.6 : 1.0);
      const p3 = worldToThree(wx, wy, gz - 0.02);
      e.set(R(-0.22, 0.22), R(0, 6.28), R(-0.22, 0.22));
      q.setFromEuler(e);
      const hMul = R(0.9, 1.7);
      const palIdx = (rng() * grassPal.length) | 0;

      // Drive grass color & subtle height directly from local soil_moisture (positions stay stable!)
      const moist = opts.showMoistureOverlay ? sceneData.sampleMoisture(wx, wy) : null;
      const dry = moistureDryness(moist);
      const wet = moistureWetness(moist);
      const dryHeightScale = 1.0 - 0.24 * dry;

      m4.compose(p3, q, new THREE.Vector3(s * 1.4, s * hMul * dryHeightScale, s));
      im.setMatrixAt(count, m4);

      bladeCol.copy(grassPal[palIdx]);
      if (dry > 0.001) {
        bladeCol.lerp(dryGrassPal[palIdx], dry * 0.78);
      } else if (wet > 0.001) {
        bladeCol.lerp(LUSH_DEEP, wet * 0.22);
      }
      im.setColorAt(count, bladeCol);
      count++;
    }
    im.count = count;
    im.instanceMatrix.needsUpdate = true;
    if (im.instanceColor) im.instanceColor.needsUpdate = true;
    im.receiveShadow = true;
    im.frustumCulled = false;
    grp.add(im);

    // Wildflower clusters around village meadows & path margins (shrinking/warming naturally in dry season)
    const flowerCols = ["#f06aa0", "#f5d64a", "#fbf6ea", "#b99de6", "#e8466f", "#ffb04a"].map(col);
    const dryFlowerCol = col("#dcc77a");
    const flowers: Array<[THREE.Vector3, THREE.Color, number]> = [];
    for (let cl = 0; cl < 85; cl++) {
      const a = R(0, Math.PI * 2);
      const rad = 64 * Math.sqrt(rng());
      const cx = focX + Math.cos(a) * rad;
      const cy = focY + Math.sin(a) * rad;
      const clusterCol = pick(flowerCols);
      const k = R(10, 32) | 0;
      for (let i = 0; i < k; i++) {
        const wx = cx + R(-1.6, 1.6);
        const wy = cy + R(-1.6, 1.6);
        const gz = sampleWorldGroundZ(wx, wy);
        if (gz === null) continue;
        if (pathClearance(wx, wy) < 0.35 || riverClearance(wx, wy) < 0.6 || inBuildingOrField(wx, wy, 0.45)) {
          continue;
        }
        const baseFlowerCol = rng() < 0.85 ? clusterCol : pick(flowerCols);
        const baseScale = R(0.85, 1.35);
        const yOff = R(0.14, 0.32);
        const moist = opts.showMoistureOverlay ? sceneData.sampleMoisture(wx, wy) : null;
        const dry = moistureDryness(moist);
        const fCol = baseFlowerCol.clone().lerp(dryFlowerCol, dry * 0.72);
        const fScale = baseScale * (1.0 - 0.58 * dry);
        flowers.push([worldToThree(wx, wy, gz + yOff * (1.0 - 0.3 * dry)), fCol, fScale]);
      }
    }
    if (flowers.length > 0) {
      const fg = new THREE.IcosahedronGeometry(0.06, 0);
      const fm = new THREE.InstancedMesh(fg, kit.materials.flower, flowers.length);
      flowers.forEach(([p3, c, sc], idx) => {
        m4.compose(p3, q.identity(), new THREE.Vector3(sc, sc * 0.75, sc));
        fm.setMatrixAt(idx, m4);
        fm.setColorAt(idx, c);
      });
      fm.instanceMatrix.needsUpdate = true;
      if (fm.instanceColor) fm.instanceColor.needsUpdate = true;
      fm.frustumCulled = false;
      grp.add(fm);
    }

    // Scattered meadow & hillside rocks near houses and path edges
    const meadowRocks: THREE.BufferGeometry[] = [];
    for (let ri = 0; ri < 38; ri++) {
      const a = R(0, Math.PI * 2);
      const rad = R(8, 68);
      const wx = focX + Math.cos(a) * rad;
      const wy = focY + Math.sin(a) * rad;
      const gz = sampleWorldGroundZ(wx, wy);
      if (gz === null) continue;
      if (pathClearance(wx, wy) < 0.7 || riverClearance(wx, wy) < 0.8 || inBuildingOrField(wx, wy, 1.1)) {
        continue;
      }
      appendRockGeometry(meadowRocks, wx, wy, gz, R(0.18, 0.65), (opts.prngSeed + ri * 97) | 0);
    }
    const rMesh = buildMergedMesh(meadowRocks, kit, "rock");
    if (rMesh) grp.add(rMesh);
  }

  return { group: grp, authoredBounds, sampleThreeGroundY, sampleWorldGroundZ };
}
