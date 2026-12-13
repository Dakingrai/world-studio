"""Integration tests for SQLite schema, immutability triggers, mutable cache, and CommandBus."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest

from world_studio.core.commands.bus import CommandBus
from world_studio.core.commands.models import BaseCommand, CreateWorldCommand
from world_studio.core.errors import ForbiddenWriteError, ValidationError
from world_studio.persistence import _writers
from world_studio.persistence.db import Database
from world_studio.persistence.queries import ReadRepository
from world_studio.persistence.schema import initialize_database


def test_database_opens_in_wal_mode_with_foreign_keys(tmp_path: Path) -> None:
    db = Database(tmp_path / "studio.db")
    initialize_database(db)

    with db.read_connection() as conn:
        journal_mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        fk_enabled = conn.execute("PRAGMA foreign_keys").fetchone()[0]
        assert str(journal_mode).lower() == "wal"
        assert fk_enabled == 1


def test_read_connection_rejects_writes(tmp_path: Path) -> None:
    db = Database(tmp_path / "studio.db")
    initialize_database(db)

    with db.read_connection() as conn, pytest.raises(sqlite3.OperationalError):
        conn.execute(
            "INSERT INTO worlds (world_id, name, description, schema_format_version, "
            "chunk_size_m, prng_seed, created_at, updated_at) "
            "VALUES ('w1', 'Test', '', 1, 256.0, 1, '2026-01-01T00:00:00.000000Z', '2026-01-01T00:00:00.000000Z')"
        )


def test_writers_reject_forged_transaction_token(tmp_path: Path) -> None:
    db = Database(tmp_path / "studio.db")
    initialize_database(db)

    with pytest.raises(ForbiddenWriteError):
        _writers.WriteTransaction(conn=None, _sentinel=object())  # type: ignore[arg-type]

    class FakeTx:
        pass

    with pytest.raises(ForbiddenWriteError):
        _writers.insert_world(
            FakeTx(),  # type: ignore[arg-type]
            world_id="w_forged",
            name="Forged",
            description="",
            chunk_size_m=256.0,
            prng_seed=1,
            parent_world_id=None,
            branched_from_event_seq=None,
            branched_from_snapshot_id=None,
            timestamp="2026-01-01T00:00:00.000000Z",
        )


def test_atomic_rollback_on_handler_error(tmp_path: Path) -> None:
    db = Database(tmp_path / "studio.db")
    initialize_database(db)
    bus = CommandBus(db)
    repo = ReadRepository(db)

    class FailingAfterMutationCommand(BaseCommand):
        command_type: str = "TestFailingMutation"
        world_id: str = "w_fail"

    def _failing_handler(ctx: Any, cmd: Any) -> Any:
        _writers.insert_world(
            ctx.tx,
            world_id=cmd.world_id,
            name="Should Rollback",
            description="",
            chunk_size_m=256.0,
            prng_seed=7,
            parent_world_id=None,
            branched_from_event_seq=None,
            branched_from_snapshot_id=None,
            timestamp="2026-01-01T00:00:00.000000Z",
        )
        raise ValidationError("Simulated failure after writing world row")

    bus.register_handler("TestFailingMutation", _failing_handler)

    with pytest.raises(ValidationError, match="Simulated failure"):
        bus.execute(FailingAfterMutationCommand())

    # Neither the world row nor any event row may exist
    assert repo.list_worlds() == []
    assert repo.list_events("w_fail") == []


def test_immutable_tables_reject_update_and_delete_while_derived_cache_is_gc_able(
    tmp_path: Path,
) -> None:
    db = Database(tmp_path / "studio.db")
    initialize_database(db)
    bus = CommandBus(db)

    res = bus.execute(CreateWorldCommand(name="test_world_alpha", prng_seed=42))
    world_id = res.world_id

    # Seed minimal rows via raw maintenance connection strictly to test SQLite triggers
    with db._raw_write_connection() as conn:
        conn.execute(
            "INSERT INTO registered_archetypes "
            "(world_id, archetype_id, archetype_version, kind, display_name, description, "
            "spec_json, spec_sha256, source_filename, registered_event_seq, registered_at) "
            "VALUES (?, 'arch_a', 1, 'entity_pair', 'Arch A', '', '{}', 'sha_a', NULL, 1, '2026-01-01T00:00:00.000000Z')",
            (world_id,),
        )
        conn.execute(
            "INSERT INTO definitions "
            "(world_id, definition_id, definition_version, archetype_id, archetype_version, "
            "name, slug, properties_json, created_event_seq, created_at) "
            "VALUES (?, 'def_a', 1, 'arch_a', 1, 'Def A', 'def-a', '{}', 1, '2026-01-01T00:00:00.000000Z')",
            (world_id,),
        )
        conn.execute(
            "INSERT INTO definition_status "
            "(world_id, definition_id, definition_version, is_archived, is_retracted, updated_event_seq, updated_at) "
            "VALUES (?, 'def_a', 1, 0, 0, 1, '2026-01-01T00:00:00.000000Z')",
            (world_id,),
        )
        conn.execute(
            "INSERT INTO raster_blobs (blob_sha256, encoding, cells_per_side, raw_byte_len, data) "
            "VALUES ('blob_sha_1', 'wsr1_zlib', 16, 1072, X'00')"
        )
        conn.execute(
            "INSERT INTO active_chunks (world_id, cx, cy, is_active, activated_event_seq) "
            "VALUES (?, 0, 0, 1, 1)",
            (world_id,),
        )
        conn.execute(
            "INSERT INTO raster_layers "
            "(world_id, layer_id, name, kind, cell_size_m, si_unit, created_event_seq) "
            "VALUES (?, 'moisture', 'Moisture', 'derived', 16.0, '1', 1)",
            (world_id,),
        )
        conn.execute(
            "INSERT INTO derived_raster_cache "
            "(world_id, layer_id, cx, cy, cells_per_side, blob_sha256, data, is_dirty) "
            "VALUES (?, 'moisture', 0, 0, 16, 'derived_sha', X'0102', 0)",
            (world_id,),
        )
        conn.commit()

        # 1. events table is immutable
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute(
                "UPDATE events SET command_type = 'Tampered' WHERE world_id = ?", (world_id,)
            )
        with pytest.raises(sqlite3.IntegrityError, match="cannot be deleted"):
            conn.execute("DELETE FROM events WHERE world_id = ?", (world_id,))

        # 2. registered_archetypes table is immutable
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            conn.execute(
                "UPDATE registered_archetypes SET display_name = 'Tampered' WHERE world_id = ?",
                (world_id,),
            )
        with pytest.raises(sqlite3.IntegrityError, match="cannot be deleted"):
            conn.execute("DELETE FROM registered_archetypes WHERE world_id = ?", (world_id,))

        # 3. definitions table is immutable
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            conn.execute("UPDATE definitions SET name = 'Tampered' WHERE world_id = ?", (world_id,))
        with pytest.raises(sqlite3.IntegrityError, match="cannot be deleted"):
            conn.execute("DELETE FROM definitions WHERE world_id = ?", (world_id,))

        # 4. raster_blobs table is immutable
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            conn.execute(
                "UPDATE raster_blobs SET raw_byte_len = 999 WHERE blob_sha256 = 'blob_sha_1'"
            )
        with pytest.raises(sqlite3.IntegrityError, match="cannot be deleted"):
            conn.execute("DELETE FROM raster_blobs WHERE blob_sha256 = 'blob_sha_1'")

        # 5. definition_status IS mutable (archival lives outside immutable definitions)
        conn.execute(
            "UPDATE definition_status SET is_archived = 1 WHERE world_id = ? AND definition_id = 'def_a'",
            (world_id,),
        )
        row = conn.execute(
            "SELECT is_archived FROM definition_status WHERE world_id = ? AND definition_id = 'def_a'",
            (world_id,),
        ).fetchone()
        assert row[0] == 1

        # 6. derived_raster_cache IS mutable and garbage-collectible
        conn.execute("UPDATE derived_raster_cache SET is_dirty = 1 WHERE world_id = ?", (world_id,))
        conn.execute("DELETE FROM derived_raster_cache WHERE world_id = ?", (world_id,))
        conn.commit()
        count = conn.execute(
            "SELECT COUNT(*) FROM derived_raster_cache WHERE world_id = ?", (world_id,)
        ).fetchone()[0]
        assert count == 0
