# ADR-006: Pluggable Read-Only 3D Client, Client-Side Visual Mapping & Two-Stage Three.js Delivery (M4a / M4b)

- **Status:** Accepted
- **Date:** 2026-12-13
- **Deciders:** World Studio Architecture
- **Related:** `VISION.md`, `ARCHITECTURE.md`, `ROADMAP.md`, `docs/decisions/ADR-002-planar-chunks-halos-unknown-masks.md`, `docs/decisions/ADR-005-constraint-taxonomy-and-mechanisms-not-institutions.md`

---

## 1. Context

Following Milestone 3, World Studio can evolve a multi-chunk planar world (`elevation`, seasonal `soil_moisture`, rivers, unified `habitat_species` wild plants and crops, storage containers, buildings, tools/carts, and aging/eating/harvesting inhabitants) deterministically across years.

To watch a peaceful village and its surrounding landscape develop over time, the author needs an interactive **3D view** of the world (moved ahead of autonomous cognition as **Milestone 4**, with subjective memory & tiered cognition now **Milestone 5**). Without strict architectural boundaries, adding 3D rendering risks leaking visual-only attributes (`mesh_id`, `roof_color`, `building_height`, `tree_scale`) into engine `FieldSemantic`s or `ArchetypeRole`s, mutating live world history when inspecting past checkpoints, or locking out stylized post-processing passes needed in **M4b**.

---

## 2. Decisions

### 2.1 Read-Only Client Over the Existing HTTP API (Including Read-Only Historical Viewing)

1. **Strict read-only world boundary:** The 3D viewer consumes only read-only HTTP API endpoints (world summary, active chunks, raster layers and `WSR1` float32 chunk tiles, registered archetypes, definitions, singletons, instances + planar geometries, relationships, snapshot listings, read-only historical snapshot states, point inspection, and `explain()`).
2. **Viewing the past is strictly read-only:** Inspecting a past manual or seasonal auto-snapshot in the 3D viewer calls `GET /api/worlds/{id}/snapshots/{snap_id}/state`—which reconstructs the historical entities, relationships, clock/calendar, and effective rasters (including historical seasonal `soil_moisture`) purely in-memory under `PRAGMA query_only = ON` without mutating live SQLite tables or appending events. The viewer renders that state in a clearly labelled **`Viewing snapshot: <label>`** mode with a **`Return to Live World`** button, disabling live clock-advance buttons while viewing the past. Mutating **`RestoreSnapshot` remains exclusively an explicit History-workspace action**, never a 3D viewer action.
3. **Permitted live clock transport only:** When viewing the live world, the 3D viewer may invoke existing clock-progression endpoints (`POST /api/worlds/{id}/clock/advance`), but it **never writes world data directly** (no entity, archetype, raster, or restore mutations) and **contains zero simulation logic**.
4. **Explicit epistemic unknown fidelity ([ADR-002](ADR-002-planar-chunks-halos-unknown-masks.md)):** Uncharted chunks and masked-unknown (`valid == false`) `elevation` cells are rendered as explicit void/cutouts—never coerced to `0.0 m` sea-level terrain.

### 2.2 Visual Presentation Lives Strictly Client-Side

1. **Zero visual `FieldSemantic`s or `ArchetypeRole`s in the engine:** Mapping archetypes, definitions, materials, and entity states to 3D shapes, colors, shaders, or proportions lives entirely in the 3D client's presentation configuration (`viewerConfig.ts`) or reads existing plain unsemanticized descriptive fields (e.g., `building_kind`, `primary_material_id`, `channel_width_m`) alongside read-only simulated state (`crop_growth_progress`, `crop_health`, `harvestable_yield_mass`, `food_stock_mass`, `storage_capacity_mass`, `inhabitant_age`).
2. **Surface missing world data explicitly:** If 3D visualization exposes genuinely missing physical or spatial world data (for example, building heights, `Polygon` vs. `Point` building footprints, or inhabitant home/work spatial positions), the viewer uses transparent client-side fallback conventions for rough display and **raises those gaps for author discussion** rather than silently adding new schema fields or semantics.

### 2.3 Pure Scene Assembly + Three.js Rendering Across Two Stages (`M4a` → Review → `M4b`)

1. **Pure scene assembly (`sceneBuilder.ts`) separated from Three.js backend (`threeRenderer.ts`):**
   - `sceneBuilder.ts` remains pure, renderer-agnostic TypeScript (unit-tested in Vitest without a DOM/WebGL context) producing typed vertex/index batches, entity AABBs, and HUD anchors.
   - `threeRenderer.ts` renders those batches with **Three.js** (`THREE.WebGLRenderer`, `THREE.PerspectiveCamera`, `OrbitControls`, `THREE.Raycaster`), providing direct compatibility for **M4b**'s Three.js shader and post-processing pipeline (toon shading, Kuwahara filter pass, reflective water, and painted clouds).
2. **Stage M4a — Rough 3D Viewer (Current Scope):**
   - Chunked 3D terrain mesh from `elevation` rasters shaded by `soil_moisture` / elevation relief.
   - Terrain-draped river strip extruded from `surface_water` `LineString` geometries.
   - Simple 3D primitives for buildings (wood vs. stone, house vs. school/granary), cultivated field polygons and plants scaled live by growth progress and colored by health/ripeness, storage fill-level indicators (`food_stock_mass / storage_capacity_mass`), carts, and inhabitants.
   - Three.js `OrbitControls`, click-to-inspect readout, day/season forward slider, time-of-day sun slider, and read-only historical snapshot viewer.
   - **Mandatory review gate:** Implementation stops after **M4a** for visual and architectural review before starting **M4b**.
3. **Stage M4b — Painterly Style (Deferred Until M4a Review):**
   - Three.js toon shading, Kuwahara post-processing pass, reflective water, and painted clouds built atop the reviewed M4a pipeline.

---

## 3. Consequences

- **Zero live-world side effects when inspecting history:** Authors can freely compare `Early Monsoon`, `Peak Monsoon`, and `Cool Dry` snapshots in 3D while leaving the live world untouched.
- **Direct M4b readiness:** Standardizing on Three.js in M4a while keeping `sceneBuilder.ts` pure preserves fast Vitest unit tests and unlocks Three.js `EffectComposer` / custom `ShaderMaterial` passes in M4b without rewriting the viewer.
