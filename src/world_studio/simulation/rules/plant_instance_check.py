"""RulePlugin eco.plant_instance_check: placed plant suitability & non-blocking consistency warnings."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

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
from world_studio.simulation.rules._shared import parse_species_habitat_spec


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


class PlantInstanceCheckRule(RulePlugin):
    """Evaluates placed habitat_species instances against effective suitability rasters."""

    _META = RuleMetadata(
        rule_id="eco.plant_instance_check",
        version="1.0.0",
        display_name="Placed Plant Habitat & Epistemic Consistency",
        description=(
            "Evaluates placed instances of habitat_species archetypes against their bound species "
            "version's effective suitability raster, updating fields with semantic "
            "habitat_suitability and surfacing non-blocking warnings."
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
                description="Local Habitat Suitability",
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
            )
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

            # If instance has no geometry (e.g. unplaced or clear_geometry=True), reset derived
            # suitability to None (UNKNOWN) so stale derived values never linger!
            if inst.geometry is None:
                for fname in derived_fields:
                    prop_updates.append((inst.instance_id, fname, None))
                continue

            x_m, y_m = _representative_point(inst.geometry)
            suit_st, suit_val, _ = ctx.sample_effective_raster_point(sp.layer_id, x_m, y_m)

            effective_inst_state = suit_st
            effective_inst_val = suit_val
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
            elif effective_inst_val < threshold:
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
                            f"({x_m:.1f}, {y_m:.1f}) m has suitability {effective_inst_val:.2f} "
                            f"below threshold {threshold:.2f}."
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
        suit_st, suit_val, _ = ctx.sample_effective_raster_point(sp.layer_id, x_m, y_m)
        sm_st, sm_val, _ = ctx.sample_effective_raster_point("soil_moisture", x_m, y_m)
        gs_st, gs_val, _ = ctx.sample_effective_raster_point("growing_season_days", x_m, y_m)
        el_st, el_val, _ = ctx.sample_effective_raster_point("elevation", x_m, y_m)

        is_pinned = pv is not None and pv.epistemic_state == EpistemicState.PINNED
        sim_state = EpistemicState.UNKNOWN if suit_val is None else EpistemicState.DERIVED
        final_state = EpistemicState.PINNED if is_pinned else sim_state
        final_val = pv.value if (is_pinned and pv is not None) else suit_val

        status_code = "OK"
        if final_state == EpistemicState.UNKNOWN or final_val is None:
            status_code = "UNCHARTED_LOCATION"
        elif isinstance(final_val, (int, float)) and float(final_val) < threshold:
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
                formula=f"UNCHARTED if unknown; UNSUITABLE if < {threshold:.2f}; else OK",
            )
        ]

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
