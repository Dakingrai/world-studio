import { describe, expect, it } from "vitest";
import type {
  PlacedBuildingAsset,
  PlacedPathSpline,
  PlacedPersonAsset,
  PlacedRiverAsset,
} from "./sceneBuilder";
import {
  buildNavigationContext,
  buildTalkGroupSlots,
  createVillagerMotionState,
  stepVillagerMotion,
} from "./villagerMotion";

function makePerson(overrides: Partial<PlacedPersonAsset> = {}): PlacedPersonAsset {
  return {
    instanceId: "vil_1",
    name: "Amina",
    x: 20,
    y: 12,
    z: 5,
    faceDir: [1, 0],
    ageYears: 28,
    heightScale: 1.0,
    placementKind: "illustrative_dwelling",
    placementNote: null,
    seed: 12345,
    ...overrides,
  };
}

const samplePaths: PlacedPathSpline[] = [
  {
    id: "village_main_lane",
    points: [
      [0, 0, 0],
      [15, 2, 0],
      [30, -1, 0],
      [45, 1, 0],
    ],
    widthM: 2.5,
  },
];

const sampleBuildings: PlacedBuildingAsset[] = [
  {
    instanceId: "house_1",
    name: "House 1",
    kind: "house",
    materialKind: "stone",
    x: 20,
    y: 20,
    baseZ: 0,
    widthM: 6,
    depthM: 5,
    wallHeightM: 3,
    roofHeightM: 2,
    frontDir: [0, -1],
    storageRatio: null,
    stockKg: null,
    capacityKg: null,
    seed: 1,
  },
];

const sampleRivers: PlacedRiverAsset[] = [
  {
    instanceId: "river_1",
    name: "River",
    points: [
      [-10, -25, 0],
      [50, -25, 0],
    ],
    widthM: 6,
    maxDepthM: 2,
  },
];

describe("villagerMotion", () => {
  it("walks path walkers smoothly along cobbled paths with animated legs and arms", () => {
    const nav = buildNavigationContext(samplePaths, sampleBuildings, sampleRivers);
    const state = createVillagerMotionState(makePerson({ seed: 101 }), false, nav, 0);
    expect(state.mode).toBe("path_walk");

    const startX = state.x;
    const startY = state.y;
    let maxLegSwing = 0;
    let maxBounce = 0;
    let prevX = startX;
    let prevY = startY;
    let maxStepJump = 0;

    let t = 0;
    for (let i = 0; i < 600; i++) {
      const dt = 0.05;
      t += dt;
      const pose = stepVillagerMotion(state, dt, t, nav);
      const stepDist = Math.hypot(pose.x - prevX, pose.y - prevY);
      maxStepJump = Math.max(maxStepJump, stepDist);
      prevX = pose.x;
      prevY = pose.y;
      maxLegSwing = Math.max(maxLegSwing, Math.abs(pose.leftLegRotX));
      maxBounce = Math.max(maxBounce, pose.bounceM);
      // Legs always swing in opposite directions
      expect(pose.leftLegRotX).toBeCloseTo(-pose.rightLegRotX, 5);
    }

    expect(Math.hypot(state.x - startX, state.y - startY)).toBeGreaterThan(2.0);
    expect(maxStepJump).toBeLessThan(0.25); // smooth, no teleports
    expect(maxLegSwing).toBeGreaterThan(0.35);
    expect(maxBounce).toBeGreaterThan(0.02);
  });

  it("keeps yard strollers near their doorstep and out of building footprints", () => {
    const nav = buildNavigationContext(samplePaths, sampleBuildings, sampleRivers);
    // Index 2 is deterministically assigned yard_stroll
    const person = makePerson({ instanceId: "vil_yard", x: 20, y: 12, seed: 777 });
    const state = createVillagerMotionState(person, true, nav, 2);
    expect(state.mode).toBe("yard_stroll");

    let moved = false;
    let t = 0;
    for (let i = 0; i < 500; i++) {
      const dt = 0.05;
      t += dt;
      const pose = stepVillagerMotion(state, dt, t, nav);
      if (Math.hypot(pose.x - person.x, pose.y - person.y) > 0.5) {
        moved = true;
      }
      expect(Math.hypot(pose.x - person.x, pose.y - person.y)).toBeLessThanOrEqual(4.1);
      // Basket carrier holds right arm gently forward rather than swinging behind back
      expect(pose.rightArmRotX).toBeLessThan(0.05);
    }
    expect(moved).toBe(true);
  });

  it("keeps authored villagers close to their authored coordinates", () => {
    const nav = buildNavigationContext(samplePaths, sampleBuildings, sampleRivers);
    const person = makePerson({
      instanceId: "vil_authored",
      x: 10,
      y: 8,
      placementKind: "authored",
      seed: 999,
    });
    const state = createVillagerMotionState(person, false, nav, 0);
    expect(state.mode).toBe("authored_idle");

    let t = 0;
    for (let i = 0; i < 400; i++) {
      const dt = 0.05;
      t += dt;
      const pose = stepVillagerMotion(state, dt, t, nav);
      expect(Math.hypot(pose.x - person.x, pose.y - person.y)).toBeLessThanOrEqual(1.0);
    }
  });

  it("drives deterministic morning commute, midday field/school activity, evening return, and talking groups", () => {
    const nav = buildNavigationContext(samplePaths, sampleBuildings, sampleRivers);
    const farmer = makePerson({
      instanceId: "vil_farmer",
      x: 4,
      y: 4,
      ageYears: 32,
      seed: 404,
      routineTarget: {
        kind: "field",
        targetId: "field_north",
        x: 42,
        y: 6,
        radiusM: 8,
        minX: 36,
        minY: 0,
        maxX: 48,
        maxY: 12,
      },
    });
    const child = makePerson({
      instanceId: "vil_child",
      x: 6,
      y: 4,
      ageYears: 9,
      heightScale: 0.72,
      seed: 505,
      routineTarget: {
        kind: "school",
        targetId: "school_1",
        x: 40,
        y: -4,
        radiusM: 4.5,
      },
    });
    const child2 = makePerson({
      instanceId: "vil_child_2",
      x: 8,
      y: 4,
      ageYears: 10,
      heightScale: 0.75,
      seed: 606,
      routineTarget: {
        kind: "school",
        targetId: "school_1",
        x: 40,
        y: -4,
        radiusM: 4.5,
      },
    });

    const { homeSlots, schoolSlots } = buildTalkGroupSlots([farmer, child, child2], nav);
    expect(schoolSlots.size).toBe(2);
    expect(homeSlots.size).toBeGreaterThanOrEqual(2);

    const farmerState = createVillagerMotionState(farmer, false, nav, 0, {
      homeTalkSlot: homeSlots.get(farmer.instanceId) ?? null,
      timeOfDayHours: 8.0,
      routineEnabled: true,
    });
    const childState = createVillagerMotionState(child, false, nav, 1, {
      homeTalkSlot: homeSlots.get(child.instanceId) ?? null,
      destTalkSlot: schoolSlots.get(child.instanceId) ?? null,
      timeOfDayHours: 8.0,
      routineEnabled: true,
    });

    // Morning (~08:00): commuting along the cobbled path
    expect(farmerState.dailyPhase).toBe("commute_out");
    expect(childState.dailyPhase).toBe("commute_out");
    const morningPose = stepVillagerMotion(farmerState, 0.05, 1.0, nav, {
      timeOfDayHours: 8.0,
      routineEnabled: true,
    });
    expect(Math.hypot(morningPose.x - farmer.x, morningPose.y - farmer.y)).toBeGreaterThan(3.0);

    // Midday (12:30): farmer pottering in field, child gathered at schoolyard
    const middayFarmer = stepVillagerMotion(farmerState, 0.05, 2.0, nav, {
      timeOfDayHours: 12.5,
      routineEnabled: true,
    });
    const middayChild = stepVillagerMotion(childState, 0.05, 2.0, nav, {
      timeOfDayHours: 12.5,
      routineEnabled: true,
    });
    expect(farmerState.dailyPhase).toBe("at_destination");
    expect(childState.dailyPhase).toBe("at_destination");
    expect(middayFarmer.x).toBeGreaterThanOrEqual(35);
    expect(middayFarmer.x).toBeLessThanOrEqual(49);
    expect(Math.hypot(middayChild.x - 40, middayChild.y - -4)).toBeLessThan(3.0);

    // Evening (18:15): back home near doorstep/talking group with idle breathing & gestures
    const eveFarmer = stepVillagerMotion(farmerState, 0.05, 4.0, nav, {
      timeOfDayHours: 18.25,
      routineEnabled: true,
    });
    expect(farmerState.dailyPhase).toBe("home");
    expect(Math.hypot(eveFarmer.x - farmer.x, eveFarmer.y - farmer.y)).toBeLessThan(6.0);
    expect(eveFarmer.breathScaleY).not.toBe(1.0);

    // Routine disabled at midday: stays near home instead of commuting to field
    const disabledMidday = stepVillagerMotion(farmerState, 0.05, 5.0, nav, {
      timeOfDayHours: 12.5,
      routineEnabled: false,
    });
    expect(farmerState.dailyPhase).toBe("home");
    expect(Math.hypot(disabledMidday.x - farmer.x, disabledMidday.y - farmer.y)).toBeLessThan(6.0);
  });
});
