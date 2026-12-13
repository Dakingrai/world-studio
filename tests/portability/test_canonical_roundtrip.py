"""Portability & Canonical Content-Hash Equivalence Tests (Milestone 1a Gate)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from tests.fixtures.synthetic_worlds import (
    SYNTHETIC_CALENDAR_SINGLETON_YAML,
    SYNTHETIC_CLIMATE_SINGLETON_YAML,
    SYNTHETIC_MINERAL_ARCHETYPE_YAML,
    SYNTHETIC_SHRUB_ARCHETYPE_V2_YAML,
    SYNTHETIC_SHRUB_ARCHETYPE_YAML,
    SYNTHETIC_WATERCOURSE_ARCHETYPE_YAML,
)

from world_studio.core.commands.bus import CommandBus
from world_studio.core.commands.models import (
    ActivateChunksCommand,
    CreateDefinitionCommand,
    CreateInstanceCommand,
    CreateRasterLayerCommand,
    CreateRelationshipCommand,
    CreateSnapshotCommand,
    CreateWorldCommand,
    MigrateInstanceDefinitionCommand,
    PinInstancePropertyCommand,
    RasterChunkInput,
    RasterPatchCommand,
    RecordSimulationEventCommand,
    RedoCommand,
    RegisterArchetypeCommand,
    SetDefinitionArchivalCommand,
    StepClockCommand,
    UndoCommand,
    UpdateDefinitionCommand,
    UpdateRuleConfigCommand,
    UpsertNoteCommand,
    UpsertSingletonInstanceCommand,
)
from world_studio.core.errors import CanonicalHashMismatchError
from world_studio.core.types import GeometryType, PlanarGeometry
from world_studio.persistence.canonical_hash import compute_canonical_world_hash
from world_studio.persistence.db import Database
from world_studio.persistence.export_import import export_world, import_world
from world_studio.persistence.queries import ReadRepository
from world_studio.persistence.schema import initialize_database
from world_studio.schemas_entities.models import NoteAttachment, RuleExecutionSnapshot
from world_studio.spatial.raster import RasterTile, encode_wsr1


def _collect_all_files(root: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(root).as_posix()): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def _build_rich_synthetic_world(db: Database, yaml_scratch: Path) -> str:
    bus = CommandBus(db)
    world_id = bus.execute(
        CreateWorldCommand(
            world_id="test_world_alpha",
            name="Synthetic Test World Alpha",
            description="Synthetic disposable world exercising every M1a data & spatial primitive.",
            chunk_size_m=256.0,
            prng_seed=20261213,
            seconds_per_tick=1800.0,
        )
    ).world_id

    # Register archetypes from disk (then delete file!) and inline YAML across all 4 kinds + v2 upgrade
    ext_yaml = yaml_scratch / "temp_shrub.yaml"
    ext_yaml.write_text(SYNTHETIC_SHRUB_ARCHETYPE_YAML, encoding="utf-8")
    bus.execute(RegisterArchetypeCommand(world_id=world_id, yaml_path=str(ext_yaml)))
    ext_yaml.unlink()

    for doc in (
        SYNTHETIC_SHRUB_ARCHETYPE_V2_YAML,
        SYNTHETIC_CALENDAR_SINGLETON_YAML,
        SYNTHETIC_CLIMATE_SINGLETON_YAML,
        SYNTHETIC_WATERCOURSE_ARCHETYPE_YAML,
        SYNTHETIC_MINERAL_ARCHETYPE_YAML,
    ):
        bus.execute(RegisterArchetypeCommand(world_id=world_id, yaml_content=doc))

    # Author singleton fundamentals (including -0.0 normalization check & derived seasons)
    bus.execute(
        UpsertSingletonInstanceCommand(
            world_id=world_id,
            archetype_id="synthetic_astronomy_calendar",
            properties={
                "day_length_seconds": 72000.0,
                "days_per_year": 320.0,
                "axial_tilt_deg": 22.5,
                "reference_latitude_deg": -0.0,
            },
        )
    )
    bus.execute(
        UpsertSingletonInstanceCommand(
            world_id=world_id,
            archetype_id="synthetic_regional_climate",
            properties={
                "mean_annual_temp_k": {"value": 14.0, "unit": "C"},
                "mean_annual_rainfall_m": {"value": 920.0, "unit": "mm"},
            },
        )
    )

    # Create v1 and v2 definitions + archive an older mineral definition
    bus.execute(
        CreateDefinitionCommand(
            world_id=world_id,
            definition_id="def_mineral_1",
            archetype_id="synthetic_mineral",
            name="Synthetic Basalt",
            properties={"hardness_score": 6.5},
        )
    )
    bus.execute(
        SetDefinitionArchivalCommand(
            world_id=world_id,
            definition_id="def_mineral_1",
            definition_version=1,
            is_archived=True,
        )
    )

    bus.execute(
        CreateDefinitionCommand(
            world_id=world_id,
            definition_id="def_shrub_1",
            archetype_id="synthetic_shrub",
            archetype_version=1,
            name="Synthetic Highland Shrub",
            properties={"optimal_moisture": {"min": 0.25, "max": 0.65}, "min_growing_days": 95.0},
        )
    )
    bus.execute(
        CreateInstanceCommand(
            world_id=world_id,
            instance_id="shrub_01",
            definition_id="def_shrub_1",
            name="Shrub 01",
            properties={"age_days": 120.0},
            geometry=PlanarGeometry.point(-48.5, 19.25),
        )
    )
    bus.execute(
        CreateInstanceCommand(
            world_id=world_id,
            instance_id="shrub_02",
            definition_id="def_shrub_1",
            name="Shrub 02 (Pinned to v1)",
            geometry=PlanarGeometry.point(75.0, -112.0),
        )
    )
    bus.execute(
        UpdateDefinitionCommand(
            world_id=world_id,
            definition_id="def_shrub_1",
            properties={"min_growing_days": 105.0, "canopy_radius_m": 1.2},
        )
    )
    bus.execute(
        MigrateInstanceDefinitionCommand(
            world_id=world_id,
            instance_id="shrub_01",
            target_definition_version=2,
        )
    )
    bus.execute(
        PinInstancePropertyCommand(
            world_id=world_id,
            instance_id="shrub_01",
            field_name="health_score",
            pinned_value=0.91,
        )
    )

    # Direct instance_only spatial feature with negative-coordinate LineString
    bus.execute(
        CreateInstanceCommand(
            world_id=world_id,
            instance_id="brook_01",
            archetype_id="synthetic_watercourse",
            name="Synthetic North-West Brook",
            properties={"channel_width_m": 2.8, "is_perennial": True},
            geometry=PlanarGeometry(
                geometry_type=GeometryType.LINESTRING,
                coordinates=[[-250.0, -80.0], [-10.0, 5.0], [140.0, 60.0]],
                min_x=-250.0,
                min_y=-80.0,
                max_x=140.0,
                max_y=60.0,
            ),
        )
    )

    # Relationships, notes, rule config, clock step
    bus.execute(
        CreateRelationshipCommand(
            world_id=world_id,
            relationship_id="rel_01",
            rel_type="grows_near",
            source_kind="instance",
            source_id="shrub_01",
            target_kind="instance",
            target_id="brook_01",
        )
    )
    bus.execute(
        UpsertNoteCommand(
            world_id=world_id,
            note_id="note_01",
            title="Synthetic Open Question",
            body_md="Verify moisture gradient across chunk (-1, 0) -> (0, 0).",
            tags=["open-question", "synthetic"],
            attachments=[NoteAttachment(target_kind="world", target_id=world_id)],
        )
    )
    bus.execute(
        UpdateRuleConfigCommand(
            world_id=world_id,
            rule_id="env.soil_moisture",
            rule_version="1.0.0",
            enabled=True,
            parameters={"seepage_decay_m": 500.0},
        )
    )

    # Authoritative raster chunks (authored + pin_override) across negative and positive chunks
    bus.execute(ActivateChunksCommand(world_id=world_id, chunks=[(-1, 0), (0, 0)]))
    bus.execute(
        CreateRasterLayerCommand(
            world_id=world_id,
            layer_id="elevation",
            name="Elevation",
            kind="authored",
            cell_size_m=16.0,
            si_unit="m",
        )
    )
    bus.execute(
        CreateRasterLayerCommand(
            world_id=world_id,
            layer_id="soil_moisture",
            name="Soil Moisture",
            kind="derived",
            cell_size_m=16.0,
            si_unit="1",
            producing_rule_id="env.soil_moisture",
            producing_rule_version="1.0.0",
        )
    )

    # Stroke 1 on chunk (-1, 0) with explicit unknown mask cells + sea-level 0.0m cells
    vals_1 = np.zeros((16, 16), dtype=np.float32)
    valid_1 = np.zeros((16, 16), dtype=np.bool_)
    vals_1[0:8, 0:8] = np.float32(0.0)  # Valid 0.0m sea level != unknown!
    vals_1[4, 4] = np.float32(-0.0)  # Must normalize -0.0f -> +0.0f
    vals_1[8:12, 8:12] = np.float32(142.5)
    valid_1[0:12, 0:12] = True
    raw_wsr_1 = encode_wsr1(RasterTile(values=vals_1, valid=valid_1))

    bus.execute(
        RasterPatchCommand(
            world_id=world_id,
            layer_id="elevation",
            plane="authored",
            brush_meta={"tool": "paint", "radius_m": 32.0},
            chunks=[RasterChunkInput(cx=-1, cy=0, wsr1_bytes=raw_wsr_1)],
        )
    )

    # Stroke 2 overwrites chunk (-1, 0) -> leaves Stroke 1's blob in historical_raster_blobs!
    vals_2 = vals_1.copy()
    vals_2[2, 2] = np.float32(18.75)
    raw_wsr_2 = encode_wsr1(RasterTile(values=vals_2, valid=valid_1))
    bus.execute(
        RasterPatchCommand(
            world_id=world_id,
            layer_id="elevation",
            plane="authored",
            brush_meta={"tool": "paint", "radius_m": 16.0},
            chunks=[RasterChunkInput(cx=-1, cy=0, wsr1_bytes=raw_wsr_2)],
        )
    )

    # Pin override chunk on derived soil_moisture layer
    pin_vals = np.zeros((16, 16), dtype=np.float32)
    pin_valid = np.zeros((16, 16), dtype=np.bool_)
    pin_vals[5, 5] = np.float32(0.85)
    pin_valid[5, 5] = True
    bus.execute(
        RasterPatchCommand(
            world_id=world_id,
            layer_id="soil_moisture",
            plane="pin_override",
            brush_meta={"tool": "pin_cell"},
            chunks=[
                RasterChunkInput(
                    cx=0,
                    cy=0,
                    wsr1_bytes=encode_wsr1(RasterTile(values=pin_vals, valid=pin_valid)),
                )
            ],
        )
    )

    # Metadata-only recalculation event + Undo/Redo + Snapshot
    bus.execute(
        RecordSimulationEventCommand(
            world_id=world_id,
            simulation_mode="stateless_derived",
            rule_snapshot=RuleExecutionSnapshot(
                rule_id="env.soil_moisture",
                rule_version="1.0.0",
                params_sha256="params_sha_001",
                prng_seed=20261213,
            ),
            touched_chunks=[(-1, 0), (0, 0)],
            output_sha256="derived_moisture_sha_001",
        )
    )
    bus.execute(StepClockCommand(world_id=world_id, ticks=12))
    bus.execute(UndoCommand(world_id=world_id))
    bus.execute(RedoCommand(world_id=world_id))
    bus.execute(StepClockCommand(world_id=world_id, ticks=4))
    bus.execute(UndoCommand(world_id=world_id))  # Leave an entry on redo_stack too!
    bus.execute(
        CreateSnapshotCommand(
            world_id=world_id,
            snapshot_id="snap_milestone_1a",
            label="M1a Portability Gate Checkpoint",
        )
    )
    return world_id


def test_full_world_export_import_roundtrip_hash_equivalence_and_derived_cache_exclusion(
    tmp_path: Path,
) -> None:
    db_a = Database(tmp_path / "db_a.sqlite")
    initialize_database(db_a)
    yaml_scratch = tmp_path / "yaml_scratch"
    yaml_scratch.mkdir()

    world_id = _build_rich_synthetic_world(db_a, yaml_scratch)
    hash_before_cache = compute_canonical_world_hash(db_a, world_id)

    # Populate mutable derived_raster_cache & consistency_warnings in db_a -> MUST NOT change canonical_root_sha256!
    with db_a._raw_write_connection() as conn:
        conn.execute(
            "INSERT INTO derived_raster_cache "
            "(world_id, layer_id, cx, cy, cells_per_side, blob_sha256, data, is_dirty, rule_id, rule_version) "
            "VALUES (?, 'soil_moisture', 0, 0, 16, 'ephemeral_sha', X'DEADBEEF', 0, 'env.soil_moisture', '1.0.0')",
            (world_id,),
        )
        conn.execute(
            "INSERT INTO consistency_warnings "
            "(world_id, warning_id, rule_id, severity, target_kind, target_id, code, message, computed_at_event_seq) "
            "VALUES (?, 'w1', 'eco.check', 'warning', 'instance', 'shrub_01', 'TEST_WARN', 'Cached warning', 1)",
            (world_id,),
        )
        conn.commit()

    hash_with_cache = compute_canonical_world_hash(db_a, world_id)
    assert hash_with_cache == hash_before_cache

    # Garbage-collecting derived_raster_cache also leaves canonical hash unchanged
    bus_a = CommandBus(db_a)
    assert bus_a.garbage_collect_derived_cache(world_id=world_id) == 1
    assert compute_canonical_world_hash(db_a, world_id) == hash_before_cache

    # Export db_a -> export_1
    export_1 = tmp_path / "export_1"
    export_world(db_a, world_id, export_1)
    assert (export_1 / "manifest.json").is_file()
    assert (export_1 / "archetypes" / "synthetic_shrub__v1.json").is_file()
    assert (export_1 / "archetypes" / "synthetic_shrub__v2.json").is_file()
    assert (export_1 / "spatial" / "chunks" / "elevation" / "authored" / "c_-1_0.wsr").is_file()
    assert (
        export_1 / "spatial" / "chunks" / "soil_moisture" / "pin_override" / "c_0_0.wsr"
    ).is_file()
    assert not (export_1 / "spatial" / "chunks" / "soil_moisture" / "derived").exists()

    # Import export_1 into a completely fresh SQLite database db_b
    db_b = Database(tmp_path / "db_b.sqlite")
    imported_world_id = import_world(export_1, db_b)
    assert imported_world_id == world_id

    hash_b = compute_canonical_world_hash(db_b, world_id)
    assert hash_b.section_hashes == hash_before_cache.section_hashes
    assert hash_b.canonical_root_sha256 == hash_before_cache.canonical_root_sha256

    # Verify undo/redo stacks and records work live in db_b after import
    repo_b = ReadRepository(db_b)
    assert repo_b.get_instance(world_id, "shrub_01").definition_version == 2
    assert repo_b.get_instance(world_id, "shrub_02").definition_version == 1
    assert len(repo_b.get_undo_state(world_id).redo_stack) == 1

    # Re-export db_b -> export_2 and assert 100% byte-for-byte file equivalence
    export_2 = tmp_path / "export_2"
    export_world(db_b, world_id, export_2)
    files_1 = _collect_all_files(export_1)
    files_2 = _collect_all_files(export_2)
    assert set(files_1.keys()) == set(files_2.keys())
    for rel_path, content_1 in files_1.items():
        assert files_2[rel_path] == content_1, f"Byte mismatch in re-exported file: {rel_path}"


def test_tampered_export_detected_on_import(tmp_path: Path) -> None:
    db_a = Database(tmp_path / "db_a.sqlite")
    initialize_database(db_a)
    yaml_scratch = tmp_path / "yaml_scratch"
    yaml_scratch.mkdir()
    world_id = _build_rich_synthetic_world(db_a, yaml_scratch)

    export_dir = tmp_path / "export_tampered"
    export_world(db_a, world_id, export_dir)

    # Tamper with a single character in an exported instance JSON file
    inst_file = export_dir / "instances" / "shrub_01.json"
    inst_file.write_text(
        inst_file.read_text(encoding="utf-8").replace("Shrub 01", "Shrub 99"),
        encoding="utf-8",
    )

    db_target = Database(tmp_path / "db_target.sqlite")
    with pytest.raises(CanonicalHashMismatchError):
        import_world(export_dir, db_target)

    # Target database must remain completely empty after failed atomic import!
    initialize_database(db_target)
    assert ReadRepository(db_target).list_worlds() == []


def test_tampered_event_chain_or_wsr_blob_detected_on_import(tmp_path: Path) -> None:
    db_a = Database(tmp_path / "db_a.sqlite")
    initialize_database(db_a)
    yaml_scratch = tmp_path / "yaml_scratch"
    yaml_scratch.mkdir()
    world_id = _build_rich_synthetic_world(db_a, yaml_scratch)

    # 1. Tamper with an event payload line in events/events.jsonl
    exp_events = tmp_path / "export_bad_events"
    export_world(db_a, world_id, exp_events)
    ev_file = exp_events / "events" / "events.jsonl"
    ev_file.write_text(
        ev_file.read_text(encoding="utf-8").replace("Synthetic Test World Alpha", "Tampered World"),
        encoding="utf-8",
    )
    with pytest.raises(CanonicalHashMismatchError):
        import_world(exp_events, Database(tmp_path / "db_t1.sqlite"))

    # 2. Tamper with a single float32 byte inside an exported .wsr binary chunk
    exp_wsr = tmp_path / "export_bad_wsr"
    export_world(db_a, world_id, exp_wsr)
    wsr_file = exp_wsr / "spatial" / "chunks" / "elevation" / "authored" / "c_-1_0.wsr"
    raw = bytearray(wsr_file.read_bytes())
    raw[-1] ^= 0x01
    wsr_file.write_bytes(bytes(raw))
    with pytest.raises(CanonicalHashMismatchError):
        import_world(exp_wsr, Database(tmp_path / "db_t2.sqlite"))
