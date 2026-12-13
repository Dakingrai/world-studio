"""Closed, versioned ArchetypeRole, FieldSemantic, and Relationship Role vocabularies (v2)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Literal

SCHEMA_SEMANTICS_VERSION = 2

PlacementKind = Literal["definition_fields", "instance_fields"]
_DEF_ONLY: frozenset[PlacementKind] = frozenset({"definition_fields"})
_INST_ONLY: frozenset[PlacementKind] = frozenset({"instance_fields"})
_DEF_OR_INST: frozenset[PlacementKind] = frozenset({"definition_fields", "instance_fields"})


class ArchetypeRole(StrEnum):
    """Closed vocabulary of simulation roles an Archetype YAML may declare."""

    # M2 environmental & ecological roles
    SURFACE_WATER = "surface_water"
    HABITAT_SPECIES = "habitat_species"

    # M3 settlement, demography, kinship, agriculture, school & equipment roles
    INHABITANT = "inhabitant"
    HOUSEHOLD = "household"
    SHELTER = "shelter"
    STORAGE_STRUCTURE = "storage_structure"
    CULTIVATED_FIELD = "cultivated_field"
    EDUCATION_BUILDING = "education_building"
    TOOL_OR_VEHICLE = "tool_or_vehicle"
    CONSTRUCTION_MATERIAL = "construction_material"


class FieldSemantic(StrEnum):
    """Closed, typed vocabulary of simulation semantics a FieldSpec may declare."""

    # Planetary / astronomical / calendar singleton fundamentals
    DAY_LENGTH = "day_length"
    DAYS_PER_YEAR = "days_per_year"
    AXIAL_TILT = "axial_tilt"
    REFERENCE_LATITUDE = "reference_latitude"
    SEASONS = "seasons"

    # Regional climate & world technology singleton fundamentals
    MEAN_ANNUAL_RAINFALL = "mean_annual_rainfall"
    SEASONAL_RAINFALL_AMPLITUDE = "seasonal_rainfall_amplitude"
    WET_SEASON_PEAK_DAY = "wet_season_peak_day"
    MEAN_ANNUAL_TEMP = "mean_annual_temp"
    SEASONAL_TEMP_AMPLITUDE = "seasonal_temp_amplitude"
    LAPSE_RATE = "lapse_rate"
    PERMITTED_POWER_SOURCES = "permitted_power_sources"

    # Surface-water spatial feature attributes
    WATER_CHANNEL_WIDTH = "water_channel_width"

    # Plant / habitat species definition requirements & derived instance suitability
    HABITAT_MOISTURE_RANGE = "habitat_moisture_range"
    HABITAT_GROWING_DAYS_RANGE = "habitat_growing_days_range"
    HABITAT_GROWING_DAYS_MIN = "habitat_growing_days_min"
    HABITAT_ELEVATION_RANGE = "habitat_elevation_range"
    HABITAT_TEMPERATURE_RANGE = "habitat_temperature_range"
    HABITAT_SUITABILITY = "habitat_suitability"

    # M3 Inhabitant demography, needs & education (requires role inhabitant)
    ADULTHOOD_AGE = "adulthood_age"
    SCHOOL_AGE_RANGE = "school_age_range"
    ADULT_DAILY_RATION = "adult_daily_ration"
    CHILD_DAILY_RATION = "child_daily_ration"
    INHABITANT_AGE = "inhabitant_age"
    LIFE_STAGE = "life_stage"
    NUTRITION_LEVEL = "nutrition_level"
    ENERGY_LEVEL = "energy_level"
    EDUCATION_PROGRESS = "education_progress"
    CURRENT_ACTIVITY = "current_activity"

    # M3 Households, shelters, storage, materials & school buildings
    MATERIAL_DURABILITY_YEARS = "material_durability_years"
    PRIMARY_MATERIAL = "primary_material"
    SHELTER_CAPACITY = "shelter_capacity"
    STUDENT_CAPACITY = "student_capacity"
    DAILY_INSTRUCTION_DURATION = "daily_instruction_duration"
    STRUCTURAL_CONDITION = "structural_condition"
    STORAGE_CAPACITY_MASS = "storage_capacity_mass"
    STORAGE_SPOILAGE_RATE = "storage_spoilage_rate"
    FOOD_STOCK_MASS = "food_stock_mass"
    EQUIPMENT_INVENTORY = "equipment_inventory"

    # M3 Cultivated fields & crops (requires role cultivated_field)
    CROP_MATURATION_DAYS = "crop_maturation_days"
    CROP_BASE_YIELD = "crop_base_yield"
    CROP_MOISTURE_RANGE = "crop_moisture_range"
    CROP_TEMPERATURE_RANGE = "crop_temperature_range"
    CROP_GROWTH_PROGRESS = "crop_growth_progress"
    CROP_HEALTH = "crop_health"
    HARVESTABLE_YIELD_MASS = "harvestable_yield_mass"

    # M3 Equipment, tools & vehicles (requires role tool_or_vehicle; validated per world)
    POWER_SOURCE = "power_source"
    CULTIVATION_SPEED_MULTIPLIER = "cultivation_speed_multiplier"
    HAUL_CAPACITY_MASS = "haul_capacity_mass"


@dataclass(frozen=True)
class RoleContract:
    role: ArchetypeRole
    allowed_kinds: frozenset[str]
    requires_geometry: bool
    required_any_definition_semantics: frozenset[FieldSemantic] = frozenset()


@dataclass(frozen=True)
class FieldSemanticContract:
    semantic: FieldSemantic
    expected_field_types: frozenset[str]
    expected_si_unit: str | None
    allowed_placements: frozenset[PlacementKind]
    allowed_kinds: frozenset[str]
    required_roles: frozenset[ArchetypeRole] = frozenset()
    requires_derived: bool = False
    min_si_value: float | None = None
    max_si_value: float | None = None


ROLE_CONTRACTS: dict[ArchetypeRole, RoleContract] = {
    ArchetypeRole.SURFACE_WATER: RoleContract(
        role=ArchetypeRole.SURFACE_WATER,
        allowed_kinds=frozenset({"instance_only", "entity_pair"}),
        requires_geometry=True,
    ),
    ArchetypeRole.HABITAT_SPECIES: RoleContract(
        role=ArchetypeRole.HABITAT_SPECIES,
        allowed_kinds=frozenset({"entity_pair"}),
        requires_geometry=True,
        required_any_definition_semantics=frozenset(
            {
                FieldSemantic.HABITAT_MOISTURE_RANGE,
                FieldSemantic.HABITAT_GROWING_DAYS_RANGE,
                FieldSemantic.HABITAT_GROWING_DAYS_MIN,
            }
        ),
    ),
    ArchetypeRole.INHABITANT: RoleContract(
        role=ArchetypeRole.INHABITANT,
        allowed_kinds=frozenset({"entity_pair", "instance_only"}),
        requires_geometry=True,
    ),
    ArchetypeRole.HOUSEHOLD: RoleContract(
        role=ArchetypeRole.HOUSEHOLD,
        allowed_kinds=frozenset({"instance_only", "entity_pair"}),
        requires_geometry=False,
    ),
    ArchetypeRole.SHELTER: RoleContract(
        role=ArchetypeRole.SHELTER,
        allowed_kinds=frozenset({"entity_pair", "instance_only"}),
        requires_geometry=True,
    ),
    ArchetypeRole.STORAGE_STRUCTURE: RoleContract(
        role=ArchetypeRole.STORAGE_STRUCTURE,
        allowed_kinds=frozenset({"entity_pair", "instance_only"}),
        requires_geometry=True,
    ),
    ArchetypeRole.CULTIVATED_FIELD: RoleContract(
        role=ArchetypeRole.CULTIVATED_FIELD,
        allowed_kinds=frozenset({"entity_pair"}),
        requires_geometry=True,
        required_any_definition_semantics=frozenset(
            {
                FieldSemantic.CROP_MATURATION_DAYS,
                FieldSemantic.CROP_BASE_YIELD,
            }
        ),
    ),
    ArchetypeRole.EDUCATION_BUILDING: RoleContract(
        role=ArchetypeRole.EDUCATION_BUILDING,
        allowed_kinds=frozenset({"entity_pair", "instance_only"}),
        requires_geometry=True,
    ),
    ArchetypeRole.TOOL_OR_VEHICLE: RoleContract(
        role=ArchetypeRole.TOOL_OR_VEHICLE,
        allowed_kinds=frozenset({"standalone_definition", "entity_pair"}),
        requires_geometry=False,
    ),
    ArchetypeRole.CONSTRUCTION_MATERIAL: RoleContract(
        role=ArchetypeRole.CONSTRUCTION_MATERIAL,
        allowed_kinds=frozenset({"standalone_definition"}),
        requires_geometry=False,
    ),
}

_BUILDING_ROLES = frozenset(
    {
        ArchetypeRole.SHELTER,
        ArchetypeRole.STORAGE_STRUCTURE,
        ArchetypeRole.EDUCATION_BUILDING,
    }
)
_STORAGE_OR_HOUSEHOLD_ROLES = frozenset(
    {
        ArchetypeRole.STORAGE_STRUCTURE,
        ArchetypeRole.HOUSEHOLD,
    }
)

FIELD_SEMANTIC_CONTRACTS: dict[FieldSemantic, FieldSemanticContract] = {
    # --- Singleton Fundamentals ---
    FieldSemantic.DAY_LENGTH: FieldSemanticContract(
        semantic=FieldSemantic.DAY_LENGTH,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="s",
        allowed_placements=_INST_ONLY,
        allowed_kinds=frozenset({"singleton"}),
        min_si_value=1e-6,
    ),
    FieldSemantic.DAYS_PER_YEAR: FieldSemanticContract(
        semantic=FieldSemantic.DAYS_PER_YEAR,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="day",
        allowed_placements=_INST_ONLY,
        allowed_kinds=frozenset({"singleton"}),
        min_si_value=1e-6,
    ),
    FieldSemantic.AXIAL_TILT: FieldSemanticContract(
        semantic=FieldSemantic.AXIAL_TILT,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="deg",
        allowed_placements=_INST_ONLY,
        allowed_kinds=frozenset({"singleton"}),
        min_si_value=-90.0,
        max_si_value=90.0,
    ),
    FieldSemantic.REFERENCE_LATITUDE: FieldSemanticContract(
        semantic=FieldSemantic.REFERENCE_LATITUDE,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="deg",
        allowed_placements=_INST_ONLY,
        allowed_kinds=frozenset({"singleton"}),
        min_si_value=-90.0,
        max_si_value=90.0,
    ),
    FieldSemantic.SEASONS: FieldSemanticContract(
        semantic=FieldSemantic.SEASONS,
        expected_field_types=frozenset({"season_list"}),
        expected_si_unit=None,
        allowed_placements=_INST_ONLY,
        allowed_kinds=frozenset({"singleton"}),
    ),
    FieldSemantic.MEAN_ANNUAL_RAINFALL: FieldSemanticContract(
        semantic=FieldSemantic.MEAN_ANNUAL_RAINFALL,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="m",
        allowed_placements=_INST_ONLY,
        allowed_kinds=frozenset({"singleton"}),
        min_si_value=0.0,
    ),
    FieldSemantic.SEASONAL_RAINFALL_AMPLITUDE: FieldSemanticContract(
        semantic=FieldSemantic.SEASONAL_RAINFALL_AMPLITUDE,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="1",
        allowed_placements=_INST_ONLY,
        allowed_kinds=frozenset({"singleton"}),
        min_si_value=0.0,
        max_si_value=1.0,
    ),
    FieldSemantic.WET_SEASON_PEAK_DAY: FieldSemanticContract(
        semantic=FieldSemantic.WET_SEASON_PEAK_DAY,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="day",
        allowed_placements=_INST_ONLY,
        allowed_kinds=frozenset({"singleton"}),
        min_si_value=0.0,
    ),
    FieldSemantic.MEAN_ANNUAL_TEMP: FieldSemanticContract(
        semantic=FieldSemantic.MEAN_ANNUAL_TEMP,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="K",
        allowed_placements=_INST_ONLY,
        allowed_kinds=frozenset({"singleton"}),
        min_si_value=0.0,
    ),
    FieldSemantic.SEASONAL_TEMP_AMPLITUDE: FieldSemanticContract(
        semantic=FieldSemantic.SEASONAL_TEMP_AMPLITUDE,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="dK",
        allowed_placements=_INST_ONLY,
        allowed_kinds=frozenset({"singleton"}),
        min_si_value=0.0,
    ),
    FieldSemantic.LAPSE_RATE: FieldSemanticContract(
        semantic=FieldSemantic.LAPSE_RATE,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="K/m",
        allowed_placements=_INST_ONLY,
        allowed_kinds=frozenset({"singleton"}),
    ),
    FieldSemantic.PERMITTED_POWER_SOURCES: FieldSemanticContract(
        semantic=FieldSemantic.PERMITTED_POWER_SOURCES,
        expected_field_types=frozenset({"json"}),
        expected_si_unit=None,
        allowed_placements=_INST_ONLY,
        allowed_kinds=frozenset({"singleton"}),
    ),
    # --- Surface Water ---
    FieldSemantic.WATER_CHANNEL_WIDTH: FieldSemanticContract(
        semantic=FieldSemantic.WATER_CHANNEL_WIDTH,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="m",
        allowed_placements=_INST_ONLY,
        allowed_kinds=frozenset({"instance_only", "entity_pair"}),
        required_roles=frozenset({ArchetypeRole.SURFACE_WATER}),
        min_si_value=0.0,
    ),
    # --- Habitat Species ---
    FieldSemantic.HABITAT_MOISTURE_RANGE: FieldSemanticContract(
        semantic=FieldSemantic.HABITAT_MOISTURE_RANGE,
        expected_field_types=frozenset({"range_float"}),
        expected_si_unit="1",
        allowed_placements=_DEF_ONLY,
        allowed_kinds=frozenset({"entity_pair"}),
        required_roles=frozenset({ArchetypeRole.HABITAT_SPECIES}),
    ),
    FieldSemantic.HABITAT_GROWING_DAYS_RANGE: FieldSemanticContract(
        semantic=FieldSemantic.HABITAT_GROWING_DAYS_RANGE,
        expected_field_types=frozenset({"range_float"}),
        expected_si_unit="day",
        allowed_placements=_DEF_ONLY,
        allowed_kinds=frozenset({"entity_pair"}),
        required_roles=frozenset({ArchetypeRole.HABITAT_SPECIES}),
    ),
    FieldSemantic.HABITAT_GROWING_DAYS_MIN: FieldSemanticContract(
        semantic=FieldSemantic.HABITAT_GROWING_DAYS_MIN,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="day",
        allowed_placements=_DEF_ONLY,
        allowed_kinds=frozenset({"entity_pair"}),
        required_roles=frozenset({ArchetypeRole.HABITAT_SPECIES}),
        min_si_value=0.0,
    ),
    FieldSemantic.HABITAT_ELEVATION_RANGE: FieldSemanticContract(
        semantic=FieldSemantic.HABITAT_ELEVATION_RANGE,
        expected_field_types=frozenset({"range_float"}),
        expected_si_unit="m",
        allowed_placements=_DEF_ONLY,
        allowed_kinds=frozenset({"entity_pair"}),
        required_roles=frozenset({ArchetypeRole.HABITAT_SPECIES}),
    ),
    FieldSemantic.HABITAT_TEMPERATURE_RANGE: FieldSemanticContract(
        semantic=FieldSemantic.HABITAT_TEMPERATURE_RANGE,
        expected_field_types=frozenset({"range_float"}),
        expected_si_unit="K",
        allowed_placements=_DEF_ONLY,
        allowed_kinds=frozenset({"entity_pair"}),
        required_roles=frozenset({ArchetypeRole.HABITAT_SPECIES}),
    ),
    FieldSemantic.HABITAT_SUITABILITY: FieldSemanticContract(
        semantic=FieldSemantic.HABITAT_SUITABILITY,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="1",
        allowed_placements=_INST_ONLY,
        allowed_kinds=frozenset({"entity_pair"}),
        required_roles=frozenset({ArchetypeRole.HABITAT_SPECIES}),
        requires_derived=True,
    ),
    # --- M3 Inhabitant Demography, Needs & Education ---
    FieldSemantic.ADULTHOOD_AGE: FieldSemanticContract(
        semantic=FieldSemantic.ADULTHOOD_AGE,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="yr",
        allowed_placements=_DEF_OR_INST,
        allowed_kinds=frozenset({"entity_pair", "instance_only"}),
        required_roles=frozenset({ArchetypeRole.INHABITANT}),
        min_si_value=0.0,
    ),
    FieldSemantic.SCHOOL_AGE_RANGE: FieldSemanticContract(
        semantic=FieldSemantic.SCHOOL_AGE_RANGE,
        expected_field_types=frozenset({"range_float"}),
        expected_si_unit="yr",
        allowed_placements=_DEF_OR_INST,
        allowed_kinds=frozenset({"entity_pair", "instance_only"}),
        required_roles=frozenset({ArchetypeRole.INHABITANT}),
    ),
    FieldSemantic.ADULT_DAILY_RATION: FieldSemanticContract(
        semantic=FieldSemantic.ADULT_DAILY_RATION,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="kg/day",
        allowed_placements=_DEF_OR_INST,
        allowed_kinds=frozenset({"entity_pair", "instance_only"}),
        required_roles=frozenset({ArchetypeRole.INHABITANT}),
        min_si_value=0.0,
    ),
    FieldSemantic.CHILD_DAILY_RATION: FieldSemanticContract(
        semantic=FieldSemantic.CHILD_DAILY_RATION,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="kg/day",
        allowed_placements=_DEF_OR_INST,
        allowed_kinds=frozenset({"entity_pair", "instance_only"}),
        required_roles=frozenset({ArchetypeRole.INHABITANT}),
        min_si_value=0.0,
    ),
    FieldSemantic.INHABITANT_AGE: FieldSemanticContract(
        semantic=FieldSemantic.INHABITANT_AGE,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="yr",
        allowed_placements=_INST_ONLY,
        allowed_kinds=frozenset({"entity_pair", "instance_only"}),
        required_roles=frozenset({ArchetypeRole.INHABITANT}),
        min_si_value=0.0,
    ),
    FieldSemantic.LIFE_STAGE: FieldSemanticContract(
        semantic=FieldSemantic.LIFE_STAGE,
        expected_field_types=frozenset({"enum", "string"}),
        expected_si_unit=None,
        allowed_placements=_INST_ONLY,
        allowed_kinds=frozenset({"entity_pair", "instance_only"}),
        required_roles=frozenset({ArchetypeRole.INHABITANT}),
    ),
    FieldSemantic.NUTRITION_LEVEL: FieldSemanticContract(
        semantic=FieldSemantic.NUTRITION_LEVEL,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="1",
        allowed_placements=_INST_ONLY,
        allowed_kinds=frozenset({"entity_pair", "instance_only"}),
        required_roles=frozenset({ArchetypeRole.INHABITANT}),
        min_si_value=0.0,
        max_si_value=1.0,
    ),
    FieldSemantic.ENERGY_LEVEL: FieldSemanticContract(
        semantic=FieldSemantic.ENERGY_LEVEL,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="1",
        allowed_placements=_INST_ONLY,
        allowed_kinds=frozenset({"entity_pair", "instance_only"}),
        required_roles=frozenset({ArchetypeRole.INHABITANT}),
        min_si_value=0.0,
        max_si_value=1.0,
    ),
    FieldSemantic.EDUCATION_PROGRESS: FieldSemanticContract(
        semantic=FieldSemantic.EDUCATION_PROGRESS,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="s",
        allowed_placements=_INST_ONLY,
        allowed_kinds=frozenset({"entity_pair", "instance_only"}),
        required_roles=frozenset({ArchetypeRole.INHABITANT}),
        min_si_value=0.0,
    ),
    FieldSemantic.CURRENT_ACTIVITY: FieldSemanticContract(
        semantic=FieldSemantic.CURRENT_ACTIVITY,
        expected_field_types=frozenset({"string"}),
        expected_si_unit=None,
        allowed_placements=_INST_ONLY,
        allowed_kinds=frozenset({"entity_pair", "instance_only"}),
        required_roles=frozenset({ArchetypeRole.INHABITANT}),
    ),
    # --- M3 Households, Shelters, Storage, Materials & School ---
    FieldSemantic.MATERIAL_DURABILITY_YEARS: FieldSemanticContract(
        semantic=FieldSemantic.MATERIAL_DURABILITY_YEARS,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="yr",
        allowed_placements=_DEF_ONLY,
        allowed_kinds=frozenset({"standalone_definition"}),
        required_roles=frozenset({ArchetypeRole.CONSTRUCTION_MATERIAL}),
        min_si_value=1e-6,
    ),
    FieldSemantic.PRIMARY_MATERIAL: FieldSemanticContract(
        semantic=FieldSemantic.PRIMARY_MATERIAL,
        expected_field_types=frozenset({"string"}),
        expected_si_unit=None,
        allowed_placements=_DEF_OR_INST,
        allowed_kinds=frozenset({"entity_pair", "instance_only"}),
        required_roles=_BUILDING_ROLES,
    ),
    FieldSemantic.SHELTER_CAPACITY: FieldSemanticContract(
        semantic=FieldSemantic.SHELTER_CAPACITY,
        expected_field_types=frozenset({"int"}),
        expected_si_unit=None,
        allowed_placements=_DEF_OR_INST,
        allowed_kinds=frozenset({"entity_pair", "instance_only"}),
        required_roles=frozenset({ArchetypeRole.SHELTER}),
        min_si_value=0.0,
    ),
    FieldSemantic.STUDENT_CAPACITY: FieldSemanticContract(
        semantic=FieldSemantic.STUDENT_CAPACITY,
        expected_field_types=frozenset({"int"}),
        expected_si_unit=None,
        allowed_placements=_DEF_OR_INST,
        allowed_kinds=frozenset({"entity_pair", "instance_only"}),
        required_roles=frozenset({ArchetypeRole.EDUCATION_BUILDING}),
        min_si_value=0.0,
    ),
    FieldSemantic.DAILY_INSTRUCTION_DURATION: FieldSemanticContract(
        semantic=FieldSemantic.DAILY_INSTRUCTION_DURATION,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="s",
        allowed_placements=_DEF_OR_INST,
        allowed_kinds=frozenset({"entity_pair", "instance_only"}),
        required_roles=frozenset({ArchetypeRole.EDUCATION_BUILDING}),
        min_si_value=0.0,
    ),
    FieldSemantic.STRUCTURAL_CONDITION: FieldSemanticContract(
        semantic=FieldSemantic.STRUCTURAL_CONDITION,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="1",
        allowed_placements=_INST_ONLY,
        allowed_kinds=frozenset({"entity_pair", "instance_only"}),
        required_roles=_BUILDING_ROLES,
        min_si_value=0.0,
        max_si_value=1.0,
    ),
    FieldSemantic.STORAGE_CAPACITY_MASS: FieldSemanticContract(
        semantic=FieldSemantic.STORAGE_CAPACITY_MASS,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="kg",
        allowed_placements=_DEF_OR_INST,
        allowed_kinds=frozenset({"entity_pair", "instance_only"}),
        required_roles=_STORAGE_OR_HOUSEHOLD_ROLES,
        min_si_value=0.0,
    ),
    FieldSemantic.STORAGE_SPOILAGE_RATE: FieldSemanticContract(
        semantic=FieldSemantic.STORAGE_SPOILAGE_RATE,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="1/day",
        allowed_placements=_DEF_OR_INST,
        allowed_kinds=frozenset({"entity_pair", "instance_only"}),
        required_roles=_STORAGE_OR_HOUSEHOLD_ROLES,
        min_si_value=0.0,
        max_si_value=1.0,
    ),
    FieldSemantic.FOOD_STOCK_MASS: FieldSemanticContract(
        semantic=FieldSemantic.FOOD_STOCK_MASS,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="kg",
        allowed_placements=_INST_ONLY,
        allowed_kinds=frozenset({"entity_pair", "instance_only"}),
        required_roles=_STORAGE_OR_HOUSEHOLD_ROLES,
        min_si_value=0.0,
    ),
    FieldSemantic.EQUIPMENT_INVENTORY: FieldSemanticContract(
        semantic=FieldSemantic.EQUIPMENT_INVENTORY,
        expected_field_types=frozenset({"json"}),
        expected_si_unit=None,
        allowed_placements=_INST_ONLY,
        allowed_kinds=frozenset({"entity_pair", "instance_only"}),
        required_roles=_STORAGE_OR_HOUSEHOLD_ROLES,
    ),
    # --- M3 Cultivated Fields & Crops ---
    FieldSemantic.CROP_MATURATION_DAYS: FieldSemanticContract(
        semantic=FieldSemantic.CROP_MATURATION_DAYS,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="day",
        allowed_placements=_DEF_ONLY,
        allowed_kinds=frozenset({"entity_pair"}),
        required_roles=frozenset({ArchetypeRole.CULTIVATED_FIELD}),
        min_si_value=1e-6,
    ),
    FieldSemantic.CROP_BASE_YIELD: FieldSemanticContract(
        semantic=FieldSemantic.CROP_BASE_YIELD,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="kg/m^2",
        allowed_placements=_DEF_ONLY,
        allowed_kinds=frozenset({"entity_pair"}),
        required_roles=frozenset({ArchetypeRole.CULTIVATED_FIELD}),
        min_si_value=0.0,
    ),
    FieldSemantic.CROP_MOISTURE_RANGE: FieldSemanticContract(
        semantic=FieldSemantic.CROP_MOISTURE_RANGE,
        expected_field_types=frozenset({"range_float"}),
        expected_si_unit="1",
        allowed_placements=_DEF_ONLY,
        allowed_kinds=frozenset({"entity_pair"}),
        required_roles=frozenset({ArchetypeRole.CULTIVATED_FIELD}),
    ),
    FieldSemantic.CROP_TEMPERATURE_RANGE: FieldSemanticContract(
        semantic=FieldSemantic.CROP_TEMPERATURE_RANGE,
        expected_field_types=frozenset({"range_float"}),
        expected_si_unit="K",
        allowed_placements=_DEF_ONLY,
        allowed_kinds=frozenset({"entity_pair"}),
        required_roles=frozenset({ArchetypeRole.CULTIVATED_FIELD}),
    ),
    FieldSemantic.CROP_GROWTH_PROGRESS: FieldSemanticContract(
        semantic=FieldSemantic.CROP_GROWTH_PROGRESS,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="1",
        allowed_placements=_INST_ONLY,
        allowed_kinds=frozenset({"entity_pair"}),
        required_roles=frozenset({ArchetypeRole.CULTIVATED_FIELD}),
        min_si_value=0.0,
        max_si_value=1.0,
    ),
    FieldSemantic.CROP_HEALTH: FieldSemanticContract(
        semantic=FieldSemantic.CROP_HEALTH,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="1",
        allowed_placements=_INST_ONLY,
        allowed_kinds=frozenset({"entity_pair"}),
        required_roles=frozenset({ArchetypeRole.CULTIVATED_FIELD}),
        min_si_value=0.0,
        max_si_value=1.0,
    ),
    FieldSemantic.HARVESTABLE_YIELD_MASS: FieldSemanticContract(
        semantic=FieldSemantic.HARVESTABLE_YIELD_MASS,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="kg",
        allowed_placements=_INST_ONLY,
        allowed_kinds=frozenset({"entity_pair"}),
        required_roles=frozenset({ArchetypeRole.CULTIVATED_FIELD}),
        min_si_value=0.0,
    ),
    # --- M3 Equipment, Tools & Vehicles ---
    FieldSemantic.POWER_SOURCE: FieldSemanticContract(
        semantic=FieldSemantic.POWER_SOURCE,
        expected_field_types=frozenset({"string", "enum"}),
        expected_si_unit=None,
        allowed_placements=_DEF_OR_INST,
        allowed_kinds=frozenset({"standalone_definition", "entity_pair"}),
        required_roles=frozenset({ArchetypeRole.TOOL_OR_VEHICLE}),
    ),
    FieldSemantic.CULTIVATION_SPEED_MULTIPLIER: FieldSemanticContract(
        semantic=FieldSemantic.CULTIVATION_SPEED_MULTIPLIER,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="1",
        allowed_placements=_DEF_OR_INST,
        allowed_kinds=frozenset({"standalone_definition", "entity_pair"}),
        required_roles=frozenset({ArchetypeRole.TOOL_OR_VEHICLE}),
        min_si_value=0.0,
    ),
    FieldSemantic.HAUL_CAPACITY_MASS: FieldSemanticContract(
        semantic=FieldSemantic.HAUL_CAPACITY_MASS,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="kg",
        allowed_placements=_DEF_OR_INST,
        allowed_kinds=frozenset({"standalone_definition", "entity_pair"}),
        required_roles=frozenset({ArchetypeRole.TOOL_OR_VEHICLE}),
        min_si_value=0.0,
    ),
}

# Closed role endpoint contracts for M3 household, kinship, building, field, storage, and school relationships
SETTLEMENT_RELATIONSHIP_ROLE_CONTRACTS: dict[str, tuple[ArchetypeRole, ArchetypeRole]] = {
    "member_of_household": (ArchetypeRole.INHABITANT, ArchetypeRole.HOUSEHOLD),
    "parent_of": (ArchetypeRole.INHABITANT, ArchetypeRole.INHABITANT),
    "partner_of": (ArchetypeRole.INHABITANT, ArchetypeRole.INHABITANT),
    "kin_of": (ArchetypeRole.INHABITANT, ArchetypeRole.INHABITANT),
    "occupies_shelter": (ArchetypeRole.HOUSEHOLD, ArchetypeRole.SHELTER),
    "tends_field": (ArchetypeRole.HOUSEHOLD, ArchetypeRole.CULTIVATED_FIELD),
    "uses_storage": (ArchetypeRole.HOUSEHOLD, ArchetypeRole.STORAGE_STRUCTURE),
    "enrolled_at": (ArchetypeRole.INHABITANT, ArchetypeRole.EDUCATION_BUILDING),
    "teaches_at": (ArchetypeRole.INHABITANT, ArchetypeRole.EDUCATION_BUILDING),
}
