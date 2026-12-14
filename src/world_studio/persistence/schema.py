"""Authoritative SQLite DDL and immutability triggers for World Studio."""

from __future__ import annotations

from world_studio.persistence.db import Database

SCHEMA_DDL = """
CREATE TABLE IF NOT EXISTS worlds (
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

CREATE TABLE IF NOT EXISTS world_clock (
    world_id              TEXT PRIMARY KEY REFERENCES worlds(world_id),
    current_tick          INTEGER NOT NULL DEFAULT 0 CHECK (current_tick >= 0),
    seconds_per_tick      REAL NOT NULL DEFAULT 86400.0 CHECK (seconds_per_tick > 0.0),
    is_paused             INTEGER NOT NULL DEFAULT 1 CHECK (is_paused IN (0, 1)),
    prng_state_json       TEXT NOT NULL,
    scheduled_events_json TEXT NOT NULL DEFAULT '[]',
    updated_event_seq     INTEGER NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS registered_archetypes (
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

CREATE TRIGGER IF NOT EXISTS trg_registered_archetypes_no_update
BEFORE UPDATE ON registered_archetypes
BEGIN
    SELECT RAISE(ABORT, 'registered_archetypes rows are immutable');
END;

CREATE TRIGGER IF NOT EXISTS trg_registered_archetypes_no_delete
BEFORE DELETE ON registered_archetypes
BEGIN
    SELECT RAISE(ABORT, 'registered_archetypes rows cannot be deleted');
END;

CREATE TABLE IF NOT EXISTS definitions (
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

CREATE TRIGGER IF NOT EXISTS trg_definitions_no_update
BEFORE UPDATE ON definitions
BEGIN
    SELECT RAISE(ABORT, 'definitions version rows are immutable');
END;

CREATE TRIGGER IF NOT EXISTS trg_definitions_no_delete
BEFORE DELETE ON definitions
BEGIN
    SELECT RAISE(ABORT, 'definitions version rows cannot be deleted');
END;

CREATE INDEX IF NOT EXISTS idx_definitions_archetype
    ON definitions(world_id, archetype_id, archetype_version);

CREATE TABLE IF NOT EXISTS definition_status (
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

CREATE TABLE IF NOT EXISTS instances (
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

CREATE INDEX IF NOT EXISTS idx_instances_archetype
    ON instances(world_id, archetype_id, archetype_version) WHERE is_deleted = 0;
CREATE INDEX IF NOT EXISTS idx_instances_def
    ON instances(world_id, definition_id, definition_version)
    WHERE is_deleted = 0 AND definition_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_instances_singleton
    ON instances(world_id, archetype_id)
    WHERE is_singleton = 1 AND is_deleted = 0;

CREATE TABLE IF NOT EXISTS instance_geometries (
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

CREATE INDEX IF NOT EXISTS idx_instance_geometries_bbox
    ON instance_geometries(world_id, min_x, max_x, min_y, max_y);

CREATE TABLE IF NOT EXISTS relationships (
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

CREATE INDEX IF NOT EXISTS idx_relationships_source
    ON relationships(world_id, source_kind, source_id) WHERE is_deleted = 0;
CREATE INDEX IF NOT EXISTS idx_relationships_target
    ON relationships(world_id, target_kind, target_id) WHERE is_deleted = 0;

CREATE TABLE IF NOT EXISTS active_chunks (
    world_id            TEXT NOT NULL REFERENCES worlds(world_id),
    cx                  INTEGER NOT NULL,
    cy                  INTEGER NOT NULL,
    is_active           INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    activated_event_seq INTEGER NOT NULL,
    PRIMARY KEY (world_id, cx, cy)
) STRICT;

CREATE TABLE IF NOT EXISTS raster_layers (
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

CREATE TABLE IF NOT EXISTS raster_blobs (
    blob_sha256    TEXT PRIMARY KEY,
    encoding       TEXT NOT NULL DEFAULT 'wsr1_zlib',
    cells_per_side INTEGER NOT NULL CHECK (cells_per_side > 0),
    raw_byte_len   INTEGER NOT NULL CHECK (raw_byte_len > 0),
    data           BLOB NOT NULL
) STRICT;

CREATE TRIGGER IF NOT EXISTS trg_raster_blobs_no_update
BEFORE UPDATE ON raster_blobs
BEGIN
    SELECT RAISE(ABORT, 'raster_blobs rows are immutable');
END;

CREATE TRIGGER IF NOT EXISTS trg_raster_blobs_no_delete
BEFORE DELETE ON raster_blobs
BEGIN
    SELECT RAISE(ABORT, 'raster_blobs rows cannot be deleted');
END;

CREATE TABLE IF NOT EXISTS world_raster_blobs (
    world_id    TEXT NOT NULL REFERENCES worlds(world_id),
    blob_sha256 TEXT NOT NULL REFERENCES raster_blobs(blob_sha256),
    PRIMARY KEY (world_id, blob_sha256)
) STRICT;

CREATE TABLE IF NOT EXISTS raster_chunk_refs (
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

CREATE TABLE IF NOT EXISTS derived_raster_cache (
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

CREATE INDEX IF NOT EXISTS idx_derived_cache_dirty
    ON derived_raster_cache(world_id, layer_id, is_dirty) WHERE is_dirty = 1;

CREATE TABLE IF NOT EXISTS rule_configs (
    world_id          TEXT NOT NULL REFERENCES worlds(world_id),
    rule_id           TEXT NOT NULL,
    rule_version      TEXT NOT NULL,
    enabled           INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    parameters_json   TEXT NOT NULL DEFAULT '{}',
    updated_event_seq INTEGER NOT NULL,
    PRIMARY KEY (world_id, rule_id)
) STRICT;

CREATE TABLE IF NOT EXISTS consistency_warnings (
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

CREATE TABLE IF NOT EXISTS notes (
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

CREATE TABLE IF NOT EXISTS events (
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

CREATE TRIGGER IF NOT EXISTS trg_events_no_update
BEFORE UPDATE ON events
BEGIN
    SELECT RAISE(ABORT, 'events table is strictly append-only');
END;

CREATE TRIGGER IF NOT EXISTS trg_events_no_delete
BEFORE DELETE ON events
BEGIN
    SELECT RAISE(ABORT, 'events cannot be deleted');
END;

CREATE INDEX IF NOT EXISTS idx_events_stateful_sim
    ON events(world_id, actor_kind, simulation_mode, seq)
    WHERE actor_kind = 'simulation' AND simulation_mode = 'stateful_tick';

CREATE TABLE IF NOT EXISTS undo_state (
    world_id           TEXT PRIMARY KEY REFERENCES worlds(world_id),
    undo_stack_json    TEXT NOT NULL DEFAULT '[]',
    redo_stack_json    TEXT NOT NULL DEFAULT '[]',
    last_event_seq     INTEGER NOT NULL DEFAULT 0,
    event_chain_sha256 TEXT NOT NULL DEFAULT 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855'
) STRICT;

CREATE TABLE IF NOT EXISTS snapshots (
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
"""


def initialize_database(db: Database) -> None:
    """Idempotently initialize World Studio schema, column upgrades, and WAL pragmas."""
    with db._raw_write_connection() as conn:
        conn.executescript(SCHEMA_DDL)
        snap_cols = {
            str(r["name"]) for r in conn.execute("PRAGMA table_info(snapshots)").fetchall()
        }
        if "is_auto" not in snap_cols:
            conn.execute(
                "ALTER TABLE snapshots ADD COLUMN is_auto INTEGER NOT NULL DEFAULT 0 CHECK (is_auto IN (0, 1))"
            )
        if "season_key" not in snap_cols:
            conn.execute("ALTER TABLE snapshots ADD COLUMN season_key TEXT")
        conn.commit()
