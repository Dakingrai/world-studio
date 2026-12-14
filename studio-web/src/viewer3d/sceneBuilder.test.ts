import * as THREE from "three";
import { describe, expect, it } from "vitest";
import type { DefinitionRecord, InstanceRecord, RegisteredArchetype } from "../api";
import type { LayerRenderState } from "../map/PlanarMapCanvas";
import { chunkKey } from "../map/coords";
import { createEmptyTile } from "../map/wsr1";
import { buildWorldScene3D } from "./sceneBuilder";

function makeProvenance(value: unknown, siUnit: string | null = null) {
  return {
    value,
    si_unit: siUnit,
    epistemic_state: "authored" as const,
    simulated_value: null,
    producing_rule_id: null,
    producing_rule_version: null,
  };
}

const TEST_ARCHETYPES: RegisteredArchetype[] = [
  {
    world_id: "w1",
    archetype_id: "river_reach",
    archetype_version: 1,
    spec: {
      archetype_id: "river_reach",
      kind: "instance_only",
      roles: ["surface_water"],
      display_name: "River",
      description: "",
      definition_fields: [],
      instance_fields: [
        {
          name: "channel_width_m",
          label: "Width",
          field_type: "float",
          si_unit: "m",
          display_unit: null,
          min_value: 0,
          max_value: null,
          enum_values: null,
          derived_by_rule: null,
          required: false,
          description: "",
        },
      ],
      allowed_relationships: [],
      geometry: { allowed_geometry_types: ["LineString"], geometry_required: true },
    },
    spec_sha256: "s1",
    source_filename: null,
    registered_event_seq: 1,
    registered_at: "2026-01-01T00:00:00Z",
  },
  {
    world_id: "w1",
    archetype_id: "plant_species",
    archetype_version: 1,
    spec: {
      archetype_id: "plant_species",
      kind: "entity_pair",
      roles: ["habitat_species"],
      display_name: "Plant",
      description: "",
      definition_fields: [],
      instance_fields: [
        {
          name: "growth_progress",
          label: "Growth",
          field_type: "float",
          semantics: "crop_growth_progress",
          si_unit: "1",
          display_unit: null,
          min_value: 0,
          max_value: 1,
          enum_values: null,
          derived_by_rule: null,
          required: false,
          description: "",
        },
        {
          name: "health",
          label: "Health",
          field_type: "float",
          semantics: "crop_health",
          si_unit: "1",
          display_unit: null,
          min_value: 0,
          max_value: 1,
          enum_values: null,
          derived_by_rule: null,
          required: false,
          description: "",
        },
        {
          name: "harvestable_kg",
          label: "Yield",
          field_type: "float",
          semantics: "harvestable_yield_mass",
          si_unit: "kg",
          display_unit: null,
          min_value: 0,
          max_value: null,
          enum_values: null,
          derived_by_rule: null,
          required: false,
          description: "",
        },
      ],
      allowed_relationships: [],
      geometry: { allowed_geometry_types: ["Point", "Polygon"], geometry_required: true },
    },
    spec_sha256: "s2",
    source_filename: null,
    registered_event_seq: 2,
    registered_at: "2026-01-01T00:00:00Z",
  },
  {
    world_id: "w1",
    archetype_id: "granary_store",
    archetype_version: 1,
    spec: {
      archetype_id: "granary_store",
      kind: "instance_only",
      roles: ["storage"],
      display_name: "Granary",
      description: "",
      definition_fields: [],
      instance_fields: [
        {
          name: "capacity_kg",
          label: "Capacity",
          field_type: "float",
          semantics: "storage_capacity_mass",
          si_unit: "kg",
          display_unit: null,
          min_value: 0,
          max_value: null,
          enum_values: null,
          derived_by_rule: null,
          required: true,
          description: "",
        },
        {
          name: "stock_kg",
          label: "Stock",
          field_type: "float",
          semantics: "food_stock_mass",
          si_unit: "kg",
          display_unit: null,
          min_value: 0,
          max_value: null,
          enum_values: null,
          derived_by_rule: null,
          required: true,
          description: "",
        },
      ],
      allowed_relationships: [],
      geometry: { allowed_geometry_types: ["Point"], geometry_required: true },
    },
    spec_sha256: "s3",
    source_filename: null,
    registered_event_seq: 3,
    registered_at: "2026-01-01T00:00:00Z",
  },
  {
    world_id: "w1",
    archetype_id: "village_building",
    archetype_version: 1,
    spec: {
      archetype_id: "village_building",
      kind: "instance_only",
      roles: [],
      display_name: "Building",
      description: "",
      definition_fields: [],
      instance_fields: [
        {
          name: "building_kind",
          label: "Kind",
          field_type: "string",
          si_unit: null,
          display_unit: null,
          min_value: null,
          max_value: null,
          enum_values: null,
          derived_by_rule: null,
          required: true,
          description: "",
        },
        {
          name: "primary_material_id",
          label: "Material",
          field_type: "string",
          si_unit: null,
          display_unit: null,
          min_value: null,
          max_value: null,
          enum_values: null,
          derived_by_rule: null,
          required: true,
          description: "",
        },
      ],
      allowed_relationships: [],
      geometry: { allowed_geometry_types: ["Point"], geometry_required: true },
    },
    spec_sha256: "s4",
    source_filename: null,
    registered_event_seq: 4,
    registered_at: "2026-01-01T00:00:00Z",
  },
];

const TEST_DEFINITIONS: DefinitionRecord[] = [
  {
    world_id: "w1",
    definition_id: "paddy_rice",
    definition_version: 1,
    archetype_id: "plant_species",
    archetype_version: 1,
    name: "Paddy Rice",
    slug: "paddy_rice",
    properties: {},
    is_archived: false,
    bound_instance_count: 1,
    created_event_seq: 5,
    created_at: "2026-01-01T00:00:00Z",
  },
];

describe("M4a Read-Only 3D Scene Builder & Orbit Ray-Picking", () => {
  it("skips masked-unknown elevation cells (ADR-002) and stitches valid terrain cells", () => {
    const tile = createEmptyTile(8);
    // Mark top half valid (elevation = 15m), leave bottom half unknown (valid = 0)
    for (let r = 4; r < 8; r++) {
      for (let c = 0; c < 8; c++) {
        const idx = r * 8 + c;
        tile.valid[idx] = 1;
        tile.values[idx] = 15.0;
      }
    }

    const elevLayer: LayerRenderState = {
      layer: {
        world_id: "w1",
        layer_id: "elevation",
        name: "Elevation",
        kind: "authored",
        cell_size_m: 32,
        si_unit: "m",
        value_min: null,
        value_max: null,
      },
      visible: true,
      opacity: 1,
      chunks: new Map([[chunkKey(0, 0), tile]]),
    };

    const scene = buildWorldScene3D({
      chunkSizeM: 256,
      activeChunks: new Set([chunkKey(0, 0)]),
      layers: [elevLayer],
      archetypes: TEST_ARCHETYPES,
      definitions: TEST_DEFINITIONS,
      instances: [],
      verticalExaggeration: 1.0,
    });

    // 32 out of 64 cells were unknown -> skipped, never coerced to 0m!
    expect(scene.stats.unknownTerrainCellsSkipped).toBe(32);
    expect(scene.stats.terrainTriangles).toBe(7 * 3 * 2); // 7 cols * 3 interior quad rows * 2 tris
    expect(scene.sampleTerrainZ(64, 32)).toBeNull(); // inside unknown bottom half
    expect(scene.sampleTerrainZ(64, 192)).toBeCloseTo(15.0, 4); // inside valid top half
  });

  it("scales crop field 3D height by growth_progress, computes storage ratio, extrudes river, and ray-picks entities", () => {
    const tile = createEmptyTile(8);
    tile.valid.fill(1);
    tile.values.fill(12.0);
    const elevLayer: LayerRenderState = {
      layer: {
        world_id: "w1",
        layer_id: "elevation",
        name: "Elevation",
        kind: "authored",
        cell_size_m: 32,
        si_unit: "m",
        value_min: null,
        value_max: null,
      },
      visible: true,
      opacity: 1,
      chunks: new Map([["0,0", tile]]),
    };

    const makeInstances = (cropProgress: number): InstanceRecord[] => [
      {
        world_id: "w1",
        instance_id: "river_1",
        archetype_id: "river_reach",
        archetype_version: 1,
        definition_id: null,
        definition_version: null,
        is_singleton: false,
        name: "Emerald River",
        properties: { channel_width_m: makeProvenance(16.0, "m") },
        geometry: {
          geometry_type: "LineString",
          coordinates: [
            [20, 10],
            [20, 240],
          ],
        },
        created_event_seq: 1,
        updated_event_seq: 1,
      },
      {
        world_id: "w1",
        instance_id: "field_1",
        archetype_id: "plant_species",
        archetype_version: 1,
        definition_id: "paddy_rice",
        definition_version: 1,
        is_singleton: false,
        name: "Floodplain Paddy",
        properties: {
          growth_progress: makeProvenance(cropProgress, "1"),
          health: makeProvenance(1.0, "1"),
          harvestable_kg: makeProvenance(cropProgress >= 1 ? 200 : 0, "kg"),
        },
        geometry: {
          geometry_type: "Polygon",
          coordinates: [
            [
              [40, 40],
              [60, 40],
              [60, 60],
              [40, 60],
              [40, 40],
            ],
          ],
        },
        created_event_seq: 2,
        updated_event_seq: 2,
      },
      {
        world_id: "w1",
        instance_id: "granary_1",
        archetype_id: "granary_store",
        archetype_version: 1,
        definition_id: null,
        definition_version: null,
        is_singleton: false,
        name: "Stone Granary",
        properties: {
          capacity_kg: makeProvenance(4000, "kg"),
          stock_kg: makeProvenance(1000, "kg"),
        },
        geometry: { geometry_type: "Point", coordinates: [90, 90] },
        created_event_seq: 3,
        updated_event_seq: 3,
      },
      {
        world_id: "w1",
        instance_id: "school_1",
        archetype_id: "village_building",
        archetype_version: 1,
        definition_id: null,
        definition_version: null,
        is_singleton: false,
        name: "Riverstone School",
        properties: {
          building_kind: makeProvenance("school"),
          primary_material_id: makeProvenance("mat_cut_stone"),
        },
        geometry: { geometry_type: "Point", coordinates: [120, 120] },
        created_event_seq: 4,
        updated_event_seq: 4,
      },
    ];

    const earlyScene = buildWorldScene3D({
      chunkSizeM: 256,
      activeChunks: new Set([chunkKey(0, 0)]),
      layers: [elevLayer],
      archetypes: TEST_ARCHETYPES,
      definitions: TEST_DEFINITIONS,
      instances: makeInstances(0.05),
      verticalExaggeration: 1.0,
    });
    const ripeScene = buildWorldScene3D({
      chunkSizeM: 256,
      activeChunks: new Set([chunkKey(0, 0)]),
      layers: [elevLayer],
      archetypes: TEST_ARCHETYPES,
      definitions: TEST_DEFINITIONS,
      instances: makeInstances(1.0),
      verticalExaggeration: 1.0,
    });

    expect(ripeScene.waterMesh.triangleCount).toBeGreaterThan(10);

    const earlyField = earlyScene.pickables.find((p) => p.instanceId === "field_1")!;
    const ripeField = ripeScene.pickables.find((p) => p.instanceId === "field_1")!;
    expect(ripeField.bounds.max[2]).toBeGreaterThan(earlyField.bounds.max[2] + 1.0);

    const granary = ripeScene.pickables.find((p) => p.instanceId === "granary_1")!;
    expect(granary.storageRatio).toBeCloseTo(0.25, 5);

    const school = ripeScene.pickables.find((p) => p.instanceId === "school_1")!;
    expect(school.visualKind).toBe("school");

    // Verify Three.js Z-up PerspectiveCamera projection & Raycaster hit the granary AABB
    const cam = new THREE.PerspectiveCamera(45, 800 / 600, 1.5, 5000);
    cam.up.set(0, 0, 1);
    cam.position.set(-120, -120, 180);
    cam.lookAt(128, 128, 12);
    cam.updateMatrixWorld();

    const center3d = new THREE.Vector3(
      0.5 * (granary.bounds.min[0] + granary.bounds.max[0]),
      0.5 * (granary.bounds.min[1] + granary.bounds.max[1]),
      0.5 * (granary.bounds.min[2] + granary.bounds.max[2]),
    );
    const projected = center3d.clone().project(cam);
    expect(Math.abs(projected.x)).toBeLessThan(1.0);
    expect(Math.abs(projected.y)).toBeLessThan(1.0);

    const raycaster = new THREE.Raycaster();
    raycaster.setFromCamera(new THREE.Vector2(projected.x, projected.y), cam);
    const box = new THREE.Box3(
      new THREE.Vector3(...granary.bounds.min),
      new THREE.Vector3(...granary.bounds.max),
    );
    const hitPt = raycaster.ray.intersectBox(box, new THREE.Vector3());
    expect(hitPt).not.toBeNull();
  });
});
