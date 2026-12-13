# World Studio — Modular RulePlugin Contract & First Causal Slice (M2)

This document specifies the Python `RulePlugin` interface, halo-aware dependency DAG, two-tier explainability (`rule.explain(target)`), and the Milestone 2 First Causal Slice rules.

---

## 1. Architectural Boundaries for Rules

1. **Pure evaluators, never direct DB writers:** Rule plugins read singleton fundamental instances, definitions, instances (with indexed `instance_geometries`), and halo-padded NumPy raster tiles via a read-only `RuleReadContext`. Rules return derived outputs (`RasterTile`, `ConsistencyWarning`, derived entity properties); `SimulationRunner` writes derived rasters to the mutable `derived_raster_cache` and records a metadata-only recalculation event (`rule_id`, `rule_version`, `params_sha256`, `touched_chunks`, `output_sha256`) via `CommandBus`.
2. **Fundamentals via Singleton Archetypes:** Rules explicitly declare the `(singleton_archetype_id, field_name)` fundamental inputs they require rather than relying on hardcoded fundamental classes.
3. **Explicit unknown propagation:** Rules MUST inspect `tile.valid` masks and `ProvenanceValue.epistemic_state` and NEVER treat `unknown` inputs as `0.0`.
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
        "singleton_field",       # e.g. key="astronomy_calendar.days_per_year"
        "raster_layer",          # e.g. key="elevation"
        "instance_archetype",    # e.g. key="watercourse" (reads instance_geometries + properties)
        "definition_archetype",  # e.g. key="plant_species"
    ]
    key: str

class OutputRef(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["raster_layer", "singleton_field", "instance_property", "consistency_warning"]
    key: str
    cell_size_m: float | None = None
    si_unit: str | None = None

class RuleMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    rule_id: str = Field(pattern=r"^[a-z][a-z0-9_.-]*$")
    version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    display_name: str
    description: str
    update_mode: UpdateMode
    halo_meters: float = Field(ge=0.0)
    inputs: list[InputRef]
    outputs: list[OutputRef]
    depends_on_rules: list[str] = Field(default_factory=list)
    parameters: list[ParameterSpec] = Field(default_factory=list)
```

---

## 3. Milestone 2 — First Causal Slice Pipeline

| Rule ID | `halo_meters` | Declared Inputs | Outputs | Unknown & Pin Semantics |
| --- | --- | --- | --- | --- |
| `astro.seasonal_cycle` *(optional when axial tilt is used)* | `0.0` | `singleton_field:astronomy_calendar.days_per_year`, `axial_tilt_deg`, `reference_latitude_deg` | `singleton_field:astronomy_calendar.seasons` (`DERIVED` unless author `PINNED`) | Single-authority seasons: either derived from tilt/latitude (overrideable via standard `PINNED` state retaining `simulated_value`) or directly `AUTHORED` on an archetype without tilt derivation—never dual-authored. |
| `env.soil_moisture` | `500.0` | `singleton_field:regional_climate.mean_annual_rainfall_m`, `raster_layer:elevation`, `instance_archetype:water_feature` (queried via `instance_geometries` bbox expanded by `500m`) | `raster_layer:soil_moisture` (`0..1`, `8m/cell` in `derived_raster_cache`) | Unknown rainfall or elevation yields unknown cell. Reads neighbor chunk halos seamlessly for slope & cross-chunk water seepage. |
| `env.growing_season` | `0.0` | `singleton_field:astronomy_calendar.{days_per_year,seasons,reference_latitude_deg}`, `singleton_field:regional_climate.{mean_annual_temp_k,seasonal_temp_amplitude_k,lapse_rate_k_per_m}`, `raster_layer:elevation` | `raster_layer:growing_season_days` (`day`, `8m/cell` in `derived_raster_cache`) | Unknown required inputs yield unknown output cell. |
| `eco.species_suitability` | `0.0` | Effective `soil_moisture` (`pin_override` over `derived_raster_cache`), effective `growing_season_days`, `elevation`, `definition_archetype:*` | `raster_layer:suitability__<definition_id>__v<definition_version>` (`0..1`, `8m/cell`) | Unknown inputs yield unknown suitability (never `0.0`). |
| `eco.plant_instance_check` | `0.0` | Placed plant `Instances` (`instance_geometries` `Point`) + effective `suitability__<definition_id>__v<definition_version>` | Derived instance suitability property + non-blocking `consistency_warnings` (`UNCHARTED_LOCATION`, `UNSUITABLE_HABITAT`) | Distinguishes uncharted cells from unsuitable habitat while respecting pinned overrides. |
