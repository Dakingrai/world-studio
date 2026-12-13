"""Tests for closed ArchetypeRole and FieldSemantic vocabularies and RegisterArchetype validation."""

from __future__ import annotations

from pathlib import Path

import pytest

from world_studio.core.commands.bus import CommandBus
from world_studio.core.commands.models import (
    CreateWorldCommand,
    RegisterArchetypeCommand,
    UpsertSingletonInstanceCommand,
)
from world_studio.core.errors import ConflictError, ValidationError
from world_studio.core.types import EpistemicState
from world_studio.persistence.db import Database
from world_studio.persistence.queries import ReadRepository
from world_studio.persistence.schema import initialize_database


def _make_world(tmp_path: Path) -> tuple[CommandBus, ReadRepository, str]:
    db = Database(tmp_path / "roles_semantics.sqlite3")
    initialize_database(db)
    bus = CommandBus(db)
    repo = ReadRepository(db)
    res = bus.execute(CreateWorldCommand(name="test_world_semantics"))
    return bus, repo, str(res.data["world_id"])


def test_rejects_unknown_archetype_role_and_unknown_field_semantic(tmp_path: Path) -> None:
    bus, _, world_id = _make_world(tmp_path)

    unknown_role_yaml = """
archetype_id: bad_role_arch
kind: instance_only
display_name: Bad Role
roles: [magical_leyline]
geometry:
  allowed_geometry_types: [LineString]
  geometry_required: true
"""
    with pytest.raises(ValidationError, match="roles"):
        bus.execute(RegisterArchetypeCommand(world_id=world_id, yaml_content=unknown_role_yaml))

    unknown_semantic_yaml = """
archetype_id: bad_sem_arch
kind: singleton
display_name: Bad Semantic
instance_fields:
  - name: weird_field
    label: Weird
    field_type: float
    si_unit: m
    semantics: nonexistent_semantic_key
"""
    with pytest.raises(ValidationError, match="semantics"):
        bus.execute(RegisterArchetypeCommand(world_id=world_id, yaml_content=unknown_semantic_yaml))


def test_rejects_wrong_unit_or_type_or_placement_for_field_semantic(tmp_path: Path) -> None:
    bus, _, world_id = _make_world(tmp_path)

    # 1. Wrong SI unit: lapse_rate declared with 'K' instead of 'K/m'
    wrong_unit_yaml = """
archetype_id: bad_lapse_unit
kind: singleton
display_name: Bad Lapse Unit
instance_fields:
  - name: lapse
    label: Lapse
    field_type: float
    si_unit: K
    semantics: lapse_rate
"""
    with pytest.raises(ValidationError, match="K/m"):
        bus.execute(RegisterArchetypeCommand(world_id=world_id, yaml_content=wrong_unit_yaml))

    # 2. Wrong SI unit: seasonal_temp_amplitude declared with 'K' instead of 'dK'
    wrong_amp_unit_yaml = """
archetype_id: bad_amp_unit
kind: singleton
display_name: Bad Amp Unit
instance_fields:
  - name: amp
    label: Amplitude
    field_type: float
    si_unit: K
    semantics: seasonal_temp_amplitude
"""
    with pytest.raises(ValidationError, match="dK"):
        bus.execute(RegisterArchetypeCommand(world_id=world_id, yaml_content=wrong_amp_unit_yaml))

    # 3. Wrong field_type: habitat_moisture_range declared as float instead of range_float
    wrong_type_yaml = """
archetype_id: bad_moisture_type
kind: entity_pair
display_name: Bad Moisture Type
roles: [habitat_species]
geometry:
  allowed_geometry_types: [Point]
definition_fields:
  - name: moisture
    label: Moisture
    field_type: float
    si_unit: "1"
    semantics: habitat_moisture_range
"""
    with pytest.raises(ValidationError, match="range_float"):
        bus.execute(RegisterArchetypeCommand(world_id=world_id, yaml_content=wrong_type_yaml))

    # 4. Wrong placement: habitat_moisture_range placed on instance_fields instead of definition_fields
    wrong_placement_yaml = """
archetype_id: bad_placement
kind: entity_pair
display_name: Bad Placement
roles: [habitat_species]
geometry:
  allowed_geometry_types: [Point]
definition_fields:
  - name: grow_min
    label: Grow Min
    field_type: float
    si_unit: day
    semantics: habitat_growing_days_min
instance_fields:
  - name: moisture
    label: Moisture
    field_type: range_float
    si_unit: "1"
    semantics: habitat_moisture_range
"""
    with pytest.raises(ValidationError, match="definition_fields"):
        bus.execute(RegisterArchetypeCommand(world_id=world_id, yaml_content=wrong_placement_yaml))

    # 5. surface_water role without spatial geometry allowed
    no_geom_water_yaml = """
archetype_id: non_spatial_water
kind: instance_only
display_name: Non Spatial Water
roles: [surface_water]
instance_fields:
  - name: width
    label: Width
    field_type: float
    si_unit: m
"""
    with pytest.raises(ValidationError, match="geometry"):
        bus.execute(RegisterArchetypeCommand(world_id=world_id, yaml_content=no_geom_water_yaml))


def test_singleton_semantic_single_authority_and_arbitrary_field_names(tmp_path: Path) -> None:
    bus, repo, world_id = _make_world(tmp_path)

    # Arbitrary field names ('spin_sec', 'orbit_days', 'obliquity', 'lat_ref', 'cycle_table')
    # work seamlessly for calendar readout and season derivation via FieldSemantic!
    custom_sky_yaml = """
archetype_id: orbital_sky
kind: singleton
display_name: Orbital Sky
instance_fields:
  - name: spin_sec
    label: Spin Duration
    field_type: float
    si_unit: s
    semantics: day_length
  - name: orbit_days
    label: Orbit Days
    field_type: float
    si_unit: day
    semantics: days_per_year
  - name: obliquity
    label: Obliquity
    field_type: float
    si_unit: deg
    semantics: axial_tilt
  - name: lat_ref
    label: Reference Latitude
    field_type: float
    si_unit: deg
    semantics: reference_latitude
  - name: cycle_table
    label: Cycle Table
    field_type: season_list
    semantics: seasons
    derived_by_rule: astro.seasonal_cycle
"""
    bus.execute(RegisterArchetypeCommand(world_id=world_id, yaml_content=custom_sky_yaml))

    # Registering a DIFFERENT singleton archetype claiming 'days_per_year' is rejected (single-authority)
    conflicting_singleton_yaml = """
archetype_id: duplicate_calendar
kind: singleton
display_name: Duplicate Calendar
instance_fields:
  - name: year_len
    label: Year Len
    field_type: float
    si_unit: day
    semantics: days_per_year
"""
    with pytest.raises((ConflictError, ValidationError), match="days_per_year"):
        bus.execute(
            RegisterArchetypeCommand(world_id=world_id, yaml_content=conflicting_singleton_yaml)
        )

    # Authoring orbital_sky derives cycle_table and drives WorldClock CalendarReadout!
    bus.execute(
        UpsertSingletonInstanceCommand(
            world_id=world_id,
            archetype_id="orbital_sky",
            properties={
                "spin_sec": 72000.0,
                "orbit_days": 300.0,
                "obliquity": 20.0,
                "lat_ref": 35.0,
            },
        )
    )
    sing = repo.find_singleton_instance(world_id, "orbital_sky")
    assert sing is not None
    assert sing.properties["cycle_table"].epistemic_state == EpistemicState.DERIVED
    cal = repo.get_calendar_readout(world_id)
    assert cal.epistemic_state == EpistemicState.DERIVED
    assert cal.active_season_id == "spring"
