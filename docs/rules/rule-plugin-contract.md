# World Studio — Modular RulePlugin Contract & First Causal Slice (M2)

This document specifies the Python `RulePlugin` interface, halo-aware dependency DAG, two-tier explainability (`rule.explain(target)`), and the Milestone 2 First Causal Slice rules.

---

## 1. Architectural Boundaries for Rules

1. **Pure evaluators, never direct DB writers:** Rule plugins read singleton fundamental instances, definitions, instances (with indexed `instance_geometries`), and halo-padded NumPy raster tiles via a read-only `RuleReadContext`. Rules return derived outputs (`RasterTile`, `ConsistencyWarning`, derived entity properties); `SimulationRunner` writes derived rasters to the mutable `derived_raster_cache` and records a metadata-only recalculation event (`rule_id`, `rule_version`, `params_sha256`, `touched_chunks`, `output_sha256`) via `CommandBus`.
2. **Closed Roles & Field Semantics (`SCHEMA_SEMANTICS_VERSION = 1`):** Rules NEVER guess inputs by substring-matching `archetype_id`, display name, or field name aliases. Instead:
   - Archetype YAMLs explicitly declare closed `roles` (`surface_water`, `habitat_species`) and field-level `semantics` (`day_length`, `days_per_year`, `axial_tilt`, `reference_latitude`, `seasons`, `mean_annual_rainfall`, `mean_annual_temp`, `seasonal_temp_amplitude`, `lapse_rate`, `water_channel_width`, `habitat_moisture_range`, `habitat_growing_days_range`, `habitat_growing_days_min`, `habitat_elevation_range`, `habitat_temperature_range`, `habitat_suitability`).
   - `RegisterArchetypeCommand` validates `roles` and `semantics` against exact `field_type`, canonical `si_unit`, placement (`definition_fields` vs `instance_fields`), and world-wide single-authority on singleton `FieldSemantic` declarations.
   - `RuleRegistry.register` validates every plugin's `InputRef` / `OutputRef` role and semantic contracts (including compatible `si_unit` on semantic outputs).
3. **Explicit unknown propagation (zero silent Earth defaults):** Rules MUST inspect `tile.valid` masks and `ProvenanceValue.epistemic_state` and NEVER treat `unknown` inputs as `0.0` or substitute hidden fallback constants (e.g., missing `lapse_rate` or missing `seasons` propagates `unknown` and surfaces in `input_bindings` rather than synthesizing defaults).
4. **Deterministic execution:** Any stochastic rule draws randomness solely from `ctx.rng(scope)` seeded from `(world.prng_seed, rule_id, rule_version, tick, cx, cy)`.
5. **No ADR-003 implementation in M1–M2:** Aggregate-vs-instance vegetation reconciliation (ADR-003) is deferred past M2.

---

## 2. RulePlugin Interface Specification

```python
from __future__ import annotations
from abc import ABC, abstractmethod
from enum import StrEnum
from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field

class UpdateMode(StrEnum):
    STATELESS_DERIVED = "stateless_derived"   # Recalculated on upstream dirty invalidation
    STATEFUL_TICK = "stateful_tick"           # Advances on WorldClock ticks (M3+)

class ParameterSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    label: str
    param_type: Literal["float", "int", "bool", "enum"] = "float"
    default: bool | int | float | str
    si_unit: str | None = None
    display_unit: str | None = None
    min_value: float | None = None
    max_value: float | None = None
    enum_values: list[str] | None = None
    description: str = ""

class InputRef(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal[
        "singleton_semantic",    # Closed FieldSemantic on any singleton archetype (e.g. "mean_annual_rainfall")
        "raster_layer",          # Exact raster layer_id (e.g. "elevation")
        "raster_layer_prefix",   # Prefix family (e.g. "suitability__")
        "instance_role",         # Closed ArchetypeRole (e.g. "surface_water", "habitat_species")
        "definition_role",       # Closed ArchetypeRole (e.g. "habitat_species")
    ]
    key: str
    description: str = ""

class OutputRef(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal[
        "raster_layer",
        "raster_layer_prefix",
        "singleton_semantic",
        "instance_property_semantic",  # Closed derived FieldSemantic (e.g. "habitat_suitability")
        "consistency_warning",
    ]
    key: str
    cell_size_m: float | None = None
    si_unit: str | None = None
    value_min: float | None = None
    value_max: float | None = None
    description: str = ""

class RuleMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    rule_id: str = Field(pattern=r"^[a-z][a-z0-9_.-]*$")
    version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    display_name: str
    description: str
    update_mode: UpdateMode
    halo_meters: float = Field(ge=0.0)
    halo_param_name: str | None = None
    inputs: list[InputRef]
    outputs: list[OutputRef]
    depends_on_rules: list[str] = Field(default_factory=list)
    parameters: list[RuleParameterSpec] = Field(default_factory=list)
```

---

## 3. Milestone 2 — First Causal Slice Pipeline

| Rule ID | `halo_meters` | Declared Inputs | Outputs | Unknown & Pin Semantics |
| --- | --- | --- | --- | --- |
| `env.soil_moisture` | `500.0` (`seepage_halo_m`) | `singleton_semantic:mean_annual_rainfall`, `raster_layer:elevation`, `instance_role:surface_water` (optional `water_channel_width` semantic; queried via `instance_geometries` bbox expanded by `seepage_halo_m`) | `raster_layer:soil_moisture` (`0..1`, `8m/cell` in `derived_raster_cache`) | Unknown rainfall or elevation yields unknown cell. Explain output cites `roles: [surface_water]` provenance; arbitrary building names (`springfield_cottage`, `riverside_inn`) are ignored unless role is declared. |
| `env.growing_season` | `0.0` | `singleton_semantic:{days_per_year,seasons,reference_latitude,mean_annual_temp,seasonal_temp_amplitude,lapse_rate}`, `raster_layer:elevation` | `raster_layer:growing_season_days` (`day`, `8m/cell` in `derived_raster_cache`) | Any missing/unknown singleton semantic or elevation cell yields unknown output cell (no silent lapse-rate or sinusoid fallback). |
| `eco.species_suitability` | `0.0` | Effective `soil_moisture` (`pin_override` over `derived_raster_cache`), effective `growing_season_days`, `elevation`, `definition_role:habitat_species` (+ optional `mean_annual_temp`, `lapse_rate` when species declares `habitat_temperature_range`) | `raster_layer_prefix:suitability__` (`suitability__<definition_id>__v<definition_version>`, `0..1`, `8m/cell`) | Unknown inputs yield unknown suitability (never `0.0`). |
| `eco.plant_instance_check` | `0.0` | `instance_role:habitat_species` (`instance_geometries` `Point`) + `raster_layer_prefix:suitability__` | `instance_property_semantic:habitat_suitability` + non-blocking `consistency_warning` (`UNCHARTED_LOCATION`, `UNSUITABLE_HABITAT`, `UNSUITABLE_GEOMETRY`) | Distinguishes uncharted cells from unsuitable habitat while respecting pinned overrides; clearing geometry resets unpinned `habitat_suitability` to `unknown`. |
