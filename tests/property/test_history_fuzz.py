"""Randomized state-machine property tests for undo/redo, snapshots, atomicity, branching, and export/import."""

from __future__ import annotations

import os
import random
from pathlib import Path

import numpy as np
import pytest
from tests.fixtures.synthetic_worlds import (
    SYNTHETIC_CALENDAR_SINGLETON_YAML,
    SYNTHETIC_SHRUB_ARCHETYPE_YAML,
    SYNTHETIC_WATERCOURSE_ARCHETYPE_YAML,
)

from world_studio.core.commands.bus import CommandBus
from world_studio.core.commands.models import (
    ActivateChunksCommand,
    BranchWorldFromSnapshotCommand,
    CreateDefinitionCommand,
    CreateInstanceCommand,
    CreateRasterLayerCommand,
    CreateSnapshotCommand,
    CreateWorldCommand,
    DeleteInstanceCommand,
    MigrateInstanceDefinitionCommand,
    PinInstancePropertyCommand,
    RasterChunkInput,
    RasterPatchCommand,
    RedoCommand,
    RegisterArchetypeCommand,
    RestoreSnapshotCommand,
    SetDefinitionArchivalCommand,
    StepClockCommand,
    UndoCommand,
    UnpinInstancePropertyCommand,
    UpdateDefinitionCommand,
    UpdateInstanceCommand,
    UpdateRuleConfigCommand,
    UpsertNoteCommand,
    UpsertSingletonInstanceCommand,
)
from world_studio.core.errors import ConflictError, WorldStudioError
from world_studio.core.types import GeometryType, PlanarGeometry
from world_studio.persistence.canonical_hash import (
    compute_canonical_world_hash,
    compute_current_state_hash,
)
from world_studio.persistence.db import Database
from world_studio.persistence.export_import import export_world, import_world
from world_studio.persistence.queries import ReadRepository
from world_studio.persistence.schema import initialize_database
from world_studio.schemas_entities.models import NoteAttachment
from world_studio.spatial.raster import RasterTile, encode_wsr1


def _run_fuzz_seed(tmp_dir: Path, seed: int, num_steps: int) -> None:
    rng = random.Random(seed)
    np_rng = np.random.default_rng(seed)

    db_path = tmp_dir / f"fuzz_{seed}.sqlite"
    db = Database(db_path)
    initialize_database(db)
    # Speed up ephemeral SQLite fsyncs during multi-hundred-step randomized runs while keeping WAL + FKs
    bus = CommandBus(db)
    repo = ReadRepository(db)

    world_id = bus.execute(
        CreateWorldCommand(
            world_id=f"fuzz_world_{seed}",
            name=f"Synthetic Fuzz World {seed}",
            chunk_size_m=256.0,
            prng_seed=seed,
        )
    ).world_id

    for doc in (
        SYNTHETIC_CALENDAR_SINGLETON_YAML,
        SYNTHETIC_SHRUB_ARCHETYPE_YAML,
        SYNTHETIC_WATERCOURSE_ARCHETYPE_YAML,
    ):
        bus.execute(RegisterArchetypeCommand(world_id=world_id, yaml_content=doc))

    bus.execute(
        CreateRasterLayerCommand(
            world_id=world_id,
            layer_id="elevation",
            name="Elevation",
            kind="authored",
            cell_size_m=32.0,  # 8x8 cells per chunk for fast randomized patching
            si_unit="m",
        )
    )
    bus.execute(ActivateChunksCommand(world_id=world_id, chunks=[(-1, 0), (0, 0), (0, -1)]))

    # Track state fingerprint stack aligned with undo_stack:
    # pre_hashes[event_seq] = state_hash before event_seq, post_hashes[event_seq] = state_hash after event_seq
    pre_hashes: dict[int, str] = {}
    post_hashes: dict[int, str] = {}
    snapshots: dict[str, str] = {}
    def_ids: list[str] = []

    for step in range(num_steps):
        hash_before = compute_current_state_hash(repo, world_id)
        undo_before = repo.get_undo_state(world_id)
        events_count_before = undo_before.last_event_seq

        op = rng.choice(
            [
                "singleton",
                "create_def",
                "update_def",
                "archive_def",
                "create_shrub",
                "create_water",
                "update_inst",
                "migrate_inst",
                "pin_unpin",
                "delete_inst",
                "raster_patch",
                "note",
                "rule_cfg",
                "clock",
                "invalid_atomic_check",
                "undo",
                "undo",
                "redo",
                "snapshot",
                "restore",
            ]
        )

        if op == "invalid_atomic_check":
            # Inject a deliberately invalid command and assert zero state or journal drift!
            with pytest.raises(WorldStudioError):
                bus.execute(
                    CreateDefinitionCommand(
                        world_id=world_id,
                        archetype_id="synthetic_shrub",
                        name="Invalid Range Shrub",
                        properties={
                            "optimal_moisture": {"min": 0.9, "max": 0.2},  # min > max!
                            "min_growing_days": -10.0,
                        },
                    )
                )
            assert compute_current_state_hash(repo, world_id) == hash_before
            assert repo.get_undo_state(world_id) == undo_before
            continue

        if op == "undo":
            if not undo_before.undo_stack:
                continue
            target_seq = undo_before.undo_stack[-1]
            try:
                bus.execute(UndoCommand(world_id=world_id))
            except ConflictError:
                # e.g. trying to retract a definition version while an active instance still binds to it
                assert compute_current_state_hash(repo, world_id) == hash_before
                continue
            assert repo.get_undo_state(world_id).last_event_seq == events_count_before + 1
            if target_seq in pre_hashes:
                assert compute_current_state_hash(repo, world_id) == pre_hashes[target_seq]
            continue

        if op == "redo":
            if not undo_before.redo_stack:
                continue
            target_seq = undo_before.redo_stack[-1]
            bus.execute(RedoCommand(world_id=world_id))
            assert repo.get_undo_state(world_id).last_event_seq == events_count_before + 1
            if target_seq in post_hashes:
                assert compute_current_state_hash(repo, world_id) == post_hashes[target_seq]
            continue

        if op == "snapshot":
            snap_id = f"snap_{step}"
            res = bus.execute(
                CreateSnapshotCommand(world_id=world_id, snapshot_id=snap_id, label=f"Snap {step}")
            )
            snapshots[snap_id] = res.data["canonical_root_sha256"]
            assert snapshots[snap_id] == hash_before
            assert compute_current_state_hash(repo, world_id) == hash_before
            continue

        if op == "restore" and snapshots:
            chosen_snap = rng.choice(sorted(snapshots.keys()))
            res = bus.execute(RestoreSnapshotCommand(world_id=world_id, snapshot_id=chosen_snap))
            hash_after = compute_current_state_hash(repo, world_id)
            assert hash_after == snapshots[chosen_snap]
            pre_hashes[res.event_seq] = hash_before
            post_hashes[res.event_seq] = hash_after
            continue

        # Normal undoable state-mutating operations
        res_mut = None
        active_defs = repo.list_definitions(world_id, include_archived=True)
        active_insts = [i for i in repo.list_instances(world_id) if not i.is_singleton]

        if op == "singleton":
            res_mut = bus.execute(
                UpsertSingletonInstanceCommand(
                    world_id=world_id,
                    archetype_id="synthetic_astronomy_calendar",
                    properties={
                        "day_length_seconds": float(rng.choice([72000, 86400, 90000])),
                        "days_per_year": float(rng.choice([300, 360, 400])),
                        "axial_tilt_deg": round(rng.uniform(-30.0, 30.0), 2),
                        "reference_latitude_deg": round(rng.uniform(-60.0, 60.0), 2),
                    },
                )
            )
        elif op == "create_def" or not active_defs:
            did = f"def_shrub_{len(def_ids) + 1}_{step}"
            def_ids.append(did)
            lo = round(rng.uniform(0.05, 0.45), 3)
            hi = round(rng.uniform(0.5, 0.95), 3)
            res_mut = bus.execute(
                CreateDefinitionCommand(
                    world_id=world_id,
                    definition_id=did,
                    archetype_id="synthetic_shrub",
                    name=f"Shrub {did}",
                    properties={
                        "optimal_moisture": {"min": lo, "max": hi},
                        "min_growing_days": float(rng.randint(50, 220)),
                    },
                )
            )
        elif op == "update_def" and active_defs:
            d = rng.choice(active_defs)
            res_mut = bus.execute(
                UpdateDefinitionCommand(
                    world_id=world_id,
                    definition_id=d.definition_id,
                    properties={"min_growing_days": float(rng.randint(40, 260))},
                )
            )
        elif op == "archive_def" and active_defs:
            d = rng.choice(active_defs)
            st = repo.get_definition_status(world_id, d.definition_id, d.definition_version)
            res_mut = bus.execute(
                SetDefinitionArchivalCommand(
                    world_id=world_id,
                    definition_id=d.definition_id,
                    definition_version=d.definition_version,
                    is_archived=not st.is_archived,
                )
            )
        elif op == "create_shrub" and active_defs:
            d = rng.choice(active_defs)
            res_mut = bus.execute(
                CreateInstanceCommand(
                    world_id=world_id,
                    definition_id=d.definition_id,
                    definition_version=d.definition_version,
                    name=f"Placed Shrub {step}",
                    properties={"age_days": float(rng.randint(1, 900))},
                    geometry=PlanarGeometry.point(
                        round(rng.uniform(-240.0, 240.0), 2),
                        round(rng.uniform(-240.0, 240.0), 2),
                    ),
                )
            )
        elif op == "create_water":
            x0, y0 = round(rng.uniform(-200.0, 0.0), 2), round(rng.uniform(-200.0, 0.0), 2)
            x1, y1 = round(rng.uniform(10.0, 200.0), 2), round(rng.uniform(10.0, 200.0), 2)
            res_mut = bus.execute(
                CreateInstanceCommand(
                    world_id=world_id,
                    archetype_id="synthetic_watercourse",
                    name=f"Brook {step}",
                    properties={"channel_width_m": round(rng.uniform(0.5, 12.0), 2)},
                    geometry=PlanarGeometry(
                        geometry_type=GeometryType.LINESTRING,
                        coordinates=[[x0, y0], [x1, y1]],
                        min_x=min(x0, x1),
                        min_y=min(y0, y1),
                        max_x=max(x0, x1),
                        max_y=max(y0, y1),
                    ),
                )
            )
        elif op == "update_inst" and active_insts:
            inst = rng.choice(active_insts)
            if inst.archetype_id == "synthetic_shrub":
                res_mut = bus.execute(
                    UpdateInstanceCommand(
                        world_id=world_id,
                        instance_id=inst.instance_id,
                        properties={"age_days": float(rng.randint(5, 2000))},
                    )
                )
        elif op == "migrate_inst" and active_insts:
            shrubs = [i for i in active_insts if i.definition_id is not None]
            if shrubs:
                inst = rng.choice(shrubs)
                assert inst.definition_id is not None
                versions = [
                    d.definition_version
                    for d in active_defs
                    if d.definition_id == inst.definition_id
                    and d.definition_version != inst.definition_version
                ]
                if versions:
                    res_mut = bus.execute(
                        MigrateInstanceDefinitionCommand(
                            world_id=world_id,
                            instance_id=inst.instance_id,
                            target_definition_version=rng.choice(versions),
                        )
                    )
        elif op == "pin_unpin" and active_insts:
            shrubs = [i for i in active_insts if i.archetype_id == "synthetic_shrub"]
            if shrubs:
                inst = rng.choice(shrubs)
                if rng.random() < 0.65:
                    res_mut = bus.execute(
                        PinInstancePropertyCommand(
                            world_id=world_id,
                            instance_id=inst.instance_id,
                            field_name="health_score",
                            pinned_value=round(rng.uniform(0.05, 0.99), 3),
                        )
                    )
                else:
                    res_mut = bus.execute(
                        UnpinInstancePropertyCommand(
                            world_id=world_id,
                            instance_id=inst.instance_id,
                            field_name="health_score",
                        )
                    )
        elif op == "delete_inst" and active_insts:
            inst = rng.choice(active_insts)
            res_mut = bus.execute(
                DeleteInstanceCommand(world_id=world_id, instance_id=inst.instance_id)
            )
        elif op == "raster_patch":
            live_chunks = repo.list_active_chunks(world_id)
            if not live_chunks:
                res_mut = bus.execute(
                    ActivateChunksCommand(
                        world_id=world_id,
                        chunks=[rng.choice([(-1, -1), (-1, 0), (0, -1), (0, 0)])],
                    )
                )
            else:
                cx, cy = rng.choice(live_chunks)
                if rng.random() < 0.2:
                    wsr_bytes = None
                else:
                    vals = np_rng.uniform(-20.0, 300.0, size=(8, 8)).astype(np.float32)
                    valid = np_rng.random(size=(8, 8)) > 0.3
                    wsr_bytes = (
                        encode_wsr1(RasterTile(values=vals, valid=valid)) if np.any(valid) else None
                    )
                res_mut = bus.execute(
                    RasterPatchCommand(
                        world_id=world_id,
                        layer_id="elevation",
                        chunks=[RasterChunkInput(cx=cx, cy=cy, wsr1_bytes=wsr_bytes)],
                    )
                )
        elif op == "note":
            res_mut = bus.execute(
                UpsertNoteCommand(
                    world_id=world_id,
                    note_id=f"note_{rng.randint(1, 4)}",
                    title=f"Fuzz Note {step}",
                    body_md=f"Synthetic check at step {step}",
                    tags=["open-question"],
                    attachments=[NoteAttachment(target_kind="world", target_id=world_id)],
                )
            )
        elif op == "rule_cfg":
            res_mut = bus.execute(
                UpdateRuleConfigCommand(
                    world_id=world_id,
                    rule_id="env.soil_moisture",
                    rule_version="1.0.0",
                    enabled=rng.choice([True, False]),
                    parameters={
                        "seepage_m": round(rng.uniform(50.0, 800.0), 2),
                        "rings": rng.randint(1, 5),
                        "use_seepage": rng.choice([True, False]),
                        "mode": rng.choice(["linear", "smoothstep"]),
                    },
                )
            )
        elif op == "clock":
            res_mut = bus.execute(StepClockCommand(world_id=world_id, ticks=rng.randint(1, 20)))

        if res_mut is not None:
            pre_hashes[res_mut.event_seq] = hash_before
            post_hashes[res_mut.event_seq] = compute_current_state_hash(repo, world_id)

    # End-of-seed portability & branching verification
    if snapshots:
        snap_to_branch = sorted(snapshots.keys())[0]
        branch_res = bus.execute(
            BranchWorldFromSnapshotCommand(
                source_world_id=world_id,
                snapshot_id=snap_to_branch,
                new_world_id=f"branched_{seed}",
                new_world_name=f"Branched {seed}",
            )
        )
        assert branch_res.world_id == f"branched_{seed}"

    exp_dir = tmp_dir / f"export_{seed}"
    archive_hash_a = compute_canonical_world_hash(db, world_id)
    state_hash_a = compute_current_state_hash(db, world_id)
    export_world(db, world_id, exp_dir)

    fresh_db = Database(tmp_dir / f"imported_{seed}.sqlite")
    import_world(exp_dir, fresh_db)
    assert compute_canonical_world_hash(fresh_db, world_id) == archive_hash_a
    assert compute_current_state_hash(fresh_db, world_id) == state_hash_a


def test_history_fuzz_default_fast(tmp_path: Path) -> None:
    """Fast randomized fuzz check run on every default pytest invocation (small seed count)."""
    num_seeds = int(os.environ.get("WORLD_STUDIO_FUZZ_SEEDS", "4"))
    num_steps = int(os.environ.get("WORLD_STUDIO_FUZZ_STEPS", "60"))
    for s in range(1, num_seeds + 1):
        _run_fuzz_seed(tmp_path, seed=1000 + s, num_steps=num_steps)


@pytest.mark.slow
def test_history_fuzz_exhaustive_40x300(tmp_path: Path) -> None:
    """Long-running 40x300 randomized state-machine fuzz suite (run via: pytest -m slow)."""
    for s in range(1, 41):
        _run_fuzz_seed(tmp_path, seed=5000 + s, num_steps=300)
