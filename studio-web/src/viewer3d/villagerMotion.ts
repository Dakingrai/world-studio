/**
 * Pure TypeScript villager locomotion, idle life & illustrative daily rhythm controller (ADR-006).
 *
 * Strictly client-side and read-only — mutates ZERO world state and stores ZERO position/activity
 * state in the engine (real agent movement comes in M5):
 *  - Idle life: subtle breathing/sway, weight shifts, head turns/nods, occasional hand gestures,
 *    and small neighbour talking groups (2–3 villagers facing each other).
 *  - Illustrative daily rhythm (toggleable, deterministic from world seed & Sun time-of-day slider):
 *    - Early morning (< 7:00): at home / doorstep neighbour chats.
 *    - Morning commute (7:00–9:00): household farmers walk along cobbled paths to their cultivated
 *      fields; children with an "attends" (or teachers with "teaches_at") link walk to school.
 *    - Daytime (9:00–16:00): farmers potter around their field; schoolchildren gather at school;
 *      remaining neighbours chat in small village groups.
 *    - Evening return (16:00–17:30): everyone walks back home along the path network.
 *    - Evening (>= 17:30): gathered back at home / cottage doorsteps.
 */

import type {
  PersonRoutineTarget,
  PlacedBuildingAsset,
  PlacedPathSpline,
  PlacedPersonAsset,
  PlacedRiverAsset,
} from "./sceneBuilder";

export type VillagerMotionMode = "path_walk" | "yard_stroll" | "authored_idle";

export type DailyRoutinePhase =
  | "home"
  | "commute_out"
  | "at_destination"
  | "commute_home";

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

export interface TalkGroupSlot {
  groupId: number;
  spotX: number;
  spotY: number;
  faceYawRad: number;
}

export interface VillagerMotionState {
  instanceId: string;
  mode: VillagerMotionMode;
  seed: number;
  phase: number;
  ageYears: number;
  heightScale: number;
  hasBasket: boolean;

  /** World planar home/doorstep anchor position (meters) */
  anchorX: number;
  anchorY: number;
  anchorYawRad: number;

  /** Optional neighbour talking-group spot when at home/idle */
  homeTalkSlot: TalkGroupSlot | null;
  /** Optional schoolyard talking-group spot when attending school */
  destTalkSlot: TalkGroupSlot | null;

  /** Optional daytime routine destination from read-only relationships */
  routineTarget: PersonRoutineTarget | null;
  /** Precomputed path-network polyline from home to routineTarget */
  routineRoute: PathPolylineSample | null;
  /** Deterministic per-villager schedule stagger in hours ([-0.3, +0.3]) */
  scheduleOffsetH: number;
  /** Current distance along routineRoute (0 = home, totalLen = destination) */
  routeDistM: number;
  /** Active daily phase */
  dailyPhase: DailyRoutinePhase;
  /** Last synced time-of-day hour (null if never synced) */
  lastSyncedHour: number | null;
  /** Whether illustrative daily routine was enabled on last sync */
  lastRoutineEnabled: boolean;

  /** Current world planar position (meters) */
  x: number;
  y: number;
  /** Current Three.js Y-up yaw in radians (atan2(dx, -dy)) */
  yawRad: number;
  /** Target yaw when pausing/turning */
  targetYawRad: number;

  /** Path-walker parameters (fallback stroll when no routine target) */
  pathIndex: number;
  pathDistM: number;
  pathDir: 1 | -1;
  laneOffsetM: number;

  /** Local potter / yard-stroll waypoint in world planar coords */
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
  /** Subtle body side-to-side roll / weight shift in radians */
  bodyRollRad: number;
  /** Subtle chest breathing scale multipliers */
  breathScaleY: number;
  breathScaleXZ: number;
  leftLegRotX: number;
  rightLegRotX: number;
  leftArmRotX: number;
  leftArmRotZ: number;
  rightArmRotX: number;
  rightArmRotZ: number;
  headYawRad: number;
  headPitchRad: number;
}

function nextRand(state: { rngState: number }): number {
  const s = (state.rngState + 0x6d2b79f5) | 0;
  state.rngState = s;
  let t = Math.imul(s ^ (s >>> 15), 1 | s);
  t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
  return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
}

function clamp(v: number, lo: number, hi: number): number {
  return v < lo ? lo : v > hi ? hi : v;
}

function sstep(a: number, b: number, x: number): number {
  const t = clamp((x - a) / (b - a), 0, 1);
  return t * t * (3 - 2 * t);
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

function buildPolylineSample(
  rawPts: Array<[number, number]>,
  halfWidthM = 0.9,
): PathPolylineSample | null {
  if (rawPts.length < 2) return null;
  const pts: Array<[number, number]> = [rawPts[0]];
  const cumLen: number[] = [0];
  let total = 0;
  for (let i = 1; i < rawPts.length; i++) {
    const prev = pts[pts.length - 1];
    const seg = Math.hypot(rawPts[i][0] - prev[0], rawPts[i][1] - prev[1]);
    if (seg < 1e-3) continue;
    total += seg;
    pts.push(rawPts[i]);
    cumLen.push(total);
  }
  if (pts.length < 2 || total < 0.5) return null;
  return { pts, cumLen, totalLen: total, halfWidthM };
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

/** Find the closest vertex index & arc-length on a path polyline to (wx, wy). */
function closestPointOnPath(
  path: PathPolylineSample,
  wx: number,
  wy: number,
): { distM: number; sM: number; x: number; y: number } {
  let bestD = Number.POSITIVE_INFINITY;
  let bestS = 0;
  let bestX = path.pts[0][0];
  let bestY = path.pts[0][1];
  for (let i = 0; i < path.pts.length; i++) {
    const [px, py] = path.pts[i];
    const d = Math.hypot(wx - px, wy - py);
    if (d < bestD) {
      bestD = d;
      bestS = path.cumLen[i];
      bestX = px;
      bestY = py;
    }
  }
  return { distM: bestD, sM: bestS, x: bestX, y: bestY };
}

function appendPathSlice(
  out: Array<[number, number]>,
  path: PathPolylineSample,
  fromS: number,
  toS: number,
  laneOffsetM: number,
): void {
  const span = Math.abs(toS - fromS);
  const steps = Math.max(2, Math.ceil(span / 2.0));
  for (let i = 0; i <= steps; i++) {
    const s = fromS + ((toS - fromS) * i) / steps;
    const sample = samplePathAtDistance(path, s);
    const nx = -sample.ty;
    const ny = sample.tx;
    out.push([sample.x + nx * laneOffsetM, sample.y + ny * laneOffsetM]);
  }
}

/**
 * Build a deterministic route from (homeX, homeY) to (destX, destY) that follows the existing
 * cobbled path network (main lane + optional field spur) before stepping onto the destination.
 */
export function buildPathNetworkRoute(
  homeX: number,
  homeY: number,
  destX: number,
  destY: number,
  nav: VillagerNavigationContext,
  laneOffsetM = 0,
): PathPolylineSample | null {
  const directDist = Math.hypot(destX - homeX, destY - homeY);
  if (directDist < 1.5) return null;

  const waypoints: Array<[number, number]> = [[homeX, homeY]];

  if (nav.paths.length > 0) {
    // Pick best entry path near home and best exit path near destination
    let entryIdx = 0;
    let entryProj = closestPointOnPath(nav.paths[0], homeX, homeY);
    for (let i = 1; i < nav.paths.length; i++) {
      const p = closestPointOnPath(nav.paths[i], homeX, homeY);
      if (p.distM < entryProj.distM) {
        entryIdx = i;
        entryProj = p;
      }
    }

    let exitIdx = 0;
    let exitProj = closestPointOnPath(nav.paths[0], destX, destY);
    for (let i = 1; i < nav.paths.length; i++) {
      const p = closestPointOnPath(nav.paths[i], destX, destY);
      if (p.distM < exitProj.distM) {
        exitIdx = i;
        exitProj = p;
      }
    }

    // Use the path network whenever it provides a sensible walk rather than a giant detour
    if (entryProj.distM < 45 && exitProj.distM < 65) {
      if (entryIdx === exitIdx) {
        appendPathSlice(waypoints, nav.paths[entryIdx], entryProj.sM, exitProj.sM, laneOffsetM);
      } else {
        // Bridge between entry path and exit path via their closest mutual junction point
        const pathA = nav.paths[entryIdx];
        const pathB = nav.paths[exitIdx];
        let bestPairD = Number.POSITIVE_INFINITY;
        let juncAS = 0;
        let juncBS = 0;
        for (let ia = 0; ia < pathA.pts.length; ia += 2) {
          const [ax, ay] = pathA.pts[ia];
          for (let ib = 0; ib < pathB.pts.length; ib += 2) {
            const d = Math.hypot(ax - pathB.pts[ib][0], ay - pathB.pts[ib][1]);
            if (d < bestPairD) {
              bestPairD = d;
              juncAS = pathA.cumLen[ia];
              juncBS = pathB.cumLen[ib];
            }
          }
        }
        appendPathSlice(waypoints, pathA, entryProj.sM, juncAS, laneOffsetM);
        appendPathSlice(waypoints, pathB, juncBS, exitProj.sM, laneOffsetM * 0.7);
      }
    }
  }

  waypoints.push([destX, destY]);
  return buildPolylineSample(waypoints, 0.8);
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
  centerX = state.anchorX,
  centerY = state.anchorY,
): [number, number] {
  for (let attempt = 0; attempt < 10; attempt++) {
    const angle = nextRand(state) * Math.PI * 2;
    const dist = (0.35 + 0.65 * nextRand(state)) * maxRadiusM;
    const wx = centerX + Math.cos(angle) * dist;
    const wy = centerY + Math.sin(angle) * dist;
    if (isPointClearOfObstacles(wx, wy, nav)) {
      return [wx, wy];
    }
  }
  return [centerX, centerY];
}

function pickFieldPotterSpot(
  state: VillagerMotionState,
  target: PersonRoutineTarget,
  nav: VillagerNavigationContext,
): [number, number] {
  const minX = target.minX ?? target.x - target.radiusM * 0.7;
  const maxX = target.maxX ?? target.x + target.radiusM * 0.7;
  const minY = target.minY ?? target.y - target.radiusM * 0.7;
  const maxY = target.maxY ?? target.y + target.radiusM * 0.7;
  const spanX = Math.max(2.0, maxX - minX);
  const spanY = Math.max(2.0, maxY - minY);

  // Potter around the field bunds and inner margin so farmers visibly tend rows without wading deep into rivers
  for (let attempt = 0; attempt < 10; attempt++) {
    const u = 0.12 + nextRand(state) * 0.76;
    const v = 0.12 + nextRand(state) * 0.76;
    const wx = minX + u * spanX;
    const wy = minY + v * spanY;
    if (isPointClearOfObstacles(wx, wy, nav)) {
      return [wx, wy];
    }
  }
  return [target.x, target.y];
}

function computeAgeWalkSpeed(ageYears: number, r: number): number {
  if (ageYears < 12) return 1.05 + r * 0.35; // lively children
  if (ageYears > 58) return 0.58 + r * 0.24; // unhurried elders
  return 0.85 + r * 0.38; // adults strolling
}

/**
 * Deterministically assign small neighbour talking groups (2–3 villagers facing each other)
 * for both home/village chats and schoolyard gatherings.
 */
export function buildTalkGroupSlots(
  people: PlacedPersonAsset[],
  nav: VillagerNavigationContext,
): {
  homeSlots: Map<string, TalkGroupSlot>;
  schoolSlots: Map<string, TalkGroupSlot>;
} {
  const homeSlots = new Map<string, TalkGroupSlot>();
  const schoolSlots = new Map<string, TalkGroupSlot>();

  // 1. Pair nearby non-authored villagers into small neighbour talking circles (2–3 people)
  const usedHome = new Set<string>();
  const eligibleHome = people.filter((p) => p.placementKind !== "authored");
  let groupId = 1;
  for (let i = 0; i < eligibleHome.length; i++) {
    const a = eligibleHome[i];
    if (usedHome.has(a.instanceId)) continue;
    // Deterministically put ~65% of neighbours into talking groups so some stroll solo too
    if ((a.seed & 3) === 3) continue;

    const cluster: PlacedPersonAsset[] = [a];
    for (let j = i + 1; j < eligibleHome.length && cluster.length < 3; j++) {
      const b = eligibleHome[j];
      if (usedHome.has(b.instanceId)) continue;
      if (Math.hypot(a.x - b.x, a.y - b.y) < 16.0) {
        cluster.push(b);
      }
    }
    if (cluster.length >= 2) {
      let cx = 0;
      let cy = 0;
      for (const m of cluster) {
        cx += m.x;
        cy += m.y;
      }
      cx /= cluster.length;
      cy /= cluster.length;
      if (!isPointClearOfObstacles(cx, cy, nav)) {
        cx = a.x;
        cy = a.y;
      }
      const ringR = cluster.length === 2 ? 0.68 : 0.88;
      const baseAngle = ((a.seed >>> 0) % 628) / 100;
      for (let k = 0; k < cluster.length; k++) {
        const ang = baseAngle + (k / cluster.length) * Math.PI * 2;
        const sx = cx + Math.cos(ang) * ringR;
        const sy = cy + Math.sin(ang) * ringR;
        const faceYawRad = planarDirToYaw(cx - sx, cy - sy);
        homeSlots.set(cluster[k].instanceId, {
          groupId,
          spotX: sx,
          spotY: sy,
          faceYawRad,
        });
        usedHome.add(cluster[k].instanceId);
      }
      groupId++;
    }
  }

  // 2. Group school attendees into small talking circles in the schoolyard
  const schoolByTarget = new Map<string, PlacedPersonAsset[]>();
  for (const p of people) {
    if (p.routineTarget?.kind === "school") {
      const list = schoolByTarget.get(p.routineTarget.targetId) ?? [];
      list.push(p);
      schoolByTarget.set(p.routineTarget.targetId, list);
    }
  }
  for (const [, members] of schoolByTarget) {
    const t = members[0].routineTarget!;
    const ringR = members.length <= 2 ? 0.72 : Math.min(1.6, 0.45 * members.length);
    for (let k = 0; k < members.length; k++) {
      const ang = (k / Math.max(1, members.length)) * Math.PI * 2 + 0.4;
      const sx = t.x + Math.cos(ang) * ringR;
      const sy = t.y + Math.sin(ang) * ringR;
      schoolSlots.set(members[k].instanceId, {
        groupId: groupId++,
        spotX: sx,
        spotY: sy,
        faceYawRad: planarDirToYaw(t.x - sx, t.y - sy),
      });
    }
  }

  return { homeSlots, schoolSlots };
}

/**
 * Determine which daily routine phase applies at a given sun hour (5.5–18.5).
 */
export function resolveDailyRoutinePhase(
  timeOfDayHours: number,
  scheduleOffsetH: number,
  hasRoutineTarget: boolean,
  routineEnabled: boolean,
): { phase: DailyRoutinePhase; commuteProgress: number } {
  if (!routineEnabled || !hasRoutineTarget) {
    return { phase: "home", commuteProgress: 0 };
  }
  const h = timeOfDayHours + scheduleOffsetH;
  if (h < 7.0) {
    return { phase: "home", commuteProgress: 0 };
  }
  if (h < 9.0) {
    return { phase: "commute_out", commuteProgress: clamp((h - 7.0) / 2.0, 0, 1) };
  }
  if (h < 16.0) {
    return { phase: "at_destination", commuteProgress: 1 };
  }
  if (h < 17.6) {
    return { phase: "commute_home", commuteProgress: 1.0 - clamp((h - 16.0) / 1.6, 0, 1) };
  }
  return { phase: "home", commuteProgress: 0 };
}

/**
 * Create initial locomotion state for a villager.
 * Deterministically builds their path-network routine route (if linked to a field or school)
 * and assigns neighbour talking groups & fallback stroll behavior.
 */
export function createVillagerMotionState(
  spec: PlacedPersonAsset,
  hasBasket: boolean,
  nav: VillagerNavigationContext,
  indexInScene: number,
  opts?: {
    homeTalkSlot?: TalkGroupSlot | null;
    destTalkSlot?: TalkGroupSlot | null;
    timeOfDayHours?: number;
    routineEnabled?: boolean;
  },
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
    homeTalkSlot: opts?.homeTalkSlot ?? null,
    destTalkSlot: opts?.destTalkSlot ?? null,
    routineTarget: spec.routineTarget ?? null,
    routineRoute: null,
    scheduleOffsetH: 0,
    routeDistM: 0,
    dailyPhase: "home",
    lastSyncedHour: null,
    lastRoutineEnabled: false,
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
  state.scheduleOffsetH = (nextRand(state) - 0.5) * 0.55;
  state.laneOffsetM = (nextRand(state) * 2 - 1) * 0.55;

  if (spec.placementKind === "authored") {
    state.mode = "authored_idle";
    state.pauseRemainingS = 1.0 + nextRand(state) * 3.0;
    return state;
  }

  // Precompute deterministic cobbled-path route from home to field or school
  if (state.routineTarget) {
    const destSpot =
      state.routineTarget.kind === "school" && state.destTalkSlot
        ? [state.destTalkSlot.spotX, state.destTalkSlot.spotY]
        : [state.routineTarget.x, state.routineTarget.y];
    state.routineRoute = buildPathNetworkRoute(
      state.anchorX,
      state.anchorY,
      destSpot[0],
      destSpot[1],
      nav,
      state.laneOffsetM,
    );
  }

  // Fallback ambient mode when routine is disabled or villager has no linked field/school
  const hasPaths = nav.paths.length > 0;
  const assignPath = hasPaths && indexInScene % 5 !== 2 && indexInScene % 5 !== 4;

  if (assignPath) {
    state.mode = "path_walk";
    const pIdx = nav.paths.length > 1 && nextRand(state) < 0.25 ? 1 : 0;
    const path = nav.paths[pIdx];
    state.pathIndex = pIdx;
    const margin = Math.min(2.0, path.totalLen * 0.12);
    const usable = Math.max(0.5, path.totalLen - 2 * margin);
    const baseFrac = (((indexInScene * 0.37 + nextRand(state) * 0.18) % 1) + 1) % 1;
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

  if (opts?.timeOfDayHours !== undefined) {
    syncVillagerToTimeOfDay(
      state,
      opts.timeOfDayHours,
      opts.routineEnabled ?? true,
      nav,
    );
  }

  return state;
}

/**
 * Synchronize a villager's deterministic position & phase whenever the Sun time-of-day slider
 * or the "Illustrative routine (not simulated)" toggle changes.
 */
export function syncVillagerToTimeOfDay(
  state: VillagerMotionState,
  timeOfDayHours: number,
  routineEnabled: boolean,
  nav: VillagerNavigationContext,
): void {
  state.lastSyncedHour = timeOfDayHours;
  state.lastRoutineEnabled = routineEnabled;

  if (state.mode === "authored_idle") {
    state.dailyPhase = "home";
    return;
  }

  const hasTarget = Boolean(state.routineTarget && state.routineRoute);
  const { phase, commuteProgress } = resolveDailyRoutinePhase(
    timeOfDayHours,
    state.scheduleOffsetH,
    hasTarget,
    routineEnabled,
  );
  state.dailyPhase = phase;

  if (!routineEnabled) {
    // Routine disabled: gather calmly at home doorstep or neighbour talking group
    if (state.homeTalkSlot) {
      state.x = state.homeTalkSlot.spotX;
      state.y = state.homeTalkSlot.spotY;
      state.yawRad = state.homeTalkSlot.faceYawRad;
      state.targetYawRad = state.homeTalkSlot.faceYawRad;
      state.strideBlend = 0;
    } else {
      state.x = state.anchorX;
      state.y = state.anchorY;
      state.yawRad = state.anchorYawRad;
      state.targetYawRad = state.anchorYawRad;
      state.strideBlend = 0;
    }
    state.pauseRemainingS = 1.5 + nextRand(state) * 3.5;
    return;
  }

  if (hasTarget && state.routineRoute && state.routineTarget) {
    const route = state.routineRoute;
    if (phase === "commute_out" || phase === "commute_home") {
      // Place directly along the cobbled path route at the deterministic commute fraction
      const frac = clamp(commuteProgress, 0.06, 0.94);
      state.routeDistM = frac * route.totalLen;
      const sample = samplePathAtDistance(route, state.routeDistM);
      const dirSign = phase === "commute_out" ? 1 : -1;
      state.x = sample.x;
      state.y = sample.y;
      state.yawRad = planarDirToYaw(sample.tx * dirSign, sample.ty * dirSign);
      state.targetYawRad = state.yawRad;
      state.strideBlend = 1;
      state.pauseRemainingS = 0;
    } else if (phase === "at_destination") {
      state.routeDistM = route.totalLen;
      if (state.routineTarget.kind === "school" && state.destTalkSlot) {
        state.x = state.destTalkSlot.spotX;
        state.y = state.destTalkSlot.spotY;
        state.yawRad = state.destTalkSlot.faceYawRad;
        state.targetYawRad = state.destTalkSlot.faceYawRad;
        state.targetX = state.destTalkSlot.spotX;
        state.targetY = state.destTalkSlot.spotY;
        state.pauseRemainingS = 2.0 + nextRand(state) * 4.0;
        state.strideBlend = 0;
      } else {
        // Farmer pottering around their household's cultivated field
        const [fx, fy] = pickFieldPotterSpot(state, state.routineTarget, nav);
        state.x = fx;
        state.y = fy;
        const [tx, ty] = pickFieldPotterSpot(state, state.routineTarget, nav);
        state.targetX = tx;
        state.targetY = ty;
        state.yawRad = planarDirToYaw(tx - fx, ty - fy);
        state.targetYawRad = state.yawRad;
        state.pauseRemainingS = nextRand(state) < 0.45 ? 1.5 + nextRand(state) * 3.0 : 0;
        state.strideBlend = state.pauseRemainingS > 0 ? 0 : 0.8;
      }
    } else {
      // Home phase (early morning or evening): gather at doorstep / neighbour talking group
      state.routeDistM = 0;
      if (state.homeTalkSlot) {
        state.x = state.homeTalkSlot.spotX;
        state.y = state.homeTalkSlot.spotY;
        state.yawRad = state.homeTalkSlot.faceYawRad;
        state.targetYawRad = state.homeTalkSlot.faceYawRad;
        state.strideBlend = 0;
      } else {
        state.x = state.anchorX;
        state.y = state.anchorY;
        state.yawRad = state.anchorYawRad;
        state.targetYawRad = state.anchorYawRad;
        state.strideBlend = 0;
      }
      state.pauseRemainingS = 1.5 + nextRand(state) * 3.5;
    }
  } else {
    // Villagers without a field/school link: chat in neighbour talking groups in morning/evening,
    // or stroll village lanes / yards during the day
    if (timeOfDayHours < 7.2 || timeOfDayHours >= 17.4) {
      if (state.homeTalkSlot) {
        state.x = state.homeTalkSlot.spotX;
        state.y = state.homeTalkSlot.spotY;
        state.yawRad = state.homeTalkSlot.faceYawRad;
        state.targetYawRad = state.homeTalkSlot.faceYawRad;
        state.strideBlend = 0;
      }
    }
  }
}

/**
 * Advance a villager's locomotion and compute their current articulated pose
 * (idle life: breathing, sway, weight shifts, head turns/nods, occasional gestures;
 * walking: procedural gait along cobbled paths or pottering around fields).
 */
export function stepVillagerMotion(
  state: VillagerMotionState,
  dt: number,
  elapsedS: number,
  nav: VillagerNavigationContext,
  routineOpts?: {
    timeOfDayHours: number;
    routineEnabled: boolean;
  },
): VillagerPose {
  const stepDt = clamp(dt, 0, 0.1);
  const routineEnabled = routineOpts?.routineEnabled ?? false;
  const timeOfDayHours = routineOpts?.timeOfDayHours;

  if (
    routineOpts !== undefined &&
    (state.lastSyncedHour === null ||
      Math.abs(state.lastSyncedHour - routineOpts.timeOfDayHours) > 0.05 ||
      state.lastRoutineEnabled !== routineOpts.routineEnabled)
  ) {
    syncVillagerToTimeOfDay(state, routineOpts.timeOfDayHours, routineOpts.routineEnabled, nav);
  }

  let isMoving = false;
  let isTalkingGroup = false;
  let isTendingField = false;
  let desiredYaw = state.targetYawRad;

  if (routineOpts !== undefined && !routineEnabled && state.mode !== "authored_idle") {
    // Routine OFF: stay calmly at doorstep / neighbour talking group with rich idle life
    isTalkingGroup = Boolean(state.homeTalkSlot);
    desiredYaw = state.homeTalkSlot ? state.homeTalkSlot.faceYawRad : state.anchorYawRad;
  } else if (
    routineEnabled &&
    state.routineTarget &&
    state.routineRoute &&
    state.mode !== "authored_idle"
  ) {
    const route = state.routineRoute;
    const target = state.routineTarget;

    if (state.dailyPhase === "commute_out" || state.dailyPhase === "commute_home") {
      // Walk steadily along the cobbled path route in the active commute direction
      const dirSign = state.dailyPhase === "commute_out" ? 1 : -1;
      const nextD = state.routeDistM + dirSign * state.walkSpeedMps * stepDt;
      if (state.dailyPhase === "commute_out" && nextD >= route.totalLen) {
        // Reached destination while slider stayed parked at morning: potter briefly near arrival
        state.routeDistM = route.totalLen;
        isTalkingGroup = target.kind === "school";
        isTendingField = target.kind === "field";
      } else if (state.dailyPhase === "commute_home" && nextD <= 0) {
        state.routeDistM = 0;
        isTalkingGroup = Boolean(state.homeTalkSlot);
        desiredYaw = state.homeTalkSlot ? state.homeTalkSlot.faceYawRad : state.anchorYawRad;
      } else {
        state.routeDistM = clamp(nextD, 0, route.totalLen);
        const sample = samplePathAtDistance(route, state.routeDistM);
        state.x = sample.x;
        state.y = sample.y;
        isMoving = true;
        desiredYaw = planarDirToYaw(sample.tx * dirSign, sample.ty * dirSign);
        state.targetYawRad = desiredYaw;
      }
    } else if (state.dailyPhase === "at_destination") {
      if (target.kind === "school") {
        // Schoolchildren & teachers gather in talking circles at the schoolyard
        isTalkingGroup = true;
        if (state.destTalkSlot) {
          desiredYaw = state.destTalkSlot.faceYawRad;
        }
      } else {
        // Farmers potter around their household's cultivated field
        isTendingField = true;
        if (state.pauseRemainingS > 0) {
          state.pauseRemainingS = Math.max(0, state.pauseRemainingS - stepDt);
          desiredYaw = state.targetYawRad;
        } else {
          const dx = state.targetX - state.x;
          const dy = state.targetY - state.y;
          const dist = Math.hypot(dx, dy);
          if (dist < 0.25) {
            state.pauseRemainingS = 2.8 + nextRand(state) * 4.5;
            const [nx, ny] = pickFieldPotterSpot(state, target, nav);
            state.targetX = nx;
            state.targetY = ny;
            state.targetYawRad = planarDirToYaw(target.x - state.x, target.y - state.y);
          } else {
            isMoving = true;
            const potterSpeed = state.walkSpeedMps * 0.65;
            const move = Math.min(dist, potterSpeed * stepDt);
            state.x += (dx / dist) * move;
            state.y += (dy / dist) * move;
            desiredYaw = planarDirToYaw(dx, dy);
            state.targetYawRad = desiredYaw;
          }
        }
      }
    } else {
      // Home phase (morning / evening): neighbour talking groups around cottage doorsteps
      isTalkingGroup = Boolean(state.homeTalkSlot);
      desiredYaw = state.homeTalkSlot ? state.homeTalkSlot.faceYawRad : state.anchorYawRad;
    }
  } else if (
    routineEnabled &&
    timeOfDayHours !== undefined &&
    (timeOfDayHours < 7.2 || timeOfDayHours >= 17.4) &&
    state.homeTalkSlot &&
    state.mode !== "authored_idle"
  ) {
    // Non-commuting neighbours gather in morning/evening talking groups
    isTalkingGroup = true;
    desiredYaw = state.homeTalkSlot.faceYawRad;
  } else if (state.mode === "path_walk") {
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
    // authored_idle: stay near authored coordinates with gentle occasional shift (<= 0.9m)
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

  // Smoothly turn yaw and blend walking stride
  const turnRate = isMoving ? 5.2 : 2.4;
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

  // Subtle idle breathing & weight shift
  const breathCycle = Math.sin(elapsedS * 1.65 + state.phase);
  const breathScaleY = 1.0 + breathCycle * 0.022 * invB + breathCycle * 0.01 * b;
  const breathScaleXZ = 1.0 - breathCycle * 0.012 * invB;
  const weightShift = Math.sin(elapsedS * 0.52 + state.phase * 1.7) * 0.032 * invB;

  // Periodic natural gesture window (more expressive when chatting in a neighbour group or tending crops)
  const gestPeriod = isTalkingGroup ? 5.4 : isTendingField ? 4.6 : 8.5;
  const gestSlot = ((elapsedS + state.phase * 1.9) % gestPeriod) / gestPeriod;
  const gestEnv =
    sstep(0.15, 0.25, gestSlot) * (1.0 - sstep(0.45, 0.58, gestSlot)) * invB;
  const gestWave = Math.sin(elapsedS * 4.4 + state.phase * 3.1);

  const leftLegRotX = sinStride * 0.52 * b;
  const rightLegRotX = -sinStride * 0.52 * b;

  // Arms: natural walking swing blended with idle sway, conversational gestures, or field tending
  const idleLeftArmX =
    Math.sin(elapsedS * 0.72 + state.phase + 1.1) * 0.06 -
    gestEnv * (isTalkingGroup ? 0.52 + 0.18 * gestWave : isTendingField ? 0.65 + 0.14 * gestWave : 0.34);
  const idleLeftArmZ = -0.05 - gestEnv * (isTalkingGroup ? 0.22 : 0.12);

  const idleRightArmX = state.hasBasket
    ? -0.26 + breathCycle * 0.03
    : Math.sin(elapsedS * 0.8 + state.phase) * 0.07 -
      gestEnv * (isTalkingGroup ? 0.44 - 0.16 * gestWave : isTendingField ? 0.58 : 0.28);
  const idleRightArmZ = 0.07 + gestEnv * (state.hasBasket ? 0.04 : isTalkingGroup ? 0.24 : 0.1);

  const walkRightArmX = state.hasBasket ? -0.28 + sinStride * 0.12 : sinStride * 0.42;

  const leftArmRotX = -sinStride * 0.42 * b + idleLeftArmX * invB;
  const leftArmRotZ = -0.03 * b + idleLeftArmZ * invB;
  const rightArmRotX = walkRightArmX * b + idleRightArmX * invB;
  const rightArmRotZ = 0.03 * b + idleRightArmZ * invB;

  const bounceM = absSinStride * 0.045 * state.heightScale * b + breathCycle * 0.008 * invB;
  const bodyRollRad = sinStride * 0.025 * b + weightShift;

  // Head turns & conversational nods
  const headYawRad = isTalkingGroup
    ? Math.sin(elapsedS * 0.65 + state.phase) * 0.26 * invB +
      Math.sin(elapsedS * 0.45 + state.phase) * 0.12 * b
    : Math.sin(elapsedS * 0.42 + state.phase) * (0.44 * invB + 0.14 * b);
  const headPitchRad =
    (isTalkingGroup
      ? Math.sin(elapsedS * 2.2 + state.phase * 2.3) * 0.09 * (0.35 + 0.65 * gestEnv)
      : isTendingField
        ? 0.18 * invB
        : Math.sin(elapsedS * 0.8 + state.phase) * 0.03) * invB;

  return {
    x: state.x,
    y: state.y,
    bounceM,
    yawRad: state.yawRad,
    bodyRollRad,
    breathScaleY,
    breathScaleXZ,
    leftLegRotX,
    rightLegRotX,
    leftArmRotX,
    leftArmRotZ,
    rightArmRotX,
    rightArmRotZ,
    headYawRad,
    headPitchRad,
  };
}
