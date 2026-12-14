/**
 * Pure TypeScript 3D scene builder transforming read-only World Studio API state into
 * vertex/index buffers, pickable entity AABBs, and HUD labels (ADR-006).
 *
 * Contains ZERO simulation logic and mutates ZERO world state.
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
  | "inhabitant"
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
  pickables: PickableEntity3D[];
  sampleTerrainZ: (xM: number, yM: number) => number | null;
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

function sampleLayerAtWorldPoint(
  layerState: LayerRenderState | undefined,
  chunkSizeM: number,
  xM: number,
  yM: number,
): number | null {
  if (!layerState) return null;
  const cx = Math.floor(xM / chunkSizeM);
  const cy = Math.floor(yM / chunkSizeM);
  const tile = layerState.chunks.get(chunkKey(cx, cy));
  if (!tile) return null;
  const n = tile.cellsPerSide;
  const localX = xM - cx * chunkSizeM;
  const localY = yM - cy * chunkSizeM;
  const cellSize = chunkSizeM / n;

  // Bilinear sample across known valid cells within chunk (respecting ADR-002 unknown masks)
  const fx = clamp(localX / cellSize - 0.5, 0, n - 1);
  const fy = clamp(localY / cellSize - 0.5, 0, n - 1);
  const c0 = Math.floor(fx);
  const r0 = Math.floor(fy);
  const c1 = Math.min(n - 1, c0 + 1);
  const r1 = Math.min(n - 1, r0 + 1);
  const tx = fx - c0;
  const ty = fy - r0;

  const idx00 = r0 * n + c0;
  const idx10 = r0 * n + c1;
  const idx01 = r1 * n + c0;
  const idx11 = r1 * n + c1;

  const samples: Array<[number, number]> = [];
  if (tile.valid[idx00]) samples.push([tile.values[idx00], (1 - tx) * (1 - ty)]);
  if (tile.valid[idx10]) samples.push([tile.values[idx10], tx * (1 - ty)]);
  if (tile.valid[idx01]) samples.push([tile.values[idx01], (1 - tx) * ty]);
  if (tile.valid[idx11]) samples.push([tile.values[idx11], tx * ty]);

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

function distPointToSegment2D(
  px: number,
  py: number,
  x0: number,
  y0: number,
  x1: number,
  y1: number,
): number {
  const dx = x1 - x0;
  const dy = y1 - y0;
  const lenSq = dx * dx + dy * dy;
  if (lenSq < 1e-9) return Math.hypot(px - x0, py - y0);
  const t = clamp(((px - x0) * dx + (py - y0) * dy) / lenSq, 0, 1);
  return Math.hypot(px - (x0 + t * dx), py - (y0 + t * dy));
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
  // Only treat polygon orientation as unambiguous when one principal axis is distinctly longer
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

  const elevLayer = input.layers.find((l) => l.layer.layer_id === "elevation");
  const moistLayer = input.layers.find((l) => l.layer.layer_id === "soil_moisture");
  const suitabilityLayers = input.layers.filter((l) => l.layer.layer_id.startsWith("suitability__"));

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
    const pts = inst.geometry.coordinates as number[][];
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
      // Cross-chunk neighbor vertex (c == n or r == n): identical world (wx, wy) => zero seam!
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
  }
  const buildingAnchors = new Map<string, SpatialAnchorInfo>();
  const exclusionZones: SpatialAnchorInfo[] = [];

  for (const inst of input.instances) {
    if (inst.is_singleton || !inst.geometry) continue;
    const arch = archByKey.get(`${inst.archetype_id}@${inst.archetype_version}`);
    const roles = new Set(arch?.spec.roles ?? []);
    if (roles.has("surface_water") || roles.has("inhabitant")) continue;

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
        };
        exclusionZones.push(info);
        if (!roles.has("habitat_species")) {
          buildingAnchors.set(inst.instance_id, info);
        }
      }
    } else if (inst.geometry.geometry_type === "Point") {
      const [px, py] = inst.geometry.coordinates as [number, number];
      const info: SpatialAnchorInfo = {
        instanceId: inst.instance_id,
        name: inst.name,
        cx: px,
        cy: py,
        radiusM: roles.has("habitat_species") ? cfg.plants.wildTreeCrownRadiusM : 5.0,
        ring: null,
      };
      exclusionZones.push(info);
      if (!roles.has("habitat_species")) {
        buildingAnchors.set(inst.instance_id, info);
      }
    }
  }

  // Pre-resolve direct or 1-hop (member_of -> lives_in) dwellings for inhabitants without authored Points
  const activeRels = (input.relationships ?? []).filter(
    (r) => !r.is_deleted && r.source_kind === "instance" && r.target_kind === "instance",
  );
  const directLivesIn = new Map<string, string[]>();
  const memberOfGroups = new Map<string, string[]>();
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

  // Group dwelling-placed and fallback-placed inhabitants deterministically by sorted instance_id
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

  // Compute deterministic fallback anchor from existing buildings or active chunk center
  let fallbackAnchorX = chunkSizeM * 0.5;
  let fallbackAnchorY = chunkSizeM * 0.5;
  if (buildingAnchors.size > 0) {
    let sx = 0;
    let sy = 0;
    for (const b of buildingAnchors.values()) {
      sx += b.cx;
      sy += b.cy;
    }
    fallbackAnchorX = sx / buildingAnchors.size;
    fallbackAnchorY = sy / buildingAnchors.size;
  } else if (sortedChunks.length > 0) {
    const [fcx, fcy] = parseChunkKey(sortedChunks[0]);
    fallbackAnchorX = (fcx + 0.5) * chunkSizeM;
    fallbackAnchorY = (fcy + 0.5) * chunkSizeM;
  }

  // Pre-count co-located authored Point instances so overlapping authored points stay distinct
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

  // 2. Build 3D Shapes for Entities
  for (const inst of input.instances) {
    if (inst.is_singleton) continue;
    const arch = archByKey.get(`${inst.archetype_id}@${inst.archetype_version}`);
    const defn =
      inst.definition_id && inst.definition_version
        ? defByKey.get(`${inst.definition_id}@${inst.definition_version}`)
        : undefined;
    const roles = new Set(arch?.spec.roles ?? []);

    // --- D1. INHABITANTS (authored Point OR illustrative dwelling/fallback placement) ---
    if (roles.has("inhabitant")) {
      let ix = 0;
      let iy = 0;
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
      } else if (!inst.geometry) {
        const dwelling = resolveInhabitantDwelling(inst.instance_id);
        if (dwelling) {
          const peers = dwellingResidents.get(dwelling.instanceId) ?? [inst.instance_id];
          const idx = Math.max(0, peers.indexOf(inst.instance_id));
          const count = Math.max(1, peers.length);
          const ringR = dwelling.radiusM + cfg.inhabitants.dwellingClearanceM;
          // Deterministic courtyard arc in front of (-Y/+X side of) the household dwelling
          const baseAngle = -Math.PI * 0.65;
          const arcSpan = Math.min(Math.PI * 0.9, Math.max(0.45, (count - 1) * 0.34));
          const angle =
            count === 1 ? -Math.PI * 0.35 : baseAngle + (idx / (count - 1)) * arcSpan;
          ix = dwelling.cx + ringR * Math.cos(angle);
          iy = dwelling.cy + ringR * Math.sin(angle);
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
      const ageFactor = clamp(ageYr / cfg.inhabitants.adultScaleAgeYr, 0.35, 1.0);
      const totalH =
        cfg.inhabitants.minHeightM +
        ageFactor * (cfg.inhabitants.maxHeightM - cfg.inhabitants.minHeightM);
      const bodyH = totalH * 0.72;
      const headS = totalH * 0.26;

      let hash = 0;
      for (let i = 0; i < inst.instance_id.length; i++) {
        hash = (hash * 31 + inst.instance_id.charCodeAt(i)) | 0;
      }
      const huePick = Math.abs(hash) % 4;
      const tunics: RGBA[] = [
        [0.76, 0.42, 0.26, 1.0],
        [0.29, 0.53, 0.66, 1.0],
        [0.64, 0.56, 0.28, 1.0],
        [0.44, 0.58, 0.38, 1.0],
      ];
      opaque.pushBox(ix, iy, iz, 0.58, 0.42, bodyH, tunics[huePick]);
      opaque.pushBox(ix, iy, iz + bodyH + 0.03, headS, headS, headS, [0.84, 0.67, 0.52, 1.0]);
      expandBounds(ix, iy, iz + totalH);

      pickables.push({
        instanceId: inst.instance_id,
        name: inst.name,
        archetypeId: inst.archetype_id,
        visualKind: "inhabitant",
        bounds: {
          min: [ix - 0.5, iy - 0.5, iz],
          max: [ix + 0.5, iy + 0.5, iz + totalH + 0.2],
        },
        labelAnchor: [ix, iy, iz + totalH + 0.6],
        subtitle: `Age ${ageYr.toFixed(1)} yr`,
        storageRatio: null,
        growthProgress: null,
        placementKind,
        placementNote,
      });
      continue;
    }

    if (!inst.geometry) continue;

    // --- A. SURFACE WATER (River Strip seated inside carved banks) ---
    if (roles.has("surface_water") && inst.geometry.geometry_type === "LineString") {
      const pts = inst.geometry.coordinates as number[][];
      if (pts.length >= 2) {
        const rawWidth = getPlainField(inst, defn, ["channel_width_m", "width_m", "width"]);
        const widthM =
          typeof rawWidth === "number" && rawWidth > 0 ? rawWidth : cfg.defaultRiverWidthM;
        const halfW = widthM * 0.5;
        const maxDepthM = Math.min(cfg.riverBedMaxDepthM, widthM * cfg.riverBedDepthFactor);

        const dense: Array<[number, number]> = [];
        for (let i = 0; i < pts.length - 1; i++) {
          const [x0, y0] = pts[i];
          const [x1, y1] = pts[i + 1];
          const segLen = Math.hypot(x1 - x0, y1 - y0);
          const steps = Math.max(1, Math.ceil(segLen / 6.0));
          for (let s = 0; s < steps; s++) {
            const t = s / steps;
            dense.push([x0 + (x1 - x0) * t, y0 + (y1 - y0) * t]);
          }
        }
        dense.push([pts[pts.length - 1][0], pts[pts.length - 1][1]]);

        const waterZAt = (wx: number, wy: number): number => {
          const uncarvedZ = sampleUnmodifiedTerrainZ(wx, wy);
          if (uncarvedZ === null) return cfg.riverSurfaceOffsetM;
          if (!elevLayer) return uncarvedZ + cfg.riverSurfaceOffsetM;
          // Sit water surface inside the depressed channel (~34% below uncarved bank level, well above carved bed)
          return uncarvedZ - maxDepthM * 0.34 * vExag;
        };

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

          const za = waterZAt(ax, ay);
          const zb = waterZAt(bx, by);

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
          const mid = dense[Math.floor(dense.length / 2)];
          const midZ = waterZAt(mid[0], mid[1]) + 1.5;
          pickables.push({
            instanceId: inst.instance_id,
            name: inst.name,
            archetypeId: inst.archetype_id,
            visualKind: "river",
            bounds: { min: [rMinX, rMinY, rMinZ], max: [rMaxX, rMaxY, rMaxZ] },
            labelAnchor: [mid[0], mid[1], midZ],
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

    // --- B. CULTIVATED FIELDS & WILD PLANTS (Unified habitat_species) ---
    if (roles.has("habitat_species")) {
      const rawProg = getFieldBySemantic(arch, inst, defn, "crop_growth_progress");
      const rawHealth = getFieldBySemantic(arch, inst, defn, "crop_health");
      const rawYield = getFieldBySemantic(arch, inst, defn, "harvestable_yield_mass");
      const progress = typeof rawProg === "number" ? clamp(rawProg, 0, 1) : null;
      const health = typeof rawHealth === "number" ? clamp(rawHealth, 0, 1) : 1.0;
      const yieldKg = typeof rawYield === "number" ? Math.max(0, rawYield) : 0.0;

      if (inst.geometry.geometry_type === "Polygon") {
        const rings = inst.geometry.coordinates as number[][][];
        const outer = rings[0] ?? [];
        if (outer.length >= 3) {
          let bx0 = Number.POSITIVE_INFINITY;
          let by0 = Number.POSITIVE_INFINITY;
          let bx1 = Number.NEGATIVE_INFINITY;
          let by1 = Number.NEGATIVE_INFINITY;
          for (const [px, py] of outer) {
            bx0 = Math.min(bx0, px);
            by0 = Math.min(by0, py);
            bx1 = Math.max(bx1, px);
            by1 = Math.max(by1, py);
          }
          const cx = 0.5 * (bx0 + bx1);
          const cy = 0.5 * (by0 + by1);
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
              if (!pointInRing2D(sx, sy, outer)) continue;
              const sz = sampleTerrainZ(sx, sy) ?? baseZ;
              opaque.pushBox(sx, sy, sz + 0.04, spacing * 0.86, spacing * 0.86, 0.12, soilColor);
              const tuftW = 0.45 + 0.65 * effProg;
              opaque.pushBox(sx, sy, sz + 0.16, tuftW, tuftW, stalkH, canopyCol);
              maxTopZ = Math.max(maxTopZ, sz + 0.16 + stalkH);
            }
          }
          expandBounds(bx1, by1, maxTopZ);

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

    // Representative (x, y) & optional Polygon footprint info for Storage, Equipment & Buildings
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

    // Ground base Z: minimum terrain elevation across polygon corners so sloped walls never float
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

    // --- C. STORAGE STRUCTURES (Polygon or Point + authored height_m + 3D Fill-Level Indicator) ---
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
      const wSpan = polyInfo ? polyInfo.orientedLengthM : dims.widthM;
      const dSpan = polyInfo ? polyInfo.orientedDepthM : dims.depthM;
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

      const gaugeX = (polyInfo ? polyInfo.maxX : ex + wSpan * 0.5) + 1.25;
      const gaugeY = ey - dSpan * 0.25;
      const gaugeBaseZ = sampleTerrainZ(gaugeX, gaugeY) ?? ez;
      opaque.pushBox(gaugeX, gaugeY, gaugeBaseZ, 1.35, 1.35, wallH, [0.20, 0.22, 0.25, 1.0]);
      const fillCol: RGBA =
        ratio < 0.15
          ? [0.86, 0.26, 0.22, 1.0]
          : ratio < 0.4
            ? [0.88, 0.66, 0.18, 1.0]
            : [0.88, 0.75, 0.26, 1.0];
      if (ratio > 0.005) {
        opaque.pushBox(
          gaugeX,
          gaugeY,
          gaugeBaseZ + 0.05,
          1.5,
          1.5,
          Math.max(0.18, (wallH - 0.1) * ratio),
          fillCol,
        );
      }

      const topZ = eaveZ + dims.roofHeightM;
      expandBounds(gaugeX + 1.0, ey + dSpan, topZ);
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
            polyInfo ? polyInfo.minX - 0.5 : ex - wSpan * 0.6,
            polyInfo ? polyInfo.minY - 0.5 : ey - dSpan * 0.6,
            ez,
          ],
          max: [gaugeX + 1.0, polyInfo ? polyInfo.maxY + 0.5 : ey + dSpan * 0.6, topZ],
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

    // --- E. EQUIPMENT / CARTS vs. BUILDINGS ---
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

      pickables.push({
        instanceId: inst.instance_id,
        name: inst.name,
        archetypeId: inst.archetype_id,
        visualKind: "equipment",
        bounds: { min: [ex - 1.3, ey - 1.0, ez], max: [ex + 1.3, ey + 1.0, ez + 1.2] },
        labelAnchor: [ex, ey, ez + 1.6],
        subtitle: defn?.name ?? String(powerVal ?? "Equipment"),
        storageRatio: null,
        growthProgress: null,
        placementKind: "authored",
        placementNote: null,
      });
      continue;
    }

    // Building (Polygon footprint + authored height_m preferred; Point box fallback retained)
    const kindHint = String(
      getPlainField(inst, defn, ["building_kind", "purpose", "function"]) ?? inst.name,
    ).toLowerCase();
    const isSchool = kindHint.includes("school");
    const matHint = String(
      getPlainField(inst, defn, ["primary_material_id", "primary_material", "material"]) ?? "",
    );
    const matStyle = resolveMaterialStyle(matHint, cfg);
    const dims = isSchool ? cfg.buildings.school : cfg.buildings.house;
    const wallH =
      typeof rawHeightM === "number" && rawHeightM > 0 ? rawHeightM : dims.wallHeightM;
    const yawRad = explicitYawRad ?? polyInfo?.inferredYawRad ?? 0.0;
    const wSpan = polyInfo ? polyInfo.orientedLengthM : dims.widthM;
    const dSpan = polyInfo ? polyInfo.orientedDepthM : dims.depthM;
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
    const topZ = eaveZ + dims.roofHeightM + (isSchool ? 1.1 : 0);
    expandBounds(ex + wSpan, ey + dSpan, topZ);

    pickables.push({
      instanceId: inst.instance_id,
      name: inst.name,
      archetypeId: inst.archetype_id,
      visualKind: isSchool ? "school" : "house",
      bounds: {
        min: [
          polyInfo ? polyInfo.minX - 0.4 : ex - wSpan * 0.55,
          polyInfo ? polyInfo.minY - 0.4 : ey - dSpan * 0.55,
          ez,
        ],
        max: [
          polyInfo ? polyInfo.maxX + 0.4 : ex + wSpan * 0.55,
          polyInfo ? polyInfo.maxY + 0.4 : ey + dSpan * 0.55,
          topZ,
        ],
      },
      labelAnchor: [ex, ey, topZ + 1.0],
      subtitle: `${isSchool ? "School" : "Building"}${matHint ? ` (${matHint.replace(/^mat_/, "")})` : ""}`,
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
    for (const cKey of sortedChunks) {
      const [cx, cy] = parseChunkKey(cKey);
      const elevTile = elevLayer?.chunks.get(cKey);
      if (elevLayer && !elevTile) continue;
      const cellsPerChunk = Math.max(1, Math.floor(chunkSizeM / step));

      for (let gy = 0; gy < cellsPerChunk; gy++) {
        for (let gx = 0; gx < cellsPerChunk; gx++) {
          const worldGx = cx * cellsPerChunk + gx;
          const worldGy = cy * cellsPerChunk + gy;
          const jx = (hashUnitFloat(prngSeed, worldGx, worldGy, 11) - 0.5) * 0.72 * step;
          const jy = (hashUnitFloat(prngSeed, worldGx, worldGy, 23) - 0.5) * 0.72 * step;
          const wx = cx * chunkSizeM + (gx + 0.5) * step + jx;
          const wy = cy * chunkSizeM + (gy + 0.5) * step + jy;

          // Strictly skip unknown / masked cells (ADR-002 & ADR-006)
          if (elevTile) {
            const n = elevTile.cellsPerSide;
            const cellM = chunkSizeM / n;
            const col = clamp(Math.floor((wx - cx * chunkSizeM) / cellM), 0, n - 1);
            const row = clamp(Math.floor((wy - cy * chunkSizeM) / cellM), 0, n - 1);
            if (!elevTile.valid[row * n + col]) continue;
          }
          const tz = sampleTerrainZ(wx, wy);
          if (tz === null) continue;

          // Modulate density from suitability__* rasters (or soil_moisture fallback)
          let suitScore: number | null = null;
          if (suitabilityLayers.length > 0) {
            for (const sl of suitabilityLayers) {
              const sv = sampleLayerAtWorldPoint(sl, chunkSizeM, wx, wy);
              if (sv !== null && Number.isFinite(sv)) {
                suitScore = suitScore === null ? sv : Math.max(suitScore, sv);
              }
            }
          } else if (moistLayer) {
            suitScore = sampleLayerAtWorldPoint(moistLayer, chunkSizeM, wx, wy);
          } else {
            suitScore = 0.65;
          }
          if (suitScore === null || suitScore < cfg.ambientFlora.minSuitability) continue;

          const prob =
            cfg.ambientFlora.maxProbability *
            clamp(
              (suitScore - cfg.ambientFlora.minSuitability) /
                Math.max(0.05, 1.0 - cfg.ambientFlora.minSuitability),
              0.15,
              1.0,
            );
          if (hashUnitFloat(prngSeed, worldGx, worldGy, 37) > prob) continue;

          // Skip water surfaces
          let blocked = false;
          for (const seg of riverSegments) {
            if (
              distPointToSegment2D(wx, wy, seg.x0, seg.y0, seg.x1, seg.y1) <
              seg.widthM * 0.55 + 2.0
            ) {
              blocked = true;
              break;
            }
          }
          if (blocked) continue;

          // Skip buildings, fields, and authoritative plants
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

  return {
    opaqueMesh: opaque.toBatch(),
    waterMesh: water.toBatch(),
    worldBounds: {
      min: [minX, minY, minZ],
      max: [maxX, maxY, Math.max(minZ + 10, maxZ)],
    },
    pickables,
    sampleTerrainZ,
    stats: {
      activeChunkCount: input.activeChunks.size,
      terrainTriangles,
      entityCount: pickables.length,
      unknownTerrainCellsSkipped,
      ambientFloraCount,
    },
  };
}
