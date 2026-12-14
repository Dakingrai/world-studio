/**
 * Painterly Pastoral Village Asset Kit (ADR-006 / Client-side 3D Presentation).
 *
 * Harmonized toon-shaded 3D builders sharing PainterlyMaterialKit materials with
 * villageAssetKit.ts:
 *  - Livestock: Cow, Goat, Horse (with articulated head/neck & tail for calm in-place animation)
 *  - Agricultural Shelters: Barn, Stable, Animal Shed
 *  - Pasture Enclosures & Barriers: Split-rail fence + wooden gate, Dry-stone wall + wooden gate
 *  - Communal & Pasture Fixtures: Stone well, Wooden water trough, Haystack
 *  - River Crossing: Arched wooden / stone footbridge
 */

import * as THREE from "three";
import {
  type PainterlyMaterialKit,
  createSeededRng,
} from "./painterlyMaterials";
import type {
  LivestockSpeciesKind,
  PlacedBarrierAsset,
  PlacedBridgeAsset,
  PlacedBuildingAsset,
  PlacedFixtureAsset,
  PlacedLivestockAsset,
  PlacedPastureAsset,
} from "./sceneBuilder";
import { planarDirToThreeYaw, worldToThree } from "./villageAssetKit";

/* ---------- 1. Livestock (Cow, Goat, Horse) ---------- */

export interface AnimatedLivestockHandle {
  instanceId: string;
  species: LivestockSpeciesKind;
  group: THREE.Group;
  headPivot: THREE.Group;
  tailPivot: THREE.Group;
  bodyMesh: THREE.Mesh;
  baseHeadPitch: number;
  baseYaw: number;
  scale: number;
  phase: number;
}

const COW_COATS = ["#efe9dc", "#9a6642", "#6b4730", "#c49363", "#e8dfd0"];
const GOAT_COATS = ["#ebe3d2", "#a58f74", "#7b6a58", "#d6c5a9", "#5c534a"];
const HORSE_COATS = ["#8a4e2d", "#5e3622", "#b87c4b", "#c8c2b8", "#3f2e24"];

function resolveCoatHex(
  coatHint: string | null,
  species: LivestockSpeciesKind,
  rng: () => number,
): string {
  if (coatHint) {
    const c = coatHint.trim().toLowerCase();
    if (/^#[0-9a-f]{6}$/i.test(c)) return c;
    if (c.includes("white") || c.includes("cream")) return "#efe9dc";
    if (c.includes("black") || c.includes("ebony")) return "#3c3734";
    if (c.includes("grey") || c.includes("gray") || c.includes("dapple")) return "#beb9b0";
    if (c.includes("chestnut") || c.includes("sorrel")) return "#8f4b2a";
    if (c.includes("bay") || c.includes("brown")) return "#6e442b";
    if (c.includes("palomino") || c.includes("tan") || c.includes("fawn")) return "#c99a5b";
    if (c.includes("spot") || c.includes("pied") || c.includes("holstein")) return "#efe9dc";
  }
  const pal = species === "cow" ? COW_COATS : species === "goat" ? GOAT_COATS : HORSE_COATS;
  return pal[(rng() * pal.length) | 0];
}

export function buildLivestockAsset(
  spec: PlacedLivestockAsset,
  kit: PainterlyMaterialKit,
): AnimatedLivestockHandle {
  const rng = createSeededRng(spec.seed ^ 0x517cc1b7);
  const mt = kit.getColorToonMaterial;
  const g = new THREE.Group();

  const coatHex = resolveCoatHex(spec.coatColor, spec.species, rng);
  const coatMat = mt(coatHex);
  const hoofMat = mt("#3b312a");
  const hornMat = mt("#d9cfb8");

  const headPivot = new THREE.Group();
  const tailPivot = new THREE.Group();
  let bodyMesh: THREE.Mesh;
  let baseHeadPitch = 0;

  if (spec.species === "cow") {
    // Broad dairy/pasture cow silhouette facing +Z
    const bodyGeo = new THREE.BoxGeometry(0.76, 0.72, 1.52);
    bodyMesh = new THREE.Mesh(bodyGeo, coatMat);
    bodyMesh.position.set(0, 1.02, 0);
    g.add(bodyMesh);

    // Optional warm brown/charcoal pasture patches on cream cows
    if (coatHex === "#efe9dc" || spec.coatColor?.toLowerCase().includes("spot")) {
      const patchMat = mt(rng() < 0.5 ? "#5a3d2b" : "#3a3532");
      const p1 = new THREE.Mesh(new THREE.BoxGeometry(0.79, 0.42, 0.52), patchMat);
      p1.position.set(0, 1.08, -0.18);
      const p2 = new THREE.Mesh(new THREE.BoxGeometry(0.78, 0.3, 0.34), patchMat);
      p2.position.set(0, 1.15, 0.46);
      g.add(p1, p2);
    }

    // Four sturdy legs with hooves
    const legGeo = new THREE.CylinderGeometry(0.085, 0.068, 0.74, 7);
    const hoofGeo = new THREE.CylinderGeometry(0.072, 0.08, 0.1, 7);
    for (const [lx, lz] of [
      [-0.25, 0.52],
      [0.25, 0.52],
      [-0.25, -0.52],
      [0.25, -0.52],
    ]) {
      const leg = new THREE.Mesh(legGeo, coatMat);
      leg.position.set(lx, 0.42, lz);
      const hoof = new THREE.Mesh(hoofGeo, hoofMat);
      hoof.position.set(lx, 0.05, lz);
      g.add(leg, hoof);
    }

    // Articulated neck & head
    headPivot.position.set(0, 1.18, 0.72);
    baseHeadPitch = 0.22;
    const neck = new THREE.Mesh(new THREE.BoxGeometry(0.42, 0.42, 0.42), coatMat);
    neck.position.set(0, 0.02, 0.15);
    const head = new THREE.Mesh(new THREE.BoxGeometry(0.36, 0.34, 0.44), coatMat);
    head.position.set(0, -0.02, 0.42);
    const snout = new THREE.Mesh(new THREE.BoxGeometry(0.28, 0.22, 0.18), mt("#d8a69a"));
    snout.position.set(0, -0.08, 0.66);
    headPivot.add(neck, head, snout);

    // Curved horns & drooping ears
    for (const side of [-1, 1]) {
      const horn = new THREE.Mesh(new THREE.ConeGeometry(0.038, 0.24, 6), hornMat);
      horn.position.set(side * 0.2, 0.18, 0.34);
      horn.rotation.z = -side * 0.75;
      horn.rotation.x = 0.25;
      const ear = new THREE.Mesh(new THREE.BoxGeometry(0.18, 0.06, 0.1), coatMat);
      ear.position.set(side * 0.24, 0.06, 0.32);
      ear.rotation.z = -side * 0.28;
      headPivot.add(horn, ear);
    }
    headPivot.rotation.x = baseHeadPitch;
    g.add(headPivot);

    // Hanging tail with dark tuft
    tailPivot.position.set(0, 1.24, -0.76);
    const tail = new THREE.Mesh(new THREE.CylinderGeometry(0.026, 0.02, 0.62, 5), coatMat);
    tail.position.set(0, -0.3, -0.03);
    const tuft = new THREE.Mesh(new THREE.SphereGeometry(0.055, 6, 5), hoofMat);
    tuft.position.set(0, -0.62, -0.04);
    tailPivot.add(tail, tuft);
    g.add(tailPivot);
  } else if (spec.species === "goat") {
    // Compact agile goat silhouette facing +Z
    const bodyGeo = new THREE.BoxGeometry(0.38, 0.42, 0.86);
    bodyMesh = new THREE.Mesh(bodyGeo, coatMat);
    bodyMesh.position.set(0, 0.66, 0);
    g.add(bodyMesh);

    const legGeo = new THREE.CylinderGeometry(0.046, 0.038, 0.48, 6);
    const hoofGeo = new THREE.CylinderGeometry(0.04, 0.046, 0.07, 6);
    for (const [lx, lz] of [
      [-0.12, 0.3],
      [0.12, 0.3],
      [-0.12, -0.3],
      [0.12, -0.3],
    ]) {
      const leg = new THREE.Mesh(legGeo, coatMat);
      leg.position.set(lx, 0.27, lz);
      const hoof = new THREE.Mesh(hoofGeo, hoofMat);
      hoof.position.set(lx, 0.035, lz);
      g.add(leg, hoof);
    }

    headPivot.position.set(0, 0.8, 0.38);
    baseHeadPitch = 0.08;
    const neck = new THREE.Mesh(new THREE.CylinderGeometry(0.11, 0.14, 0.32, 7), coatMat);
    neck.position.set(0, 0.1, 0.08);
    neck.rotation.x = 0.42;
    const head = new THREE.Mesh(new THREE.BoxGeometry(0.2, 0.22, 0.34), coatMat);
    head.position.set(0, 0.22, 0.22);
    const beard = new THREE.Mesh(new THREE.ConeGeometry(0.045, 0.14, 5), mt("#d8cfbe"));
    beard.position.set(0, 0.07, 0.32);
    beard.rotation.x = Math.PI;
    headPivot.add(neck, head, beard);

    for (const side of [-1, 1]) {
      const horn = new THREE.Mesh(new THREE.ConeGeometry(0.025, 0.22, 5), hornMat);
      horn.position.set(side * 0.07, 0.37, 0.14);
      horn.rotation.x = -0.65;
      horn.rotation.z = -side * 0.18;
      const ear = new THREE.Mesh(new THREE.BoxGeometry(0.13, 0.04, 0.07), coatMat);
      ear.position.set(side * 0.14, 0.25, 0.16);
      ear.rotation.z = side * 0.22;
      headPivot.add(horn, ear);
    }
    headPivot.rotation.x = baseHeadPitch;
    g.add(headPivot);

    // Short perky goat tail
    tailPivot.position.set(0, 0.84, -0.43);
    const tail = new THREE.Mesh(new THREE.ConeGeometry(0.045, 0.18, 5), coatMat);
    tail.position.set(0, 0.06, -0.05);
    tail.rotation.x = -0.7;
    tailPivot.add(tail);
    g.add(tailPivot);
  } else {
    // Taller, graceful horse silhouette facing +Z
    const maneMat = mt(coatHex === "#c8c2b8" ? "#77726a" : "#2c221b");
    const bodyGeo = new THREE.BoxGeometry(0.66, 0.68, 1.62);
    bodyMesh = new THREE.Mesh(bodyGeo, coatMat);
    bodyMesh.position.set(0, 1.32, 0);
    g.add(bodyMesh);

    const legGeo = new THREE.CylinderGeometry(0.072, 0.052, 1.02, 7);
    const hoofGeo = new THREE.CylinderGeometry(0.06, 0.07, 0.11, 7);
    for (const [lx, lz] of [
      [-0.22, 0.58],
      [0.22, 0.58],
      [-0.22, -0.58],
      [0.22, -0.58],
    ]) {
      const leg = new THREE.Mesh(legGeo, coatMat);
      leg.position.set(lx, 0.55, lz);
      const hoof = new THREE.Mesh(hoofGeo, hoofMat);
      hoof.position.set(lx, 0.055, lz);
      g.add(leg, hoof);
    }

    // Arched neck, mane & elongated muzzle
    headPivot.position.set(0, 1.48, 0.72);
    baseHeadPitch = 0.06;
    const neck = new THREE.Mesh(new THREE.BoxGeometry(0.28, 0.68, 0.34), coatMat);
    neck.position.set(0, 0.28, 0.14);
    neck.rotation.x = 0.38;
    const mane = new THREE.Mesh(new THREE.BoxGeometry(0.09, 0.64, 0.14), maneMat);
    mane.position.set(0, 0.32, -0.01);
    mane.rotation.x = 0.38;
    const head = new THREE.Mesh(new THREE.BoxGeometry(0.25, 0.28, 0.56), coatMat);
    head.position.set(0, 0.54, 0.42);
    head.rotation.x = 0.32;
    headPivot.add(neck, mane, head);

    for (const side of [-1, 1]) {
      const ear = new THREE.Mesh(new THREE.ConeGeometry(0.036, 0.16, 5), coatMat);
      ear.position.set(side * 0.09, 0.72, 0.26);
      ear.rotation.z = -side * 0.12;
      headPivot.add(ear);
    }
    headPivot.rotation.x = baseHeadPitch;
    g.add(headPivot);

    // Full flowing horse tail
    tailPivot.position.set(0, 1.54, -0.82);
    const tail = new THREE.Mesh(new THREE.CylinderGeometry(0.055, 0.085, 0.88, 6), maneMat);
    tail.position.set(0, -0.4, -0.08);
    tail.rotation.x = -0.18;
    tailPivot.add(tail);
    g.add(tailPivot);
  }

  g.traverse((obj) => {
    const m = obj as THREE.Mesh;
    if (m.isMesh) {
      m.castShadow = true;
      m.receiveShadow = true;
    }
  });

  const p3 = worldToThree(spec.x, spec.y, spec.z);
  g.position.copy(p3);
  const baseYaw = planarDirToThreeYaw(spec.faceDir[0], spec.faceDir[1]);
  g.rotation.y = baseYaw;
  g.scale.setScalar(spec.scale);

  return {
    instanceId: spec.instanceId,
    species: spec.species,
    group: g,
    headPivot,
    tailPivot,
    bodyMesh,
    baseHeadPitch,
    baseYaw,
    scale: spec.scale,
    phase: rng() * Math.PI * 2,
  };
}

/* ---------- 2. Agricultural Shelters (Barn, Stable, Animal Shed) ---------- */

export function buildAnimalShelterAsset(
  spec: PlacedBuildingAsset,
  kit: PainterlyMaterialKit,
  sampleThreeGroundY: (tx: number, tz: number) => number | null,
): THREE.Group {
  const g = new THREE.Group();
  const basePos = worldToThree(spec.x, spec.y, spec.baseZ);
  const gy = sampleThreeGroundY(basePos.x, basePos.z) ?? basePos.y;
  const yaw = planarDirToThreeYaw(spec.frontDir[0], spec.frontDir[1]);

  const w = Math.max(4.0, spec.widthM);
  const d = Math.max(3.2, spec.depthM);
  const h = Math.max(2.2, spec.wallHeightM);
  const roofH = Math.max(1.2, spec.roofHeightM * (spec.kind === "animal_shed" ? 0.55 : 0.9));

  const woodMat = kit.materials.wood;
  const stoneMat = kit.materials.stone;
  const roofMat = spec.kind === "barn" ? kit.materials.roof : kit.materials.woodRoof;
  const hayMat = kit.getColorToonMaterial("#d7b560");

  // Ground-hugging stone foundation plinth
  const plinth = new THREE.Mesh(new THREE.BoxGeometry(w + 0.3, 0.75, d + 0.3), stoneMat);
  plinth.position.y = -0.15;
  g.add(plinth);

  if (spec.kind === "animal_shed") {
    // Open-front three-sided lean-to shelter with timber posts facing +Z
    const backWall = new THREE.Mesh(new THREE.BoxGeometry(w, h * 0.85, 0.24), woodMat);
    backWall.position.set(0, h * 0.425 + 0.2, -d * 0.5 + 0.14);
    const leftWall = new THREE.Mesh(new THREE.BoxGeometry(0.24, h * 0.92, d), woodMat);
    leftWall.position.set(-w * 0.5 + 0.14, h * 0.46 + 0.2, 0);
    const rightWall = new THREE.Mesh(new THREE.BoxGeometry(0.24, h * 0.92, d), woodMat);
    rightWall.position.set(w * 0.5 - 0.14, h * 0.46 + 0.2, 0);
    g.add(backWall, leftWall, rightWall);

    // Front support posts
    const postCount = Math.max(2, Math.round(w / 2.6) + 1);
    for (let i = 0; i < postCount; i++) {
      const px = -w * 0.46 + (i / (postCount - 1)) * (w * 0.92);
      const post = new THREE.Mesh(new THREE.BoxGeometry(0.2, h, 0.2), woodMat);
      post.position.set(px, h * 0.5 + 0.2, d * 0.5 - 0.16);
      g.add(post);
    }

    // Sloped single-pitch roof higher in front (+Z)
    const slopeAng = Math.atan2(0.55, d);
    const roofLen = Math.hypot(d + 0.9, 0.55);
    const roof = new THREE.Mesh(new THREE.BoxGeometry(w + 0.8, 0.18, roofLen), roofMat);
    roof.position.set(0, h + 0.12, 0);
    roof.rotation.x = -slopeAng;
    g.add(roof);
  } else {
    // Barn or Stable: timber walls, wide open/stalled front doorway, pitched gable roof
    const wallMat = spec.materialKind === "stone" ? stoneMat : woodMat;
    const backWall = new THREE.Mesh(new THREE.BoxGeometry(w, h, 0.3), wallMat);
    backWall.position.set(0, h * 0.5 + 0.2, -d * 0.5 + 0.16);
    const leftWall = new THREE.Mesh(new THREE.BoxGeometry(0.3, h, d), wallMat);
    leftWall.position.set(-w * 0.5 + 0.16, h * 0.5 + 0.2, 0);
    const rightWall = new THREE.Mesh(new THREE.BoxGeometry(0.3, h, d), wallMat);
    rightWall.position.set(w * 0.5 - 0.16, h * 0.5 + 0.2, 0);
    g.add(backWall, leftWall, rightWall);

    // Front wall flanking a wide central doorway (+Z)
    const doorW = Math.min(w * 0.42, 2.6);
    const sideW = Math.max(0.6, (w - doorW) * 0.5);
    const frontL = new THREE.Mesh(new THREE.BoxGeometry(sideW, h, 0.3), wallMat);
    frontL.position.set(-w * 0.5 + sideW * 0.5, h * 0.5 + 0.2, d * 0.5 - 0.16);
    const frontR = new THREE.Mesh(new THREE.BoxGeometry(sideW, h, 0.3), wallMat);
    frontR.position.set(w * 0.5 - sideW * 0.5, h * 0.5 + 0.2, d * 0.5 - 0.16);
    const lintel = new THREE.Mesh(new THREE.BoxGeometry(doorW + 0.3, 0.48, 0.34), woodMat);
    lintel.position.set(0, h - 0.04, d * 0.5 - 0.16);
    g.add(frontL, frontR, lintel);

    // Half-open timber barn doors swung outward
    for (const side of [-1, 1]) {
      const leaf = new THREE.Mesh(new THREE.BoxGeometry(doorW * 0.48, h * 0.78, 0.1), woodMat);
      leaf.position.set(side * (doorW * 0.55), h * 0.4 + 0.2, d * 0.5 + 0.25);
      leaf.rotation.y = side * 0.65;
      g.add(leaf);
    }

    // Pitched gable roof (two sloping planes + ridge beam)
    const halfSpan = w * 0.5 + 0.55;
    const slopeLen = Math.hypot(halfSpan, roofH);
    const slopeAng = Math.atan2(roofH, halfSpan);
    for (const side of [-1, 1]) {
      const plane = new THREE.Mesh(new THREE.BoxGeometry(slopeLen, 0.18, d + 0.9), roofMat);
      plane.position.set(side * halfSpan * 0.5, h + 0.2 + roofH * 0.5, 0);
      plane.rotation.z = -side * slopeAng;
      g.add(plane);
    }
    const ridge = new THREE.Mesh(new THREE.BoxGeometry(0.24, 0.24, d + 0.95), kit.materials.ridge);
    ridge.position.set(0, h + 0.22 + roofH, 0);
    g.add(ridge);

    // Gable end triangles (approximated with timber infill panels)
    const gableShape = new THREE.Shape();
    gableShape.moveTo(-w * 0.5, 0);
    gableShape.lineTo(w * 0.5, 0);
    gableShape.lineTo(0, roofH);
    gableShape.closePath();
    const gableGeo = new THREE.ExtrudeGeometry(gableShape, { depth: 0.24, bevelEnabled: false });
    const frontGable = new THREE.Mesh(gableGeo, woodMat);
    frontGable.position.set(0, h + 0.2, d * 0.5 - 0.28);
    const backGable = new THREE.Mesh(gableGeo, woodMat);
    backGable.position.set(0, h + 0.2, -d * 0.5 + 0.04);
    g.add(frontGable, backGable);
  }

  // Stacked hay bales tucked inside / beside the shelter for warmth and purpose
  for (let i = 0; i < 2; i++) {
    const bale = new THREE.Mesh(new THREE.BoxGeometry(1.1, 0.62, 0.72), hayMat);
    bale.position.set(-w * 0.26 + i * 0.35, 0.5 + i * 0.58, -d * 0.15);
    bale.rotation.y = i * 0.22;
    g.add(bale);
  }

  g.traverse((obj) => {
    const m = obj as THREE.Mesh;
    if (m.isMesh) {
      m.castShadow = true;
      m.receiveShadow = true;
    }
  });

  g.position.set(basePos.x, gy, basePos.z);
  g.rotation.y = yaw;
  return g;
}

/* ---------- 3. Split-Rail Fences, Dry-Stone Walls & Pasture Gates ---------- */

function appendBarrierSegment(
  grp: THREE.Group,
  x0: number,
  y0: number,
  x1: number,
  y1: number,
  kind: "split_rail" | "stone_wall",
  kit: PainterlyMaterialKit,
  sampleThreeGroundY: (tx: number, tz: number) => number | null,
  rng: () => number,
): void {
  const dx = x1 - x0;
  const dy = y1 - y0;
  const len = Math.hypot(dx, dy);
  if (len < 0.4) return;
  const ux = dx / len;
  const uy = dy / len;
  const yaw = planarDirToThreeYaw(ux, uy);

  if (kind === "split_rail") {
    const postSpacing = 2.4;
    const count = Math.max(1, Math.round(len / postSpacing));
    const step = len / count;
    const postGeo = new THREE.CylinderGeometry(0.065, 0.08, 1.18, 6);
    const woodMat = kit.materials.wood;

    for (let i = 0; i <= count; i++) {
      const px = x0 + ux * (i * step);
      const py = y0 + uy * (i * step);
      const p3 = worldToThree(px, py, 0);
      const gy = sampleThreeGroundY(p3.x, p3.z) ?? 0;
      const post = new THREE.Mesh(postGeo, woodMat);
      post.position.set(p3.x, gy + 0.52, p3.z);
      post.rotation.z = (rng() - 0.5) * 0.05;
      grp.add(post);

      if (i < count) {
        const nx = x0 + ux * ((i + 1) * step);
        const ny = y0 + uy * ((i + 1) * step);
        const n3 = worldToThree(nx, ny, 0);
        const ngy = sampleThreeGroundY(n3.x, n3.z) ?? gy;
        const midX = 0.5 * (p3.x + n3.x);
        const midZ = 0.5 * (p3.z + n3.z);
        const midY = 0.5 * (gy + ngy);
        const span = Math.hypot(n3.x - p3.x, n3.z - p3.z, ngy - gy);
        const pitch = Math.atan2(ngy - gy, Math.max(0.1, Math.hypot(n3.x - p3.x, n3.z - p3.z)));

        for (const railH of [0.44, 0.88]) {
          const rail = new THREE.Mesh(new THREE.BoxGeometry(0.08, 0.09, span + 0.08), woodMat);
          rail.position.set(midX, midY + railH, midZ);
          rail.rotation.order = "YXZ";
          rail.rotation.y = yaw;
          rail.rotation.x = -pitch;
          grp.add(rail);
        }
      }
    }
  } else {
    // Low dry-stone pasture/yard wall composed of slightly irregular stone segments
    const segStep = 1.65;
    const count = Math.max(1, Math.round(len / segStep));
    const step = len / count;
    const stoneMat = kit.materials.stone;

    for (let i = 0; i < count; i++) {
      const ax = x0 + ux * (i * step);
      const ay = y0 + uy * (i * step);
      const bx = x0 + ux * ((i + 1) * step);
      const by = y0 + uy * ((i + 1) * step);
      const a3 = worldToThree(ax, ay, 0);
      const b3 = worldToThree(bx, by, 0);
      const gyA = sampleThreeGroundY(a3.x, a3.z) ?? 0;
      const gyB = sampleThreeGroundY(b3.x, b3.z) ?? gyA;
      const hVar = 0.78 + (rng() - 0.5) * 0.1;
      const block = new THREE.Mesh(new THREE.BoxGeometry(0.46, hVar, step + 0.06), stoneMat);
      block.position.set(0.5 * (a3.x + b3.x), 0.5 * (gyA + gyB) + hVar * 0.45, 0.5 * (a3.z + b3.z));
      block.rotation.y = yaw + (rng() - 0.5) * 0.03;
      grp.add(block);
    }
  }
}

function appendPastureGate(
  grp: THREE.Group,
  gx0: number,
  gy0: number,
  gx1: number,
  gy1: number,
  kit: PainterlyMaterialKit,
  sampleThreeGroundY: (tx: number, tz: number) => number | null,
): void {
  const dx = gx1 - gx0;
  const dy = gy1 - gy0;
  const gateW = Math.hypot(dx, dy);
  if (gateW < 0.8) return;
  const yaw = planarDirToThreeYaw(dx / gateW, dy / gateW);
  const woodMat = kit.materials.wood;
  const ironMat = kit.materials.iron;

  const p0 = worldToThree(gx0, gy0, 0);
  const p1 = worldToThree(gx1, gy1, 0);
  const h0 = sampleThreeGroundY(p0.x, p0.z) ?? 0;
  const h1 = sampleThreeGroundY(p1.x, p1.z) ?? h0;

  // Sturdy timber gateposts flanking the opening
  for (const [px, py, pz] of [
    [p0.x, h0, p0.z],
    [p1.x, h1, p1.z],
  ]) {
    const post = new THREE.Mesh(new THREE.BoxGeometry(0.18, 1.38, 0.18), woodMat);
    post.position.set(px, py + 0.65, pz);
    grp.add(post);
  }

  // Slightly ajar 3-bar wooden pasture gate hinged at p0
  const gatePivot = new THREE.Group();
  gatePivot.position.set(p0.x, h0, p0.z);
  gatePivot.rotation.y = yaw + 0.48; // gently open welcoming footpath entry
  const barLen = gateW * 0.94;
  for (const bh of [0.34, 0.68, 1.02]) {
    const bar = new THREE.Mesh(new THREE.BoxGeometry(0.07, 0.09, barLen), woodMat);
    bar.position.set(0, bh, barLen * 0.5);
    gatePivot.add(bar);
  }
  // Diagonal brace & end stile
  const endStile = new THREE.Mesh(new THREE.BoxGeometry(0.08, 0.96, 0.09), woodMat);
  endStile.position.set(0, 0.68, barLen - 0.04);
  const braceLen = Math.hypot(barLen * 0.85, 0.68);
  const brace = new THREE.Mesh(new THREE.BoxGeometry(0.06, 0.07, braceLen), woodMat);
  brace.position.set(0, 0.68, barLen * 0.45);
  brace.rotation.x = -Math.atan2(0.68, barLen * 0.85);
  const hinge = new THREE.Mesh(new THREE.BoxGeometry(0.11, 0.08, 0.18), ironMat);
  hinge.position.set(0, 0.95, 0.09);
  gatePivot.add(endStile, brace, hinge);
  grp.add(gatePivot);
}

export function buildPastureEnclosureAsset(
  spec: PlacedPastureAsset,
  kit: PainterlyMaterialKit,
  sampleThreeGroundY: (tx: number, tz: number) => number | null,
): THREE.Group {
  const grp = new THREE.Group();
  if (spec.enclosureStyle === "open" || spec.ccwRing.length < 3) return grp;

  const rng = createSeededRng(spec.seed ^ 0x243f6a88);
  const ring = spec.ccwRing;
  for (let i = 0; i < ring.length; i++) {
    const [x0, y0] = ring[i];
    const [x1, y1] = ring[(i + 1) % ring.length];
    const edgeLen = Math.hypot(x1 - x0, y1 - y0);

    if (i === spec.gateEdgeIndex && edgeLen >= 3.2) {
      const gateW = Math.min(2.4, edgeLen * 0.35);
      const tA = 0.5 - gateW / (2 * edgeLen);
      const tB = 0.5 + gateW / (2 * edgeLen);
      const gx0 = x0 + (x1 - x0) * tA;
      const gy0 = y0 + (y1 - y0) * tA;
      const gx1 = x0 + (x1 - x0) * tB;
      const gy1 = y0 + (y1 - y0) * tB;
      appendBarrierSegment(grp, x0, y0, gx0, gy0, spec.enclosureStyle, kit, sampleThreeGroundY, rng);
      appendPastureGate(grp, gx0, gy0, gx1, gy1, kit, sampleThreeGroundY);
      appendBarrierSegment(grp, gx1, gy1, x1, y1, spec.enclosureStyle, kit, sampleThreeGroundY, rng);
    } else {
      appendBarrierSegment(grp, x0, y0, x1, y1, spec.enclosureStyle, kit, sampleThreeGroundY, rng);
    }
  }

  grp.traverse((obj) => {
    const m = obj as THREE.Mesh;
    if (m.isMesh) {
      m.castShadow = true;
      m.receiveShadow = true;
    }
  });
  return grp;
}

export function buildBarrierAsset(
  spec: PlacedBarrierAsset,
  kit: PainterlyMaterialKit,
  sampleThreeGroundY: (tx: number, tz: number) => number | null,
): THREE.Group {
  const grp = new THREE.Group();
  const rng = createSeededRng(spec.seed ^ 0x85ebca6b);
  for (let i = 0; i < spec.points.length - 1; i++) {
    const [x0, y0] = spec.points[i];
    const [x1, y1] = spec.points[i + 1];
    appendBarrierSegment(grp, x0, y0, x1, y1, spec.kind, kit, sampleThreeGroundY, rng);
  }
  grp.traverse((obj) => {
    const m = obj as THREE.Mesh;
    if (m.isMesh) {
      m.castShadow = true;
      m.receiveShadow = true;
    }
  });
  return grp;
}

/* ---------- 4. Communal & Pasture Fixtures (Well, Water Trough, Haystack) ---------- */

export function buildFixtureAsset(
  spec: PlacedFixtureAsset,
  kit: PainterlyMaterialKit,
  sampleThreeGroundY: (tx: number, tz: number) => number | null,
): THREE.Group {
  const g = new THREE.Group();
  const p3 = worldToThree(spec.x, spec.y, spec.z);
  const gy = sampleThreeGroundY(p3.x, p3.z) ?? p3.y;
  const yaw = planarDirToThreeYaw(spec.faceDir[0], spec.faceDir[1]);

  if (spec.kind === "well") {
    // Circular dry-stone well curb + dark water + timber A-frame roof + windlass & bucket
    const curb = new THREE.Mesh(
      new THREE.CylinderGeometry(0.76, 0.84, 0.92, 14),
      kit.materials.stone,
    );
    curb.position.y = 0.44;
    const cap = new THREE.Mesh(
      new THREE.TorusGeometry(0.72, 0.1, 7, 16).rotateX(Math.PI * 0.5),
      kit.materials.stone,
    );
    cap.position.y = 0.9;
    const waterDisk = new THREE.Mesh(
      new THREE.CircleGeometry(0.62, 14).rotateX(-Math.PI * 0.5),
      kit.getColorToonMaterial("#2d5a6d"),
    );
    waterDisk.position.y = 0.72;
    g.add(curb, cap, waterDisk);

    // Timber upright posts & crossbeam
    for (const sx of [-0.68, 0.68]) {
      const post = new THREE.Mesh(new THREE.BoxGeometry(0.14, 2.0, 0.14), kit.materials.wood);
      post.position.set(sx, 1.35, 0);
      g.add(post);
    }
    const roller = new THREE.Mesh(
      new THREE.CylinderGeometry(0.08, 0.08, 1.32, 8).rotateZ(Math.PI * 0.5),
      kit.materials.wood,
    );
    roller.position.y = 1.62;
    const crank = new THREE.Mesh(new THREE.BoxGeometry(0.24, 0.06, 0.06), kit.materials.iron);
    crank.position.set(0.84, 1.62, 0);
    const rope = new THREE.Mesh(
      new THREE.CylinderGeometry(0.018, 0.018, 0.55, 5),
      kit.materials.sack,
    );
    rope.position.y = 1.34;
    const bucket = new THREE.Mesh(
      new THREE.CylinderGeometry(0.16, 0.12, 0.24, 9),
      kit.materials.barrel,
    );
    bucket.position.y = 1.05;
    g.add(roller, crank, rope, bucket);

    // Small pitched terracotta gable roof over the well
    for (const side of [-1, 1]) {
      const slope = new THREE.Mesh(new THREE.BoxGeometry(1.9, 0.1, 0.98), kit.materials.roof);
      slope.position.set(0, 2.52, side * 0.42);
      slope.rotation.x = side * 0.58;
      g.add(slope);
    }
    const ridge = new THREE.Mesh(new THREE.BoxGeometry(1.95, 0.12, 0.14), kit.materials.ridge);
    ridge.position.y = 2.78;
    g.add(ridge);
  } else if (spec.kind === "water_trough") {
    // Hewn wooden water trough with iron bands and clear water surface
    const body = new THREE.Mesh(new THREE.BoxGeometry(1.95, 0.52, 0.78), kit.materials.wood);
    body.position.y = 0.36;
    const waterTop = new THREE.Mesh(
      new THREE.PlaneGeometry(1.74, 0.58).rotateX(-Math.PI * 0.5),
      kit.getColorToonMaterial("#4c8da3"),
    );
    waterTop.position.y = 0.625;
    g.add(body, waterTop);

    for (const sx of [-0.72, 0.72]) {
      const foot = new THREE.Mesh(new THREE.BoxGeometry(0.16, 0.18, 0.72), kit.materials.wood);
      foot.position.set(sx, 0.09, 0);
      const band = new THREE.Mesh(new THREE.BoxGeometry(0.06, 0.54, 0.82), kit.materials.iron);
      band.position.set(sx * 1.15, 0.36, 0);
      g.add(foot, band);
    }
  } else {
    // Golden domed pastoral haystack
    const hayMat = kit.getColorToonMaterial("#d9b45b");
    const hayDark = kit.getColorToonMaterial("#bfa04c");
    const base = new THREE.Mesh(new THREE.CylinderGeometry(1.38, 1.56, 0.95, 11), hayDark);
    base.position.y = 0.46;
    const mid = new THREE.Mesh(new THREE.CylinderGeometry(1.12, 1.4, 0.78, 11), hayMat);
    mid.position.y = 1.24;
    const dome = new THREE.Mesh(
      new THREE.SphereGeometry(1.12, 11, 8, 0, Math.PI * 2, 0, Math.PI * 0.55),
      hayMat,
    );
    dome.position.y = 1.56;
    g.add(base, mid, dome);
  }

  g.traverse((obj) => {
    const m = obj as THREE.Mesh;
    if (m.isMesh) {
      m.castShadow = true;
      m.receiveShadow = true;
    }
  });

  g.position.set(p3.x, gy, p3.z);
  g.rotation.y = yaw;
  return g;
}

/* ---------- 5. Wooden / Stone River Footbridge ---------- */

export function buildBridgeAsset(
  spec: PlacedBridgeAsset,
  kit: PainterlyMaterialKit,
  sampleThreeGroundY: (tx: number, tz: number) => number | null,
): THREE.Group {
  const grp = new THREE.Group();
  if (spec.points.length < 2) return grp;

  const pStart = spec.points[0];
  const pEnd = spec.points[spec.points.length - 1];
  const start3 = worldToThree(pStart[0], pStart[1], pStart[2]);
  const end3 = worldToThree(pEnd[0], pEnd[1], pEnd[2]);
  const gyStart = sampleThreeGroundY(start3.x, start3.z) ?? start3.y;
  const gyEnd = sampleThreeGroundY(end3.x, end3.z) ?? end3.y;

  const dx = end3.x - start3.x;
  const dz = end3.z - start3.z;
  const span = Math.hypot(dx, dz);
  if (span < 1.0) return grp;

  const yaw = Math.atan2(dx, dz);
  const w = Math.max(1.4, spec.widthM);
  const archRise = Math.min(1.1, Math.max(0.45, span * 0.065));
  const deckMat = spec.materialKind === "stone" ? kit.materials.stone : kit.materials.wood;
  const railMat = kit.materials.wood;
  const stoneMat = kit.materials.stone;

  // Bridge local group anchored at start bank, running along +Z
  const local = new THREE.Group();
  local.position.set(start3.x, gyStart, start3.z);
  local.rotation.y = yaw;

  const heightAtFrac = (u: number): number =>
    (gyEnd - gyStart) * u + Math.sin(u * Math.PI) * archRise;

  // Stone bank abutments at both ends
  for (const u of [0.02, 0.98]) {
    const ab = new THREE.Mesh(new THREE.BoxGeometry(w + 0.45, 1.4, 0.9), stoneMat);
    ab.position.set(0, heightAtFrac(u) - 0.55, u * span);
    local.add(ab);
  }

  // Planked arched deck segments
  const plankCount = Math.max(8, Math.round(span / 0.48));
  const plankStep = span / plankCount;
  for (let i = 0; i < plankCount; i++) {
    const u0 = i / plankCount;
    const u1 = (i + 1) / plankCount;
    const um = 0.5 * (u0 + u1);
    const y0 = heightAtFrac(u0);
    const y1 = heightAtFrac(u1);
    const ym = heightAtFrac(um);
    const pitch = Math.atan2(y1 - y0, plankStep);

    const plank = new THREE.Mesh(
      new THREE.BoxGeometry(w, 0.14, plankStep * 0.92),
      deckMat,
    );
    plank.position.set(0, ym + 0.08, um * span);
    plank.rotation.x = -pitch;
    local.add(plank);
  }

  // Support stringers & timber handrails along both sides
  const postCount = Math.max(4, Math.round(span / 2.2) + 1);
  for (const side of [-1, 1]) {
    const sx = side * (w * 0.5 - 0.09);
    for (let i = 0; i < postCount; i++) {
      const u = i / (postCount - 1);
      const py = heightAtFrac(u);
      const post = new THREE.Mesh(new THREE.BoxGeometry(0.12, 1.08, 0.12), railMat);
      post.position.set(sx, py + 0.58, u * span);
      local.add(post);

      if (i < postCount - 1) {
        const uNext = (i + 1) / (postCount - 1);
        const yNext = heightAtFrac(uNext);
        const segLen = Math.hypot((uNext - u) * span, yNext - py);
        const pitch = Math.atan2(yNext - py, (uNext - u) * span);
        for (const rh of [0.55, 1.02]) {
          const rail = new THREE.Mesh(new THREE.BoxGeometry(0.09, 0.09, segLen + 0.06), railMat);
          rail.position.set(sx, 0.5 * (py + yNext) + rh, 0.5 * (u + uNext) * span);
          rail.rotation.x = -pitch;
          local.add(rail);
        }
      }
    }
  }

  local.traverse((obj) => {
    const m = obj as THREE.Mesh;
    if (m.isMesh) {
      m.castShadow = true;
      m.receiveShadow = true;
    }
  });
  grp.add(local);
  return grp;
}
