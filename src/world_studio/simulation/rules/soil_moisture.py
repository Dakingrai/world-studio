"""RulePlugin env.soil_moisture: cross-chunk terrain slope & riparian water seepage."""

from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np

from world_studio.core.types import EpistemicState
from world_studio.schemas_entities.models import RuleParameterSpec, RuleParameterType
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
from world_studio.simulation.rules._shared import is_water_feature_instance
from world_studio.spatial.coords import chunk_bounds, chunk_cell_center, world_to_chunk_cell
from world_studio.spatial.geometry import distance_grid_to_geometry, distance_point_to_geometry
from world_studio.spatial.raster import RasterTile

CELL_SIZE_M = 8.0


def _compute_masked_slope_grid(
    elev_vals: np.ndarray,
    elev_valid: np.ndarray,
    *,
    halo_cells: int,
    interior_n: int,
    cell_size_m: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Compute (dz_dx, dz_dy, slope_m_per_m) across (interior_n, interior_n) using neighbor halo.

    Respects unknown masks strictly: uses central difference when both opposite neighbors are valid,
    one-sided difference when only one neighbor is valid, and 0.0 when isolated (never treating
    uncharted neighbors as 0.0m elevation!).
    """
    h = halo_cells
    n = interior_n
    z_c = elev_vals[h : h + n, h : h + n].astype(np.float64)
    v_c = elev_valid[h : h + n, h : h + n]

    z_e = elev_vals[h : h + n, h + 1 : h + n + 1].astype(np.float64)
    v_e = elev_valid[h : h + n, h + 1 : h + n + 1]
    z_w = elev_vals[h : h + n, h - 1 : h + n - 1].astype(np.float64)
    v_w = elev_valid[h : h + n, h - 1 : h + n - 1]

    z_n = elev_vals[h + 1 : h + n + 1, h : h + n].astype(np.float64)
    v_n = elev_valid[h + 1 : h + n + 1, h : h + n]
    z_s = elev_vals[h - 1 : h + n - 1, h : h + n].astype(np.float64)
    v_s = elev_valid[h - 1 : h + n - 1, h : h + n]

    dz_dx = np.zeros((n, n), dtype=np.float64)
    both_x = v_c & v_e & v_w
    only_e = v_c & v_e & ~v_w
    only_w = v_c & ~v_e & v_w
    dz_dx[both_x] = (z_e[both_x] - z_w[both_x]) / (2.0 * cell_size_m)
    dz_dx[only_e] = (z_e[only_e] - z_c[only_e]) / cell_size_m
    dz_dx[only_w] = (z_c[only_w] - z_w[only_w]) / cell_size_m

    dz_dy = np.zeros((n, n), dtype=np.float64)
    both_y = v_c & v_n & v_s
    only_n = v_c & v_n & ~v_s
    only_s = v_c & ~v_n & v_s
    dz_dy[both_y] = (z_n[both_y] - z_s[both_y]) / (2.0 * cell_size_m)
    dz_dy[only_n] = (z_n[only_n] - z_c[only_n]) / cell_size_m
    dz_dy[only_s] = (z_c[only_s] - z_s[only_s]) / cell_size_m

    slope = np.hypot(dz_dx, dz_dy)
    return dz_dx, dz_dy, slope


def _compact_seepage_kernel(
    dist_m: np.ndarray | float,
    *,
    halo_m: float,
    decay_m: float,
    boost: float,
) -> np.ndarray | float:
    """Smooth exponential seepage kernel vanishing continuously at dist_m >= halo_m."""
    if halo_m <= 0.0 or boost <= 0.0:
        if isinstance(dist_m, np.ndarray):
            return np.zeros_like(dist_m, dtype=np.float64)
        return 0.0
    tail = math.exp(-halo_m / max(decay_m, 1e-6))
    denom = max(1.0 - tail, 1e-9)
    if isinstance(dist_m, np.ndarray):
        out = np.zeros_like(dist_m, dtype=np.float64)
        mask = dist_m < halo_m
        if np.any(mask):
            raw = (np.exp(-dist_m[mask] / max(decay_m, 1e-6)) - tail) / denom
            out[mask] = boost * np.clip(raw, 0.0, 1.0)
        return out
    if dist_m >= halo_m:
        return 0.0
    raw_f = (math.exp(-dist_m / max(decay_m, 1e-6)) - tail) / denom
    return float(boost * min(max(raw_f, 0.0), 1.0))


class SoilMoistureRule(RulePlugin):
    """Derives soil moisture (0..1) from regional rainfall, cross-chunk slope, and water seepage."""

    _META = RuleMetadata(
        rule_id="env.soil_moisture",
        version="1.0.0",
        display_name="Soil Moisture (Slope & Water Seepage)",
        description=(
            "Derives chunked soil moisture fraction (0..1) from baseline annual rainfall, "
            "cross-chunk finite-difference terrain slope, and Euclidean proximity seepage "
            "from surface water features within seepage_halo_m."
        ),
        update_mode=UpdateMode.STATELESS_DERIVED,
        halo_meters=500.0,
        halo_param_name="seepage_halo_m",
        inputs=[
            InputRef(
                kind="singleton_field",
                key="mean_annual_rainfall_m",
                description="Regional baseline annual rainfall (m)",
            ),
            InputRef(
                kind="raster_layer",
                key="elevation",
                description="Planar terrain elevation raster (m)",
            ),
            InputRef(
                kind="instance_archetype",
                key="water:*",
                description="Planar surface water features (LineString/Polygon/Point)",
            ),
        ],
        outputs=[
            OutputRef(
                kind="raster_layer",
                key="soil_moisture",
                cell_size_m=CELL_SIZE_M,
                si_unit="1",
                value_min=0.0,
                value_max=1.0,
                description="Soil Moisture",
            )
        ],
        parameters=[
            RuleParameterSpec(
                name="seepage_halo_m",
                label="Water Seepage Halo Radius",
                param_type=RuleParameterType.FLOAT,
                default=500.0,
                si_unit="m",
                min_value=16.0,
                max_value=2000.0,
                description="Spatial influence radius for riparian water seepage & cross-chunk invalidation.",
            ),
            RuleParameterSpec(
                name="reference_rainfall_m",
                label="Reference Saturation Rainfall",
                param_type=RuleParameterType.FLOAT,
                default=1.2,
                si_unit="m",
                display_unit="mm",
                min_value=0.05,
                max_value=10.0,
                description="Annual rainfall corresponding to full baseline rainfall contribution.",
            ),
            RuleParameterSpec(
                name="rainfall_weight",
                label="Rainfall Baseline Weight",
                param_type=RuleParameterType.FLOAT,
                default=0.60,
                si_unit="1",
                min_value=0.0,
                max_value=1.0,
            ),
            RuleParameterSpec(
                name="water_seepage_boost",
                label="Riparian Seepage Boost",
                param_type=RuleParameterType.FLOAT,
                default=0.45,
                si_unit="1",
                min_value=0.0,
                max_value=1.0,
            ),
            RuleParameterSpec(
                name="seepage_decay_m",
                label="Seepage Exponential Decay Length",
                param_type=RuleParameterType.FLOAT,
                default=90.0,
                si_unit="m",
                min_value=5.0,
                max_value=1000.0,
            ),
            RuleParameterSpec(
                name="slope_drainage_factor",
                label="Slope Drainage Factor",
                param_type=RuleParameterType.FLOAT,
                default=0.55,
                si_unit="1",
                min_value=0.0,
                max_value=2.0,
            ),
        ],
    )

    @property
    def metadata(self) -> RuleMetadata:
        return self._META

    def target_layer_specs(self, ctx: RuleReadContext) -> list[DerivedLayerSpec]:
        return [
            DerivedLayerSpec(
                layer_id="soil_moisture",
                name="Soil Moisture",
                cell_size_m=CELL_SIZE_M,
                si_unit="1",
                value_min=0.0,
                value_max=1.0,
            )
        ]

    def evaluate(
        self,
        ctx: RuleReadContext,
        target_chunks: Sequence[tuple[int, int]] | None = None,
    ) -> RuleEvaluationResult:
        chunks = list(target_chunks) if target_chunks is not None else ctx.active_chunks()
        layer_specs = self.target_layer_specs(ctx)
        if not chunks:
            return RuleEvaluationResult(derived_layers=layer_specs)

        n = int(round(ctx.chunk_size_m / CELL_SIZE_M))
        _, rain_pv = ctx.get_singleton_field("mean_annual_rainfall_m")
        rain_known = (
            rain_pv.epistemic_state != EpistemicState.UNKNOWN
            and isinstance(rain_pv.value, (int, float))
        )

        halo_m = ctx.effective_halo_meters
        ref_rain = float(ctx.parameters["reference_rainfall_m"])
        rain_w = float(ctx.parameters["rainfall_weight"])
        boost = float(ctx.parameters["water_seepage_boost"])
        decay_m = float(ctx.parameters["seepage_decay_m"])
        drain_k = float(ctx.parameters["slope_drainage_factor"])

        results: list[DerivedChunkResult] = []
        for cx, cy in chunks:
            if not rain_known or ctx.find_raster_layer("elevation") is None:
                results.append(
                    DerivedChunkResult(
                        "soil_moisture",
                        cx,
                        cy,
                        RasterTile(
                            values=np.zeros((n, n), dtype=np.float32),
                            valid=np.zeros((n, n), dtype=np.bool_),
                        ),
                    )
                )
                continue

            assert isinstance(rain_pv.value, (int, float))
            rain_m = float(rain_pv.value)
            rain_term = rain_w * min(1.5, rain_m / max(ref_rain, 1e-6))

            # Need at least 1 neighbor cell halo for cross-chunk central-difference slope
            slope_halo_m = max(CELL_SIZE_M, halo_m)
            elev_pad, h = ctx.get_halo_padded_raster(
                "elevation",
                cx=cx,
                cy=cy,
                target_cell_size_m=CELL_SIZE_M,
                halo_meters=slope_halo_m,
            )
            interior_valid = elev_pad.valid[h : h + n, h : h + n].copy()
            if not np.any(interior_valid):
                results.append(
                    DerivedChunkResult(
                        "soil_moisture",
                        cx,
                        cy,
                        RasterTile(
                            values=np.zeros((n, n), dtype=np.float32),
                            valid=interior_valid,
                        ),
                    )
                )
                continue

            _, _, slope = _compute_masked_slope_grid(
                elev_pad.values,
                elev_pad.valid,
                halo_cells=h,
                interior_n=n,
                cell_size_m=CELL_SIZE_M,
            )
            drainage_penalty = drain_k * (slope / (1.0 + slope))

            # Query water features inside chunk bbox expanded by halo_m
            search_bbox = chunk_bounds(cx, cy, ctx.chunk_size_m).expanded(halo_m)
            water_instances = [
                inst
                for inst in ctx.query_spatial_instances(search_bbox)
                if is_water_feature_instance(ctx, inst)
            ]

            if water_instances and halo_m > 0.0:
                cols = (np.arange(n, dtype=np.float64) + 0.5) * CELL_SIZE_M + cx * ctx.chunk_size_m
                rows = (np.arange(n, dtype=np.float64) + 0.5) * CELL_SIZE_M + cy * ctx.chunk_size_m
                xs, ys = np.meshgrid(cols, rows)
                min_dist = np.full((n, n), np.inf, dtype=np.float64)
                for w_inst in water_instances:
                    assert w_inst.geometry is not None
                    min_dist = np.minimum(
                        min_dist, distance_grid_to_geometry(xs, ys, w_inst.geometry)
                    )
                seepage_arr = _compact_seepage_kernel(
                    min_dist, halo_m=halo_m, decay_m=decay_m, boost=boost
                )
                assert isinstance(seepage_arr, np.ndarray)
            else:
                seepage_arr = np.zeros((n, n), dtype=np.float64)

            moisture = np.clip(rain_term + seepage_arr - drainage_penalty, 0.0, 1.0)
            out_vals = np.zeros((n, n), dtype=np.float32)
            out_vals[interior_valid] = moisture[interior_valid].astype(np.float32)
            results.append(
                DerivedChunkResult(
                    "soil_moisture",
                    cx,
                    cy,
                    RasterTile(values=out_vals, valid=interior_valid),
                )
            )

        return RuleEvaluationResult(derived_layers=layer_specs, chunk_results=results)

    def explain(self, ctx: RuleReadContext, target: ExplainTarget) -> ExplainTrace:
        x_m = float(target.x_m or 0.0)
        y_m = float(target.y_m or 0.0)
        cx, cy, col, row = world_to_chunk_cell(x_m, y_m, ctx.chunk_size_m, CELL_SIZE_M)
        cell_x, cell_y = chunk_cell_center(cx, cy, col, row, ctx.chunk_size_m, CELL_SIZE_M)
        n = int(round(ctx.chunk_size_m / CELL_SIZE_M))

        arch_id, rain_pv = ctx.get_singleton_field("mean_annual_rainfall_m")
        rain_source = (
            f"singleton:{arch_id}.mean_annual_rainfall_m"
            if arch_id
            else "singleton:mean_annual_rainfall_m"
        )
        elev_state, elev_val, _ = ctx.sample_effective_raster_point("elevation", cell_x, cell_y)

        halo_m = ctx.effective_halo_meters
        search_bbox = chunk_bounds(cx, cy, ctx.chunk_size_m).expanded(halo_m)
        water_instances = (
            [
                inst
                for inst in ctx.query_spatial_instances(search_bbox)
                if is_water_feature_instance(ctx, inst)
            ]
            if ctx.is_chunk_active(cx, cy)
            else []
        )
        nearest_dist = math.inf
        nearest_name: str | None = None
        for w_inst in water_instances:
            assert w_inst.geometry is not None
            d = distance_point_to_geometry(cell_x, cell_y, w_inst.geometry)
            if d < nearest_dist:
                nearest_dist = d
                nearest_name = f"{w_inst.name} ({w_inst.instance_id})"

        inputs = [
            ExplainInputTerm(
                name="mean_annual_rainfall_m",
                source=rain_source,
                epistemic_state=rain_pv.epistemic_state,
                value=rain_pv.value,
                si_unit="m",
            ),
            ExplainInputTerm(
                name="elevation",
                source=f"raster:elevation@({cell_x:.1f}, {cell_y:.1f})",
                epistemic_state=elev_state,
                value=elev_val,
                si_unit="m",
            ),
            ExplainInputTerm(
                name="nearest_water_distance_m",
                source=f"instances:water_within_{halo_m:.0f}m",
                epistemic_state=EpistemicState.AUTHORED
                if nearest_name is not None
                else EpistemicState.AUTHORED,
                value=round(nearest_dist, 4) if math.isfinite(nearest_dist) else None,
                si_unit="m" if math.isfinite(nearest_dist) else None,
                note=f"Nearest: {nearest_name}"
                if nearest_name is not None
                else f"No surface water within {halo_m:.0f} m halo",
            ),
        ]

        eff_state, eff_val, _ = ctx.sample_effective_raster_point("soil_moisture", cell_x, cell_y)

        if (
            not ctx.is_chunk_active(cx, cy)
            or rain_pv.epistemic_state == EpistemicState.UNKNOWN
            or not isinstance(rain_pv.value, (int, float))
            or elev_state == EpistemicState.UNKNOWN
            or elev_val is None
        ):
            missing = []
            if not ctx.is_chunk_active(cx, cy):
                missing.append(f"chunk ({cx}, {cy}) is uncharted")
            if rain_pv.epistemic_state == EpistemicState.UNKNOWN:
                missing.append("mean_annual_rainfall_m is unknown")
            if elev_state == EpistemicState.UNKNOWN:
                missing.append("elevation is unknown")
            is_pinned = eff_state == EpistemicState.PINNED
            return ExplainTrace(
                target=target,
                producing_rule_id=self._META.rule_id,
                producing_rule_version=self._META.version,
                producing_rule_name=self._META.display_name,
                halo_meters=halo_m,
                epistemic_state=eff_state if is_pinned else EpistemicState.UNKNOWN,
                effective_value=eff_val if is_pinned else None,
                si_unit="1",
                summary="Unknown soil moisture because " + ", ".join(missing) + ".",
                inputs=inputs,
                parameters=self.parameter_terms(ctx),
                intermediate_terms=[],
                pin_comparison=ExplainPinComparison(
                    is_pinned=is_pinned,
                    effective_state=eff_state if is_pinned else EpistemicState.UNKNOWN,
                    effective_value=eff_val if is_pinned else None,
                    simulated_state=EpistemicState.UNKNOWN,
                    simulated_value=None,
                    pinned_value=eff_val if is_pinned else None,
                    si_unit="1",
                ),
            )

        # Compute exact point slope across chunk boundary using 1-cell halo
        elev_pad, h = ctx.get_halo_padded_raster(
            "elevation",
            cx=cx,
            cy=cy,
            target_cell_size_m=CELL_SIZE_M,
            halo_meters=CELL_SIZE_M,
        )
        dz_dx_grid, dz_dy_grid, slope_grid = _compute_masked_slope_grid(
            elev_pad.values,
            elev_pad.valid,
            halo_cells=h,
            interior_n=n,
            cell_size_m=CELL_SIZE_M,
        )
        dz_dx = float(dz_dx_grid[row, col])
        dz_dy = float(dz_dy_grid[row, col])
        slope = float(slope_grid[row, col])

        ref_rain = float(ctx.parameters["reference_rainfall_m"])
        rain_w = float(ctx.parameters["rainfall_weight"])
        boost = float(ctx.parameters["water_seepage_boost"])
        decay_m = float(ctx.parameters["seepage_decay_m"])
        drain_k = float(ctx.parameters["slope_drainage_factor"])

        rain_term = rain_w * min(1.5, float(rain_pv.value) / max(ref_rain, 1e-6))
        seepage_val = float(
            _compact_seepage_kernel(nearest_dist, halo_m=halo_m, decay_m=decay_m, boost=boost)
        )
        drainage_penalty = drain_k * (slope / (1.0 + slope))
        sim_moisture = float(np.float32(min(max(rain_term + seepage_val - drainage_penalty, 0.0), 1.0)))

        is_pinned = eff_state == EpistemicState.PINNED
        final_state = EpistemicState.PINNED if is_pinned else EpistemicState.DERIVED
        final_val = eff_val if is_pinned else sim_moisture

        intermediates = [
            ExplainIntermediateTerm(
                name="dz_dx",
                label="East-West Elevation Gradient",
                value=round(dz_dx, 6),
                si_unit="m/m",
                formula="(z_east - z_west) / (2 * cell_size_m)",
            ),
            ExplainIntermediateTerm(
                name="dz_dy",
                label="North-South Elevation Gradient",
                value=round(dz_dy, 6),
                si_unit="m/m",
                formula="(z_north - z_south) / (2 * cell_size_m)",
            ),
            ExplainIntermediateTerm(
                name="terrain_slope",
                label="Terrain Slope Magnitude",
                value=round(slope, 6),
                si_unit="m/m",
                formula="sqrt(dz_dx^2 + dz_dy^2)",
            ),
            ExplainIntermediateTerm(
                name="rainfall_baseline_term",
                label="Rainfall Baseline Contribution",
                value=round(rain_term, 5),
                si_unit="1",
                formula="rainfall_weight * min(1.5, mean_annual_rainfall_m / reference_rainfall_m)",
            ),
            ExplainIntermediateTerm(
                name="water_seepage_term",
                label="Riparian Water Seepage Contribution",
                value=round(seepage_val, 5),
                si_unit="1",
                formula="water_seepage_boost * (exp(-d/decay) - exp(-halo/decay)) / (1 - exp(-halo/decay))",
            ),
            ExplainIntermediateTerm(
                name="slope_drainage_penalty",
                label="Slope Runoff Drainage Penalty",
                value=round(drainage_penalty, 5),
                si_unit="1",
                formula="slope_drainage_factor * (slope / (1 + slope))",
            ),
        ]

        summary = (
            f"Soil moisture at ({cell_x:.1f}, {cell_y:.1f}) m = {final_val:.3f} "
            f"(rainfall +{rain_term:.3f}, water seepage +{seepage_val:.3f}, "
            f"slope drainage -{drainage_penalty:.3f}"
            + (f"; pinned override over simulated {sim_moisture:.3f})" if is_pinned else ").")
        )
        return ExplainTrace(
            target=target,
            producing_rule_id=self._META.rule_id,
            producing_rule_version=self._META.version,
            producing_rule_name=self._META.display_name,
            halo_meters=halo_m,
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
                simulated_value=sim_moisture,
                pinned_value=eff_val if is_pinned else None,
                si_unit="1",
            ),
        )
