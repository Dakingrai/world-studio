import * as THREE from "three";
import { describe, expect, it } from "vitest";
import type {
  DefinitionRecord,
  InstanceRecord,
  RegisteredArchetype,
  RelationshipRecord,
} from "../api";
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
      chunks: new Map([[chunkKey(0, 0), tile]]),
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

  it("supports Polygon + height_m buildings, dwelling-relative villager placement, seamless riverbed carving, and non-entity ambient flora", () => {
    const tile0 = createEmptyTile(8);
    const tile1 = createEmptyTile(8);
    tile0.valid.fill(1);
    tile1.valid.fill(1);
    tile0.values.fill(20.0);
    tile1.values.fill(20.0);
    // Mark quadrant (r < 2) in chunk (1,0) as unknown -> ambient flora must never scatter there
    for (let r = 0; r < 2; r++) {
      for (let c = 0; c < 8; c++) {
        tile1.valid[r * 8 + c] = 0;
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
      chunks: new Map([
        [chunkKey(0, 0), tile0],
        [chunkKey(1, 0), tile1],
      ]),
    };

    const extraArchs: RegisteredArchetype[] = [
      ...TEST_ARCHETYPES,
      {
        world_id: "w1",
        archetype_id: "villager",
        archetype_version: 1,
        spec: {
          archetype_id: "villager",
          kind: "instance_only",
          roles: ["inhabitant"],
          display_name: "Villager",
          description: "",
          definition_fields: [],
          instance_fields: [
            {
              name: "age_years",
              label: "Age",
              field_type: "float",
              semantics: "inhabitant_age",
              si_unit: "yr",
              display_unit: null,
              min_value: 0,
              max_value: null,
              enum_values: null,
              derived_by_rule: null,
              required: true,
              description: "",
            },
          ],
          relationships: [{ name: "member_of", semantics: "member_of", description: "" }],
          allowed_relationships: [],
          geometry: { allowed_geometry_types: ["Point"], geometry_required: false },
        },
        spec_sha256: "s5",
        source_filename: null,
        registered_event_seq: 5,
        registered_at: "2026-01-01T00:00:00Z",
      },
      {
        world_id: "w1",
        archetype_id: "household",
        archetype_version: 1,
        spec: {
          archetype_id: "household",
          kind: "instance_only",
          roles: [],
          display_name: "Household",
          description: "",
          definition_fields: [],
          instance_fields: [],
          relationships: [{ name: "lives_in", semantics: null, description: "" }],
          allowed_relationships: [],
          geometry: { allowed_geometry_types: [], geometry_required: false },
        },
        spec_sha256: "s6",
        source_filename: null,
        registered_event_seq: 6,
        registered_at: "2026-01-01T00:00:00Z",
      },
    ];

    const unknownHeight = {
      value: null,
      si_unit: "m",
      epistemic_state: "unknown" as const,
      simulated_value: null,
      producing_rule_id: null,
      producing_rule_version: null,
    };

    const instances: InstanceRecord[] = [
      // River crossing chunk boundary x = 256m horizontally at y = 128m
      {
        world_id: "w1",
        instance_id: "river_cross",
        archetype_id: "river_reach",
        archetype_version: 1,
        definition_id: null,
        definition_version: null,
        is_singleton: false,
        name: "Cross-Chunk River",
        properties: { channel_width_m: makeProvenance(18.0, "m") },
        geometry: {
          geometry_type: "LineString",
          coordinates: [
            [180, 128],
            [340, 128],
          ],
        },
        created_event_seq: 1,
        updated_event_seq: 1,
      },
      // Polygon house with authored height_m = 6.0m
      {
        world_id: "w1",
        instance_id: "house_poly",
        archetype_id: "village_building",
        archetype_version: 1,
        definition_id: null,
        definition_version: null,
        is_singleton: false,
        name: "Polygon Stone House",
        properties: {
          building_kind: makeProvenance("dwelling_house"),
          primary_material_id: makeProvenance("mat_cut_stone"),
          height_m: makeProvenance(6.0, "m"),
        },
        geometry: {
          geometry_type: "Polygon",
          coordinates: [
            [
              [70, 56],
              [82, 56],
              [82, 64],
              [70, 64],
              [70, 56],
            ],
          ],
        },
        created_event_seq: 2,
        updated_event_seq: 2,
      },
      // Point house with unknown height_m -> falls back visually without mutating properties
      {
        world_id: "w1",
        instance_id: "house_point",
        archetype_id: "village_building",
        archetype_version: 1,
        definition_id: null,
        definition_version: null,
        is_singleton: false,
        name: "Point Fallback House",
        properties: {
          building_kind: makeProvenance("dwelling_house"),
          primary_material_id: makeProvenance("mat_timber_wood"),
          height_m: unknownHeight,
        },
        geometry: { geometry_type: "Point", coordinates: [120, 60] },
        created_event_seq: 3,
        updated_event_seq: 3,
      },
      {
        world_id: "w1",
        instance_id: "hh_1",
        archetype_id: "household",
        archetype_version: 1,
        definition_id: null,
        definition_version: null,
        is_singleton: false,
        name: "Household 1",
        properties: {},
        geometry: null,
        created_event_seq: 4,
        updated_event_seq: 4,
      },
      // Villager without authored Point -> placed near house_poly via member_of -> lives_in
      {
        world_id: "w1",
        instance_id: "v_dwelling",
        archetype_id: "villager",
        archetype_version: 1,
        definition_id: null,
        definition_version: null,
        is_singleton: false,
        name: "Amina",
        properties: { age_years: makeProvenance(34.0, "yr") },
        geometry: null,
        created_event_seq: 5,
        updated_event_seq: 5,
      },
      // Villager with explicit authored Point -> exact authored placement
      {
        world_id: "w1",
        instance_id: "v_authored",
        archetype_id: "villager",
        archetype_version: 1,
        definition_id: null,
        definition_version: null,
        is_singleton: false,
        name: "Bako",
        properties: { age_years: makeProvenance(28.0, "yr") },
        geometry: { geometry_type: "Point", coordinates: [42, 190] },
        created_event_seq: 6,
        updated_event_seq: 6,
      },
    ];

    const relationships: RelationshipRecord[] = [
      {
        world_id: "w1",
        relationship_id: "r1",
        rel_type: "member_of",
        source_kind: "instance",
        source_id: "v_dwelling",
        target_kind: "instance",
        target_id: "hh_1",
        properties: {},
        is_deleted: false,
        created_event_seq: 7,
        updated_event_seq: 7,
      },
      {
        world_id: "w1",
        relationship_id: "r2",
        rel_type: "lives_in",
        source_kind: "instance",
        source_id: "hh_1",
        target_kind: "instance",
        target_id: "house_poly",
        properties: {},
        is_deleted: false,
        created_event_seq: 8,
        updated_event_seq: 8,
      },
    ];

    const buildArgs = {
      chunkSizeM: 256,
      activeChunks: new Set([chunkKey(0, 0), chunkKey(1, 0)]),
      layers: [elevLayer],
      archetypes: extraArchs,
      definitions: TEST_DEFINITIONS,
      instances,
      relationships,
      prngSeed: 202603,
      showAmbientFlora: true,
      verticalExaggeration: 1.0,
    };

    const sceneA = buildWorldScene3D(buildArgs);
    const sceneB = buildWorldScene3D(buildArgs);

    // 1. Deterministic scene & ambient flora output; ambient flora emits zero pickables
    expect(sceneA.stats.ambientFloraCount).toBeGreaterThan(0);
    expect(sceneA.opaqueMesh.vertices).toEqual(sceneB.opaqueMesh.vertices);
    expect(sceneA.pickables.length).toBe(5); // river + 2 houses + 2 villagers (no household, no ambient trees)

    // 2. Unknown height_m remained unknown in source instance while Polygon height_m extruded taller
    expect(instances[2].properties.height_m.epistemic_state).toBe("unknown");
    expect(instances[2].properties.height_m.value).toBeNull();
    const polyHouse = sceneA.pickables.find((p) => p.instanceId === "house_poly")!;
    const ptHouse = sceneA.pickables.find((p) => p.instanceId === "house_point")!;
    expect(polyHouse.bounds.max[2]).toBeGreaterThan(ptHouse.bounds.max[2] + 2.0);

    // 3. Inhabitant placement provenance distinguishes authored vs illustrative dwelling placement
    const vDwelling = sceneA.pickables.find((p) => p.instanceId === "v_dwelling")!;
    const vAuthored = sceneA.pickables.find((p) => p.instanceId === "v_authored")!;
    expect(vDwelling.placementKind).toBe("illustrative_dwelling");
    expect(vDwelling.placementNote).toContain("Polygon Stone House");
    expect(Math.hypot(vDwelling.labelAnchor[0] - 76, vDwelling.labelAnchor[1] - 60)).toBeLessThan(15);
    expect(vAuthored.placementKind).toBe("authored");
    expect(vAuthored.labelAnchor[0]).toBeCloseTo(42, 4);
    expect(vAuthored.labelAnchor[1]).toBeCloseTo(190, 4);

    // 4. Seamless cross-chunk riverbed depression across chunk border x = 256m
    const zLeftEdge = sceneA.sampleTerrainZ(255.99, 128)!;
    const zRightEdge = sceneA.sampleTerrainZ(256.01, 128)!;
    expect(zLeftEdge).toBeLessThan(19.0);
    expect(Math.abs(zLeftEdge - zRightEdge)).toBeLessThan(1e-3);
    expect(sceneA.sampleTerrainZ(300, 16)).toBeNull(); // unknown cells in chunk (1,0) remain null

    // 5. M4b asset-kit placements, cobbled village lane, and eye-level walking + From Above camera presets
    expect(sceneA.placedAssets.buildings.length).toBe(2);
    expect(sceneA.placedAssets.people.length).toBe(2);
    expect(sceneA.placedAssets.rivers.length).toBe(1);
    expect(sceneA.placedAssets.paths.length).toBeGreaterThanOrEqual(1);
    expect(sceneA.cameraPresets[0].id).toBe("walking_village");
    const walkCamZ = sceneA.cameraPresets[0].position[2];
    const walkGroundZ =
      sceneA.sampleTerrainZ(
        sceneA.cameraPresets[0].position[0],
        sceneA.cameraPresets[0].position[1],
      ) ?? 20.0;
    expect(walkCamZ - walkGroundZ).toBeCloseTo(1.78, 1);
    const abovePreset = sceneA.cameraPresets.find((p) => p.id === "from_above");
    expect(abovePreset).toBeDefined();
    expect(abovePreset!.position[2]).toBeGreaterThan(walkCamZ + 20);
  });

  it("keeps illustrative trees invariant across wet vs dry seasons and keeps Wide Valley within clear view", () => {
    const elevTile = createEmptyTile(8);
    elevTile.valid.fill(1);
    elevTile.values.fill(18.0);

    const makeRaster = (layerId: string, fillVal: number): LayerRenderState => {
      const t = createEmptyTile(8);
      t.valid.fill(1);
      t.values.fill(fillVal);
      return {
        layer: {
          world_id: "w1",
          layer_id: layerId,
          name: layerId,
          kind: "derived",
          cell_size_m: 32,
          si_unit: "1",
          value_min: 0,
          value_max: 1,
        },
        visible: true,
        opacity: 1,
        chunks: new Map([[chunkKey(0, 0), t]]),
      };
    };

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
      chunks: new Map([[chunkKey(0, 0), elevTile]]),
    };

    const wetScene = buildWorldScene3D({
      chunkSizeM: 256,
      activeChunks: new Set([chunkKey(0, 0)]),
      layers: [elevLayer, makeRaster("soil_moisture", 0.9), makeRaster("suitability__paddy_rice__v1", 0.95)],
      archetypes: TEST_ARCHETYPES,
      definitions: TEST_DEFINITIONS,
      instances: [],
      prngSeed: 42,
      showAmbientFlora: true,
    });

    const dryScene = buildWorldScene3D({
      chunkSizeM: 256,
      activeChunks: new Set([chunkKey(0, 0)]),
      layers: [elevLayer, makeRaster("soil_moisture", 0.08), makeRaster("suitability__paddy_rice__v1", 0.02)],
      archetypes: TEST_ARCHETYPES,
      definitions: TEST_DEFINITIONS,
      instances: [],
      prngSeed: 42,
      showAmbientFlora: true,
    });

    expect(wetScene.placedAssets.ambientTrees.length).toBeGreaterThan(0);
    expect(dryScene.placedAssets.ambientTrees).toEqual(wetScene.placedAssets.ambientTrees);

    const widePreset = wetScene.cameraPresets.find((p) => p.id === "wide_valley");
    expect(widePreset).toBeDefined();
    const camDist = Math.hypot(
      widePreset!.position[0] - widePreset!.target[0],
      widePreset!.position[1] - widePreset!.target[1],
      widePreset!.position[2] - widePreset!.target[2],
    );
    expect(camDist).toBeGreaterThan(80);
    expect(camDist).toBeLessThan(340);
  });

  it("dispatches authoritative pastoral entities (livestock, pastures with gates, shelters, well, bridge, troughs, barriers, authored paths)", () => {
    const elevTile = createEmptyTile(8);
    elevTile.valid.fill(1);
    elevTile.values.fill(14.0);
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
      chunks: new Map([[chunkKey(0, 0), elevTile]]),
    };

    const mkInst = (
      id: string,
      archId: string,
      name: string,
      geometry: InstanceRecord["geometry"],
      props: Record<string, unknown>,
    ): InstanceRecord => ({
      world_id: "w1",
      instance_id: id,
      archetype_id: archId,
      archetype_version: 1,
      definition_id: null,
      definition_version: null,
      is_singleton: false,
      name,
      geometry,
      properties: Object.fromEntries(
        Object.entries(props).map(([k, v]) => [k, makeProvenance(v as string | number)]),
      ),
      created_event_seq: 1,
      updated_event_seq: 1,
    });

    const pastoralInstances: InstanceRecord[] = [
      mkInst(
        "path_main",
        "path",
        "Village Main Lane",
        {
          geometry_type: "LineString",
          coordinates: [
            [40, 60],
            [80, 62],
            [120, 65],
          ],
        },
        { surface: "cobble", width_m: 2.6 },
      ),
      mkInst(
        "path_pasture",
        "path",
        "Pasture Track",
        {
          geometry_type: "LineString",
          coordinates: [
            [80, 62],
            [82, 92],
          ],
        },
        { surface: "dirt", width_m: 1.6 },
      ),
      mkInst(
        "pasture_cattle",
        "pasture",
        "Lower Cattle Meadow",
        {
          geometry_type: "Polygon",
          coordinates: [
            [
              [70, 94],
              [104, 94],
              [104, 122],
              [70, 122],
              [70, 94],
            ],
          ],
        },
        { enclosure_style: "split_rail" },
      ),
      mkInst(
        "barn_cattle",
        "building",
        "Cattle Barn",
        {
          geometry_type: "Polygon",
          coordinates: [
            [
              [92, 114],
              [102, 114],
              [102, 121],
              [92, 121],
              [92, 114],
            ],
          ],
        },
        { building_kind: "barn", primary_material_id: "wood", height_m: 3.4 },
      ),
      mkInst(
        "cow_bessie",
        "livestock",
        "Bessie",
        { geometry_type: "Point", coordinates: [84, 106] },
        { species: "cow", coat_color: "spotted", age_years: 5 },
      ),
      mkInst("goat_pip", "livestock", "Pip", null, { species: "goat", age_years: 2 }),
      mkInst(
        "horse_chestnut",
        "livestock",
        "Chestnut",
        { geometry_type: "Point", coordinates: [50, 74] },
        { species: "horse", coat_color: "chestnut", age_years: 6 },
      ),
      mkInst(
        "well_square",
        "fixture",
        "Village Well",
        { geometry_type: "Point", coordinates: [80, 64] },
        { fixture_kind: "well" },
      ),
      mkInst(
        "trough_cattle",
        "fixture",
        "Meadow Trough",
        { geometry_type: "Point", coordinates: [88, 112] },
        { fixture_kind: "water_trough" },
      ),
      mkInst(
        "haystack_1",
        "fixture",
        "Barn Haystack",
        { geometry_type: "Point", coordinates: [90, 118] },
        { fixture_kind: "haystack" },
      ),
      mkInst(
        "bridge_south",
        "structure",
        "South Footbridge",
        {
          geometry_type: "LineString",
          coordinates: [
            [80, 38],
            [80, 24],
          ],
        },
        { structure_kind: "bridge", width_m: 2.2, primary_material_id: "wood" },
      ),
      mkInst(
        "wall_yard",
        "barrier",
        "Cottage Stone Wall",
        {
          geometry_type: "LineString",
          coordinates: [
            [56, 56],
            [68, 56],
          ],
        },
        { barrier_kind: "stone_wall" },
      ),
    ];

    const scene = buildWorldScene3D({
      chunkSizeM: 256,
      activeChunks: new Set([chunkKey(0, 0)]),
      layers: [elevLayer],
      archetypes: TEST_ARCHETYPES,
      definitions: TEST_DEFINITIONS,
      instances: pastoralInstances,
      relationships: [
        {
          world_id: "w1",
          relationship_id: "rel_1",
          rel_type: "kept_at",
          source_kind: "instance",
          source_id: "goat_pip",
          target_kind: "instance",
          target_id: "pasture_cattle",
          properties: {},
          is_deleted: false,
          created_event_seq: 1,
          updated_event_seq: 1,
        },
      ],
      prngSeed: 7,
    });

    // Authored paths replace inferred lane
    expect(scene.placedAssets.paths.length).toBe(2);
    expect(scene.placedAssets.paths.every((p) => p.isAuthoritative)).toBe(true);
    expect(scene.placedAssets.paths.map((p) => p.surface).sort()).toEqual(["cobble", "dirt"]);

    // Livestock (authored Point + pasture-linked)
    expect(scene.placedAssets.livestock.length).toBe(3);
    expect(scene.placedAssets.livestock.map((l) => l.species).sort()).toEqual(["cow", "goat", "horse"]);
    const pip = scene.placedAssets.livestock.find((l) => l.instanceId === "goat_pip")!;
    expect(pip.pastureId).toBe("pasture_cattle");
    expect(pip.x).toBeGreaterThan(70);
    expect(pip.x).toBeLessThan(104);

    // Pastures, shelters, fixtures, bridges, barriers
    expect(scene.placedAssets.pastures.length).toBe(1);
    expect(scene.placedAssets.pastures[0].gateEdgeIndex).toBe(0); // south edge facing Pasture Track
    expect(scene.placedAssets.buildings.length).toBe(1);
    expect(scene.placedAssets.buildings[0].kind).toBe("barn");
    expect(scene.placedAssets.fixtures.map((f) => f.kind).sort()).toEqual([
      "haystack",
      "water_trough",
      "well",
    ]);
    expect(scene.placedAssets.bridges.length).toBe(1);
    expect(scene.placedAssets.barriers.length).toBe(1);
    expect(scene.placedAssets.barriers[0].kind).toBe("stone_wall");
  });
});
