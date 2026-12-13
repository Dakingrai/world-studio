"""Milestone 3 Step 1 unit tests: extended SI units, closed v2 settlement/kinship semantics,
planar polygon area, and world-declared technology power-source enforcement.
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

MATERIAL_YAML = """
archetype_id: building_material
kind: standalone_definition
display_name: Construction Material
roles: [construction_material]
definition_fields:
  - name: durability_yr
    label: Material Durability
    field_type: float
    si_unit: yr
    semantics: material_durability_years
    min_value: 0.5
    required: true
"""

EQUIPMENT_YAML = """
archetype_id: equipment_catalog
kind: standalone_definition
display_name: Tools & Vehicles
roles: [tool_or_vehicle]
definition_fields:
  - name: drive_mode
    label: Power Source
    field_type: string
    semantics: power_source
    required: true
  - name: work_mult
    label: Cultivation Speed Multiplier
    field_type: float
    si_unit: "1"
    semantics: cultivation_speed_multiplier
    min_value: 0.1
  - name: cart_capacity_kg
    label: Haul Capacity
    field_type: float
    si_unit: kg
    display_unit: t
    semantics: haul_capacity_mass
    min_value: 0.0
"""

INHABITANT_YAML = """
archetype_id: villager_person
kind: entity_pair
display_name: Villager
roles: [inhabitant]
geometry:
  allowed_geometry_types: [Point]
  geometry_required: true
allowed_relationships:
  - member_of_household
  - parent_of
  - partner_of
  - kin_of
  - enrolled_at
  - teaches_at
definition_fields:
  - name: maturity_yr
    label: Adulthood Age
    field_type: float
    si_unit: yr
    semantics: adulthood_age
    min_value: 1.0
    required: true
  - name: student_ages
    label: School Age Range
    field_type: range_float
    si_unit: yr
    semantics: school_age_range
    min_value: 0.0
    required: true
  - name: adult_ration
    label: Adult Daily Ration
    field_type: float
    si_unit: kg/day
    display_unit: g/day
    semantics: adult_daily_ration
    min_value: 0.01
    required: true
  - name: child_ration
    label: Child Daily Ration
    field_type: float
    si_unit: kg/day
    display_unit: g/day
    semantics: child_daily_ration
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
  - name: stage
    label: Life Stage
    field_type: enum
    enum_values: [child, adult]
    semantics: life_stage
  - name: nutrition
    label: Nutrition Level
    field_type: float
    si_unit: "1"
    semantics: nutrition_level
    min_value: 0.0
    max_value: 1.0
  - name: energy
    label: Energy Level
    field_type: float
    si_unit: "1"
    semantics: energy_level
    min_value: 0.0
    max_value: 1.0
  - name: study_time_s
    label: Education Progress
    field_type: float
    si_unit: s
    display_unit: hr
    semantics: education_progress
    min_value: 0.0
  - name: activity
    label: Current Activity
    field_type: string
    semantics: current_activity
"""

HOUSEHOLD_YAML = """
archetype_id: domestic_household
kind: instance_only
display_name: Household
roles: [household]
geometry:
  allowed_geometry_types: [Point, Polygon]
  geometry_required: false
allowed_relationships:
  - occupies_shelter
  - tends_field
  - uses_storage
instance_fields:
  - name: pantry_capacity_kg
    label: Household Pantry Capacity
    field_type: float
    si_unit: kg
    semantics: storage_capacity_mass
  - name: pantry_food_kg
    label: Household Food Stock
    field_type: float
    si_unit: kg
    semantics: food_stock_mass
  - name: spoilage_per_day
    label: Spoilage Rate
    field_type: float
    si_unit: 1/day
    display_unit: "%/day"
    semantics: storage_spoilage_rate
  - name: tools_and_carts
    label: Household Equipment
    field_type: json
    semantics: equipment_inventory
"""

SHELTER_YAML = """
archetype_id: village_shelter
kind: entity_pair
display_name: Shelter
roles: [shelter]
geometry:
  allowed_geometry_types: [Point, Polygon]
  geometry_required: true
definition_fields:
  - name: material_slug
    label: Primary Material
    field_type: string
    semantics: primary_material
    required: true
  - name: max_occupants
    label: Shelter Capacity
    field_type: int
    semantics: shelter_capacity
    min_value: 1
    required: true
instance_fields:
  - name: condition
    label: Structural Condition
    field_type: float
    si_unit: "1"
    semantics: structural_condition
    min_value: 0.0
    max_value: 1.0
"""

STORAGE_YAML = """
archetype_id: village_granary
kind: instance_only
display_name: Granary
roles: [storage_structure]
geometry:
  allowed_geometry_types: [Point, Polygon]
  geometry_required: true
instance_fields:
  - name: material_slug
    label: Primary Material
    field_type: string
    semantics: primary_material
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
  - name: condition
    label: Structural Condition
    field_type: float
    si_unit: "1"
    semantics: structural_condition
"""

SCHOOL_YAML = """
archetype_id: village_school
kind: instance_only
display_name: Village School
roles: [education_building]
geometry:
  allowed_geometry_types: [Point, Polygon]
  geometry_required: true
instance_fields:
  - name: material_slug
    label: Primary Material
    field_type: string
    semantics: primary_material
  - name: max_students
    label: Student Capacity
    field_type: int
    semantics: student_capacity
    min_value: 1
    required: true
  - name: lesson_seconds
    label: Daily Instruction Duration
    field_type: float
    si_unit: s
    display_unit: hr
    semantics: daily_instruction_duration
    min_value: 0.0
    required: true
  - name: condition
    label: Structural Condition
    field_type: float
    si_unit: "1"
    semantics: structural_condition
"""

FIELD_YAML = """
archetype_id: agricultural_field
kind: entity_pair
display_name: Cultivated Field
roles: [cultivated_field]
geometry:
  allowed_geometry_types: [Polygon]
  geometry_required: true
definition_fields:
  - name: maturation_d
    label: Maturation Days
    field_type: float
    si_unit: day
    semantics: crop_maturation_days
    min_value: 1.0
    required: true
  - name: yield_per_area
    label: Base Yield
    field_type: float
    si_unit: kg/m^2
    display_unit: kg/ha
    semantics: crop_base_yield
    min_value: 0.0
    required: true
  - name: moisture_window
    label: Crop Moisture Window
    field_type: range_float
    si_unit: "1"
    semantics: crop_moisture_range
    required: true
  - name: temp_window
    label: Crop Temperature Window
    field_type: range_float
    si_unit: K
    display_unit: C
    semantics: crop_temperature_range
    required: true
instance_fields:
  - name: growth_prog
    label: Crop Growth Progress
    field_type: float
    si_unit: "1"
    semantics: crop_growth_progress
    min_value: 0.0
    max_value: 1.0
  - name: health
    label: Crop Health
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

    # World-local orbital year 'yr'
    assert units.is_canonical_si_unit("yr")
    assert units.to_si(16.0, "yr", "yr") == pytest.approx(16.0)

    # Mass: t <-> kg
    assert units.to_si(2.5, "t", "kg") == pytest.approx(2500.0)
    assert units.from_si(1500.0, "kg", "t") == pytest.approx(1.5)

    # Area yield: kg/m^2 <-> kg/ha, t/ha
    assert units.is_canonical_si_unit("kg/m^2")
    assert units.to_si(3500.0, "kg/ha", "kg/m^2") == pytest.approx(0.35)
    assert units.to_si(3.5, "t/ha", "kg/m^2") == pytest.approx(0.35)
    assert units.from_si(0.42, "kg/m^2", "kg/ha") == pytest.approx(4200.0)

    # Daily rations: kg/day <-> g/day
    assert units.is_canonical_si_unit("kg/day")
    assert units.to_si(850.0, "g/day", "kg/day") == pytest.approx(0.85)
    assert units.from_si(0.60, "kg/day", "g/day") == pytest.approx(600.0)

    # Decay / spoilage rates: 1/day <-> %/day, 1/yr <-> %/yr
    assert units.is_canonical_si_unit("1/day")
    assert units.is_canonical_si_unit("1/yr")
    assert units.to_si(0.2, "%/day", "1/day") == pytest.approx(0.002)
    assert units.to_si(5.0, "%/yr", "1/yr") == pytest.approx(0.05)


def test_planar_polygon_area_m2_with_negative_coords_and_interior_hole() -> None:
    # 40m x 25m field straddling negative coordinates -> 1,000 m^2, minus a 10m x 10m pond hole -> 900 m^2
    poly = PlanarGeometry(
        geometry_type=GeometryType.POLYGON,
        coordinates=[
            [[-20.0, -10.0], [20.0, -10.0], [20.0, 15.0], [-20.0, 15.0], [-20.0, -10.0]],
            [[-5.0, -5.0], [5.0, -5.0], [5.0, 5.0], [-5.0, 5.0], [-5.0, -5.0]],
        ],
    )
    assert spatial_geom.polygon_area_m2(poly) == pytest.approx(900.0)


def test_technology_capabilities_are_world_content_not_hardcoded_engine_enums(
    tmp_path: Path,
) -> None:
    db = Database(tmp_path / "tech_worlds.sqlite3")
    initialize_database(db)
    bus = CommandBus(db)

    # World A: Pre-industrial tropical village tech fundamental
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

    # Permitted pre-industrial equipment succeeds
    bus.execute(
        CreateDefinitionCommand(
            world_id=w_pre,
            archetype_id="equipment_catalog",
            name="Iron Hoe",
            properties={"drive_mode": "manual", "work_mult": 1.35, "cart_capacity_kg": 0.0},
        )
    )
    bus.execute(
        CreateDefinitionCommand(
            world_id=w_pre,
            archetype_id="equipment_catalog",
            name="Wooden Oxcart",
            properties={"drive_mode": "animal_draft", "work_mult": 1.0, "cart_capacity_kg": 400.0},
        )
    )
    bus.execute(
        CreateDefinitionCommand(
            world_id=w_pre,
            archetype_id="equipment_catalog",
            name="Water-Driven Grain Mill",
            properties={"drive_mode": "mechanical", "work_mult": 1.6, "cart_capacity_kg": 0.0},
        )
    )

    # Motor vehicle or electrical equipment is REJECTED by World A's declared technology fundamental!
    with pytest.raises(ValidationError, match="permitted_power_sources"):
        bus.execute(
            CreateDefinitionCommand(
                world_id=w_pre,
                archetype_id="equipment_catalog",
                name="Diesel Tractor",
                properties={"drive_mode": "internal_combustion", "work_mult": 8.0},
            )
        )
    with pytest.raises(ValidationError, match="permitted_power_sources"):
        bus.execute(
            CreateDefinitionCommand(
                world_id=w_pre,
                archetype_id="equipment_catalog",
                name="Electric Thresher",
                properties={"drive_mode": "electric", "work_mult": 5.0},
            )
        )

    # World B: A different world declaring ["manual", "electric"] accepts "electric" with ZERO engine edits!
    w_elec = str(bus.execute(CreateWorldCommand(name="electrified_world")).data["world_id"])
    for yml in (TECH_SINGLETON_YAML, EQUIPMENT_YAML):
        bus.execute(RegisterArchetypeCommand(world_id=w_elec, yaml_content=yml))
    bus.execute(
        UpsertSingletonInstanceCommand(
            world_id=w_elec,
            archetype_id="technology_era",
            properties={"allowed_power_modes": ["manual", "electric"]},
        )
    )
    elec_res = bus.execute(
        CreateDefinitionCommand(
            world_id=w_elec,
            archetype_id="equipment_catalog",
            name="Electric Thresher",
            properties={"drive_mode": "electric", "work_mult": 5.0},
        )
    )
    assert elec_res.data["definition_version"] == 1


def test_register_all_m3_archetypes_and_validate_household_and_kinship_relationships(
    tmp_path: Path,
) -> None:
    db = Database(tmp_path / "m3_kinship.sqlite3")
    initialize_database(db)
    bus = CommandBus(db)
    repo = ReadRepository(db)
    world_id = str(bus.execute(CreateWorldCommand(name="settlement_kinship_test")).data["world_id"])

    for yml in (
        TECH_SINGLETON_YAML,
        MATERIAL_YAML,
        EQUIPMENT_YAML,
        INHABITANT_YAML,
        HOUSEHOLD_YAML,
        SHELTER_YAML,
        STORAGE_YAML,
        SCHOOL_YAML,
        FIELD_YAML,
    ):
        bus.execute(RegisterArchetypeCommand(world_id=world_id, yaml_content=yml))

    bus.execute(
        CreateDefinitionCommand(
            world_id=world_id,
            archetype_id="building_material",
            name="Timber Wood",
            slug="timber_wood",
            properties={"durability_yr": 25.0},
        )
    )
    shelter_def = str(
        bus.execute(
            CreateDefinitionCommand(
                world_id=world_id,
                archetype_id="village_shelter",
                name="Timber Dwelling",
                properties={"material_slug": "timber_wood", "max_occupants": 6},
            )
        ).data["definition_id"]
    )
    people_def = str(
        bus.execute(
            CreateDefinitionCommand(
                world_id=world_id,
                archetype_id="villager_person",
                name="Human Villager",
                properties={
                    "maturity_yr": 16.0,
                    "student_ages": {"min": 5.0, "max": 16.0},
                    "adult_ration": {"value": 800.0, "unit": "g/day"},
                    "child_ration": {"value": 500.0, "unit": "g/day"},
                },
            )
        ).data["definition_id"]
    )
    crop_def = str(
        bus.execute(
            CreateDefinitionCommand(
                world_id=world_id,
                archetype_id="agricultural_field",
                name="River Paddy Rice",
                properties={
                    "maturation_d": 110.0,
                    "yield_per_area": {"value": 3800.0, "unit": "kg/ha"},
                    "moisture_window": {"min": 0.40, "max": 0.98},
                    "temp_window": {"min": 291.15, "max": 309.15},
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
                properties={
                    "pantry_capacity_kg": 300.0,
                    "pantry_food_kg": 120.0,
                    "spoilage_per_day": {"value": 0.1, "unit": "%/day"},
                    "tools_and_carts": {"iron-hoe": 2, "wooden-oxcart": 1},
                },
            )
        ).data["instance_id"]
    )
    shelter_id = str(
        bus.execute(
            CreateInstanceCommand(
                world_id=world_id,
                definition_id=shelter_def,
                name="Riverbend Timber House",
                properties={"condition": 1.0},
                geometry=PlanarGeometry.point(24.0, 32.0),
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
                    "material_slug": "cut_stone",
                    "capacity_kg": {"value": 8.0, "unit": "t"},
                    "stored_food_kg": 1500.0,
                    "condition": 1.0,
                },
                geometry=PlanarGeometry.point(30.0, 40.0),
            )
        ).data["instance_id"]
    )
    school_id = str(
        bus.execute(
            CreateInstanceCommand(
                world_id=world_id,
                archetype_id="village_school",
                name="Riverfront Schoolhouse",
                properties={
                    "material_slug": "timber_wood",
                    "max_students": 12,
                    "lesson_seconds": {"value": 4.0, "unit": "hr"},
                    "condition": 1.0,
                },
                geometry=PlanarGeometry.point(40.0, 45.0),
            )
        ).data["instance_id"]
    )
    field_id = str(
        bus.execute(
            CreateInstanceCommand(
                world_id=world_id,
                definition_id=crop_def,
                name="South Terrace Paddy",
                properties={"growth_prog": 0.0, "health": 1.0, "harvest_ready_kg": 0.0},
                geometry=PlanarGeometry(
                    geometry_type=GeometryType.POLYGON,
                    coordinates=[[[10.0, 10.0], [50.0, 10.0], [50.0, 30.0], [10.0, 30.0], [10.0, 10.0]]],
                ),
            )
        ).data["instance_id"]
    )

    parent_a = str(
        bus.execute(
            CreateInstanceCommand(
                world_id=world_id,
                definition_id=people_def,
                name="Ama",
                properties={"age_yr": 34.0, "stage": "adult", "nutrition": 1.0, "energy": 1.0},
                geometry=PlanarGeometry.point(25.0, 32.0),
            )
        ).data["instance_id"]
    )
    parent_b = str(
        bus.execute(
            CreateInstanceCommand(
                world_id=world_id,
                definition_id=people_def,
                name="Bako",
                properties={"age_yr": 36.0, "stage": "adult", "nutrition": 1.0, "energy": 1.0},
                geometry=PlanarGeometry.point(25.0, 33.0),
            )
        ).data["instance_id"]
    )
    child_c = str(
        bus.execute(
            CreateInstanceCommand(
                world_id=world_id,
                definition_id=people_def,
                name="Tala",
                properties={
                    "age_yr": 9.0,
                    "stage": "child",
                    "nutrition": 1.0,
                    "energy": 1.0,
                    "study_time_s": 0.0,
                },
                geometry=PlanarGeometry.point(24.5, 32.5),
            )
        ).data["instance_id"]
    )

    # Valid household, kinship, building, field, storage, and school relationships
    for rel_type, src, tgt in [
        ("member_of_household", parent_a, hh_id),
        ("member_of_household", parent_b, hh_id),
        ("member_of_household", child_c, hh_id),
        ("partner_of", parent_a, parent_b),
        ("parent_of", parent_a, child_c),
        ("parent_of", parent_b, child_c),
        ("occupies_shelter", hh_id, shelter_id),
        ("tends_field", hh_id, field_id),
        ("uses_storage", hh_id, granary_id),
        ("teaches_at", parent_a, school_id),
        ("enrolled_at", child_c, school_id),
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
    assert len(repo.list_relationships(world_id)) == 11

    # Self-parenting and directed parent_of cycles MUST be rejected!
    with pytest.raises(ValidationError, match="parent_of"):
        bus.execute(
            CreateRelationshipCommand(
                world_id=world_id,
                rel_type="parent_of",
                source_kind="instance",
                source_id=parent_a,
                target_kind="instance",
                target_id=parent_a,
            )
        )
    with pytest.raises(ValidationError, match="cycle"):
        bus.execute(
            CreateRelationshipCommand(
                world_id=world_id,
                rel_type="parent_of",
                source_kind="instance",
                source_id=child_c,
                target_kind="instance",
                target_id=parent_a,
            )
        )

    # Role mismatch on settlement relationship MUST be rejected (e.g., enrolling a shelter at school)
    with pytest.raises(ValidationError, match="enrolled_at"):
        bus.execute(
            CreateRelationshipCommand(
                world_id=world_id,
                rel_type="enrolled_at",
                source_kind="instance",
                source_id=shelter_id,
                target_kind="instance",
                target_id=school_id,
            )
        )
