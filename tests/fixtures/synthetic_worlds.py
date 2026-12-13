"""Clearly synthetic, disposable YAML archetypes and fixture helpers confined strictly to tests/."""

from __future__ import annotations

SYNTHETIC_CALENDAR_SINGLETON_YAML = """
archetype_id: synthetic_astronomy_calendar
kind: singleton
display_name: Synthetic Astronomy & Calendar
description: Synthetic planetary sky and calendar fundamentals with derived seasons.
instance_fields:
  - name: day_length_seconds
    label: Day Length
    field_type: float
    si_unit: s
    display_unit: h
    semantics: day_length
    min_value: 60.0
    max_value: 10000000.0
  - name: days_per_year
    label: Days Per Year
    field_type: float
    si_unit: day
    semantics: days_per_year
    min_value: 1.0
    max_value: 100000.0
  - name: axial_tilt_deg
    label: Axial Tilt
    field_type: float
    si_unit: deg
    semantics: axial_tilt
    min_value: -90.0
    max_value: 90.0
  - name: reference_latitude_deg
    label: Reference Latitude
    field_type: float
    si_unit: deg
    semantics: reference_latitude
    min_value: -90.0
    max_value: 90.0
  - name: seasons
    label: Seasonal Cycle
    field_type: season_list
    semantics: seasons
    derived_by_rule: astro.seasonal_cycle
"""

SYNTHETIC_AUTHORED_CALENDAR_SINGLETON_YAML = """
archetype_id: synthetic_authored_calendar
kind: singleton
display_name: Synthetic Authored Calendar
description: Synthetic calendar fundamentals with directly authored seasons (no tilt derivation).
instance_fields:
  - name: day_length_seconds
    label: Day Length
    field_type: float
    si_unit: s
    semantics: day_length
    min_value: 60.0
  - name: days_per_year
    label: Days Per Year
    field_type: float
    si_unit: day
    semantics: days_per_year
    min_value: 1.0
  - name: seasons
    label: Authored Seasons
    field_type: season_list
    semantics: seasons
"""

SYNTHETIC_CLIMATE_SINGLETON_YAML = """
archetype_id: synthetic_regional_climate
kind: singleton
display_name: Synthetic Regional Climate
description: Synthetic regional climate baseline fundamentals.
instance_fields:
  - name: mean_annual_temp_k
    label: Mean Annual Temperature
    field_type: float
    si_unit: K
    display_unit: C
    semantics: mean_annual_temp
    min_value: 150.0
    max_value: 380.0
  - name: seasonal_temp_amplitude_k
    label: Seasonal Temperature Amplitude
    field_type: float
    si_unit: dK
    display_unit: dC
    semantics: seasonal_temp_amplitude
    min_value: 0.0
    max_value: 100.0
  - name: mean_annual_rainfall_m
    label: Mean Annual Rainfall
    field_type: float
    si_unit: m
    display_unit: mm
    semantics: mean_annual_rainfall
    min_value: 0.0
    max_value: 20.0
  - name: lapse_rate_k_per_m
    label: Elevation Lapse Rate
    field_type: float
    si_unit: K/m
    display_unit: C/km
    semantics: lapse_rate
    min_value: -0.05
    max_value: 0.05
  - name: sea_level_elevation_m
    label: Reference Sea Level
    field_type: float
    si_unit: m
    min_value: -1000.0
    max_value: 10000.0
"""

SYNTHETIC_SHRUB_ARCHETYPE_YAML = """
archetype_id: synthetic_shrub
kind: entity_pair
display_name: Synthetic Shrub
description: Synthetic test plant archetype pairing species definitions with placed shrub instances.
roles: [habitat_species]
geometry:
  allowed_geometry_types: [Point]
  geometry_required: false
allowed_relationships: [grows_near, shelter_for]
definition_fields:
  - name: optimal_moisture
    label: Optimal Soil Moisture
    field_type: range_float
    si_unit: "1"
    semantics: habitat_moisture_range
    min_value: 0.0
    max_value: 1.0
    required: true
  - name: min_growing_days
    label: Minimum Growing Season
    field_type: float
    si_unit: day
    semantics: habitat_growing_days_min
    min_value: 0.0
    max_value: 1000.0
    required: true
  - name: canopy_radius_m
    label: Mature Canopy Radius
    field_type: float
    si_unit: m
    min_value: 0.05
    max_value: 50.0
instance_fields:
  - name: age_days
    label: Shrub Age
    field_type: float
    si_unit: day
    min_value: 0.0
  - name: health_score
    label: Health Score
    field_type: float
    si_unit: "1"
    min_value: 0.0
    max_value: 1.0
    derived_by_rule: eco.shrub_health
"""

SYNTHETIC_SHRUB_ARCHETYPE_V2_YAML = """
archetype_id: synthetic_shrub
kind: entity_pair
display_name: Synthetic Shrub
description: Updated v2 synthetic shrub archetype adding frost_tolerance_k.
roles: [habitat_species]
geometry:
  allowed_geometry_types: [Point]
  geometry_required: false
allowed_relationships: [grows_near, shelter_for]
definition_fields:
  - name: optimal_moisture
    label: Optimal Soil Moisture
    field_type: range_float
    si_unit: "1"
    semantics: habitat_moisture_range
    min_value: 0.0
    max_value: 1.0
    required: true
  - name: min_growing_days
    label: Minimum Growing Season
    field_type: float
    si_unit: day
    semantics: habitat_growing_days_min
    min_value: 0.0
    max_value: 1000.0
    required: true
  - name: canopy_radius_m
    label: Mature Canopy Radius
    field_type: float
    si_unit: m
    min_value: 0.05
    max_value: 50.0
  - name: frost_tolerance_k
    label: Frost Tolerance
    field_type: float
    si_unit: K
    display_unit: C
    min_value: 150.0
    max_value: 320.0
instance_fields:
  - name: age_days
    label: Shrub Age
    field_type: float
    si_unit: day
    min_value: 0.0
  - name: health_score
    label: Health Score
    field_type: float
    si_unit: "1"
    min_value: 0.0
    max_value: 1.0
    derived_by_rule: eco.shrub_health
"""

SYNTHETIC_WATERCOURSE_ARCHETYPE_YAML = """
archetype_id: synthetic_watercourse
kind: instance_only
display_name: Synthetic Watercourse
description: Direct spatial feature archetype requiring no shared catalog definition.
roles: [surface_water]
geometry:
  allowed_geometry_types: [LineString, Polygon]
  geometry_required: true
instance_fields:
  - name: channel_width_m
    label: Channel Width
    field_type: float
    si_unit: m
    semantics: water_channel_width
    min_value: 0.1
    max_value: 5000.0
    required: true
  - name: is_perennial
    label: Perennial Flow
    field_type: bool
"""

SYNTHETIC_MINERAL_ARCHETYPE_YAML = """
archetype_id: synthetic_mineral
kind: standalone_definition
display_name: Synthetic Mineral
description: Catalog-only material definition archetype with no placed instances.
definition_fields:
  - name: hardness_score
    label: Hardness Score
    field_type: float
    si_unit: "1"
    min_value: 0.0
    max_value: 10.0
    required: true
"""
