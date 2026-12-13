# World Studio — Implementation Roadmap & Milestone 1a Test-First Plan

## 1. Milestone Overview

Only **Milestones 1 (1a, 1b, 1c) and 2** belong to the initial version. Each gate must be documented, implemented, and verified by automated tests (using synthetic `tests/` fixtures only) before advancing.

| Milestone | Scope | Exit Gate |
| --- | --- | --- |
| **M1a** *(Completed)* | Headless Data Kernel, Single Command Layer, YAML Archetype Registration (all 4 kinds), Singleton Fundamentals/Clock, Immutable Versioned Definitions + Mutable Archival, Direct & Paired Instances + Planar Geometries, Same-Schema `v1->v2` Migration, Snapshots, Non-Destructive Undo/Redo, Canonical Export/Import | **Passed:** 40 unit, AST architecture-guard, integration, and canonical SHA-256 round-trip equivalence tests (`ruff` + `mypy --strict` clean) |
| **M1b** *(Completed)* | Planar `(0,0)`-centered Chunked Raster Store (`float32` + explicit unknown mask), Cross-Chunk Halos & Mask-Aware Resampling, Content-Addressed Chunk Blobs, Stroke-Level `RasterPatchCommand`, Archetype-Driven Planar Geometries (`instance_geometries`), Interactive 2D HTML5 Canvas Map Shell | **Passed:** 48 Python tests + 4 Vitest tests + end-to-end live browser verification (pan/zoom across negative/positive coords, chunk activation, paint/erase-to-unknown, YAML watercourse drawing, point inspection, UI undo/redo) |
| **M1c** *(Completed)* | Five Studio Workspaces (World, Catalog, Entities, Rules, History) + Markdown Notes & References; Read-Only Archetype Inspector + YAML Registration UI; Auto-Generated Unit/Provenance Forms; UI Undo/Redo | **Passed:** 56 fast Python tests + property fuzz suite + 8 Vitest tests + end-to-end live browser verification across all workspaces with zero console errors |
| **M2** *(Completed)* | Editable Sky/Calendar & Climate Fundamentals; Python `RulePlugin` Registry & Halo-Aware Dependency DAG; Soil Moisture, Growing Season & Species Suitability Rasters; Plant Placement, Consistency Warnings, Pinning/Overrides, `rule.explain(target)` Causal Panel | **Passed:** 66 Python tests (including slow 40×300 fuzz & 5,000-event `<100ms` snapshot benchmark) + 9 Vitest tests + end-to-end live browser verification across chunk boundaries |
| *M3–M5* | *Future out-of-scope: Settlements/Inhabitants/Active Clock (M3), Subjective Memory & Tiered Cognition (M4), 3D Client (M5)* | *Boundaries preserved only; no implementation in M1–M2* |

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
