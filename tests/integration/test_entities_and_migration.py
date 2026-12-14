"""Integration tests for immutable Definitions, separate archival status, direct & paired Instances,
indexed PlanarGeometries, same-schema v1->v2 migration, property pinning, relationships, and notes.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.fixtures.synthetic_worlds import (
    SYNTHETIC_MINERAL_ARCHETYPE_YAML,
    SYNTHETIC_SHRUB_ARCHETYPE_V2_YAML,
    SYNTHETIC_SHRUB_ARCHETYPE_YAML,
    SYNTHETIC_WATERCOURSE_ARCHETYPE_YAML,
)

from world_studio.core.commands.bus import CommandBus
from world_studio.core.commands.models import (
    CreateDefinitionCommand,
    CreateInstanceCommand,
    CreateRelationshipCommand,
    CreateWorldCommand,
    DeleteInstanceCommand,
    DeleteNoteCommand,
    DeleteRelationshipCommand,
    MigrateInstanceDefinitionCommand,
    PinInstancePropertyCommand,
    RegisterArchetypeCommand,
    SetDefinitionArchivalCommand,
    SetDerivedInstancePropertyCommand,
    UndoCommand,
    UnpinInstancePropertyCommand,
    UpdateDefinitionCommand,
    UpsertNoteCommand,
)
from world_studio.core.errors import SchemaMigrationUnsupportedError, ValidationError
from world_studio.core.types import EpistemicState, GeometryType, PlanarGeometry
from world_studio.persistence.db import Database
from world_studio.persistence.queries import ReadRepository
from world_studio.persistence.schema import initialize_database
from world_studio.schemas_entities.models import NoteAttachment
from world_studio.spatial.coords import BBox


def _setup_world(tmp_path: Path) -> tuple[CommandBus, ReadRepository, str]:
    db = Database(tmp_path / "studio.db")
    initialize_database(db)
    bus = CommandBus(db)
    repo = ReadRepository(db)
    world_id = bus.execute(CreateWorldCommand(name="test_world_alpha", prng_seed=77)).world_id
    for yaml_doc in (
        SYNTHETIC_SHRUB_ARCHETYPE_YAML,
        SYNTHETIC_WATERCOURSE_ARCHETYPE_YAML,
        SYNTHETIC_MINERAL_ARCHETYPE_YAML,
    ):
        bus.execute(RegisterArchetypeCommand(world_id=world_id, yaml_content=yaml_doc))
    return bus, repo, world_id


def test_immutable_definitions_and_separate_archival_status(tmp_path: Path) -> None:
    bus, repo, world_id = _setup_world(tmp_path)

    # Required field missing -> rejected
    with pytest.raises(ValidationError, match="optimal_moisture"):
        bus.execute(
            CreateDefinitionCommand(
                world_id=world_id,
                archetype_id="synthetic_shrub",
                name="Incomplete Shrub",
                properties={"min_growing_days": 90.0},
            )
        )

    c1 = bus.execute(
        CreateDefinitionCommand(
            world_id=world_id,
            definition_id="def_shrub_alpha",
            archetype_id="synthetic_shrub",
            name="Synthetic Shrub Alpha",
            properties={
                "optimal_moisture": {"min": 0.3, "max": 0.7},
                "min_growing_days": 110.0,
            },
        )
    )
    assert c1.data["definition_version"] == 1
    d_v1 = repo.get_definition(world_id, "def_shrub_alpha", 1)
    assert d_v1.properties["canopy_radius_m"].epistemic_state == EpistemicState.UNKNOWN
    assert d_v1.properties["canopy_radius_m"].value is None

    # Update creates v2 while v1 remains immutable
    c2 = bus.execute(
        UpdateDefinitionCommand(
            world_id=world_id,
            definition_id="def_shrub_alpha",
            properties={"min_growing_days": 125.0, "canopy_radius_m": 1.4},
        )
    )
    assert c2.data["definition_version"] == 2
    assert (
        repo.get_definition(world_id, "def_shrub_alpha", 1).properties["min_growing_days"].value
        == 110.0
    )
    assert (
        repo.get_definition(world_id, "def_shrub_alpha", 2).properties["min_growing_days"].value
        == 125.0
    )

    # Archiving v1 mutates definition_status without mutating definitions
    bus.execute(
        SetDefinitionArchivalCommand(
            world_id=world_id,
            definition_id="def_shrub_alpha",
            definition_version=1,
            is_archived=True,
        )
    )
    active_defs = repo.list_definitions(world_id, include_archived=False)
    assert [(d.definition_id, d.definition_version) for d in active_defs] == [
        ("def_shrub_alpha", 2)
    ]
    all_defs = repo.list_definitions(world_id, include_archived=True)
    assert [(d.definition_id, d.definition_version) for d in all_defs] == [
        ("def_shrub_alpha", 1),
        ("def_shrub_alpha", 2),
    ]


def test_direct_instance_only_and_indexed_planar_geometries_across_negative_coords(
    tmp_path: Path,
) -> None:
    bus, repo, world_id = _setup_world(tmp_path)

    # standalone_definition allows definitions, forbids instances
    bus.execute(
        CreateDefinitionCommand(
            world_id=world_id,
            archetype_id="synthetic_mineral",
            name="Synthetic Quartzite",
            properties={"hardness_score": 7.0},
        )
    )
    with pytest.raises(ValidationError, match="standalone_definition"):
        bus.execute(
            CreateInstanceCommand(
                world_id=world_id,
                archetype_id="synthetic_mineral",
                name="Illegal Mineral Instance",
            )
        )

    # instance_only requires geometry because geometry_required=True on synthetic_watercourse
    with pytest.raises(ValidationError, match="requires geometry"):
        bus.execute(
            CreateInstanceCommand(
                world_id=world_id,
                archetype_id="synthetic_watercourse",
                name="Unplaced Stream",
                properties={"channel_width_m": 3.5},
            )
        )

    # Direct instantiation with LineString crossing negative and positive planar coordinates
    stream_geom = PlanarGeometry(
        geometry_type=GeometryType.LINESTRING,
        coordinates=[[-320.0, -140.0], [-25.0, 10.0], [180.0, 95.0]],
        min_x=-320.0,
        min_y=-140.0,
        max_x=180.0,
        max_y=95.0,
    )
    res = bus.execute(
        CreateInstanceCommand(
            world_id=world_id,
            instance_id="stream_01",
            archetype_id="synthetic_watercourse",
            name="West-East Test Brook",
            properties={"channel_width_m": 4.2, "is_perennial": True},
            geometry=stream_geom,
        )
    )
    stream = repo.get_instance(world_id, res.data["instance_id"])
    assert stream.definition_id is None
    assert stream.definition_version is None
    assert stream.geometry is not None
    assert (
        stream.geometry.min_x,
        stream.geometry.min_y,
        stream.geometry.max_x,
        stream.geometry.max_y,
    ) == (
        -320.0,
        -140.0,
        180.0,
        95.0,
    )

    # Spatial bbox queries (including halo expansion)
    hits = repo.query_instances_in_bbox(
        world_id, BBox(-500.0, -200.0, -300.0, -100.0), archetype_id="synthetic_watercourse"
    )
    assert [i.instance_id for i in hits] == ["stream_01"]

    misses = repo.query_instances_in_bbox(world_id, BBox(250.0, 250.0, 500.0, 500.0))
    assert misses == []

    halo_hits = repo.query_instances_in_bbox(
        world_id, BBox(250.0, 150.0, 300.0, 200.0).expanded(100.0)
    )
    assert [i.instance_id for i in halo_hits] == ["stream_01"]


def test_definition_v1_to_v2_isolation_migration_and_pinning(tmp_path: Path) -> None:
    bus, repo, world_id = _setup_world(tmp_path)

    bus.execute(
        CreateDefinitionCommand(
            world_id=world_id,
            definition_id="def_shrub_beta",
            archetype_id="synthetic_shrub",
            name="Synthetic Shrub Beta",
            properties={"optimal_moisture": {"min": 0.2, "max": 0.6}, "min_growing_days": 80.0},
        )
    )

    # Place two instances bound to v1
    bus.execute(
        CreateInstanceCommand(
            world_id=world_id,
            instance_id="shrub_01",
            definition_id="def_shrub_beta",
            name="Shrub 01",
            properties={"age_days": 400.0},
            geometry=PlanarGeometry.point(-45.0, 12.5),
        )
    )
    bus.execute(
        CreateInstanceCommand(
            world_id=world_id,
            instance_id="shrub_02",
            definition_id="def_shrub_beta",
            name="Shrub 02",
            geometry=PlanarGeometry.point(120.0, -64.0),
        )
    )

    # Create v2 of def_shrub_beta (same archetype v1)
    bus.execute(
        UpdateDefinitionCommand(
            world_id=world_id,
            definition_id="def_shrub_beta",
            properties={"optimal_moisture": {"min": 0.25, "max": 0.65}, "min_growing_days": 95.0},
        )
    )

    # Both instances remain pinned to v1!
    assert repo.get_instance(world_id, "shrub_01").definition_version == 1
    assert repo.get_instance(world_id, "shrub_02").definition_version == 1

    # Migrate shrub_01 -> v2 (same archetype schema v1)
    mig = bus.execute(
        MigrateInstanceDefinitionCommand(
            world_id=world_id,
            instance_id="shrub_01",
            target_definition_version=2,
        )
    )
    assert mig.data == {"instance_id": "shrub_01", "from_version": 1, "to_version": 2}
    assert repo.get_instance(world_id, "shrub_01").definition_version == 2
    assert repo.get_instance(world_id, "shrub_02").definition_version == 1
    assert repo.get_instance(world_id, "shrub_01").properties["age_days"].value == 400.0

    # Register archetype v2 and create definition v3 targeting archetype_version=2;
    # cross-archetype-version instance migration MUST be rejected in M1a!
    bus.execute(
        RegisterArchetypeCommand(world_id=world_id, yaml_content=SYNTHETIC_SHRUB_ARCHETYPE_V2_YAML)
    )
    bus.execute(
        UpdateDefinitionCommand(
            world_id=world_id,
            definition_id="def_shrub_beta",
            archetype_version=2,
            properties={"frost_tolerance_k": {"value": -10.0, "unit": "C"}},
        )
    )
    with pytest.raises(SchemaMigrationUnsupportedError):
        bus.execute(
            MigrateInstanceDefinitionCommand(
                world_id=world_id,
                instance_id="shrub_01",
                target_definition_version=3,
            )
        )

    # Derived property + Pin/Override retaining simulated_value across subsequent simulation updates
    bus.execute(
        SetDerivedInstancePropertyCommand(
            world_id=world_id,
            instance_id="shrub_01",
            field_name="health_score",
            derived_value=0.62,
            producing_rule_id="eco.shrub_health",
            producing_rule_version="1.0.0",
        )
    )
    assert repo.get_instance(world_id, "shrub_01").properties["health_score"].value == 0.62

    bus.execute(
        PinInstancePropertyCommand(
            world_id=world_id,
            instance_id="shrub_01",
            field_name="health_score",
            pinned_value=0.95,
        )
    )
    hs_pinned = repo.get_instance(world_id, "shrub_01").properties["health_score"]
    assert hs_pinned.epistemic_state == EpistemicState.PINNED
    assert hs_pinned.value == 0.95
    assert hs_pinned.simulated_value == 0.62

    # Simulation updates underlying simulated_value without clobbering author pin!
    bus.execute(
        SetDerivedInstancePropertyCommand(
            world_id=world_id,
            instance_id="shrub_01",
            field_name="health_score",
            derived_value=0.48,
            producing_rule_id="eco.shrub_health",
            producing_rule_version="1.0.0",
        )
    )
    hs_updated = repo.get_instance(world_id, "shrub_01").properties["health_score"]
    assert hs_updated.value == 0.95
    assert hs_updated.simulated_value == 0.48

    bus.execute(
        UnpinInstancePropertyCommand(
            world_id=world_id, instance_id="shrub_01", field_name="health_score"
        )
    )
    hs_unpinned = repo.get_instance(world_id, "shrub_01").properties["health_score"]
    assert hs_unpinned.epistemic_state == EpistemicState.DERIVED
    assert hs_unpinned.value == 0.48


def test_relationships_and_markdown_notes(tmp_path: Path) -> None:
    bus, repo, world_id = _setup_world(tmp_path)
    bus.execute(
        CreateDefinitionCommand(
            world_id=world_id,
            definition_id="def_shrub_rel",
            archetype_id="synthetic_shrub",
            name="Rel Shrub",
            properties={
                "optimal_moisture": {"min": 0.3, "max": 0.7},
                "min_growing_days": 100.0,
            },
        )
    )
    bus.execute(
        CreateInstanceCommand(
            world_id=world_id,
            instance_id="shrub_01",
            definition_id="def_shrub_rel",
            name="Shrub 01",
            geometry=PlanarGeometry.point(10.0, 20.0),
        )
    )
    bus.execute(
        CreateInstanceCommand(
            world_id=world_id,
            instance_id="stream_01",
            archetype_id="synthetic_watercourse",
            name="Stream 01",
            properties={"channel_width_m": 4.0},
            geometry=PlanarGeometry(
                geometry_type=GeometryType.LINESTRING,
                coordinates=[[0.0, 0.0], [50.0, 50.0]],
            ),
        )
    )

    # Structural reference check: dangling source or target instance IDs MUST be blocked
    with pytest.raises(ValidationError, match="does not exist"):
        bus.execute(
            CreateRelationshipCommand(
                world_id=world_id,
                rel_type="grows_near",
                source_kind="instance",
                source_id="shrub_01",
                target_kind="instance",
                target_id="nonexistent_stream",
            )
        )

    rel_res = bus.execute(
        CreateRelationshipCommand(
            world_id=world_id,
            rel_type="grows_near",
            source_kind="instance",
            source_id="shrub_01",
            target_kind="instance",
            target_id="stream_01",
            properties={"distance_m": 8.5},
        )
    )
    rel_id = rel_res.data["relationship_id"]
    assert len(repo.list_relationships(world_id)) == 1

    # Deleting an instance cascades soft-delete to incident relationships; Undo restores both!
    bus.execute(DeleteInstanceCommand(world_id=world_id, instance_id="stream_01"))
    assert repo.list_relationships(world_id) == []
    bus.execute(UndoCommand(world_id=world_id))
    assert len(repo.list_relationships(world_id)) == 1

    bus.execute(DeleteRelationshipCommand(world_id=world_id, relationship_id=rel_id))
    assert repo.list_relationships(world_id) == []

    note_res = bus.execute(
        UpsertNoteCommand(
            world_id=world_id,
            note_id="note_hydrology_q1",
            title="Spring Melt Hypothesis",
            body_md="Does the west brook flood during early thaw?",
            tags=["open-question", "hydrology"],
            attachments=[NoteAttachment(target_kind="instance", target_id="stream_01")],
        )
    )
    note_id = note_res.data["note_id"]
    assert len(repo.list_notes(world_id, tag="open-question")) == 1
    assert len(repo.list_notes(world_id, target_kind="instance", target_id="stream_01")) == 1
    bus.execute(DeleteNoteCommand(world_id=world_id, note_id=note_id))
    assert repo.list_notes(world_id) == []
