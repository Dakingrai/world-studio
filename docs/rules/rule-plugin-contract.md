# World Studio — Modular RulePlugin Contract, Tropical Seasonality (M2.1) & Stateful Settlement Loop (M3)

This document specifies the Python `RulePlugin` interface, halo-aware dependency DAG, two-tier explainability (`rule.explain(target)`), the Milestone 2 / M2.1 environmental slice (including tropical wet/dry rainfall seasonality), and the Milestone 3 stateful settlement & active-clock rules ([ADR-004](../decisions/ADR-004-stateful-clock-proposals-and-snapshot-retention.md)).

---

## 1. Architectural Boundaries for Rules

1. **Pure evaluators, never direct DB writers:**
   - `STATELESS_DERIVED` plugins read singleton fundamental instances, definitions, instances (with indexed `instance_geometries`), and halo-padded NumPy raster tiles via a read-only `RuleReadContext` (`PRAGMA query_only = ON`) and return derived outputs (`RasterTile`, `ConsistencyWarning`, derived entity properties).
   - `STATEFUL_TICK` plugins also read strictly through `RuleReadContext` and emit declarative `StateTransitionProposal` envelopes (`set_property`, `adjust_quantity`, `transfer_quantity`, `emit_warning`), which `ProposalValidator` validates against schema bounds, conservation laws, world capability settings, and `EpistemicState.PINNED` locks before `SimulationRunner` commits `ApplyStatefulTickCommand` via `CommandBus` ([ADR-004](../decisions/ADR-004-stateful-clock-proposals-and-snapshot-retention.md), [ADR-005](../decisions/ADR-005-constraint-taxonomy-and-mechanisms-not-institutions.md)).
2. **Closed Roles, Field Semantics & Relationship Semantics (`SCHEMA_SEMANTICS_VERSION = 2`):** Rules NEVER guess inputs by substring-matching `archetype_id`, display name, field name aliases, or raw `rel_type` strings. Instead:
   - Archetype YAMLs explicitly declare closed `roles` (`surface_water`, `habitat_species`, `inhabitant`, `storage`), field-level `semantics`, and outgoing `relationships` (`RelationshipSpec` with optional `RelationshipSemantic`: `member_of`, `cultivates`, `uses_storage`, `uses_tool`). Institutions (schools, households, shelters, kinship systems) are modeled using descriptive fields, unsemanticized relationships, and fundamental mechanisms—never hardcoded as engine roles ([ADR-005](../decisions/ADR-005-constraint-taxonomy-and-mechanisms-not-institutions.md)).
   - `RegisterArchetypeCommand` validates `roles` and `semantics` against exact `field_type`, canonical `si_unit`, placement (`definition_fields` vs `instance_fields`), and world-wide single-authority on singleton `FieldSemantic` declarations.
   - **Technology capabilities as world content (Capability constraint tier):** `permitted_power_sources` on a world's technology singleton vs. `power_source` on equipment/machine definitions or instances emits non-blocking consistency warnings on author edits while being strictly enforced on simulation proposals by `ProposalValidator`.
   - `RuleRegistry.register` validates every plugin's `InputRef` / `OutputRef` role and semantic contracts (including compatible `si_unit` on semantic outputs).
3. **Zero world numbers in rule code & explicit unknown propagation:**
   - Rules MUST inspect `tile.valid` masks and `ProvenanceValue.epistemic_state` and NEVER treat `unknown` inputs as `0.0` or substitute hidden fallback constants.
   - Every domain quantity (rations, crop yields/stages, adulthood & school ages, instruction duration, storage spoilage, decay rates, frost/wilting thresholds, etc.) MUST originate from authored archetype fields or declared `RuleParameterSpec` entries with SI units and be exposed in `rule.explain(target)` (enforced by an AST architecture test rejecting bare domain literals in rule evaluation functions).
4. **Deterministic execution:** Any stochastic rule draws randomness solely from `ctx.rng(scope)` seeded from `(world.prng_seed, rule_id, rule_version, tick, cx, cy)`. Same starting state + `prng_seed` + `N` ticks MUST yield bit-identical `compute_current_state_hash`.
5. **No ADR-003 implementation in M1–M3:** Aggregate-vs-instance vegetation reconciliation and `Promote`/`Demote` commands ([ADR-003](../decisions/ADR-003-aggregate-vs-instance-vegetation.md)) are deferred past M3. In M3, cultivated fields and notable trees are `Instances`, and wider vegetation remains represented by the M2 suitability rasters.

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
        "singleton_semantic",     # Closed FieldSemantic on any singleton archetype (e.g. "mean_annual_rainfall")
        "raster_layer",           # Exact raster layer_id (e.g. "elevation")
        "raster_layer_prefix",    # Prefix family (e.g. "suitability__")
        "instance_role",          # Closed ArchetypeRole (e.g. "surface_water", "habitat_species")
        "definition_role",        # Closed ArchetypeRole (e.g. "habitat_species")
        "relationship_semantic",  # Closed RelationshipSemantic (e.g. "cultivates", "uses_storage")
        "world_clock",            # WorldClock cursor ("current_tick")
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
    cadence_mode: Literal["every_n_ticks", "per_world_day"] = "every_n_ticks"
    cadence_ticks: int = Field(default=1, ge=1)
    cadence_param_name: str | None = None
    inputs: list[InputRef]
    outputs: list[OutputRef]
    depends_on_rules: list[str] = Field(default_factory=list)
    parameters: list[RuleParameterSpec] = Field(default_factory=list)
```

---

## 3. Milestone 2 & M2.1 — Environmental & Tropical Seasonality Pipeline (`STATELESS_DERIVED`)

Why M2.1 is required before M3: a frost-only growing-season rule returns `"whole year"` everywhere in warm low-latitude tropics, and annual-mean rainfall alone makes wet and dry seasons indistinguishable. M2.1 upgrades `env.soil_moisture` and `env.growing_season` with wet/dry seasonal rainfall modulation:

$$R_{\text{eff}}(d) = R_{\text{mean}} \cdot \Big(1 + A_{\text{rain}} \cos\!\Big(\frac{2\pi (d - d_{\text{wet}})}{Y}\Big)\Big), \qquad A_{\text{rain}} \in [0, 1]$$

| Rule ID | `halo_meters` | Declared Inputs | Outputs | Unknown, Seasonality & Pin Semantics |
| --- | --- | --- | --- | --- |
| `env.soil_moisture` (`v1.1.0`) | `500.0` (`seepage_halo_m`) | `singleton_semantic:mean_annual_rainfall`, optional `singleton_semantic:{seasonal_rainfall_amplitude,wet_season_peak_day,day_length,days_per_year}`, `raster_layer:elevation`, `instance_role:surface_water` | `raster_layer:soil_moisture` (`0..1`, `8m/cell` in `derived_raster_cache`) | When `seasonal_rainfall_amplitude` is bound on a singleton, modulates rainfall at current clock orbital day $d$ (if bound as `UNKNOWN`, propagates `UNKNOWN`; if unbound on legacy minimal schemas, uses annual mean and reports `unbound` in `input_bindings`). In the dry season, upland hillslopes dry out while riparian cells near `surface_water` retain river seepage. |
| `env.growing_season` (`v1.1.0`) | `0.0` | `singleton_semantic:{days_per_year,seasons,reference_latitude,mean_annual_temp,seasonal_temp_amplitude,lapse_rate}`, optional `singleton_semantic:{mean_annual_rainfall,seasonal_rainfall_amplitude,wet_season_peak_day}`, `raster_layer:elevation` | `raster_layer:growing_season_days` (`day`, `8m/cell` in `derived_raster_cache`) | **Joint hydrothermal growing season:** counts orbital days satisfying **both** $T(z, d) \ge T_{\text{frost}}$ (`frost_threshold_k`, default `278.15 K`) **and** (when `seasonal_rainfall_amplitude` is declared) $R_{\text{eff}}(d) \ge R_{\text{min}}$ (`min_growth_rainfall_m`, default `0.50 m`). Prevents frost-free tropical worlds and warm arid deserts from returning `"whole year"` everywhere while keeping `env.growing_season` time-invariant across ticks. `explain()` exposes `frost_free_fraction`, `moisture_favorable_fraction`, and `joint_growing_fraction`. |
| `eco.species_suitability` | `0.0` | Effective `soil_moisture`, effective `growing_season_days`, `elevation`, `definition_role:habitat_species` | `raster_layer_prefix:suitability__` (`0..1`, `8m/cell`) | Unknown inputs yield unknown suitability (never `0.0`). |
| `eco.plant_instance_check` | `0.0` | `instance_role:habitat_species` + `raster_layer_prefix:suitability__` | `instance_property_semantic:habitat_suitability` + `consistency_warning` | Evaluates suitability over the plant's **growing period** when seasonal rainfall modulation is active (warning only when conditions fall outside tolerance for most of that period, preventing wet/dry seasonal warning flip-flops), distinguishes uncharted cells from unsuitable habitat, respects pinned overrides, and surfaces non-blocking `CAPABILITY_POWER_SOURCE_MISMATCH` warnings for out-of-era `power_source` items. |

---

## 4. Milestone 3 — Fundamental Natural-Process & Actor-Activity Mechanisms (`STATEFUL_TICK`)

Per [ADR-005](../decisions/ADR-005-constraint-taxonomy-and-mechanisms-not-institutions.md), natural processes with no actor are strictly separated from actor-driven resource transfers/consumption. All M3 stateful rules scale rates by `dt_days = seconds_per_tick / day_length` (`1.0` at default `86400.0 s` daily ticks) via `ProposalValidator` -> `ApplyStatefulTickCommand`:

| Rule ID | Kind | Consumed Roles, Semantics & Relationships | Emitted Proposals & Warnings |
| --- | --- | --- | --- |
| `bio.plant_growth` | Natural process (no actor) | `habitat_species` (`Polygon`/`Point` area in `m^2`, `habitat_moisture_range`, `habitat_temperature_range`, `crop_maturation_days`, `crop_base_yield`, `crop_growth_progress`, `crop_health`, `harvestable_yield_mass`), current seasonal `soil_moisture`, elevation-adjusted seasonal temperature | Advances `crop_growth_progress` by `dt_days / crop_maturation_days` when local moisture & temperature fall inside species tolerance; penalizes `crop_health` under drought/flood/thermal stress outside tolerance; converts mature (`progress >= 1.0`) stand into `harvestable_yield_mass = area_m2 * crop_base_yield * crop_health`. |
| `bio.aging_and_spoilage` | Natural process (no actor) | `singleton_semantic:{day_length,days_per_year}`, `inhabitant` (`inhabitant_age`), `storage` (`food_stock_mass`, optional `storage_spoilage_rate`) | Increments `inhabitant_age` continuously by `dt_days / days_per_year` `yr` (zero hardcoded `adulthood_age` or `life_stage` flips); applies optional passive `storage_spoilage_rate` (`1/day`) to `food_stock_mass` clamped at `0.0`. |
| `act.harvest` | Actor-driven activity | `inhabitant`, cultivated `habitat_species` (`crop_growth_progress`, `crop_health`, `harvestable_yield_mass`), `storage` (`food_stock_mass`, `storage_capacity_mass`); relationships `cultivates` & `uses_storage` (direct from `inhabitant` or 1-hop via `member_of` group) | Transfers ripe `harvestable_yield_mass` into linked `storage.food_stock_mass` via conserved `TransferQuantityProposal` (bounded by typed `daily_harvest_per_worker_kg` parameter and `storage_capacity_mass`); once harvested clear, replants (`crop_growth_progress -> 0.0`, `crop_health -> 1.0`) when local moisture & temperature are within species tolerance (waiting fallow during unsuitable dry seasons). |
| `act.eat` | Actor-driven activity | `inhabitant` (`daily_food_need`), `storage` (`food_stock_mass`); relationship `uses_storage` (direct or 1-hop via `member_of` group) | Withdraws `daily_food_need * dt_days` (`kg`) from linked `storage.food_stock_mass`; if stock is insufficient, withdraws remaining stock down to `0.0` and emits a soft `FOOD_SHORTAGE` warning/event. |
