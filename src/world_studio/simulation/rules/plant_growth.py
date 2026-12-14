"""RulePlugin bio.plant_growth: natural-process growth and yield maturation on unified habitat_species."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from world_studio.core.clock import resolve_calendar_readout
from world_studio.core.errors import NotFoundError
from world_studio.core.types import EpistemicState, GeometryType, PlanarGeometry
from world_studio.schemas_entities.models import (
    DefinitionRecord,
    FieldSpec,
    InstanceRecord,
    RegisteredArchetype,
    RuleParameterSpec,
    RuleParameterType,
)
from world_studio.schemas_entities.semantics import ArchetypeRole, FieldSemantic
from world_studio.simulation.plugin import (
    ExplainInputTerm,
    ExplainIntermediateTerm,
    ExplainPinComparison,
    ExplainTarget,
    ExplainTrace,
    InputRef,
    OutputRef,
    RuleEvaluationResult,
    RuleMetadata,
    RulePlugin,
    RuleReadContext,
    TickEvaluationResult,
    UpdateMode,
)
from world_studio.simulation.proposals import SetPropertyProposal
from world_studio.simulation.rules._shared import SpeciesHabitatSpec, parse_species_habitat_spec
from world_studio.simulation.rules.growing_season import _build_orbital_offset_curve
from world_studio.spatial.geometry import polygon_area_m2


def representative_point(geom: PlanarGeometry) -> tuple[float, float]:
    """Return representative planar point (x_m, y_m) for a Point, LineString, or Polygon."""
    if geom.geometry_type == GeometryType.POINT:
        return (float(geom.coordinates[0]), float(geom.coordinates[1]))
    return (0.5 * (geom.min_x + geom.max_x), 0.5 * (geom.min_y + geom.max_y))


@dataclass(frozen=True)
class LocalHabitatConditions:
    ready: bool
    in_tolerance: bool
    soil_moisture: float | None
    temperature_k: float | None
    elevation_m: float | None
    moisture_ok: bool
    temperature_ok: bool
    elevation_ok: bool


def evaluate_local_habitat_conditions(
    ctx: RuleReadContext,
    sp: SpeciesHabitatSpec,
    x_m: float,
    y_m: float,
) -> LocalHabitatConditions:
    """Check current-tick local hydrothermal & elevation conditions against unified habitat_* tolerances."""
    m_st, m_val, _ = ctx.sample_effective_raster_point("soil_moisture", x_m, y_m)
    e_st, e_val, _ = ctx.sample_effective_raster_point("elevation", x_m, y_m)

    moisture_ok = True
    if sp.moisture_bounds is not None:
        if m_st == EpistemicState.UNKNOWN or m_val is None:
            return LocalHabitatConditions(
                ready=False,
                in_tolerance=False,
                soil_moisture=None,
                temperature_k=None,
                elevation_m=e_val,
                moisture_ok=False,
                temperature_ok=False,
                elevation_ok=False,
            )
        m_lo, m_hi = sp.moisture_bounds
        moisture_ok = m_lo <= m_val <= m_hi

    elevation_ok = True
    if sp.elevation_bounds is not None:
        if e_st == EpistemicState.UNKNOWN or e_val is None:
            return LocalHabitatConditions(
                ready=False,
                in_tolerance=False,
                soil_moisture=m_val,
                temperature_k=None,
                elevation_m=None,
                moisture_ok=moisture_ok,
                temperature_ok=False,
                elevation_ok=False,
            )
        e_lo, e_hi = sp.elevation_bounds
        elevation_ok = e_lo <= e_val <= e_hi

    local_temp_k: float | None = None
    temperature_ok = True
    t_bind = ctx.get_singleton_semantic(FieldSemantic.MEAN_ANNUAL_TEMP)
    if t_bind.is_known and isinstance(t_bind.provenance.value, (int, float)):
        base_temp_k = float(t_bind.provenance.value)
        lapse_bind = ctx.get_singleton_semantic(FieldSemantic.LAPSE_RATE)
        lapse_term = 0.0
        if lapse_bind.is_known and isinstance(lapse_bind.provenance.value, (int, float)):
            lr = float(lapse_bind.provenance.value)
            if abs(lr) > 1e-9:
                if e_st == EpistemicState.UNKNOWN or e_val is None:
                    if sp.temp_bounds is not None:
                        return LocalHabitatConditions(
                            ready=False,
                            in_tolerance=False,
                            soil_moisture=m_val,
                            temperature_k=None,
                            elevation_m=None,
                            moisture_ok=moisture_ok,
                            temperature_ok=False,
                            elevation_ok=elevation_ok,
                        )
                else:
                    lapse_term = lr * e_val

        seasonal_offset_k = 0.0
        amp_bind = ctx.get_singleton_semantic(FieldSemantic.SEASONAL_TEMP_AMPLITUDE)
        days_bind = ctx.get_singleton_semantic(FieldSemantic.DAYS_PER_YEAR)
        seasons_bind = ctx.get_singleton_semantic(FieldSemantic.SEASONS)
        day_len_bind = ctx.get_singleton_semantic(FieldSemantic.DAY_LENGTH)
        if (
            amp_bind.is_known
            and isinstance(amp_bind.provenance.value, (int, float))
            and float(amp_bind.provenance.value) > 0.0
            and days_bind.is_known
            and isinstance(days_bind.provenance.value, (int, float))
            and seasons_bind.is_known
            and isinstance(seasons_bind.provenance.value, list)
            and seasons_bind.provenance.value
        ):
            days_yr = float(days_bind.provenance.value)
            cal = resolve_calendar_readout(
                ctx.clock,
                day_length_pv=day_len_bind.provenance if day_len_bind.is_known else None,
                days_per_year_pv=days_bind.provenance,
                seasons_pv=seasons_bind.provenance,
            )
            orb_day = float(cal.day_of_year or 0) + float(cal.day_fraction or 0.0)
            curve = _build_orbital_offset_curve(
                seasons_bind.provenance.value, days_per_year=days_yr
            )
            factor = float(np.interp(orb_day, curve[2], curve[0], period=days_yr))
            seasonal_offset_k = float(amp_bind.provenance.value) * factor

        local_temp_k = base_temp_k - lapse_term + seasonal_offset_k

    if sp.temp_bounds is not None:
        if local_temp_k is None:
            return LocalHabitatConditions(
                ready=False,
                in_tolerance=False,
                soil_moisture=m_val,
                temperature_k=None,
                elevation_m=e_val,
                moisture_ok=moisture_ok,
                temperature_ok=False,
                elevation_ok=elevation_ok,
            )
        t_lo, t_hi = sp.temp_bounds
        temperature_ok = t_lo <= local_temp_k <= t_hi

    return LocalHabitatConditions(
        ready=True,
        in_tolerance=(moisture_ok and temperature_ok and elevation_ok),
        soil_moisture=m_val,
        temperature_k=local_temp_k,
        elevation_m=e_val,
        moisture_ok=moisture_ok,
        temperature_ok=temperature_ok,
        elevation_ok=elevation_ok,
    )


@dataclass(frozen=True)
class CultivatedStandBinding:
    instance: InstanceRecord
    archetype: RegisteredArchetype
    definition: DefinitionRecord
    habitat_spec: SpeciesHabitatSpec
    progress_field: FieldSpec
    yield_field: FieldSpec
    health_field: FieldSpec | None
    maturation_days: float
    base_yield_kg_m2: float


def resolve_cultivated_stand(
    ctx: RuleReadContext, inst: InstanceRecord
) -> CultivatedStandBinding | None:
    """Match a habitat_species instance declaring crop growth/yield semantics on its unified plant archetype."""
    if (
        inst.is_deleted
        or inst.is_singleton
        or inst.geometry is None
        or inst.definition_id is None
        or inst.definition_version is None
    ):
        return None
    try:
        arch = ctx.get_archetype(inst.archetype_id, inst.archetype_version)
        defn = ctx.get_definition(inst.definition_id, inst.definition_version)
    except NotFoundError:
        return None
    if ArchetypeRole.HABITAT_SPECIES not in arch.spec.roles:
        return None

    inst_by_sem = {f.semantics: f for f in arch.spec.instance_fields if f.semantics is not None}
    def_by_sem = {f.semantics: f for f in arch.spec.definition_fields if f.semantics is not None}

    prog_f = inst_by_sem.get(FieldSemantic.CROP_GROWTH_PROGRESS)
    yield_f = inst_by_sem.get(FieldSemantic.HARVESTABLE_YIELD_MASS)
    mat_f = def_by_sem.get(FieldSemantic.CROP_MATURATION_DAYS)
    base_f = def_by_sem.get(FieldSemantic.CROP_BASE_YIELD)
    if prog_f is None or yield_f is None or mat_f is None or base_f is None:
        return None

    mat_pv = defn.properties.get(mat_f.name)
    base_pv = defn.properties.get(base_f.name)
    if (
        mat_pv is None
        or mat_pv.epistemic_state == EpistemicState.UNKNOWN
        or not isinstance(mat_pv.value, (int, float))
        or float(mat_pv.value) <= 0.0
        or base_pv is None
        or base_pv.epistemic_state == EpistemicState.UNKNOWN
        or not isinstance(base_pv.value, (int, float))
        or float(base_pv.value) < 0.0
    ):
        return None

    sp = parse_species_habitat_spec(ctx, defn)
    if sp is None:
        return None

    return CultivatedStandBinding(
        instance=inst,
        archetype=arch,
        definition=defn,
        habitat_spec=sp,
        progress_field=prog_f,
        yield_field=yield_f,
        health_field=inst_by_sem.get(FieldSemantic.CROP_HEALTH),
        maturation_days=float(mat_pv.value),
        base_yield_kg_m2=float(base_pv.value),
    )


class PlantGrowthRule(RulePlugin):
    """Pure natural-process crop maturation & yield accumulation over unified habitat_species."""

    _META = RuleMetadata(
        rule_id="bio.plant_growth",
        version="1.0.0",
        display_name="Plant Growth & Yield Maturation",
        description=(
            "Natural process advancing crop_growth_progress, crop_health, and harvestable_yield_mass "
            "on habitat_species instances from local soil_moisture, seasonal temperature, and planar area."
        ),
        update_mode=UpdateMode.STATEFUL_TICK,
        halo_meters=0.0,
        cadence_mode="per_world_day",
        inputs=[
            InputRef(kind="world_clock", key="current_tick"),
            InputRef(kind="instance_role", key="habitat_species"),
            InputRef(kind="definition_role", key="habitat_species"),
            InputRef(kind="raster_layer", key="soil_moisture"),
            InputRef(kind="raster_layer", key="elevation", optional=True),
            InputRef(kind="singleton_semantic", key="mean_annual_temp", optional=True),
            InputRef(kind="singleton_semantic", key="seasonal_temp_amplitude", optional=True),
            InputRef(kind="singleton_semantic", key="lapse_rate", optional=True),
            InputRef(kind="singleton_semantic", key="days_per_year", optional=True),
            InputRef(kind="singleton_semantic", key="seasons", optional=True),
        ],
        outputs=[
            OutputRef(
                kind="instance_property_semantic",
                key="crop_growth_progress",
                si_unit="1",
                value_min=0.0,
                value_max=1.0,
                description="Crop Growth Progress [0, 1]",
            ),
            OutputRef(
                kind="instance_property_semantic",
                key="crop_health",
                si_unit="1",
                value_min=0.0,
                value_max=1.0,
                description="Crop Health [0, 1]",
            ),
            OutputRef(
                kind="instance_property_semantic",
                key="harvestable_yield_mass",
                si_unit="kg",
                value_min=0.0,
                description="Ripe Harvestable Yield Mass (kg)",
            ),
        ],
        parameters=[
            RuleParameterSpec(
                name="daily_stress_penalty",
                label="Daily Out-of-Tolerance Health Penalty",
                param_type=RuleParameterType.FLOAT,
                default=0.03,
                si_unit="1/day",
                min_value=0.0,
                max_value=1.0,
                description="Daily crop_health reduction rate when local moisture or temperature falls outside species habitat bounds.",
            ),
            RuleParameterSpec(
                name="stressed_growth_factor",
                label="Stressed Growth Rate Multiplier",
                param_type=RuleParameterType.FLOAT,
                default=0.25,
                si_unit="1",
                min_value=0.0,
                max_value=1.0,
                description="Relative maturation rate multiplier while local conditions are outside optimal habitat bounds.",
            ),
            RuleParameterSpec(
                name="min_crop_health",
                label="Minimum Stressed Crop Health Floor",
                param_type=RuleParameterType.FLOAT,
                default=0.10,
                si_unit="1",
                min_value=0.0,
                max_value=1.0,
                description="Lower bound on stressed crop_health during active growth.",
            ),
            RuleParameterSpec(
                name="default_point_area_m2",
                label="Default Point Stand Area",
                param_type=RuleParameterType.FLOAT,
                default=1.0,
                si_unit="m^2",
                min_value=0.01,
                max_value=100000.0,
                description="Fallback stand area in m^2 when a cultivated plant is placed as a Point rather than a Polygon.",
            ),
        ],
    )

    @property
    def metadata(self) -> RuleMetadata:
        return self._META

    def evaluate(
        self,
        ctx: RuleReadContext,
        target_chunks: Sequence[tuple[int, int]] | None = None,
    ) -> RuleEvaluationResult:
        return RuleEvaluationResult()

    def evaluate_tick(self, ctx: RuleReadContext) -> TickEvaluationResult:
        dt_days = ctx.dt_world_days()
        stress_pen = float(ctx.parameters["daily_stress_penalty"])
        stressed_mult = float(ctx.parameters["stressed_growth_factor"])
        min_health = float(ctx.parameters["min_crop_health"])
        point_area = float(ctx.parameters["default_point_area_m2"])
        proposals: list[SetPropertyProposal] = []

        for inst in ctx.list_non_singleton_instances():
            stand = resolve_cultivated_stand(ctx, inst)
            if stand is None or inst.geometry is None:
                continue

            prog_pv = inst.properties.get(stand.progress_field.name)
            if (
                prog_pv is None
                or prog_pv.epistemic_state == EpistemicState.UNKNOWN
                or not isinstance(prog_pv.value, (int, float))
            ):
                continue
            cur_prog = float(prog_pv.value)

            yield_pv = inst.properties.get(stand.yield_field.name)
            cur_yield = (
                float(yield_pv.value)
                if (
                    yield_pv is not None
                    and yield_pv.epistemic_state != EpistemicState.UNKNOWN
                    and isinstance(yield_pv.value, (int, float))
                )
                else 0.0
            )
            # Stand already matured or currently holds unharvested ripe yield
            if cur_prog >= 1.0 - 1e-4 or cur_yield > 1e-4:
                continue

            x_m, y_m = representative_point(inst.geometry)
            cond = evaluate_local_habitat_conditions(ctx, stand.habitat_spec, x_m, y_m)
            if not cond.ready:
                continue

            cur_health = 1.0
            if stand.health_field is not None:
                hpv = inst.properties.get(stand.health_field.name)
                if (
                    hpv is not None
                    and hpv.epistemic_state != EpistemicState.UNKNOWN
                    and isinstance(hpv.value, (int, float))
                ):
                    cur_health = float(hpv.value)

            new_health = cur_health
            if not cond.in_tolerance:
                new_health = max(min_health, cur_health - stress_pen * dt_days)
                if stand.health_field is not None:
                    proposals.append(
                        SetPropertyProposal(
                            proposer_rule_id=self._META.rule_id,
                            proposer_rule_version=self._META.version,
                            instance_id=inst.instance_id,
                            field_name=stand.health_field.name,
                            new_value=round(new_health, 6),
                            reason="environmental stress outside habitat bounds",
                        )
                    )

            rate_mult = 1.0 if cond.in_tolerance else stressed_mult
            raw_prog = cur_prog + (dt_days / stand.maturation_days) * rate_mult
            reached_maturity = raw_prog >= 1.0 - 1e-4
            new_prog = 1.0 if reached_maturity else round(min(1.0, raw_prog), 6)

            proposals.append(
                SetPropertyProposal(
                    proposer_rule_id=self._META.rule_id,
                    proposer_rule_version=self._META.version,
                    instance_id=inst.instance_id,
                    field_name=stand.progress_field.name,
                    new_value=new_prog,
                    reason="daily plant maturation",
                )
            )

            if reached_maturity:
                area_m2 = (
                    polygon_area_m2(inst.geometry)
                    if inst.geometry.geometry_type == GeometryType.POLYGON
                    else point_area
                )
                ripe_mass = round(max(0.0, area_m2 * stand.base_yield_kg_m2 * new_health), 6)
                proposals.append(
                    SetPropertyProposal(
                        proposer_rule_id=self._META.rule_id,
                        proposer_rule_version=self._META.version,
                        instance_id=inst.instance_id,
                        field_name=stand.yield_field.name,
                        new_value=ripe_mass,
                        reason="maturation complete: harvestable yield produced",
                    )
                )

        return TickEvaluationResult(proposals=proposals, replace_warnings_for_rule=False)

    def explain(self, ctx: RuleReadContext, target: ExplainTarget) -> ExplainTrace:
        if not target.instance_id or not target.field_name:
            raise NotFoundError("instance_id and field_name are required")
        inst = ctx.get_instance(target.instance_id)
        arch = ctx.get_archetype(inst.archetype_id, inst.archetype_version)
        fspec = next((f for f in arch.spec.instance_fields if f.name == target.field_name), None)
        if fspec is None:
            raise NotFoundError(f"Field '{target.field_name}' not found on '{inst.instance_id}'")
        pv = inst.properties.get(target.field_name)
        eff_state = pv.epistemic_state if pv is not None else EpistemicState.UNKNOWN
        eff_val = pv.value if pv is not None else None
        is_pinned = eff_state == EpistemicState.PINNED
        sim_val = pv.simulated_value if (pv is not None and is_pinned) else eff_val
        sim_state = (
            EpistemicState.SIMULATED if sim_val is not None else EpistemicState.UNKNOWN
        )

        inputs: list[ExplainInputTerm] = []
        inter: list[ExplainIntermediateTerm] = []
        stand = resolve_cultivated_stand(ctx, inst)
        if stand is not None and inst.geometry is not None:
            x_m, y_m = representative_point(inst.geometry)
            cond = evaluate_local_habitat_conditions(ctx, stand.habitat_spec, x_m, y_m)
            inputs.append(
                ExplainInputTerm(
                    name="soil_moisture",
                    source="raster_layer:soil_moisture",
                    epistemic_state=(
                        EpistemicState.DERIVED
                        if cond.soil_moisture is not None
                        else EpistemicState.UNKNOWN
                    ),
                    value=cond.soil_moisture,
                    si_unit="1",
                )
            )
            if cond.temperature_k is not None:
                inputs.append(
                    ExplainInputTerm(
                        name="local_temperature",
                        source="singleton:mean_annual_temp",
                        epistemic_state=EpistemicState.DERIVED,
                        value=cond.temperature_k,
                        si_unit="K",
                    )
                )
            area_m2 = (
                polygon_area_m2(inst.geometry)
                if inst.geometry.geometry_type == GeometryType.POLYGON
                else float(ctx.parameters["default_point_area_m2"])
            )
            inter.extend(
                [
                    ExplainIntermediateTerm(
                        name="in_tolerance",
                        label="Inside Habitat Tolerance",
                        value=cond.in_tolerance,
                    ),
                    ExplainIntermediateTerm(
                        name="stand_area_m2",
                        label="Cultivated Stand Area",
                        value=area_m2,
                        si_unit="m^2",
                    ),
                ]
            )

        return ExplainTrace(
            target=target,
            producing_rule_id=self._META.rule_id,
            producing_rule_version=self._META.version,
            producing_rule_name=self._META.display_name,
            halo_meters=0.0,
            epistemic_state=eff_state,
            effective_value=eff_val,
            si_unit=fspec.si_unit,
            summary=(
                f"Cultivated plant property '{target.field_name}' updated by natural growth mechanism bio.plant_growth"
                + (" (pinned author override active)." if is_pinned else ".")
            ),
            inputs=inputs,
            parameters=self.parameter_terms(ctx),
            intermediate_terms=inter,
            pin_comparison=ExplainPinComparison(
                is_pinned=is_pinned,
                effective_state=eff_state,
                effective_value=eff_val,
                simulated_state=sim_state,
                simulated_value=sim_val,
                pinned_value=eff_val if is_pinned else None,
                si_unit=fspec.si_unit,
            ),
        )
