# World Studio — Modular RulePlugin Contract, Tropical Seasonality (M2.1) & Stateful Settlement Loop (M3)

This document specifies the Python `RulePlugin` interface, halo-aware dependency DAG, two-tier explainability (`rule.explain(target)`), the Milestone 2 / M2.1 environmental slice (including tropical wet/dry rainfall seasonality), and the Milestone 3 stateful settlement & active-clock rules ([ADR-004](../decisions/ADR-004-stateful-clock-proposals-and-snapshot-retention.md)).

---

## 1. Architectural Boundaries for Rules

1. **Pure evaluators, never direct DB writers:**
   - `STATELESS_DERIVED` plugins read singleton fundamental instances, definitions, instances (with indexed `instance_geometries`), and halo-padded NumPy raster tiles via a read-only `RuleReadContext` (`PRAGMA query_only = ON`) and return derived outputs (`RasterTile`, `ConsistencyWarning`, derived entity properties).
   - `STATEFUL_TICK` plugins also read strictly through `RuleReadContext` and emit declarative `StateTransitionProposal` envelopes (`set_instance_property`, `adjust_inventory`, `transfer_inventory`, `schedule_event`), which `ProposalValidator` validates against schema bounds, conservation laws, and `EpistemicState.PINNED` locks before `SimulationRunner` commits `ApplyStatefulTickCommand` via `CommandBus` ([ADR-004](../decisions/ADR-004-stateful-clock-proposals-and-snapshot-retention.md)).
2. **Closed Roles & Field Semantics (`SCHEMA_SEMANTICS_VERSION = 2`):** Rules NEVER guess inputs by substring-matching `archetype_id`, display name, or field name aliases. Instead:
   - Archetype YAMLs explicitly declare closed `roles` (`surface_water`, `habitat_species`, `inhabitant`, `household`, `shelter`, `storage_structure`, `cultivated_field`, `education_building`, `tool_or_vehicle`, `construction_material`) and field-level `semantics`.
   - `RegisterArchetypeCommand` validates `roles` and `semantics` against exact `field_type`, canonical `si_unit`, placement (`definition_fields` vs `instance_fields`), and world-wide single-authority on singleton `FieldSemantic` declarations.
   - **Technology capabilities as world content:** Technology constraints (such as `permitted_power_sources` on a world's technology singleton vs. `power_source` on `tool_or_vehicle` definitions) are declared by the world's data and enforced per world by definition validation and `ProposalValidator`—never hardcoded into engine enums.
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
| `env.growing_season` (`v1.1.0`) | `500.0` (`seepage_halo_m`, when moisture-gated) | `singleton_semantic:{days_per_year,seasons,reference_latitude,mean_annual_temp,seasonal_temp_amplitude,lapse_rate}`, optional `singleton_semantic:{mean_annual_rainfall,seasonal_rainfall_amplitude,wet_season_peak_day}`, `raster_layer:elevation`, `instance_role:surface_water` | `raster_layer:growing_season_days` (`day`, `8m/cell` in `derived_raster_cache`) | **Joint hydrothermal growing season:** counts orbital days satisfying **both** $T(x, y, d) \ge T_{\text{frost}}$ **and** (when rainfall semantics are bound) $M(x, y, d) \ge M_{\text{wilt}}$ (`wilting_moisture_threshold`, default `0.22`). Differentiates tropical wet-season uplands (~170–220 d/yr) from riparian floodplains (~320–365 d/yr) while preserving frost-limited highland behavior. `explain()` exposes `thermal_favorable_days`, `moisture_favorable_days`, and `joint_growing_days`. |
| `eco.species_suitability` | `0.0` | Effective `soil_moisture`, effective `growing_season_days`, `elevation`, `definition_role:habitat_species` | `raster_layer_prefix:suitability__` (`0..1`, `8m/cell`) | Unknown inputs yield unknown suitability (never `0.0`). |
| `eco.plant_instance_check` | `0.0` | `instance_role:habitat_species` (`Point`) + `raster_layer_prefix:suitability__` | `instance_property_semantic:habitat_suitability` + `consistency_warning` | Distinguishes uncharted cells from unsuitable habitat while respecting pinned overrides. |

---

## 4. Milestone 3 — Stateful Pre-Industrial Settlement & Ecological Loop (`STATEFUL_TICK`)

All M3 stateful rules execute on world-day cadence (`cadence_mode = "per_world_day"`, or configurable `cadence_ticks`) via `ProposalValidator` -> `ApplyStatefulTickCommand`:

| Rule ID | Cadence | Consumed Roles, Semantics & Relationships | Emitted Proposals & Warnings |
| --- | --- | --- | --- |
| `agro.crop_cycle` | `1 world day` | `cultivated_field` (`Polygon` area in $m^2$, `crop_maturation_days`, `crop_base_yield`, `crop_moisture_range`, `crop_temperature_range`, `crop_growth_progress`, `crop_health`, `harvestable_yield_mass`), current seasonal `soil_moisture`, elevation-adjusted seasonal temperature | Advances `crop_growth_progress` when field-centroid moisture & temperature fall inside crop tolerance; applies drought/flood/cold penalty to `crop_health` outside tolerance; converts mature (`progress >= 1.0`) crop into `harvestable_yield_mass = area_m2 * crop_base_yield * crop_health`. |
| `civ.household_work_and_school` | `1 world day` | `singleton_semantic:permitted_power_sources`, `inhabitant` (`adulthood_age`, `school_age_range`, `inhabitant_age`, `education_progress`), `household`, `shelter` (`primary_material`, `structural_condition`), `storage_structure` (`storage_capacity_mass`, `food_stock_mass`), `cultivated_field`, `education_building` (`student_capacity`, `daily_instruction_duration`), `tool_or_vehicle` (`power_source`, `cultivation_speed_multiplier`, `haul_capacity_mass`), `construction_material` (`material_durability_years`); relationships `member_of_household`, `occupies_shelter`, `tends_field`, `uses_storage`, `enrolled_at`, `teaches_at` | **Adults (`age >= adulthood_age`):** (1) Assigned teachers staff `education_building`; (2) remaining household adults tend/plant fields and haul `harvestable_yield_mass` into `storage_structure` using household tools/vehicles whose `power_source` is permitted by the world's `permitted_power_sources` singleton (emitting `DISALLOWED_TECH_POWER_SOURCE` warning and ignoring disallowed equipment if violated), and repair `shelter` `structural_condition` against `1 / material_durability_years` wear. **Children (`age` within `school_age_range` and `< adulthood_age`):** attend staffed `education_building`, incrementing `education_progress` by `daily_instruction_duration`. |
| `civ.metabolism_and_aging` | `1 world day` | `inhabitant` (`inhabitant_age`, `adulthood_age`, `life_stage`, `adult_daily_ration`, `child_daily_ration`, `nutrition_level`, `energy_level`), `household` / `storage_structure` (`food_stock_mass`, `storage_spoilage_rate`), kinship relationships (`parent_of`, `partner_of`, `kin_of`) | Applies daily `storage_spoilage_rate` (`1/day`) to stored food; increments `inhabitant_age` by `1 / days_per_year` `yr`; transitions `life_stage` `"child" -> "adult"` upon crossing `adulthood_age`; withdraws daily rations (`adult_daily_ration` vs `child_daily_ration`, zero hardcoded ration numbers); updates `nutrition_level` and `energy_level` via typed rule parameters; validates kinship age consistency (`KINSHIP_AGE_INCONSISTENCY`, `FOOD_SHORTAGE`, `UNSHELTERED_HOUSEHOLD`). |
