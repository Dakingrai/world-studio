"""Integration tests for empty workspace, world lifecycle, YAML archetypes, and singleton fundamentals."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.fixtures.synthetic_worlds import (
    SYNTHETIC_AUTHORED_CALENDAR_SINGLETON_YAML,
    SYNTHETIC_CALENDAR_SINGLETON_YAML,
    SYNTHETIC_CLIMATE_SINGLETON_YAML,
    SYNTHETIC_MINERAL_ARCHETYPE_YAML,
    SYNTHETIC_SHRUB_ARCHETYPE_V2_YAML,
    SYNTHETIC_SHRUB_ARCHETYPE_YAML,
    SYNTHETIC_WATERCOURSE_ARCHETYPE_YAML,
)

from world_studio.core.commands.bus import CommandBus
from world_studio.core.commands.models import (
    CreateWorldCommand,
    PinInstancePropertyCommand,
    RegisterArchetypeCommand,
    StepClockCommand,
    UnpinInstancePropertyCommand,
    UpsertSingletonInstanceCommand,
)
from world_studio.core.errors import DuplicateArchetypeVersionError, ValidationError
from world_studio.core.types import EpistemicState, ProvenanceValue
from world_studio.persistence.db import Database
from world_studio.persistence.queries import ReadRepository
from world_studio.persistence.schema import initialize_database


def _setup(tmp_path: Path) -> tuple[CommandBus, ReadRepository]:
    db = Database(tmp_path / "studio.db")
    initialize_database(db)
    return CommandBus(db), ReadRepository(db)


def test_empty_workspace_lists_zero_worlds(tmp_path: Path) -> None:
    _bus, repo = _setup(tmp_path)
    assert repo.list_worlds() == []


def test_register_archetypes_all_four_kinds_and_external_yaml_isolation(tmp_path: Path) -> None:
    bus, repo = _setup(tmp_path)
    w = bus.execute(CreateWorldCommand(name="test_world_alpha", prng_seed=101))
    world_id = w.world_id

    # Write shrub YAML to an external file on disk, register it, then mutate & delete the file!
    yaml_file = tmp_path / "external_shrub.yaml"
    yaml_file.write_text(SYNTHETIC_SHRUB_ARCHETYPE_YAML, encoding="utf-8")

    r1 = bus.execute(RegisterArchetypeCommand(world_id=world_id, yaml_path=str(yaml_file)))
    assert r1.data["archetype_id"] == "synthetic_shrub"
    assert r1.data["archetype_version"] == 1
    orig_sha = r1.data["spec_sha256"]

    # Overwrite and delete external YAML file — SQLite must remain sole source of truth!
    yaml_file.write_text("corrupted: [not valid archetype", encoding="utf-8")
    yaml_file.unlink()

    arch_v1 = repo.get_archetype(world_id, "synthetic_shrub", 1)
    assert arch_v1.spec_sha256 == orig_sha
    assert [f.name for f in arch_v1.spec.definition_fields] == [
        "optimal_moisture",
        "min_growing_days",
        "canopy_radius_m",
    ]

    # Re-registering identical YAML spec is rejected cleanly
    with pytest.raises(DuplicateArchetypeVersionError):
        bus.execute(
            RegisterArchetypeCommand(world_id=world_id, yaml_content=SYNTHETIC_SHRUB_ARCHETYPE_YAML)
        )

    # Registering modified YAML creates version 2 while version 1 remains immutable
    r2 = bus.execute(
        RegisterArchetypeCommand(world_id=world_id, yaml_content=SYNTHETIC_SHRUB_ARCHETYPE_V2_YAML)
    )
    assert r2.data["archetype_version"] == 2
    assert len(repo.list_archetype_versions(world_id, "synthetic_shrub")) == 2
    assert len(repo.get_archetype(world_id, "synthetic_shrub", 1).spec.definition_fields) == 3
    assert len(repo.get_archetype(world_id, "synthetic_shrub", 2).spec.definition_fields) == 4

    # Register remaining three archetype kinds: singleton, instance_only, standalone_definition
    for content in (
        SYNTHETIC_CALENDAR_SINGLETON_YAML,
        SYNTHETIC_CLIMATE_SINGLETON_YAML,
        SYNTHETIC_WATERCOURSE_ARCHETYPE_YAML,
        SYNTHETIC_MINERAL_ARCHETYPE_YAML,
    ):
        bus.execute(RegisterArchetypeCommand(world_id=world_id, yaml_content=content))

    kinds = {a.archetype_id: a.spec.kind.value for a in repo.list_archetypes(world_id)}
    assert kinds["synthetic_astronomy_calendar"] == "singleton"
    assert kinds["synthetic_regional_climate"] == "singleton"
    assert kinds["synthetic_watercourse"] == "instance_only"
    assert kinds["synthetic_mineral"] == "standalone_definition"


def test_invalid_archetype_yaml_rejected_atomically(tmp_path: Path) -> None:
    bus, repo = _setup(tmp_path)
    world_id = bus.execute(CreateWorldCommand(name="test_world_alpha")).world_id
    events_before = len(repo.list_events(world_id))

    bad_unit_yaml = """
archetype_id: bad_arch
kind: singleton
display_name: Bad Arch
instance_fields:
  - name: weird_temp
    label: Weird Temp
    field_type: float
    si_unit: C
"""
    with pytest.raises(ValidationError):
        bus.execute(RegisterArchetypeCommand(world_id=world_id, yaml_content=bad_unit_yaml))

    assert repo.list_archetypes(world_id) == []
    assert len(repo.list_events(world_id)) == events_before


def test_singleton_fundamentals_unknown_defaults_derived_seasons_pinning_and_clock(
    tmp_path: Path,
) -> None:
    bus, repo = _setup(tmp_path)
    world_id = bus.execute(
        CreateWorldCommand(name="test_world_alpha", seconds_per_tick=3600.0)
    ).world_id

    # Before calendar singleton is authored, calendar readout is explicitly UNKNOWN
    assert repo.get_calendar_readout(world_id).epistemic_state == EpistemicState.UNKNOWN

    bus.execute(
        RegisterArchetypeCommand(world_id=world_id, yaml_content=SYNTHETIC_CALENDAR_SINGLETON_YAML)
    )
    bus.execute(
        RegisterArchetypeCommand(world_id=world_id, yaml_content=SYNTHETIC_CLIMATE_SINGLETON_YAML)
    )

    # Create climate singleton with display-unit input (15 C -> 288.15 K, 800 mm -> 0.8 m)
    # and omit other fields so they remain explicitly UNKNOWN (never 0!)
    clim_res = bus.execute(
        UpsertSingletonInstanceCommand(
            world_id=world_id,
            archetype_id="synthetic_regional_climate",
            properties={
                "mean_annual_temp_k": {"value": 15.0, "unit": "C"},
                "mean_annual_rainfall_m": {"value": 800.0, "unit": "mm"},
            },
        )
    )
    clim = repo.get_instance(world_id, clim_res.data["instance_id"])
    assert clim.is_singleton is True
    assert clim.definition_id is None
    assert clim.properties["mean_annual_temp_k"].value == pytest.approx(288.15)
    assert clim.properties["mean_annual_rainfall_m"].value == pytest.approx(0.8)
    assert clim.properties["sea_level_elevation_m"].epistemic_state == EpistemicState.UNKNOWN
    assert clim.properties["sea_level_elevation_m"].value is None

    # Create calendar singleton with partial fields -> seasons remains UNKNOWN until tilt & latitude exist
    cal_res = bus.execute(
        UpsertSingletonInstanceCommand(
            world_id=world_id,
            archetype_id="synthetic_astronomy_calendar",
            properties={
                "day_length_seconds": {"value": 20.0, "unit": "h"},  # 72,000 s
                "days_per_year": 320.0,
            },
        )
    )
    cal_id = cal_res.data["instance_id"]
    cal = repo.get_instance(world_id, cal_id)
    assert cal.properties["seasons"].epistemic_state == EpistemicState.UNKNOWN

    # Dual-authoring a derived field ('seasons') directly as AUTHORED is forbidden!
    with pytest.raises(ValidationError, match="derived"):
        bus.execute(
            UpsertSingletonInstanceCommand(
                world_id=world_id,
                archetype_id="synthetic_astronomy_calendar",
                properties={
                    "seasons": ProvenanceValue.authored(
                        [
                            {
                                "season_id": "only",
                                "name": "Only",
                                "start_day_of_year": 0.0,
                                "duration_days": 320.0,
                            }
                        ]
                    )
                },
            )
        )

    # Supplying axial_tilt_deg and reference_latitude_deg derives seasons automatically!
    bus.execute(
        UpsertSingletonInstanceCommand(
            world_id=world_id,
            archetype_id="synthetic_astronomy_calendar",
            properties={
                "axial_tilt_deg": 23.5,
                "reference_latitude_deg": 42.0,
            },
        )
    )
    cal = repo.get_instance(world_id, cal_id)
    assert cal.properties["seasons"].epistemic_state == EpistemicState.DERIVED
    assert len(cal.properties["seasons"].value) == 4
    # Still only ONE singleton instance in the world
    assert len(repo.list_instances(world_id, archetype_id="synthetic_astronomy_calendar")) == 1

    # Author overrides derived seasons via standard PinInstancePropertyCommand -> preserves simulated_value!
    custom_two_seasons = [
        {
            "season_id": "wet",
            "name": "Wet Season",
            "start_day_of_year": 0.0,
            "duration_days": 160.0,
        },
        {
            "season_id": "dry",
            "name": "Dry Season",
            "start_day_of_year": 160.0,
            "duration_days": 160.0,
        },
    ]
    bus.execute(
        PinInstancePropertyCommand(
            world_id=world_id,
            instance_id=cal_id,
            field_name="seasons",
            pinned_value=custom_two_seasons,
        )
    )
    cal_pinned = repo.get_instance(world_id, cal_id)
    assert cal_pinned.properties["seasons"].epistemic_state == EpistemicState.PINNED
    assert len(cal_pinned.properties["seasons"].value) == 2
    assert len(cal_pinned.properties["seasons"].simulated_value) == 4

    # Step clock by 200 days (200 * 20 ticks/day = 4000 ticks) -> active season uses effective pinned 'dry'
    bus.execute(StepClockCommand(world_id=world_id, ticks=4000))
    readout = repo.get_calendar_readout(world_id)
    assert readout.year == 0
    assert readout.day_of_year == 200
    assert readout.active_season_id == "dry"

    # Unpinning restores derived 4-season cycle ("autumn" at day 200 of 320)
    bus.execute(
        UnpinInstancePropertyCommand(world_id=world_id, instance_id=cal_id, field_name="seasons")
    )
    readout_unpinned = repo.get_calendar_readout(world_id)
    assert readout_unpinned.active_season_id == "autumn"


def test_authored_seasons_archetype_without_tilt_derivation(tmp_path: Path) -> None:
    bus, repo = _setup(tmp_path)
    world_id = bus.execute(CreateWorldCommand(name="test_world_authored_seasons")).world_id
    bus.execute(
        RegisterArchetypeCommand(
            world_id=world_id, yaml_content=SYNTHETIC_AUTHORED_CALENDAR_SINGLETON_YAML
        )
    )
    res = bus.execute(
        UpsertSingletonInstanceCommand(
            world_id=world_id,
            archetype_id="synthetic_authored_calendar",
            properties={
                "day_length_seconds": 86400.0,
                "days_per_year": 200.0,
                "seasons": [
                    {
                        "season_id": "s1",
                        "name": "S1",
                        "start_day_of_year": 0.0,
                        "duration_days": 120.0,
                    },
                    {
                        "season_id": "s2",
                        "name": "S2",
                        "start_day_of_year": 120.0,
                        "duration_days": 80.0,
                    },
                ],
            },
        )
    )
    cal = repo.get_instance(world_id, res.data["instance_id"])
    assert cal.properties["seasons"].epistemic_state == EpistemicState.AUTHORED
