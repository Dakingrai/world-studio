"""RulePlugin eco.species_suitability: per-species habitat suitability rasters."""

from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np

from world_studio.core.errors import NotFoundError
from world_studio.core.types import EpistemicState
from world_studio.schemas_entities.models import RuleParameterSpec, RuleParameterType
from world_studio.schemas_entities.semantics import FieldSemantic
from world_studio.simulation.plugin import (
    DerivedChunkResult,
    DerivedLayerSpec,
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
from world_studio.simulation.rules._shared import (
    SpeciesHabitatSpec,
    list_active_species_habitat_specs,
    parse_species_habitat_spec,
)
from world_studio.spatial.coords import chunk_cell_center, world_to_chunk_cell
from world_studio.spatial.raster import RasterTile

CELL_SIZE_M = 8.0


def _trapezoid_response(
    vals: np.ndarray | float,
    lo: float,
    hi: float,
    margin_frac: float,
) -> np.ndarray | float:
    """Return 1.0 inside [lo, hi], tapering linearly over shoulder width w to 0.0 outside."""
    span = (hi - lo) if math.isfinite(hi) else max(abs(lo), 1.0)
    shoulder = max(1e-6, margin_frac * max(span, 1e-4))
    if isinstance(vals, np.ndarray):
        score = np.ones_like(vals, dtype=np.float64)
        below = vals < lo
        if np.any(below):
            score[below] = np.clip(1.0 - (lo - vals[below]) / shoulder, 0.0, 1.0)
        if math.isfinite(hi):
            above = vals > hi
            if np.any(above):
                score[above] = np.clip(1.0 - (vals[above] - hi) / shoulder, 0.0, 1.0)
        return score

    v = float(vals)
    if v < lo:
        return max(0.0, 1.0 - (lo - v) / shoulder)
    if math.isfinite(hi) and v > hi:
        return max(0.0, 1.0 - (v - hi) / shoulder)
    return 1.0


class SpeciesSuitabilityRule(RulePlugin):
    """Derives chunked suitability__<definition_id>__v<ver> rasters (0..1) for habitat_species."""

    _META = RuleMetadata(
        rule_id="eco.species_suitability",
        version="1.0.0",
        display_name="Plant Species Habitat Suitability",
        description=(
            "Evaluates habitat_species definitions via explicit field semantics "
            "(habitat_moisture_range, habitat_growing_days_range/min, habitat_elevation_range, "
            "habitat_temperature_range) against effective upstream rasters."
        ),
        update_mode=UpdateMode.STATELESS_DERIVED,
        halo_meters=0.0,
        inputs=[
            InputRef(kind="raster_layer", key="soil_moisture"),
            InputRef(kind="raster_layer", key="growing_season_days"),
            InputRef(kind="raster_layer", key="elevation"),
            InputRef(kind="singleton_semantic", key="mean_annual_temp"),
            InputRef(kind="singleton_semantic", key="lapse_rate"),
            InputRef(kind="definition_role", key="habitat_species"),
        ],
        outputs=[
            OutputRef(
                kind="raster_layer_prefix",
                key="suitability__",
                cell_size_m=CELL_SIZE_M,
                si_unit="1",
                value_min=0.0,
                value_max=1.0,
                description="Species Habitat Suitability",
            )
        ],
        parameters=[
            RuleParameterSpec(
                name="tolerance_margin_fraction",
                label="Shoulder Tolerance Margin",
                param_type=RuleParameterType.FLOAT,
                default=0.20,
                si_unit="1",
                min_value=0.01,
                max_value=1.0,
                description="Fractional shoulder outside [min, max] where suitability tapers smoothly from 1 to 0.",
            ),
        ],
    )

    @property
    def metadata(self) -> RuleMetadata:
        return self._META

    def target_layer_specs(self, ctx: RuleReadContext) -> list[DerivedLayerSpec]:
        specs: list[DerivedLayerSpec] = []
        for sp in list_active_species_habitat_specs(ctx):
            d = sp.definition
            specs.append(
                DerivedLayerSpec(
                    layer_id=sp.layer_id,
                    name=f"Suitability: {d.name} (v{d.definition_version})",
                    cell_size_m=CELL_SIZE_M,
                    si_unit="1",
                    value_min=0.0,
                    value_max=1.0,
                    target_definition_id=d.definition_id,
                    target_definition_version=d.definition_version,
                )
            )
        return specs

    def evaluate(
        self,
        ctx: RuleReadContext,
        target_chunks: Sequence[tuple[int, int]] | None = None,
    ) -> RuleEvaluationResult:
        chunks = list(target_chunks) if target_chunks is not None else ctx.active_chunks()
        species_specs = list_active_species_habitat_specs(ctx)
        layer_specs = self.target_layer_specs(ctx)
        active_layer_ids = {s.layer_id for s in layer_specs}

        prune_ids = [
            ly.layer_id
            for ly in ctx.repo.list_raster_layers(ctx.world_id)
            if ly.kind == "derived"
            and ly.layer_id.startswith("suitability__")
            and ly.layer_id not in active_layer_ids
        ]

        if not chunks or not species_specs:
            return RuleEvaluationResult(
                derived_layers=layer_specs,
                prune_layer_ids=prune_ids,
            )

        n = int(round(ctx.chunk_size_m / CELL_SIZE_M))
        margin = float(ctx.parameters["tolerance_margin_fraction"])
        temp_bind = ctx.get_singleton_semantic(FieldSemantic.MEAN_ANNUAL_TEMP)
        lapse_bind = ctx.get_singleton_semantic(FieldSemantic.LAPSE_RATE)
        temp_and_lapse_known = (
            temp_bind.is_known
            and isinstance(temp_bind.provenance.value, (int, float))
            and lapse_bind.is_known
            and isinstance(lapse_bind.provenance.value, (int, float))
        )
        base_temp_k = float(temp_bind.provenance.value) if temp_and_lapse_known else 0.0  # type: ignore[arg-type]
        lapse_k_per_m = float(lapse_bind.provenance.value) if temp_and_lapse_known else 0.0  # type: ignore[arg-type]

        chunk_results: list[DerivedChunkResult] = []
        for cx, cy in chunks:
            sm_tile, _ = ctx.get_halo_padded_raster(
                "soil_moisture", cx=cx, cy=cy, target_cell_size_m=CELL_SIZE_M, halo_meters=0.0
            )
            gs_tile, _ = ctx.get_halo_padded_raster(
                "growing_season_days", cx=cx, cy=cy, target_cell_size_m=CELL_SIZE_M, halo_meters=0.0
            )
            el_tile, _ = ctx.get_halo_padded_raster(
                "elevation", cx=cx, cy=cy, target_cell_size_m=CELL_SIZE_M, halo_meters=0.0
            )

            for sp in species_specs:
                valid = np.ones((n, n), dtype=np.bool_)
                score = np.ones((n, n), dtype=np.float64)

                if sp.moisture_field is not None:
                    if sp.moisture_unknown or sp.moisture_bounds is None:
                        valid[:] = False
                    else:
                        valid &= sm_tile.valid
                        s = _trapezoid_response(
                            sm_tile.values.astype(np.float64),
                            sp.moisture_bounds[0],
                            sp.moisture_bounds[1],
                            margin,
                        )
                        score *= s

                if sp.growing_field is not None:
                    if sp.growing_unknown or sp.growing_bounds is None:
                        valid[:] = False
                    else:
                        valid &= gs_tile.valid
                        s = _trapezoid_response(
                            gs_tile.values.astype(np.float64),
                            sp.growing_bounds[0],
                            sp.growing_bounds[1],
                            margin,
                        )
                        score *= s

                if sp.elevation_bounds is not None:
                    valid &= el_tile.valid
                    s = _trapezoid_response(
                        el_tile.values.astype(np.float64),
                        sp.elevation_bounds[0],
                        sp.elevation_bounds[1],
                        margin,
                    )
                    score *= s

                if sp.temp_bounds is not None:
                    if not temp_and_lapse_known:
                        valid[:] = False
                    else:
                        valid &= el_tile.valid
                        local_t = base_temp_k - lapse_k_per_m * el_tile.values.astype(np.float64)
                        s = _trapezoid_response(
                            local_t,
                            sp.temp_bounds[0],
                            sp.temp_bounds[1],
                            margin,
                        )
                        score *= s

                out_vals = np.zeros((n, n), dtype=np.float32)
                if np.any(valid):
                    out_vals[valid] = np.clip(score[valid], 0.0, 1.0).astype(np.float32)
                chunk_results.append(
                    DerivedChunkResult(
                        sp.layer_id,
                        cx,
                        cy,
                        RasterTile(values=out_vals, valid=valid),
                    )
                )

        return RuleEvaluationResult(
            derived_layers=layer_specs,
            prune_layer_ids=prune_ids,
            chunk_results=chunk_results,
        )

    def _resolve_species_for_layer(
        self, ctx: RuleReadContext, layer_id: str
    ) -> SpeciesHabitatSpec:
        layer = ctx.find_raster_layer(layer_id)
        if (
            layer is not None
            and layer.target_definition_id is not None
            and layer.target_definition_version is not None
        ):
            defn = ctx.repo.get_definition(
                ctx.world_id,
                layer.target_definition_id,
                layer.target_definition_version,
                include_retracted=True,
            )
            sp = parse_species_habitat_spec(ctx, defn)
            if sp is not None:
                return sp

        if layer_id.startswith("suitability__") and "__v" in layer_id:
            rest = layer_id[len("suitability__") :]
            def_id, ver_str = rest.rsplit("__v", 1)
            defn = ctx.repo.get_definition(
                ctx.world_id, def_id, int(ver_str), include_retracted=True
            )
            sp = parse_species_habitat_spec(ctx, defn)
            if sp is not None:
                return sp

        raise NotFoundError(f"Could not resolve species definition for suitability layer '{layer_id}'")

    def explain(self, ctx: RuleReadContext, target: ExplainTarget) -> ExplainTrace:
        layer_id = str(target.layer_id or "")
        sp = self._resolve_species_for_layer(ctx, layer_id)
        d = sp.definition
        arch = sp.archetype

        x_m = float(target.x_m or 0.0)
        y_m = float(target.y_m or 0.0)
        cx, cy, col, row = world_to_chunk_cell(x_m, y_m, ctx.chunk_size_m, CELL_SIZE_M)
        cell_x, cell_y = chunk_cell_center(cx, cy, col, row, ctx.chunk_size_m, CELL_SIZE_M)

        sm_st, sm_val, _ = ctx.sample_effective_raster_point("soil_moisture", cell_x, cell_y)
        gs_st, gs_val, _ = ctx.sample_effective_raster_point("growing_season_days", cell_x, cell_y)
        el_st, el_val, _ = ctx.sample_effective_raster_point("elevation", cell_x, cell_y)
        eff_st, eff_val, _ = ctx.sample_effective_raster_point(layer_id, cell_x, cell_y)

        inputs: list[ExplainInputTerm] = [
            ExplainInputTerm(
                name="species_definition",
                source=f"definition:{d.definition_id}@v{d.definition_version}",
                epistemic_state=EpistemicState.AUTHORED,
                value=f"{d.name} (v{d.definition_version})",
                note=(
                    f"Definition '{d.name}' evaluated because archetype "
                    f"'{arch.archetype_id}@v{arch.archetype_version}' declares role 'habitat_species'"
                ),
            ),
            ExplainInputTerm(
                name="soil_moisture",
                source=f"raster:soil_moisture@({cell_x:.1f}, {cell_y:.1f})",
                epistemic_state=sm_st,
                value=sm_val,
                si_unit="1",
                note=(
                    f"Matched definition field '{sp.moisture_field}' via semantic 'habitat_moisture_range'"
                    if sp.moisture_field
                    else "Not declared on archetype"
                ),
            ),
            ExplainInputTerm(
                name="growing_season_days",
                source=f"raster:growing_season_days@({cell_x:.1f}, {cell_y:.1f})",
                epistemic_state=gs_st,
                value=gs_val,
                si_unit="day",
                note=(
                    f"Matched definition field '{sp.growing_field}' via semantic '{sp.growing_semantic.value}'"
                    if sp.growing_field and sp.growing_semantic
                    else "Not declared on archetype"
                ),
            ),
            ExplainInputTerm(
                name="elevation",
                source=f"raster:elevation@({cell_x:.1f}, {cell_y:.1f})",
                epistemic_state=el_st,
                value=el_val,
                si_unit="m",
                note=(
                    f"Matched definition field '{sp.elevation_field}' via semantic 'habitat_elevation_range'"
                    if sp.elevation_field
                    else "Not constrained by definition"
                ),
            ),
        ]

        margin = float(ctx.parameters["tolerance_margin_fraction"])
        intermediates: list[ExplainIntermediateTerm] = []
        unknown_reasons: list[str] = []
        if not ctx.is_chunk_active(cx, cy):
            unknown_reasons.append(f"chunk ({cx}, {cy}) is uncharted")

        factors: list[tuple[str, float]] = []

        if sp.moisture_field is not None:
            if sp.moisture_bounds is None or sm_st == EpistemicState.UNKNOWN or sm_val is None:
                unknown_reasons.append("soil_moisture is unknown")
            else:
                ms = float(
                    _trapezoid_response(
                        sm_val, sp.moisture_bounds[0], sp.moisture_bounds[1], margin
                    )
                )
                factors.append(("moisture_factor", ms))
                intermediates.append(
                    ExplainIntermediateTerm(
                        name="moisture_factor",
                        label="Soil Moisture Suitability Factor",
                        value=round(ms, 4),
                        si_unit="1",
                        formula=f"trapezoid({sm_val:.3f} in [{sp.moisture_bounds[0]}, {sp.moisture_bounds[1]}])",
                    )
                )

        if sp.growing_field is not None:
            if sp.growing_bounds is None or gs_st == EpistemicState.UNKNOWN or gs_val is None:
                unknown_reasons.append("growing_season_days is unknown")
            else:
                gs_s = float(
                    _trapezoid_response(
                        gs_val, sp.growing_bounds[0], sp.growing_bounds[1], margin
                    )
                )
                factors.append(("growing_season_factor", gs_s))
                hi_lbl = (
                    f"{sp.growing_bounds[1]:.1f}"
                    if math.isfinite(sp.growing_bounds[1])
                    else "+inf"
                )
                intermediates.append(
                    ExplainIntermediateTerm(
                        name="growing_season_factor",
                        label="Growing Season Suitability Factor",
                        value=round(gs_s, 4),
                        si_unit="1",
                        formula=f"trapezoid({gs_val:.1f} d in [{sp.growing_bounds[0]:.1f}, {hi_lbl}])",
                    )
                )

        if sp.elevation_bounds is not None:
            if el_st == EpistemicState.UNKNOWN or el_val is None:
                unknown_reasons.append("elevation is unknown")
            else:
                es = float(
                    _trapezoid_response(
                        el_val, sp.elevation_bounds[0], sp.elevation_bounds[1], margin
                    )
                )
                factors.append(("elevation_factor", es))
                intermediates.append(
                    ExplainIntermediateTerm(
                        name="elevation_factor",
                        label="Elevation Suitability Factor",
                        value=round(es, 4),
                        si_unit="1",
                        formula=f"trapezoid({el_val:.1f} m in [{sp.elevation_bounds[0]}, {sp.elevation_bounds[1]}])",
                    )
                )

        if sp.temp_bounds is not None:
            temp_bind = ctx.get_singleton_semantic(FieldSemantic.MEAN_ANNUAL_TEMP)
            lapse_bind = ctx.get_singleton_semantic(FieldSemantic.LAPSE_RATE)
            inputs.append(
                ExplainInputTerm(
                    name="mean_annual_temp",
                    source=temp_bind.source_label,
                    epistemic_state=temp_bind.provenance.epistemic_state,
                    value=temp_bind.provenance.value,
                    si_unit="K",
                    note=temp_bind.provenance_note,
                )
            )
            inputs.append(
                ExplainInputTerm(
                    name="lapse_rate",
                    source=lapse_bind.source_label,
                    epistemic_state=lapse_bind.provenance.epistemic_state,
                    value=lapse_bind.provenance.value,
                    si_unit="K/m",
                    note=lapse_bind.provenance_note,
                )
            )
            if (
                not temp_bind.is_known
                or not isinstance(temp_bind.provenance.value, (int, float))
                or not lapse_bind.is_known
                or not isinstance(lapse_bind.provenance.value, (int, float))
                or el_st == EpistemicState.UNKNOWN
                or el_val is None
            ):
                unknown_reasons.append("local temperature or lapse_rate is unknown")
            else:
                local_t = float(temp_bind.provenance.value) - float(lapse_bind.provenance.value) * el_val
                ts = float(
                    _trapezoid_response(local_t, sp.temp_bounds[0], sp.temp_bounds[1], margin)
                )
                factors.append(("temperature_factor", ts))
                intermediates.append(
                    ExplainIntermediateTerm(
                        name="temperature_factor",
                        label="Temperature Suitability Factor",
                        value=round(ts, 4),
                        si_unit="1",
                        formula=f"trapezoid({local_t:.2f} K in [{sp.temp_bounds[0]}, {sp.temp_bounds[1]}])",
                    )
                )

        is_pinned = eff_st == EpistemicState.PINNED
        if unknown_reasons:
            return ExplainTrace(
                target=target,
                producing_rule_id=self._META.rule_id,
                producing_rule_version=self._META.version,
                producing_rule_name=self._META.display_name,
                halo_meters=0.0,
                epistemic_state=EpistemicState.PINNED if is_pinned else EpistemicState.UNKNOWN,
                effective_value=eff_val if is_pinned else None,
                si_unit="1",
                summary=f"Suitability for {d.name} (v{d.definition_version}) is unknown ({', '.join(unknown_reasons)}).",
                inputs=inputs,
                parameters=self.parameter_terms(ctx),
                intermediate_terms=intermediates,
                pin_comparison=ExplainPinComparison(
                    is_pinned=is_pinned,
                    effective_state=EpistemicState.PINNED if is_pinned else EpistemicState.UNKNOWN,
                    effective_value=eff_val if is_pinned else None,
                    simulated_state=EpistemicState.UNKNOWN,
                    simulated_value=None,
                    pinned_value=eff_val if is_pinned else None,
                    si_unit="1",
                ),
            )

        prod = 1.0
        for _, fv in factors:
            prod *= fv
        sim_val = float(np.float32(min(max(prod, 0.0), 1.0)))
        final_state = EpistemicState.PINNED if is_pinned else EpistemicState.DERIVED
        final_val = eff_val if is_pinned else sim_val
        limiting = min(factors, key=lambda kv: kv[1])[0] if factors else "none"

        summary = (
            f"{d.name} (v{d.definition_version}) suitability at ({cell_x:.1f}, {cell_y:.1f}) m = "
            f"{final_val:.3f} (limiting factor: {limiting}"
            + (f"; pinned override over simulated {sim_val:.3f})." if is_pinned else ").")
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
                simulated_state=EpistemicState.DERIVED,
                simulated_value=sim_val,
                pinned_value=eff_val if is_pinned else None,
                si_unit="1",
            ),
        )
