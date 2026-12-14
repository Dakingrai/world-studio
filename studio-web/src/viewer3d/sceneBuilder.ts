/**
 * Pure TypeScript 3D scene builder transforming read-only World Studio API state into
 * structured asset-kit placements, camera presets, vertex/index buffers, and pickable AABBs (ADR-006).
 *
 * Contains ZERO simulation logic, ZERO Three.js imports, and mutates ZERO world state.
 */

import type {
  DefinitionRecord,
  InstanceRecord,
  RegisteredArchetype,
  RelationshipRecord,
} from "../api";
import type { LayerRenderState } from "../map/PlanarMapCanvas";
import { chunkKey } from "../map/coords";
import type { RasterTileBuffer } from "../map/wsr1";
import {
  DEFAULT_VIEWER_CONFIG,
  type RGBA,
  type ViewerPresentationConfig,
  cropCanopyColor,
  resolveMaterialStyle,
  terrainSurfaceColor,
} from "./viewerConfig";

export type Vec3 = [number, number, number];

export interface AABB3D {
  min: Vec3;
  max: Vec3;
}

export type PlacementKind3D =
  | "authored"
  | "illustrative_dwelling"
  | "illustrative_fallback";

function clamp(v: number, lo: number, hi: number): number {
  return v < lo ? lo : v > hi ? hi : v;
}

function sub3(a: Vec3, b: Vec3): Vec3 {
  return [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
}

function cross3(a: Vec3, b: Vec3): Vec3 {
  return [
    a[1] * b[2] - a[2] * b[1],
    a[2] * b[0] - a[0] * b[2],
    a[0] * b[1] - a[1] * b[0],
  ];
}

function normalize3(v: Vec3): Vec3 {
  const len = Math.hypot(v[0], v[1], v[2]);
  if (len < 1e-12) return [0, 0, 1];
  return [v[0] / len, v[1] / len, v[2] / len];
}

export interface MeshBatch3D {
  /** Interleaved [x, y, z, nx, ny, nz, r, g, b, a] = 10 floats per vertex */
  vertices: Float32Array;
  indices: Uint32Array;
  vertexCount: number;
  triangleCount: number;
}

export type EntityVisualKind =
  | "river"
  | "field"
  | "plant"
  | "storage"
  | "school"
  | "house"
  | "barn"
  | "inhabitant"
  | "livestock"
  | "pasture"
  | "well"
  | "bridge"
  | "fixture"
  | "barrier"
  | "path"
  | "equipment"
  | "other";

export interface PickableEntity3D {
  instanceId: string;
  name: string;
  archetypeId: string;
  visualKind: EntityVisualKind;
  bounds: AABB3D;
  labelAnchor: Vec3;
  subtitle: string;
  storageRatio: number | null;
  growthProgress: number | null;
  placementKind: PlacementKind3D;
  placementNote: string | null;
}

export interface PlacedBuildingAsset {
  instanceId: string;
  name: string;
  kind: "house" | "school" | "granary" | "barn" | "stable" | "animal_shed";
  materialKind: "stone" | "wood";
  x: number;
  y: number;
  baseZ: number;
  widthM: number;
  depthM: number;
  wallHeightM: number;
  roofHeightM: number;
  /** Unit planar vector [fx, fy] indicating outward direction of the front doorway */
  frontDir: [number, number];
  storageRatio: number | null;
  stockKg: number | null;
  capacityKg: number | null;
  seed: number;
}

export interface PlacedFieldAsset {
  instanceId: string;
  name: string;
  speciesName: string;
  ccwRing: Array<[number, number]>;
  cx: number;
  cy: number;
  baseZ: number;
  minX: number;
  minY: number;
  maxX: number;
  maxY: number;
  growthProgress: number;
  health: number;
  ripeYieldKg: number;
  isWetlandPaddy: boolean;
  seed: number;
}

export interface PlacedTreeAsset {
  instanceId: string | null;
  name: string;
  x: number;
  y: number;
  z: number;
  scale: number;
  style: "broadleaf" | "cypress" | "palm";
  isAuthoritative: boolean;
  seed: number;
}

export interface PersonRoutineTarget {
  kind: "field" | "school";
  targetId: string;
  x: number;
  y: number;
  radiusM: number;
  minX?: number;
  minY?: number;
  maxX?: number;
  maxY?: number;
}

export interface PlacedPersonAsset {
  instanceId: string;
  name: string;
  x: number;
  y: number;
  z: number;
  faceDir: [number, number];
  ageYears: number;
  heightScale: number;
  placementKind: PlacementKind3D;
  placementNote: string | null;
  dwellingId?: string | null;
  householdId?: string | null;
  routineTarget?: PersonRoutineTarget | null;
  seed: number;
}

export interface PlacedCartAsset {
  instanceId: string;
  name: string;
  x: number;
  y: number;
  z: number;
  faceDir: [number, number];
  seed: number;
}

export interface PlacedRiverAsset {
  instanceId: string;
  name: string;
  points: Vec3[];
  widthM: number;
  maxDepthM: number;
}

export interface PlacedPathSpline {
  id: string;
  points: Vec3[];
  widthM: number;
  surface?: "cobble" | "dirt";
  isAuthoritative?: boolean;
}

export type LivestockSpeciesKind = "cow" | "goat" | "horse";

export interface PlacedLivestockAsset {
  instanceId: string;
  name: string;
  species: LivestockSpeciesKind;
  x: number;
  y: number;
  z: number;
  faceDir: [number, number];
  ageYears: number;
  scale: number;
  coatColor: string | null;
  pastureId: string | null;
  placementKind: PlacementKind3D;
  placementNote: string | null;
  seed: number;
}

export interface PlacedPastureAsset {
  instanceId: string;
  name: string;
  ccwRing: Array<[number, number]>;
  cx: number;
  cy: number;
  baseZ: number;
  minX: number;
  minY: number;
  maxX: number;
  maxY: number;
  enclosureStyle: "split_rail" | "stone_wall" | "open";
  gateEdgeIndex: number | null;
  seed: number;
}

export interface PlacedFixtureAsset {
  instanceId: string;
  name: string;
  kind: "well" | "water_trough" | "haystack";
  x: number;
  y: number;
  z: number;
  faceDir: [number, number];
  seed: number;
}

export interface PlacedBridgeAsset {
  instanceId: string;
  name: string;
  points: Vec3[];
  widthM: number;
  materialKind: "wood" | "stone";
  seed: number;
}

export interface PlacedBarrierAsset {
  instanceId: string;
  name: string;
  points: Vec3[];
  kind: "split_rail" | "stone_wall";
  seed: number;
}

export interface PlacedSceneAssetSet {
  buildings: PlacedBuildingAsset[];
  fields: PlacedFieldAsset[];
  trees: PlacedTreeAsset[];
  ambientTrees: PlacedTreeAsset[];
  people: PlacedPersonAsset[];
  livestock: PlacedLivestockAsset[];
  pastures: PlacedPastureAsset[];
  fixtures: PlacedFixtureAsset[];
  bridges: PlacedBridgeAsset[];
  barriers: PlacedBarrierAsset[];
  carts: PlacedCartAsset[];
  rivers: PlacedRiverAsset[];
  paths: PlacedPathSpline[];
}

export interface CameraPreset3D {
  id: string;
  label: string;
  position: Vec3;
  target: Vec3;
}

export interface SceneBuildInput {
  chunkSizeM: number;
  activeChunks: Set<string>;
  layers: LayerRenderState[];
  archetypes: RegisteredArchetype[];
  definitions: DefinitionRecord[];
  instances: InstanceRecord[];
  relationships?: RelationshipRecord[];
  prngSeed?: number;
  showAmbientFlora?: boolean;
  verticalExaggeration?: number;
  showMoistureOverlay?: boolean;
  config?: ViewerPresentationConfig;
}

export interface WorldScene3D {
  opaqueMesh: MeshBatch3D;
  waterMesh: MeshBatch3D;
  worldBounds: AABB3D;
  villageFocus: Vec3;
  cameraPresets: CameraPreset3D[];
  placedAssets: PlacedSceneAssetSet;
  pickables: PickableEntity3D[];
  sampleTerrainZ: (xM: number, yM: number) => number | null;
  sampleMoisture: (xM: number, yM: number) => number | null;
  isKnownTerrain: (xM: number, yM: number) => boolean;
  stats: {
    activeChunkCount: number;
    terrainTriangles: number;
    entityCount: number;
    unknownTerrainCellsSkipped: number;
    ambientFloraCount: number;
  };
}

class MeshAccumulator {
  private verts: number[] = [];
  private idxs: number[] = [];
  private vCount = 0;

  get vertexCount(): number {
    return this.vCount;
  }

  get triangleCount(): number {
    return this.idxs.length / 3;
  }

  pushVertex(pos: Vec3, normal: Vec3, color: RGBA): number {
    const idx = this.vCount++;
    this.verts.push(
      pos[0],
      pos[1],
      pos[2],
      normal[0],
      normal[1],
      normal[2],
      color[0],
      color[1],
      color[2],
      color[3],
    );
    return idx;
  }

  pushTri(i0: number, i1: number, i2: number): void {
    this.idxs.push(i0, i1, i2);
  }

  pushQuadFlat(p0: Vec3, p1: Vec3, p2: Vec3, p3: Vec3, color: RGBA): void {
    const n = normalize3(cross3(sub3(p1, p0), sub3(p2, p0)));
    const a = this.pushVertex(p0, n, color);
    const b = this.pushVertex(p1, n, color);
    const c = this.pushVertex(p2, n, color);
    const d = this.pushVertex(p3, n, color);
    this.pushTri(a, b, c);
    this.pushTri(a, c, d);
  }

  pushTriFlat(p0: Vec3, p1: Vec3, p2: Vec3, color: RGBA): void {
    const n = normalize3(cross3(sub3(p1, p0), sub3(p2, p0)));
    const a = this.pushVertex(p0, n, color);
    const b = this.pushVertex(p1, n, color);
    const c = this.pushVertex(p2, n, color);
    this.pushTri(a, b, c);
  }

  pushBox(cx: number, cy: number, zMin: number, w: number, d: number, h: number, color: RGBA): void {
    this.pushOrientedBox(cx, cy, zMin, w, d, h, 0, color);
  }

  pushOrientedBox(
    cx: number,
    cy: number,
    zMin: number,
    w: number,
    d: number,
    h: number,
    yawRad: number,
    color: RGBA,
  ): void {
    const hx = w * 0.5;
    const hy = d * 0.5;
    const cosA = Math.cos(yawRad);
    const sinA = Math.sin(yawRad);
    const rot = (lx: number, ly: number, z: number): Vec3 => [
      cx + lx * cosA - ly * sinA,
      cy + lx * sinA + ly * cosA,
      z,
    ];
    const z0 = zMin;
    const z1 = zMin + h;
    const b0 = rot(-hx, -hy, z0);
    const b1 = rot(hx, -hy, z0);
    const b2 = rot(hx, hy, z0);
    const b3 = rot(-hx, hy, z0);
    const t0 = rot(-hx, -hy, z1);
    const t1 = rot(hx, -hy, z1);
    const t2 = rot(hx, hy, z1);
    const t3 = rot(-hx, hy, z1);

    this.pushQuadFlat(b0, b1, t1, t0, color);
    this.pushQuadFlat(b1, b2, t2, t1, color);
    this.pushQuadFlat(b2, b3, t3, t2, color);
    this.pushQuadFlat(b3, b0, t0, t3, color);
    this.pushQuadFlat(t0, t1, t2, t3, color);
  }

  pushPolygonWallsAndCap(
    ccwRing: Array<[number, number]>,
    zMin: number,
    zMax: number,
    wallColor: RGBA,
  ): void {
    const k = ccwRing.length;
    if (k < 3) return;
    let cx = 0;
    let cy = 0;
    for (const [px, py] of ccwRing) {
      cx += px;
      cy += py;
    }
    cx /= k;
    cy /= k;

    for (let i = 0; i < k; i++) {
      const [x0, y0] = ccwRing[i];
      const [x1, y1] = ccwRing[(i + 1) % k];
      this.pushQuadFlat([x0, y0, zMin], [x1, y1, zMin], [x1, y1, zMax], [x0, y0, zMax], wallColor);
      this.pushTriFlat([cx, cy, zMax], [x0, y0, zMax], [x1, y1, zMax], wallColor);
    }
  }

  pushOrientedGableRoof(
    cx: number,
    cy: number,
    zBase: number,
    w: number,
    d: number,
    ridgeH: number,
    yawRad: number,
    roofColor: RGBA,
    gableColor: RGBA,
  ): void {
    const hx = w * 0.54;
    const hy = d * 0.54;
    const cosA = Math.cos(yawRad);
    const sinA = Math.sin(yawRad);
    const rot = (lx: number, ly: number, z: number): Vec3 => [
      cx + lx * cosA - ly * sinA,
      cy + lx * sinA + ly * cosA,
      z,
    ];
    const zPeak = zBase + ridgeH;

    const e00 = rot(-hx, -hy, zBase);
    const e10 = rot(hx, -hy, zBase);
    const e11 = rot(hx, hy, zBase);
    const e01 = rot(-hx, hy, zBase);
    const r0 = rot(-hx, 0, zPeak);
    const r1 = rot(hx, 0, zPeak);

    this.pushQuadFlat(e00, e10, r1, r0, roofColor);
    this.pushQuadFlat(e11, e01, r0, r1, roofColor);
    this.pushTriFlat(e01, e00, r0, gableColor);
    this.pushTriFlat(e10, e11, r1, gableColor);
  }

  pushOrientedPyramidRoof(
    cx: number,
    cy: number,
    zBase: number,
    w: number,
    d: number,
    peakH: number,
    yawRad: number,
    roofColor: RGBA,
  ): void {
    const hx = w * 0.55;
    const hy = d * 0.55;
    const cosA = Math.cos(yawRad);
    const sinA = Math.sin(yawRad);
    const rot = (lx: number, ly: number, z: number): Vec3 => [
      cx + lx * cosA - ly * sinA,
      cy + lx * sinA + ly * cosA,
      z,
    ];
    const apex: Vec3 = [cx, cy, zBase + peakH];
    const c0 = rot(-hx, -hy, zBase);
    const c1 = rot(hx, -hy, zBase);
    const c2 = rot(hx, hy, zBase);
    const c3 = rot(-hx, hy, zBase);

    this.pushTriFlat(c0, c1, apex, roofColor);
    this.pushTriFlat(c1, c2, apex, roofColor);
    this.pushTriFlat(c2, c3, apex, roofColor);
    this.pushTriFlat(c3, c0, apex, roofColor);
  }

  pushCone(
    cx: number,
    cy: number,
    zBase: number,
    radius: number,
    height: number,
    segments: number,
    color: RGBA,
  ): void {
    const apex: Vec3 = [cx, cy, zBase + height];
    for (let i = 0; i < segments; i++) {
      const a0 = (i / segments) * Math.PI * 2.0;
      const a1 = ((i + 1) / segments) * Math.PI * 2.0;
      const p0: Vec3 = [cx + Math.cos(a0) * radius, cy + Math.sin(a0) * radius, zBase];
      const p1: Vec3 = [cx + Math.cos(a1) * radius, cy + Math.sin(a1) * radius, zBase];
      this.pushTriFlat(p0, p1, apex, color);
    }
  }

  toBatch(): MeshBatch3D {
    return {
      vertices: new Float32Array(this.verts),
      indices: new Uint32Array(this.idxs),
      vertexCount: this.vCount,
      triangleCount: this.idxs.length / 3,
    };
  }
}

function parseChunkKey(key: string): [number, number] {
  const [sx, sy] = key.split(":");
  return [Number(sx), Number(sy)];
}

function stringSeed(id: string): number {
  let h = 2166136261 >>> 0;
  for (let i = 0; i < id.length; i++) {
    h ^= id.charCodeAt(i);
    h = Math.imul(h, 16777619) >>> 0;
  }
  return h >>> 0;
}

function isLayerKnownAtWorldPoint(
  layerState: LayerRenderState | undefined,
  chunkSizeM: number,
  xM: number,
  yM: number,
): boolean {
  if (!layerState) return false;
  const cx = Math.floor(xM / chunkSizeM);
  const cy = Math.floor(yM / chunkSizeM);
  const tile = layerState.chunks.get(chunkKey(cx, cy));
  if (!tile) return false;
  const n = tile.cellsPerSide;
  const cellSize = chunkSizeM / n;
  const col = clamp(Math.floor((xM - cx * chunkSizeM) / cellSize), 0, n - 1);
  const row = clamp(Math.floor((yM - cy * chunkSizeM) / cellSize), 0, n - 1);
  return Boolean(tile.valid[row * n + col]);
}

/**
 * Seamless cross-chunk bilinear sampler across valid cells (reaches adjacent chunk tiles across
 * borders so upsampled painterly terrain has zero step-discontinuity at chunk boundaries).
 */
function sampleLayerAtWorldPoint(
  layerState: LayerRenderState | undefined,
  chunkSizeM: number,
  xM: number,
  yM: number,
): number | null {
  if (!layerState) return null;
  const cx = Math.floor(xM / chunkSizeM);
  const cy = Math.floor(yM / chunkSizeM);
  const baseTile = layerState.chunks.get(chunkKey(cx, cy));
  if (!baseTile) return null;
  const n = baseTile.cellsPerSide;
  const cellSize = chunkSizeM / n;

  // Enforce strict ADR-002 unknown mask on the containing cell itself
  const ownCol = clamp(Math.floor((xM - cx * chunkSizeM) / cellSize), 0, n - 1);
  const ownRow = clamp(Math.floor((yM - cy * chunkSizeM) / cellSize), 0, n - 1);
  if (!baseTile.valid[ownRow * n + ownCol]) return null;

  const gx = xM / cellSize - 0.5;
  const gy = yM / cellSize - 0.5;
  const gx0 = Math.floor(gx);
  const gy0 = Math.floor(gy);
  const tx = gx - gx0;
  const ty = gy - gy0;

  const readGlobalCell = (gc: number, gr: number): number | null => {
    const tcx = Math.floor(gc / n);
    const tcy = Math.floor(gr / n);
    const tile =
      tcx === cx && tcy === cy ? baseTile : layerState.chunks.get(chunkKey(tcx, tcy));
    if (!tile || tile.cellsPerSide !== n) return null;
    const lc = gc - tcx * n;
    const lr = gr - tcy * n;
    const idx = lr * n + lc;
    return tile.valid[idx] ? tile.values[idx] : null;
  };

  const v00 = readGlobalCell(gx0, gy0);
  const v10 = readGlobalCell(gx0 + 1, gy0);
  const v01 = readGlobalCell(gx0, gy0 + 1);
  const v11 = readGlobalCell(gx0 + 1, gy0 + 1);

  const samples: Array<[number, number]> = [];
  if (v00 !== null) samples.push([v00, (1 - tx) * (1 - ty)]);
  if (v10 !== null) samples.push([v10, tx * (1 - ty)]);
  if (v01 !== null) samples.push([v01, (1 - tx) * ty]);
  if (v11 !== null) samples.push([v11, tx * ty]);

  if (samples.length === 0) return null;
  let wSum = 0;
  let vSum = 0;
  for (const [v, w] of samples) {
    const ew = Math.max(w, 1e-4);
    vSum += v * ew;
    wSum += ew;
  }
  return vSum / wSum;
}

function getFieldBySemantic(
  arch: RegisteredArchetype | undefined,
  inst: InstanceRecord,
  defn: DefinitionRecord | undefined,
  semantic: string,
): unknown {
  if (!arch) return undefined;
  for (const f of arch.spec.instance_fields) {
    if (f.semantics === semantic) {
      const pv = inst.properties[f.name];
      if (pv && pv.epistemic_state !== "unknown" && pv.value !== null) {
        return pv.value;
      }
    }
  }
  if (defn) {
    for (const f of arch.spec.definition_fields) {
      if (f.semantics === semantic) {
        const pv = defn.properties[f.name];
        if (pv && pv.epistemic_state !== "unknown" && pv.value !== null) {
          return pv.value;
        }
      }
    }
  }
  return undefined;
}

function getPlainField(
  inst: InstanceRecord,
  defn: DefinitionRecord | undefined,
  candidateNames: string[],
): unknown {
  for (const name of candidateNames) {
    const pv = inst.properties[name];
    if (pv && pv.epistemic_state !== "unknown" && pv.value !== null) {
      return pv.value;
    }
    const dpv = defn?.properties[name];
    if (dpv && dpv.epistemic_state !== "unknown" && dpv.value !== null) {
      return dpv.value;
    }
  }
  return undefined;
}

function pointInRing2D(px: number, py: number, ring: number[][]): boolean {
  let inside = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const xi = ring[i][0];
    const yi = ring[i][1];
    const xj = ring[j][0];
    const yj = ring[j][1];
    const intersect = yi > py !== yj > py && px < ((xj - xi) * (py - yi)) / (yj - yi) + xi;
    if (intersect) inside = !inside;
  }
  return inside;
}

function closestPointOnSegment2D(
  px: number,
  py: number,
  x0: number,
  y0: number,
  x1: number,
  y1: number,
): [number, number, number] {
  const dx = x1 - x0;
  const dy = y1 - y0;
  const lenSq = dx * dx + dy * dy;
  if (lenSq < 1e-9) return [x0, y0, Math.hypot(px - x0, py - y0)];
  const t = clamp(((px - x0) * dx + (py - y0) * dy) / lenSq, 0, 1);
  const qx = x0 + t * dx;
  const qy = y0 + t * dy;
  return [qx, qy, Math.hypot(px - qx, py - qy)];
}

function distPointToSegment2D(
  px: number,
  py: number,
  x0: number,
  y0: number,
  x1: number,
  y1: number,
): number {
  return closestPointOnSegment2D(px, py, x0, y0, x1, y1)[2];
}

interface PolygonFootprintInfo {
  ccwRing: Array<[number, number]>;
  cx: number;
  cy: number;
  minX: number;
  minY: number;
  maxX: number;
  maxY: number;
  inferredYawRad: number | null;
  orientedLengthM: number;
  orientedDepthM: number;
  radiusM: number;
}

function analyzePolygonFootprint(coords: unknown): PolygonFootprintInfo | null {
  if (!Array.isArray(coords) || !Array.isArray(coords[0])) return null;
  const rawRing = coords[0] as number[][];
  const pts: Array<[number, number]> = [];
  for (const p of rawRing) {
    if (Array.isArray(p) && p.length >= 2) {
      pts.push([Number(p[0]), Number(p[1])]);
    }
  }
  if (
    pts.length >= 4 &&
    Math.hypot(pts[0][0] - pts[pts.length - 1][0], pts[0][1] - pts[pts.length - 1][1]) < 1e-5
  ) {
    pts.pop();
  }
  if (pts.length < 3) return null;

  let area2 = 0;
  let minX = Number.POSITIVE_INFINITY;
  let minY = Number.POSITIVE_INFINITY;
  let maxX = Number.NEGATIVE_INFINITY;
  let maxY = Number.NEGATIVE_INFINITY;
  let sumX = 0;
  let sumY = 0;
  let bestEdgeLen = 0;
  let bestEdgeAngle = 0;

  for (let i = 0; i < pts.length; i++) {
    const [x0, y0] = pts[i];
    const [x1, y1] = pts[(i + 1) % pts.length];
    area2 += x0 * y1 - x1 * y0;
    sumX += x0;
    sumY += y0;
    minX = Math.min(minX, x0);
    minY = Math.min(minY, y0);
    maxX = Math.max(maxX, x0);
    maxY = Math.max(maxY, y0);
    const eLen = Math.hypot(x1 - x0, y1 - y0);
    if (eLen > bestEdgeLen + 1e-5) {
      bestEdgeLen = eLen;
      bestEdgeAngle = Math.atan2(y1 - y0, x1 - x0);
    }
  }

  const ccwRing = area2 >= 0 ? pts : [...pts].reverse();
  const cx = sumX / pts.length;
  const cy = sumY / pts.length;

  const cosA = Math.cos(-bestEdgeAngle);
  const sinA = Math.sin(-bestEdgeAngle);
  let uMin = Number.POSITIVE_INFINITY;
  let uMax = Number.NEGATIVE_INFINITY;
  let vMin = Number.POSITIVE_INFINITY;
  let vMax = Number.NEGATIVE_INFINITY;
  let maxR = 0;
  for (const [px, py] of ccwRing) {
    const dx = px - cx;
    const dy = py - cy;
    maxR = Math.max(maxR, Math.hypot(dx, dy));
    const u = dx * cosA - dy * sinA;
    const v = dx * sinA + dy * cosA;
    uMin = Math.min(uMin, u);
    uMax = Math.max(uMax, u);
    vMin = Math.min(vMin, v);
    vMax = Math.max(vMax, v);
  }
  const spanU = Math.max(0.5, uMax - uMin);
  const spanV = Math.max(0.5, vMax - vMin);
  const inferredYawRad = spanU > spanV * 1.08 ? bestEdgeAngle : null;

  return {
    ccwRing,
    cx,
    cy,
    minX,
    minY,
    maxX,
    maxY,
    inferredYawRad,
    orientedLengthM: spanU,
    orientedDepthM: spanV,
    radiusM: Math.max(2.0, maxR),
  };
}

/** Deterministic 32-bit integer hash returning float in [0, 1) (zero Math.random). */
function hashUnitFloat(seed: number, ix: number, iy: number, salt: number): number {
  let h = (seed | 0) ^ Math.imul(ix | 0, 0x27d4eb2d) ^ Math.imul(iy | 0, 0x165667b1) ^ salt;
  h = Math.imul(h ^ (h >>> 15), 0x85ebca6b);
  h = Math.imul(h ^ (h >>> 13), 0xc2b2ae35);
  h = (h ^ (h >>> 16)) >>> 0;
  return h / 4294967296.0;
}

/** Smooth a river LineString with Catmull-Rom interpolation so bends meander naturally. */
function smoothRiverPolyline2D(rawPts: number[][], stepM: number): Array<[number, number]> {
  if (rawPts.length < 2) {
    return rawPts.map((p) => [p[0], p[1]]);
  }
  const out: Array<[number, number]> = [];
  const n = rawPts.length;
  for (let i = 0; i < n - 1; i++) {
    const p0 = rawPts[Math.max(0, i - 1)];
    const p1 = rawPts[i];
    const p2 = rawPts[i + 1];
    const p3 = rawPts[Math.min(n - 1, i + 2)];
    const segLen = Math.hypot(p2[0] - p1[0], p2[1] - p1[1]);
    const steps = Math.max(1, Math.ceil(segLen / stepM));
    for (let s = 0; s < steps; s++) {
      const u = s / steps;
      const u2 = u * u;
      const u3 = u2 * u;
      const x =
        0.5 *
        (2 * p1[0] +
          (-p0[0] + p2[0]) * u +
          (2 * p0[0] - 5 * p1[0] + 4 * p2[0] - p3[0]) * u2 +
          (-p0[0] + 3 * p1[0] - 3 * p2[0] + p3[0]) * u3);
      const y =
        0.5 *
        (2 * p1[1] +
          (-p0[1] + p2[1]) * u +
          (2 * p0[1] - 5 * p1[1] + 4 * p2[1] - p3[1]) * u2 +
          (-p0[1] + 3 * p1[1] - 3 * p2[1] + p3[1]) * u3);
      out.push([x, y]);
    }
  }
  out.push([rawPts[n - 1][0], rawPts[n - 1][1]]);
  return out;
}

interface RiverSegment2D {
  x0: number;
  y0: number;
  x1: number;
  y1: number;
  widthM: number;
  maxDepthM: number;
  bankRadiusM: number;
}

export function buildWorldScene3D(input: SceneBuildInput): WorldScene3D {
  const cfg = input.config ?? DEFAULT_VIEWER_CONFIG;
  const vExag = input.verticalExaggeration ?? cfg.defaultVerticalExaggeration;
  const showMoisture = input.showMoistureOverlay ?? true;
  const showAmbientFlora = input.showAmbientFlora ?? false;
  const prngSeed = input.prngSeed ?? 1;
  const chunkSizeM = input.chunkSizeM;

  const opaque = new MeshAccumulator();
  const water = new MeshAccumulator();
  const pickables: PickableEntity3D[] = [];
  const placedAssets: PlacedSceneAssetSet = {
    buildings: [],
    fields: [],
    trees: [],
    ambientTrees: [],
    people: [],
    livestock: [],
    pastures: [],
    fixtures: [],
    bridges: [],
    barriers: [],
    carts: [],
    rivers: [],
    paths: [],
  };

  const elevLayer = input.layers.find((l) => l.layer.layer_id === "elevation");
  const moistLayer = input.layers.find((l) => l.layer.layer_id === "soil_moisture");

  const archByKey = new Map<string, RegisteredArchetype>();
  for (const a of input.archetypes) {
    archByKey.set(`${a.archetype_id}@${a.archetype_version}`, a);
  }
  const defByKey = new Map<string, DefinitionRecord>();
  for (const d of input.definitions) {
    defByKey.set(`${d.definition_id}@${d.definition_version}`, d);
  }
  const instById = new Map<string, InstanceRecord>();
  for (const inst of input.instances) {
    if (!inst.is_singleton) instById.set(inst.instance_id, inst);
  }

  // Pre-collect world-space surface_water segments so riverbed carving is watertight across chunk edges
  const riverSegments: RiverSegment2D[] = [];
  for (const inst of input.instances) {
    if (inst.is_singleton || !inst.geometry || inst.geometry.geometry_type !== "LineString") {
      continue;
    }
    const arch = archByKey.get(`${inst.archetype_id}@${inst.archetype_version}`);
    if (!arch?.spec.roles?.includes("surface_water")) continue;
    const defn =
      inst.definition_id && inst.definition_version
        ? defByKey.get(`${inst.definition_id}@${inst.definition_version}`)
        : undefined;
    const rawPts = inst.geometry.coordinates as number[][];
    const pts = smoothRiverPolyline2D(rawPts, 6.0);
    const rawWidth = getPlainField(inst, defn, ["channel_width_m", "width_m", "width"]);
    const widthM = typeof rawWidth === "number" && rawWidth > 0 ? rawWidth : cfg.defaultRiverWidthM;
    const maxDepthM = Math.min(cfg.riverBedMaxDepthM, widthM * cfg.riverBedDepthFactor);
    const bankRadiusM = widthM * (0.5 + cfg.riverBankBlendFactor);
    for (let i = 0; i < pts.length - 1; i++) {
      riverSegments.push({
        x0: pts[i][0],
        y0: pts[i][1],
        x1: pts[i + 1][0],
        y1: pts[i + 1][1],
        widthM,
        maxDepthM,
        bankRadiusM,
      });
    }
  }

  /** Presentation-only riverbed depression in raw meters at continuous world coordinates (wx, wy). */
  const riverDepressionRawM = (wx: number, wy: number): number => {
    if (!elevLayer || riverSegments.length === 0) return 0.0;
    let dep = 0.0;
    for (const seg of riverSegments) {
      const d = distPointToSegment2D(wx, wy, seg.x0, seg.y0, seg.x1, seg.y1);
      if (d < seg.bankRadiusM) {
        const profile = 0.5 * (1.0 + Math.cos(Math.PI * (d / seg.bankRadiusM)));
        dep = Math.max(dep, seg.maxDepthM * profile);
      }
    }
    return dep;
  };

  let minX = Number.POSITIVE_INFINITY;
  let minY = Number.POSITIVE_INFINITY;
  let minZ = Number.POSITIVE_INFINITY;
  let maxX = Number.NEGATIVE_INFINITY;
  let maxY = Number.NEGATIVE_INFINITY;
  let maxZ = Number.NEGATIVE_INFINITY;
  const expandBounds = (x: number, y: number, z: number) => {
    if (x < minX) minX = x;
    if (y < minY) minY = y;
    if (z < minZ) minZ = z;
    if (x > maxX) maxX = x;
    if (y > maxY) maxY = y;
    if (z > maxZ) maxZ = z;
  };

  const isKnownTerrain = (xM: number, yM: number): boolean => {
    if (elevLayer) return isLayerKnownAtWorldPoint(elevLayer, chunkSizeM, xM, yM);
    const cx = Math.floor(xM / chunkSizeM);
    const cy = Math.floor(yM / chunkSizeM);
    return input.activeChunks.has(chunkKey(cx, cy));
  };

  const sampleUnmodifiedTerrainZ = (xM: number, yM: number): number | null => {
    const rawElev = sampleLayerAtWorldPoint(elevLayer, chunkSizeM, xM, yM);
    if (rawElev !== null) return rawElev * vExag;
    const cx = Math.floor(xM / chunkSizeM);
    const cy = Math.floor(yM / chunkSizeM);
    if (!elevLayer && input.activeChunks.has(chunkKey(cx, cy))) {
      return 0.0;
    }
    return null;
  };

  const sampleTerrainZ = (xM: number, yM: number): number | null => {
    const baseZ = sampleUnmodifiedTerrainZ(xM, yM);
    if (baseZ === null) return null;
    return baseZ - riverDepressionRawM(xM, yM) * vExag;
  };

  const sampleMoisture = (xM: number, yM: number): number | null =>
    sampleLayerAtWorldPoint(moistLayer, chunkSizeM, xM, yM);

  // 1. Build Chunked Terrain Mesh (seamless cross-chunk stitching, riverbed carving & unknown-cell holes)
  let unknownTerrainCellsSkipped = 0;
  const sortedChunks = [...input.activeChunks].sort();

  const readPresentedElevationCell = (
    baseTile: RasterTileBuffer,
    cx: number,
    cy: number,
    col: number,
    row: number,
    stepM: number,
  ): number | null => {
    const n = baseTile.cellsPerSide;
    let tCx = cx;
    let tCy = cy;
    let tCol = col;
    let tRow = row;
    if (tCol >= n) {
      tCx += 1;
      tCol -= n;
    } else if (tCol < 0) {
      tCx -= 1;
      tCol += n;
    }
    if (tRow >= n) {
      tCy += 1;
      tRow -= n;
    } else if (tRow < 0) {
      tCy -= 1;
      tRow += n;
    }
    const targetTile =
      tCx === cx && tCy === cy ? baseTile : elevLayer?.chunks.get(chunkKey(tCx, tCy));
    if (!targetTile || targetTile.cellsPerSide !== n) return null;
    const idx = tRow * n + tCol;
    if (!targetTile.valid[idx]) return null;
    const wx = (cx * n + col + 0.5) * stepM;
    const wy = (cy * n + row + 0.5) * stepM;
    return targetTile.values[idx] - riverDepressionRawM(wx, wy);
  };

  for (const cKey of sortedChunks) {
    const [cx, cy] = parseChunkKey(cKey);
    const xOrigin = cx * chunkSizeM;
    const yOrigin = cy * chunkSizeM;
    expandBounds(xOrigin, yOrigin, 0);
    expandBounds(xOrigin + chunkSizeM, yOrigin + chunkSizeM, 0);

    const elevTile = elevLayer?.chunks.get(cKey);
    if (!elevTile) {
      if (!elevLayer) {
        opaque.pushQuadFlat(
          [xOrigin, yOrigin, 0],
          [xOrigin + chunkSizeM, yOrigin, 0],
          [xOrigin + chunkSizeM, yOrigin + chunkSizeM, 0],
          [xOrigin, yOrigin + chunkSizeM, 0],
          cfg.unchartedGridColor,
        );
      }
      continue;
    }

    const n = elevTile.cellsPerSide;
    const stepM = chunkSizeM / n;

    const vertIndices = new Int32Array(n * n).fill(-1);
    const cellPositions: Array<Vec3 | null> = new Array(n * n).fill(null);
    const cellRawElevs = new Float32Array(n * n);
    const cellCarvedElevs = new Float32Array(n * n);

    for (let r = 0; r < n; r++) {
      for (let c = 0; c < n; c++) {
        const idx = r * n + c;
        if (!elevTile.valid[idx]) {
          unknownTerrainCellsSkipped++;
          continue;
        }
        const rawE = elevTile.values[idx];
        const wx = xOrigin + (c + 0.5) * stepM;
        const wy = yOrigin + (r + 0.5) * stepM;
        const carvedE = rawE - riverDepressionRawM(wx, wy);
        const wz = carvedE * vExag;
        cellPositions[idx] = [wx, wy, wz];
        cellRawElevs[idx] = rawE;
        cellCarvedElevs[idx] = carvedE;
        expandBounds(wx, wy, wz);
      }
    }

    const computeVertexNormal = (c: number, r: number, centerCarvedE: number): Vec3 => {
      const eL = readPresentedElevationCell(elevTile, cx, cy, c - 1, r, stepM) ?? centerCarvedE;
      const eR = readPresentedElevationCell(elevTile, cx, cy, c + 1, r, stepM) ?? centerCarvedE;
      const eD = readPresentedElevationCell(elevTile, cx, cy, c, r - 1, stepM) ?? centerCarvedE;
      const eU = readPresentedElevationCell(elevTile, cx, cy, c, r + 1, stepM) ?? centerCarvedE;
      const dzdx = ((eR - eL) * vExag) / (2.0 * stepM);
      const dzdy = ((eU - eD) * vExag) / (2.0 * stepM);
      return normalize3([-dzdx, -dzdy, 1.0]);
    };

    const ensureCellVertex = (c: number, r: number): number => {
      if (c >= 0 && c < n && r >= 0 && r < n) {
        const idx = r * n + c;
        if (vertIndices[idx] !== -1) return vertIndices[idx];
        const pos = cellPositions[idx];
        if (!pos) return -1;
        const rawE = cellRawElevs[idx];
        const carvedE = cellCarvedElevs[idx];
        const moist = sampleLayerAtWorldPoint(moistLayer, chunkSizeM, pos[0], pos[1]);
        const col = terrainSurfaceColor(rawE, moist, showMoisture);
        const norm = computeVertexNormal(c, r, carvedE);
        const vIdx = opaque.pushVertex(pos, norm, col);
        vertIndices[idx] = vIdx;
        return vIdx;
      }
      const carvedE = readPresentedElevationCell(elevTile, cx, cy, c, r, stepM);
      if (carvedE === null) return -1;
      const wx = xOrigin + (c + 0.5) * stepM;
      const wy = yOrigin + (r + 0.5) * stepM;
      const rawE = carvedE + riverDepressionRawM(wx, wy);
      const wz = carvedE * vExag;
      const moist = sampleLayerAtWorldPoint(moistLayer, chunkSizeM, wx, wy);
      const col = terrainSurfaceColor(rawE, moist, showMoisture);
      const norm = computeVertexNormal(c, r, carvedE);
      return opaque.pushVertex([wx, wy, wz], norm, col);
    };

    for (let r = 0; r < n; r++) {
      for (let c = 0; c < n; c++) {
        const v00 = ensureCellVertex(c, r);
        const v10 = ensureCellVertex(c + 1, r);
        const v11 = ensureCellVertex(c + 1, r + 1);
        const v01 = ensureCellVertex(c, r + 1);
        if (v00 !== -1 && v10 !== -1 && v11 !== -1 && v01 !== -1) {
          opaque.pushTri(v00, v10, v11);
          opaque.pushTri(v00, v11, v01);
        }
      }
    }
  }

  const terrainTriangles = opaque.triangleCount;

  // Pre-compute spatial anchors & exclusion footprints for buildings and fields
  interface SpatialAnchorInfo {
    instanceId: string;
    name: string;
    cx: number;
    cy: number;
    radiusM: number;
    ring: Array<[number, number]> | null;
    isBuilding: boolean;
    minX?: number;
    minY?: number;
    maxX?: number;
    maxY?: number;
  }
  const buildingAnchors = new Map<string, SpatialAnchorInfo>();
  const fieldAnchors: SpatialAnchorInfo[] = [];
  const fieldAnchorById = new Map<string, SpatialAnchorInfo>();
  const pastureAnchorById = new Map<string, SpatialAnchorInfo>();
  const exclusionZones: SpatialAnchorInfo[] = [];

  // Client-side pastoral entity classifiers (ADR-006: read only plain fields / archetype IDs, zero engine semantics)
  const detectLivestockSpecies = (
    inst: InstanceRecord,
    defn: DefinitionRecord | undefined,
  ): LivestockSpeciesKind | null => {
    const raw = [
      getPlainField(inst, defn, ["species", "animal_species", "livestock_kind", "animal_kind"]),
      defn?.name,
      inst.archetype_id,
    ]
      .filter((v): v is string => typeof v === "string")
      .join(" ")
      .toLowerCase();
    if (/\b(cow|cattle|ox|oxen|bull|calf|heifer|buffalo|zebu)\b/.test(raw)) return "cow";
    if (/\b(goat|billy|nanny|kid)\b/.test(raw)) return "goat";
    if (/\b(horse|mare|stallion|pony|foal|steed|draft_horse)\b/.test(raw)) return "horse";
    return null;
  };

  const isPastureEntity = (inst: InstanceRecord, defn: DefinitionRecord | undefined): boolean => {
    if (inst.geometry?.geometry_type !== "Polygon") return false;
    const raw = [
      inst.archetype_id,
      defn?.name,
      getPlainField(inst, defn, ["parcel_kind", "land_use", "pasture_kind", "enclosure_style"]),
    ]
      .filter((v): v is string => typeof v === "string")
      .join(" ")
      .toLowerCase();
    return /\b(pasture|paddock|meadow|pen|enclosure|corral|grazing)\b/.test(raw);
  };

  const detectFixtureKind = (
    inst: InstanceRecord,
    defn: DefinitionRecord | undefined,
  ): "well" | "water_trough" | "haystack" | null => {
    const raw = [
      getPlainField(inst, defn, ["fixture_kind", "structure_kind", "building_kind", "kind"]),
      defn?.name,
      inst.archetype_id,
    ]
      .filter((v): v is string => typeof v === "string")
      .join(" ")
      .toLowerCase();
    if (/\b(well|water_well|village_well)\b/.test(raw)) return "well";
    if (/\b(trough|water_trough|drinking_trough)\b/.test(raw)) return "water_trough";
    if (/\b(haystack|hay_stack|hay_bale|hayrick)\b/.test(raw)) return "haystack";
    return null;
  };

  const isBridgeEntity = (inst: InstanceRecord, defn: DefinitionRecord | undefined): boolean => {
    const gtype = inst.geometry?.geometry_type;
    if (gtype !== "LineString" && gtype !== "Polygon") return false;
    const raw = [
      inst.archetype_id,
      defn?.name,
      getPlainField(inst, defn, ["structure_kind", "building_kind", "bridge_kind"]),
    ]
      .filter((v): v is string => typeof v === "string")
      .join(" ")
      .toLowerCase();
    return /\b(bridge|footbridge)\b/.test(raw);
  };

  const detectBarrierKind = (
    inst: InstanceRecord,
    defn: DefinitionRecord | undefined,
  ): "split_rail" | "stone_wall" | null => {
    if (inst.geometry?.geometry_type !== "LineString") return null;
    const raw = [
      inst.archetype_id,
      defn?.name,
      getPlainField(inst, defn, ["barrier_kind", "fence_kind", "enclosure_style", "structure_kind"]),
    ]
      .filter((v): v is string => typeof v === "string")
      .join(" ")
      .toLowerCase();
    if (!/\b(fence|wall|barrier|split_rail|stone_wall|hedge|paddock_fence)\b/.test(raw)) return null;
    return raw.includes("stone") || raw.includes("wall") ? "stone_wall" : "split_rail";
  };

  const isPathEntity = (inst: InstanceRecord, defn: DefinitionRecord | undefined): boolean => {
    if (inst.geometry?.geometry_type !== "LineString") return false;
    const raw = [
      inst.archetype_id,
      defn?.name,
      getPlainField(inst, defn, ["path_kind", "road_kind", "structure_kind"]),
    ]
      .filter((v): v is string => typeof v === "string")
      .join(" ")
      .toLowerCase();
    return /\b(path|lane|footpath|road|track|trail)\b/.test(raw);
  };

  let authoredPathCount = 0;

  for (const inst of input.instances) {
    if (inst.is_singleton || !inst.geometry) continue;
    const arch = archByKey.get(`${inst.archetype_id}@${inst.archetype_version}`);
    const defn =
      inst.definition_id && inst.definition_version
        ? defByKey.get(`${inst.definition_id}@${inst.definition_version}`)
        : undefined;
    const roles = new Set(arch?.spec.roles ?? []);
    if (roles.has("surface_water") || roles.has("inhabitant")) continue;

    // Collect authored paths upfront so buildings, pastures & gates can align to them
    if (isPathEntity(inst, defn)) {
      const pts = inst.geometry.coordinates as number[][];
      if (pts.length >= 2) {
        const rawW = getPlainField(inst, defn, ["width_m", "width"]);
        const surfRaw = String(
          getPlainField(inst, defn, ["surface", "path_surface", "material"]) ?? "cobble",
        ).toLowerCase();
        const surface: "cobble" | "dirt" =
          surfRaw.includes("dirt") || surfRaw.includes("earth") || surfRaw.includes("track")
            ? "dirt"
            : "cobble";
        const widthM =
          typeof rawW === "number" && rawW > 0.3 ? rawW : surface === "cobble" ? 2.4 : 1.65;
        const pts3D: Vec3[] = pts.map((p) => [p[0], p[1], sampleTerrainZ(p[0], p[1]) ?? 0]);
        placedAssets.paths.push({
          id: inst.instance_id,
          points: pts3D,
          widthM,
          surface,
          isAuthoritative: true,
        });
        authoredPathCount++;
        let minX = Number.POSITIVE_INFINITY;
        let minY = Number.POSITIVE_INFINITY;
        let maxX = Number.NEGATIVE_INFINITY;
        let maxY = Number.NEGATIVE_INFINITY;
        for (const p of pts3D) {
          minX = Math.min(minX, p[0]);
          minY = Math.min(minY, p[1]);
          maxX = Math.max(maxX, p[0]);
          maxY = Math.max(maxY, p[1]);
        }
        const mid = pts3D[Math.floor(pts3D.length / 2)];
        pickables.push({
          instanceId: inst.instance_id,
          name: inst.name,
          archetypeId: inst.archetype_id,
          visualKind: "path",
          bounds: { min: [minX - widthM * 0.5, minY - widthM * 0.5, mid[2] - 0.2], max: [maxX + widthM * 0.5, maxY + widthM * 0.5, mid[2] + 0.5] },
          labelAnchor: [mid[0], mid[1], mid[2] + 0.9],
          subtitle: `${surface === "cobble" ? "Cobbled lane" : "Dirt footpath"} (${widthM.toFixed(1)} m)`,
          storageRatio: null,
          growthProgress: null,
          placementKind: "authored",
          placementNote: null,
        });
      }
      continue;
    }

    const isLivestock = detectLivestockSpecies(inst, defn) !== null;
    const isPasture = isPastureEntity(inst, defn);
    const isFixture = detectFixtureKind(inst, defn) !== null;
    const isBridge = isBridgeEntity(inst, defn);
    const isBarrier = detectBarrierKind(inst, defn) !== null;

    const powerVal = getFieldBySemantic(arch, inst, defn, "power_source");
    const isEquip =
      powerVal !== undefined ||
      inst.archetype_id.includes("cart") ||
      inst.archetype_id.includes("tool");
    const isBuilding =
      !roles.has("habitat_species") &&
      !isEquip &&
      !isLivestock &&
      !isPasture &&
      !isFixture &&
      !isBridge &&
      !isBarrier;

    if (inst.geometry.geometry_type === "Polygon") {
      const poly = analyzePolygonFootprint(inst.geometry.coordinates);
      if (poly) {
        const info: SpatialAnchorInfo = {
          instanceId: inst.instance_id,
          name: inst.name,
          cx: poly.cx,
          cy: poly.cy,
          radiusM: poly.radiusM,
          ring: poly.ccwRing,
          isBuilding,
          minX: poly.minX,
          minY: poly.minY,
          maxX: poly.maxX,
          maxY: poly.maxY,
        };
        exclusionZones.push(info);
        if (isBuilding) buildingAnchors.set(inst.instance_id, info);
        else if (isPasture) pastureAnchorById.set(inst.instance_id, info);
        else if (roles.has("habitat_species")) {
          fieldAnchors.push(info);
          fieldAnchorById.set(inst.instance_id, info);
        }
      }
    } else if (inst.geometry.geometry_type === "Point") {
      const [px, py] = inst.geometry.coordinates as [number, number];
      const info: SpatialAnchorInfo = {
        instanceId: inst.instance_id,
        name: inst.name,
        cx: px,
        cy: py,
        radiusM: roles.has("habitat_species")
          ? cfg.plants.wildTreeCrownRadiusM
          : isEquip || isFixture || isLivestock
            ? 2.2
            : 5.2,
        ring: null,
        isBuilding,
      };
      exclusionZones.push(info);
      if (isBuilding) buildingAnchors.set(inst.instance_id, info);
    }
  }

  // Build deterministic client-side cobbled village path splines connecting settlement buildings
  const bList = [...buildingAnchors.values()];
  let spineOriginX = chunkSizeM * 0.3;
  let spineOriginY = chunkSizeM * 0.35;
  let spineDirX = 0.0;
  let spineDirY = 1.0;

  if (bList.length >= 1) {
    let mx = 0;
    let my = 0;
    for (const b of bList) {
      mx += b.cx;
      my += b.cy;
    }
    mx /= bList.length;
    my /= bList.length;
    spineOriginX = mx;
    spineOriginY = my;

    if (bList.length >= 2) {
      let cxx = 0;
      let cxy = 0;
      let cyy = 0;
      for (const b of bList) {
        const dx = b.cx - mx;
        const dy = b.cy - my;
        cxx += dx * dx;
        cxy += dx * dy;
        cyy += dy * dy;
      }
      const trace = cxx + cyy;
      const det = cxx * cyy - cxy * cxy;
      const lambda1 = 0.5 * trace + Math.sqrt(Math.max(0, 0.25 * trace * trace - det));
      let ux = cxy;
      let uy = lambda1 - cxx;
      if (Math.hypot(ux, uy) < 1e-5) {
        ux = cxx >= cyy ? 1.0 : 0.0;
        uy = cxx >= cyy ? 0.0 : 1.0;
      } else {
        const l = Math.hypot(ux, uy);
        ux /= l;
        uy /= l;
      }
      // Prefer canonical northward (+Y) or eastward (+X) path progression
      if (uy < -0.15 || (Math.abs(uy) <= 0.15 && ux < 0)) {
        ux = -ux;
        uy = -uy;
      }
      spineDirX = ux;
      spineDirY = uy;

      const perpX = -spineDirY;
      const perpY = spineDirX;
      const projected = bList
        .map((b) => ({
          b,
          s: (b.cx - mx) * spineDirX + (b.cy - my) * spineDirY,
          t: (b.cx - mx) * perpX + (b.cy - my) * perpY,
        }))
        .sort((a, b) => a.s - b.s);

      // Cluster buildings within 18m along spine into street stations
      const stations: Array<typeof projected> = [];
      for (const item of projected) {
        const last = stations[stations.length - 1];
        if (!last || item.s - last[last.length - 1].s > 18.0) {
          stations.push([item]);
        } else {
          last.push(item);
        }
      }

      const rawSpine2D: Array<[number, number]> = [];
      const firstS = stations[0][0].s;
      // Entry tail 24m before first building station with gentle organic curve
      rawSpine2D.push([
        mx + (firstS - 24.0) * spineDirX - 1.6 * perpX,
        my + (firstS - 24.0) * spineDirY - 1.6 * perpY,
      ]);
      rawSpine2D.push([
        mx + (firstS - 11.0) * spineDirX + 0.9 * perpX,
        my + (firstS - 11.0) * spineDirY + 0.9 * perpY,
      ]);

      for (let si = 0; si < stations.length; si++) {
        const grp = stations[si];
        const meanS = grp.reduce((acc, g) => acc + g.s, 0) / grp.length;
        let targetT = 0.0;
        let targetS = meanS;
        if (grp.length >= 2) {
          targetT = grp.reduce((acc, g) => acc + g.t, 0) / grp.length;
        } else {
          const only = grp[0];
          if (si === stations.length - 1 && stations.length >= 2) {
            // Stop right in front of the terminal landmark (e.g. schoolhouse steps)
            targetT = only.t;
            targetS = only.s - (only.b.radiusM + 3.2);
          } else {
            // Pass alongside single building toward spine centerline rather than through walls
            const signToCenter = only.t >= 0 ? -1 : 1;
            targetT = only.t + signToCenter * (only.b.radiusM + 4.2);
          }
        }
        const meander = (si % 2 === 0 ? 1 : -1) * 1.1;
        rawSpine2D.push([
          mx + targetS * spineDirX + (targetT + meander) * perpX,
          my + targetS * spineDirY + (targetT + meander) * perpY,
        ]);
      }

      // Push any waypoint that lands inside a building footprint out to its street-facing margin
      const pushOutOfBuildings = (wx: number, wy: number): [number, number] => {
        let px = wx;
        let py = wy;
        for (const b of bList) {
          const dx = px - b.cx;
          const dy = py - b.cy;
          const dist = Math.hypot(dx, dy);
          const minClear = b.radiusM + 2.4;
          if (dist < minClear) {
            const nx = dist > 1e-3 ? dx / dist : perpX;
            const ny = dist > 1e-3 ? dy / dist : perpY;
            px = b.cx + nx * minClear;
            py = b.cy + ny * minClear;
          }
        }
        return [px, py];
      };

      if (authoredPathCount === 0) {
        const spinePts3D: Vec3[] = rawSpine2D.map(([wx, wy]) => {
          const [cx2, cy2] = pushOutOfBuildings(wx, wy);
          return [cx2, cy2, sampleTerrainZ(cx2, cy2) ?? 0];
        });
        placedAssets.paths.push({
          id: "village_main_lane",
          points: spinePts3D,
          widthM: 2.5,
          surface: "cobble",
          isAuthoritative: false,
        });

        // Optional field/river spur path from mid-village toward nearest floodplain field
        const nearField = fieldAnchors
          .filter((f) => Math.hypot(f.cx - mx, f.cy - my) < 95.0)
          .sort((a, b) => Math.hypot(a.cx - mx, a.cy - my) - Math.hypot(b.cx - mx, b.cy - my))[0];
        if (nearField && spinePts3D.length >= 3) {
          const midPt = spinePts3D[Math.min(2, spinePts3D.length - 1)];
          const dx = nearField.cx - midPt[0];
          const dy = nearField.cy - midPt[1];
          const len = Math.hypot(dx, dy);
          if (len > nearField.radiusM + 8.0) {
            const endDist = len - (nearField.radiusM + 2.5);
            const ex2 = midPt[0] + (dx / len) * endDist;
            const ey2 = midPt[1] + (dy / len) * endDist;
            const mx2 = 0.5 * (midPt[0] + ex2) - (dy / len) * 2.2;
            const my2 = 0.5 * (midPt[1] + ey2) + (dx / len) * 2.2;
            const [cmx, cmy] = pushOutOfBuildings(mx2, my2);
            placedAssets.paths.push({
              id: "village_field_spur",
              points: [
                [midPt[0], midPt[1], midPt[2]],
                [cmx, cmy, sampleTerrainZ(cmx, cmy) ?? 0],
                [ex2, ey2, sampleTerrainZ(ex2, ey2) ?? 0],
              ],
              widthM: 1.7,
              surface: "dirt",
              isAuthoritative: false,
            });
          }
        }
      }
    }
  }

  const mainLanePts = placedAssets.paths[0]?.points ?? [];
  const resolveStreetFacingDir = (bx: number, by: number, fallbackYawRad: number): [number, number] => {
    if (mainLanePts.length >= 2) {
      let bestDist = Number.POSITIVE_INFINITY;
      let bestQx = bx + Math.cos(fallbackYawRad);
      let bestQy = by + Math.sin(fallbackYawRad);
      for (let i = 0; i < mainLanePts.length - 1; i++) {
        const [qx, qy, d] = closestPointOnSegment2D(
          bx,
          by,
          mainLanePts[i][0],
          mainLanePts[i][1],
          mainLanePts[i + 1][0],
          mainLanePts[i + 1][1],
        );
        if (d < bestDist) {
          bestDist = d;
          bestQx = qx;
          bestQy = qy;
        }
      }
      const dx = bestQx - bx;
      const dy = bestQy - by;
      const len = Math.hypot(dx, dy);
      if (len > 0.5) {
        // Snap cleanly to the building's nearest cardinal/orthogonal wall normal if axis-aligned
        const cardinals: Array<[number, number]> = [
          [1, 0],
          [-1, 0],
          [0, 1],
          [0, -1],
        ];
        const ux = dx / len;
        const uy = dy / len;
        let bestCard = cardinals[0];
        let bestDot = -2;
        for (const c of cardinals) {
          const dot = ux * c[0] + uy * c[1];
          if (dot > bestDot) {
            bestDot = dot;
            bestCard = c;
          }
        }
        return bestDot > 0.82 ? bestCard : [ux, uy];
      }
    }
    return [Math.cos(fallbackYawRad), Math.sin(fallbackYawRad)];
  };

  // Pre-resolve direct or 1-hop (member_of -> lives_in / cultivates) & school (attends / teaches_at) links
  const activeRels = (input.relationships ?? []).filter(
    (r) => !r.is_deleted && r.source_kind === "instance" && r.target_kind === "instance",
  );
  const directLivesIn = new Map<string, string[]>();
  const memberOfGroups = new Map<string, string[]>();
  const directAttends = new Map<string, string[]>();
  const directCultivates = new Map<string, string[]>();
  for (const r of activeRels) {
    const srcInst = instById.get(r.source_id);
    const srcArch = srcInst
      ? archByKey.get(`${srcInst.archetype_id}@${srcInst.archetype_version}`)
      : undefined;
    const relSem = srcArch?.spec.relationships?.find((rs) => rs.name === r.rel_type)?.semantics;
    if (r.rel_type === "lives_in") {
      const cur = directLivesIn.get(r.source_id) ?? [];
      cur.push(r.target_id);
      directLivesIn.set(r.source_id, cur);
    } else if (relSem === "member_of" || r.rel_type === "member_of") {
      const cur = memberOfGroups.get(r.source_id) ?? [];
      cur.push(r.target_id);
      memberOfGroups.set(r.source_id, cur);
    } else if (r.rel_type === "attends" || r.rel_type === "teaches_at") {
      const cur = directAttends.get(r.source_id) ?? [];
      cur.push(r.target_id);
      directAttends.set(r.source_id, cur);
    } else if (relSem === "cultivates" || r.rel_type === "cultivates") {
      const cur = directCultivates.get(r.source_id) ?? [];
      cur.push(r.target_id);
      directCultivates.set(r.source_id, cur);
    }
  }

  const resolveInhabitantDwelling = (inhabitantId: string): SpatialAnchorInfo | null => {
    const directTargets = [...(directLivesIn.get(inhabitantId) ?? [])].sort();
    for (const tid of directTargets) {
      const b = buildingAnchors.get(tid);
      if (b) return b;
    }
    const groups = [...(memberOfGroups.get(inhabitantId) ?? [])].sort();
    for (const gid of groups) {
      const groupDwellings = [...(directLivesIn.get(gid) ?? [])].sort();
      for (const tid of groupDwellings) {
        const b = buildingAnchors.get(tid);
        if (b) return b;
      }
    }
    return null;
  };

  const dwellingResidents = new Map<string, string[]>();
  const fallbackResidents: string[] = [];
  for (const inst of input.instances) {
    if (inst.is_singleton || inst.geometry) continue;
    const arch = archByKey.get(`${inst.archetype_id}@${inst.archetype_version}`);
    if (!arch?.spec.roles?.includes("inhabitant")) continue;
    const dwelling = resolveInhabitantDwelling(inst.instance_id);
    if (dwelling) {
      const list = dwellingResidents.get(dwelling.instanceId) ?? [];
      list.push(inst.instance_id);
      dwellingResidents.set(dwelling.instanceId, list);
    } else {
      fallbackResidents.push(inst.instance_id);
    }
  }
  for (const list of dwellingResidents.values()) list.sort();
  fallbackResidents.sort();

  let fallbackAnchorX = spineOriginX;
  let fallbackAnchorY = spineOriginY;
  if (bList.length === 0 && sortedChunks.length > 0) {
    const [fcx, fcy] = parseChunkKey(sortedChunks[0]);
    fallbackAnchorX = (fcx + 0.5) * chunkSizeM;
    fallbackAnchorY = (fcy + 0.5) * chunkSizeM;
  }

  const pointClusters = new Map<string, string[]>();
  for (const inst of input.instances) {
    if (inst.is_singleton || !inst.geometry || inst.geometry.geometry_type !== "Point") continue;
    const coords = inst.geometry.coordinates as [number, number];
    const key = `${coords[0].toFixed(2)},${coords[1].toFixed(2)}`;
    const list = pointClusters.get(key) ?? [];
    list.push(inst.instance_id);
    pointClusters.set(key, list);
  }
  for (const list of pointClusters.values()) list.sort();

  // Map building ID -> street-facing direction so villagers gather in front of their dwelling door
  const buildingFrontDirs = new Map<string, [number, number]>();
  for (const b of bList) {
    buildingFrontDirs.set(b.instanceId, resolveStreetFacingDir(b.cx, b.cy, -Math.PI * 0.5));
  }

  // 2. Build 3D Shapes & Structured Asset Placements for World Entities
  for (const inst of input.instances) {
    if (inst.is_singleton) continue;
    const arch = archByKey.get(`${inst.archetype_id}@${inst.archetype_version}`);
    const defn =
      inst.definition_id && inst.definition_version
        ? defByKey.get(`${inst.definition_id}@${inst.definition_version}`)
        : undefined;
    const roles = new Set(arch?.spec.roles ?? []);
    const entSeed = (stringSeed(inst.instance_id) ^ (prngSeed >>> 0)) >>> 0;

    // --- D1. INHABITANTS ---
    if (roles.has("inhabitant")) {
      let ix = 0;
      let iy = 0;
      let faceDir: [number, number] = [0, -1];
      let placementKind: PlacementKind3D = "authored";
      let placementNote: string | null = "Authored world coordinates";

      if (inst.geometry && inst.geometry.geometry_type === "Point") {
        const coords = inst.geometry.coordinates as [number, number];
        ix = coords[0];
        iy = coords[1];
        const clusterKey = `${ix.toFixed(2)},${iy.toFixed(2)}`;
        const peers = pointClusters.get(clusterKey);
        if (peers && peers.length > 1) {
          const idx = peers.indexOf(inst.instance_id);
          if (idx > 0) {
            const r = cfg.inhabitants.coLocatedClusterSpacingM * Math.sqrt(idx);
            const theta = idx * 2.39996323;
            ix += r * Math.cos(theta);
            iy += r * Math.sin(theta);
          }
        }
        faceDir = resolveStreetFacingDir(ix, iy, -Math.PI * 0.5);
      } else if (!inst.geometry) {
        const dwelling = resolveInhabitantDwelling(inst.instance_id);
        if (dwelling) {
          const peers = dwellingResidents.get(dwelling.instanceId) ?? [inst.instance_id];
          const idx = Math.max(0, peers.indexOf(inst.instance_id));
          const count = Math.max(1, peers.length);
          const fDir = buildingFrontDirs.get(dwelling.instanceId) ?? [1, 0];
          const latDir: [number, number] = [-fDir[1], fDir[0]];
          // Sit close to the cottage doorstep/garden edge (clear of the central cobbled street)
          const wallHalfDepth = Math.max(2.6, dwelling.radiusM * 0.62);
          const forwardDist = wallHalfDepth + 1.45 + (idx % 2) * 0.85;
          const latSpan = Math.min(6.4, Math.max(1.8, (count - 1) * 2.1));
          const latOffset =
            count === 1 ? 1.1 : -0.5 * latSpan + (idx / (count - 1)) * latSpan;
          ix = dwelling.cx + fDir[0] * forwardDist + latDir[0] * latOffset;
          iy = dwelling.cy + fDir[1] * forwardDist + latDir[1] * latOffset;
          // Angle toward the street & approaching lane (-spineDir) so faces, hats & baskets are visible
          const towardStreetX = fDir[0] * 0.62 - spineDirX * 0.65 + (idx % 2 === 0 ? 0.25 : -0.25) * latDir[0];
          const towardStreetY = fDir[1] * 0.62 - spineDirY * 0.65 + (idx % 2 === 0 ? 0.25 : -0.25) * latDir[1];
          const fLen = Math.max(1e-4, Math.hypot(towardStreetX, towardStreetY));
          faceDir = [towardStreetX / fLen, towardStreetY / fLen];
          placementKind = "illustrative_dwelling";
          placementNote = `Illustrative placement near ${dwelling.name} — not evidence of current physical location`;
        } else {
          const idx = Math.max(0, fallbackResidents.indexOf(inst.instance_id));
          const r = 4.0 + cfg.inhabitants.coLocatedClusterSpacingM * Math.sqrt(idx);
          const theta = idx * 2.39996323;
          ix = fallbackAnchorX + r * Math.cos(theta);
          iy = fallbackAnchorY + r * Math.sin(theta);
          placementKind = "illustrative_fallback";
          placementNote =
            "Illustrative fallback placement (no authored coordinates or resolved dwelling)";
        }
      } else {
        continue;
      }

      const iz = sampleTerrainZ(ix, iy) ?? 0;
      const rawAge = getFieldBySemantic(arch, inst, defn, "inhabitant_age");
      const ageYr = typeof rawAge === "number" ? Math.max(0, rawAge) : 25.0;
      const ageFactor = clamp(ageYr / cfg.inhabitants.adultScaleAgeYr, 0.48, 1.0);
      const totalH =
        cfg.inhabitants.minHeightM +
        ageFactor * (cfg.inhabitants.maxHeightM - cfg.inhabitants.minHeightM);
      const bodyH = totalH * 0.72;
      const headS = totalH * 0.26;

      const huePick = entSeed % 4;
      const tunics: RGBA[] = [
        [0.76, 0.42, 0.26, 1.0],
        [0.29, 0.53, 0.66, 1.0],
        [0.64, 0.56, 0.28, 1.0],
        [0.44, 0.58, 0.38, 1.0],
      ];
      opaque.pushBox(ix, iy, iz, 0.58, 0.42, bodyH, tunics[huePick]);
      opaque.pushBox(ix, iy, iz + bodyH + 0.03, headS, headS, headS, [0.84, 0.67, 0.52, 1.0]);
      expandBounds(ix, iy, iz + totalH);

      const resolvedDwelling = resolveInhabitantDwelling(inst.instance_id);
      const resolvedGroups = [...(memberOfGroups.get(inst.instance_id) ?? [])].sort();
      const householdId = resolvedGroups[0] ?? null;

      // Resolve read-only daytime routine destination (attends/teaches_at -> school; cultivates -> field)
      let routineTarget: PersonRoutineTarget | null = null;
      const schoolTargets = [...(directAttends.get(inst.instance_id) ?? [])].sort();
      for (const sid of schoolTargets) {
        const sch = buildingAnchors.get(sid);
        if (sch) {
          const sf = buildingFrontDirs.get(sch.instanceId) ?? [0, -1];
          const yardDist = sch.radiusM + 2.4;
          routineTarget = {
            kind: "school",
            targetId: sch.instanceId,
            x: sch.cx + sf[0] * yardDist,
            y: sch.cy + sf[1] * yardDist,
            radiusM: 4.5,
          };
          break;
        }
      }
      if (!routineTarget && ageYr >= 13) {
        const candFields: string[] = [...(directCultivates.get(inst.instance_id) ?? [])];
        for (const gid of resolvedGroups) {
          candFields.push(...(directCultivates.get(gid) ?? []));
        }
        candFields.sort();
        for (const fid of candFields) {
          const fld = fieldAnchorById.get(fid);
          if (fld) {
            routineTarget = {
              kind: "field",
              targetId: fld.instanceId,
              x: fld.cx,
              y: fld.cy,
              radiusM: fld.radiusM,
              minX: fld.minX,
              minY: fld.minY,
              maxX: fld.maxX,
              maxY: fld.maxY,
            };
            break;
          }
        }
      }

      placedAssets.people.push({
        instanceId: inst.instance_id,
        name: inst.name,
        x: ix,
        y: iy,
        z: iz,
        faceDir,
        ageYears: ageYr,
        heightScale: totalH / 1.78,
        placementKind,
        placementNote,
        dwellingId: resolvedDwelling?.instanceId ?? null,
        householdId,
        routineTarget,
        seed: entSeed,
      });

      pickables.push({
        instanceId: inst.instance_id,
        name: inst.name,
        archetypeId: inst.archetype_id,
        visualKind: "inhabitant",
        bounds: {
          min: [ix - 0.55, iy - 0.55, iz],
          max: [ix + 0.55, iy + 0.55, iz + totalH + 0.25],
        },
        labelAnchor: [ix, iy, iz + totalH + 0.55],
        subtitle: `Age ${ageYr.toFixed(1)} yr`,
        storageRatio: null,
        growthProgress: null,
        placementKind,
        placementNote,
      });
      continue;
    }

    // --- D2. LIVESTOCK (Authoritative Cows, Goats, Horses) ---
    const livestockSpecies = detectLivestockSpecies(inst, defn);
    if (livestockSpecies) {
      // Find linked pasture via relationships (kept_at / grazes_in / located_in)
      let linkedPasture: SpatialAnchorInfo | null = null;
      for (const rel of input.relationships ?? []) {
        if (rel.source_id === inst.instance_id && pastureAnchorById.has(rel.target_id)) {
          linkedPasture = pastureAnchorById.get(rel.target_id) ?? null;
          break;
        }
        if (rel.target_id === inst.instance_id && pastureAnchorById.has(rel.source_id)) {
          linkedPasture = pastureAnchorById.get(rel.source_id) ?? null;
          break;
        }
      }

      let lx = 0;
      let ly = 0;
      let placementKind: PlacementKind3D = "authored";
      let placementNote: string | null = null;

      if (inst.geometry && inst.geometry.geometry_type === "Point") {
        const coords = inst.geometry.coordinates as [number, number];
        lx = coords[0];
        ly = coords[1];
      } else if (linkedPasture) {
        const angle = ((entSeed >>> 0) % 360) * (Math.PI / 180);
        const rad = Math.min(linkedPasture.radiusM * 0.52, 2.0 + (((entSeed >>> 8) % 100) / 100) * (linkedPasture.radiusM * 0.45));
        lx = linkedPasture.cx + Math.cos(angle) * rad;
        ly = linkedPasture.cy + Math.sin(angle) * rad;
        placementKind = "illustrative_dwelling";
        placementNote = `Placed inside linked pasture ${linkedPasture.name}`;
      } else {
        continue;
      }

      const lz = sampleTerrainZ(lx, ly) ?? 0;
      const rawAge = getPlainField(inst, defn, ["age_years", "age"]);
      const ageYr = typeof rawAge === "number" && rawAge >= 0 ? rawAge : 4.0;
      const scale = clamp(0.65 + (ageYr / 3.0) * 0.35, 0.65, 1.08);
      const rawCoat = getPlainField(inst, defn, ["coat_color", "color", "coat"]);
      const coatColor = typeof rawCoat === "string" && rawCoat.trim() ? rawCoat.trim() : null;
      const rawYaw = getPlainField(inst, defn, ["orientation_deg", "yaw_deg"]);
      const yaw =
        typeof rawYaw === "number" && Number.isFinite(rawYaw)
          ? (rawYaw * Math.PI) / 180
          : (((entSeed >>> 4) % 360) * Math.PI) / 180;
      const faceDir: [number, number] = [Math.cos(yaw), Math.sin(yaw)];

      const approxH = livestockSpecies === "horse" ? 1.85 * scale : livestockSpecies === "cow" ? 1.45 * scale : 0.95 * scale;
      const approxR = livestockSpecies === "goat" ? 0.65 : 1.15;
      expandBounds(lx, ly, lz + approxH);

      placedAssets.livestock.push({
        instanceId: inst.instance_id,
        name: inst.name,
        species: livestockSpecies,
        x: lx,
        y: ly,
        z: lz,
        faceDir,
        ageYears: ageYr,
        scale,
        coatColor,
        pastureId: linkedPasture?.instanceId ?? null,
        placementKind,
        placementNote,
        seed: entSeed,
      });

      const speciesLabel =
        livestockSpecies === "cow" ? "Cow" : livestockSpecies === "goat" ? "Goat" : "Horse";
      pickables.push({
        instanceId: inst.instance_id,
        name: inst.name,
        archetypeId: inst.archetype_id,
        visualKind: "livestock",
        bounds: {
          min: [lx - approxR, ly - approxR, lz],
          max: [lx + approxR, ly + approxR, lz + approxH + 0.2],
        },
        labelAnchor: [lx, ly, lz + approxH + 0.45],
        subtitle: `${speciesLabel}${coatColor ? ` · ${coatColor}` : ""}`,
        storageRatio: null,
        growthProgress: null,
        placementKind,
        placementNote,
      });
      continue;
    }

    if (!inst.geometry) continue;
    if (isPathEntity(inst, defn)) continue;

    // --- A2. AUTHORED BRIDGES (Wooden / Stone Footbridge LineString or Polygon) ---
    if (isBridgeEntity(inst, defn) && inst.geometry) {
      let rawPts: number[][] = [];
      let inferredWidthM: number | null = null;
      if (inst.geometry.geometry_type === "LineString") {
        rawPts = inst.geometry.coordinates as number[][];
      } else if (inst.geometry.geometry_type === "Polygon") {
        const rings = inst.geometry.coordinates as number[][][];
        const ring = rings[0] ?? [];
        if (ring.length >= 4) {
          let pMinX = Number.POSITIVE_INFINITY;
          let pMinY = Number.POSITIVE_INFINITY;
          let pMaxX = Number.NEGATIVE_INFINITY;
          let pMaxY = Number.NEGATIVE_INFINITY;
          for (const pt of ring) {
            if (pt[0] < pMinX) pMinX = pt[0];
            if (pt[1] < pMinY) pMinY = pt[1];
            if (pt[0] > pMaxX) pMaxX = pt[0];
            if (pt[1] > pMaxY) pMaxY = pt[1];
          }
          const dx = pMaxX - pMinX;
          const dy = pMaxY - pMinY;
          if (dx >= dy) {
            const midY = (pMinY + pMaxY) * 0.5;
            rawPts = [
              [pMinX, midY],
              [pMaxX, midY],
            ];
            inferredWidthM = Math.max(1.4, Math.min(8.0, dy));
          } else {
            const midX = (pMinX + pMaxX) * 0.5;
            rawPts = [
              [midX, pMinY],
              [midX, pMaxY],
            ];
            inferredWidthM = Math.max(1.4, Math.min(8.0, dx));
          }
        }
      }
      if (rawPts.length >= 2) {
        const rawW = getPlainField(inst, defn, ["width_m", "width"]);
        const widthM =
          typeof rawW === "number" && rawW > 0.5 ? rawW : (inferredWidthM ?? 2.3);
        const matHint = String(
          getPlainField(inst, defn, ["primary_material_id", "primary_material", "material"]) ?? "wood",
        ).toLowerCase();
        const materialKind: "wood" | "stone" = matHint.includes("stone") ? "stone" : "wood";
        const pts3D: Vec3[] = rawPts.map((p) => [p[0], p[1], sampleTerrainZ(p[0], p[1]) ?? 0]);
        placedAssets.bridges.push({
          instanceId: inst.instance_id,
          name: inst.name,
          points: pts3D,
          widthM,
          materialKind,
          seed: entSeed,
        });
        let minX = Number.POSITIVE_INFINITY;
        let minY = Number.POSITIVE_INFINITY;
        let maxX = Number.NEGATIVE_INFINITY;
        let maxY = Number.NEGATIVE_INFINITY;
        let maxZ = Number.NEGATIVE_INFINITY;
        for (const p of pts3D) {
          minX = Math.min(minX, p[0]);
          minY = Math.min(minY, p[1]);
          maxX = Math.max(maxX, p[0]);
          maxY = Math.max(maxY, p[1]);
          maxZ = Math.max(maxZ, p[2]);
        }
        const mid = pts3D[Math.floor(pts3D.length / 2)];
        expandBounds(maxX, maxY, maxZ + 1.8);
        pickables.push({
          instanceId: inst.instance_id,
          name: inst.name,
          archetypeId: inst.archetype_id,
          visualKind: "bridge",
          bounds: { min: [minX - widthM * 0.5, minY - widthM * 0.5, mid[2] - 0.5], max: [maxX + widthM * 0.5, maxY + widthM * 0.5, maxZ + 1.8] },
          labelAnchor: [mid[0], mid[1], maxZ + 1.9],
          subtitle: `${materialKind === "stone" ? "Stone" : "Wooden"} bridge (${widthM.toFixed(1)} m)`,
          storageRatio: null,
          growthProgress: null,
          placementKind: "authored",
          placementNote: null,
        });
      }
      continue;
    }

    // --- A3. AUTHORED BARRIERS (Split-rail Fences & Dry-stone Walls) ---
    const barrierKind = detectBarrierKind(inst, defn);
    if (barrierKind) {
      const rawPts = inst.geometry.coordinates as number[][];
      if (rawPts.length >= 2) {
        const pts3D: Vec3[] = rawPts.map((p) => [p[0], p[1], sampleTerrainZ(p[0], p[1]) ?? 0]);
        placedAssets.barriers.push({
          instanceId: inst.instance_id,
          name: inst.name,
          points: pts3D,
          kind: barrierKind,
          seed: entSeed,
        });
        let minX = Number.POSITIVE_INFINITY;
        let minY = Number.POSITIVE_INFINITY;
        let maxX = Number.NEGATIVE_INFINITY;
        let maxY = Number.NEGATIVE_INFINITY;
        let maxZ = Number.NEGATIVE_INFINITY;
        for (const p of pts3D) {
          minX = Math.min(minX, p[0]);
          minY = Math.min(minY, p[1]);
          maxX = Math.max(maxX, p[0]);
          maxY = Math.max(maxY, p[1]);
          maxZ = Math.max(maxZ, p[2]);
        }
        const mid = pts3D[Math.floor(pts3D.length / 2)];
        pickables.push({
          instanceId: inst.instance_id,
          name: inst.name,
          archetypeId: inst.archetype_id,
          visualKind: "barrier",
          bounds: { min: [minX - 0.4, minY - 0.4, mid[2]], max: [maxX + 0.4, maxY + 0.4, maxZ + 1.3] },
          labelAnchor: [mid[0], mid[1], maxZ + 1.3],
          subtitle: barrierKind === "stone_wall" ? "Dry-stone wall" : "Split-rail fence",
          storageRatio: null,
          growthProgress: null,
          placementKind: "authored",
          placementNote: null,
        });
      }
      continue;
    }

    // --- A4. AUTHORED PASTURES (Fenced / Stone-walled Grazing Polygons with Gate) ---
    if (isPastureEntity(inst, defn)) {
      const poly = analyzePolygonFootprint(inst.geometry.coordinates);
      if (poly && poly.ccwRing.length >= 3) {
        const styleRaw = String(
          getPlainField(inst, defn, ["enclosure_style", "fence_style", "barrier_kind", "material"]) ??
            "split_rail",
        ).toLowerCase();
        const enclosureStyle: "split_rail" | "stone_wall" | "open" =
          styleRaw.includes("open") || styleRaw.includes("none")
            ? "open"
            : styleRaw.includes("stone") || styleRaw.includes("wall")
              ? "stone_wall"
              : "split_rail";

        // Pick the polygon edge closest to any village path for the wooden pasture gate
        let gateEdgeIndex: number | null = null;
        if (enclosureStyle !== "open") {
          const explicitEdge = getPlainField(inst, defn, ["gate_edge_index", "gate_edge"]);
          if (
            typeof explicitEdge === "number" &&
            Number.isInteger(explicitEdge) &&
            explicitEdge >= 0 &&
            explicitEdge < poly.ccwRing.length
          ) {
            gateEdgeIndex = explicitEdge;
          } else {
            let bestEdge = 0;
            let bestDist = Number.POSITIVE_INFINITY;
            const ring = poly.ccwRing;
            const pathTargets: Array<[number, number]> = [];
            for (const p of placedAssets.paths) {
              for (const pt of p.points) pathTargets.push([pt[0], pt[1]]);
            }
            if (pathTargets.length === 0) pathTargets.push([spineOriginX, spineOriginY]);
            for (let ei = 0; ei < ring.length; ei++) {
              const a = ring[ei];
              const b = ring[(ei + 1) % ring.length];
              if (Math.hypot(b[0] - a[0], b[1] - a[1]) < 2.6) continue;
              const mxEdge = 0.5 * (a[0] + b[0]);
              const myEdge = 0.5 * (a[1] + b[1]);
              for (const [tx, ty] of pathTargets) {
                const d = Math.hypot(mxEdge - tx, myEdge - ty);
                if (d < bestDist) {
                  bestDist = d;
                  bestEdge = ei;
                }
              }
            }
            gateEdgeIndex = bestEdge;
          }
        }

        const baseZ = sampleTerrainZ(poly.cx, poly.cy) ?? 0;
        expandBounds(poly.maxX, poly.maxY, baseZ + 1.4);
        placedAssets.pastures.push({
          instanceId: inst.instance_id,
          name: inst.name,
          ccwRing: poly.ccwRing,
          cx: poly.cx,
          cy: poly.cy,
          baseZ,
          minX: poly.minX,
          minY: poly.minY,
          maxX: poly.maxX,
          maxY: poly.maxY,
          enclosureStyle,
          gateEdgeIndex,
          seed: entSeed,
        });
        pickables.push({
          instanceId: inst.instance_id,
          name: inst.name,
          archetypeId: inst.archetype_id,
          visualKind: "pasture",
          bounds: { min: [poly.minX, poly.minY, baseZ], max: [poly.maxX, poly.maxY, baseZ + 1.5] },
          labelAnchor: [poly.cx, poly.cy, baseZ + 2.0],
          subtitle:
            enclosureStyle === "stone_wall"
              ? "Stone-walled pasture"
              : enclosureStyle === "open"
                ? "Open meadow pasture"
                : "Fenced pasture",
          storageRatio: null,
          growthProgress: null,
          placementKind: "authored",
          placementNote: null,
        });
      }
      continue;
    }

    // --- A5. AUTHORED FIXTURES (Stone Well, Water Trough, Haystack) ---
    const fixtureKind = detectFixtureKind(inst, defn);
    if (fixtureKind && inst.geometry.geometry_type === "Point") {
      const [fx, fy] = inst.geometry.coordinates as [number, number];
      const fz = sampleTerrainZ(fx, fy) ?? 0;
      const rawYaw = getPlainField(inst, defn, ["orientation_deg", "yaw_deg"]);
      const fDir: [number, number] =
        typeof rawYaw === "number" && Number.isFinite(rawYaw)
          ? [Math.cos((rawYaw * Math.PI) / 180), Math.sin((rawYaw * Math.PI) / 180)]
          : resolveStreetFacingDir(fx, fy, 0.0);
      const fh = fixtureKind === "well" ? 2.8 : fixtureKind === "haystack" ? 2.1 : 0.9;
      const fr = fixtureKind === "well" ? 1.4 : fixtureKind === "haystack" ? 1.7 : 1.1;
      expandBounds(fx, fy, fz + fh);
      placedAssets.fixtures.push({
        instanceId: inst.instance_id,
        name: inst.name,
        kind: fixtureKind,
        x: fx,
        y: fy,
        z: fz,
        faceDir: fDir,
        seed: entSeed,
      });
      pickables.push({
        instanceId: inst.instance_id,
        name: inst.name,
        archetypeId: inst.archetype_id,
        visualKind: fixtureKind === "well" ? "well" : "fixture",
        bounds: { min: [fx - fr, fy - fr, fz], max: [fx + fr, fy + fr, fz + fh] },
        labelAnchor: [fx, fy, fz + fh + 0.5],
        subtitle:
          fixtureKind === "well"
            ? "Village stone well"
            : fixtureKind === "water_trough"
              ? "Water trough"
              : "Haystack",
        storageRatio: null,
        growthProgress: null,
        placementKind: "authored",
        placementNote: null,
      });
      continue;
    }

    // --- A. SURFACE WATER (River Strip seated inside carved banks) ---
    if (roles.has("surface_water") && inst.geometry.geometry_type === "LineString") {
      const rawPts = inst.geometry.coordinates as number[][];
      if (rawPts.length >= 2) {
        const rawWidth = getPlainField(inst, defn, ["channel_width_m", "width_m", "width"]);
        const widthM =
          typeof rawWidth === "number" && rawWidth > 0 ? rawWidth : cfg.defaultRiverWidthM;
        const halfW = widthM * 0.5;
        const maxDepthM = Math.min(cfg.riverBedMaxDepthM, widthM * cfg.riverBedDepthFactor);

        const dense: Array<[number, number]> = smoothRiverPolyline2D(rawPts, 5.0);

        const waterZAt = (wx: number, wy: number): number => {
          const uncarvedZ = sampleUnmodifiedTerrainZ(wx, wy);
          if (uncarvedZ === null) return cfg.riverSurfaceOffsetM;
          if (!elevLayer) return uncarvedZ + cfg.riverSurfaceOffsetM;
          return uncarvedZ - maxDepthM * 0.44 * vExag;
        };

        const centerline3D: Vec3[] = dense.map(([wx, wy]) => [wx, wy, waterZAt(wx, wy)]);
        placedAssets.rivers.push({
          instanceId: inst.instance_id,
          name: inst.name,
          points: centerline3D,
          widthM,
          maxDepthM,
        });

        let rMinX = Number.POSITIVE_INFINITY;
        let rMinY = Number.POSITIVE_INFINITY;
        let rMinZ = Number.POSITIVE_INFINITY;
        let rMaxX = Number.NEGATIVE_INFINITY;
        let rMaxY = Number.NEGATIVE_INFINITY;
        let rMaxZ = Number.NEGATIVE_INFINITY;

        for (let i = 0; i < dense.length - 1; i++) {
          const [ax, ay] = dense[i];
          const [bx, by] = dense[i + 1];
          const dx = bx - ax;
          const dy = by - ay;
          const len = Math.hypot(dx, dy);
          if (len < 1e-4) continue;
          const nx = -dy / len;
          const ny = dx / len;

          const za = centerline3D[i][2];
          const zb = centerline3D[i + 1][2];

          const p0: Vec3 = [ax - nx * halfW, ay - ny * halfW, za];
          const p1: Vec3 = [ax + nx * halfW, ay + ny * halfW, za];
          const p2: Vec3 = [bx + nx * halfW, by + ny * halfW, zb];
          const p3: Vec3 = [bx - nx * halfW, by - ny * halfW, zb];
          water.pushQuadFlat(p0, p3, p2, p1, cfg.riverWaterColor);

          for (const p of [p0, p1, p2, p3]) {
            rMinX = Math.min(rMinX, p[0]);
            rMinY = Math.min(rMinY, p[1]);
            rMinZ = Math.min(rMinZ, p[2] - 0.5);
            rMaxX = Math.max(rMaxX, p[0]);
            rMaxY = Math.max(rMaxY, p[1]);
            rMaxZ = Math.max(rMaxZ, p[2] + 0.8);
          }
        }

        if (Number.isFinite(rMinX)) {
          const mid = centerline3D[Math.floor(centerline3D.length / 2)];
          pickables.push({
            instanceId: inst.instance_id,
            name: inst.name,
            archetypeId: inst.archetype_id,
            visualKind: "river",
            bounds: { min: [rMinX, rMinY, rMinZ], max: [rMaxX, rMaxY, rMaxZ] },
            labelAnchor: [mid[0], mid[1], mid[2] + 1.5],
            subtitle: `River (${widthM.toFixed(1)} m wide)`,
            storageRatio: null,
            growthProgress: null,
            placementKind: "authored",
            placementNote: null,
          });
        }
        continue;
      }
    }

    // --- B. CULTIVATED FIELDS & WILD PLANTS ---
    if (roles.has("habitat_species")) {
      const rawProg = getFieldBySemantic(arch, inst, defn, "crop_growth_progress");
      const rawHealth = getFieldBySemantic(arch, inst, defn, "crop_health");
      const rawYield = getFieldBySemantic(arch, inst, defn, "harvestable_yield_mass");
      const progress = typeof rawProg === "number" ? clamp(rawProg, 0, 1) : null;
      const health = typeof rawHealth === "number" ? clamp(rawHealth, 0, 1) : 1.0;
      const yieldKg = typeof rawYield === "number" ? Math.max(0, rawYield) : 0.0;

      if (inst.geometry.geometry_type === "Polygon") {
        const poly = analyzePolygonFootprint(inst.geometry.coordinates);
        if (poly) {
          const { bx0, by0, bx1, by1, cx, cy } = {
            bx0: poly.minX,
            by0: poly.minY,
            bx1: poly.maxX,
            by1: poly.maxY,
            cx: poly.cx,
            cy: poly.cy,
          };
          const baseZ = sampleTerrainZ(cx, cy) ?? 0;

          const soilColor: RGBA = [0.34, 0.25, 0.17, 1.0];
          const effProg = progress ?? 0.5;
          const stalkH =
            cfg.plants.minCropStalkHeightM +
            effProg * (cfg.plants.maxCropStalkHeightM - cfg.plants.minCropStalkHeightM);
          const canopyCol = cropCanopyColor(effProg, health, yieldKg);

          const spacing = cfg.plants.cropRowSpacingM;
          let maxTopZ = baseZ + 0.5;
          for (let sx = bx0 + spacing * 0.5; sx <= bx1 - spacing * 0.25; sx += spacing) {
            for (let sy = by0 + spacing * 0.5; sy <= by1 - spacing * 0.25; sy += spacing) {
              if (!pointInRing2D(sx, sy, poly.ccwRing)) continue;
              const sz = sampleTerrainZ(sx, sy) ?? baseZ;
              opaque.pushBox(sx, sy, sz + 0.04, spacing * 0.86, spacing * 0.86, 0.12, soilColor);
              const tuftW = 0.45 + 0.65 * effProg;
              opaque.pushBox(sx, sy, sz + 0.16, tuftW, tuftW, stalkH, canopyCol);
              maxTopZ = Math.max(maxTopZ, sz + 0.16 + stalkH);
            }
          }
          expandBounds(bx1, by1, maxTopZ);

          const speciesHint = `${defn?.definition_id ?? ""} ${defn?.name ?? ""} ${inst.name}`.toLowerCase();
          const isWetlandPaddy = speciesHint.includes("paddy") || speciesHint.includes("rice");
          placedAssets.fields.push({
            instanceId: inst.instance_id,
            name: inst.name,
            speciesName: defn?.name ?? inst.archetype_id,
            ccwRing: poly.ccwRing,
            cx,
            cy,
            baseZ,
            minX: bx0,
            minY: by0,
            maxX: bx1,
            maxY: by1,
            growthProgress: effProg,
            health,
            ripeYieldKg: yieldKg,
            isWetlandPaddy,
            seed: entSeed,
          });

          const statusParts = [defn?.name ?? inst.archetype_id];
          if (progress !== null) statusParts.push(`${Math.round(progress * 100)}% grown`);
          if (yieldKg > 0) statusParts.push(`${yieldKg.toFixed(0)} kg ripe`);
          if (health < 0.99) statusParts.push(`health ${Math.round(health * 100)}%`);

          pickables.push({
            instanceId: inst.instance_id,
            name: inst.name,
            archetypeId: inst.archetype_id,
            visualKind: "field",
            bounds: { min: [bx0, by0, baseZ], max: [bx1, by1, maxTopZ + 0.5] },
            labelAnchor: [cx, cy, maxTopZ + 0.9],
            subtitle: statusParts.join(" • "),
            storageRatio: null,
            growthProgress: progress,
            placementKind: "authored",
            placementNote: null,
          });
          continue;
        }
      } else if (inst.geometry.geometry_type === "Point") {
        const [px, py] = inst.geometry.coordinates as [number, number];
        const pz = sampleTerrainZ(px, py) ?? 0;
        const scale = progress !== null ? 0.35 + 0.65 * progress : 1.0;
        const totalH = cfg.plants.wildTreeHeightM * scale;
        const crownR = cfg.plants.wildTreeCrownRadiusM * scale;
        const trunkH = totalH * 0.42;

        opaque.pushBox(px, py, pz, 0.75 * scale, 0.75 * scale, trunkH, [0.42, 0.28, 0.16, 1.0]);
        const foliageCol: RGBA =
          progress !== null ? cropCanopyColor(progress, health, yieldKg) : [0.18, 0.54, 0.24, 1.0];
        opaque.pushCone(px, py, pz + trunkH * 0.85, crownR, totalH * 0.65, 7, foliageCol);
        expandBounds(px, py, pz + totalH);

        const hint = `${defn?.definition_id ?? ""} ${defn?.name ?? ""} ${inst.name}`.toLowerCase();
        placedAssets.trees.push({
          instanceId: inst.instance_id,
          name: inst.name,
          x: px,
          y: py,
          z: pz,
          scale: 1.05 * scale,
          style: hint.includes("palm") ? "palm" : hint.includes("cypress") ? "cypress" : "broadleaf",
          isAuthoritative: true,
          seed: entSeed,
        });

        pickables.push({
          instanceId: inst.instance_id,
          name: inst.name,
          archetypeId: inst.archetype_id,
          visualKind: "plant",
          bounds: {
            min: [px - crownR, py - crownR, pz],
            max: [px + crownR, py + crownR, pz + totalH],
          },
          labelAnchor: [px, py, pz + totalH + 0.8],
          subtitle: defn?.name ?? "Plant",
          storageRatio: null,
          growthProgress: progress,
          placementKind: "authored",
          placementNote: null,
        });
        continue;
      }
    }

    const polyInfo =
      inst.geometry.geometry_type === "Polygon"
        ? analyzePolygonFootprint(inst.geometry.coordinates)
        : null;
    let ex = 0;
    let ey = 0;
    if (polyInfo) {
      ex = polyInfo.cx;
      ey = polyInfo.cy;
    } else if (inst.geometry.geometry_type === "Point") {
      const coords = inst.geometry.coordinates as [number, number];
      ex = coords[0];
      ey = coords[1];
      const clusterKey = `${ex.toFixed(2)},${ey.toFixed(2)}`;
      const peers = pointClusters.get(clusterKey);
      if (peers && peers.length > 1) {
        const idx = peers.indexOf(inst.instance_id);
        if (idx > 0) {
          const r = cfg.inhabitants.coLocatedClusterSpacingM * Math.sqrt(idx);
          const theta = idx * 2.39996323;
          ex += r * Math.cos(theta);
          ey += r * Math.sin(theta);
        }
      }
    } else {
      const pts = inst.geometry.coordinates as number[][];
      const mid = pts[Math.floor(pts.length / 2)] ?? [0, 0];
      ex = mid[0];
      ey = mid[1];
    }

    let ez = sampleTerrainZ(ex, ey) ?? 0;
    let eaveBaseZ = ez;
    if (polyInfo) {
      let minCornerZ = ez;
      let maxCornerZ = ez;
      for (const [vx, vy] of polyInfo.ccwRing) {
        const vz = sampleTerrainZ(vx, vy) ?? ez;
        minCornerZ = Math.min(minCornerZ, vz);
        maxCornerZ = Math.max(maxCornerZ, vz);
      }
      ez = minCornerZ;
      eaveBaseZ = 0.5 * (minCornerZ + maxCornerZ);
    }

    const rawHeightM = getPlainField(inst, defn, ["height_m"]);
    const rawOrientDeg = getPlainField(inst, defn, ["orientation_deg"]);
    const explicitYawRad =
      typeof rawOrientDeg === "number" && Number.isFinite(rawOrientDeg)
        ? (rawOrientDeg * Math.PI) / 180.0
        : null;

    // --- C. STORAGE STRUCTURES (Granary) ---
    if (roles.has("storage")) {
      const rawStock = getFieldBySemantic(arch, inst, defn, "food_stock_mass");
      const rawCap = getFieldBySemantic(arch, inst, defn, "storage_capacity_mass");
      const stockKg = typeof rawStock === "number" ? Math.max(0, rawStock) : 0;
      const capKg = typeof rawCap === "number" && rawCap > 0 ? rawCap : null;
      const ratio = capKg !== null ? clamp(stockKg / capKg, 0, 1) : clamp(stockKg / 2000, 0, 1);

      const matHint = String(
        getPlainField(inst, defn, ["primary_material_id", "primary_material", "material"]) ??
          "stone",
      );
      const matStyle = resolveMaterialStyle(matHint, cfg);
      const dims = cfg.buildings.storage;
      const wallH =
        typeof rawHeightM === "number" && rawHeightM > 0 ? rawHeightM : dims.wallHeightM;
      const yawRad = explicitYawRad ?? polyInfo?.inferredYawRad ?? 0.0;
      const frontDir: [number, number] =
        explicitYawRad !== null
          ? [Math.cos(explicitYawRad), Math.sin(explicitYawRad)]
          : buildingFrontDirs.get(inst.instance_id) ?? resolveStreetFacingDir(ex, ey, yawRad);

      const wSpan = polyInfo ? polyInfo.maxX - polyInfo.minX : dims.widthM;
      const dSpan = polyInfo ? polyInfo.maxY - polyInfo.minY : dims.depthM;
      // Align local (widthM across front facade, depthM front-to-back) with frontDir
      const frontAlongX = Math.abs(frontDir[0]) > Math.abs(frontDir[1]);
      const localW = frontAlongX ? dSpan : wSpan;
      const localD = frontAlongX ? wSpan : dSpan;
      const eaveZ = eaveBaseZ + wallH;

      if (polyInfo) {
        opaque.pushPolygonWallsAndCap(polyInfo.ccwRing, ez, eaveZ, matStyle.wallColor);
      } else {
        opaque.pushOrientedBox(ex, ey, ez, wSpan, dSpan, wallH, yawRad, matStyle.wallColor);
      }
      opaque.pushOrientedPyramidRoof(
        ex,
        ey,
        eaveZ,
        wSpan,
        dSpan,
        dims.roofHeightM,
        yawRad,
        matStyle.roofColor,
      );

      placedAssets.buildings.push({
        instanceId: inst.instance_id,
        name: inst.name,
        kind: "granary",
        materialKind: matHint.toLowerCase().includes("wood") ? "wood" : "stone",
        x: ex,
        y: ey,
        baseZ: ez,
        widthM: localW,
        depthM: localD,
        wallHeightM: wallH,
        roofHeightM: dims.roofHeightM,
        frontDir,
        storageRatio: ratio,
        stockKg,
        capacityKg: capKg,
        seed: entSeed,
      });

      const topZ = eaveZ + dims.roofHeightM;
      expandBounds(ex + wSpan, ey + dSpan, topZ);
      const sub =
        capKg !== null
          ? `${stockKg.toFixed(0)} / ${capKg.toFixed(0)} kg (${Math.round(ratio * 100)}%)`
          : `${stockKg.toFixed(0)} kg stored`;

      pickables.push({
        instanceId: inst.instance_id,
        name: inst.name,
        archetypeId: inst.archetype_id,
        visualKind: "storage",
        bounds: {
          min: [
            polyInfo ? polyInfo.minX - 1.2 : ex - wSpan * 0.65,
            polyInfo ? polyInfo.minY - 1.2 : ey - dSpan * 0.65,
            ez,
          ],
          max: [
            polyInfo ? polyInfo.maxX + 1.2 : ex + wSpan * 0.65,
            polyInfo ? polyInfo.maxY + 1.2 : ey + dSpan * 0.65,
            topZ + 0.5,
          ],
        },
        labelAnchor: [ex, ey, topZ + 1.2],
        subtitle: sub,
        storageRatio: ratio,
        growthProgress: null,
        placementKind: "authored",
        placementNote: null,
      });
      continue;
    }

    // --- E. EQUIPMENT / CARTS ---
    const powerVal = getFieldBySemantic(arch, inst, defn, "power_source");
    if (
      powerVal !== undefined ||
      inst.archetype_id.includes("cart") ||
      inst.archetype_id.includes("tool")
    ) {
      opaque.pushBox(ex, ey, ez + 0.35, 2.4, 1.5, 0.65, cfg.materials.wood.wallColor);
      opaque.pushBox(ex - 0.5, ey - 0.82, ez, 0.75, 0.16, 0.75, cfg.materials.wood.roofColor);
      opaque.pushBox(ex - 0.5, ey + 0.82, ez, 0.75, 0.16, 0.75, cfg.materials.wood.roofColor);
      expandBounds(ex, ey, ez + 1.2);

      const cartDir = resolveStreetFacingDir(ex, ey, 0.25);
      placedAssets.carts.push({
        instanceId: inst.instance_id,
        name: inst.name,
        x: ex,
        y: ey,
        z: ez,
        faceDir: cartDir,
        seed: entSeed,
      });

      pickables.push({
        instanceId: inst.instance_id,
        name: inst.name,
        archetypeId: inst.archetype_id,
        visualKind: "equipment",
        bounds: { min: [ex - 1.5, ey - 1.2, ez], max: [ex + 1.5, ey + 1.2, ez + 1.4] },
        labelAnchor: [ex, ey, ez + 1.6],
        subtitle: defn?.name ?? String(powerVal ?? "Equipment"),
        storageRatio: null,
        growthProgress: null,
        placementKind: "authored",
        placementNote: null,
      });
      continue;
    }

    // --- F. HOUSES, SCHOOLHOUSE & AGRICULTURAL SHELTERS (Barn / Stable / Animal Shed) ---
    const kindHint = String(
      getPlainField(inst, defn, ["building_kind", "purpose", "function"]) ?? inst.name,
    ).toLowerCase();
    const isSchool = kindHint.includes("school");
    const isBarn = !isSchool && /\b(barn|hay_barn|cattle_barn)\b/.test(kindHint);
    const isStable = !isSchool && !isBarn && /\b(stable|stables|horse_stable)\b/.test(kindHint);
    const isAnimalShed =
      !isSchool &&
      !isBarn &&
      !isStable &&
      /\b(shed|shelter|goat_shed|cattle_shed|animal_shed|pen_shelter|lean_to)\b/.test(kindHint);
    const buildingKind: PlacedBuildingAsset["kind"] = isSchool
      ? "school"
      : isBarn
        ? "barn"
        : isStable
          ? "stable"
          : isAnimalShed
            ? "animal_shed"
            : "house";
    const isAgriShelter = isBarn || isStable || isAnimalShed;
    const matHint = String(
      getPlainField(inst, defn, ["primary_material_id", "primary_material", "material"]) ?? "",
    );
    const matStyle = resolveMaterialStyle(matHint || (isAgriShelter ? "wood" : ""), cfg);
    const dims = isSchool ? cfg.buildings.school : cfg.buildings.house;
    const wallH =
      typeof rawHeightM === "number" && rawHeightM > 0
        ? rawHeightM
        : isAnimalShed
          ? 2.4
          : isStable
            ? 2.9
            : dims.wallHeightM;
    const yawRad = explicitYawRad ?? polyInfo?.inferredYawRad ?? 0.0;
    const frontDir: [number, number] =
      explicitYawRad !== null
        ? [Math.cos(explicitYawRad), Math.sin(explicitYawRad)]
        : buildingFrontDirs.get(inst.instance_id) ?? resolveStreetFacingDir(ex, ey, yawRad);

    const wSpan = polyInfo ? polyInfo.maxX - polyInfo.minX : dims.widthM;
    const dSpan = polyInfo ? polyInfo.maxY - polyInfo.minY : dims.depthM;
    const frontAlongX = Math.abs(frontDir[0]) > Math.abs(frontDir[1]);
    const localW = frontAlongX ? dSpan : wSpan;
    const localD = frontAlongX ? wSpan : dSpan;
    const eaveZ = eaveBaseZ + wallH;

    if (polyInfo) {
      opaque.pushPolygonWallsAndCap(polyInfo.ccwRing, ez, eaveZ, matStyle.wallColor);
    } else {
      opaque.pushOrientedBox(ex, ey, ez, wSpan, dSpan, wallH, yawRad, matStyle.wallColor);
    }
    opaque.pushOrientedGableRoof(
      ex,
      ey,
      eaveZ,
      wSpan,
      dSpan,
      dims.roofHeightM,
      yawRad,
      matStyle.roofColor,
      matStyle.trimColor,
    );
    if (isSchool) {
      opaque.pushOrientedBox(
        ex,
        ey,
        eaveZ + dims.roofHeightM * 0.75,
        1.4,
        1.4,
        1.3,
        yawRad,
        matStyle.trimColor,
      );
    }
    const topZ = eaveZ + dims.roofHeightM + (isSchool ? 1.3 : 0);
    expandBounds(ex + wSpan, ey + dSpan, topZ);

    const isWood =
      isAgriShelter ||
      matHint.toLowerCase().includes("wood") ||
      matHint.toLowerCase().includes("timber");
    placedAssets.buildings.push({
      instanceId: inst.instance_id,
      name: inst.name,
      kind: buildingKind,
      materialKind: isWood ? "wood" : "stone",
      x: ex,
      y: ey,
      baseZ: ez,
      widthM: localW,
      depthM: localD,
      wallHeightM: wallH,
      roofHeightM: dims.roofHeightM,
      frontDir,
      storageRatio: null,
      stockKg: null,
      capacityKg: null,
      seed: entSeed,
    });

    const buildingLabel = isSchool
      ? "School"
      : isBarn
        ? "Barn"
        : isStable
          ? "Stable"
          : isAnimalShed
            ? "Animal Shelter"
            : "Building";
    pickables.push({
      instanceId: inst.instance_id,
      name: inst.name,
      archetypeId: inst.archetype_id,
      visualKind: isSchool ? "school" : isAgriShelter ? "barn" : "house",
      bounds: {
        min: [
          polyInfo ? polyInfo.minX - 0.6 : ex - wSpan * 0.6,
          polyInfo ? polyInfo.minY - 0.6 : ey - dSpan * 0.6,
          ez,
        ],
        max: [
          polyInfo ? polyInfo.maxX + 0.6 : ex + wSpan * 0.6,
          polyInfo ? polyInfo.maxY + 0.6 : ey + dSpan * 0.6,
          topZ,
        ],
      },
      labelAnchor: [ex, ey, topZ + 1.0],
      subtitle: `${buildingLabel}${matHint ? ` (${matHint.replace(/^mat_/, "")})` : ""}`,
      storageRatio: null,
      growthProgress: null,
      placementKind: "authored",
      placementNote: null,
    });
  }

  // 3. Optional Decorative Ambient Flora ("Illustrative vegetation — not world state")
  let ambientFloraCount = 0;
  if (showAmbientFlora && sortedChunks.length > 0) {
    const step = cfg.ambientFlora.gridSpacingM;
    const margin = cfg.ambientFlora.exclusionMarginM;

    // 3a. Deterministic village yard & lane-framing shade trees (broadleaf & cypress around cottages)
    for (let bi = 0; bi < placedAssets.buildings.length; bi++) {
      const b = placedAssets.buildings[bi];
      const fDir = b.frontDir;
      const latDir: [number, number] = [-fDir[1], fDir[0]];
      const halfW = b.widthM * 0.5;
      const halfD = b.depthM * 0.5;
      const yardSlots: Array<[number, number, "broadleaf" | "cypress", number]> = [
        [-(halfW + 3.4), halfD * 0.35, "broadleaf", 1.18],
        [halfW + 3.6, -halfD * 0.55, bi % 2 === 0 ? "cypress" : "broadleaf", 1.08],
      ];
      for (let si = 0; si < yardSlots.length; si++) {
        const [latOff, fwdOff, style, scBase] = yardSlots[si];
        const wx = b.x + latDir[0] * latOff + fDir[0] * fwdOff;
        const wy = b.y + latDir[1] * latOff + fDir[1] * fwdOff;
        if (!isKnownTerrain(wx, wy)) continue;
        const tz = sampleTerrainZ(wx, wy);
        if (tz === null) continue;

        let blocked = false;
        for (const ez of exclusionZones) {
          if (Math.hypot(wx - ez.cx, wy - ez.cy) < ez.radiusM + 1.35) {
            blocked = true;
            break;
          }
        }
        if (blocked) continue;
        for (const path of placedAssets.paths) {
          for (let pi = 0; pi < path.points.length - 1; pi++) {
            if (
              distPointToSegment2D(
                wx,
                wy,
                path.points[pi][0],
                path.points[pi][1],
                path.points[pi + 1][0],
                path.points[pi + 1][1],
              ) <
              path.widthM * 0.5 + 2.2
            ) {
              blocked = true;
              break;
            }
          }
          if (blocked) break;
        }
        if (blocked) continue;

        const seed = (b.seed ^ (si * 0x9e3779b9)) >>> 0;
        placedAssets.ambientTrees.push({
          instanceId: null,
          name: "Illustrative Village Shade Tree",
          x: wx,
          y: wy,
          z: tz,
          scale: scBase,
          style,
          isAuthoritative: false,
          seed,
        });
        ambientFloraCount++;
      }
    }
    for (const cKey of sortedChunks) {
      const [cx, cy] = parseChunkKey(cKey);
      const elevTile = elevLayer?.chunks.get(cKey);
      if (elevLayer && !elevTile) continue;
      const cellsPerChunk = Math.max(1, Math.floor(chunkSizeM / step));

      for (let gy = 0; gy < cellsPerChunk; gy++) {
        for (let gx = 0; gx < cellsPerChunk; gx++) {
          const worldGx = cx * cellsPerChunk + gx;
          const worldGy = cy * cellsPerChunk + gy;
          const jx = (hashUnitFloat(prngSeed, worldGx, worldGy, 11) - 0.5) * 0.74 * step;
          const jy = (hashUnitFloat(prngSeed, worldGx, worldGy, 23) - 0.5) * 0.74 * step;
          const wx = cx * chunkSizeM + (gx + 0.5) * step + jx;
          const wy = cy * chunkSizeM + (gy + 0.5) * step + jy;

          if (elevTile) {
            const n = elevTile.cellsPerSide;
            const cellM = chunkSizeM / n;
            const col = clamp(Math.floor((wx - cx * chunkSizeM) / cellM), 0, n - 1);
            const row = clamp(Math.floor((wy - cy * chunkSizeM) / cellM), 0, n - 1);
            if (!elevTile.valid[row * n + col]) continue;
          }
          const tz = sampleTerrainZ(wx, wy);
          if (tz === null) continue;

          // Compute distance to rivers first (also feeds stable year-round riparian tree suitability)
          let blocked = false;
          let minRiverDist = Number.POSITIVE_INFINITY;
          for (const seg of riverSegments) {
            const rd = distPointToSegment2D(wx, wy, seg.x0, seg.y0, seg.x1, seg.y1);
            minRiverDist = Math.min(minRiverDist, rd - seg.widthM * 0.5);
            if (rd < seg.widthM * 0.55 + 2.2) {
              blocked = true;
              break;
            }
          }
          if (blocked) continue;

          // Year-round stable suitability derived strictly from static terrain slope, riparian
          // proximity, and deterministic spatial clustering — never from current-day seasonal layers
          // so illustrative trees never pop in or out across days/seasons.
          const zL = sampleUnmodifiedTerrainZ(wx - 8, wy) ?? tz;
          const zR = sampleUnmodifiedTerrainZ(wx + 8, wy) ?? tz;
          const zD = sampleUnmodifiedTerrainZ(wx, wy - 8) ?? tz;
          const zU = sampleUnmodifiedTerrainZ(wx, wy + 8) ?? tz;
          const localSlope = Math.hypot((zR - zL) / 16.0, (zU - zD) / 16.0);
          const slopeFactor = clamp(1.0 - Math.max(0, localSlope - 0.25) * 1.15, 0.25, 1.0);
          const riparianBoost = Number.isFinite(minRiverDist)
            ? 0.32 * Math.exp(-Math.max(0, minRiverDist) / 55.0)
            : 0.0;
          // Smooth deterministic grove clustering on ~48m scale
          const gScale = 48.0;
          const gix = Math.floor(wx / gScale);
          const giy = Math.floor(wy / gScale);
          const gfx = wx / gScale - gix;
          const gfy = wy / gScale - giy;
          const gu = gfx * gfx * (3 - 2 * gfx);
          const gv = gfy * gfy * (3 - 2 * gfy);
          const n00 = hashUnitFloat(prngSeed, gix, giy, 131);
          const n10 = hashUnitFloat(prngSeed, gix + 1, giy, 131);
          const n01 = hashUnitFloat(prngSeed, gix, giy + 1, 131);
          const n11 = hashUnitFloat(prngSeed, gix + 1, giy + 1, 131);
          const groveNoise =
            (n00 * (1 - gu) + n10 * gu) * (1 - gv) + (n01 * (1 - gu) + n11 * gu) * gv;
          const suitScore = clamp((0.36 + 0.44 * groveNoise + riparianBoost) * slopeFactor, 0, 1);
          if (suitScore < cfg.ambientFlora.minSuitability) continue;

          const prob =
            cfg.ambientFlora.maxProbability *
            clamp(
              (suitScore - cfg.ambientFlora.minSuitability) /
                Math.max(0.05, 1.0 - cfg.ambientFlora.minSuitability),
              0.15,
              1.0,
            );
          if (hashUnitFloat(prngSeed, worldGx, worldGy, 37) > prob) continue;

          for (const path of placedAssets.paths) {
            for (let pi = 0; pi < path.points.length - 1; pi++) {
              const pd = distPointToSegment2D(
                wx,
                wy,
                path.points[pi][0],
                path.points[pi][1],
                path.points[pi + 1][0],
                path.points[pi + 1][1],
              );
              if (pd < path.widthM * 0.5 + 3.2) {
                blocked = true;
                break;
              }
            }
            if (blocked) break;
          }
          if (blocked) continue;

          for (const ez of exclusionZones) {
            if (Math.hypot(wx - ez.cx, wy - ez.cy) < ez.radiusM + margin) {
              blocked = true;
              break;
            }
            if (ez.ring && pointInRing2D(wx, wy, ez.ring)) {
              blocked = true;
              break;
            }
          }
          if (blocked) continue;

          const sizeT = hashUnitFloat(prngSeed, worldGx, worldGy, 53);
          const totalH =
            cfg.ambientFlora.treeHeightMinM +
            sizeT * (cfg.ambientFlora.treeHeightMaxM - cfg.ambientFlora.treeHeightMinM);
          const crownR = totalH * 0.34;
          const trunkH = totalH * 0.38;
          const shade = 0.88 + 0.24 * hashUnitFloat(prngSeed, worldGx, worldGy, 71);

          opaque.pushBox(wx, wy, tz, 0.48, 0.48, trunkH, [0.38, 0.27, 0.17, 1.0]);
          opaque.pushCone(
            wx,
            wy,
            tz + trunkH * 0.82,
            crownR,
            totalH * 0.66,
            6,
            [
              clamp(0.21 * shade, 0, 1),
              clamp(0.49 * shade, 0, 1),
              clamp(0.24 * shade, 0, 1),
              1.0,
            ],
          );

          const styleRoll = hashUnitFloat(prngSeed, worldGx, worldGy, 89);
          const style: "broadleaf" | "cypress" | "palm" =
            minRiverDist < 12.0 && styleRoll < 0.32
              ? "palm"
              : styleRoll < 0.22
                ? "cypress"
                : "broadleaf";
          placedAssets.ambientTrees.push({
            instanceId: null,
            name: "Illustrative Tree",
            x: wx,
            y: wy,
            z: tz,
            scale: 0.78 + 0.46 * sizeT,
            style,
            isAuthoritative: false,
            seed: ((worldGx * 73856093) ^ (worldGy * 19349663) ^ prngSeed) >>> 0,
          });
          ambientFloraCount++;
        }
      }
    }
  }

  if (!Number.isFinite(minX)) {
    minX = -64;
    minY = -64;
    minZ = 0;
    maxX = 64;
    maxY = 64;
    maxZ = 16;
  }

  // 4. Compute Village Focus & Camera Presets (Walking eye-level default + From Above option!)
  const focusZ = sampleTerrainZ(spineOriginX, spineOriginY) ?? 0;
  const villageFocus: Vec3 = [spineOriginX, spineOriginY, focusZ];

  const cameraPresets: CameraPreset3D[] = [];
  const eyeH = cfg.walkingEyeHeightM;
  if (mainLanePts.length >= 2) {
    const startPt = mainLanePts[0];
    const lookPt = mainLanePts[Math.min(2, mainLanePts.length - 1)];
    const startZ = (sampleTerrainZ(startPt[0], startPt[1]) ?? startPt[2]) + eyeH;
    const lookZ = (sampleTerrainZ(lookPt[0], lookPt[1]) ?? lookPt[2]) + 2.4;
    cameraPresets.push({
      id: "walking_village",
      label: "Walking (Village)",
      position: [startPt[0], startPt[1], startZ],
      target: [lookPt[0], lookPt[1], lookZ],
    });

    const midPt = mainLanePts[Math.min(2, mainLanePts.length - 1)];
    const endPt = mainLanePts[mainLanePts.length - 1];
    const midZ = (sampleTerrainZ(midPt[0], midPt[1]) ?? midPt[2]) + eyeH;
    const endZ = (sampleTerrainZ(endPt[0], endPt[1]) ?? endPt[2]) + 2.6;
    cameraPresets.push({
      id: "village_square",
      label: "Village Square",
      position: [midPt[0], midPt[1], midZ],
      target: [endPt[0], endPt[1], endZ],
    });
  } else {
    const walkX = spineOriginX - 24;
    const walkY = spineOriginY - 24;
    cameraPresets.push({
      id: "walking_village",
      label: "Walking (Village)",
      position: [walkX, walkY, (sampleTerrainZ(walkX, walkY) ?? focusZ) + eyeH],
      target: [spineOriginX, spineOriginY, focusZ + 2.2],
    });
  }

  if (placedAssets.rivers.length > 0 || placedAssets.fields.length > 0) {
    const refField = placedAssets.fields[0];
    const rx = refField ? refField.cx - 18 : spineOriginX - 45;
    const ry = refField ? refField.cy - 22 : spineOriginY - 30;
    const rz = (sampleTerrainZ(rx, ry) ?? focusZ) + 4.2;
    cameraPresets.push({
      id: "river_fields",
      label: "River & Fields",
      position: [rx, ry, rz],
      target: [spineOriginX - 8, spineOriginY, focusZ + 2.8],
    });
  }

  // "From above" preset overlooking the village, fields, and river
  const aboveX = spineOriginX - 46 * spineDirX + 34 * spineDirY;
  const aboveY = spineOriginY - 46 * spineDirY - 34 * spineDirX;
  const aboveBaseZ = sampleTerrainZ(aboveX, aboveY) ?? focusZ;
  cameraPresets.push({
    id: "from_above",
    label: "From Above",
    position: [aboveX, aboveY, Math.max(focusZ + 38, aboveBaseZ + 28)],
    target: [spineOriginX - 6, spineOriginY + 4, focusZ + 1.5],
  });

  // Wide multi-chunk valley overview (clamped to panoramic valley distance so it never hides in fog)
  const worldCx = 0.5 * (minX + maxX);
  const worldCy = 0.5 * (minY + maxY);
  const worldSpan = Math.max(120, Math.hypot(maxX - minX, maxY - minY));
  const valleyTargetX = spineOriginX * 0.45 + worldCx * 0.55;
  const valleyTargetY = spineOriginY * 0.45 + worldCy * 0.55;
  const valleyTargetZ = (sampleTerrainZ(valleyTargetX, valleyTargetY) ?? focusZ) + 4;
  const valleySpan = clamp(worldSpan * 0.48, 130, 260);
  const valleyCamX = valleyTargetX - valleySpan * 0.58;
  const valleyCamY = valleyTargetY - valleySpan * 0.68;
  const valleyCamGroundZ = sampleTerrainZ(valleyCamX, valleyCamY) ?? focusZ;
  const valleyCamZ = Math.max(valleyTargetZ + valleySpan * 0.38, valleyCamGroundZ + 44);
  cameraPresets.push({
    id: "wide_valley",
    label: "Wide Valley",
    position: [valleyCamX, valleyCamY, valleyCamZ],
    target: [valleyTargetX, valleyTargetY, valleyTargetZ],
  });

  return {
    opaqueMesh: opaque.toBatch(),
    waterMesh: water.toBatch(),
    worldBounds: {
      min: [minX, minY, minZ],
      max: [maxX, maxY, Math.max(minZ + 10, maxZ)],
    },
    villageFocus,
    cameraPresets,
    placedAssets,
    pickables,
    sampleTerrainZ,
    sampleMoisture,
    isKnownTerrain,
    stats: {
      activeChunkCount: input.activeChunks.size,
      terrainTriangles,
      entityCount: pickables.length,
      unknownTerrainCellsSkipped,
      ambientFloraCount,
    },
  };
}
