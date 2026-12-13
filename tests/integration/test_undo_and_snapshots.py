"""Integration tests for non-destructive Undo/Redo, ADR-001 stateful-sim conflict guard,
Snapshots (create + undoable restore), and World Branching.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.fixtures.synthetic_worlds import (
    SYNTHETIC_CALENDAR_SINGLETON_YAML,
    SYNTHETIC_SHRUB_ARCHETYPE_YAML,
)

from world_studio.core.commands.bus import CommandBus
from world_studio.core.commands.models import (
    BranchWorldFromSnapshotCommand,
    CreateDefinitionCommand,
    CreateInstanceCommand,
    CreateSnapshotCommand,
    CreateWorldCommand,
    MigrateInstanceDefinitionCommand,
    PinInstancePropertyCommand,
    RecordSimulationEventCommand,
    RedoCommand,
    RegisterArchetypeCommand,
    RestoreSnapshotCommand,
    UndoCommand,
    UpdateDefinitionCommand,
    UpdateInstanceCommand,
    UpsertSingletonInstanceCommand,
)
from world_studio.core.errors import (
    RedoNothingToRedoError,
    UndoBlockedBySimulationError,
    UndoNothingToUndoError,
)
from world_studio.core.types import EpistemicState, PlanarGeometry
from world_studio.persistence.canonical_hash import compute_current_state_hash
from world_studio.persistence.db import Database
from world_studio.persistence.queries import ReadRepository
from world_studio.persistence.schema import initialize_database
from world_studio.schemas_entities.models import RuleExecutionSnapshot


def _setup(tmp_path: Path) -> tuple[CommandBus, ReadRepository, str]:
    db = Database(tmp_path / "studio.db")
    initialize_database(db)
    bus = CommandBus(db)
    repo = ReadRepository(db)
    world_id = bus.execute(CreateWorldCommand(name="test_world_alpha", prng_seed=555)).world_id
    bus.execute(
        RegisterArchetypeCommand(world_id=world_id, yaml_content=SYNTHETIC_CALENDAR_SINGLETON_YAML)
    )
    bus.execute(
        RegisterArchetypeCommand(world_id=world_id, yaml_content=SYNTHETIC_SHRUB_ARCHETYPE_YAML)
    )
    return bus, repo, world_id


def test_undo_and_redo_preserve_immutable_event_history_and_handle_divergence(
    tmp_path: Path,
) -> None:
    bus, repo, world_id = _setup(tmp_path)

    # Cannot undo non-undoable CreateWorld / RegisterArchetype genesis commands
    with pytest.raises(UndoNothingToUndoError):
        bus.execute(UndoCommand(world_id=world_id))

    # Edit 1: create definition v1
    bus.execute(
        CreateDefinitionCommand(
            world_id=world_id,
            definition_id="def_shrub_1",
            archetype_id="synthetic_shrub",
            name="Shrub One",
            properties={"optimal_moisture": {"min": 0.3, "max": 0.6}, "min_growing_days": 100.0},
        )
    )
    # Edit 2: create instance bound to v1
    bus.execute(
        CreateInstanceCommand(
            world_id=world_id,
            instance_id="shrub_01",
            definition_id="def_shrub_1",
            name="Shrub 01",
            properties={"age_days": 50.0},
            geometry=PlanarGeometry.point(-10.0, 20.0),
        )
    )
    # Edit 3: create definition v2
    bus.execute(
        UpdateDefinitionCommand(
            world_id=world_id,
            definition_id="def_shrub_1",
            properties={"min_growing_days": 120.0},
        )
    )
    # Edit 4: migrate shrub_01 to v2
    mig_res = bus.execute(
        MigrateInstanceDefinitionCommand(
            world_id=world_id,
            instance_id="shrub_01",
            target_definition_version=2,
        )
    )
    assert repo.get_instance(world_id, "shrub_01").definition_version == 2

    # Undo Edit 4 (migration) -> shrub_01 reverts to v1, event log grows (non-destructive!)
    events_before_undo = len(repo.list_events(world_id))
    bus.execute(UndoCommand(world_id=world_id))
    assert repo.get_instance(world_id, "shrub_01").definition_version == 1
    events_after_undo = repo.list_events(world_id)
    assert len(events_after_undo) == events_before_undo + 1
    assert events_after_undo[-1].command_type == "Undo"
    assert events_after_undo[-1].reverts_seq == mig_res.event_seq

    # Undo Edit 3 (definition v2) -> v2 is retracted without deleting immutable row
    bus.execute(UndoCommand(world_id=world_id))
    assert [d.definition_version for d in repo.list_definitions(world_id)] == [1]

    # Redo Edit 3 & Edit 4 -> v2 and migration restored!
    bus.execute(RedoCommand(world_id=world_id))
    bus.execute(RedoCommand(world_id=world_id))
    assert [d.definition_version for d in repo.list_definitions(world_id)] == [1, 2]
    assert repo.get_instance(world_id, "shrub_01").definition_version == 2

    with pytest.raises(RedoNothingToRedoError):
        bus.execute(RedoCommand(world_id=world_id))

    # Undo Edit 4 again, then perform a NEW edit -> redo stack clears while all history remains intact
    bus.execute(UndoCommand(world_id=world_id))
    total_before_diverge = len(repo.list_events(world_id))
    bus.execute(
        UpdateInstanceCommand(
            world_id=world_id,
            instance_id="shrub_01",
            properties={"age_days": 75.0},
        )
    )
    assert repo.get_undo_state(world_id).redo_stack == []
    assert len(repo.list_events(world_id)) == total_before_diverge + 1
    with pytest.raises(RedoNothingToRedoError):
        bus.execute(RedoCommand(world_id=world_id))


def test_adr_001_known_limitation_refuses_undo_after_stateful_simulation_conflict(
    tmp_path: Path,
) -> None:
    bus, repo, world_id = _setup(tmp_path)
    bus.execute(
        CreateDefinitionCommand(
            world_id=world_id,
            definition_id="def_shrub_1",
            archetype_id="synthetic_shrub",
            name="Shrub One",
            properties={"optimal_moisture": {"min": 0.3, "max": 0.6}, "min_growing_days": 100.0},
        )
    )
    bus.execute(
        CreateInstanceCommand(
            world_id=world_id,
            instance_id="shrub_01",
            definition_id="def_shrub_1",
            name="Shrub 01",
            properties={"age_days": 10.0},
        )
    )

    # Stateless derived recalculation on shrub_01 does NOT block undo
    bus.execute(
        RecordSimulationEventCommand(
            world_id=world_id,
            simulation_mode="stateless_derived",
            rule_snapshot=RuleExecutionSnapshot(
                rule_id="eco.shrub_health",
                rule_version="1.0.0",
                params_sha256="abc123",
                prng_seed=555,
            ),
            affected_targets=["instance:shrub_01"],
            output_sha256="out_sha_1",
        )
    )

    # Stateful tick simulation touching shrub_01 DOES block undoing shrub_01's creation,
    # directing the author to RestoreSnapshot instead!
    bus.execute(
        RecordSimulationEventCommand(
            world_id=world_id,
            simulation_mode="stateful_tick",
            rule_snapshot=RuleExecutionSnapshot(
                rule_id="sim.growth_tick",
                rule_version="1.0.0",
                params_sha256="def456",
                prng_seed=555,
            ),
            affected_targets=["instance:shrub_01"],
            output_sha256="out_sha_2",
        )
    )

    with pytest.raises(UndoBlockedBySimulationError, match="RestoreSnapshot"):
        bus.execute(UndoCommand(world_id=world_id))


def test_undo_conflict_query_uses_partial_index_without_loading_full_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from world_studio.core.commands.models import StepClockCommand

    bus, repo, world_id = _setup(tmp_path)
    bus.execute(StepClockCommand(world_id=world_id, ticks=3))

    # Verify SQLite query plan uses idx_events_stateful_sim partial index
    with bus.db.read_connection() as conn:
        plan_rows = conn.execute(
            """
            EXPLAIN QUERY PLAN
            SELECT * FROM events
            WHERE world_id = ?
              AND seq > ?
              AND actor_kind = 'simulation'
              AND simulation_mode = 'stateful_tick'
            ORDER BY seq
            """,
            (world_id, 1),
        ).fetchall()
        plan_text = " ".join(str(r["detail"]) for r in plan_rows)
        assert "idx_events_stateful_sim" in plan_text

    # Forbid full list_events() scan during UndoCommand
    def _forbid_full_list_events(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("UndoCommand must not call list_events() over full history")

    monkeypatch.setattr(ReadRepository, "list_events", _forbid_full_list_events)
    bus.execute(UndoCommand(world_id=world_id))
    assert repo.get_world_clock(world_id).current_tick == 0


def test_snapshots_undoable_restore_and_world_branching(tmp_path: Path) -> None:
    bus, repo, world_id = _setup(tmp_path)

    cal_res = bus.execute(
        UpsertSingletonInstanceCommand(
            world_id=world_id,
            archetype_id="synthetic_astronomy_calendar",
            properties={
                "day_length_seconds": 86400.0,
                "days_per_year": 360.0,
                "axial_tilt_deg": 20.0,
                "reference_latitude_deg": 35.0,
            },
        )
    )
    cal_id = cal_res.data["instance_id"]

    bus.execute(
        CreateDefinitionCommand(
            world_id=world_id,
            definition_id="def_shrub_1",
            archetype_id="synthetic_shrub",
            name="Shrub One",
            properties={"optimal_moisture": {"min": 0.3, "max": 0.6}, "min_growing_days": 100.0},
        )
    )
    bus.execute(
        CreateInstanceCommand(
            world_id=world_id,
            instance_id="shrub_01",
            definition_id="def_shrub_1",
            name="Checkpoint Shrub",
            properties={"age_days": 30.0},
            geometry=PlanarGeometry.point(12.0, -34.0),
        )
    )

    # Take Snapshot S1
    snap_res = bus.execute(
        CreateSnapshotCommand(
            world_id=world_id,
            snapshot_id="snap_s1",
            label="Baseline Clearing Checkpoint",
        )
    )
    assert snap_res.data["snapshot_id"] == "snap_s1"

    # Mutate world heavily after S1: pin health_score, update age, add v2 definition, add shrub_02
    bus.execute(
        PinInstancePropertyCommand(
            world_id=world_id,
            instance_id="shrub_01",
            field_name="health_score",
            pinned_value=0.88,
        )
    )
    bus.execute(
        UpdateDefinitionCommand(
            world_id=world_id,
            definition_id="def_shrub_1",
            properties={"min_growing_days": 150.0},
        )
    )
    bus.execute(
        CreateInstanceCommand(
            world_id=world_id,
            instance_id="shrub_02",
            definition_id="def_shrub_1",
            name="Post-Snapshot Shrub",
        )
    )
    assert len(repo.list_instances(world_id, archetype_id="synthetic_shrub")) == 2
    assert len(repo.list_definitions(world_id)) == 2

    # Restore Snapshot S1 -> world reverts to S1 state (1 shrub, unpinned health_score, only v1 active)
    bus.execute(RestoreSnapshotCommand(world_id=world_id, snapshot_id="snap_s1"))
    assert [
        i.instance_id for i in repo.list_instances(world_id, archetype_id="synthetic_shrub")
    ] == ["shrub_01"]
    assert (
        repo.get_instance(world_id, "shrub_01").properties["health_score"].epistemic_state
        == EpistemicState.UNKNOWN
    )
    assert [d.definition_version for d in repo.list_definitions(world_id)] == [1]
    assert repo.get_instance(world_id, cal_id).properties["days_per_year"].value == 360.0

    # RestoreSnapshot is itself undoable! Undoing it brings back shrub_02, v2, and the pin!
    bus.execute(UndoCommand(world_id=world_id))
    assert len(repo.list_instances(world_id, archetype_id="synthetic_shrub")) == 2
    assert repo.get_instance(world_id, "shrub_01").properties["health_score"].value == 0.88
    assert [d.definition_version for d in repo.list_definitions(world_id)] == [1, 2]

    # Branch a brand-new independent world from Snapshot S1!
    branch_res = bus.execute(
        BranchWorldFromSnapshotCommand(
            source_world_id=world_id,
            snapshot_id="snap_s1",
            new_world_id="world_branched_beta",
            new_world_name="test_world_beta_branch",
        )
    )
    branched_id = branch_res.world_id
    assert branched_id == "world_branched_beta"
    branched_world = repo.get_world(branched_id)
    assert branched_world.parent_world_id == world_id
    assert branched_world.branched_from_snapshot_id == "snap_s1"

    # Branched world has S1's exact entities (only shrub_01, only def v1) and is isolated from world_alpha
    assert [
        i.instance_id for i in repo.list_instances(branched_id, archetype_id="synthetic_shrub")
    ] == ["shrub_01"]
    assert [d.definition_version for d in repo.list_definitions(branched_id)] == [1]


def test_snapshot_fingerprint_is_current_state_only(tmp_path: Path) -> None:
    from world_studio.core.commands.models import StepClockCommand

    bus, repo, world_id = _setup(tmp_path)
    s_base = bus.execute(
        CreateSnapshotCommand(world_id=world_id, snapshot_id="s_base", label="Base")
    )
    base_sha = s_base.data["canonical_root_sha256"]
    assert compute_current_state_hash(repo, world_id) == base_sha

    bus.execute(StepClockCommand(world_id=world_id, ticks=5))
    assert compute_current_state_hash(repo, world_id) != base_sha

    bus.execute(UndoCommand(world_id=world_id))
    assert compute_current_state_hash(repo, world_id) == base_sha

    bus.execute(StepClockCommand(world_id=world_id, ticks=9))
    bus.execute(RestoreSnapshotCommand(world_id=world_id, snapshot_id="s_base"))
    assert compute_current_state_hash(repo, world_id) == base_sha


@pytest.mark.slow
def test_snapshot_fingerprint_is_current_state_only_and_under_100ms_at_5000_events(
    tmp_path: Path,
) -> None:
    import time

    import numpy as np

    from world_studio.core.commands.models import (
        ActivateChunksCommand,
        CreateRasterLayerCommand,
        RasterChunkInput,
        RasterPatchCommand,
        StepClockCommand,
    )
    from world_studio.spatial.raster import RasterTile, encode_wsr1

    bus, repo, world_id = _setup(tmp_path)
    bus.execute(ActivateChunksCommand(world_id=world_id, chunks=[(0, 0), (-1, 0)]))
    bus.execute(
        CreateRasterLayerCommand(
            world_id=world_id,
            layer_id="elevation",
            name="Elevation",
            kind="authored",
            cell_size_m=2.0,  # 128x128 = 16,384 float32 cells (~67 KB per blob)
            si_unit="m",
        )
    )

    # Create 40 distinct historical 128x128 raster blobs so decompressing historical blobs would be expensive
    valid = np.ones((128, 128), dtype=np.bool_)
    for i in range(40):
        vals = np.full((128, 128), np.float32(i * 3.25), dtype=np.float32)
        vals[0, i % 128] = np.float32(i * 11.5)
        bus.execute(
            RasterPatchCommand(
                world_id=world_id,
                layer_id="elevation",
                chunks=[
                    RasterChunkInput(cx=0, cy=0, wsr1_bytes=encode_wsr1(RasterTile(vals, valid)))
                ],
            )
        )

    # Take baseline snapshot S_base and record its current-state fingerprint
    s_base = bus.execute(
        CreateSnapshotCommand(world_id=world_id, snapshot_id="s_base", label="Base")
    )
    base_state_sha = s_base.data["canonical_root_sha256"]
    assert compute_current_state_hash(repo, world_id) == base_state_sha

    # Mutate and undo -> current-state fingerprint MUST return identically to base_state_sha!
    bus.execute(StepClockCommand(world_id=world_id, ticks=5))
    assert compute_current_state_hash(repo, world_id) != base_state_sha
    bus.execute(UndoCommand(world_id=world_id))
    assert compute_current_state_hash(repo, world_id) == base_state_sha

    # Drive event journal past 5,000 total events
    current_seq = repo.get_undo_state(world_id).last_event_seq
    remaining = 5005 - current_seq
    for _ in range(remaining):
        bus.execute(StepClockCommand(world_id=world_id, ticks=1))

    assert repo.get_undo_state(world_id).last_event_seq >= 5005
    assert len(repo.get_undo_state(world_id).event_chain_sha256) == 64

    # Measure CreateSnapshot latency at >5,000 events + 40 historical 128x128 blobs
    t0 = time.perf_counter()
    s_5k = bus.execute(
        CreateSnapshotCommand(world_id=world_id, snapshot_id="s_5000", label="At 5k Events")
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 100.0, (
        f"Snapshot at 5,000 events took {elapsed_ms:.2f} ms (target < 100 ms)"
    )
    assert s_5k.data["canonical_root_sha256"] == compute_current_state_hash(repo, world_id)

    # Restoring S_base after 5,000 events restores exact current-state fingerprint base_state_sha!
    bus.execute(RestoreSnapshotCommand(world_id=world_id, snapshot_id="s_base"))
    assert compute_current_state_hash(repo, world_id) == base_state_sha
