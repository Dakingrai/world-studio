"""Closed, versioned ArchetypeRole and FieldSemantic vocabularies (v2 — ADR-005 slimmed)."""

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
    """Closed vocabulary of fundamental simulation roles an Archetype YAML may declare."""

    # M2 environmental & ecological roles (unified wild + cultivated plant biology)
    SURFACE_WATER = "surface_water"
    HABITAT_SPECIES = "habitat_species"

    # M3 minimal mechanism roles (ADR-005: mechanisms, not institutions)
    INHABITANT = "inhabitant"
    STORAGE = "storage"


class FieldSemantic(StrEnum):
    """Closed, typed vocabulary of simulation semantics consumed by active engine mechanisms."""

    # Planetary / astronomical / calendar singleton fundamentals
    DAY_LENGTH = "day_length"
    DAYS_PER_YEAR = "days_per_year"
    AXIAL_TILT = "axial_tilt"
    REFERENCE_LATITUDE = "reference_latitude"
    SEASONS = "seasons"

    # Regional climate & world capability singleton fundamentals
    MEAN_ANNUAL_RAINFALL = "mean_annual_rainfall"
    SEASONAL_RAINFALL_AMPLITUDE = "seasonal_rainfall_amplitude"
    WET_SEASON_PEAK_DAY = "wet_season_peak_day"
    MEAN_ANNUAL_TEMP = "mean_annual_temp"
    SEASONAL_TEMP_AMPLITUDE = "seasonal_temp_amplitude"
    LAPSE_RATE = "lapse_rate"
    PERMITTED_POWER_SOURCES = "permitted_power_sources"

    # Unified plant species biology, suitability & optional crop growth/yield (requires habitat_species)
    HABITAT_MOISTURE_RANGE = "habitat_moisture_range"
    HABITAT_GROWING_DAYS_RANGE = "habitat_growing_days_range"
    HABITAT_GROWING_DAYS_MIN = "habitat_growing_days_min"
    HABITAT_ELEVATION_RANGE = "habitat_elevation_range"
    HABITAT_TEMPERATURE_RANGE = "habitat_temperature_range"
    HABITAT_SUITABILITY = "habitat_suitability"
    CROP_MATURATION_DAYS = "crop_maturation_days"
    CROP_BASE_YIELD = "crop_base_yield"
    CROP_GROWTH_PROGRESS = "crop_growth_progress"
    CROP_HEALTH = "crop_health"
    HARVESTABLE_YIELD_MASS = "harvestable_yield_mass"

    # M3 Inhabitant continuous aging & metabolic food need (requires inhabitant)
    INHABITANT_AGE = "inhabitant_age"
    DAILY_FOOD_NEED = "daily_food_need"

    # M3 Storage container capacity, passive spoilage & bulk food stock (requires storage)
    STORAGE_CAPACITY_MASS = "storage_capacity_mass"
    STORAGE_SPOILAGE_RATE = "storage_spoilage_rate"
    FOOD_STOCK_MASS = "food_stock_mass"

    # M3 Capability power mode on any equipment, vehicle, or machine definition/instance
    POWER_SOURCE = "power_source"


class RelationshipSemantic(StrEnum):
    """Closed, typed vocabulary of relationship semantics consumed by active engine mechanisms."""

    MEMBER_OF = "member_of"
    CULTIVATES = "cultivates"
    USES_STORAGE = "uses_storage"
    USES_TOOL = "uses_tool"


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
                FieldSemantic.HABITAT_TEMPERATURE_RANGE,
                FieldSemantic.CROP_MATURATION_DAYS,
            }
        ),
    ),
    ArchetypeRole.INHABITANT: RoleContract(
        role=ArchetypeRole.INHABITANT,
        allowed_kinds=frozenset({"entity_pair", "instance_only"}),
        requires_geometry=True,
    ),
    ArchetypeRole.STORAGE: RoleContract(
        role=ArchetypeRole.STORAGE,
        allowed_kinds=frozenset({"entity_pair", "instance_only"}),
        requires_geometry=False,
    ),
}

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
    # --- Unified Plant Species Biology & Optional Crop Growth/Yield ---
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
    FieldSemantic.CROP_MATURATION_DAYS: FieldSemanticContract(
        semantic=FieldSemantic.CROP_MATURATION_DAYS,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="day",
        allowed_placements=_DEF_ONLY,
        allowed_kinds=frozenset({"entity_pair"}),
        required_roles=frozenset({ArchetypeRole.HABITAT_SPECIES}),
        min_si_value=1e-6,
    ),
    FieldSemantic.CROP_BASE_YIELD: FieldSemanticContract(
        semantic=FieldSemantic.CROP_BASE_YIELD,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="kg/m^2",
        allowed_placements=_DEF_ONLY,
        allowed_kinds=frozenset({"entity_pair"}),
        required_roles=frozenset({ArchetypeRole.HABITAT_SPECIES}),
        min_si_value=0.0,
    ),
    FieldSemantic.CROP_GROWTH_PROGRESS: FieldSemanticContract(
        semantic=FieldSemantic.CROP_GROWTH_PROGRESS,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="1",
        allowed_placements=_INST_ONLY,
        allowed_kinds=frozenset({"entity_pair"}),
        required_roles=frozenset({ArchetypeRole.HABITAT_SPECIES}),
        min_si_value=0.0,
        max_si_value=1.0,
    ),
    FieldSemantic.CROP_HEALTH: FieldSemanticContract(
        semantic=FieldSemantic.CROP_HEALTH,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="1",
        allowed_placements=_INST_ONLY,
        allowed_kinds=frozenset({"entity_pair"}),
        required_roles=frozenset({ArchetypeRole.HABITAT_SPECIES}),
        min_si_value=0.0,
        max_si_value=1.0,
    ),
    FieldSemantic.HARVESTABLE_YIELD_MASS: FieldSemanticContract(
        semantic=FieldSemantic.HARVESTABLE_YIELD_MASS,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="kg",
        allowed_placements=_INST_ONLY,
        allowed_kinds=frozenset({"entity_pair"}),
        required_roles=frozenset({ArchetypeRole.HABITAT_SPECIES}),
        min_si_value=0.0,
    ),
    # --- M3 Inhabitant Continuous Aging & Daily Food Need ---
    FieldSemantic.INHABITANT_AGE: FieldSemanticContract(
        semantic=FieldSemantic.INHABITANT_AGE,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="yr",
        allowed_placements=_INST_ONLY,
        allowed_kinds=frozenset({"entity_pair", "instance_only"}),
        required_roles=frozenset({ArchetypeRole.INHABITANT}),
        min_si_value=0.0,
    ),
    FieldSemantic.DAILY_FOOD_NEED: FieldSemanticContract(
        semantic=FieldSemantic.DAILY_FOOD_NEED,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="kg/day",
        allowed_placements=_DEF_OR_INST,
        allowed_kinds=frozenset({"entity_pair", "instance_only"}),
        required_roles=frozenset({ArchetypeRole.INHABITANT}),
        min_si_value=0.0,
    ),
    # --- M3 Storage Stock, Capacity & Passive Spoilage ---
    FieldSemantic.STORAGE_CAPACITY_MASS: FieldSemanticContract(
        semantic=FieldSemantic.STORAGE_CAPACITY_MASS,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="kg",
        allowed_placements=_DEF_OR_INST,
        allowed_kinds=frozenset({"entity_pair", "instance_only"}),
        required_roles=frozenset({ArchetypeRole.STORAGE}),
        min_si_value=0.0,
    ),
    FieldSemantic.STORAGE_SPOILAGE_RATE: FieldSemanticContract(
        semantic=FieldSemantic.STORAGE_SPOILAGE_RATE,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="1/day",
        allowed_placements=_DEF_OR_INST,
        allowed_kinds=frozenset({"entity_pair", "instance_only"}),
        required_roles=frozenset({ArchetypeRole.STORAGE}),
        min_si_value=0.0,
        max_si_value=1.0,
    ),
    FieldSemantic.FOOD_STOCK_MASS: FieldSemanticContract(
        semantic=FieldSemantic.FOOD_STOCK_MASS,
        expected_field_types=frozenset({"float"}),
        expected_si_unit="kg",
        allowed_placements=_INST_ONLY,
        allowed_kinds=frozenset({"entity_pair", "instance_only"}),
        required_roles=frozenset({ArchetypeRole.STORAGE}),
        min_si_value=0.0,
    ),
    # --- M3 Capability Power Mode (allowed on any non-singleton archetype) ---
    FieldSemantic.POWER_SOURCE: FieldSemanticContract(
        semantic=FieldSemantic.POWER_SOURCE,
        expected_field_types=frozenset({"string", "enum"}),
        expected_si_unit=None,
        allowed_placements=_DEF_OR_INST,
        allowed_kinds=frozenset({"standalone_definition", "entity_pair", "instance_only"}),
        required_roles=frozenset(),
    ),
}
