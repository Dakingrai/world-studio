# ADR-006: Pluggable Read-Only 3D Client, Client-Side Visual Interpretation & Two-Stage Three.js Delivery (M4a / M4b)

- **Status:** Accepted (Amended post-M4a review with M4b world-data & boundary decisions)
- **Date:** 2026-12-13
- **Deciders:** World Studio Architecture
- **Related:** `VISION.md`, `ARCHITECTURE.md`, `ROADMAP.md`, `docs/decisions/ADR-002-planar-chunks-halos-unknown-masks.md`, `docs/decisions/ADR-003-aggregate-instance-vegetation-coexistence.md`, `docs/decisions/ADR-005-constraint-taxonomy-and-mechanisms-not-institutions.md`

---

## 1. Context & Guiding Principle

Following Milestone 3, World Studio evolves a multi-chunk planar world (`elevation`, seasonal `soil_moisture`, rivers, unified `habitat_species` wild plants and crops, storage containers, buildings, tools/carts, and aging/eating/harvesting inhabitants) deterministically across years.

To watch a village and its surrounding landscape develop over time, **Milestone 4** introduces an interactive Three.js 3D viewer (ahead of **Milestone 5**, Subjective Memory & Tiered Autonomous Cognition).

The guiding architectural principle across M4a and M4b is:

> **The world owns authoritative state; the viewer owns its visual interpretation.**

Visual fidelity must improve without introducing unnecessary simulation mechanics, engine `FieldSemantic`s, or implicit world facts:
- Rendering is strictly read-only and never mutates world state.
- Visual defaults and procedural decorations never silently become world facts.
- Properties that are `unknown` in the world remain `unknown` in authoritative state and inspection, even when the viewer renders a plausible visual fallback.
- Non-authoritative visual elements (such as illustrative dwelling offsets or ambient scattered flora) are never written to world tables and never exposed as observations, resources, or interaction targets for future M5 autonomous inhabitants.

---

## 2. Decisions

### 2.1 Read-Only Client Over the Existing HTTP API & Read-Only Historical Viewing

1. **Strict read-only world boundary:** The 3D viewer consumes only read-only HTTP API endpoints (world summary, active chunks, raster layers and `WSR1` float32 chunk tiles, registered archetypes, definitions, singletons, instances + planar geometries, relationships, snapshot listings, read-only historical snapshot states, point inspection, and `explain()`).
2. **Viewing the past is strictly read-only:** Inspecting any manual or seasonal auto-snapshot in the 3D viewer calls `GET /api/worlds/{id}/snapshots/{snap_id}/state`—which reconstructs historical entities, relationships, clock/calendar, and effective rasters (including historical seasonal `soil_moisture`) purely in-memory under `PRAGMA query_only = ON` without mutating live SQLite tables or appending events. The viewer renders that state in a clearly labelled **`Viewing snapshot: <label>`** mode with a **`Return to Live World`** button and disables live clock-advance controls while viewing history. Mutating **`RestoreSnapshot` remains exclusively an explicit History-workspace action**, never a 3D viewer action.
3. **Permitted live clock transport only:** When viewing the live world, the 3D viewer may invoke existing clock-progression endpoints (`POST /api/worlds/{id}/clock/advance`), but it **never writes world data directly** and **contains zero simulation logic**.
4. **Explicit epistemic unknown fidelity ([ADR-002](ADR-002-planar-chunks-halos-unknown-masks.md)):** Uncharted chunks and masked-unknown (`valid == false`) `elevation` cells are rendered as explicit void/cutouts—never coerced to `0.0 m` sea-level terrain.

### 2.2 Visual Presentation Lives Strictly Client-Side (Zero Visual Engine Semantics)

1. **No visual `FieldSemantic`s, `ArchetypeRole`s, or `RelationshipSemantic`s:** Mapping archetypes, definitions, materials, and entity states to 3D shapes, roofs, colors, shaders, or proportions lives entirely in the 3D client's presentation configuration (`viewerConfig.ts`) or reads existing plain unsemanticized descriptive fields alongside read-only simulated state (`crop_growth_progress`, `crop_health`, `harvestable_yield_mass`, `food_stock_mass`, `storage_capacity_mass`, `inhabitant_age`).
2. **Progressive spatial and visual refinement:** Detailed spatial authoring (e.g., `Polygon` building footprints, explicit `height_m`, or individual inhabitant `Point` coordinates) is optional and progressive rather than mandatory.

### 2.3 World-Data & Presentation Boundary Decisions for M4b

During M4a review, four world-data boundaries were resolved to guide M4b without adding engine complexity:

#### 2.3.1 Building Footprints, Orientation, and `height_m`
- **Geometry (`Polygon` preferred, `Point` retained):** Building archetypes support `allowed_geometry_types: [Point, Polygon]`. `Polygon` footprints are preferred when a building's physical extent is known; `Point`-only buildings remain valid for unrefined structures and render as default boxes from `viewerConfig.ts`.
- **Orientation:** Visual roof/facade orientation is derived deterministically from the `Polygon` footprint's principal axis where unambiguous (for example, elongated rectangular footprints). When a footprint is `Point`-only, near-equilateral/ambiguous, or needs explicit author control, archetypes may include an optional plain descriptive field `orientation_deg` (`field_type: float`, `si_unit: deg`, `semantics: None`), measured in planar degrees counter-clockwise from `+X` (East) or consistent world azimuth documented on the field.
- **Authored height (`height_m`):** Building archetypes may declare an optional plain descriptive field `height_m` (`field_type: float`, `si_unit: m`, `semantics: None`).
  - **Exact meaning of `height_m`:** Exterior vertical wall eave height in meters, measured from the building's ground-base elevation datum to the top of the exterior wall / roof eaves—**excluding** pitched roof ridge rise, gable peaks, chimneys, or decorative roof details.
  - When `height_m` is omitted or `unknown`, it remains `unknown` in authoritative world data while the viewer falls back to `viewerConfig.ts` defaults.
- **Client-side architectural styling:** Roof forms, pitches, colors, textures, and trim remain purely client-side visual defaults in `viewerConfig.ts`, keyed on `building_kind` and/or `primary_material_id`.
- **Out of scope:** No building collision, structural integrity, construction, or navigation mechanics are introduced in M4b.

#### 2.3.2 Inhabitant Spatial Positions (Authored vs. Illustrative Dwelling Placement)
- **No premature movement engine in M4b:** Dynamic inhabitant position state, movement, and activity scheduling belong in **Milestone 5**; no movement or social simulation is added in M4b.
- **Respect authored positions first:** Whenever an inhabitant instance has an explicitly authored `Point` geometry, the viewer renders them at that exact authoritative position.
- **Deterministic dwelling-relative presentation fallback:** When an inhabitant has no authored `Point` geometry (`geometry = None`), the viewer resolves their household's dwelling through existing `lives_in` relationships—either directly (`inhabitant --lives_in--> building`) or one hop via `member_of` (`inhabitant --member_of--> group --lives_in--> building`)—and places them around that dwelling using deterministic presentation offsets derived from stable instance IDs so individuals remain selectable without jitter across renders.
- **Unresolved-dwelling fallback:** If neither an authored position nor a `lives_in` dwelling exists, the viewer places the inhabitant at a clearly identified deterministic fallback derived from existing world geometry (such as active-chunk settlement/world centroid) rather than inventing hidden state.
- **Strict epistemic labeling & zero fabricated activities:**
  - The 3D inspect panel explicitly distinguishes **`Authored position`** from **`Illustrative placement (near household dwelling — not evidence of current physical location)`** and **`Illustrative fallback placement`**.
  - No animations or poses implying unmodeled activities (walking, farming, gathering, working, or conversing) are rendered.
  - When M5 introduces authoritative inhabitant positions, authoritative coordinates automatically supersede presentation offsets.

#### 2.3.3 Presentation-Only Riverbed Carving vs. `16 m` Terrain Resolution
- **Client-side channel depression only:** To seat reflective water naturally between riverbanks despite the coarse `16 m` authoritative elevation grid, `sceneBuilder.ts` applies a subtle, deterministic presentation-only depression to rendered terrain mesh vertices near `surface_water` polylines, scaled by authored `channel_width_m` (falling back to `viewerConfig.ts` default width).
- **Watertight cross-chunk continuity:** Depression distance is evaluated in continuous world `(x, y)` coordinates against world-space `surface_water` polylines so shared vertices along chunk boundaries receive identical `(x, y, z)` positions with zero seams.
- **Zero authoritative terrain or hydrology changes:** Authoritative `elevation` rasters, derived `soil_moisture` / `growing_season_days` / `suitability__*` rasters, snapshots, `explain()`, and simulation rules remain completely untouched. No river erosion, hydrological flow, or higher-resolution authoritative elevation rasters are introduced for rendering.

#### 2.3.4 Decorative Ambient Flora vs. Explicit Plant Instances
- **Deterministic illustrative scattering:** Alongside authoritative placed `habitat_species` `Instance`s, the viewer supports decorative client-side ambient flora determined purely from `clock.prng_seed` (`world.prng_seed`), stable world `(x, y)` sample coordinates, optional `suitability__*` raster values, and a simple optional species scatter table in `viewerConfig.ts` (zero new engine semantics).
- **Epistemic meaning of suitability:** Derived `suitability__*` rasters may modulate illustrative density, but suitability is **never** presented as evidence of actual species presence, abundance, or harvestable resource availability.
- **Spatial exclusions:** Ambient flora is never scattered in `unknown` / uncharted cells (`valid == false`), inside building footprints or cultivated field polygons, or across `surface_water` channel surfaces (unless a viewer config entry explicitly targets water-margin / aquatic decoration).
- **Zero entity identity or simulation coupling:** Ambient flora is rendered as non-interactive decorative instanced geometry—with no entity ID, no raycast selection target, no resource mass, no simulation consequence, and zero visibility to future M5 autonomous agents. Explicitly placed plant `Instance`s remain authoritative, selectable, inspectable, and visually distinct.
- **Explicit UI toggle & interim ADR-003 status:** Layer controls expose a single toggle explicitly labelled **`Illustrative vegetation — not world state`** (repeated in relevant layer/inspection context). This mechanism is an interim presentation layer until [ADR-003](ADR-003-aggregate-instance-vegetation-coexistence.md) aggregate vegetation is implemented, at which point authoritative aggregate vegetation data will take precedence over illustrative scattering.

### 2.4 Two-Stage Three.js Architecture (`M4a` → `M4b`)

1. **Pure scene assembly (`sceneBuilder.ts`) + Three.js backend (`threeRenderer.ts`):**
   - `sceneBuilder.ts` stays pure, deterministic, renderer-agnostic TypeScript unit-tested in Vitest without a DOM/WebGL context.
   - `threeRenderer.ts` owns Three.js GPU resources, camera/controls, lighting, shaders, and post-processing.
2. **Stage M4a — Rough Three.js Viewer *(Completed & Verified)*:**
   - Chunked terrain mesh with unknown-cell holes, river strip, rough primitives, live growth/storage scaling, `OrbitControls`, live clock transport, and read-only `GET /api/worlds/{id}/snapshots/{snap_id}/state` historical viewing.
3. **Stage M4b — Painterly Style & Reusable Village Asset Kit *(Completed & Verified)*:**
   - Reusable Three.js asset kit (`villageAssetKit.ts` + `painterlyMaterials.ts`) modeled on `reference/style-test-02-painterly-village.html`: hand-painted procedural stone/terracotta/timber/shutter textures, `MeshToonMaterial` 3-band ramp with drifting cloud-shadow & wind-sway patches, `EffectComposer` (`RenderPass -> Kuwahara -> Grade -> OutputPass`), reflective water shader, painted sky dome + drifting puff clouds, instanced swaying grass & wildflowers, client-side cobbled village lane splines derived from building anchors, diegetic granary grain sacks/barrels, and a default walking eye-level camera (`42°` FOV + WASD/Arrow walk + `OrbitControls`) with a `"From Above"` diorama preset.

---

## 3. Consequences

- **High visual coherence without engine bloat:** The village gains grounded polygon buildings, banks around reflective water, household-grouped villagers, lush illustrative flora, and a painterly aesthetic with **zero** changes to engine semantics, persistence schemas, or simulation rules.
- **Protected M5 cognitive boundary:** Because illustrative positions and ambient vegetation exist strictly in `sceneBuilder.ts` / `threeRenderer.ts`, future M5 autonomous agents querying `ReadRepository` / `RuleReadContext` cannot accidentally perceive decorative trees or presentation offsets as objective world reality.
