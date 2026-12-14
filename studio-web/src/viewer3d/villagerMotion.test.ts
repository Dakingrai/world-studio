import { describe, expect, it } from "vitest";
import type {
  PlacedBuildingAsset,
  PlacedPathSpline,
  PlacedPersonAsset,
  PlacedRiverAsset,
} from "./sceneBuilder";
import {
  buildNavigationContext,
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
});
