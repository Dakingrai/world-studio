/**
 * Pure TypeScript villager locomotion & pose controller for the painterly 3D viewer.
 *
 * Drives two complementary, purely presentational ambient behaviors (ADR-006: mutates ZERO
 * world state):
 *  - Path walkers: stroll along cobbled village paths with lateral lane offsets, age-scaled
 *    walking speeds, smooth yaw turns, and brief pauses at endpoints or mid-route.
 *  - Yard strollers: wander gently between nearby waypoints around their dwelling doorstep
 *    (avoiding building footprints and rivers) with natural idle pauses.
 *  - Authored villagers: stay close to their authored coordinates with gentle idle motion and
 *    subtle doorstep shifting.
 */

import type {
  PlacedBuildingAsset,
  PlacedPathSpline,
  PlacedPersonAsset,
  PlacedRiverAsset,
} from "./sceneBuilder";

export type VillagerMotionMode = "path_walk" | "yard_stroll" | "authored_idle";

export interface PathPolylineSample {
  /** World planar (x, y) coordinates along the polyline */
  pts: Array<[number, number]>;
  /** Cumulative arc-length in meters for each vertex */
  cumLen: number[];
  totalLen: number;
  halfWidthM: number;
}

export interface VillagerObstacle {
  cx: number;
  cy: number;
  radiusM: number;
}

export interface VillagerNavigationContext {
  paths: PathPolylineSample[];
  buildings: VillagerObstacle[];
  rivers: PlacedRiverAsset[];
}

export interface VillagerMotionState {
  instanceId: string;
  mode: VillagerMotionMode;
  seed: number;
  phase: number;
  ageYears: number;
  heightScale: number;
  hasBasket: boolean;

  /** World planar anchor position (meters) */
  anchorX: number;
  anchorY: number;
  anchorYawRad: number;

  /** Current world planar position (meters) */
  x: number;
  y: number;
  /** Current Three.js Y-up yaw in radians (atan2(dx, -dy)) */
  yawRad: number;
  /** Target yaw when pausing/turning */
  targetYawRad: number;

  /** Path-walker parameters */
  pathIndex: number;
  /** Distance along path in meters */
  pathDistM: number;
  /** +1 forward along path, -1 reverse */
  pathDir: 1 | -1;
  /** Lateral offset from path centerline in meters */
  laneOffsetM: number;

  /** Yard-stroller waypoint in world planar coords */
  targetX: number;
  targetY: number;

  /** Walking speed in m/s */
  walkSpeedMps: number;
  /** Remaining pause timer in seconds (>0 means standing still) */
  pauseRemainingS: number;
  /** Countdown to next mid-walk scenic pause (seconds) */
  nextMidPauseS: number;
  /** Deterministic PRNG state for picking next pause / waypoint */
  rngState: number;

  /** Smooth blend [0..1]: 0 = idle, 1 = full walking stride */
  strideBlend: number;
  /** Accumulated stride cycle phase in radians */
  stridePhase: number;
}

export interface VillagerPose {
  /** World planar (x, y) */
  x: number;
  y: number;
  /** Vertical bounce offset in meters above ground */
  bounceM: number;
  /** Three.js Y-up facing yaw in radians */
  yawRad: number;
  /** Subtle body side-to-side roll in radians */
  bodyRollRad: number;
  leftLegRotX: number;
  rightLegRotX: number;
  leftArmRotX: number;
  rightArmRotX: number;
  rightArmRotZ: number;
  headYawRad: number;
}

function nextRand(state: { rngState: number }): number {
  let s = (state.rngState + 0x6d2b79f5) | 0;
  state.rngState = s;
  let t = Math.imul(s ^ (s >>> 15), 1 | s);
  t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
  return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
}

function clamp(v: number, lo: number, hi: number): number {
  return v < lo ? lo : v > hi ? hi : v;
}

/** Convert world planar direction (dx, dy) into Three.js Y-up yaw radians. */
export function planarDirToYaw(dx: number, dy: number): number {
  return Math.atan2(dx, -dy);
}

/** Shortest signed angle difference from a to b in [-PI, PI]. */
export function angleDiff(a: number, b: number): number {
  let d = (b - a) % (Math.PI * 2);
  if (d > Math.PI) d -= Math.PI * 2;
  if (d < -Math.PI) d += Math.PI * 2;
  return d;
}

function smoothAngleToward(current: number, target: number, maxStepRad: number): number {
  const diff = angleDiff(current, target);
  if (Math.abs(diff) <= maxStepRad) return target;
  return current + Math.sign(diff) * maxStepRad;
}

/** Build dense, arc-length parameterized polylines from PlacedPathSplines. */
export function buildNavigationContext(
  paths: PlacedPathSpline[],
  buildings: PlacedBuildingAsset[],
  rivers: PlacedRiverAsset[],
): VillagerNavigationContext {
  const sampledPaths: PathPolylineSample[] = [];
  for (const sp of paths) {
    if (sp.points.length < 2) continue;
    const pts: Array<[number, number]> = [];
    const cumLen: number[] = [];
    let total = 0;

    // Subdivide segments with gentle Catmull-Rom smoothing so turns look natural
    const raw = sp.points;
    const n = raw.length;
    const subPerSeg = 6;
    for (let i = 0; i < n - 1; i++) {
      const p0 = raw[Math.max(0, i - 1)];
      const p1 = raw[i];
      const p2 = raw[i + 1];
      const p3 = raw[Math.min(n - 1, i + 2)];
      const steps = i === n - 2 ? subPerSeg : subPerSeg - 1;
      for (let s = 0; s <= steps; s++) {
        const u = s / subPerSeg;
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
        if (pts.length > 0) {
          const prev = pts[pts.length - 1];
          const seg = Math.hypot(x - prev[0], y - prev[1]);
          if (seg < 1e-4) continue;
          total += seg;
        }
        pts.push([x, y]);
        cumLen.push(total);
      }
    }

    if (pts.length >= 2 && total >= 3.0) {
      sampledPaths.push({
        pts,
        cumLen,
        totalLen: total,
        halfWidthM: Math.max(0.65, sp.widthM * 0.42),
      });
    }
  }

  const obstacles: VillagerObstacle[] = buildings.map((b) => ({
    cx: b.x,
    cy: b.y,
    radiusM: 0.5 * Math.hypot(b.widthM, b.depthM) + 0.9,
  }));

  return {
    paths: sampledPaths,
    buildings: obstacles,
    rivers,
  };
}

/** Sample point and unit tangent along a polyline at arc-length distance sM. */
export function samplePathAtDistance(
  path: PathPolylineSample,
  sM: number,
): { x: number; y: number; tx: number; ty: number } {
  const s = clamp(sM, 0, path.totalLen);
  const { pts, cumLen } = path;
  let lo = 0;
  let hi = cumLen.length - 1;
  while (lo + 1 < hi) {
    const mid = (lo + hi) >> 1;
    if (cumLen[mid] <= s) lo = mid;
    else hi = mid;
  }
  const s0 = cumLen[lo];
  const s1 = cumLen[hi];
  const frac = s1 > s0 + 1e-6 ? (s - s0) / (s1 - s0) : 0;
  const x0 = pts[lo][0];
  const y0 = pts[lo][1];
  const x1 = pts[hi][0];
  const y1 = pts[hi][1];
  const dx = x1 - x0;
  const dy = y1 - y0;
  const len = Math.max(1e-5, Math.hypot(dx, dy));
  return {
    x: x0 + dx * frac,
    y: y0 + dy * frac,
    tx: dx / len,
    ty: dy / len,
  };
}

function isPointClearOfObstacles(x: number, y: number, nav: VillagerNavigationContext): boolean {
  for (const b of nav.buildings) {
    if (Math.hypot(x - b.cx, y - b.cy) < b.radiusM) return false;
  }
  for (const riv of nav.rivers) {
    const minClear = riv.widthM * 0.55 + 0.9;
    for (const pt of riv.points) {
      if (Math.hypot(x - pt[0], y - pt[1]) < minClear) return false;
    }
  }
  return true;
}

function pickYardWaypoint(
  state: VillagerMotionState,
  nav: VillagerNavigationContext,
  maxRadiusM: number,
): [number, number] {
  for (let attempt = 0; attempt < 10; attempt++) {
    const angle = nextRand(state) * Math.PI * 2;
    const dist = (0.35 + 0.65 * nextRand(state)) * maxRadiusM;
    const wx = state.anchorX + Math.cos(angle) * dist;
    const wy = state.anchorY + Math.sin(angle) * dist;
    if (isPointClearOfObstacles(wx, wy, nav)) {
      return [wx, wy];
    }
  }
  return [state.anchorX, state.anchorY];
}

function computeAgeWalkSpeed(ageYears: number, r: number): number {
  if (ageYears < 12) return 1.05 + r * 0.35; // lively children
  if (ageYears > 58) return 0.58 + r * 0.24; // unhurried elders
  return 0.85 + r * 0.38; // adults strolling
}

/**
 * Create initial locomotion state for a villager.
 * Deterministically assigns path walkers vs yard strollers based on seed and available paths.
 */
export function createVillagerMotionState(
  spec: PlacedPersonAsset,
  hasBasket: boolean,
  nav: VillagerNavigationContext,
  indexInScene: number,
): VillagerMotionState {
  const baseYaw = planarDirToYaw(spec.faceDir[0], spec.faceDir[1]);
  const state: VillagerMotionState = {
    instanceId: spec.instanceId,
    mode: "yard_stroll",
    seed: spec.seed,
    phase: ((spec.seed >>> 0) % 6283) / 1000,
    ageYears: spec.ageYears,
    heightScale: spec.heightScale,
    hasBasket,
    anchorX: spec.x,
    anchorY: spec.y,
    anchorYawRad: baseYaw,
    x: spec.x,
    y: spec.y,
    yawRad: baseYaw,
    targetYawRad: baseYaw,
    pathIndex: 0,
    pathDistM: 0,
    pathDir: 1,
    laneOffsetM: 0,
    targetX: spec.x,
    targetY: spec.y,
    walkSpeedMps: 1.0,
    pauseRemainingS: 0,
    nextMidPauseS: 8,
    rngState: (spec.seed ^ 0x9e3779b9 ^ (indexInScene * 2654435761)) | 0,
    strideBlend: 0,
    stridePhase: 0,
  };

  state.walkSpeedMps = computeAgeWalkSpeed(spec.ageYears, nextRand(state));
  state.stridePhase = nextRand(state) * Math.PI * 2;

  if (spec.placementKind === "authored") {
    state.mode = "authored_idle";
    state.pauseRemainingS = 1.0 + nextRand(state) * 3.0;
    return state;
  }

  // Assign ~60% of illustrative villagers to stroll the village paths when paths exist
  const hasPaths = nav.paths.length > 0;
  const assignPath = hasPaths && (indexInScene % 5 !== 2 && indexInScene % 5 !== 4);

  if (assignPath) {
    state.mode = "path_walk";
    // Prefer the main lane (index 0) for most walkers, spur for ~25% if present
    const pIdx = nav.paths.length > 1 && nextRand(state) < 0.25 ? 1 : 0;
    const path = nav.paths[pIdx];
    state.pathIndex = pIdx;
    const margin = Math.min(2.0, path.totalLen * 0.12);
    const usable = Math.max(0.5, path.totalLen - 2 * margin);
    // Spread walkers evenly with slight jitter so they don't bunch up
    const baseFrac = ((indexInScene * 0.37 + nextRand(state) * 0.18) % 1 + 1) % 1;
    state.pathDistM = margin + baseFrac * usable;
    state.pathDir = nextRand(state) < 0.5 ? 1 : -1;
    const maxLane = Math.min(0.62, path.halfWidthM * 0.6);
    state.laneOffsetM = (nextRand(state) * 2 - 1) * maxLane;
    state.pauseRemainingS = nextRand(state) < 0.2 ? 0.8 + nextRand(state) * 2.0 : 0;
    state.nextMidPauseS = 7.0 + nextRand(state) * 11.0;

    const sample = samplePathAtDistance(path, state.pathDistM);
    const dirSign = state.pathDir;
    const nx = -sample.ty;
    const ny = sample.tx;
    state.x = sample.x + nx * state.laneOffsetM;
    state.y = sample.y + ny * state.laneOffsetM;
    state.yawRad = planarDirToYaw(sample.tx * dirSign, sample.ty * dirSign);
    state.targetYawRad = state.yawRad;
    state.strideBlend = state.pauseRemainingS > 0 ? 0 : 1;
  } else {
    state.mode = "yard_stroll";
    state.pauseRemainingS = 0.6 + nextRand(state) * 3.5;
    const [wx, wy] = pickYardWaypoint(state, nav, 3.8);
    state.targetX = wx;
    state.targetY = wy;
  }

  return state;
}

/**
 * Advance a villager's locomotion and compute their current articulated pose.
 * @param state Mutable motion state for this villager
 * @param dt Frame delta time in seconds (clamped internally for stability)
 * @param elapsedS Total elapsed animation time in seconds
 * @param nav Navigation context (paths, building obstacles, rivers)
 */
export function stepVillagerMotion(
  state: VillagerMotionState,
  dt: number,
  elapsedS: number,
  nav: VillagerNavigationContext,
): VillagerPose {
  const stepDt = clamp(dt, 0, 0.1);
  let isMoving = false;
  let desiredYaw = state.targetYawRad;

  if (state.mode === "path_walk") {
    const path = nav.paths[state.pathIndex];
    if (!path || path.totalLen < 2.0) {
      state.mode = "yard_stroll";
    } else if (state.pauseRemainingS > 0) {
      state.pauseRemainingS = Math.max(0, state.pauseRemainingS - stepDt);
      desiredYaw = state.targetYawRad;
    } else {
      isMoving = true;
      const margin = Math.min(1.6, path.totalLen * 0.1);
      const minD = margin;
      const maxD = Math.max(minD + 0.5, path.totalLen - margin);
      state.pathDistM += state.pathDir * state.walkSpeedMps * stepDt;

      if (state.pathDistM >= maxD) {
        state.pathDistM = maxD;
        state.pathDir = -1;
        state.pauseRemainingS = 1.6 + nextRand(state) * 2.8;
        const endSample = samplePathAtDistance(path, state.pathDistM);
        state.targetYawRad = planarDirToYaw(-endSample.tx, -endSample.ty);
        isMoving = false;
      } else if (state.pathDistM <= minD) {
        state.pathDistM = minD;
        state.pathDir = 1;
        state.pauseRemainingS = 1.6 + nextRand(state) * 2.8;
        const startSample = samplePathAtDistance(path, state.pathDistM);
        state.targetYawRad = planarDirToYaw(startSample.tx, startSample.ty);
        isMoving = false;
      } else {
        state.nextMidPauseS -= stepDt;
        if (state.nextMidPauseS <= 0) {
          state.pauseRemainingS = 1.4 + nextRand(state) * 2.6;
          state.nextMidPauseS = 9.0 + nextRand(state) * 12.0;
          // Slightly glance toward roadside while pausing
          state.targetYawRad = state.yawRad + (nextRand(state) < 0.5 ? 0.55 : -0.55);
          isMoving = false;
        }
      }

      const sample = samplePathAtDistance(path, state.pathDistM);
      const nx = -sample.ty;
      const ny = sample.tx;
      state.x = sample.x + nx * state.laneOffsetM;
      state.y = sample.y + ny * state.laneOffsetM;
      if (isMoving) {
        desiredYaw = planarDirToYaw(sample.tx * state.pathDir, sample.ty * state.pathDir);
        state.targetYawRad = desiredYaw;
      }
    }
  } else if (state.mode === "yard_stroll") {
    if (state.pauseRemainingS > 0) {
      state.pauseRemainingS = Math.max(0, state.pauseRemainingS - stepDt);
      desiredYaw = state.targetYawRad;
    } else {
      const dx = state.targetX - state.x;
      const dy = state.targetY - state.y;
      const dist = Math.hypot(dx, dy);
      const strollSpeed = state.walkSpeedMps * 0.72;
      if (dist < 0.22) {
        state.pauseRemainingS = 2.6 + nextRand(state) * 4.4;
        // Look toward the village street/anchor direction while resting
        state.targetYawRad = state.anchorYawRad + (nextRand(state) - 0.5) * 1.1;
        const [wx, wy] = pickYardWaypoint(state, nav, 3.8);
        state.targetX = wx;
        state.targetY = wy;
      } else {
        isMoving = true;
        const move = Math.min(dist, strollSpeed * stepDt);
        state.x += (dx / dist) * move;
        state.y += (dy / dist) * move;
        desiredYaw = planarDirToYaw(dx, dy);
        state.targetYawRad = desiredYaw;
      }
    }
  } else {
    // authored_idle: stay near authored coordinates, gentle occasional small shift (<= 0.9m)
    if (state.pauseRemainingS > 0) {
      state.pauseRemainingS = Math.max(0, state.pauseRemainingS - stepDt);
      desiredYaw = state.targetYawRad;
    } else {
      const dx = state.targetX - state.x;
      const dy = state.targetY - state.y;
      const dist = Math.hypot(dx, dy);
      if (dist < 0.12) {
        state.pauseRemainingS = 3.5 + nextRand(state) * 5.0;
        state.targetYawRad = state.anchorYawRad + (nextRand(state) - 0.5) * 0.9;
        const [wx, wy] = pickYardWaypoint(state, nav, 0.9);
        state.targetX = wx;
        state.targetY = wy;
      } else {
        isMoving = true;
        const move = Math.min(dist, state.walkSpeedMps * 0.55 * stepDt);
        state.x += (dx / dist) * move;
        state.y += (dy / dist) * move;
        desiredYaw = planarDirToYaw(dx, dy);
        state.targetYawRad = desiredYaw;
      }
    }
  }

  // Smoothly turn yaw and blend stride
  const turnRate = isMoving ? 5.2 : 2.2;
  state.yawRad = smoothAngleToward(state.yawRad, desiredYaw, turnRate * stepDt);

  const targetBlend = isMoving ? 1 : 0;
  const blendRate = isMoving ? 4.5 : 3.8;
  if (state.strideBlend < targetBlend) {
    state.strideBlend = Math.min(targetBlend, state.strideBlend + blendRate * stepDt);
  } else if (state.strideBlend > targetBlend) {
    state.strideBlend = Math.max(targetBlend, state.strideBlend - blendRate * stepDt);
  }

  if (state.strideBlend > 0.005) {
    const strideFreq = (state.walkSpeedMps / Math.max(0.55, state.heightScale)) * 5.2;
    state.stridePhase += stepDt * strideFreq * (0.35 + 0.65 * state.strideBlend);
  }

  const b = state.strideBlend;
  const invB = 1 - b;
  const sinStride = Math.sin(state.stridePhase);
  const absSinStride = Math.abs(sinStride);

  const leftLegRotX = sinStride * 0.52 * b;
  const rightLegRotX = -sinStride * 0.52 * b;

  const idleRightArmX = state.hasBasket
    ? -0.26
    : Math.sin(elapsedS * 0.8 + state.phase) * 0.07;
  const walkRightArmX = state.hasBasket
    ? -0.28 + sinStride * 0.12
    : sinStride * 0.42;

  const leftArmRotX = -sinStride * 0.42 * b;
  const rightArmRotX = walkRightArmX * b + idleRightArmX * invB;
  const rightArmRotZ = 0.07 * invB + 0.03 * b;

  const bounceM = absSinStride * 0.045 * state.heightScale * b;
  const bodyRollRad =
    sinStride * 0.025 * b + Math.sin(elapsedS * 0.9 + state.phase) * 0.015 * invB;

  const headYawRad =
    Math.sin(elapsedS * 0.45 + state.phase) * (0.42 * invB + 0.14 * b);

  return {
    x: state.x,
    y: state.y,
    bounceM,
    yawRad: state.yawRad,
    bodyRollRad,
    leftLegRotX,
    rightLegRotX,
    leftArmRotX,
    rightArmRotX,
    rightArmRotZ,
    headYawRad,
  };
}
