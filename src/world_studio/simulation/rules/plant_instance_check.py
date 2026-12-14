"""RulePlugin eco.plant_instance_check: growing-period plant suitability & non-blocking consistency warnings."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from world_studio.core.errors import NotFoundError
from world_studio.core.types import EpistemicState, GeometryType, PlanarGeometry
from world_studio.schemas_entities.models import (
    InstanceRecord,
    RuleParameterSpec,
    RuleParameterType,
)
from world_studio.schemas_entities.semantics import FieldSemantic
from world_studio.simulation.plugin import (
    ConsistencyWarningDraft,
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
    UpdateMode,
)
from world_studio.simulation.rules._shared import SpeciesHabitatSpec, parse_species_habitat_spec
from world_studio.simulation.rules.growing_season import _build_orbital_offset_curve
from world_studio.simulation.rules.soil_moisture import sample_seasonal_point_moistures
from world_studio.simulation.rules.species_suitability import _trapezoid_response

_SEASON_SAMPLES = 32


def _representative_point(geom: PlanarGeometry) -> tuple[float, float]:
    if geom.geometry_type == GeometryType.POINT:
        return (float(geom.coordinates[0]), float(geom.coordinates[1]))
    return (0.5 * (geom.min_x + geom.max_x), 0.5 * (geom.min_y + geom.max_y))


def _derived_suitability_fields_for_instance(ctx: RuleReadContext, inst: InstanceRecord) -> list[str]:
    """Match ONLY instance_fields explicitly declaring semantics=habitat_suitability & derived_by_rule=eco.plant_instance_check."""
    try:
        arch = ctx.repo.get_archetype(ctx.world_id, inst.archetype_id, inst.archetype_version)
    except NotFoundError:
        return []
    return [
        f.name
        for f in arch.spec.instance_fields
        if f.semantics == FieldSemantic.HABITAT_SUITABILITY
        and f.derived_by_rule == "eco.plant_instance_check"
    ]


@dataclass(frozen=True)
class _GrowingPeriodEvaluation:
    state: EpistemicState
    suitability: float | None
    period_days: float | None
    outside_tolerance_fraction: float | None


def _evaluate_growing_period_suitability(
    ctx: RuleReadContext,
    sp: SpeciesHabitatSpec,
    x_m: float,
    y_m: float,
) -> _GrowingPeriodEvaluation:
    """Evaluate placed plant suitability over its growing period so seasonal wet/dry swings do not flip warnings."""
    suit_st, suit_val, _ = ctx.sample_effective_raster_point(sp.layer_id, x_m, y_m)
    if suit_st in (EpistemicState.UNKNOWN, EpistemicState.PINNED) or suit_val is None:
        return _GrowingPeriodEvaluation(
            state=suit_st,
            suitability=suit_val,
            period_days=None,
            outside_tolerance_fraction=None,
        )

    days_bind = ctx.get_singleton_semantic(FieldSemantic.DAYS_PER_YEAR)
    if not days_bind.is_known or not isinstance(days_bind.provenance.value, (int, float)):
        return _GrowingPeriodEvaluation(
            state=suit_st,
            suitability=suit_val,
            period_days=None,
            outside_tolerance_fraction=None,
        )
    days_per_year = float(days_bind.provenance.value)

    seasons_bind = ctx.get_singleton_semantic(FieldSemantic.SEASONS)
    if seasons_bind.is_known and isinstance(seasons_bind.provenance.value, list) and seasons_bind.provenance.value:
        curve = _build_orbital_offset_curve(seasons_bind.provenance.value, days_per_year=days_per_year)
        temp_offsets = curve[0]
        sample_days = curve[2]
    else:
        sample_days = (np.arange(_SEASON_SAMPLES, dtype=np.float64) + 0.5) / _SEASON_SAMPLES * days_per_year
        temp_offsets = np.zeros_like(sample_days, dtype=np.float64)

    seasonal_moistures = sample_seasonal_point_moistures(ctx, x_m, y_m, sample_days)
    if seasonal_moistures is None:
        return _GrowingPeriodEvaluation(
            state=suit_st,
            suitability=suit_val,
            period_days=None,
            outside_tolerance_fraction=None,
        )

    rc_map = {rc.rule_id: rc for rc in ctx.repo.list_rule_configs(ctx.world_id)}
    ss_rc = rc_map.get("eco.species_suitability")
    margin = float(
        ss_rc.parameters.get("tolerance_margin_fraction", ctx.parameters["seasonal_margin_fallback"])
        if ss_rc is not None
        else ctx.parameters["seasonal_margin_fallback"]
    )

    threshold = float(ctx.parameters["min_suitable_threshold"])
    k_total = int(sample_days.shape[0])
    scores = np.ones(k_total, dtype=np.float64)

    if sp.moisture_field is not None and sp.moisture_bounds is not None:
        m_lo, m_hi = sp.moisture_bounds
        m_score = _trapezoid_response(seasonal_moistures, m_lo, m_hi, margin)
        assert isinstance(m_score, np.ndarray)
        scores *= m_score

    gs_st, gs_val, _ = ctx.sample_effective_raster_point("growing_season_days", x_m, y_m)
    if sp.growing_field is not None and sp.growing_bounds is not None:
        if gs_st == EpistemicState.UNKNOWN or gs_val is None:
            return _GrowingPeriodEvaluation(EpistemicState.UNKNOWN, None, None, None)
        g_score = float(_trapezoid_response(gs_val, sp.growing_bounds[0], sp.growing_bounds[1], margin))
        scores *= g_score

    el_st, el_val, _ = ctx.sample_effective_raster_point("elevation", x_m, y_m)
    if sp.elevation_bounds is not None:
        if el_st == EpistemicState.UNKNOWN or el_val is None:
            return _GrowingPeriodEvaluation(EpistemicState.UNKNOWN, None, None, None)
        e_score = float(_trapezoid_response(el_val, sp.elevation_bounds[0], sp.elevation_bounds[1], margin))
        scores *= e_score

    if sp.temp_bounds is not None:
        temp_bind = ctx.get_singleton_semantic(FieldSemantic.MEAN_ANNUAL_TEMP)
        lapse_bind = ctx.get_singleton_semantic(FieldSemantic.LAPSE_RATE)
        amp_bind = ctx.get_singleton_semantic(FieldSemantic.SEASONAL_TEMP_AMPLITUDE)
        lat_bind = ctx.get_singleton_semantic(FieldSemantic.REFERENCE_LATITUDE)
        if (
            not temp_bind.is_known
            or not isinstance(temp_bind.provenance.value, (int, float))
            or not lapse_bind.is_known
            or not isinstance(lapse_bind.provenance.value, (int, float))
            or el_st == EpistemicState.UNKNOWN
            or el_val is None
        ):
            return _GrowingPeriodEvaluation(EpistemicState.UNKNOWN, None, None, None)
        local_mean_t = float(temp_bind.provenance.value) - float(lapse_bind.provenance.value) * el_val
        if (
            amp_bind.is_known
            and isinstance(amp_bind.provenance.value, (int, float))
            and lat_bind.is_known
            and isinstance(lat_bind.provenance.value, (int, float))
        ):
            lat_factor = 0.5 + 0.5 * abs(math.sin(math.radians(float(lat_bind.provenance.value))))
            eff_amp = float(amp_bind.provenance.value) * lat_factor
            daily_t = local_mean_t + eff_amp * temp_offsets
        else:
            daily_t = np.full(k_total, local_mean_t, dtype=np.float64)
        t_lo, t_hi = sp.temp_bounds
        t_score = _trapezoid_response(daily_t, t_lo, t_hi, margin)
        assert isinstance(t_score, np.ndarray)
        scores *= t_score

    in_tol = scores >= threshold

    # Annual/seasonal crops with crop_maturation_days evaluate over their best growing window;
    # year-round perennial plants without crop_maturation_days evaluate over the full orbital year.
    period_days = (
        min(days_per_year, float(sp.maturation_days))
        if (sp.maturation_days is not None and sp.maturation_days > 0.0)
        else days_per_year
    )
    win_len = max(1, min(k_total, int(round(k_total * period_days / days_per_year))))

    doubled_scores = np.concatenate([scores, scores])
    doubled_tol = np.concatenate([in_tol, in_tol])

    best_mean = -1.0
    best_outside_frac = 1.0
    for start_idx in range(k_total):
        w_scores = doubled_scores[start_idx : start_idx + win_len]
        w_tol = doubled_tol[start_idx : start_idx + win_len]
        cand_mean = float(np.mean(w_scores))
        cand_outside = 1.0 - float(np.mean(w_tol.astype(np.float64)))
        if cand_mean > best_mean + 1e-9 or (
            abs(cand_mean - best_mean) <= 1e-9 and cand_outside < best_outside_frac
        ):
            best_mean = cand_mean
            best_outside_frac = cand_outside

    final_suit = float(np.float32(min(max(best_mean, 0.0), 1.0)))
    return _GrowingPeriodEvaluation(
        state=EpistemicState.DERIVED,
        suitability=final_suit,
        period_days=period_days,
        outside_tolerance_fraction=best_outside_frac,
    )


class PlantInstanceCheckRule(RulePlugin):
    """Evaluates placed habitat_species instances over their growing period without seasonal warning flip-flops."""

    _META = RuleMetadata(
        rule_id="eco.plant_instance_check",
        version="1.1.0",
        display_name="Placed Plant Habitat & Growing-Period Consistency",
        description=(
            "Evaluates placed instances of habitat_species archetypes against effective habitat suitability "
            "(judged across the plant's growing period when seasonal rainfall modulation is active), "
            "updating fields with semantic habitat_suitability and surfacing non-blocking warnings."
        ),
        update_mode=UpdateMode.STATELESS_DERIVED,
        halo_meters=0.0,
        inputs=[
            InputRef(kind="raster_layer_prefix", key="suitability__"),
            InputRef(kind="instance_role", key="habitat_species"),
        ],
        outputs=[
            OutputRef(
                kind="instance_property_semantic",
                key="habitat_suitability",
                si_unit="1",
                value_min=0.0,
                value_max=1.0,
                description="Growing-Period Habitat Suitability",
            ),
            OutputRef(
                kind="consistency_warning",
                key="plant_habitat",
                description="Non-blocking plant placement consistency warnings",
            ),
        ],
        parameters=[
            RuleParameterSpec(
                name="min_suitable_threshold",
                label="Minimum Viable Suitability Threshold",
                param_type=RuleParameterType.FLOAT,
                default=0.35,
                si_unit="1",
                min_value=0.01,
                max_value=1.0,
                description="Suitability threshold below which placed plant instances emit UNSUITABLE_HABITAT.",
            ),
            RuleParameterSpec(
                name="max_outside_tolerance_fraction",
                label="Maximum Growing-Period Outside-Tolerance Fraction",
                param_type=RuleParameterType.FLOAT,
                default=0.50,
                si_unit="1",
                min_value=0.0,
                max_value=1.0,
                description="Maximum fraction of the plant's growing period allowed outside tolerance before warning.",
            ),
            RuleParameterSpec(
                name="seasonal_margin_fallback",
                label="Fallback Shoulder Margin",
                param_type=RuleParameterType.FLOAT,
                default=0.20,
                si_unit="1",
                min_value=0.01,
                max_value=1.0,
                description="Default shoulder margin when eco.species_suitability config is unmodified.",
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
        threshold = float(ctx.parameters["min_suitable_threshold"])
        max_outside = float(ctx.parameters["max_outside_tolerance_fraction"])
        warnings: list[ConsistencyWarningDraft] = []
        prop_updates: list[tuple[str, str, Any]] = []

        for inst in ctx.list_non_singleton_instances():
            if inst.definition_id is None or inst.definition_version is None:
                continue
            try:
                defn = ctx.repo.get_definition(
                    ctx.world_id,
                    inst.definition_id,
                    inst.definition_version,
                    include_retracted=True,
                )
            except NotFoundError:
                continue

            sp = parse_species_habitat_spec(ctx, defn)
            if sp is None:
                continue

            derived_fields = _derived_suitability_fields_for_instance(ctx, inst)

            if inst.geometry is None:
                for fname in derived_fields:
                    prop_updates.append((inst.instance_id, fname, None))
                continue

            x_m, y_m = _representative_point(inst.geometry)
            gp_eval = _evaluate_growing_period_suitability(ctx, sp, x_m, y_m)
            suit_st = gp_eval.state
            suit_val = gp_eval.suitability

            effective_inst_state = suit_st
            effective_inst_val = suit_val
            is_inst_pinned = False
            for fname in derived_fields:
                prop_updates.append((inst.instance_id, fname, suit_val))
                existing_pv = inst.properties.get(fname)
                if (
                    existing_pv is not None
                    and existing_pv.epistemic_state == EpistemicState.PINNED
                    and isinstance(existing_pv.value, (int, float))
                ):
                    effective_inst_state = EpistemicState.PINNED
                    effective_inst_val = float(existing_pv.value)
                    is_inst_pinned = True

            outside_exceeded = (
                not is_inst_pinned
                and suit_st != EpistemicState.PINNED
                and gp_eval.outside_tolerance_fraction is not None
                and gp_eval.outside_tolerance_fraction > max_outside
            )

            if effective_inst_state == EpistemicState.UNKNOWN or effective_inst_val is None:
                cx, cy = ctx.point_chunk(x_m, y_m)
                warnings.append(
                    ConsistencyWarningDraft(
                        warning_id=f"warn_uncharted_{inst.instance_id}",
                        severity="warning",
                        target_kind="instance",
                        target_id=inst.instance_id,
                        x_m=x_m,
                        y_m=y_m,
                        code="UNCHARTED_LOCATION",
                        message=(
                            f"'{inst.name}' ({defn.name} v{defn.definition_version}) sits at "
                            f"({x_m:.1f}, {y_m:.1f}) m where environmental conditions are unknown/uncharted."
                        ),
                        details={
                            "instance_name": inst.name,
                            "definition_id": defn.definition_id,
                            "definition_version": defn.definition_version,
                            "chunk": [cx, cy],
                            "suitability_layer_id": sp.layer_id,
                        },
                    )
                )
            elif effective_inst_val < threshold or outside_exceeded:
                reason_msg = (
                    f"outside tolerance for {gp_eval.outside_tolerance_fraction * 100.0:.0f}% "
                    f"of its {gp_eval.period_days:.0f}-day growing period"
                    if outside_exceeded
                    and gp_eval.outside_tolerance_fraction is not None
                    and gp_eval.period_days is not None
                    else f"has suitability {effective_inst_val:.2f} below threshold {threshold:.2f}"
                )
                warnings.append(
                    ConsistencyWarningDraft(
                        warning_id=f"warn_unsuitable_{inst.instance_id}",
                        severity="warning",
                        target_kind="instance",
                        target_id=inst.instance_id,
                        x_m=x_m,
                        y_m=y_m,
                        code="UNSUITABLE_HABITAT",
                        message=(
                            f"'{inst.name}' ({defn.name} v{defn.definition_version}) at "
                            f"({x_m:.1f}, {y_m:.1f}) m is {reason_msg}."
                        ),
                        details={
                            "instance_name": inst.name,
                            "definition_id": defn.definition_id,
                            "definition_version": defn.definition_version,
                            "effective_suitability": round(effective_inst_val, 4),
                            "simulated_suitability": round(suit_val, 4)
                            if suit_val is not None
                            else None,
                            "threshold": threshold,
                            "growing_period_days": gp_eval.period_days,
                            "outside_tolerance_fraction": (
                                round(gp_eval.outside_tolerance_fraction, 4)
                                if gp_eval.outside_tolerance_fraction is not None
                                else None
                            ),
                            "suitability_layer_id": sp.layer_id,
                        },
                    )
                )

        return RuleEvaluationResult(
            instance_property_updates=prop_updates,
            warnings=warnings,
            replace_warnings_for_rule=True,
        )

    def explain(self, ctx: RuleReadContext, target: ExplainTarget) -> ExplainTrace:
        if target.instance_id is None:
            raise NotFoundError("instance_id is required to explain an instance property")
        inst = ctx.repo.get_instance(ctx.world_id, target.instance_id)
        field_name = target.field_name or "habitat_suitability"
        pv = inst.properties.get(field_name)

        if inst.definition_id is None or inst.definition_version is None:
            raise NotFoundError(
                f"Instance '{inst.instance_id}' is not bound to a species definition"
            )
        defn = ctx.repo.get_definition(
            ctx.world_id, inst.definition_id, inst.definition_version, include_retracted=True
        )
        sp = parse_species_habitat_spec(ctx, defn)
        if sp is None:
            raise NotFoundError(
                f"Definition '{defn.definition_id}@v{defn.definition_version}' is not on a 'habitat_species' archetype"
            )
        arch = sp.archetype

        threshold = float(ctx.parameters["min_suitable_threshold"])
        max_outside = float(ctx.parameters["max_outside_tolerance_fraction"])
        if inst.geometry is None:
            is_pinned = pv is not None and pv.epistemic_state == EpistemicState.PINNED
            return ExplainTrace(
                target=target,
                producing_rule_id=self._META.rule_id,
                producing_rule_version=self._META.version,
                producing_rule_name=self._META.display_name,
                halo_meters=0.0,
                epistemic_state=EpistemicState.PINNED if is_pinned else EpistemicState.UNKNOWN,
                effective_value=pv.value if (is_pinned and pv is not None) else None,
                si_unit="1",
                summary=f"'{inst.name}' has no planar geometry placed on the map yet.",
                inputs=[],
                parameters=self.parameter_terms(ctx),
                intermediate_terms=[],
                pin_comparison=ExplainPinComparison(
                    is_pinned=is_pinned,
                    effective_state=EpistemicState.PINNED if is_pinned else EpistemicState.UNKNOWN,
                    effective_value=pv.value if (is_pinned and pv is not None) else None,
                    simulated_state=EpistemicState.UNKNOWN,
                    simulated_value=None,
                    pinned_value=pv.value if (is_pinned and pv is not None) else None,
                    si_unit="1",
                ),
            )

        x_m, y_m = _representative_point(inst.geometry)
        gp_eval = _evaluate_growing_period_suitability(ctx, sp, x_m, y_m)
        suit_st = gp_eval.state
        suit_val = gp_eval.suitability
        sm_st, sm_val, _ = ctx.sample_effective_raster_point("soil_moisture", x_m, y_m)
        gs_st, gs_val, _ = ctx.sample_effective_raster_point("growing_season_days", x_m, y_m)
        el_st, el_val, _ = ctx.sample_effective_raster_point("elevation", x_m, y_m)

        is_pinned = pv is not None and pv.epistemic_state == EpistemicState.PINNED
        sim_state = EpistemicState.UNKNOWN if suit_val is None else EpistemicState.DERIVED
        final_state = EpistemicState.PINNED if is_pinned else sim_state
        final_val = pv.value if (is_pinned and pv is not None) else suit_val

        outside_exceeded = (
            not is_pinned
            and suit_st != EpistemicState.PINNED
            and gp_eval.outside_tolerance_fraction is not None
            and gp_eval.outside_tolerance_fraction > max_outside
        )

        status_code = "OK"
        if final_state == EpistemicState.UNKNOWN or final_val is None:
            status_code = "UNCHARTED_LOCATION"
        elif (
            isinstance(final_val, (int, float)) and float(final_val) < threshold
        ) or outside_exceeded:
            status_code = "UNSUITABLE_HABITAT"

        inputs = [
            ExplainInputTerm(
                name="placement_point",
                source=f"instance_geometry:{inst.instance_id}",
                epistemic_state=EpistemicState.AUTHORED,
                value=[round(x_m, 3), round(y_m, 3)],
                si_unit="m",
                note=(
                    f"Instance '{inst.name}' checked because archetype "
                    f"'{arch.archetype_id}@v{arch.archetype_version}' declares role 'habitat_species'"
                ),
            ),
            ExplainInputTerm(
                name=sp.layer_id,
                source=f"raster:{sp.layer_id}@({x_m:.1f}, {y_m:.1f})",
                epistemic_state=suit_st,
                value=suit_val,
                si_unit="1",
            ),
            ExplainInputTerm(
                name="soil_moisture",
                source=f"raster:soil_moisture@({x_m:.1f}, {y_m:.1f})",
                epistemic_state=sm_st,
                value=sm_val,
                si_unit="1",
            ),
            ExplainInputTerm(
                name="growing_season_days",
                source=f"raster:growing_season_days@({x_m:.1f}, {y_m:.1f})",
                epistemic_state=gs_st,
                value=gs_val,
                si_unit="day",
            ),
            ExplainInputTerm(
                name="elevation",
                source=f"raster:elevation@({x_m:.1f}, {y_m:.1f})",
                epistemic_state=el_st,
                value=el_val,
                si_unit="m",
            ),
        ]

        intermediates = [
            ExplainIntermediateTerm(
                name="habitat_status",
                label="Consistency Status",
                value=status_code,
                formula=f"UNCHARTED if unknown; UNSUITABLE if < {threshold:.2f} or outside_fraction > {max_outside:.2f}; else OK",
            )
        ]
        if gp_eval.period_days is not None and gp_eval.outside_tolerance_fraction is not None:
            intermediates.extend(
                [
                    ExplainIntermediateTerm(
                        name="growing_period_days",
                        label="Evaluated Growing Period",
                        value=round(gp_eval.period_days, 2),
                        si_unit="day",
                    ),
                    ExplainIntermediateTerm(
                        name="outside_tolerance_fraction",
                        label="Fraction of Growing Period Outside Tolerance",
                        value=round(gp_eval.outside_tolerance_fraction, 4),
                        si_unit="1",
                    ),
                ]
            )

        val_str = f"{float(final_val):.3f}" if isinstance(final_val, (int, float)) else "unknown"
        sim_str = f"{suit_val:.3f}" if suit_val is not None else "unknown"
        summary = (
            f"'{inst.name}' ({defn.name} v{defn.definition_version}) at ({x_m:.1f}, {y_m:.1f}) m -> "
            f"{field_name} = {val_str} [{status_code}]"
            + (f" (pinned override over simulated {sim_str})." if is_pinned else ".")
        )
        return ExplainTrace(
            target=target,
            producing_rule_id=self._META.rule_id,
            producing_rule_version=self._META.version,
            producing_rule_name=self._META.display_name,
            halo_meters=0.0,
            epistemic_state=final_state,
            effective_value=final_val,
            si_unit="1",
            summary=summary,
            inputs=inputs,
            parameters=self.parameter_terms(ctx),
            intermediate_terms=intermediates,
            pin_comparison=ExplainPinComparison(
                is_pinned=is_pinned,
                effective_state=final_state,
                effective_value=final_val,
                simulated_state=sim_state,
                simulated_value=suit_val,
                pinned_value=pv.value if (is_pinned and pv is not None) else None,
                si_unit="1",
            ),
        )
