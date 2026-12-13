# World Studio — SQLite Data Model & Pydantic v2 Specification

This document is the authoritative schema specification for **Milestones 1a–3 (including M2.1)**. SQLite (3.45+, WAL mode, `PRAGMA foreign_keys = ON`, `STRICT` tables) serves as the single working source of truth.

---

## 1. Core Design Invariants

1. **Zero silent defaults to zero:** Every property on singleton fundamentals, definitions, and instances is wrapped in `ProvenanceValue(value, si_unit, epistemic_state, ...)` where `epistemic_state = "unknown"` requires `value = None`.
2. **SI units internally:** All numeric quantities are persisted in canonical SI / world-orbital units (`m`, `m^2`, `K`, `dK`, `s`, `day`, `yr`, `1/day`, `1/yr`, `deg`, `K/m`, `m/m`, `1/m^2`, `kg`, `kg/m^2`, `kg/day`, `1` for dimensionless fractions). Display units (`°C`, `mm`, `km`, `ha`, `t`, `kg/ha`, `t/ha`, `g/day`, `hr`, `%/day`, `%/yr`) live purely in schema metadata and UI converters. Note `day` and `yr` denote world-local orbital days and years resolved via the world's registered calendar fundamentals rather than hardcoded Earth constants.
3. **Fundamentals as Registered Singleton Archetypes:** Planetary, astronomical/calendar, and regional climate fundamentals are **not** hardcoded tables or fixed Pydantic classes. They are registered from YAML as `kind: singleton` Archetypes and instantiated as world-scoped singleton `instances`. Seasons are either **derived** from `axial_tilt_deg` + `reference_latitude_deg` (+ `days_per_year`) or **authored/pinned** using standard property provenance—never dual-authored.
4. **Unified Archetype-Driven Entities & Planar Geometries:** There is no hardcoded `vector_features` table or `feature_type` enum. Feature types (rivers, ponds, regions, buildings, roads, trees) come strictly from registered Archetypes:
   - `entity_pair`: Reusable Catalog `Definition` + individual `Instances` bound to `(definition_id, definition_version)`.
   - `instance_only`: Instantiates directly as an `Instance` (`definition_id = NULL`) without a redundant Catalog Definition.
   - `singleton`: At most one active `Instance` per `(world_id, archetype_id)` (`definition_id = NULL`), used for world/climate/calendar fundamentals.
   - `standalone_definition`: Reusable Catalog `Definitions` only (no instances).
   Spatial placement (`Point`, `LineString`, `Polygon`) is stored in an indexed `instance_geometries` table with explicit `(min_x, min_y, max_x, max_y)` bounds.
5. **Immutable Catalog, Definition Versions & Authoritative Raster Blobs:**
   - SQLite `BEFORE UPDATE` and `BEFORE DELETE` triggers lock `registered_archetypes`, `definitions`, `raster_blobs`, and `events` against mutation or deletion.
   - Definition archival/retraction status lives in a separate mutable `definition_status` table.
   - Only `authored` and `pin_override` raster chunks live in immutable `raster_blobs` + `raster_chunk_refs`.
6. **Separate Mutable Derived Cache Store:** Derived raster chunks live in `derived_raster_cache` (mutable, garbage-collectible, excluded from `canonical_root_sha256`). Recalculation events record metadata only (`rule_id`, `rule_version`, `params_hash`, `touched_chunks`, `output_hash`).
7. **Single Command Channel:** Every authoritative mutation executes exclusively via `world_studio.persistence._writers` inside an active `CommandBus` `BEGIN IMMEDIATE` transaction that atomically appends a matching `events` row.

---

## 2. Authoritative SQLite DDL

```sql
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;
PRAGMA synchronous = NORMAL;

-- ============================================================================
-- 1. WORLDS & METADATA
-- ============================================================================
CREATE TABLE worlds (
    world_id                  TEXT PRIMARY KEY,
    name                      TEXT NOT NULL,
    description               TEXT NOT NULL DEFAULT '',
    schema_format_version     INTEGER NOT NULL DEFAULT 1,
    chunk_size_m              REAL NOT NULL DEFAULT 256.0
                              CHECK (chunk_size_m IN (64.0, 128.0, 256.0, 512.0)),
    prng_seed                 INTEGER NOT NULL,
    parent_world_id           TEXT,
    branched_from_event_seq   INTEGER,
    branched_from_snapshot_id TEXT,
    created_at                TEXT NOT NULL,
    updated_at                TEXT NOT NULL
) STRICT;

-- ============================================================================
-- 2. WORLD CLOCK & REPRODUCIBILITY STATE
-- ============================================================================
CREATE TABLE world_clock (
    world_id              TEXT PRIMARY KEY REFERENCES worlds(world_id),
    current_tick          INTEGER NOT NULL DEFAULT 0 CHECK (current_tick >= 0),
    seconds_per_tick      REAL NOT NULL DEFAULT 3600.0 CHECK (seconds_per_tick > 0.0),
    is_paused             INTEGER NOT NULL DEFAULT 1 CHECK (is_paused IN (0, 1)),
    prng_state_json       TEXT NOT NULL,
    scheduled_events_json TEXT NOT NULL DEFAULT '[]',
    updated_event_seq     INTEGER NOT NULL
) STRICT;

-- ============================================================================
-- 3. REGISTERED ARCHETYPES (IMMUTABLE SQLITE SINGLE SOURCE OF TRUTH)
-- ============================================================================
CREATE TABLE registered_archetypes (
    world_id             TEXT NOT NULL REFERENCES worlds(world_id),
    archetype_id         TEXT NOT NULL,
    archetype_version    INTEGER NOT NULL CHECK (archetype_version >= 1),
    kind                 TEXT NOT NULL
                         CHECK (kind IN (
                             'entity_pair',
                             'standalone_definition',
                             'instance_only',
                             'singleton'
                         )),
    display_name         TEXT NOT NULL,
    description          TEXT NOT NULL DEFAULT '',
    spec_json            TEXT NOT NULL,
    spec_sha256          TEXT NOT NULL,
    source_filename      TEXT,
    registered_event_seq INTEGER NOT NULL,
    registered_at        TEXT NOT NULL,
    PRIMARY KEY (world_id, archetype_id, archetype_version)
) STRICT;

CREATE TRIGGER trg_registered_archetypes_no_update
BEFORE UPDATE ON registered_archetypes
BEGIN
    SELECT RAISE(ABORT, 'registered_archetypes rows are immutable');
END;

CREATE TRIGGER trg_registered_archetypes_no_delete
BEFORE DELETE ON registered_archetypes
BEGIN
    SELECT RAISE(ABORT, 'registered_archetypes rows cannot be deleted');
END;

-- ============================================================================
-- 4. IMMUTABLE VERSIONED DEFINITIONS + MUTABLE ARCHIVAL STATUS
-- ============================================================================
CREATE TABLE definitions (
    world_id           TEXT NOT NULL REFERENCES worlds(world_id),
    definition_id      TEXT NOT NULL,
    definition_version INTEGER NOT NULL CHECK (definition_version >= 1),
    archetype_id       TEXT NOT NULL,
    archetype_version  INTEGER NOT NULL,
    name               TEXT NOT NULL,
    slug               TEXT NOT NULL,
    properties_json    TEXT NOT NULL,
    created_event_seq  INTEGER NOT NULL,
    created_at         TEXT NOT NULL,
    PRIMARY KEY (world_id, definition_id, definition_version),
    FOREIGN KEY (world_id, archetype_id, archetype_version)
        REFERENCES registered_archetypes(world_id, archetype_id, archetype_version)
) STRICT;

CREATE TRIGGER trg_definitions_no_update
BEFORE UPDATE ON definitions
BEGIN
    SELECT RAISE(ABORT, 'definitions version rows are immutable');
END;

CREATE TRIGGER trg_definitions_no_delete
BEFORE DELETE ON definitions
BEGIN
    SELECT RAISE(ABORT, 'definitions version rows cannot be deleted');
END;

CREATE INDEX idx_definitions_archetype
    ON definitions(world_id, archetype_id, archetype_version);

-- Mutable archival & undo-retraction status for immutable definition versions
CREATE TABLE definition_status (
    world_id           TEXT NOT NULL,
    definition_id      TEXT NOT NULL,
    definition_version INTEGER NOT NULL,
    is_archived        INTEGER NOT NULL DEFAULT 0 CHECK (is_archived IN (0, 1)),
    is_retracted       INTEGER NOT NULL DEFAULT 0 CHECK (is_retracted IN (0, 1)),
    updated_event_seq  INTEGER NOT NULL,
    updated_at         TEXT NOT NULL,
    PRIMARY KEY (world_id, definition_id, definition_version),
    FOREIGN KEY (world_id, definition_id, definition_version)
        REFERENCES definitions(world_id, definition_id, definition_version)
) STRICT;

-- ============================================================================
-- 5. ENTITY INSTANCES (INCLUDING SINGLETON FUNDAMENTALS & DIRECT FEATURES)
-- ============================================================================
CREATE TABLE instances (
    world_id           TEXT NOT NULL REFERENCES worlds(world_id),
    instance_id        TEXT NOT NULL,
    archetype_id       TEXT NOT NULL,
    archetype_version  INTEGER NOT NULL,
    definition_id      TEXT,
    definition_version INTEGER,
    is_singleton       INTEGER NOT NULL DEFAULT 0 CHECK (is_singleton IN (0, 1)),
    name               TEXT NOT NULL,
    properties_json    TEXT NOT NULL,
    is_deleted         INTEGER NOT NULL DEFAULT 0 CHECK (is_deleted IN (0, 1)),
    created_event_seq  INTEGER NOT NULL,
    updated_event_seq  INTEGER NOT NULL,
    PRIMARY KEY (world_id, instance_id),
    CHECK ((definition_id IS NULL) = (definition_version IS NULL)),
    CHECK (is_singleton = 0 OR definition_id IS NULL),
    FOREIGN KEY (world_id, archetype_id, archetype_version)
        REFERENCES registered_archetypes(world_id, archetype_id, archetype_version),
    FOREIGN KEY (world_id, definition_id, definition_version)
        REFERENCES definitions(world_id, definition_id, definition_version)
) STRICT;

CREATE INDEX idx_instances_archetype
    ON instances(world_id, archetype_id, archetype_version) WHERE is_deleted = 0;
CREATE INDEX idx_instances_def
    ON instances(world_id, definition_id, definition_version)
    WHERE is_deleted = 0 AND definition_id IS NOT NULL;
CREATE UNIQUE INDEX idx_instances_singleton
    ON instances(world_id, archetype_id)
    WHERE is_singleton = 1 AND is_deleted = 0;

-- ============================================================================
-- 6. OPTIONAL PLANAR GEOMETRIES FOR INSTANCES (BOUNDING-BOX INDEXED)
-- ============================================================================
CREATE TABLE instance_geometries (
    world_id          TEXT NOT NULL,
    instance_id       TEXT NOT NULL,
    geometry_type     TEXT NOT NULL
                      CHECK (geometry_type IN ('Point', 'LineString', 'Polygon')),
    geometry_json     TEXT NOT NULL,
    min_x             REAL NOT NULL,
    min_y             REAL NOT NULL,
    max_x             REAL NOT NULL,
    max_y             REAL NOT NULL,
    updated_event_seq INTEGER NOT NULL,
    PRIMARY KEY (world_id, instance_id),
    CHECK (min_x <= max_x AND min_y <= max_y),
    FOREIGN KEY (world_id, instance_id)
        REFERENCES instances(world_id, instance_id)
) STRICT;

CREATE INDEX idx_instance_geometries_bbox
    ON instance_geometries(world_id, min_x, max_x, min_y, max_y);

-- ============================================================================
-- 7. NAVIGABLE RELATIONSHIPS
-- ============================================================================
CREATE TABLE relationships (
    world_id          TEXT NOT NULL REFERENCES worlds(world_id),
    relationship_id   TEXT NOT NULL,
    rel_type          TEXT NOT NULL,
    source_kind       TEXT NOT NULL
                      CHECK (source_kind IN ('world', 'definition', 'instance', 'rule')),
    source_id         TEXT NOT NULL,
    target_kind       TEXT NOT NULL
                      CHECK (target_kind IN ('world', 'definition', 'instance', 'rule')),
    target_id         TEXT NOT NULL,
    properties_json   TEXT NOT NULL DEFAULT '{}',
    is_deleted        INTEGER NOT NULL DEFAULT 0 CHECK (is_deleted IN (0, 1)),
    created_event_seq INTEGER NOT NULL,
    updated_event_seq INTEGER NOT NULL,
    PRIMARY KEY (world_id, relationship_id)
) STRICT;

CREATE INDEX idx_relationships_source
    ON relationships(world_id, source_kind, source_id) WHERE is_deleted = 0;
CREATE INDEX idx_relationships_target
    ON relationships(world_id, target_kind, target_id) WHERE is_deleted = 0;

-- ============================================================================
-- 8. SPATIAL RASTERS: IMMUTABLE AUTHORED/PIN STORE + MUTABLE DERIVED CACHE
-- ============================================================================
CREATE TABLE active_chunks (
    world_id            TEXT NOT NULL REFERENCES worlds(world_id),
    cx                  INTEGER NOT NULL,
    cy                  INTEGER NOT NULL,
    is_active           INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    activated_event_seq INTEGER NOT NULL,
    PRIMARY KEY (world_id, cx, cy)
) STRICT;

CREATE TABLE raster_layers (
    world_id                  TEXT NOT NULL REFERENCES worlds(world_id),
    layer_id                  TEXT NOT NULL,
    name                      TEXT NOT NULL,
    kind                      TEXT NOT NULL CHECK (kind IN ('authored', 'derived')),
    cell_size_m               REAL NOT NULL CHECK (cell_size_m IN (1.0, 2.0, 4.0, 8.0, 16.0, 32.0, 64.0)),
    si_unit                   TEXT NOT NULL,
    value_min                 REAL,
    value_max                 REAL,
    producing_rule_id         TEXT,
    producing_rule_version    TEXT,
    target_definition_id      TEXT,
    target_definition_version INTEGER,
    created_event_seq         INTEGER NOT NULL,
    PRIMARY KEY (world_id, layer_id)
) STRICT;

-- Content-addressed IMMUTABLE chunk blobs (ONLY 'authored' and 'pin_override' planes)
CREATE TABLE raster_blobs (
    blob_sha256    TEXT PRIMARY KEY,
    encoding       TEXT NOT NULL DEFAULT 'wsr1_zlib',
    cells_per_side INTEGER NOT NULL CHECK (cells_per_side > 0),
    raw_byte_len   INTEGER NOT NULL CHECK (raw_byte_len > 0),
    data           BLOB NOT NULL
) STRICT;

CREATE TRIGGER trg_raster_blobs_no_update
BEFORE UPDATE ON raster_blobs
BEGIN
    SELECT RAISE(ABORT, 'raster_blobs rows are immutable');
END;

CREATE TRIGGER trg_raster_blobs_no_delete
BEFORE DELETE ON raster_blobs
BEGIN
    SELECT RAISE(ABORT, 'raster_blobs rows cannot be deleted');
END;

CREATE TABLE world_raster_blobs (
    world_id    TEXT NOT NULL REFERENCES worlds(world_id),
    blob_sha256 TEXT NOT NULL REFERENCES raster_blobs(blob_sha256),
    PRIMARY KEY (world_id, blob_sha256)
) STRICT;

CREATE TABLE raster_chunk_refs (
    world_id          TEXT NOT NULL,
    layer_id          TEXT NOT NULL,
    plane             TEXT NOT NULL CHECK (plane IN ('authored', 'pin_override')),
    cx                INTEGER NOT NULL,
    cy                INTEGER NOT NULL,
    blob_sha256       TEXT NOT NULL REFERENCES raster_blobs(blob_sha256),
    updated_event_seq INTEGER NOT NULL,
    PRIMARY KEY (world_id, layer_id, plane, cx, cy),
    FOREIGN KEY (world_id, layer_id) REFERENCES raster_layers(world_id, layer_id),
    FOREIGN KEY (world_id, cx, cy) REFERENCES active_chunks(world_id, cx, cy)
) STRICT;

-- Separate MUTABLE, garbage-collectible cache store for derived raster chunks
-- Excluded from canonical_root_sha256!
CREATE TABLE derived_raster_cache (
    world_id              TEXT NOT NULL,
    layer_id              TEXT NOT NULL,
    cx                    INTEGER NOT NULL,
    cy                    INTEGER NOT NULL,
    cells_per_side        INTEGER NOT NULL CHECK (cells_per_side > 0),
    blob_sha256           TEXT,
    data                  BLOB,
    is_dirty              INTEGER NOT NULL DEFAULT 1 CHECK (is_dirty IN (0, 1)),
    rule_id               TEXT,
    rule_version          TEXT,
    params_hash           TEXT,
    computed_at_event_seq INTEGER,
    PRIMARY KEY (world_id, layer_id, cx, cy),
    FOREIGN KEY (world_id, layer_id) REFERENCES raster_layers(world_id, layer_id),
    FOREIGN KEY (world_id, cx, cy) REFERENCES active_chunks(world_id, cx, cy)
) STRICT;

CREATE INDEX idx_derived_cache_dirty
    ON derived_raster_cache(world_id, layer_id, is_dirty) WHERE is_dirty = 1;

-- ============================================================================
-- 9. RULES, PARAMETERS & CONSISTENCY WARNINGS (MUTABLE DERIVED CACHE)
-- ============================================================================
CREATE TABLE rule_configs (
    world_id          TEXT NOT NULL REFERENCES worlds(world_id),
    rule_id           TEXT NOT NULL,
    rule_version      TEXT NOT NULL,
    enabled           INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    parameters_json   TEXT NOT NULL DEFAULT '{}',
    updated_event_seq INTEGER NOT NULL,
    PRIMARY KEY (world_id, rule_id)
) STRICT;

CREATE TABLE consistency_warnings (
    world_id              TEXT NOT NULL REFERENCES worlds(world_id),
    warning_id            TEXT NOT NULL,
    rule_id               TEXT NOT NULL,
    severity              TEXT NOT NULL CHECK (severity IN ('info', 'warning', 'error')),
    target_kind           TEXT NOT NULL,
    target_id             TEXT NOT NULL,
    x_m                   REAL,
    y_m                   REAL,
    code                  TEXT NOT NULL,
    message               TEXT NOT NULL,
    details_json          TEXT NOT NULL DEFAULT '{}',
    computed_at_event_seq INTEGER NOT NULL,
    PRIMARY KEY (world_id, warning_id)
) STRICT;

-- ============================================================================
-- 10. MARKDOWN NOTES & OPEN QUESTIONS
-- ============================================================================
CREATE TABLE notes (
    world_id          TEXT NOT NULL REFERENCES worlds(world_id),
    note_id           TEXT NOT NULL,
    title             TEXT NOT NULL,
    body_md           TEXT NOT NULL DEFAULT '',
    tags_json         TEXT NOT NULL DEFAULT '[]',
    attachments_json  TEXT NOT NULL DEFAULT '[]',
    is_deleted        INTEGER NOT NULL DEFAULT 0 CHECK (is_deleted IN (0, 1)),
    created_event_seq INTEGER NOT NULL,
    updated_event_seq INTEGER NOT NULL,
    PRIMARY KEY (world_id, note_id)
) STRICT;

-- ============================================================================
-- 11. APPEND-ONLY COMMAND / EVENT JOURNAL, UNDO STATE & SNAPSHOTS
-- ============================================================================
CREATE TABLE events (
    world_id              TEXT NOT NULL REFERENCES worlds(world_id),
    seq                   INTEGER NOT NULL CHECK (seq >= 1),
    event_id              TEXT NOT NULL UNIQUE,
    command_type          TEXT NOT NULL,
    actor_kind            TEXT NOT NULL CHECK (actor_kind IN ('author', 'simulation', 'system')),
    simulation_mode       TEXT CHECK (simulation_mode IS NULL OR simulation_mode IN ('stateless_derived', 'stateful_tick')),
    world_tick            INTEGER NOT NULL CHECK (world_tick >= 0),
    created_at            TEXT NOT NULL,
    undoable              INTEGER NOT NULL CHECK (undoable IN (0, 1)),
    reverts_seq           INTEGER,
    reapplies_seq         INTEGER,
    affected_targets_json TEXT NOT NULL DEFAULT '[]',
    forward_payload_json  TEXT NOT NULL,
    inverse_payload_json  TEXT,
    rule_snapshot_json    TEXT,
    event_sha256          TEXT NOT NULL,
    PRIMARY KEY (world_id, seq)
) STRICT;

CREATE TRIGGER trg_events_no_update
BEFORE UPDATE ON events
BEGIN
    SELECT RAISE(ABORT, 'events table is strictly append-only');
END;

CREATE TRIGGER trg_events_no_delete
BEFORE DELETE ON events
BEGIN
    SELECT RAISE(ABORT, 'events cannot be deleted');
END;

CREATE INDEX idx_events_stateful_sim
    ON events(world_id, actor_kind, simulation_mode, seq)
    WHERE actor_kind = 'simulation' AND simulation_mode = 'stateful_tick';

CREATE TABLE undo_state (
    world_id           TEXT PRIMARY KEY REFERENCES worlds(world_id),
    undo_stack_json    TEXT NOT NULL DEFAULT '[]',
    redo_stack_json    TEXT NOT NULL DEFAULT '[]',
    last_event_seq     INTEGER NOT NULL DEFAULT 0,
    event_chain_sha256 TEXT NOT NULL DEFAULT 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855'
) STRICT;

CREATE TABLE snapshots (
    world_id              TEXT NOT NULL REFERENCES worlds(world_id),
    snapshot_id           TEXT NOT NULL,
    label                 TEXT NOT NULL,
    description           TEXT NOT NULL DEFAULT '',
    event_seq             INTEGER NOT NULL,
    world_tick            INTEGER NOT NULL,
    is_auto               INTEGER NOT NULL DEFAULT 0 CHECK (is_auto IN (0, 1)),
    season_key            TEXT,
    canonical_root_sha256 TEXT NOT NULL,
    state_bundle_json     TEXT NOT NULL,
    created_at            TEXT NOT NULL,
    PRIMARY KEY (world_id, snapshot_id)
) STRICT;
```

---

## 3. Pydantic v2 Domain & Command Models

All models use `model_config = ConfigDict(extra="forbid", frozen=True)`.

### 3.1 Epistemic Provenance & SI Value Primitives (`core/types.py`)

```python
from __future__ import annotations
from enum import StrEnum
from math import isfinite
from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator

class EpistemicState(StrEnum):
    UNKNOWN = "unknown"
    AUTHORED = "authored"
    DERIVED = "derived"
    CONSTRAINED = "constrained"
    PINNED = "pinned"

def _assert_no_nonfinite_floats(obj: Any) -> None:
    if isinstance(obj, float):
        if not isfinite(obj):
            raise ValueError("NaN and Infinity are forbidden")
    elif isinstance(obj, list):
        for item in obj:
            _assert_no_nonfinite_floats(item)
    elif isinstance(obj, dict):
        for val in obj.values():
            _assert_no_nonfinite_floats(val)

class ProvenanceValue(BaseModel):
    """Typed property value carrying explicit provenance on Singletons, Definitions, or Instances."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    value: float | int | str | bool | list[Any] | dict[str, Any] | None = None
    si_unit: str | None = None
    epistemic_state: EpistemicState = EpistemicState.UNKNOWN
    simulated_value: float | int | str | bool | list[Any] | dict[str, Any] | None = None
    producing_rule_id: str | None = None
    producing_rule_version: str | None = None
    constraint_note: str | None = None

    @model_validator(mode="after")
    def _validate_invariants(self) -> ProvenanceValue:
        if self.epistemic_state == EpistemicState.UNKNOWN:
            if self.value is not None:
                raise ValueError("UNKNOWN epistemic state must have value=None")
        else:
            if self.value is None:
                raise ValueError(f"{self.epistemic_state} requires a non-null value")
        _assert_no_nonfinite_floats(self.value)
        _assert_no_nonfinite_floats(self.simulated_value)
        return self
```

### 3.2 Registered Archetypes & Closed Roles/Semantics (`schemas_entities/models.py`, `schemas_entities/semantics.py`)

```python
SCHEMA_SEMANTICS_VERSION = 2

class ArchetypeRole(StrEnum):
    # M2 environmental & ecological roles
    SURFACE_WATER = "surface_water"
    HABITAT_SPECIES = "habitat_species"
    # M3 pre-industrial settlement, demography, agriculture & education roles
    INHABITANT = "inhabitant"
    HOUSEHOLD = "household"
    SHELTER = "shelter"
    STORAGE_STRUCTURE = "storage_structure"
    CULTIVATED_FIELD = "cultivated_field"
    EDUCATION_BUILDING = "education_building"
    TOOL_OR_VEHICLE = "tool_or_vehicle"
    CONSTRUCTION_MATERIAL = "construction_material"

class FieldSemantic(StrEnum):
    # Singleton fundamentals (single-authority across world singletons)
    DAY_LENGTH = "day_length"                                  # float, s
    DAYS_PER_YEAR = "days_per_year"                            # float, day
    AXIAL_TILT = "axial_tilt"                                  # float, deg
    REFERENCE_LATITUDE = "reference_latitude"                  # float, deg
    SEASONS = "seasons"                                        # season_list, None
    MEAN_ANNUAL_RAINFALL = "mean_annual_rainfall"              # float, m
    SEASONAL_RAINFALL_AMPLITUDE = "seasonal_rainfall_amplitude"# float, 1 ([0, 1] M2.1 wet/dry modulation)
    WET_SEASON_PEAK_DAY = "wet_season_peak_day"                # float, day (M2.1 peak wet-season orbital day)
    MEAN_ANNUAL_TEMP = "mean_annual_temp"                      # float, K
    SEASONAL_TEMP_AMPLITUDE = "seasonal_temp_amplitude"        # float, dK
    LAPSE_RATE = "lapse_rate"                                  # float, K/m
    PERMITTED_POWER_SOURCES = "permitted_power_sources"        # json (list[str]), None (world tech fundamental!)

    # Surface-water spatial feature attributes (requires role surface_water)
    WATER_CHANNEL_WIDTH = "water_channel_width"                # float, m

    # Habitat species definition requirements & derived suitability (requires role habitat_species)
    HABITAT_MOISTURE_RANGE = "habitat_moisture_range"          # range_float, 1
    HABITAT_GROWING_DAYS_RANGE = "habitat_growing_days_range"  # range_float, day
    HABITAT_GROWING_DAYS_MIN = "habitat_growing_days_min"      # float, day
    HABITAT_ELEVATION_RANGE = "habitat_elevation_range"        # range_float, m
    HABITAT_TEMPERATURE_RANGE = "habitat_temperature_range"    # range_float, K
    HABITAT_SUITABILITY = "habitat_suitability"                # float, 1 (derived_by_rule required)

    # M3 Inhabitant demography, needs & education (requires role inhabitant)
    ADULTHOOD_AGE = "adulthood_age"                            # float, yr (definition_fields: adult >= threshold)
    SCHOOL_AGE_RANGE = "school_age_range"                      # range_float, yr (definition_fields: eligible student ages)
    ADULT_DAILY_RATION = "adult_daily_ration"                  # float, kg/day (definition_fields)
    CHILD_DAILY_RATION = "child_daily_ration"                  # float, kg/day (definition_fields)
    INHABITANT_AGE = "inhabitant_age"                          # float, yr (instance_fields)
    LIFE_STAGE = "life_stage"                                  # enum {"child", "adult"}, None (instance_fields)
    NUTRITION_LEVEL = "nutrition_level"                        # float, 1 ([0, 1], instance_fields)
    ENERGY_LEVEL = "energy_level"                              # float, 1 ([0, 1], instance_fields)
    EDUCATION_PROGRESS = "education_progress"                  # float, s (display hr, instance_fields)
    CURRENT_ACTIVITY = "current_activity"                      # string, None (instance_fields)

    # M3 Households, shelters, storage, materials & school buildings
    MATERIAL_DURABILITY_YEARS = "material_durability_years"    # float, yr (definition_fields, construction_material)
    PRIMARY_MATERIAL = "primary_material"                      # string, None (references construction_material slug)
    SHELTER_CAPACITY = "shelter_capacity"                      # int, None (shelter)
    STUDENT_CAPACITY = "student_capacity"                      # int, None (education_building)
    DAILY_INSTRUCTION_DURATION = "daily_instruction_duration"  # float, s (display hr, education_building)
    STRUCTURAL_CONDITION = "structural_condition"              # float, 1 ([0, 1], shelter/storage/education_building)
    STORAGE_CAPACITY_MASS = "storage_capacity_mass"            # float, kg (storage_structure / household)
    STORAGE_SPOILAGE_RATE = "storage_spoilage_rate"            # float, 1/day (storage_structure / household)
    FOOD_STOCK_MASS = "food_stock_mass"                        # float, kg (storage_structure / household)
    EQUIPMENT_INVENTORY = "equipment_inventory"                # json, None ({tool_slug: count} on household/storage)

    # M3 Cultivated fields & crops (requires role cultivated_field)
    CROP_MATURATION_DAYS = "crop_maturation_days"              # float, day (definition_fields)
    CROP_BASE_YIELD = "crop_base_yield"                        # float, kg/m^2 (display kg/ha, definition_fields)
    CROP_MOISTURE_RANGE = "crop_moisture_range"                # range_float, 1 (definition_fields)
    CROP_TEMPERATURE_RANGE = "crop_temperature_range"          # range_float, K (definition_fields)
    CROP_GROWTH_PROGRESS = "crop_growth_progress"              # float, 1 ([0, 1], instance_fields)
    CROP_HEALTH = "crop_health"                                # float, 1 ([0, 1], instance_fields)
    HARVESTABLE_YIELD_MASS = "harvestable_yield_mass"          # float, kg (instance_fields)

    # M3 Equipment, tools & vehicles (requires role tool_or_vehicle; checked against world permitted_power_sources)
    POWER_SOURCE = "power_source"                              # string, None (validated against singleton permitted_power_sources)
    CULTIVATION_SPEED_MULTIPLIER = "cultivation_speed_multiplier" # float, 1 (definition_fields)
    HAUL_CAPACITY_MASS = "haul_capacity_mass"                  # float, kg (definition_fields)

class ArchetypeKind(StrEnum):
    ENTITY_PAIR = "entity_pair"                  # Reusable Definition + Instances
    STANDALONE_DEFINITION = "standalone_definition"  # Definitions only
    INSTANCE_ONLY = "instance_only"              # Direct Instances (no Definition)
    SINGLETON = "singleton"                      # Single world-scoped Instance (e.g. Fundamentals)

class GeometryType(StrEnum):
    POINT = "Point"
    LINESTRING = "LineString"
    POLYGON = "Polygon"

class FieldType(StrEnum):
    FLOAT = "float"
    INT = "int"
    STRING = "string"
    BOOL = "bool"
    ENUM = "enum"
    RANGE_FLOAT = "range_float"  # {"min": float, "max": float} in SI units
    SEASON_LIST = "season_list"  # Ordered list of SeasonEntry dicts (derived or authored/pinned)
    JSON = "json"                # Validated JSON array/object

class FieldSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    label: str
    field_type: FieldType
    semantics: FieldSemantic | None = None  # Validated against exact field_type + canonical si_unit + placement
    si_unit: str | None = None
    display_unit: str | None = None
    min_value: float | None = None
    max_value: float | None = None
    enum_values: list[str] | None = None
    derived_by_rule: str | None = None  # Marks derived fields (e.g. seasons derived from tilt & latitude; overrideable via PINNED)
    required: bool = False
    description: str = ""

class SpatialGeometrySpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    allowed_geometry_types: list[GeometryType] = Field(default_factory=list)
    geometry_required: bool = False

class ArchetypeSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    archetype_id: str = Field(pattern=r"^[a-z][a-z0-9_-]*$")
    kind: ArchetypeKind
    roles: list[ArchetypeRole] = Field(default_factory=list)
    display_name: str
    description: str = ""
    definition_fields: list[FieldSpec] = Field(default_factory=list)
    instance_fields: list[FieldSpec] = Field(default_factory=list)
    allowed_relationships: list[str] = Field(default_factory=list)
    geometry: SpatialGeometrySpec = Field(default_factory=SpatialGeometrySpec)
```

### 3.3 Singleton Fundamentals & Seasons Semantics
- Astronomical/calendar and regional climate fundamentals are authored by registering `kind: singleton` YAML archetypes (for example, `astronomy_calendar` and `regional_climate` in synthetic test fixtures or user workspaces) and creating/updating their singleton `Instance`.
- **Seasons single-authority rule:** On a calendar singleton archetype:
  - If `seasons` is configured with `derived_by_rule` (e.g., derived from `axial_tilt_deg`, `reference_latitude_deg`, and `days_per_year`), it starts `UNKNOWN` until inputs are known, transitions to `DERIVED` when computed, and if the author overrides it, transitions to `PINNED` (retaining `simulated_value` for side-by-side comparison).
  - Alternatively, an archetype without axial-tilt derivation declares `seasons` as a regular field (`AUTHORED` or `UNKNOWN`).
  - Seasons are **never dual-authored** alongside conflicting active derivations without an explicit `PINNED` state.
- `WorldClock` resolves `(tick -> calendar readout)` dynamically by inspecting the world's calendar singleton instance (if present and `day_length_seconds` / `days_per_year` are known); otherwise calendar readout explicitly reports `epistemic_state = "unknown"` while `current_tick` and elapsed SI seconds remain exact.

### 3.4 Definitions, Status, Instances & Planar Geometries

```python
class PlanarGeometry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    geometry_type: GeometryType
    coordinates: Any  # Point: [x, y]; LineString: [[x, y], ...]; Polygon: [[[x, y], ...], ...]
    min_x: float
    min_y: float
    max_x: float
    max_y: float

class DefinitionRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    world_id: str
    definition_id: str
    definition_version: int = Field(ge=1)
    archetype_id: str
    archetype_version: int = Field(ge=1)
    name: str
    slug: str
    properties: dict[str, ProvenanceValue]
    created_event_seq: int
    created_at: str

class DefinitionStatusRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    world_id: str
    definition_id: str
    definition_version: int = Field(ge=1)
    is_archived: bool = False
    is_retracted: bool = False
    updated_event_seq: int
    updated_at: str

class InstanceRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    world_id: str
    instance_id: str
    archetype_id: str
    archetype_version: int = Field(ge=1)
    definition_id: str | None = None
    definition_version: int | None = None
    is_singleton: bool = False
    name: str
    properties: dict[str, ProvenanceValue]
    geometry: PlanarGeometry | None = None
    is_deleted: bool = False
    created_event_seq: int
    updated_event_seq: int
```

### 3.5 Recalculation Metadata Events (No Derived Blobs in History)

When derived rasters or derived properties are recomputed, `RecordDerivedRecalculationCommand` updates the mutable `derived_raster_cache` (and/or derived `ProvenanceValue` entries) and appends a lightweight metadata-only event (`undoable = False`, `simulation_mode = "stateless_derived"`):

```python
class DerivedRecalculationMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    rule_id: str
    rule_version: str
    params_sha256: str
    touched_chunks: list[tuple[int, int]]
    output_sha256: str
```

### 3.6 Household, Kinship & Settlement Relationships (M3)

M3 models households, kinship, agricultural tenure, shelter occupancy, and school enrollment via the `relationships` table (validated against each registered Archetype's `allowed_relationships`):

| `rel_type` | `source_kind` Role | `target_kind` Role | Semantics & Consistency Checks |
| --- | --- | --- | --- |
| `member_of_household` | `inhabitant` | `household` | Binds an adult or child to a domestic unit sharing shelter, provisions, and tools. |
| `parent_of` | `inhabitant` | `inhabitant` | Directed kinship link; emits `KINSHIP_AGE_INCONSISTENCY` warning if `parent.inhabitant_age <= child.inhabitant_age` and rejects directed cycles. |
| `partner_of` | `inhabitant` | `inhabitant` | Adult partnership/spousal kinship link (emits warning if either endpoint is `< adulthood_age`). |
| `kin_of` | `inhabitant` | `inhabitant` | General extended kinship link (sibling, grandparent, cousin) with optional `properties: {"relation": "..."}`. |
| `occupies_shelter` | `household` | `shelter` | Assigns a household to a wood/stone shelter; emits `SHELTER_OVER_CAPACITY` warning if members exceed `shelter_capacity`. |
| `tends_field` | `household` | `cultivated_field` | Assigns cultivation & harvest responsibility for a field polygon to a household. |
| `uses_storage` | `household` | `storage_structure` | Connects a household to a household or communal granary/storehouse for harvest deposits and daily ration withdrawals. |
| `enrolled_at` | `inhabitant` | `education_building` | Enrolls a child (`inhabitant_age < adulthood_age`) at a school building. |
| `teaches_at` | `inhabitant` | `education_building` | Assigns an adult instructor (`inhabitant_age >= adulthood_age`) to staff a school building. |

### 3.7 World Clock Auto-Snapshot Configuration & Retention (`WorldClockState` + `SnapshotRecord`)

`WorldClockState` (persisted in `world_clock.prng_state_json` + `scheduled_events_json`) includes deterministic auto-snapshot retention parameters (see [ADR-004](../decisions/ADR-004-stateful-clock-proposals-and-snapshot-retention.md)):

```python
class ScheduledEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schedule_id: str
    due_tick: int = Field(ge=1)
    priority: int = 100
    event_type: str
    target_id: str
    proposer_rule_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)

class WorldClockState(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    world_id: str
    current_tick: int = Field(default=0, ge=0)
    seconds_per_tick: float = Field(default=3600.0, gt=0.0)
    is_paused: bool = True
    prng_seed: int
    prng_step_counter: int = Field(default=0, ge=0)
    scheduled_events: list[ScheduledEvent] = Field(default_factory=list)
    auto_snapshot_interval_ticks: int | None = Field(default=None, ge=1)
    auto_snapshot_keep_recent: int = Field(default=10, ge=1)
    auto_snapshot_keep_one_per_season: bool = True
```

- Manual author snapshots (`is_auto = False`) are **never** pruned automatically.
- Auto-snapshots (`is_auto = True`) record `season_key` (`f"y{year}:{active_season_id}"` when calendar is known, else `None`) and prune older non-anchor auto-snapshots atomically so total auto-snapshots never exceed `auto_snapshot_keep_recent + elapsed_seasons`.
