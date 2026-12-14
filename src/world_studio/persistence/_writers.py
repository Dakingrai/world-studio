"""Restricted SQLite mutation primitives gated by WriteTransaction.

Imported EXCLUSIVELY by world_studio.core.commands (enforced by AST architecture tests).
"""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from world_studio.core.errors import ForbiddenWriteError
from world_studio.core.types import (
    PlanarGeometry,
    ProvenanceValue,
    canonical_json_bytes,
    canonical_json_dumps,
)
from world_studio.persistence.db import Database

_WRITER_SENTINEL = object()


class WriteTransaction:
    """Capability token representing an active atomic BEGIN IMMEDIATE transaction."""

    def __init__(self, conn: sqlite3.Connection, *, _sentinel: object) -> None:
        if _sentinel is not _WRITER_SENTINEL:
            raise ForbiddenWriteError(
                "WriteTransaction can only be opened inside CommandBus transactional execution"
            )
        self._conn = conn
        self._sentinel = _sentinel
        self._active = True
        self._events_appended = 0

    @property
    def conn(self) -> sqlite3.Connection:
        self.assert_active()
        return self._conn

    @property
    def events_appended(self) -> int:
        return self._events_appended

    def assert_active(self) -> None:
        if (
            not isinstance(self, WriteTransaction)
            or getattr(self, "_sentinel", None) is not _WRITER_SENTINEL
        ):
            raise ForbiddenWriteError("Invalid or forged WriteTransaction token")
        if not self._active:
            raise ForbiddenWriteError("WriteTransaction is already closed")


def _check_tx(tx: WriteTransaction) -> sqlite3.Connection:
    if not isinstance(tx, WriteTransaction):
        raise ForbiddenWriteError("Mutation requires a genuine CommandBus WriteTransaction")
    tx.assert_active()
    return tx._conn


@contextmanager
def open_command_transaction(
    db: Database, *, require_event: bool = True
) -> Iterator[WriteTransaction]:
    """Open an atomic BEGIN IMMEDIATE transaction; commits only if an event row was appended."""
    with db._raw_write_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        tx = WriteTransaction(conn, _sentinel=_WRITER_SENTINEL)
        try:
            yield tx
            if require_event and tx.events_appended < 1:
                raise ForbiddenWriteError(
                    "Transaction modified working state without appending an immutable event row"
                )
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        finally:
            tx._active = False


# ============================================================================
# WORLD & CLOCK
# ============================================================================
def insert_world(
    tx: WriteTransaction,
    *,
    world_id: str,
    name: str,
    description: str,
    chunk_size_m: float,
    prng_seed: int,
    parent_world_id: str | None,
    branched_from_event_seq: int | None,
    branched_from_snapshot_id: str | None,
    timestamp: str,
    schema_format_version: int = 1,
) -> None:
    conn = _check_tx(tx)
    conn.execute(
        """
        INSERT INTO worlds (
            world_id, name, description, schema_format_version, chunk_size_m, prng_seed,
            parent_world_id, branched_from_event_seq, branched_from_snapshot_id,
            created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            world_id,
            name,
            description,
            schema_format_version,
            chunk_size_m,
            prng_seed,
            parent_world_id,
            branched_from_event_seq,
            branched_from_snapshot_id,
            timestamp,
            timestamp,
        ),
    )


def touch_world_updated_at(tx: WriteTransaction, *, world_id: str, timestamp: str) -> None:
    conn = _check_tx(tx)
    conn.execute("UPDATE worlds SET updated_at = ? WHERE world_id = ?", (timestamp, world_id))


def upsert_world_clock(
    tx: WriteTransaction,
    *,
    world_id: str,
    current_tick: int,
    seconds_per_tick: float,
    is_paused: bool,
    prng_seed: int,
    prng_step_counter: int,
    scheduled_events: list[Any],
    updated_event_seq: int,
    auto_snapshot_interval_ticks: int | None = None,
    auto_snapshot_keep_recent: int = 10,
    auto_snapshot_keep_one_per_season: bool = True,
) -> None:
    conn = _check_tx(tx)
    prng_payload: dict[str, Any] = {
        "prng_seed": prng_seed,
        "prng_step_counter": prng_step_counter,
        "auto_snapshot_interval_ticks": auto_snapshot_interval_ticks,
        "auto_snapshot_keep_recent": auto_snapshot_keep_recent,
        "auto_snapshot_keep_one_per_season": auto_snapshot_keep_one_per_season,
    }
    prng_json = canonical_json_dumps(prng_payload)
    norm_sched = [
        ev.model_dump(mode="json") if hasattr(ev, "model_dump") else ev for ev in scheduled_events
    ]
    sched_json = canonical_json_dumps(norm_sched)
    conn.execute(
        """
        INSERT INTO world_clock (
            world_id, current_tick, seconds_per_tick, is_paused,
            prng_state_json, scheduled_events_json, updated_event_seq
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(world_id) DO UPDATE SET
            current_tick = excluded.current_tick,
            seconds_per_tick = excluded.seconds_per_tick,
            is_paused = excluded.is_paused,
            prng_state_json = excluded.prng_state_json,
            scheduled_events_json = excluded.scheduled_events_json,
            updated_event_seq = excluded.updated_event_seq
        """,
        (
            world_id,
            current_tick,
            seconds_per_tick,
            int(is_paused),
            prng_json,
            sched_json,
            updated_event_seq,
        ),
    )


# ============================================================================
# ARCHETYPES & DEFINITIONS
# ============================================================================
def insert_registered_archetype(
    tx: WriteTransaction,
    *,
    world_id: str,
    archetype_id: str,
    archetype_version: int,
    kind: str,
    display_name: str,
    description: str,
    spec_dict: dict[str, Any],
    spec_sha256: str,
    source_filename: str | None,
    registered_event_seq: int,
    registered_at: str,
) -> None:
    conn = _check_tx(tx)
    conn.execute(
        """
        INSERT INTO registered_archetypes (
            world_id, archetype_id, archetype_version, kind, display_name, description,
            spec_json, spec_sha256, source_filename, registered_event_seq, registered_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            world_id,
            archetype_id,
            archetype_version,
            kind,
            display_name,
            description,
            canonical_json_dumps(spec_dict),
            spec_sha256,
            source_filename,
            registered_event_seq,
            registered_at,
        ),
    )


def insert_definition(
    tx: WriteTransaction,
    *,
    world_id: str,
    definition_id: str,
    definition_version: int,
    archetype_id: str,
    archetype_version: int,
    name: str,
    slug: str,
    properties: dict[str, ProvenanceValue],
    created_event_seq: int,
    created_at: str,
) -> None:
    conn = _check_tx(tx)
    props_raw = {k: v.model_dump(mode="json") for k, v in sorted(properties.items())}
    conn.execute(
        """
        INSERT INTO definitions (
            world_id, definition_id, definition_version, archetype_id, archetype_version,
            name, slug, properties_json, created_event_seq, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            world_id,
            definition_id,
            definition_version,
            archetype_id,
            archetype_version,
            name,
            slug,
            canonical_json_dumps(props_raw),
            created_event_seq,
            created_at,
        ),
    )


def upsert_definition_status(
    tx: WriteTransaction,
    *,
    world_id: str,
    definition_id: str,
    definition_version: int,
    is_archived: bool,
    is_retracted: bool,
    updated_event_seq: int,
    updated_at: str,
) -> None:
    conn = _check_tx(tx)
    conn.execute(
        """
        INSERT INTO definition_status (
            world_id, definition_id, definition_version, is_archived, is_retracted,
            updated_event_seq, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(world_id, definition_id, definition_version) DO UPDATE SET
            is_archived = excluded.is_archived,
            is_retracted = excluded.is_retracted,
            updated_event_seq = excluded.updated_event_seq,
            updated_at = excluded.updated_at
        """,
        (
            world_id,
            definition_id,
            definition_version,
            int(is_archived),
            int(is_retracted),
            updated_event_seq,
            updated_at,
        ),
    )


# ============================================================================
# INSTANCES, PLANAR GEOMETRIES, RELATIONSHIPS & NOTES
# ============================================================================
def upsert_instance(
    tx: WriteTransaction,
    *,
    world_id: str,
    instance_id: str,
    archetype_id: str,
    archetype_version: int,
    definition_id: str | None,
    definition_version: int | None,
    is_singleton: bool,
    name: str,
    properties: dict[str, ProvenanceValue],
    is_deleted: bool,
    created_event_seq: int,
    updated_event_seq: int,
) -> None:
    conn = _check_tx(tx)
    props_raw = {k: v.model_dump(mode="json") for k, v in sorted(properties.items())}
    conn.execute(
        """
        INSERT INTO instances (
            world_id, instance_id, archetype_id, archetype_version,
            definition_id, definition_version, is_singleton, name,
            properties_json, is_deleted, created_event_seq, updated_event_seq
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(world_id, instance_id) DO UPDATE SET
            archetype_id = excluded.archetype_id,
            archetype_version = excluded.archetype_version,
            definition_id = excluded.definition_id,
            definition_version = excluded.definition_version,
            is_singleton = excluded.is_singleton,
            name = excluded.name,
            properties_json = excluded.properties_json,
            is_deleted = excluded.is_deleted,
            updated_event_seq = excluded.updated_event_seq
        """,
        (
            world_id,
            instance_id,
            archetype_id,
            archetype_version,
            definition_id,
            definition_version,
            int(is_singleton),
            name,
            canonical_json_dumps(props_raw),
            int(is_deleted),
            created_event_seq,
            updated_event_seq,
        ),
    )


def set_instance_geometry(
    tx: WriteTransaction,
    *,
    world_id: str,
    instance_id: str,
    geometry: PlanarGeometry | None,
    updated_event_seq: int,
) -> None:
    conn = _check_tx(tx)
    if geometry is None:
        conn.execute(
            "DELETE FROM instance_geometries WHERE world_id = ? AND instance_id = ?",
            (world_id, instance_id),
        )
        return
    conn.execute(
        """
        INSERT INTO instance_geometries (
            world_id, instance_id, geometry_type, geometry_json,
            min_x, min_y, max_x, max_y, updated_event_seq
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(world_id, instance_id) DO UPDATE SET
            geometry_type = excluded.geometry_type,
            geometry_json = excluded.geometry_json,
            min_x = excluded.min_x,
            min_y = excluded.min_y,
            max_x = excluded.max_x,
            max_y = excluded.max_y,
            updated_event_seq = excluded.updated_event_seq
        """,
        (
            world_id,
            instance_id,
            geometry.geometry_type.value,
            canonical_json_dumps(geometry.coordinates),
            geometry.min_x,
            geometry.min_y,
            geometry.max_x,
            geometry.max_y,
            updated_event_seq,
        ),
    )


def upsert_relationship(
    tx: WriteTransaction,
    *,
    world_id: str,
    relationship_id: str,
    rel_type: str,
    source_kind: str,
    source_id: str,
    target_kind: str,
    target_id: str,
    properties: dict[str, Any],
    is_deleted: bool,
    created_event_seq: int,
    updated_event_seq: int,
) -> None:
    conn = _check_tx(tx)
    conn.execute(
        """
        INSERT INTO relationships (
            world_id, relationship_id, rel_type, source_kind, source_id,
            target_kind, target_id, properties_json, is_deleted,
            created_event_seq, updated_event_seq
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(world_id, relationship_id) DO UPDATE SET
            rel_type = excluded.rel_type,
            source_kind = excluded.source_kind,
            source_id = excluded.source_id,
            target_kind = excluded.target_kind,
            target_id = excluded.target_id,
            properties_json = excluded.properties_json,
            is_deleted = excluded.is_deleted,
            updated_event_seq = excluded.updated_event_seq
        """,
        (
            world_id,
            relationship_id,
            rel_type,
            source_kind,
            source_id,
            target_kind,
            target_id,
            canonical_json_dumps(properties),
            int(is_deleted),
            created_event_seq,
            updated_event_seq,
        ),
    )


def upsert_note(
    tx: WriteTransaction,
    *,
    world_id: str,
    note_id: str,
    title: str,
    body_md: str,
    tags: list[str],
    attachments: list[dict[str, str]],
    is_deleted: bool,
    created_event_seq: int,
    updated_event_seq: int,
) -> None:
    conn = _check_tx(tx)
    conn.execute(
        """
        INSERT INTO notes (
            world_id, note_id, title, body_md, tags_json, attachments_json,
            is_deleted, created_event_seq, updated_event_seq
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(world_id, note_id) DO UPDATE SET
            title = excluded.title,
            body_md = excluded.body_md,
            tags_json = excluded.tags_json,
            attachments_json = excluded.attachments_json,
            is_deleted = excluded.is_deleted,
            updated_event_seq = excluded.updated_event_seq
        """,
        (
            world_id,
            note_id,
            title,
            body_md,
            canonical_json_dumps(tags),
            canonical_json_dumps(attachments),
            int(is_deleted),
            created_event_seq,
            updated_event_seq,
        ),
    )


# ============================================================================
# SPATIAL RASTERS, RULE CONFIGS & DERIVED CACHE
# ============================================================================
def upsert_active_chunk(
    tx: WriteTransaction,
    *,
    world_id: str,
    cx: int,
    cy: int,
    is_active: bool,
    activated_event_seq: int,
) -> None:
    conn = _check_tx(tx)
    conn.execute(
        """
        INSERT INTO active_chunks (world_id, cx, cy, is_active, activated_event_seq)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(world_id, cx, cy) DO UPDATE SET
            is_active = excluded.is_active,
            activated_event_seq = excluded.activated_event_seq
        """,
        (world_id, cx, cy, int(is_active), activated_event_seq),
    )


def upsert_raster_layer(
    tx: WriteTransaction,
    *,
    world_id: str,
    layer_id: str,
    name: str,
    kind: str,
    cell_size_m: float,
    si_unit: str,
    value_min: float | None,
    value_max: float | None,
    producing_rule_id: str | None,
    producing_rule_version: str | None,
    target_definition_id: str | None,
    target_definition_version: int | None,
    created_event_seq: int,
) -> None:
    conn = _check_tx(tx)
    conn.execute(
        """
        INSERT INTO raster_layers (
            world_id, layer_id, name, kind, cell_size_m, si_unit,
            value_min, value_max, producing_rule_id, producing_rule_version,
            target_definition_id, target_definition_version, created_event_seq
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(world_id, layer_id) DO UPDATE SET
            name = excluded.name,
            value_min = excluded.value_min,
            value_max = excluded.value_max,
            producing_rule_id = excluded.producing_rule_id,
            producing_rule_version = excluded.producing_rule_version
        """,
        (
            world_id,
            layer_id,
            name,
            kind,
            cell_size_m,
            si_unit,
            value_min,
            value_max,
            producing_rule_id,
            producing_rule_version,
            target_definition_id,
            target_definition_version,
            created_event_seq,
        ),
    )


def insert_immutable_raster_blob_if_absent(
    tx: WriteTransaction,
    *,
    blob_sha256: str,
    cells_per_side: int,
    raw_byte_len: int,
    compressed_data: bytes,
    encoding: str = "wsr1_zlib",
    world_id: str | None = None,
) -> None:
    conn = _check_tx(tx)
    conn.execute(
        """
        INSERT OR IGNORE INTO raster_blobs (blob_sha256, encoding, cells_per_side, raw_byte_len, data)
        VALUES (?, ?, ?, ?, ?)
        """,
        (blob_sha256, encoding, cells_per_side, raw_byte_len, compressed_data),
    )
    if world_id is not None:
        conn.execute(
            "INSERT OR IGNORE INTO world_raster_blobs (world_id, blob_sha256) VALUES (?, ?)",
            (world_id, blob_sha256),
        )


def register_world_raster_blob(tx: WriteTransaction, *, world_id: str, blob_sha256: str) -> None:
    conn = _check_tx(tx)
    conn.execute(
        "INSERT OR IGNORE INTO world_raster_blobs (world_id, blob_sha256) VALUES (?, ?)",
        (world_id, blob_sha256),
    )


def set_raster_chunk_ref(
    tx: WriteTransaction,
    *,
    world_id: str,
    layer_id: str,
    plane: str,
    cx: int,
    cy: int,
    blob_sha256: str | None,
    updated_event_seq: int,
) -> None:
    conn = _check_tx(tx)
    if blob_sha256 is None:
        conn.execute(
            """
            DELETE FROM raster_chunk_refs
            WHERE world_id = ? AND layer_id = ? AND plane = ? AND cx = ? AND cy = ?
            """,
            (world_id, layer_id, plane, cx, cy),
        )
        return
    conn.execute(
        """
        INSERT INTO raster_chunk_refs (world_id, layer_id, plane, cx, cy, blob_sha256, updated_event_seq)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(world_id, layer_id, plane, cx, cy) DO UPDATE SET
            blob_sha256 = excluded.blob_sha256,
            updated_event_seq = excluded.updated_event_seq
        """,
        (world_id, layer_id, plane, cx, cy, blob_sha256, updated_event_seq),
    )


def upsert_derived_raster_cache(
    tx: WriteTransaction,
    *,
    world_id: str,
    layer_id: str,
    cx: int,
    cy: int,
    cells_per_side: int,
    blob_sha256: str | None,
    data: bytes | None,
    is_dirty: bool,
    rule_id: str | None,
    rule_version: str | None,
    params_hash: str | None,
    computed_at_event_seq: int | None,
) -> None:
    conn = _check_tx(tx)
    conn.execute(
        """
        INSERT INTO derived_raster_cache (
            world_id, layer_id, cx, cy, cells_per_side, blob_sha256, data,
            is_dirty, rule_id, rule_version, params_hash, computed_at_event_seq
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(world_id, layer_id, cx, cy) DO UPDATE SET
            cells_per_side = excluded.cells_per_side,
            blob_sha256 = excluded.blob_sha256,
            data = excluded.data,
            is_dirty = excluded.is_dirty,
            rule_id = excluded.rule_id,
            rule_version = excluded.rule_version,
            params_hash = excluded.params_hash,
            computed_at_event_seq = excluded.computed_at_event_seq
        """,
        (
            world_id,
            layer_id,
            cx,
            cy,
            cells_per_side,
            blob_sha256,
            data,
            int(is_dirty),
            rule_id,
            rule_version,
            params_hash,
            computed_at_event_seq,
        ),
    )


def garbage_collect_derived_cache(db: Database, *, world_id: str | None = None) -> int:
    """Garbage-collect mutable derived_raster_cache entries without touching authoritative state."""
    with db._raw_write_connection() as conn:
        if world_id is None:
            cur = conn.execute("DELETE FROM derived_raster_cache")
        else:
            cur = conn.execute("DELETE FROM derived_raster_cache WHERE world_id = ?", (world_id,))
        conn.commit()
        return cur.rowcount


def mark_derived_chunks_dirty(
    tx: WriteTransaction,
    *,
    world_id: str,
    layer_id: str,
    chunks: list[tuple[int, int]] | None = None,
) -> None:
    conn = _check_tx(tx)
    if chunks is None:
        conn.execute(
            "UPDATE derived_raster_cache SET is_dirty = 1 WHERE world_id = ? AND layer_id = ?",
            (world_id, layer_id),
        )
        return
    for cx, cy in chunks:
        conn.execute(
            """
            UPDATE derived_raster_cache
            SET is_dirty = 1
            WHERE world_id = ? AND layer_id = ? AND cx = ? AND cy = ?
            """,
            (world_id, layer_id, int(cx), int(cy)),
        )


def prune_unpinned_derived_layer(
    tx: WriteTransaction,
    *,
    world_id: str,
    layer_id: str,
) -> None:
    """Remove a derived raster_layers descriptor and its cache if it has zero pin_override refs."""
    conn = _check_tx(tx)
    pin_row = conn.execute(
        "SELECT 1 FROM raster_chunk_refs WHERE world_id = ? AND layer_id = ? LIMIT 1",
        (world_id, layer_id),
    ).fetchone()
    conn.execute(
        "DELETE FROM derived_raster_cache WHERE world_id = ? AND layer_id = ?",
        (world_id, layer_id),
    )
    if pin_row is None:
        conn.execute(
            "DELETE FROM raster_layers WHERE world_id = ? AND layer_id = ? AND kind = 'derived'",
            (world_id, layer_id),
        )


def delete_consistency_warnings_for_rule(
    tx: WriteTransaction,
    *,
    world_id: str,
    rule_id: str,
) -> None:
    conn = _check_tx(tx)
    conn.execute(
        "DELETE FROM consistency_warnings WHERE world_id = ? AND rule_id = ?",
        (world_id, rule_id),
    )


def upsert_consistency_warning(
    tx: WriteTransaction,
    *,
    world_id: str,
    warning_id: str,
    rule_id: str,
    severity: str,
    target_kind: str,
    target_id: str,
    x_m: float | None,
    y_m: float | None,
    code: str,
    message: str,
    details: dict[str, Any],
    computed_at_event_seq: int,
) -> None:
    conn = _check_tx(tx)
    conn.execute(
        """
        INSERT INTO consistency_warnings (
            world_id, warning_id, rule_id, severity, target_kind, target_id,
            x_m, y_m, code, message, details_json, computed_at_event_seq
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(world_id, warning_id) DO UPDATE SET
            rule_id = excluded.rule_id,
            severity = excluded.severity,
            target_kind = excluded.target_kind,
            target_id = excluded.target_id,
            x_m = excluded.x_m,
            y_m = excluded.y_m,
            code = excluded.code,
            message = excluded.message,
            details_json = excluded.details_json,
            computed_at_event_seq = excluded.computed_at_event_seq
        """,
        (
            world_id,
            warning_id,
            rule_id,
            severity,
            target_kind,
            target_id,
            x_m,
            y_m,
            code,
            message,
            canonical_json_dumps(details),
            computed_at_event_seq,
        ),
    )


def delete_rule_config(tx: WriteTransaction, *, world_id: str, rule_id: str) -> None:
    conn = _check_tx(tx)
    conn.execute(
        "DELETE FROM rule_configs WHERE world_id = ? AND rule_id = ?",
        (world_id, rule_id),
    )


def upsert_rule_config(
    tx: WriteTransaction,
    *,
    world_id: str,
    rule_id: str,
    rule_version: str,
    enabled: bool,
    parameters: dict[str, bool | int | float | str],
    updated_event_seq: int,
) -> None:
    conn = _check_tx(tx)
    conn.execute(
        """
        INSERT INTO rule_configs (world_id, rule_id, rule_version, enabled, parameters_json, updated_event_seq)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(world_id, rule_id) DO UPDATE SET
            rule_version = excluded.rule_version,
            enabled = excluded.enabled,
            parameters_json = excluded.parameters_json,
            updated_event_seq = excluded.updated_event_seq
        """,
        (
            world_id,
            rule_id,
            rule_version,
            int(enabled),
            canonical_json_dumps(parameters),
            updated_event_seq,
        ),
    )


# ============================================================================
# EVENTS, UNDO STATE & SNAPSHOTS
# ============================================================================
def compute_event_sha256(
    *,
    world_id: str,
    seq: int,
    event_id: str,
    command_type: str,
    actor_kind: str,
    simulation_mode: str | None,
    world_tick: int,
    created_at: str,
    undoable: bool,
    reverts_seq: int | None,
    reapplies_seq: int | None,
    affected_targets: list[str],
    forward_payload: dict[str, Any],
    inverse_payload: dict[str, Any] | None,
    rule_snapshot: dict[str, Any] | None,
) -> str:
    envelope = {
        "world_id": world_id,
        "seq": seq,
        "event_id": event_id,
        "command_type": command_type,
        "actor_kind": actor_kind,
        "simulation_mode": simulation_mode,
        "world_tick": world_tick,
        "created_at": created_at,
        "undoable": undoable,
        "reverts_seq": reverts_seq,
        "reapplies_seq": reapplies_seq,
        "affected_targets": affected_targets,
        "forward_payload": forward_payload,
        "inverse_payload": inverse_payload,
        "rule_snapshot": rule_snapshot,
    }
    return hashlib.sha256(canonical_json_bytes(envelope)).hexdigest()


def append_event(
    tx: WriteTransaction,
    *,
    world_id: str,
    seq: int,
    event_id: str,
    command_type: str,
    actor_kind: str,
    simulation_mode: str | None,
    world_tick: int,
    created_at: str,
    undoable: bool,
    reverts_seq: int | None,
    reapplies_seq: int | None,
    affected_targets: list[str],
    forward_payload: dict[str, Any],
    inverse_payload: dict[str, Any] | None,
    rule_snapshot: dict[str, Any] | None,
    event_sha256: str | None = None,
) -> str:
    conn = _check_tx(tx)
    computed_sha = event_sha256 or compute_event_sha256(
        world_id=world_id,
        seq=seq,
        event_id=event_id,
        command_type=command_type,
        actor_kind=actor_kind,
        simulation_mode=simulation_mode,
        world_tick=world_tick,
        created_at=created_at,
        undoable=undoable,
        reverts_seq=reverts_seq,
        reapplies_seq=reapplies_seq,
        affected_targets=affected_targets,
        forward_payload=forward_payload,
        inverse_payload=inverse_payload,
        rule_snapshot=rule_snapshot,
    )
    conn.execute(
        """
        INSERT INTO events (
            world_id, seq, event_id, command_type, actor_kind, simulation_mode,
            world_tick, created_at, undoable, reverts_seq, reapplies_seq,
            affected_targets_json, forward_payload_json, inverse_payload_json,
            rule_snapshot_json, event_sha256
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            world_id,
            seq,
            event_id,
            command_type,
            actor_kind,
            simulation_mode,
            world_tick,
            created_at,
            int(undoable),
            reverts_seq,
            reapplies_seq,
            canonical_json_dumps(affected_targets),
            canonical_json_dumps(forward_payload),
            canonical_json_dumps(inverse_payload) if inverse_payload is not None else None,
            canonical_json_dumps(rule_snapshot) if rule_snapshot is not None else None,
            computed_sha,
        ),
    )
    tx._events_appended += 1
    return computed_sha


def advance_event_chain_sha256(prev_chain_sha256: str, seq: int, event_sha256: str) -> str:
    """Advance the running O(1) event-chain SHA-256 digest."""
    return hashlib.sha256(f"{prev_chain_sha256}:{seq:012d}:{event_sha256}\n".encode()).hexdigest()


def upsert_undo_state(
    tx: WriteTransaction,
    *,
    world_id: str,
    undo_stack: list[int],
    redo_stack: list[int],
    last_event_seq: int,
    event_chain_sha256: str,
) -> None:
    conn = _check_tx(tx)
    conn.execute(
        """
        INSERT INTO undo_state (
            world_id, undo_stack_json, redo_stack_json, last_event_seq, event_chain_sha256
        )
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(world_id) DO UPDATE SET
            undo_stack_json = excluded.undo_stack_json,
            redo_stack_json = excluded.redo_stack_json,
            last_event_seq = excluded.last_event_seq,
            event_chain_sha256 = excluded.event_chain_sha256
        """,
        (
            world_id,
            canonical_json_dumps(undo_stack),
            canonical_json_dumps(redo_stack),
            last_event_seq,
            event_chain_sha256,
        ),
    )


def insert_snapshot(
    tx: WriteTransaction,
    *,
    world_id: str,
    snapshot_id: str,
    label: str,
    description: str,
    event_seq: int,
    world_tick: int,
    canonical_root_sha256: str,
    state_bundle: dict[str, Any],
    created_at: str,
    is_auto: bool = False,
    season_key: str | None = None,
) -> None:
    conn = _check_tx(tx)
    conn.execute(
        """
        INSERT INTO snapshots (
            world_id, snapshot_id, label, description, event_seq, world_tick,
            is_auto, season_key, canonical_root_sha256, state_bundle_json, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            world_id,
            snapshot_id,
            label,
            description,
            event_seq,
            world_tick,
            int(is_auto),
            season_key,
            canonical_root_sha256,
            canonical_json_dumps(state_bundle),
            created_at,
        ),
    )


def delete_snapshots_by_ids(
    tx: WriteTransaction, *, world_id: str, snapshot_ids: list[str]
) -> int:
    """Prune specific auto-snapshot rows under ADR-004 retention policy."""
    if not snapshot_ids:
        return 0
    conn = _check_tx(tx)
    deleted = 0
    for sid in snapshot_ids:
        cur = conn.execute(
            "DELETE FROM snapshots WHERE world_id = ? AND snapshot_id = ? AND is_auto = 1",
            (world_id, sid),
        )
        deleted += cur.rowcount
    return deleted


def wipe_mutable_world_working_state_for_restore(tx: WriteTransaction, *, world_id: str) -> None:
    """Clear mutable working tables prior to re-materializing a snapshot bundle.

    Preserves immutable tables (registered_archetypes, definitions, raster_blobs, events, snapshots).
    """
    conn = _check_tx(tx)
    conn.execute("DELETE FROM derived_raster_cache WHERE world_id = ?", (world_id,))
    conn.execute("DELETE FROM consistency_warnings WHERE world_id = ?", (world_id,))
    conn.execute("DELETE FROM raster_chunk_refs WHERE world_id = ?", (world_id,))
    conn.execute("DELETE FROM raster_layers WHERE world_id = ?", (world_id,))
    conn.execute("DELETE FROM active_chunks WHERE world_id = ?", (world_id,))
    conn.execute("DELETE FROM instance_geometries WHERE world_id = ?", (world_id,))
    conn.execute("DELETE FROM relationships WHERE world_id = ?", (world_id,))
    conn.execute("DELETE FROM notes WHERE world_id = ?", (world_id,))
    conn.execute("DELETE FROM rule_configs WHERE world_id = ?", (world_id,))
    conn.execute("DELETE FROM instances WHERE world_id = ?", (world_id,))
