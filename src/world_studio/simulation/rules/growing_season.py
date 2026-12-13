"""RulePlugin env.growing_season: astronomical calendar, latitude, seasonal cycle & elevation lapse."""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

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
from world_studio.spatial.coords import chunk_cell_center, world_to_chunk_cell
from world_studio.spatial.raster import RasterTile

CELL_SIZE_M = 8.0
_SEASON_SAMPLES = 32


def _season_temp_factor(entry: dict[str, Any]) -> float:
    raw = entry.get("temp_offset_factor")
    if isinstance(raw, (int, float)):
        return float(raw)
    sid = str(entry.get("season_id", entry.get("name", ""))).lower()
    if "summer" in sid or "warm" in sid or "dry" in sid:
        return 1.0
    if "winter" in sid or "cold" in sid or "frost" in sid:
        return -1.0
    return 0.0


def _build_orbital_offset_curve(
    seasons: list[dict[str, Any]] | None,
    *,
    days_per_year: float,
    latitude_deg: float,
) -> np.ndarray:
    """Build normalized orbital temperature offset samples in [-1, +1] weighted by season durations."""
    if seasons:
        samples: list[float] = []
        weights: list[float] = []
        n_seasons = len(seasons)
        factors = [_season_temp_factor(s) for s in seasons]
        for idx, s in enumerate(seasons):
            dur = max(0.0, float(s.get("duration_days", 0.0)))
            if dur <= 0.0:
                continue
            prev_f = factors[(idx - 1) % n_seasons]
            cur_f = factors[idx]
            next_f = factors[(idx + 1) % n_seasons]
            # Smooth sub-season interpolation across _SEASON_SAMPLES points per season
            us = (np.arange(_SEASON_SAMPLES, dtype=np.float64) + 0.5) / _SEASON_SAMPLES
            left_edge = 0.5 * (prev_f + cur_f)
            right_edge = 0.5 * (cur_f + next_f)
            for u in us:
                val = (
                    (1.0 - u) * (1.0 - u) * left_edge
                    + 2.0 * (1.0 - u) * u * cur_f
                    + u * u * right_edge
                )
                samples.append(val)
                weights.append(dur / (_SEASON_SAMPLES * days_per_year))
        if samples and sum(weights) > 0.0:
            w_arr = np.asarray(weights, dtype=np.float64)
            w_arr /= w_arr.sum()
            # Stack (offset, weight) rows
            return np.stack([np.asarray(samples, dtype=np.float64), w_arr], axis=0)

    # Fallback pure orbital sinusoid when seasons list is omitted
    sign = 1.0 if latitude_deg >= 0.0 else -1.0
    m = 128
    phases = 2.0 * math.pi * (np.arange(m, dtype=np.float64) + 0.5) / m
    offsets = sign * np.sin(phases)
    weights_u = np.full(m, 1.0 / m, dtype=np.float64)
    return np.stack([offsets, weights_u], axis=0)


class GrowingSeasonRule(RulePlugin):
    """Derives frost-free growing-season length (day) from sky/calendar, climate, and elevation."""

    _META = RuleMetadata(
        rule_id="env.growing_season",
        version="1.0.0",
        display_name="Growing Season Length",
        description=(
            "Derives frost-free growing-season days per world year from astronomical calendar "
            "length, seasons, reference latitude, regional baseline temperature/amplitude, and "
            "cell elevation lapse cooling."
        ),
        update_mode=UpdateMode.STATELESS_DERIVED,
        halo_meters=0.0,
        inputs=[
            InputRef(kind="singleton_field", key="days_per_year"),
            InputRef(kind="singleton_field", key="seasons"),
            InputRef(kind="singleton_field", key="reference_latitude_deg"),
            InputRef(kind="singleton_field", key="mean_annual_temp_k"),
            InputRef(kind="singleton_field", key="seasonal_temp_amplitude_k"),
            InputRef(kind="singleton_field", key="lapse_rate_k_per_m"),
            InputRef(kind="raster_layer", key="elevation"),
        ],
        outputs=[
            OutputRef(
                kind="raster_layer",
                key="growing_season_days",
                cell_size_m=CELL_SIZE_M,
                si_unit="day",
                value_min=0.0,
                description="Growing Season (days)",
            )
        ],
        parameters=[
            RuleParameterSpec(
                name="frost_threshold_k",
                label="Minimum Growth Temperature Threshold",
                param_type=RuleParameterType.FLOAT,
                default=278.15,
                si_unit="K",
                display_unit="C",
                min_value=250.0,
                max_value=310.0,
                description="Daily mean temperature threshold required for active plant growth (default 5 °C / 278.15 K).",
            ),
            RuleParameterSpec(
                name="default_lapse_rate_k_per_m",
                label="Fallback Elevation Lapse Rate",
                param_type=RuleParameterType.FLOAT,
                default=0.0065,
                si_unit="K/m",
                display_unit="K/km",
                min_value=0.0,
                max_value=0.05,
            ),
        ],
    )

    @property
    def metadata(self) -> RuleMetadata:
        return self._META

    def target_layer_specs(self, ctx: RuleReadContext) -> list[DerivedLayerSpec]:
        _, days_pv = ctx.get_singleton_field("days_per_year")
        max_days = (
            float(days_pv.value)
            if days_pv.epistemic_state != EpistemicState.UNKNOWN
            and isinstance(days_pv.value, (int, float))
            else None
        )
        return [
            DerivedLayerSpec(
                layer_id="growing_season_days",
                name="Growing Season",
                cell_size_m=CELL_SIZE_M,
                si_unit="day",
                value_min=0.0,
                value_max=max_days,
            )
        ]

    def _read_fundamentals(self, ctx: RuleReadContext) -> dict[str, Any]:
        d_arch, days_pv = ctx.get_singleton_field("days_per_year")
        l_arch, lat_pv = ctx.get_singleton_field("reference_latitude_deg")
        s_arch, seasons_pv = ctx.get_singleton_field("seasons")
        t_arch, temp_pv = ctx.get_singleton_field("mean_annual_temp_k")
        a_arch, amp_pv = ctx.get_singleton_field("seasonal_temp_amplitude_k")
        g_arch, lapse_pv = ctx.get_singleton_field("lapse_rate_k_per_m")

        ready = (
            days_pv.epistemic_state != EpistemicState.UNKNOWN
            and isinstance(days_pv.value, (int, float))
            and lat_pv.epistemic_state != EpistemicState.UNKNOWN
            and isinstance(lat_pv.value, (int, float))
            and temp_pv.epistemic_state != EpistemicState.UNKNOWN
            and isinstance(temp_pv.value, (int, float))
            and amp_pv.epistemic_state != EpistemicState.UNKNOWN
            and isinstance(amp_pv.value, (int, float))
        )
        return {
            "ready": ready,
            "days": (d_arch, days_pv),
            "lat": (l_arch, lat_pv),
            "seasons": (s_arch, seasons_pv),
            "temp": (t_arch, temp_pv),
            "amp": (a_arch, amp_pv),
            "lapse": (g_arch, lapse_pv),
        }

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
        f = self._read_fundamentals(ctx)
        has_elev = ctx.find_raster_layer("elevation") is not None

        if not f["ready"] or not has_elev:
            return RuleEvaluationResult(
                derived_layers=layer_specs,
                chunk_results=[
                    DerivedChunkResult(
                        "growing_season_days",
                        cx,
                        cy,
                        RasterTile(
                            values=np.zeros((n, n), dtype=np.float32),
                            valid=np.zeros((n, n), dtype=np.bool_),
                        ),
                    )
                    for cx, cy in chunks
                ],
            )

        days_per_year = float(f["days"][1].value)
        lat_deg = float(f["lat"][1].value)
        base_temp_k = float(f["temp"][1].value)
        amp_k = float(f["amp"][1].value)
        lapse_pv = f["lapse"][1]
        lapse_k_per_m = (
            float(lapse_pv.value)
            if lapse_pv.epistemic_state != EpistemicState.UNKNOWN
            and isinstance(lapse_pv.value, (int, float))
            else float(ctx.parameters["default_lapse_rate_k_per_m"])
        )
        frost_k = float(ctx.parameters["frost_threshold_k"])

        seasons_pv = f["seasons"][1]
        seasons_list = (
            seasons_pv.value
            if seasons_pv.epistemic_state != EpistemicState.UNKNOWN
            and isinstance(seasons_pv.value, list)
            else None
        )

        lat_factor = 0.5 + 0.5 * math.sin(math.radians(min(90.0, abs(lat_deg))))
        eff_amp_k = amp_k * lat_factor
        curve = _build_orbital_offset_curve(
            seasons_list, days_per_year=days_per_year, latitude_deg=lat_deg
        )
        offsets = curve[0]  # shape (M,)
        weights = curve[1]  # shape (M,)

        results: list[DerivedChunkResult] = []
        for cx, cy in chunks:
            elev_tile, _ = ctx.get_halo_padded_raster(
                "elevation", cx=cx, cy=cy, target_cell_size_m=CELL_SIZE_M, halo_meters=0.0
            )
            valid = elev_tile.valid.copy()
            out_vals = np.zeros((n, n), dtype=np.float32)
            if np.any(valid):
                z = elev_tile.values[valid].astype(np.float64)
                local_mean_k = base_temp_k - lapse_k_per_m * z  # shape (K,)
                # Broadcast (K, 1) + eff_amp_k * (1, M) -> (K, M)
                daily_temps = local_mean_k[:, None] + eff_amp_k * offsets[None, :]
                warm_frac = (daily_temps >= frost_k).astype(np.float64) @ weights
                out_vals[valid] = np.clip(warm_frac * days_per_year, 0.0, days_per_year).astype(
                    np.float32
                )
            results.append(
                DerivedChunkResult(
                    "growing_season_days",
                    cx,
                    cy,
                    RasterTile(values=out_vals, valid=valid),
                )
            )
        return RuleEvaluationResult(derived_layers=layer_specs, chunk_results=results)

    def explain(self, ctx: RuleReadContext, target: ExplainTarget) -> ExplainTrace:
        x_m = float(target.x_m or 0.0)
        y_m = float(target.y_m or 0.0)
        cx, cy, col, row = world_to_chunk_cell(x_m, y_m, ctx.chunk_size_m, CELL_SIZE_M)
        cell_x, cell_y = chunk_cell_center(cx, cy, col, row, ctx.chunk_size_m, CELL_SIZE_M)

        f = self._read_fundamentals(ctx)
        elev_state, elev_val, _ = ctx.sample_effective_raster_point("elevation", cell_x, cell_y)
        eff_state, eff_val, _ = ctx.sample_effective_raster_point(
            "growing_season_days", cell_x, cell_y
        )

        def _src(arch: str | None, key: str) -> str:
            return f"singleton:{arch}.{key}" if arch else f"singleton:{key}"

        seasons_pv = f["seasons"][1]
        seasons_summary = (
            [
                f"{s.get('name', s.get('season_id'))} ({s.get('duration_days')} d)"
                for s in seasons_pv.value
                if isinstance(s, dict)
            ]
            if seasons_pv.epistemic_state != EpistemicState.UNKNOWN
            and isinstance(seasons_pv.value, list)
            else None
        )

        inputs = [
            ExplainInputTerm(
                name="days_per_year",
                source=_src(f["days"][0], "days_per_year"),
                epistemic_state=f["days"][1].epistemic_state,
                value=f["days"][1].value,
                si_unit="day",
            ),
            ExplainInputTerm(
                name="reference_latitude_deg",
                source=_src(f["lat"][0], "reference_latitude_deg"),
                epistemic_state=f["lat"][1].epistemic_state,
                value=f["lat"][1].value,
                si_unit="deg",
            ),
            ExplainInputTerm(
                name="seasons",
                source=_src(f["seasons"][0], "seasons"),
                epistemic_state=seasons_pv.epistemic_state,
                value=seasons_summary,
                note="Single-authority seasonal cycle",
            ),
            ExplainInputTerm(
                name="mean_annual_temp_k",
                source=_src(f["temp"][0], "mean_annual_temp_k"),
                epistemic_state=f["temp"][1].epistemic_state,
                value=f["temp"][1].value,
                si_unit="K",
            ),
            ExplainInputTerm(
                name="seasonal_temp_amplitude_k",
                source=_src(f["amp"][0], "seasonal_temp_amplitude_k"),
                epistemic_state=f["amp"][1].epistemic_state,
                value=f["amp"][1].value,
                si_unit="K",
            ),
            ExplainInputTerm(
                name="lapse_rate_k_per_m",
                source=_src(f["lapse"][0], "lapse_rate_k_per_m"),
                epistemic_state=f["lapse"][1].epistemic_state,
                value=f["lapse"][1].value,
                si_unit="K/m",
                note="Falls back to default_lapse_rate_k_per_m parameter when unknown",
            ),
            ExplainInputTerm(
                name="elevation",
                source=f"raster:elevation@({cell_x:.1f}, {cell_y:.1f})",
                epistemic_state=elev_state,
                value=elev_val,
                si_unit="m",
            ),
        ]

        is_pinned = eff_state == EpistemicState.PINNED
        if (
            not ctx.is_chunk_active(cx, cy)
            or not f["ready"]
            or elev_state == EpistemicState.UNKNOWN
            or elev_val is None
        ):
            return ExplainTrace(
                target=target,
                producing_rule_id=self._META.rule_id,
                producing_rule_version=self._META.version,
                producing_rule_name=self._META.display_name,
                halo_meters=0.0,
                epistemic_state=EpistemicState.PINNED if is_pinned else EpistemicState.UNKNOWN,
                effective_value=eff_val if is_pinned else None,
                si_unit="day",
                summary="Unknown growing season because required sky/climate fundamentals or elevation are unknown.",
                inputs=inputs,
                parameters=self.parameter_terms(ctx),
                intermediate_terms=[],
                pin_comparison=ExplainPinComparison(
                    is_pinned=is_pinned,
                    effective_state=EpistemicState.PINNED if is_pinned else EpistemicState.UNKNOWN,
                    effective_value=eff_val if is_pinned else None,
                    simulated_state=EpistemicState.UNKNOWN,
                    simulated_value=None,
                    pinned_value=eff_val if is_pinned else None,
                    si_unit="day",
                ),
            )

        days_per_year = float(f["days"][1].value)
        lat_deg = float(f["lat"][1].value)
        base_temp_k = float(f["temp"][1].value)
        amp_k = float(f["amp"][1].value)
        lapse_pv = f["lapse"][1]
        lapse_k_per_m = (
            float(lapse_pv.value)
            if lapse_pv.epistemic_state != EpistemicState.UNKNOWN
            and isinstance(lapse_pv.value, (int, float))
            else float(ctx.parameters["default_lapse_rate_k_per_m"])
        )
        frost_k = float(ctx.parameters["frost_threshold_k"])

        lat_factor = 0.5 + 0.5 * math.sin(math.radians(min(90.0, abs(lat_deg))))
        eff_amp_k = amp_k * lat_factor
        local_mean_k = base_temp_k - lapse_k_per_m * float(elev_val)

        seasons_list = (
            seasons_pv.value
            if seasons_pv.epistemic_state != EpistemicState.UNKNOWN
            and isinstance(seasons_pv.value, list)
            else None
        )
        curve = _build_orbital_offset_curve(
            seasons_list, days_per_year=days_per_year, latitude_deg=lat_deg
        )
        daily_temps = local_mean_k + eff_amp_k * curve[0]
        frost_free_frac = float(np.sum((daily_temps >= frost_k).astype(np.float64) * curve[1]))
        sim_days = float(np.float32(min(max(frost_free_frac * days_per_year, 0.0), days_per_year)))

        final_state = EpistemicState.PINNED if is_pinned else EpistemicState.DERIVED
        final_val = eff_val if is_pinned else sim_days

        intermediates = [
            ExplainIntermediateTerm(
                name="local_mean_temp_k",
                label="Elevation-Adjusted Mean Temperature",
                value=round(local_mean_k, 4),
                si_unit="K",
                formula="mean_annual_temp_k - lapse_rate_k_per_m * elevation",
            ),
            ExplainIntermediateTerm(
                name="effective_seasonal_amplitude_k",
                label="Latitude-Scaled Seasonal Amplitude",
                value=round(eff_amp_k, 4),
                si_unit="K",
                formula="seasonal_temp_amplitude_k * (0.5 + 0.5 * sin(|reference_latitude_deg|))",
            ),
            ExplainIntermediateTerm(
                name="warmest_day_temp_k",
                label="Peak Warm-Season Temperature",
                value=round(float(np.max(daily_temps)), 4),
                si_unit="K",
            ),
            ExplainIntermediateTerm(
                name="coldest_day_temp_k",
                label="Minimum Cold-Season Temperature",
                value=round(float(np.min(daily_temps)), 4),
                si_unit="K",
            ),
            ExplainIntermediateTerm(
                name="frost_free_fraction",
                label="Frost-Free Year Fraction",
                value=round(frost_free_frac, 4),
                si_unit="1",
                formula="fraction of orbital year with T_day >= frost_threshold_k",
            ),
        ]

        summary = (
            f"Growing season at ({cell_x:.1f}, {cell_y:.1f}) m = {final_val:.1f} / {days_per_year:.1f} days "
            f"(local mean {local_mean_k - 273.15:.1f} °C, frost-free fraction {frost_free_frac * 100.0:.1f}%"
            + (f"; pinned override over simulated {sim_days:.1f} d)." if is_pinned else ").")
        )
        return ExplainTrace(
            target=target,
            producing_rule_id=self._META.rule_id,
            producing_rule_version=self._META.version,
            producing_rule_name=self._META.display_name,
            halo_meters=0.0,
            epistemic_state=final_state,
            effective_value=final_val,
            si_unit="day",
            summary=summary,
            inputs=inputs,
            parameters=self.parameter_terms(ctx),
            intermediate_terms=intermediates,
            pin_comparison=ExplainPinComparison(
                is_pinned=is_pinned,
                effective_state=final_state,
                effective_value=final_val,
                simulated_state=EpistemicState.DERIVED,
                simulated_value=sim_days,
                pinned_value=eff_val if is_pinned else None,
                si_unit="day",
            ),
        )
