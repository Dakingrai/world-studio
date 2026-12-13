"""Closed, versioned ArchetypeRole and FieldSemantic vocabularies (v1)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Literal

SCHEMA_SEMANTICS_VERSION = 1


class ArchetypeRole(StrEnum):
    """Closed vocabulary of simulation roles an Archetype YAML may declare."""

    SURFACE_WATER = "surface_water"
    HABITAT_SPECIES = "habitat_species"


class FieldSemantic(StrEnum):
    """Closed, typed vocabulary of simulation semantics a FieldSpec may declare."""

    # Planetary / astronomical / calendar singleton fundamentals
    DAY_LENGTH = "day_length"
    DAYS_PER_YEAR = "days_per_year"
    AXIAL_TILT = "axial_tilt"
    REFERENCE_LATITUDE = "reference_latitude"
    SEASONS = "seasons"

    # Regional climate singleton fundamentals
    MEAN_ANNUAL_RAINFALL = "mean_annual_rainfall"
    SEASONAL_RAINFALL_AMPLITUDE = "seasonal_rainfall_amplitude"
    WET_SEASON_PEAK_DAY = "wet_season_peak_day"
    MEAN_ANNUAL_TEMP = "mean_annual_temp"
    SEASONAL_TEMP_AMPLITUDE = "seasonal_temp_amplitude"
    LAPSE_RATE = "lapse_rate"

    # Surface-water spatial feature attributes
    WATER_CHANNEL_WIDTH = "water_channel_width"

    # Plant / habitat species definition requirements & derived instance suitability
    HABITAT_MOISTURE_RANGE = "habitat_moisture_range"
    HABITAT_GROWING_DAYS_RANGE = "habitat_growing_days_range"
    HABITAT_GROWING_DAYS_MIN = "habitat_growing_days_min"
    HABITAT_ELEVATION_RANGE = "habitat_elevation_range"
    HABITAT_TEMPERATURE_RANGE = "habitat_temperature_range"
    HABITAT_SUITABILITY = "habitat_suitability"


@dataclass(frozen=True)
class RoleContract:
    role: ArchetypeRole
    allowed_kinds: frozenset[str]
    requires_geometry: bool
    required_any_definition_semantics: frozenset[FieldSemantic] = frozenset()


@dataclass(frozen=True)
class FieldSemanticContract:
    semantic: FieldSemantic
    expected_field_type: str
    expected_si_unit: str | None
    placement: Literal["definition_fields", "instance_fields"]
    allowed_kinds: frozenset[str]
    required_role: ArchetypeRole | None = None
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
}

FIELD_SEMANTIC_CONTRACTS: dict[FieldSemantic, FieldSemanticContract] = {
    FieldSemantic.DAY_LENGTH: FieldSemanticContract(
        semantic=FieldSemantic.DAY_LENGTH,
        expected_field_type="float",
        expected_si_unit="s",
        placement="instance_fields",
        allowed_kinds=frozenset({"singleton"}),
    ),
    FieldSemantic.DAYS_PER_YEAR: FieldSemanticContract(
        semantic=FieldSemantic.DAYS_PER_YEAR,
        expected_field_type="float",
        expected_si_unit="day",
        placement="instance_fields",
        allowed_kinds=frozenset({"singleton"}),
    ),
    FieldSemantic.AXIAL_TILT: FieldSemanticContract(
        semantic=FieldSemantic.AXIAL_TILT,
        expected_field_type="float",
        expected_si_unit="deg",
        placement="instance_fields",
        allowed_kinds=frozenset({"singleton"}),
    ),
    FieldSemantic.REFERENCE_LATITUDE: FieldSemanticContract(
        semantic=FieldSemantic.REFERENCE_LATITUDE,
        expected_field_type="float",
        expected_si_unit="deg",
        placement="instance_fields",
        allowed_kinds=frozenset({"singleton"}),
    ),
    FieldSemantic.SEASONS: FieldSemanticContract(
        semantic=FieldSemantic.SEASONS,
        expected_field_type="season_list",
        expected_si_unit=None,
        placement="instance_fields",
        allowed_kinds=frozenset({"singleton"}),
    ),
    FieldSemantic.MEAN_ANNUAL_RAINFALL: FieldSemanticContract(
        semantic=FieldSemantic.MEAN_ANNUAL_RAINFALL,
        expected_field_type="float",
        expected_si_unit="m",
        placement="instance_fields",
        allowed_kinds=frozenset({"singleton"}),
        min_si_value=0.0,
    ),
    FieldSemantic.SEASONAL_RAINFALL_AMPLITUDE: FieldSemanticContract(
        semantic=FieldSemantic.SEASONAL_RAINFALL_AMPLITUDE,
        expected_field_type="float",
        expected_si_unit="1",
        placement="instance_fields",
        allowed_kinds=frozenset({"singleton"}),
        min_si_value=0.0,
        max_si_value=1.0,
    ),
    FieldSemantic.WET_SEASON_PEAK_DAY: FieldSemanticContract(
        semantic=FieldSemantic.WET_SEASON_PEAK_DAY,
        expected_field_type="float",
        expected_si_unit="day",
        placement="instance_fields",
        allowed_kinds=frozenset({"singleton"}),
        min_si_value=0.0,
    ),
    FieldSemantic.MEAN_ANNUAL_TEMP: FieldSemanticContract(
        semantic=FieldSemantic.MEAN_ANNUAL_TEMP,
        expected_field_type="float",
        expected_si_unit="K",
        placement="instance_fields",
        allowed_kinds=frozenset({"singleton"}),
    ),
    FieldSemantic.SEASONAL_TEMP_AMPLITUDE: FieldSemanticContract(
        semantic=FieldSemantic.SEASONAL_TEMP_AMPLITUDE,
        expected_field_type="float",
        expected_si_unit="dK",
        placement="instance_fields",
        allowed_kinds=frozenset({"singleton"}),
    ),
    FieldSemantic.LAPSE_RATE: FieldSemanticContract(
        semantic=FieldSemantic.LAPSE_RATE,
        expected_field_type="float",
        expected_si_unit="K/m",
        placement="instance_fields",
        allowed_kinds=frozenset({"singleton"}),
    ),
    FieldSemantic.WATER_CHANNEL_WIDTH: FieldSemanticContract(
        semantic=FieldSemantic.WATER_CHANNEL_WIDTH,
        expected_field_type="float",
        expected_si_unit="m",
        placement="instance_fields",
        allowed_kinds=frozenset({"instance_only", "entity_pair"}),
        required_role=ArchetypeRole.SURFACE_WATER,
    ),
    FieldSemantic.HABITAT_MOISTURE_RANGE: FieldSemanticContract(
        semantic=FieldSemantic.HABITAT_MOISTURE_RANGE,
        expected_field_type="range_float",
        expected_si_unit="1",
        placement="definition_fields",
        allowed_kinds=frozenset({"entity_pair"}),
        required_role=ArchetypeRole.HABITAT_SPECIES,
    ),
    FieldSemantic.HABITAT_GROWING_DAYS_RANGE: FieldSemanticContract(
        semantic=FieldSemantic.HABITAT_GROWING_DAYS_RANGE,
        expected_field_type="range_float",
        expected_si_unit="day",
        placement="definition_fields",
        allowed_kinds=frozenset({"entity_pair"}),
        required_role=ArchetypeRole.HABITAT_SPECIES,
    ),
    FieldSemantic.HABITAT_GROWING_DAYS_MIN: FieldSemanticContract(
        semantic=FieldSemantic.HABITAT_GROWING_DAYS_MIN,
        expected_field_type="float",
        expected_si_unit="day",
        placement="definition_fields",
        allowed_kinds=frozenset({"entity_pair"}),
        required_role=ArchetypeRole.HABITAT_SPECIES,
    ),
    FieldSemantic.HABITAT_ELEVATION_RANGE: FieldSemanticContract(
        semantic=FieldSemantic.HABITAT_ELEVATION_RANGE,
        expected_field_type="range_float",
        expected_si_unit="m",
        placement="definition_fields",
        allowed_kinds=frozenset({"entity_pair"}),
        required_role=ArchetypeRole.HABITAT_SPECIES,
    ),
    FieldSemantic.HABITAT_TEMPERATURE_RANGE: FieldSemanticContract(
        semantic=FieldSemantic.HABITAT_TEMPERATURE_RANGE,
        expected_field_type="range_float",
        expected_si_unit="K",
        placement="definition_fields",
        allowed_kinds=frozenset({"entity_pair"}),
        required_role=ArchetypeRole.HABITAT_SPECIES,
    ),
    FieldSemantic.HABITAT_SUITABILITY: FieldSemanticContract(
        semantic=FieldSemantic.HABITAT_SUITABILITY,
        expected_field_type="float",
        expected_si_unit="1",
        placement="instance_fields",
        allowed_kinds=frozenset({"entity_pair"}),
        required_role=ArchetypeRole.HABITAT_SPECIES,
        requires_derived=True,
    ),
}
