"""RulePlugin env.soil_moisture: wet/dry seasonal rainfall, cross-chunk terrain slope & riparian seepage."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from world_studio.core.types import EpistemicState
from world_studio.schemas_entities.models import (
    InstanceRecord,
    RegisteredArchetype,
    RuleParameterSpec,
    RuleParameterType,
)
from world_studio.schemas_entities.semantics import ArchetypeRole, FieldSemantic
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
    SingletonSemanticBinding,
    UpdateMode,
)
from world_studio.simulation.rules._shared import (
    list_archetypes_with_role,
    match_surface_water_instance,
)
from world_studio.spatial.coords import chunk_bounds, chunk_cell_center, world_to_chunk_cell
from world_studio.spatial.geometry import distance_grid_to_geometry, distance_point_to_geometry
from world_studio.spatial.raster import RasterTile

CELL_SIZE_M = 8.0


@dataclass(frozen=True)
class _ResolvedRainfallState:
    ready: bool
    missing_reasons: list[str]
    rain_bind: SingletonSemanticBinding
    amp_bind: SingletonSemanticBinding
    peak_bind: SingletonSemanticBinding
    day_len_bind: SingletonSemanticBinding
    days_yr_bind: SingletonSemanticBinding
    seasonality_declared: bool
    orbital_day: float | None
    seasonal_multiplier: float
    effective_rainfall_m: float


def _resolve_rainfall_at_clock(ctx: RuleReadContext) -> _ResolvedRainfallState:
    rain_bind = ctx.get_singleton_semantic(FieldSemantic.MEAN_ANNUAL_RAINFALL)
    amp_bind = ctx.get_singleton_semantic(FieldSemantic.SEASONAL_RAINFALL_AMPLITUDE)
    peak_bind = ctx.get_singleton_semantic(FieldSemantic.WET_SEASON_PEAK_DAY)
    day_len_bind = ctx.get_singleton_semantic(FieldSemantic.DAY_LENGTH)
    days_yr_bind = ctx.get_singleton_semantic(FieldSemantic.DAYS_PER_YEAR)

    missing: list[str] = []
    if not rain_bind.is_bound:
        missing.append("singleton semantic 'mean_annual_rainfall' is unbound")
    elif not rain_bind.is_known or not isinstance(rain_bind.provenance.value, (int, float)):
        missing.append("mean_annual_rainfall is unknown")

    seasonality_declared = amp_bind.is_bound
    orbital_day: float | None = None
    seasonal_mult = 1.0

    if seasonality_declared:
        if not amp_bind.is_known or not isinstance(amp_bind.provenance.value, (int, float)):
            missing.append("seasonal_rainfall_amplitude is unknown")
        else:
            amp = float(amp_bind.provenance.value)
            if (
                day_len_bind.is_known
                and isinstance(day_len_bind.provenance.value, (int, float))
                and days_yr_bind.is_known
                and isinstance(days_yr_bind.provenance.value, (int, float))
            ):
                day_len_s = float(day_len_bind.provenance.value)
                days_per_year = float(days_yr_bind.provenance.value)
                if day_len_s > 0.0 and days_per_year > 0.0:
                    elapsed_s = float(ctx.clock.current_tick) * float(ctx.clock.seconds_per_tick)
                    total_days = elapsed_s / day_len_s
                    raw_day = total_days - math.floor(total_days / days_per_year) * days_per_year
                    orbital_day = float(math.floor(raw_day + 1e-9))
                    if orbital_day >= days_per_year:
                        orbital_day = 0.0

            if amp > 0.0:
                if not peak_bind.is_bound:
                    missing.append("singleton semantic 'wet_season_peak_day' is unbound")
                elif not peak_bind.is_known or not isinstance(
                    peak_bind.provenance.value, (int, float)
                ):
                    missing.append("wet_season_peak_day is unknown")
                if not day_len_bind.is_bound:
                    missing.append("singleton semantic 'day_length' is unbound")
                elif not day_len_bind.is_known:
                    missing.append("day_length is unknown")
                if not days_yr_bind.is_bound:
                    missing.append("singleton semantic 'days_per_year' is unbound")
                elif not days_yr_bind.is_known:
                    missing.append("days_per_year is unknown")

                if not missing and orbital_day is not None:
                    wet_peak = float(peak_bind.provenance.value)  # type: ignore[arg-type]
                    days_yr = float(days_yr_bind.provenance.value)  # type: ignore[arg-type]
                    phase_rad = 2.0 * math.pi * (orbital_day - wet_peak) / days_yr
                    seasonal_mult = max(0.0, 1.0 + amp * math.cos(phase_rad))

    if missing:
        return _ResolvedRainfallState(
            ready=False,
            missing_reasons=missing,
            rain_bind=rain_bind,
            amp_bind=amp_bind,
            peak_bind=peak_bind,
            day_len_bind=day_len_bind,
            days_yr_bind=days_yr_bind,
            seasonality_declared=seasonality_declared,
            orbital_day=orbital_day,
            seasonal_multiplier=1.0,
            effective_rainfall_m=0.0,
        )

    mean_rain_m = float(rain_bind.provenance.value)  # type: ignore[arg-type]
    return _ResolvedRainfallState(
        ready=True,
        missing_reasons=[],
        rain_bind=rain_bind,
        amp_bind=amp_bind,
        peak_bind=peak_bind,
        day_len_bind=day_len_bind,
        days_yr_bind=days_yr_bind,
        seasonality_declared=seasonality_declared,
        orbital_day=orbital_day,
        seasonal_multiplier=seasonal_mult,
        effective_rainfall_m=mean_rain_m * seasonal_mult,
    )


def _compute_masked_slope_grid(
    elev_vals: np.ndarray,
    elev_valid: np.ndarray,
    *,
    halo_cells: int,
    interior_n: int,
    cell_size_m: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Compute (dz_dx, dz_dy, slope_m_per_m) across (interior_n, interior_n) using neighbor halo."""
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


def sample_seasonal_point_moistures(
    ctx: RuleReadContext,
    x_m: float,
    y_m: float,
    sample_days: np.ndarray,
) -> np.ndarray | None:
    """Evaluate unpinned seasonal soil moisture across orbital sample_days at (x_m, y_m).

    Returns None when rainfall seasonality is unbound/zero, inputs are unknown, or soil_moisture
    is PINNED at (x_m, y_m) (in which case callers use the single effective raster sample).
    """
    cx, cy, col, row = world_to_chunk_cell(x_m, y_m, ctx.chunk_size_m, CELL_SIZE_M)
    if not ctx.is_chunk_active(cx, cy):
        return None
    cell_x, cell_y = chunk_cell_center(cx, cy, col, row, ctx.chunk_size_m, CELL_SIZE_M)

    sm_state, _, _ = ctx.sample_effective_raster_point("soil_moisture", cell_x, cell_y)
    if sm_state == EpistemicState.PINNED:
        return None

    elev_state, elev_val, _ = ctx.sample_effective_raster_point("elevation", cell_x, cell_y)
    if elev_state == EpistemicState.UNKNOWN or elev_val is None:
        return None

    rain_state = _resolve_rainfall_at_clock(ctx)
    if (
        not rain_state.ready
        or not rain_state.seasonality_declared
        or not isinstance(rain_state.amp_bind.provenance.value, (int, float))
    ):
        return None
    amp = float(rain_state.amp_bind.provenance.value)
    if amp <= 0.0 or not rain_state.peak_bind.is_known or not rain_state.days_yr_bind.is_known:
        return None

    rc_map = {rc.rule_id: rc for rc in ctx.repo.list_rule_configs(ctx.world_id)}
    sm_rc = rc_map.get("env.soil_moisture")
    sm_rule = SoilMoistureRule()
    sm_params = sm_rule.resolve_parameters(sm_rc.parameters if sm_rc is not None else None)
    halo_m = sm_rule.effective_halo_meters(sm_rc.parameters if sm_rc is not None else None)

    n = int(round(ctx.chunk_size_m / CELL_SIZE_M))
    elev_pad, h = ctx.get_halo_padded_raster(
        "elevation",
        cx=cx,
        cy=cy,
        target_cell_size_m=CELL_SIZE_M,
        halo_meters=CELL_SIZE_M,
    )
    _, _, slope_grid = _compute_masked_slope_grid(
        elev_pad.values,
        elev_pad.valid,
        halo_cells=h,
        interior_n=n,
        cell_size_m=CELL_SIZE_M,
    )
    slope = float(slope_grid[row, col])

    nearest_dist = math.inf
    water_archetypes = list_archetypes_with_role(ctx, ArchetypeRole.SURFACE_WATER)
    if water_archetypes and halo_m > 0.0:
        search_bbox = chunk_bounds(cx, cy, ctx.chunk_size_m).expanded(halo_m)
        for cand in ctx.query_spatial_instances(search_bbox):
            ok, _ = match_surface_water_instance(ctx, cand)
            if ok and cand.geometry is not None:
                d = distance_point_to_geometry(cell_x, cell_y, cand.geometry)
                if d < nearest_dist:
                    nearest_dist = d

    ref_rain = float(sm_params["reference_rainfall_m"])
    max_sat_ratio = float(sm_params["max_rainfall_saturation_ratio"])
    rain_w = float(sm_params["rainfall_weight"])
    boost = float(sm_params["water_seepage_boost"])
    decay_m = float(sm_params["seepage_decay_m"])
    drain_k = float(sm_params["slope_drainage_factor"])

    seepage_val = float(
        _compact_seepage_kernel(nearest_dist, halo_m=halo_m, decay_m=decay_m, boost=boost)
    )
    drainage_penalty = drain_k * (slope / (1.0 + slope))

    mean_rain_m = float(rain_state.rain_bind.provenance.value)  # type: ignore[arg-type]
    wet_peak = float(rain_state.peak_bind.provenance.value)  # type: ignore[arg-type]
    days_yr = float(rain_state.days_yr_bind.provenance.value)  # type: ignore[arg-type]

    phases = 2.0 * math.pi * (sample_days - wet_peak) / days_yr
    mults = np.maximum(0.0, 1.0 + amp * np.cos(phases))
    eff_rains = mean_rain_m * mults
    rain_terms = rain_w * np.minimum(max_sat_ratio, eff_rains / max(ref_rain, 1e-6))
    return np.clip(rain_terms + seepage_val - drainage_penalty, 0.0, 1.0)


class SoilMoistureRule(RulePlugin):
    """Derives soil moisture (0..1) from seasonal rainfall, cross-chunk slope, and water seepage."""

    _META = RuleMetadata(
        rule_id="env.soil_moisture",
        version="1.1.0",
        display_name="Soil Moisture (Seasonal Rainfall, Slope & Water Seepage)",
        description=(
            "Derives chunked soil moisture fraction (0..1) from regional rainfall "
            "(modulated across wet/dry orbital days when seasonal_rainfall_amplitude is declared), "
            "cross-chunk terrain slope, and riparian seepage from surface_water instances."
        ),
        update_mode=UpdateMode.STATELESS_DERIVED,
        halo_meters=500.0,
        halo_param_name="seepage_halo_m",
        inputs=[
            InputRef(
                kind="singleton_semantic",
                key="mean_annual_rainfall",
                description="Regional baseline annual rainfall (m)",
            ),
            InputRef(
                kind="singleton_semantic",
                key="seasonal_rainfall_amplitude",
                optional=True,
                description="Optional wet/dry seasonal rainfall amplitude in [0, 1]",
            ),
            InputRef(
                kind="singleton_semantic",
                key="wet_season_peak_day",
                optional=True,
                description="Optional orbital day of peak wet-season rainfall",
            ),
            InputRef(
                kind="singleton_semantic",
                key="day_length",
                optional=True,
                description="World day length (s) for orbital-day rainfall modulation",
            ),
            InputRef(
                kind="singleton_semantic",
                key="days_per_year",
                optional=True,
                description="World orbital year length (day) for seasonal rainfall phase",
            ),
            InputRef(
                kind="world_clock",
                key="orbital_day",
                optional=True,
                description="Current world clock tick for wet/dry seasonal moisture",
            ),
            InputRef(
                kind="raster_layer",
                key="elevation",
                description="Planar terrain elevation raster (m)",
            ),
            InputRef(
                kind="instance_role",
                key="surface_water",
                description="Planar surface water features declaring roles: [surface_water]",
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
                description="Annualized rainfall rate corresponding to full baseline rainfall contribution.",
            ),
            RuleParameterSpec(
                name="max_rainfall_saturation_ratio",
                label="Maximum Rainfall Saturation Ratio",
                param_type=RuleParameterType.FLOAT,
                default=1.5,
                si_unit="1",
                min_value=0.1,
                max_value=5.0,
                description="Upper cap on effective_rainfall / reference_rainfall_m before rainfall_weight scaling.",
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
        rain_state = _resolve_rainfall_at_clock(ctx)

        halo_m = ctx.effective_halo_meters
        ref_rain = float(ctx.parameters["reference_rainfall_m"])
        max_sat_ratio = float(ctx.parameters["max_rainfall_saturation_ratio"])
        rain_w = float(ctx.parameters["rainfall_weight"])
        boost = float(ctx.parameters["water_seepage_boost"])
        decay_m = float(ctx.parameters["seepage_decay_m"])
        drain_k = float(ctx.parameters["slope_drainage_factor"])

        results: list[DerivedChunkResult] = []
        for cx, cy in chunks:
            if not rain_state.ready or ctx.find_raster_layer("elevation") is None:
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

            rain_m = rain_state.effective_rainfall_m
            rain_term = rain_w * min(max_sat_ratio, rain_m / max(ref_rain, 1e-6))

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

            search_bbox = chunk_bounds(cx, cy, ctx.chunk_size_m).expanded(halo_m)
            water_instances = [
                inst
                for inst in ctx.query_spatial_instances(search_bbox)
                if match_surface_water_instance(ctx, inst)[0]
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

        rain_state = _resolve_rainfall_at_clock(ctx)
        rain_bind = rain_state.rain_bind
        elev_state, elev_val, _ = ctx.sample_effective_raster_point("elevation", cell_x, cell_y)

        halo_m = ctx.effective_halo_meters
        water_archetypes = list_archetypes_with_role(ctx, ArchetypeRole.SURFACE_WATER)
        search_bbox = chunk_bounds(cx, cy, ctx.chunk_size_m).expanded(halo_m)
        matched_waters: list[tuple[InstanceRecord, RegisteredArchetype]] = []
        if ctx.is_chunk_active(cx, cy) and water_archetypes:
            for cand in ctx.query_spatial_instances(search_bbox):
                ok, w_arch = match_surface_water_instance(ctx, cand)
                if ok and w_arch is not None:
                    matched_waters.append((cand, w_arch))

        nearest_dist = math.inf
        nearest_inst: InstanceRecord | None = None
        nearest_arch: RegisteredArchetype | None = None
        for w_inst, w_arch in matched_waters:
            assert w_inst.geometry is not None
            d = distance_point_to_geometry(cell_x, cell_y, w_inst.geometry)
            if d < nearest_dist:
                nearest_dist = d
                nearest_inst = w_inst
                nearest_arch = w_arch

        if nearest_inst is not None and nearest_arch is not None:
            water_note = (
                f"Instance '{nearest_inst.name}' ({nearest_inst.instance_id}) counted as water "
                f"because archetype '{nearest_arch.archetype_id}@v{nearest_arch.archetype_version}' "
                f"declares role 'surface_water'"
            )
            water_state = EpistemicState.AUTHORED
        elif not water_archetypes:
            water_note = "Unbound: 0 registered archetypes declare role 'surface_water'"
            water_state = EpistemicState.UNKNOWN
        else:
            arch_names = ", ".join(
                f"{a.archetype_id}@v{a.archetype_version}" for a in water_archetypes
            )
            water_note = (
                f"No instances of surface_water archetypes ({arch_names}) within {halo_m:.0f} m halo"
            )
            water_state = EpistemicState.AUTHORED

        inputs = [
            ExplainInputTerm(
                name="mean_annual_rainfall",
                source=rain_bind.source_label,
                epistemic_state=rain_bind.provenance.epistemic_state,
                value=rain_bind.provenance.value,
                si_unit="m",
                note=rain_bind.provenance_note,
            ),
            ExplainInputTerm(
                name="elevation",
                source=f"raster:elevation@({cell_x:.1f}, {cell_y:.1f})",
                epistemic_state=elev_state,
                value=elev_val,
                si_unit="m",
            ),
            ExplainInputTerm(
                name="nearest_surface_water_distance_m",
                source=f"instance_role:surface_water(within_{halo_m:.0f}m)",
                epistemic_state=water_state,
                value=round(nearest_dist, 4) if math.isfinite(nearest_dist) else None,
                si_unit="m" if math.isfinite(nearest_dist) else None,
                note=water_note,
            ),
        ]
        if rain_state.seasonality_declared:
            inputs.append(
                ExplainInputTerm(
                    name="seasonal_rainfall_amplitude",
                    source=rain_state.amp_bind.source_label,
                    epistemic_state=rain_state.amp_bind.provenance.epistemic_state,
                    value=rain_state.amp_bind.provenance.value,
                    si_unit="1",
                    note=rain_state.amp_bind.provenance_note,
                )
            )
            if rain_state.peak_bind.is_bound:
                inputs.append(
                    ExplainInputTerm(
                        name="wet_season_peak_day",
                        source=rain_state.peak_bind.source_label,
                        epistemic_state=rain_state.peak_bind.provenance.epistemic_state,
                        value=rain_state.peak_bind.provenance.value,
                        si_unit="day",
                        note=rain_state.peak_bind.provenance_note,
                    )
                )

        eff_state, eff_val, _ = ctx.sample_effective_raster_point("soil_moisture", cell_x, cell_y)

        if (
            not ctx.is_chunk_active(cx, cy)
            or not rain_state.ready
            or elev_state == EpistemicState.UNKNOWN
            or elev_val is None
        ):
            missing = []
            if not ctx.is_chunk_active(cx, cy):
                missing.append(f"chunk ({cx}, {cy}) is uncharted")
            missing.extend(rain_state.missing_reasons)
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
        max_sat_ratio = float(ctx.parameters["max_rainfall_saturation_ratio"])
        rain_w = float(ctx.parameters["rainfall_weight"])
        boost = float(ctx.parameters["water_seepage_boost"])
        decay_m = float(ctx.parameters["seepage_decay_m"])
        drain_k = float(ctx.parameters["slope_drainage_factor"])

        eff_rain_m = rain_state.effective_rainfall_m
        rain_term = rain_w * min(max_sat_ratio, eff_rain_m / max(ref_rain, 1e-6))
        seepage_val = float(
            _compact_seepage_kernel(nearest_dist, halo_m=halo_m, decay_m=decay_m, boost=boost)
        )
        drainage_penalty = drain_k * (slope / (1.0 + slope))
        sim_moisture = float(
            np.float32(min(max(rain_term + seepage_val - drainage_penalty, 0.0), 1.0))
        )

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
        ]
        if rain_state.seasonality_declared:
            intermediates.extend(
                [
                    ExplainIntermediateTerm(
                        name="orbital_day_of_year",
                        label="Current Orbital Day of Year",
                        value=round(rain_state.orbital_day or 0.0, 4),
                        si_unit="day",
                        formula="(current_tick * seconds_per_tick / day_length) mod days_per_year",
                    ),
                    ExplainIntermediateTerm(
                        name="seasonal_rainfall_multiplier",
                        label="Seasonal Rainfall Multiplier",
                        value=round(rain_state.seasonal_multiplier, 5),
                        si_unit="1",
                        formula="max(0, 1 + seasonal_rainfall_amplitude * cos(2*pi*(day - wet_season_peak_day)/days_per_year))",
                    ),
                    ExplainIntermediateTerm(
                        name="effective_seasonal_rainfall_m",
                        label="Effective Seasonal Rainfall Rate",
                        value=round(eff_rain_m, 5),
                        si_unit="m",
                        formula="mean_annual_rainfall * seasonal_rainfall_multiplier",
                    ),
                ]
            )
        intermediates.extend(
            [
                ExplainIntermediateTerm(
                    name="rainfall_baseline_term",
                    label="Rainfall Baseline Contribution",
                    value=round(rain_term, 5),
                    si_unit="1",
                    formula="rainfall_weight * min(max_rainfall_saturation_ratio, effective_rainfall / reference_rainfall_m)",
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
        )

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
