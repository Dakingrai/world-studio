"""RulePlugin env.growing_season: astronomical calendar, latitude, seasonal cycle & elevation lapse."""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

import numpy as np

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
    SingletonSemanticBinding,
    UpdateMode,
)
from world_studio.spatial.coords import chunk_cell_center, world_to_chunk_cell
from world_studio.spatial.raster import RasterTile

CELL_SIZE_M = 8.0
_SEASON_SAMPLES = 32


def _season_temp_factor(entry: dict[str, Any]) -> float:
    """Read explicit numeric temp_offset_factor from season entry (defaults to 0.0 if omitted)."""
    raw = entry.get("temp_offset_factor")
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return float(raw)
    return 0.0


def _build_orbital_offset_curve(
    seasons: list[dict[str, Any]],
    *,
    days_per_year: float,
) -> np.ndarray:
    """Build normalized orbital temperature offset samples in [-1, +1] weighted by season durations."""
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

    w_arr = np.asarray(weights, dtype=np.float64)
    w_sum = float(w_arr.sum())
    if w_sum > 0.0:
        w_arr /= w_sum
    return np.stack([np.asarray(samples, dtype=np.float64), w_arr], axis=0)


class GrowingSeasonRule(RulePlugin):
    """Derives frost-free growing-season length (day) from sky/calendar, climate, and elevation."""

    _META = RuleMetadata(
        rule_id="env.growing_season",
        version="1.0.0",
        display_name="Growing Season Length",
        description=(
            "Derives frost-free growing-season days per world year from explicit singleton "
            "semantics (days_per_year, seasons, reference_latitude, mean_annual_temp, "
            "seasonal_temp_amplitude, lapse_rate) and cell elevation—with zero silent defaults."
        ),
        update_mode=UpdateMode.STATELESS_DERIVED,
        halo_meters=0.0,
        inputs=[
            InputRef(kind="singleton_semantic", key="days_per_year"),
            InputRef(kind="singleton_semantic", key="seasons"),
            InputRef(kind="singleton_semantic", key="reference_latitude"),
            InputRef(kind="singleton_semantic", key="mean_annual_temp"),
            InputRef(kind="singleton_semantic", key="seasonal_temp_amplitude"),
            InputRef(kind="singleton_semantic", key="lapse_rate"),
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
        ],
    )

    @property
    def metadata(self) -> RuleMetadata:
        return self._META

    def target_layer_specs(self, ctx: RuleReadContext) -> list[DerivedLayerSpec]:
        days_bind = ctx.get_singleton_semantic(FieldSemantic.DAYS_PER_YEAR)
        max_days = (
            float(days_bind.provenance.value)
            if days_bind.is_known and isinstance(days_bind.provenance.value, (int, float))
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
        days = ctx.get_singleton_semantic(FieldSemantic.DAYS_PER_YEAR)
        lat = ctx.get_singleton_semantic(FieldSemantic.REFERENCE_LATITUDE)
        seasons = ctx.get_singleton_semantic(FieldSemantic.SEASONS)
        temp = ctx.get_singleton_semantic(FieldSemantic.MEAN_ANNUAL_TEMP)
        amp = ctx.get_singleton_semantic(FieldSemantic.SEASONAL_TEMP_AMPLITUDE)
        lapse = ctx.get_singleton_semantic(FieldSemantic.LAPSE_RATE)

        ready = (
            days.is_known
            and isinstance(days.provenance.value, (int, float))
            and lat.is_known
            and isinstance(lat.provenance.value, (int, float))
            and seasons.is_known
            and isinstance(seasons.provenance.value, list)
            and len(seasons.provenance.value) > 0
            and temp.is_known
            and isinstance(temp.provenance.value, (int, float))
            and amp.is_known
            and isinstance(amp.provenance.value, (int, float))
            and lapse.is_known
            and isinstance(lapse.provenance.value, (int, float))
        )
        return {
            "ready": ready,
            "days": days,
            "lat": lat,
            "seasons": seasons,
            "temp": temp,
            "amp": amp,
            "lapse": lapse,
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

        days_per_year = float(f["days"].provenance.value)
        lat_deg = float(f["lat"].provenance.value)
        base_temp_k = float(f["temp"].provenance.value)
        amp_k = float(f["amp"].provenance.value)
        lapse_k_per_m = float(f["lapse"].provenance.value)
        frost_k = float(ctx.parameters["frost_threshold_k"])
        seasons_list: list[dict[str, Any]] = f["seasons"].provenance.value

        lat_factor = 0.5 + 0.5 * math.sin(math.radians(min(90.0, abs(lat_deg))))
        eff_amp_k = amp_k * lat_factor
        curve = _build_orbital_offset_curve(seasons_list, days_per_year=days_per_year)
        offsets = curve[0]
        weights = curve[1]

        results: list[DerivedChunkResult] = []
        for cx, cy in chunks:
            elev_tile, _ = ctx.get_halo_padded_raster(
                "elevation", cx=cx, cy=cy, target_cell_size_m=CELL_SIZE_M, halo_meters=0.0
            )
            valid = elev_tile.valid.copy()
            out_vals = np.zeros((n, n), dtype=np.float32)
            if np.any(valid):
                z = elev_tile.values[valid].astype(np.float64)
                local_mean_k = base_temp_k - lapse_k_per_m * z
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

        seasons_bind: SingletonSemanticBinding = f["seasons"]
        seasons_summary = (
            [
                f"{s.get('name', s.get('season_id'))} ({s.get('duration_days')} d)"
                for s in seasons_bind.provenance.value
                if isinstance(s, dict)
            ]
            if seasons_bind.is_known and isinstance(seasons_bind.provenance.value, list)
            else None
        )

        def _sem_term(
            bind: SingletonSemanticBinding, unit: str | None, override_val: Any = ...
        ) -> ExplainInputTerm:
            return ExplainInputTerm(
                name=bind.semantic.value,
                source=bind.source_label,
                epistemic_state=bind.provenance.epistemic_state,
                value=bind.provenance.value if override_val is ... else override_val,
                si_unit=unit,
                note=bind.provenance_note,
            )

        inputs = [
            _sem_term(f["days"], "day"),
            _sem_term(f["lat"], "deg"),
            _sem_term(seasons_bind, None, seasons_summary),
            _sem_term(f["temp"], "K"),
            _sem_term(f["amp"], "dK"),
            _sem_term(f["lapse"], "K/m"),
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
            missing: list[str] = []
            if not ctx.is_chunk_active(cx, cy):
                missing.append(f"chunk ({cx}, {cy}) is uncharted")
            for key in ("days", "lat", "seasons", "temp", "amp", "lapse"):
                b: SingletonSemanticBinding = f[key]
                if not b.is_bound:
                    missing.append(f"singleton semantic '{b.semantic.value}' is unbound")
                elif not b.is_known:
                    missing.append(f"'{b.semantic.value}' is unknown")
            if elev_state == EpistemicState.UNKNOWN:
                missing.append("elevation is unknown")

            return ExplainTrace(
                target=target,
                producing_rule_id=self._META.rule_id,
                producing_rule_version=self._META.version,
                producing_rule_name=self._META.display_name,
                halo_meters=0.0,
                epistemic_state=EpistemicState.PINNED if is_pinned else EpistemicState.UNKNOWN,
                effective_value=eff_val if is_pinned else None,
                si_unit="day",
                summary="Unknown growing season because " + ", ".join(missing) + ".",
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

        days_per_year = float(f["days"].provenance.value)
        lat_deg = float(f["lat"].provenance.value)
        base_temp_k = float(f["temp"].provenance.value)
        amp_k = float(f["amp"].provenance.value)
        lapse_k_per_m = float(f["lapse"].provenance.value)
        frost_k = float(ctx.parameters["frost_threshold_k"])

        lat_factor = 0.5 + 0.5 * math.sin(math.radians(min(90.0, abs(lat_deg))))
        eff_amp_k = amp_k * lat_factor
        local_mean_k = base_temp_k - lapse_k_per_m * float(elev_val)

        seasons_list: list[dict[str, Any]] = seasons_bind.provenance.value  # type: ignore[assignment]
        curve = _build_orbital_offset_curve(seasons_list, days_per_year=days_per_year)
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
                formula="mean_annual_temp - lapse_rate * elevation",
            ),
            ExplainIntermediateTerm(
                name="effective_seasonal_amplitude_k",
                label="Latitude-Scaled Seasonal Amplitude",
                value=round(eff_amp_k, 4),
                si_unit="dK",
                formula="seasonal_temp_amplitude * (0.5 + 0.5 * sin(|reference_latitude|))",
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
