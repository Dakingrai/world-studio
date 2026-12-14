"""Milestone 3 Step 1 unit tests (ADR-005): extended SI units, planar polygon area,
minimal mechanism roles/semantics, unified HABITAT_SPECIES plant/crop biology,
non-blocking author capability exceptions, and descriptive village concepts.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from world_studio.core.commands.bus import CommandBus
from world_studio.core.commands.models import (
    CreateDefinitionCommand,
    CreateInstanceCommand,
    CreateRelationshipCommand,
    CreateWorldCommand,
    RegisterArchetypeCommand,
    UpsertSingletonInstanceCommand,
)
from world_studio.core.errors import ValidationError
from world_studio.core.types import GeometryType, PlanarGeometry
from world_studio.persistence.db import Database
from world_studio.persistence.queries import ReadRepository
from world_studio.persistence.schema import initialize_database
from world_studio.schemas_entities import semantics, units
from world_studio.spatial import geometry as spatial_geom

TECH_SINGLETON_YAML = """
archetype_id: technology_era
kind: singleton
display_name: World Technology Capabilities
instance_fields:
  - name: allowed_power_modes
    label: Permitted Power Sources
    field_type: json
    semantics: permitted_power_sources
"""

# Descriptive catalog archetype (zero engine ArchetypeRole or FieldSemantic needed!)
MATERIAL_YAML = """
archetype_id: building_material
kind: standalone_definition
display_name: Construction Material
definition_fields:
  - name: durability_yr
    label: Typical Lifespan
    field_type: float
    si_unit: yr
    min_value: 0.5
    required: true
  - name: notes_summary
    label: Craft Notes
    field_type: string
"""

# Equipment catalog (power_source requires zero special role — works on tools, carts, mills!)
EQUIPMENT_YAML = """
archetype_id: equipment_catalog
kind: entity_pair
display_name: Tools & Vehicles
geometry:
  allowed_geometry_types: [Point]
  geometry_required: false
definition_fields:
  - name: drive_mode
    label: Power Source
    field_type: string
    semantics: power_source
    required: true
  - name: cart_capacity_kg
    label: Descriptive Haul Capacity
    field_type: float
    si_unit: kg
    display_unit: t
    min_value: 0.0
"""

# Inhabitant archetype: continuous age + daily_food_need (zero binary child/adult enum in engine!)
INHABITANT_YAML = """
archetype_id: villager_person
kind: entity_pair
display_name: Villager
roles: [inhabitant]
geometry:
  allowed_geometry_types: [Point]
  geometry_required: true
relationships:
  - name: member_of
    semantics: member_of
  - name: cultivates
    semantics: cultivates
  - name: uses_storage
    semantics: uses_storage
  - name: uses_tool
    semantics: uses_tool
  - name: parent_of
  - name: partner_of
  - name: kin_of
  - name: lives_in
  - name: teaches_at
  - name: attends
definition_fields:
  - name: default_food_need
    label: Baseline Daily Food Need
    field_type: float
    si_unit: kg/day
    display_unit: g/day
    semantics: daily_food_need
    min_value: 0.01
    required: true
instance_fields:
  - name: age_yr
    label: Age
    field_type: float
    si_unit: yr
    semantics: inhabitant_age
    min_value: 0.0
    required: true
  - name: custom_food_need
    label: Individual Daily Food Need
    field_type: float
    si_unit: kg/day
    display_unit: g/day
    required: false
  - name: social_role_note
    label: Descriptive Social Role
    field_type: string
"""

# Household: pure persistent social group (zero hardcoded HOUSEHOLD engine role!)
HOUSEHOLD_YAML = """
archetype_id: domestic_household
kind: instance_only
display_name: Household
relationships:
  - name: cultivates
    semantics: cultivates
  - name: uses_storage
    semantics: uses_storage
  - name: uses_tool
    semantics: uses_tool
  - name: lives_in
instance_fields:
  - name: motto
    label: Household Notes
    field_type: string
"""

# Village building: houses AND schoolhouse share a clean descriptive spatial building archetype!
BUILDING_YAML = """
archetype_id: village_building
kind: entity_pair
display_name: Village Building
geometry:
  allowed_geometry_types: [Point, Polygon]
  geometry_required: true
definition_fields:
  - name: primary_material
    label: Primary Material
    field_type: string
    required: true
  - name: purpose
    label: Building Purpose
    field_type: string
instance_fields:
  - name: capacity_people
    label: Typical Occupancy
    field_type: int
    min_value: 0
"""

# Storage container: fundamental STORAGE role (usable on a granary, cellar, or household pantry!)
STORAGE_YAML = """
archetype_id: village_granary
kind: instance_only
display_name: Granary
roles: [storage]
geometry:
  allowed_geometry_types: [Point, Polygon]
  geometry_required: false
instance_fields:
  - name: capacity_kg
    label: Granary Capacity
    field_type: float
    si_unit: kg
    display_unit: t
    semantics: storage_capacity_mass
    required: true
  - name: stored_food_kg
    label: Stored Food
    field_type: float
    si_unit: kg
    semantics: food_stock_mass
    required: true
  - name: spoilage_per_day
    label: Daily Spoilage Rate
    field_type: float
    si_unit: 1/day
    display_unit: "%/day"
    semantics: storage_spoilage_rate
"""

# Unified plant/crop archetype: reuses HABITAT_SPECIES & habitat_* biological tolerances!
PLANT_AND_CROP_YAML = """
archetype_id: cultivated_plant
kind: entity_pair
display_name: Cultivated Plant Stand
roles: [habitat_species]
geometry:
  allowed_geometry_types: [Point, Polygon]
  geometry_required: true
definition_fields:
  - name: moisture_window
    label: Moisture Tolerance
    field_type: range_float
    si_unit: "1"
    semantics: habitat_moisture_range
    required: true
  - name: temp_window
    label: Temperature Tolerance
    field_type: range_float
    si_unit: K
    display_unit: C
    semantics: habitat_temperature_range
    required: true
  - name: min_grow_days
    label: Minimum Growing Season
    field_type: float
    si_unit: day
    semantics: habitat_growing_days_min
  - name: maturation_d
    label: Maturation Days
    field_type: float
    si_unit: day
    semantics: crop_maturation_days
    min_value: 1.0
  - name: yield_per_area
    label: Base Yield
    field_type: float
    si_unit: kg/m^2
    display_unit: kg/ha
    semantics: crop_base_yield
    min_value: 0.0
instance_fields:
  - name: local_suitability
    label: Habitat Suitability
    field_type: float
    si_unit: "1"
    semantics: habitat_suitability
    derived_by_rule: eco.plant_instance_check
  - name: growth_prog
    label: Growth Progress
    field_type: float
    si_unit: "1"
    semantics: crop_growth_progress
    min_value: 0.0
    max_value: 1.0
  - name: health
    label: Plant Health
    field_type: float
    si_unit: "1"
    semantics: crop_health
    min_value: 0.0
    max_value: 1.0
  - name: harvest_ready_kg
    label: Harvestable Yield Mass
    field_type: float
    si_unit: kg
    semantics: harvestable_yield_mass
    min_value: 0.0
"""


def test_extended_si_units_orbital_years_rates_area_yield_and_daily_rations() -> None:
    assert semantics.SCHEMA_SEMANTICS_VERSION == 2
    assert {r.value for r in semantics.ArchetypeRole} == {
        "surface_water",
        "habitat_species",
        "inhabitant",
        "storage",
    }
    assert {r.value for r in semantics.RelationshipSemantic} == {
        "member_of",
        "cultivates",
        "uses_storage",
        "uses_tool",
    }
    assert "water_channel_width" not in {s.value for s in semantics.FieldSemantic}

    assert units.is_canonical_si_unit("yr")
    assert units.to_si(16.0, "yr", "yr") == pytest.approx(16.0)
    assert units.to_si(2.5, "t", "kg") == pytest.approx(2500.0)
    assert units.from_si(1500.0, "kg", "t") == pytest.approx(1.5)
    assert units.to_si(3500.0, "kg/ha", "kg/m^2") == pytest.approx(0.35)
    assert units.to_si(3.5, "t/ha", "kg/m^2") == pytest.approx(0.35)
    assert units.from_si(0.42, "kg/m^2", "kg/ha") == pytest.approx(4200.0)
    assert units.to_si(850.0, "g/day", "kg/day") == pytest.approx(0.85)
    assert units.from_si(0.60, "kg/day", "g/day") == pytest.approx(600.0)
    assert units.to_si(0.2, "%/day", "1/day") == pytest.approx(0.002)
    assert units.to_si(5.0, "%/yr", "1/yr") == pytest.approx(0.05)


def test_planar_polygon_area_m2_with_negative_coords_and_interior_hole() -> None:
    poly = PlanarGeometry(
        geometry_type=GeometryType.POLYGON,
        coordinates=[
            [[-20.0, -10.0], [20.0, -10.0], [20.0, 15.0], [-20.0, 15.0], [-20.0, -10.0]],
            [[-5.0, -5.0], [5.0, -5.0], [5.0, 5.0], [-5.0, 5.0], [-5.0, -5.0]],
        ],
    )
    assert spatial_geom.polygon_area_m2(poly) == pytest.approx(900.0)


def test_capability_power_sources_do_not_block_author_relics_or_exceptions(
    tmp_path: Path,
) -> None:
    """ADR-005 §2.1: Capability constraints warn on author state and enforce on simulation, never blocking author edits."""
    db = Database(tmp_path / "tech_capability.sqlite3")
    initialize_database(db)
    bus = CommandBus(db)
    repo = ReadRepository(db)

    w_pre = str(bus.execute(CreateWorldCommand(name="pre_industrial_world")).data["world_id"])
    for yml in (TECH_SINGLETON_YAML, EQUIPMENT_YAML):
        bus.execute(RegisterArchetypeCommand(world_id=w_pre, yaml_content=yml))

    bus.execute(
        UpsertSingletonInstanceCommand(
            world_id=w_pre,
            archetype_id="technology_era",
            properties={"allowed_power_modes": ["manual", "animal_draft", "mechanical"]},
        )
    )

    # Standard pre-industrial tools & carts
    bus.execute(
        CreateDefinitionCommand(
            world_id=w_pre,
            archetype_id="equipment_catalog",
            name="Iron Hoe",
            properties={"drive_mode": "manual", "cart_capacity_kg": 0.0},
        )
    )
    bus.execute(
        CreateDefinitionCommand(
            world_id=w_pre,
            archetype_id="equipment_catalog",
            name="Wooden Oxcart",
            properties={"drive_mode": "animal_draft", "cart_capacity_kg": 400.0},
        )
    )

    # Authoring an anomalous relic or experimental prototype ("electric") MUST NOT raise ValidationError!
    relic_def = bus.execute(
        CreateDefinitionCommand(
            world_id=w_pre,
            archetype_id="equipment_catalog",
            name="Ancient Electric Beacon",
            properties={"drive_mode": "electric", "cart_capacity_kg": 0.0},
        )
    )
    assert relic_def.data["definition_version"] == 1
    relic_inst = bus.execute(
        CreateInstanceCommand(
            world_id=w_pre,
            definition_id=str(relic_def.data["definition_id"]),
            name="Sunken Beacon Relic",
            geometry=PlanarGeometry.point(12.0, -8.0),
        )
    )
    assert relic_inst.data["instance_id"] != ""

    # Instead of blocking the author, a non-blocking CAPABILITY_POWER_SOURCE_MISMATCH warning is surfaced!
    warns = repo.list_consistency_warnings(w_pre)
    assert len(warns) == 1
    assert warns[0]["code"] == "CAPABILITY_POWER_SOURCE_MISMATCH"
    assert warns[0]["details"]["power_source"] == "electric"

    # Advancing the world's technology singleton to include "electric" automatically clears the warning!
    bus.execute(
        UpsertSingletonInstanceCommand(
            world_id=w_pre,
            archetype_id="technology_era",
            properties={"allowed_power_modes": ["manual", "animal_draft", "mechanical", "electric"]},
        )
    )
    assert repo.list_consistency_warnings(w_pre) == []


def test_unified_plant_crop_semantics_and_descriptive_village_concepts(
    tmp_path: Path,
) -> None:
    db = Database(tmp_path / "m3_mechanisms_vocab.sqlite3")
    initialize_database(db)
    bus = CommandBus(db)
    repo = ReadRepository(db)
    world_id = str(bus.execute(CreateWorldCommand(name="village_concepts_test")).data["world_id"])

    for yml in (
        TECH_SINGLETON_YAML,
        MATERIAL_YAML,
        EQUIPMENT_YAML,
        INHABITANT_YAML,
        HOUSEHOLD_YAML,
        BUILDING_YAML,
        STORAGE_YAML,
        PLANT_AND_CROP_YAML,
    ):
        bus.execute(RegisterArchetypeCommand(world_id=world_id, yaml_content=yml))

    bus.execute(
        CreateDefinitionCommand(
            world_id=world_id,
            archetype_id="building_material",
            name="Timber Wood",
            slug="timber_wood",
            properties={"durability_yr": 25.0, "notes_summary": "River-seasoned hardwood"},
        )
    )
    house_def = str(
        bus.execute(
            CreateDefinitionCommand(
                world_id=world_id,
                archetype_id="village_building",
                name="Timber Dwelling",
                properties={"primary_material": "timber_wood", "purpose": "house"},
            )
        ).data["definition_id"]
    )
    school_def = str(
        bus.execute(
            CreateDefinitionCommand(
                world_id=world_id,
                archetype_id="village_building",
                name="Timber Schoolhouse",
                properties={"primary_material": "timber_wood", "purpose": "school"},
            )
        ).data["definition_id"]
    )
    adult_def = str(
        bus.execute(
            CreateDefinitionCommand(
                world_id=world_id,
                archetype_id="villager_person",
                name="Adult Villager",
                properties={"default_food_need": {"value": 800.0, "unit": "g/day"}},
            )
        ).data["definition_id"]
    )
    child_def = str(
        bus.execute(
            CreateDefinitionCommand(
                world_id=world_id,
                archetype_id="villager_person",
                name="Young Villager",
                properties={"default_food_need": {"value": 500.0, "unit": "g/day"}},
            )
        ).data["definition_id"]
    )
    rice_def = str(
        bus.execute(
            CreateDefinitionCommand(
                world_id=world_id,
                archetype_id="cultivated_plant",
                name="River Paddy Rice",
                properties={
                    "moisture_window": {"min": 0.40, "max": 0.98},
                    "temp_window": {"min": 291.15, "max": 309.15},
                    "min_grow_days": 110.0,
                    "maturation_d": 110.0,
                    "yield_per_area": {"value": 3800.0, "unit": "kg/ha"},
                },
            )
        ).data["definition_id"]
    )

    hh_id = str(
        bus.execute(
            CreateInstanceCommand(
                world_id=world_id,
                archetype_id="domestic_household",
                name="Riverbend Household",
                properties={"motto": "By water and grain"},
            )
        ).data["instance_id"]
    )
    house_id = str(
        bus.execute(
            CreateInstanceCommand(
                world_id=world_id,
                definition_id=house_def,
                name="Riverbend House",
                properties={"capacity_people": 6},
                geometry=PlanarGeometry.point(24.0, 32.0),
            )
        ).data["instance_id"]
    )
    school_id = str(
        bus.execute(
            CreateInstanceCommand(
                world_id=world_id,
                definition_id=school_def,
                name="Riverfront Schoolhouse",
                properties={"capacity_people": 12},
                geometry=PlanarGeometry.point(40.0, 45.0),
            )
        ).data["instance_id"]
    )
    granary_id = str(
        bus.execute(
            CreateInstanceCommand(
                world_id=world_id,
                archetype_id="village_granary",
                name="Communal Stone Granary",
                properties={
                    "capacity_kg": {"value": 8.0, "unit": "t"},
                    "stored_food_kg": 1500.0,
                    "spoilage_per_day": {"value": 0.05, "unit": "%/day"},
                },
                geometry=PlanarGeometry.point(30.0, 40.0),
            )
        ).data["instance_id"]
    )
    field_id = str(
        bus.execute(
            CreateInstanceCommand(
                world_id=world_id,
                definition_id=rice_def,
                name="South Terrace Paddy",
                properties={"growth_prog": 0.0, "health": 1.0, "harvest_ready_kg": 0.0},
                geometry=PlanarGeometry(
                    geometry_type=GeometryType.POLYGON,
                    coordinates=[
                        [[10.0, 10.0], [50.0, 10.0], [50.0, 30.0], [10.0, 30.0], [10.0, 10.0]]
                    ],
                ),
            )
        ).data["instance_id"]
    )

    ama_id = str(
        bus.execute(
            CreateInstanceCommand(
                world_id=world_id,
                definition_id=adult_def,
                name="Ama",
                properties={"age_yr": 34.0, "social_role_note": "farmer and teacher"},
                geometry=PlanarGeometry.point(25.0, 32.0),
            )
        ).data["instance_id"]
    )
    tala_id = str(
        bus.execute(
            CreateInstanceCommand(
                world_id=world_id,
                definition_id=child_def,
                name="Tala",
                properties={"age_yr": 9.0, "social_role_note": "student"},
                geometry=PlanarGeometry.point(24.5, 32.5),
            )
        ).data["instance_id"]
    )

    for rel_type, src, tgt in [
        ("member_of", ama_id, hh_id),
        ("member_of", tala_id, hh_id),
        ("parent_of", ama_id, tala_id),
        ("lives_in", hh_id, house_id),
        ("cultivates", hh_id, field_id),
        ("uses_storage", hh_id, granary_id),
        ("teaches_at", ama_id, school_id),
        ("attends", tala_id, school_id),
    ]:
        bus.execute(
            CreateRelationshipCommand(
                world_id=world_id,
                rel_type=rel_type,
                source_kind="instance",
                source_id=src,
                target_kind="instance",
                target_id=tgt,
            )
        )
    assert len(repo.list_relationships(world_id)) == 8

    # Structural reference check still blocks dangling IDs AND undeclared outgoing relationship types!
    with pytest.raises(ValidationError, match="does not exist"):
        bus.execute(
            CreateRelationshipCommand(
                world_id=world_id,
                rel_type="member_of",
                source_kind="instance",
                source_id=ama_id,
                target_kind="instance",
                target_id="missing_group",
            )
        )
    with pytest.raises(ValidationError, match="declared outgoing relationships"):
        bus.execute(
            CreateRelationshipCommand(
                world_id=world_id,
                rel_type="undeclared_typo_edge",
                source_kind="instance",
                source_id=ama_id,
                target_kind="instance",
                target_id=hh_id,
            )
        )
