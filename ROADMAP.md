# World Studio — Implementation Roadmap & Milestone 2.1 / Milestone 3 Test-First Plan

## 1. Milestone Overview

Each gate must be documented, implemented, and verified by automated tests (using synthetic/sandbox `tests/` fixtures only—never pre-seeding demo or canon worlds into runtime workspaces) before advancing.

| Milestone | Scope | Exit Gate |
| --- | --- | --- |
| **M1a** *(Completed)* | Headless Data Kernel, Single Command Layer, YAML Archetype Registration (all 4 kinds), Singleton Fundamentals/Clock, Immutable Versioned Definitions + Mutable Archival, Direct & Paired Instances + Planar Geometries, Same-Schema `v1->v2` Migration, Snapshots, Non-Destructive Undo/Redo, Canonical Export/Import | **Passed:** 40 unit, AST architecture-guard, integration, and canonical SHA-256 round-trip equivalence tests (`ruff` + `mypy --strict` clean) |
| **M1b** *(Completed)* | Planar `(0,0)`-centered Chunked Raster Store (`float32` + explicit unknown mask), Cross-Chunk Halos & Mask-Aware Resampling, Content-Addressed Chunk Blobs, Stroke-Level `RasterPatchCommand`, Archetype-Driven Planar Geometries (`instance_geometries`), Interactive 2D HTML5 Canvas Map Shell | **Passed:** 48 Python tests + 4 Vitest tests + end-to-end live browser verification |
| **M1c** *(Completed)* | Five Studio Workspaces (World, Catalog, Entities, Rules, History) + Markdown Notes & References; Read-Only Archetype Inspector + YAML Registration UI; Auto-Generated Unit/Provenance Forms; UI Undo/Redo | **Passed:** 56 fast Python tests + property fuzz suite + 8 Vitest tests + end-to-end live browser verification across all workspaces |
| **M2** *(Completed)* | Editable Sky/Calendar & Climate Fundamentals; Python `RulePlugin` Registry & Halo-Aware Dependency DAG; Soil Moisture, Growing Season & Species Suitability Rasters; Plant Placement, Consistency Warnings, Pinning/Overrides, `rule.explain(target)` Causal Panel | **Passed:** 66 Python tests (including slow 40×300 fuzz & 5,000-event `<100ms` snapshot benchmark) + 9 Vitest tests + end-to-end live browser verification |
| **M2.1** *(Completed — Prerequisite to M3)* | **Part A *(Completed)*:** Replace all name/field-alias guessing in `rules/_shared.py` and `SimulationRunner` with closed YAML `roles`/`semantics`, registry contract checks, explicit `explain()` role provenance, UI unbound-input warnings, and incremental-vs-full recalculation property fuzzing.<br>**Part B *(Completed)*:** Tropical wet/dry rainfall seasonality (`seasonal_rainfall_amplitude`, `wet_season_peak_day`) on climate fundamentals + clock-day seasonal `env.soil_moisture` (`v1.1.0`) modulation & joint hydrothermal `env.growing_season` (`v1.1.0`) + AST no-magic-number rule guard. | **Passed:** `75` fast + `3` slow Python tests + `9` Vitest tests (`ruff`, `mypy --strict`, and `vite build` clean) |
| **M3** *(Completed — Amended by [ADR-005](docs/decisions/ADR-005-constraint-taxonomy-and-mechanisms-not-institutions.md))* | Active World Clock (`86,400 s` `1 day/tick` default + `1` tick / `N` ticks / `1` day / `next season` + cancelable Studio Play/Pause), `EpistemicState.SIMULATED`, 4-Kind Constraint Taxonomy & `ProposalValidator` ([ADR-004](docs/decisions/ADR-004-stateful-clock-proposals-and-snapshot-retention.md), [ADR-005](docs/decisions/ADR-005-constraint-taxonomy-and-mechanisms-not-institutions.md)), Tiered Auto-Snapshot Retention (`keep last K + 1 per season`), Unified `HABITAT_SPECIES` Plant/Crop Biology + Growing-Period Suitability Warnings, Declared `RelationshipSemantic` Bindings, and Minimal Natural vs. Actor Mechanisms (`bio.plant_growth`, `bio.aging_and_spoilage`, `act.harvest`, `act.eat`; **ADR-003 deferred past M3**) | **Passed:** `89` fast + `3` slow Python tests + `9` Vitest tests (`ruff`, `mypy --strict`, and `vite build` clean), including 1-Year Sandbox Tropical River Village determinism & causal counterfactuals |
| **M4** *(Completed — `M4a` + `M4b`, [ADR-006](docs/decisions/ADR-006-pluggable-readonly-3d-client.md))* | **Pluggable 3D Client & Explorability:**<br>• **Constraints ([ADR-006](docs/decisions/ADR-006-pluggable-readonly-3d-client.md)):** (1) Read-only client over existing HTTP API (world state, rasters, geometries, instances, clock, and read-only historical snapshot states via `GET /api/worlds/{id}/snapshots/{snap_id}/state`; may invoke existing clock-advance endpoints on the live world, never calls `RestoreSnapshot`, zero simulation logic or direct world writes). (2) Visual presentation is strictly client-side (reusable asset kit & viewer config—never engine `FieldSemantic`s or roles).<br>• **M4a (Read-Only Three.js Foundation):** Pure `sceneBuilder.ts`, read-only snapshot viewing (`"Viewing snapshot: <label>"`), polygon + `height_m` building extrusion, dwelling-relative villager placement, seamless riverbed carving, and toggleable `"Illustrative vegetation — not world state"`.<br>• **M4b (Painterly Style & Asset Kit):** Reusable Three.js village asset kit (`house`, `school`, `granary`, `trees`, `crops`, `people`, `cart`, `path`, `river`), toon ramp + drifting cloud-shadow/wind-sway shaders, Kuwahara + color-grade `EffectComposer` post-pass, reflective water, painted sky & clouds, and default eye-level walking camera + `"From Above"` mode. | **Passed:** `90` fast + `3` slow Python tests + `12` Vitest tests (`ruff`, `mypy --strict`, `tsc --noEmit`, `vite build` clean) + live browser visual verification |
| **M5** *(Planned — Post-M4)* | **Subjective Memory & Tiered Autonomous Cognition:** Per-inhabitant subjective memory graphs (strictly isolated from objective world tables and author Markdown notes) + tiered autonomous cognition (`rules -> SLMs -> LLMs`) emitting declarative proposals through `ProposalValidator` & `CommandBus`, with external nondeterministic inputs logged in `events.rule_snapshot_json` for deterministic replay | **Exit Gate:** Autonomous inhabitant perception/memory isolation & deterministic replay verification |
| *Deferred (`M3.5+`)* | *ADR-003 Aggregate/Instance Vegetation Coexistence & `Promote`/`Demote` scale-transition commands* | *Design doc retained; deferred until multi-scale vegetation density requires it* |

---

## 2. Step-by-Step Test-First Implementation Plan for Milestone 1a

All Milestone 1a tests run against **ephemeral SQLite databases** (`tmp_path` files for WAL/round-trip tests) and **clearly synthetic, disposable fixtures** in `tests/fixtures/synthetic_worlds.py` (e.g., `test_world_alpha`, `synthetic_shrub_archetype`, `synthetic_mineral_archetype`, `synthetic_shrub_species_a`). Zero lore or demo worlds exist anywhere under `src/`.

### Step 0 — Project Bootstrap & Architectural Boundary Guards
**Tests written first (`tests/architecture/test_import_boundaries.py`):**
- `test_no_raw_sqlite_outside_persistence`: AST scan confirms `sqlite3` is never imported outside `world_studio.persistence.{db,schema,queries,_writers}`.
- `test_writers_only_imported_by_commands`: AST scan confirms `persistence._writers` is imported **only** inside `world_studio.core.commands`.
- `test_no_sql_mutations_outside_writers`: Scan confirms `INSERT`/`UPDATE`/`DELETE` SQL statements exist only in `persistence/_writers.py` and `persistence/schema.py`.
- `test_runtime_has_no_fixture_imports`: Confirms nothing under `src/world_studio/` imports `tests/`.

**Implementation:**
- `pyproject.toml` (Python `>=3.11`, `pydantic>=2.7`, `pyyaml`, `numpy`, `fastapi`, `pytest`, `ruff`, `mypy`, `import-linter`).
- Empty package skeleton matching `ARCHITECTURE.md`.

### Step 1 — Core Primitives, Epistemic Provenance, SI Units & World Clock
**Tests written first (`tests/unit/test_core_types.py`, `tests/unit/test_units.py`, `tests/unit/test_clock.py`):**
- `ProvenanceValue` validation:
  - `epistemic_state == UNKNOWN` requires `value is None` (rejects defaulting unknown to `0`).
  - `epistemic_state == PINNED` requires `value is not None` and allows optional `simulated_value` preservation.
  - Rejects `NaN`/`Inf` floats.
- SI Unit registry (`schemas_entities/units.py`):
  - Exact conversions for length (`m <-> cm, km, ft`), temperature (`K <-> C, F`), angle (`deg <-> rad`), time (`s <-> min, hr, day`), precipitation (`m <-> mm`), slope (`m/m <-> deg, %`), density (`1/m^2 <-> 1/ha`), and dimensionless fractions (`0..1`).
  - Range validation enforces bounds in canonical SI units regardless of input display unit.
- `WorldClock` & Astronomical Calendar (`core/clock.py`):
  - Maps monotonic `tick` to `(year, day_of_year, time_of_day_s, season_id)` using custom non-Earth calendars (e.g., 20-hour days, 300-day years, 3 custom seasons).
  - Deterministic PRNG substream derivation yields identical sequences for identical `(world_seed, scope, tick)` and distinct sequences for different scopes.

**Implementation:** `core/types.py`, `core/errors.py`, `core/clock.py`, `schemas_entities/units.py`.

### Step 2 — SQLite Schema, Immutability Triggers, Mutable Derived Cache & Atomic CommandBus
**Tests written first (`tests/integration/test_command_bus.py`):**
- `test_database_opens_in_wal_mode_with_foreign_keys`: Verifies `PRAGMA journal_mode == wal` and `PRAGMA foreign_keys == 1`.
- `test_read_connection_rejects_writes`: Attempting an `INSERT` on `persistence.queries` raises `sqlite3.OperationalError`.
- `test_writers_reject_forged_transaction_token`: Calling `_writers.*` without a `CommandBus`-issued `WriteTransaction` fails.
- `test_atomic_rollback_on_handler_error`: If a command handler mutates a table and then raises an error mid-handler, **neither** the working table mutation **nor** the event row is committed.
- `test_immutable_tables_reject_update_and_delete`: Direct SQL `UPDATE` or `DELETE` on `events`, `registered_archetypes`, `definitions`, or `raster_blobs` raises `sqlite3.IntegrityError` via trigger, while `definition_status` and `derived_raster_cache` remain mutable (and `derived_raster_cache` can be garbage-collected).

**Implementation:** `persistence/db.py`, `persistence/schema.py`, `persistence/_writers.py`, `persistence/queries.py`, `core/commands/models.py`, `core/commands/bus.py`.

### Step 3 — Empty Workspace, World Creation, Clock & YAML Archetype Registration (Including Singleton Fundamentals)
**Tests written first (`tests/integration/test_world_and_archetypes.py`):**
- `test_empty_workspace_lists_zero_worlds`: Fresh SQLite store contains zero worlds, zero archetypes, zero definitions, zero instances.
- `test_create_world_and_clock_step`: Creating `test_world_alpha` initializes `world_clock` at `tick = 0` paused (calendar readout `unknown` until a calendar singleton is authored), and `StepClock` advances ticks monotonically.
- `test_register_archetypes_all_four_kinds`: Registering YAML archetypes for `singleton` (`synthetic_astronomy_calendar`, `synthetic_regional_climate`), `entity_pair` (`synthetic_shrub`), `instance_only` (`synthetic_watercourse`), and `standalone_definition` (`synthetic_mineral`) copies immutable specs into SQLite; mutating or deleting external YAML files on disk afterward has zero effect on the world.
- `test_singleton_fundamentals_and_single_authority_seasons`:
  - Upserting the `synthetic_astronomy_calendar` singleton starts unauthored fields as `UNKNOWN` (never `0`), enforces at most one active singleton instance per `(world_id, archetype_id)`, derives `seasons` (`DERIVED`) from `axial_tilt_deg` + `reference_latitude_deg` + `days_per_year`, and supports pinning `seasons` (`PINNED`) while retaining `simulated_value`—never dual-authored.

**Implementation:** `schemas_entities/archetype_loader.py`, `schemas_entities/validator.py`, `core/commands/handlers/world.py`, `core/commands/handlers/archetypes.py`.

### Step 4 — Immutable Definition Versions, Separate Archival Status, Direct/Paired Instances, Planar Geometries & `v1 -> v2` Migration
**Tests written first (`tests/integration/test_entities_and_migration.py`):**
- `test_immutable_definitions_and_mutable_archival`: Creating/updating `synthetic_shrub_a` creates immutable `v1` and `v2` rows in `definitions`, while `SetDefinitionArchivalCommand` toggles `is_archived` in `definition_status` without touching `definitions`.
- `test_direct_instance_only_and_planar_geometries`: `synthetic_watercourse` (`kind: instance_only`) instantiates directly with `definition_id = None` and a `LineString` in `instance_geometries` with indexed `(min_x, min_y, max_x, max_y)` bounds queryable by spatial bbox + halo expansion.
- `test_update_definition_creates_v2_without_mutating_v1_instances` and `test_migrate_instance_v1_to_v2_same_archetype_schema` (plus rejecting cross-archetype-version migrations).
- `test_pin_and_unpin_derived_property_preserves_simulated_value`, `test_relationships_and_notes_crud`.

**Implementation:** `spatial/geometry.py`, `schemas_entities/migration.py`, `core/commands/handlers/entities.py`, `core/commands/handlers/notes.py`.

### Step 6 — Non-Destructive Undo/Redo, Snapshots & World Branching (ADR-001)
**Tests written first (`tests/integration/test_undo_and_snapshots.py`):**
- `test_undo_and_redo_entity_and_fundamental_edits_preserve_event_history`:
  - Perform 3 edits (`seq 2, 3, 4`) → Undo (`seq 5`, `reverts_seq=4`) → Undo (`seq 6`, `reverts_seq=3`) → verify working state matches `seq 2` while `events` table has all 6 immutable rows.
  - Redo (`seq 7`, `reapplies_seq=3`) → verify working state matches `seq 3`.
- `test_new_edit_after_undo_clears_redo_without_deleting_history`:
  - Undo `seq 4`, perform new edit `seq 6` → `redo_stack` is now empty, `events` retains `seq 4` and `seq 5` intact.
- `test_undo_migration_reverts_instance_to_v1`: Undoing `MigrateInstanceDefinition` restores `(definition_id, v1)` atomically.
- `test_non_undoable_events_cannot_be_undone`: Attempting undo at `CreateWorld` or across a `RegisterArchetype` boundary respects the `undoable` flag cleanly.
- `test_create_and_restore_snapshot_is_undoable`:
  - Create snapshot `S1` → make edits → restore `S1` → verify exact state restoration AND that restoring `S1` itself appended a `RestoreSnapshot` event that can be undone.
- `test_branch_world_from_snapshot`:
  - Branch `test_world_beta` from `test_world_alpha@S1` → verify independent world state, `parent_world_id`, and `branched_from_snapshot_id`.

**Implementation:** `core/commands/handlers/history.py`.

### Step 7 — Canonical Export, Import & Content-Hash Equivalence
**Tests written first (`tests/portability/test_canonical_roundtrip.py`):**
- `test_canonical_hash_ignores_sqlite_internals_and_float_negative_zero`: Verifies `-0.0` normalizes to `0.0`, dict key insertion order does not alter hash, and distinct SQLite files with identical logical state produce identical SHA-256 digests.
- `test_full_world_export_import_roundtrip_hash_equivalence`:
  - Build rich synthetic `test_world_alpha` exercising **every M1a feature**: fundamentals (custom calendar + climate + `unknown` fields), world clock, 2 registered archetypes (including v1 & v2), v1 & v2 definitions, instances (some pinned, one migrated v1→v2), relationships, Markdown notes with `open-question` tags, undo/redo events, and a named snapshot.
  - Compute `hash_a = compute_canonical_world_hash(db_a, world_id)`.
  - Export to `tmp_path / "export_1"`.
  - Verify exported directory is self-contained (contains registered archetype JSONs and does not reference external YAML files).
  - Import `export_1` into a brand-new empty SQLite database `db_b`.
  - Compute `hash_b = compute_canonical_world_hash(db_b, world_id)`.
  - Assert every section digest and `canonical_root_sha256` match identically (`hash_a == hash_b`).
  - Re-export `db_b` to `tmp_path / "export_2"` and assert **byte-for-byte identity** across every file in `export_1` vs `export_2`.
- `test_tampered_export_detected_on_import`: Modifying a single byte in `export_1/definitions/*.json` fails manifest hash verification during import.

**Implementation:** `persistence/canonical_hash.py`, `persistence/export_import.py`.

---

## 3. Initial Version Success Criteria Checklist (M1 + M2)

- [x] Empty studio workspace launches with zero pre-seeded demo worlds; new world starts at `(0, 0)` and expands into negative and positive coordinates.
- [x] Author configures sky/calendar fundamentals and climate baselines, paints elevation rasters (with explicit uncharted masks), and draws water vectors.
- [x] Author registers YAML Archetype into SQLite and creates custom definitions; altering or deleting the external YAML file has zero impact on the world.
- [x] Updating a definition creates v2 while v1 instances remain bound to v1; selected instances migrate cleanly from v1 to v2 (same archetype schema).
- [x] Editing elevation or adding a stream near a chunk edge updates derived soil moisture, growing season, and species suitability seamlessly across adjacent chunks within `halo_meters`.
- [x] Clicking any derived cell or instance property shows `rule.explain()` inputs, parameters, intermediate terms, override comparison, and downstream dependents.
- [x] Placed plant instances emit non-blocking warnings in unsuitable or uncharted cells; author pins/overrides retain visibility of underlying simulated values.
- [x] Markdown notes and open-question tags attach to world objects; atomic command history supports non-destructive undo/redo and snapshots.
- [x] Full world export (with registered archetypes and binary rasters) imports into a fresh SQLite DB passing canonical content-hash equivalence.

---

## 4. Step-by-Step Test-First Implementation Plan for M2.1b & Milestone 3

All tests execute against ephemeral SQLite databases and clearly isolated synthetic/sandbox worlds under `tests/`. Zero villages, canon, or demo worlds are ever seeded into `src/` or the runtime user workspace. **ADR-003 remains completely deferred past M3** (fields and notable trees are `Instances`; broader vegetation stays as M2 suitability rasters).

### Step M2.1b — Tropical Wet/Dry Rainfall Seasonality & Joint Hydrothermal Growing Season (Prerequisite Before M3 Code)
**Tests written first (`tests/unit/test_tropical_seasonality_m2_1.py`):**
- `test_tropical_wet_vs_dry_season_soil_moisture_and_riparian_buffer`:
  - Configure a frost-free tropical world (`reference_latitude = 12 deg`, `mean_annual_temp = 299.15 K`, `seasonal_temp_amplitude = 3.0 dK`, `mean_annual_rainfall = 1.6 m`, `seasonal_rainfall_amplitude = 0.75`, `wet_season_peak_day = 90.0` in a `360`-day year) with a river (`roles: [surface_water]`) and upland hillslope.
  - Verify upland `soil_moisture` rises during the wet season (around day `90`) and drops sharply during the dry season (around day `270`), while river-adjacent floodplain cells retain elevated moisture through the dry season via riparian seepage.
- `test_tropical_growing_season_is_hydrothermally_bounded_not_whole_year_everywhere`:
  - Confirm that instead of returning `360 days` everywhere (frost-only behavior), `env.growing_season` (`v1.1.0`) returns ~`170–220` moisture-favorable growing days on dry upland slopes and ~`320–360` days along the river seepage corridor.
  - Confirm `rule.explain()` exposes `thermal_favorable_days`, `moisture_favorable_days`, and `joint_growing_days`.
- `test_temperate_uniform_rainfall_preserves_frost_driven_growing_season`:
  - Confirm temperate highland worlds with `seasonal_rainfall_amplitude = 0.0` (or legacy minimal schemas without seasonality) preserve M2 frost-limited growing-season results and keep `test_incremental_recalc_fuzz.py` 100% green.

**Implementation:**
- Add `SEASONAL_RAINFALL_AMPLITUDE` (`float`, `1`, `[0, 1]`) and `WET_SEASON_PEAK_DAY` (`float`, `day`) to `schemas_entities/semantics.py`.
- Upgrade `simulation/rules/soil_moisture.py` (`v1.1.0`), `simulation/rules/growing_season.py` (`v1.1.0`), and `simulation/runner.py` (marking clock-modulated derived layers dirty when `StepClock` / `AdvanceClock` changes orbital day while rainfall seasonality is active).

---

### Step M3.1 — Extended SI Units, Constraint Taxonomy, Unified Plant Biology & Minimal Mechanism Semantics (ADR-005)
**Tests (`tests/unit/test_m3_settlement_semantics.py`, `tests/architecture/test_import_boundaries.py`):**
- `test_extended_si_units_orbital_years_rates_area_yield_and_daily_rations`:
  - Verify conversions and range checks for `yr`, `1/day` (`%/day`), `1/yr` (`%/yr`), `t <-> kg`, `kg/m^2 <-> kg/ha, t/ha`, and `kg/day <-> g/day` in both Python and Vitest (`studio-web/src/units.test.ts`).
- `test_technology_capabilities_allow_author_exceptions_with_warning_and_enforce_on_simulation`:
  - Verify a world's technology singleton declares `permitted_power_sources` (e.g., `["manual", "animal_draft", "mechanical"]`) without blocking author creation of unusual/anomalous `power_source` definitions or instances (surfacing non-blocking `CAPABILITY_POWER_SOURCE_MISMATCH` warnings instead), while `ProposalValidator` enforces `permitted_power_sources` on simulation proposals.
- `test_no_domain_magic_numbers_in_rule_plugins` (AST architecture guard).
- `test_unified_plant_crop_semantics_and_structural_relationship_integrity`:
  - Verify crops reuse `ArchetypeRole.HABITAT_SPECIES` and `habitat_*` tolerances alongside `crop_maturation_days` and `crop_base_yield`; verify `CreateRelationshipCommand` blocks dangling endpoint references while keeping kinship, household, housing, and school relationships free of hardcoded engine role contracts.

---

### Step M3.2 — Active Daily Clock Engine, Proposal Validator, `EpistemicState.SIMULATED`, Determinism & Auto-Snapshot Retention (ADR-004 / ADR-005)
**Tests (`tests/integration/test_stateful_clock_and_retention.py`):**
- `test_proposal_validator_enforces_bounds_conservation_world_tech_and_pin_immunity`:
  - Verify `ProposalValidator` clamps/rejects out-of-range or negative-quantity proposals, conserves mass across `TransferQuantityProposal`, rejects disallowed `power_source` simulation proposals, writes `EpistemicState.SIMULATED` on unpinned mutations, and **never** overwrites `EpistemicState.PINNED` properties (recording `simulated_value` beneath the pin).
- `test_clock_determinism_identical_start_seed_and_ticks_yield_identical_state_hash`:
  - At default `seconds_per_tick = 86400.0` (`1 day/tick`), verify advancing `W_a` in one batch (`advance_ticks(N)`), advancing `W_b` via mixed discrete steps (`1` tick, `next_day`, `next_season`), and exporting/importing mid-run into `W_c` yield bit-identical `compute_current_state_hash`.
- `test_auto_snapshot_retention_policy_and_bounded_storage_growth`:
  - Step across multiple simulated years (`>= 5` years / `20` seasons) with daily auto-snapshots (`keep_recent = 8`, `keep_one_per_season = True`) and manual snapshots; verify manual snapshots survive untouched and auto-snapshots remain `<= 8 + elapsed_seasons`.
- `test_adr001_undo_refused_on_stateful_tick_mutated_target_and_allowed_on_untouched_note`.

---

### Step M3.3 — Separated Natural-Process & Actor-Activity Mechanism Plugins
**Tests (`tests/integration/test_m3_mechanisms.py`):**
- `test_plant_growth_riparian_vs_dry_upland_differentiation`:
  - Verify `bio.plant_growth` advances `crop_growth_progress` on unified `habitat_species` polygons inside moisture/temperature tolerances, penalizes `crop_health` under dry-season upland drought while river-seepage plots thrive, and materializes `harvestable_yield_mass = area_m2 * crop_base_yield * crop_health`.
- `test_continuous_aging_and_passive_storage_spoilage`:
  - Verify `bio.aging_and_spoilage` increments `inhabitant_age` continuously by `dt_days / days_per_year` `yr` without binary `life_stage` flips and applies optional `storage_spoilage_rate` (`1/day`) to `storage` stock.
- `test_actor_harvest_seasonal_replanting_and_daily_eating`:
  - Verify `act.harvest` and `act.eat` resolve direct and 1-hop (`member_of`) `cultivates` / `uses_storage` relationships, conserve mass from `harvestable_yield_mass` into `food_stock_mass`, wait fallow in dry upland seasons before replanting, withdraw `daily_food_need`, and record soft `FOOD_SHORTAGE` warnings/events when stores run dry.

---

### Step M3.4 — FastAPI Clock Endpoints & Studio Web Active Clock / Snapshot Retention UI
**Tests (`tests/integration/test_m3_clock_api.py` + Vitest):**
- Verify `POST /api/worlds/{world_id}/clock/advance` (`ticks` or `until: "next_day" | "next_season"`) and `PATCH /api/worlds/{world_id}/clock` (including auto-snapshot retention settings).
- Studio Web (`App.tsx`, `HistoryWorkspace.tsx`, `ArchetypePropertyForm.tsx`):
  - Active Clock transport bar: Pause / cancelable Play loop, `+1 Tick`, `+1 Day`, `Next Season`, live calendar/season readout, and auto-snapshot retention controls.
  - History workspace: Auto vs. Manual snapshot badges (`season_key` tags).
  - Provenance badges: Support `simulated` provenance display alongside `authored`, `derived`, `pinned`, and `unknown`.

---

### Step M3.5 — 1-Year Sandbox Tropical River Village Acceptance Gate
**Acceptance test (`tests/integration/test_m3_tropical_village_year.py`):**
- Author a complete **sandbox world** configuring fundamental mechanisms as a **pre-industrial tropical river village**:
  - **Environment:** Tropical river (`roles: [surface_water]`), valley/upland terrain across chunk boundaries, warm frost-free climate with wet/dry monsoon rainfall seasonality.
  - **Inhabitants, Households & Kinship:** `10` older inhabitants and `6` younger inhabitants (including a `15.5 yr` villager) across `4` households (`member_of`) with descriptive `parent_of`, `partner_of`, and `kin_of` relationships.
  - **Buildings, Materials, School & Fields:** Wood and stone house instances (`timber_wood`, `cut_stone` material definitions), a village `storage` granary, a village schoolhouse instance with descriptive teacher/student links and curriculum notes, and riparian + upland cultivated `habitat_species` polygons.
  - **Technology Capabilities:** Technology singleton declares `permitted_power_sources: ["manual", "animal_draft", "mechanical"]`; wooden carts and iron tools exist as definitions/instances (verifying an author-placed `"electric"` relic emits a non-blocking capability warning while simulation proposals using `"electric"` are rejected).
- At default `seconds_per_tick = 86400.0 s` (`1 day/tick`, `360` ticks for a `360`-day year), step deterministically through **at least one full orbital year (`< 2.0 s` runtime target)** and verify seasonal field differentiation, harvest -> storage -> eating mass flow, continuous aging (`15.5 -> 16.5 yr`), tiered seasonal auto-snapshots, and bit-exact `compute_current_state_hash` equivalence across replay and export/import.

---

## 5. Milestone 3 Success Criteria Checklist

- [x] **M2.1a *(Done)*:** Zero name/field-alias guessing in rules or runner; closed `roles`/`semantics` enforced at registration and surfaced in `explain()` and Studio Web.
- [x] **M2.1b *(Done)*:** Tropical wet/dry rainfall seasonality (`seasonal_rainfall_amplitude`, `wet_season_peak_day`) modulates `soil_moisture` across wet/dry orbital days, bounds hydrothermal `growing_season_days`, and enforces the AST zero-magic-number guard.
- [x] **ADR-003 Deferred:** No `vegetation_zone` reconciliation or `Promote`/`Demote` commands in M3.
- [x] **ADR-005 Mechanisms & Constraint Taxonomy:** Minimal roles (`surface_water`, `habitat_species`, `inhabitant`, `storage`), unified plant/crop biology, `EpistemicState.SIMULATED`, structural relationship reference checks, growing-period plant suitability warnings, and non-blocking author capability checks.
- [x] **Deterministic Active Clock & Retention:** Daily default stepping (`1` tick / `N` ticks / `next day` / `next season`) + cancelable Play/Pause UI + `same start + seed + N ticks => identical state hash` test + bounded auto-snapshot retention (`last K + 1 per season`) storage-growth test.
- [x] **1-Year Tropical River Village Acceptance Gate:** Sandbox village (~10 adults, 6 children) configured on fundamental mechanisms and stepped deterministically through `>= 1` full year end-to-end.
