/**
 * Pure TypeScript 3D scene builder transforming read-only World Studio API state into
 * WebGL vertex/index buffers, pickable entity AABBs, and HUD labels (ADR-006).
 *
 * Contains ZERO simulation logic and mutates ZERO world state.
 */

import type { DefinitionRecord, InstanceRecord, RegisteredArchetype } from "../api";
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
}

export interface SceneBuildInput {
  chunkSizeM: number;
  activeChunks: Set<string>;
  layers: LayerRenderState[];
  archetypes: RegisteredArchetype[];
  definitions: DefinitionRecord[];
  instances: InstanceRecord[];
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
    const hx = w * 0.5;
    const hy = d * 0.5;
    const z0 = zMin;
    const z1 = zMin + h;
    const x0 = cx - hx;
    const x1 = cx + hx;
    const y0 = cy - hy;
    const y1 = cy + hy;

    // Front (-y), Back (+y), Right (+x), Left (-x), Top (+z)
    this.pushQuadFlat([x0, y0, z0], [x1, y0, z0], [x1, y0, z1], [x0, y0, z1], color);
    this.pushQuadFlat([x1, y1, z0], [x0, y1, z0], [x0, y1, z1], [x1, y1, z1], color);
    this.pushQuadFlat([x1, y0, z0], [x1, y1, z0], [x1, y1, z1], [x1, y0, z1], color);
    this.pushQuadFlat([x0, y1, z0], [x0, y0, z0], [x0, y0, z1], [x0, y1, z1], color);
    this.pushQuadFlat([x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1], color);
  }

  pushGableRoof(
    cx: number,
    cy: number,
    zBase: number,
    w: number,
    d: number,
    ridgeH: number,
    roofColor: RGBA,
    gableColor: RGBA,
  ): void {
    const hx = w * 0.54;
    const hy = d * 0.54;
    const x0 = cx - hx;
    const x1 = cx + hx;
    const y0 = cy - hy;
    const y1 = cy + hy;
    const zPeak = zBase + ridgeH;

    // Ridge runs along X axis
    this.pushQuadFlat([x0, y0, zBase], [x1, y0, zBase], [x1, cy, zPeak], [x0, cy, zPeak], roofColor);
    this.pushQuadFlat([x1, y1, zBase], [x0, y1, zBase], [x0, cy, zPeak], [x1, cy, zPeak], roofColor);
    this.pushTriFlat([x0, y1, zBase], [x0, y0, zBase], [x0, cy, zPeak], gableColor);
    this.pushTriFlat([x1, y0, zBase], [x1, y1, zBase], [x1, cy, zPeak], gableColor);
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

export function buildWorldScene3D(input: SceneBuildInput): WorldScene3D {
  const cfg = input.config ?? DEFAULT_VIEWER_CONFIG;
  const vExag = input.verticalExaggeration ?? cfg.defaultVerticalExaggeration;
  const showMoisture = input.showMoistureOverlay ?? true;
  const chunkSizeM = input.chunkSizeM;

  const opaque = new MeshAccumulator();
  const water = new MeshAccumulator();
  const pickables: PickableEntity3D[] = [];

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

  const sampleTerrainZ = (xM: number, yM: number): number | null => {
    const rawElev = sampleLayerAtWorldPoint(elevLayer, chunkSizeM, xM, yM);
    if (rawElev !== null) return rawElev * vExag;
    // If chunk is active but no elevation raster exists yet, return 0m charted ground plane
    const cx = Math.floor(xM / chunkSizeM);
    const cy = Math.floor(yM / chunkSizeM);
    if (!elevLayer && input.activeChunks.has(chunkKey(cx, cy))) {
      return 0.0;
    }
    return null;
  };

  // 1. Build Chunked Terrain Mesh (with seamless cross-chunk stitching & ADR-002 unknown-cell skipping)
  let unknownTerrainCellsSkipped = 0;
  const sortedChunks = [...input.activeChunks].sort();

  const readElevationCell = (
    baseTile: RasterTileBuffer,
    cx: number,
    cy: number,
    col: number,
    row: number,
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
    return targetTile.values[idx];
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
        // Active chunk without an elevation layer yet: draw subtle charted reference plane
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

    // Build shared vertex grid (n + 1) x (n + 1) at cell centers + stitched right/top neighbor edges
    const vertIndices = new Int32Array(n * n).fill(-1);
    const cellPositions: Array<Vec3 | null> = new Array(n * n).fill(null);
    const cellElevs = new Float32Array(n * n);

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
        const wz = rawE * vExag;
        cellPositions[idx] = [wx, wy, wz];
        cellElevs[idx] = rawE;
        expandBounds(wx, wy, wz);
      }
    }

    const computeVertexNormal = (c: number, r: number, centerE: number): Vec3 => {
      const eL = readElevationCell(elevTile, cx, cy, c - 1, r) ?? centerE;
      const eR = readElevationCell(elevTile, cx, cy, c + 1, r) ?? centerE;
      const eD = readElevationCell(elevTile, cx, cy, c, r - 1) ?? centerE;
      const eU = readElevationCell(elevTile, cx, cy, c, r + 1) ?? centerE;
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
        const rawE = cellElevs[idx];
        const moist = sampleLayerAtWorldPoint(moistLayer, chunkSizeM, pos[0], pos[1]);
        const col = terrainSurfaceColor(rawE, moist, showMoisture);
        const norm = computeVertexNormal(c, r, rawE);
        const vIdx = opaque.pushVertex(pos, norm, col);
        vertIndices[idx] = vIdx;
        return vIdx;
      }
      // Cross-chunk neighbor vertex (c == n or r == n) for seamless boundary stitching
      const rawE = readElevationCell(elevTile, cx, cy, c, r);
      if (rawE === null) return -1;
      const wx = xOrigin + (c + 0.5) * stepM;
      const wy = yOrigin + (r + 0.5) * stepM;
      const wz = rawE * vExag;
      const moist = sampleLayerAtWorldPoint(moistLayer, chunkSizeM, wx, wy);
      const col = terrainSurfaceColor(rawE, moist, showMoisture);
      const norm = computeVertexNormal(c, r, rawE);
      return opaque.pushVertex([wx, wy, wz], norm, col);
    };

    for (let r = 0; r < n; r++) {
      for (let c = 0; c < n; c++) {
        // Connect cell (c, r) to (c+1, r), (c+1, r+1), (c, r+1) — reaches neighbor chunk when c==n-1 or r==n-1!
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

  // Pre-count co-located Point instances so inhabitants at an identical (x, y) fan out cleanly
  const pointClusters = new Map<string, string[]>();
  for (const inst of input.instances) {
    if (inst.is_singleton || !inst.geometry || inst.geometry.geometry_type !== "Point") continue;
    const coords = inst.geometry.coordinates as [number, number];
    const key = `${coords[0].toFixed(2)},${coords[1].toFixed(2)}`;
    const list = pointClusters.get(key) ?? [];
    list.push(inst.instance_id);
    pointClusters.set(key, list);
  }
  for (const list of pointClusters.values()) {
    list.sort();
  }

  // 2. Build 3D Shapes for Spatial Entities
  for (const inst of input.instances) {
    if (inst.is_singleton || !inst.geometry) continue;
    const arch = archByKey.get(`${inst.archetype_id}@${inst.archetype_version}`);
    const defn =
      inst.definition_id && inst.definition_version
        ? defByKey.get(`${inst.definition_id}@${inst.definition_version}`)
        : undefined;
    const roles = new Set(arch?.spec.roles ?? []);

    // --- A. SURFACE WATER (River Strip) ---
    if (roles.has("surface_water") && inst.geometry.geometry_type === "LineString") {
      const pts = inst.geometry.coordinates as number[][];
      if (pts.length >= 2) {
        const rawWidth = getPlainField(inst, defn, ["channel_width_m", "width_m", "width"]);
        const widthM =
          typeof rawWidth === "number" && rawWidth > 0 ? rawWidth : cfg.defaultRiverWidthM;
        const halfW = widthM * 0.5;

        // Subdivide river segments every ~6m so the ribbon drapes smoothly over terrain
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

          const za = (sampleTerrainZ(ax, ay) ?? 0) + cfg.riverSurfaceOffsetM;
          const zb = (sampleTerrainZ(bx, by) ?? 0) + cfg.riverSurfaceOffsetM;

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
          const midZ = (sampleTerrainZ(mid[0], mid[1]) ?? 0) + 1.5;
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

          // Tilled earth bed along polygon bounding footprint / interior samples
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
              // Soil furrow pad
              opaque.pushBox(sx, sy, sz + 0.04, spacing * 0.86, spacing * 0.86, 0.12, soilColor);
              // Crop tuft scaled live by growth_progress!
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
        });
        continue;
      }
    }

    // Extract representative (x, y) for Point or Polygon entities below
    let ex = 0;
    let ey = 0;
    if (inst.geometry.geometry_type === "Point") {
      const coords = inst.geometry.coordinates as [number, number];
      ex = coords[0];
      ey = coords[1];
      const clusterKey = `${ex.toFixed(2)},${ey.toFixed(2)}`;
      const peers = pointClusters.get(clusterKey);
      if (peers && peers.length > 1) {
        const idx = peers.indexOf(inst.instance_id);
        if (idx > 0) {
          // Golden-angle spiral offset so co-located villagers/objects remain distinct & clickable
          const r = cfg.inhabitants.coLocatedClusterSpacingM * Math.sqrt(idx);
          const theta = idx * 2.39996323;
          ex += r * Math.cos(theta);
          ey += r * Math.sin(theta);
        }
      }
    } else if (inst.geometry.geometry_type === "Polygon") {
      const ring = (inst.geometry.coordinates as number[][][])[0] ?? [[0, 0]];
      ex = ring.reduce((s, p) => s + p[0], 0) / Math.max(1, ring.length);
      ey = ring.reduce((s, p) => s + p[1], 0) / Math.max(1, ring.length);
    } else {
      const pts = inst.geometry.coordinates as number[][];
      const mid = pts[Math.floor(pts.length / 2)] ?? [0, 0];
      ex = mid[0];
      ey = mid[1];
    }
    const ez = sampleTerrainZ(ex, ey) ?? 0;

    // --- C. STORAGE STRUCTURES (with 3D Fill-Level Indicator Column!) ---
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

      opaque.pushBox(ex, ey, ez, dims.widthM, dims.depthM, dims.wallHeightM, matStyle.wallColor);
      opaque.pushCone(
        ex,
        ey,
        ez + dims.wallHeightM,
        Math.hypot(dims.widthM, dims.depthM) * 0.56,
        dims.roofHeightM,
        4,
        matStyle.roofColor,
      );

      // External 3D storage level gauge tower next to the granary front wall
      const gaugeX = ex + dims.widthM * 0.64;
      const gaugeY = ey - dims.depthM * 0.35;
      const gaugeMaxH = dims.wallHeightM;
      opaque.pushBox(gaugeX, gaugeY, ez, 1.35, 1.35, gaugeMaxH, [0.20, 0.22, 0.25, 1.0]);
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
          ez + 0.05,
          1.5,
          1.5,
          Math.max(0.18, (gaugeMaxH - 0.1) * ratio),
          fillCol,
        );
      }

      const topZ = ez + dims.wallHeightM + dims.roofHeightM;
      expandBounds(ex + dims.widthM, ey + dims.depthM, topZ);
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
          min: [ex - dims.widthM * 0.6, ey - dims.depthM * 0.6, ez],
          max: [ex + dims.widthM * 0.85, ey + dims.depthM * 0.6, topZ],
        },
        labelAnchor: [ex, ey, topZ + 1.2],
        subtitle: sub,
        storageRatio: ratio,
        growthProgress: null,
      });
      continue;
    }

    // --- D. INHABITANTS ---
    if (roles.has("inhabitant")) {
      const rawAge = getFieldBySemantic(arch, inst, defn, "inhabitant_age");
      const ageYr = typeof rawAge === "number" ? Math.max(0, rawAge) : 25.0;
      const ageFactor = clamp(ageYr / cfg.inhabitants.adultScaleAgeYr, 0.35, 1.0);
      const totalH =
        cfg.inhabitants.minHeightM +
        ageFactor * (cfg.inhabitants.maxHeightM - cfg.inhabitants.minHeightM);
      const bodyH = totalH * 0.72;
      const headS = totalH * 0.26;

      // Warm tunic palette varied deterministically by instance_id hash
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
      opaque.pushBox(ex, ey, ez, 0.58, 0.42, bodyH, tunics[huePick]);
      opaque.pushBox(ex, ey, ez + bodyH + 0.03, headS, headS, headS, [0.84, 0.67, 0.52, 1.0]);
      expandBounds(ex, ey, ez + totalH);

      pickables.push({
        instanceId: inst.instance_id,
        name: inst.name,
        archetypeId: inst.archetype_id,
        visualKind: "inhabitant",
        bounds: {
          min: [ex - 0.5, ey - 0.5, ez],
          max: [ex + 0.5, ey + 0.5, ez + totalH + 0.2],
        },
        labelAnchor: [ex, ey, ez + totalH + 0.6],
        subtitle: `Age ${ageYr.toFixed(1)} yr`,
        storageRatio: null,
        growthProgress: null,
      });
      continue;
    }

    // --- E. EQUIPMENT / CARTS vs. BUILDINGS (Client-side classification from descriptive fields) ---
    const powerVal = getFieldBySemantic(arch, inst, defn, "power_source");
    if (powerVal !== undefined || inst.archetype_id.includes("cart") || inst.archetype_id.includes("tool")) {
      // Cart / equipment prop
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
      });
      continue;
    }

    // Building (houses, schoolhouse, or general spatial structure)
    const kindHint = String(
      getPlainField(inst, defn, ["building_kind", "purpose", "function"]) ?? inst.name,
    ).toLowerCase();
    const isSchool = kindHint.includes("school");
    const matHint = String(
      getPlainField(inst, defn, ["primary_material_id", "primary_material", "material"]) ?? "",
    );
    const matStyle = resolveMaterialStyle(matHint, cfg);
    const dims = isSchool ? cfg.buildings.school : cfg.buildings.house;

    opaque.pushBox(ex, ey, ez, dims.widthM, dims.depthM, dims.wallHeightM, matStyle.wallColor);
    opaque.pushGableRoof(
      ex,
      ey,
      ez + dims.wallHeightM,
      dims.widthM,
      dims.depthM,
      dims.roofHeightM,
      matStyle.roofColor,
      matStyle.trimColor,
    );
    if (isSchool) {
      // Small ridge lantern / cupola so the schoolhouse silhouette is immediately recognizable
      opaque.pushBox(
        ex,
        ey,
        ez + dims.wallHeightM + dims.roofHeightM * 0.75,
        1.4,
        1.4,
        1.3,
        matStyle.trimColor,
      );
    }
    const topZ = ez + dims.wallHeightM + dims.roofHeightM + (isSchool ? 1.1 : 0);
    expandBounds(ex + dims.widthM, ey + dims.depthM, topZ);

    pickables.push({
      instanceId: inst.instance_id,
      name: inst.name,
      archetypeId: inst.archetype_id,
      visualKind: isSchool ? "school" : "house",
      bounds: {
        min: [ex - dims.widthM * 0.55, ey - dims.depthM * 0.55, ez],
        max: [ex + dims.widthM * 0.55, ey + dims.depthM * 0.55, topZ],
      },
      labelAnchor: [ex, ey, topZ + 1.0],
      subtitle: `${isSchool ? "School" : "Building"}${matHint ? ` (${matHint.replace(/^mat_/, "")})` : ""}`,
      storageRatio: null,
      growthProgress: null,
    });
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
    },
  };
}
