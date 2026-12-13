"""Unit tests for RulePlugin contract, RuleRegistry, RuleReadContext, and HaloDependencyDAG."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import numpy as np
import pytest

from world_studio.core.commands.bus import CommandBus
from world_studio.core.commands.models import (
    ActivateChunksCommand,
    CreateRasterLayerCommand,
    CreateWorldCommand,
    RasterChunkInput,
    RasterPatchCommand,
    RegisterArchetypeCommand,
    UpsertSingletonInstanceCommand,
)
from world_studio.core.errors import ValidationError
from world_studio.core.types import EpistemicState
from world_studio.persistence import _writers
from world_studio.persistence.db import Database
from world_studio.persistence.queries import ReadRepository
from world_studio.persistence.schema import initialize_database
from world_studio.schemas_entities.models import RuleParameterSpec, RuleParameterType
from world_studio.schemas_entities.semantics import FieldSemantic
from world_studio.simulation.dag import HaloDependencyDAG, MutationChange
from world_studio.simulation.plugin import (
    DerivedLayerSpec,
    ExplainInputTerm,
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
from world_studio.simulation.registry import RuleRegistry
from world_studio.spatial.coords import BBox
from world_studio.spatial.raster import RasterTile, compress_wsr1, encode_wsr1, wsr1_sha256


class _StubRule(RulePlugin):
    def __init__(self, meta: RuleMetadata, layer_ids: list[str] | None = None) -> None:
        self._meta = meta
        self._layer_ids = layer_ids

    @property
    def metadata(self) -> RuleMetadata:
        return self._meta

    def target_layer_specs(self, ctx: RuleReadContext) -> list[DerivedLayerSpec]:
        if self._layer_ids is not None:
            return [
                DerivedLayerSpec(
                    layer_id=lid,
                    name=lid,
                    cell_size_m=8.0,
                    si_unit="1",
                )
                for lid in self._layer_ids
            ]
        return super().target_layer_specs(ctx)

    def evaluate(
        self,
        ctx: RuleReadContext,
        target_chunks: Sequence[tuple[int, int]] | None = None,
    ) -> RuleEvaluationResult:
        return RuleEvaluationResult()

    def explain(self, ctx: RuleReadContext, target: ExplainTarget) -> ExplainTrace:
        return ExplainTrace(
            target=target,
            producing_rule_id=self._meta.rule_id,
            producing_rule_version=self._meta.version,
            producing_rule_name=self._meta.display_name,
            halo_meters=ctx.effective_halo_meters,
            epistemic_state=EpistemicState.UNKNOWN,
            effective_value=None,
            si_unit="1",
            summary="stub",
            inputs=[
                ExplainInputTerm(
                    name="stub_in",
                    source="stub",
                    epistemic_state=EpistemicState.UNKNOWN,
                )
            ],
            parameters=[],
            intermediate_terms=[],
            pin_comparison=ExplainPinComparison(
                is_pinned=False,
                effective_state=EpistemicState.UNKNOWN,
                simulated_state=EpistemicState.UNKNOWN,
            ),
            downstream_dependents=[],
        )


def _build_sample_registry() -> RuleRegistry:
    reg = RuleRegistry()
    reg.register(
        _StubRule(
            RuleMetadata(
                rule_id="env.soil_moisture",
                version="1.0.0",
                display_name="Soil Moisture",
                description="Derives soil moisture from rainfall, slope, and water seepage.",
                update_mode=UpdateMode.STATELESS_DERIVED,
                halo_meters=500.0,
                halo_param_name="seepage_halo_m",
                inputs=[
                    InputRef(kind="singleton_semantic", key="mean_annual_rainfall"),
                    InputRef(kind="raster_layer", key="elevation"),
                    InputRef(kind="instance_role", key="surface_water"),
                ],
                outputs=[
                    OutputRef(kind="raster_layer", key="soil_moisture", cell_size_m=8.0, si_unit="1")
                ],
                parameters=[
                    RuleParameterSpec(
                        name="seepage_halo_m",
                        label="Water Seepage Halo",
                        param_type=RuleParameterType.FLOAT,
                        default=500.0,
                        si_unit="m",
                        min_value=0.0,
                        max_value=2000.0,
                    )
                ],
            )
        )
    )
    reg.register(
        _StubRule(
            RuleMetadata(
                rule_id="env.growing_season",
                version="1.0.0",
                display_name="Growing Season",
                description="Derives frost-free growing season days.",
                update_mode=UpdateMode.STATELESS_DERIVED,
                halo_meters=0.0,
                inputs=[
                    InputRef(kind="singleton_semantic", key="days_per_year"),
                    InputRef(kind="singleton_semantic", key="reference_latitude"),
                    InputRef(kind="singleton_semantic", key="mean_annual_temp"),
                    InputRef(kind="raster_layer", key="elevation"),
                ],
                outputs=[
                    OutputRef(
                        kind="raster_layer",
                        key="growing_season_days",
                        cell_size_m=8.0,
                        si_unit="day",
                    )
                ],
            )
        )
    )
    reg.register(
        _StubRule(
            RuleMetadata(
                rule_id="eco.species_suitability",
                version="1.0.0",
                display_name="Species Suitability",
                description="Derives per-species suitability rasters.",
                update_mode=UpdateMode.STATELESS_DERIVED,
                halo_meters=0.0,
                inputs=[
                    InputRef(kind="raster_layer", key="soil_moisture"),
                    InputRef(kind="raster_layer", key="growing_season_days"),
                    InputRef(kind="raster_layer", key="elevation"),
                    InputRef(kind="definition_role", key="habitat_species"),
                ],
                outputs=[
                    OutputRef(
                        kind="raster_layer_prefix",
                        key="suitability__",
                        cell_size_m=8.0,
                        si_unit="1",
                    )
                ],
            ),
            layer_ids=["suitability__def_shrub__v1"],
        )
    )
    reg.register(
        _StubRule(
            RuleMetadata(
                rule_id="eco.plant_instance_check",
                version="1.0.0",
                display_name="Plant Habitat Check",
                description="Checks placed plants against suitability rasters.",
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
                    ),
                    OutputRef(kind="consistency_warning", key="plant_habitat"),
                ],
            )
        )
    )
    return reg


def test_registry_duplicate_rejection_and_layer_lookup() -> None:
    reg = _build_sample_registry()
    with pytest.raises(ValidationError, match="already registered"):
        reg.register(reg.get("env.soil_moisture"))

    assert reg.find_producer_for_layer("soil_moisture") is not None
    assert reg.find_producer_for_layer("soil_moisture").metadata.rule_id == "env.soil_moisture"  # type: ignore[union-attr]
    assert (
        reg.find_producer_for_layer("suitability__def_shrub__v1").metadata.rule_id  # type: ignore[union-attr]
        == "eco.species_suitability"
    )
    assert reg.find_producer_for_layer("elevation") is None


def test_dag_topological_sort_and_cycle_detection() -> None:
    reg = _build_sample_registry()
    dag = HaloDependencyDAG(reg)
    order = dag.topological_order()

    assert order.index("env.soil_moisture") < order.index("eco.species_suitability")
    assert order.index("env.growing_season") < order.index("eco.species_suitability")
    assert order.index("eco.species_suitability") < order.index("eco.plant_instance_check")

    assert dag.downstream_rules("env.soil_moisture") == [
        "eco.species_suitability",
        "eco.plant_instance_check",
    ]

    # Cycle detection
    cyc_reg = RuleRegistry()
    cyc_reg.register(
        _StubRule(
            RuleMetadata(
                rule_id="test.a",
                version="1.0.0",
                display_name="A",
                description="A",
                update_mode=UpdateMode.STATELESS_DERIVED,
                halo_meters=0.0,
                inputs=[InputRef(kind="raster_layer", key="layer_b")],
                outputs=[OutputRef(kind="raster_layer", key="layer_a", cell_size_m=8.0, si_unit="1")],
            )
        )
    )
    cyc_reg.register(
        _StubRule(
            RuleMetadata(
                rule_id="test.b",
                version="1.0.0",
                display_name="B",
                description="B",
                update_mode=UpdateMode.STATELESS_DERIVED,
                halo_meters=0.0,
                inputs=[InputRef(kind="raster_layer", key="layer_a")],
                outputs=[OutputRef(kind="raster_layer", key="layer_b", cell_size_m=8.0, si_unit="1")],
            )
        )
    )
    with pytest.raises(ValidationError, match="[Cc]ycle"):
        HaloDependencyDAG(cyc_reg)


def test_cross_chunk_halo_dirty_propagation_and_parameter_override() -> None:
    reg = _build_sample_registry()
    dag = HaloDependencyDAG(reg)
    active = {(-2, 0), (-1, 0), (0, 0), (1, 0), (2, 0)}

    # Edit elevation near chunk (-1, 0) east border: x in [-8, -1], y in [10, 20]
    change = MutationChange(
        kind="raster_authored",
        key="elevation",
        bbox=BBox(min_x=-8.0, min_y=10.0, max_x=-1.0, max_y=20.0),
    )

    dirty = dag.compute_dirty_chunks(
        changes=[change],
        chunk_size_m=256.0,
        active_chunks=active,
    )
    # Growing season has halo=0m -> only chunk (-1, 0)
    assert dirty["env.growing_season"] == [(-1, 0)]
    # Soil moisture has halo=500m -> [-508, 499] intersects (-2, 0), (-1, 0), (0, 0), (1, 0), NOT (2, 0) [512..768]
    assert dirty["env.soil_moisture"] == [(-2, 0), (-1, 0), (0, 0), (1, 0)]
    # Species suitability (halo=0m) transitively inherits union of upstream dirty chunks!
    assert dirty["eco.species_suitability"] == [(-2, 0), (-1, 0), (0, 0), (1, 0)]
    assert dirty["eco.plant_instance_check"] == [(-2, 0), (-1, 0), (0, 0), (1, 0)]

    # Tune seepage_halo_m down to 32.0m via world rule_configs: now [-40, 31] only hits (-1, 0) and (0, 0)
    dirty_shrunk = dag.compute_dirty_chunks(
        changes=[change],
        chunk_size_m=256.0,
        active_chunks=active,
        rule_parameters={"env.soil_moisture": {"seepage_halo_m": 32.0}},
    )
    assert dirty_shrunk["env.soil_moisture"] == [(-1, 0), (0, 0)]
    assert dirty_shrunk["eco.species_suitability"] == [(-1, 0), (0, 0)]


def test_pin_override_dirties_downstream_without_dirtying_producer() -> None:
    reg = _build_sample_registry()
    dag = HaloDependencyDAG(reg)
    active = {(-1, 0), (0, 0)}

    pin_change = MutationChange(
        kind="raster_pin_override",
        key="soil_moisture",
        bbox=BBox(min_x=8.0, min_y=8.0, max_x=16.0, max_y=16.0),
    )
    dirty = dag.compute_dirty_chunks(
        changes=[pin_change],
        chunk_size_m=256.0,
        active_chunks=active,
    )
    assert "env.soil_moisture" not in dirty
    assert "env.growing_season" not in dirty
    assert dirty["eco.species_suitability"] == [(0, 0)]
    assert dirty["eco.plant_instance_check"] == [(0, 0)]


def test_singleton_edit_dirties_all_active_chunks_of_dependent_subgraph_only() -> None:
    reg = _build_sample_registry()
    dag = HaloDependencyDAG(reg)
    active = {(-1, -1), (0, 0)}

    # Editing mean_annual_rainfall_m affects soil_moisture -> suitability -> plant_instance_check,
    # NOT growing_season!
    rain_change = MutationChange(kind="singleton_semantic", key="mean_annual_rainfall")
    dirty = dag.compute_dirty_chunks(
        changes=[rain_change],
        chunk_size_m=256.0,
        active_chunks=active,
    )
    assert "env.growing_season" not in dirty
    assert dirty["env.soil_moisture"] == [(-1, -1), (0, 0)]
    assert dirty["eco.species_suitability"] == [(-1, -1), (0, 0)]
    assert dirty["eco.plant_instance_check"] == [(-1, -1), (0, 0)]


def test_rule_read_context_effective_overlay_halo_unknown_mask_and_singleton_lookup(
    tmp_path: Path,
) -> None:
    db = Database(tmp_path / "ctx_test.sqlite3")
    initialize_database(db)
    bus = CommandBus(db)
    repo = ReadRepository(db)

    res = bus.execute(CreateWorldCommand(name="test_world_ctx", chunk_size_m=256.0, prng_seed=99))
    world_id = str(res.data["world_id"])

    # Register arbitrary-named climate singleton YAML declaring mean_annual_rainfall_m
    climate_yaml = """
archetype_id: custom_sky_climate_singleton
kind: singleton
display_name: Custom Climate
instance_fields:
  - name: custom_rainfall_field
    label: Rainfall
    field_type: float
    si_unit: m
    semantics: mean_annual_rainfall
    min_value: 0.0
  - name: custom_temp_field
    label: Mean Temp
    field_type: float
    si_unit: K
    semantics: mean_annual_temp
"""
    bus.execute(RegisterArchetypeCommand(world_id=world_id, yaml_content=climate_yaml))
    bus.execute(
        UpsertSingletonInstanceCommand(
            world_id=world_id,
            archetype_id="custom_sky_climate_singleton",
            name="Climate",
            properties={"custom_rainfall_field": 1.15},
        )
    )

    # Activate chunk (0, 0) ONLY; chunk (-1, 0) remains uncharted
    bus.execute(ActivateChunksCommand(world_id=world_id, chunks=[(0, 0)]))
    bus.execute(
        CreateRasterLayerCommand(
            world_id=world_id,
            layer_id="soil_moisture",
            name="Soil Moisture",
            kind="derived",
            cell_size_m=8.0,
            si_unit="1",
            producing_rule_id="env.soil_moisture",
            producing_rule_version="1.0.0",
        )
    )

    # Populate derived cache for chunk (0, 0) with 0.40 everywhere
    der_vals = np.full((32, 32), 0.40, dtype=np.float32)
    der_valid = np.ones((32, 32), dtype=np.bool_)
    der_tile = RasterTile(der_vals, der_valid)
    der_raw = encode_wsr1(der_tile)
    with _writers.open_command_transaction(db, require_event=False) as tx:
        _writers.upsert_derived_raster_cache(
            tx,
            world_id=world_id,
            layer_id="soil_moisture",
            cx=0,
            cy=0,
            cells_per_side=32,
            blob_sha256=wsr1_sha256(der_raw),
            data=compress_wsr1(der_raw),
            is_dirty=False,
            rule_id="env.soil_moisture",
            rule_version="1.0.0",
            params_hash="abc",
            computed_at_event_seq=1,
        )

    # Pin cell (col=1, row=2) -> world coords x=12.0m, y=20.0m to 0.90 via RasterPatchCommand
    pin_vals = np.zeros((32, 32), dtype=np.float32)
    pin_valid = np.zeros((32, 32), dtype=np.bool_)
    pin_vals[2, 1] = np.float32(0.90)
    pin_valid[2, 1] = True
    bus.execute(
        RasterPatchCommand(
            world_id=world_id,
            layer_id="soil_moisture",
            plane="pin_override",
            chunks=[
                RasterChunkInput(
                    cx=0,
                    cy=0,
                    wsr1_bytes=encode_wsr1(RasterTile(pin_vals, pin_valid)),
                )
            ],
        )
    )

    reg = _build_sample_registry()
    rule = reg.get("env.soil_moisture")
    ctx = RuleReadContext(
        repo=repo,
        world=repo.get_world(world_id),
        clock=repo.get_world_clock(world_id),
        rule_id=rule.metadata.rule_id,
        rule_version=rule.metadata.version,
        parameters=rule.resolve_parameters(None),
        effective_halo_meters=rule.effective_halo_meters(None),
    )

    # 1. Singleton semantic lookup finds authored rainfall regardless of field name and keeps temp UNKNOWN
    rain_bind = ctx.get_singleton_semantic(FieldSemantic.MEAN_ANNUAL_RAINFALL)
    assert rain_bind.archetype_id == "custom_sky_climate_singleton"
    assert rain_bind.field_name == "custom_rainfall_field"
    assert rain_bind.provenance.epistemic_state == EpistemicState.AUTHORED
    assert rain_bind.provenance.value == pytest.approx(1.15)

    temp_bind = ctx.get_singleton_semantic(FieldSemantic.MEAN_ANNUAL_TEMP)
    assert temp_bind.is_bound is True
    assert temp_bind.provenance.epistemic_state == EpistemicState.UNKNOWN
    assert temp_bind.provenance.value is None

    # 2. Effective raster point sample overlays pin_override while returning underlying simulated_value
    st_pin, eff_pin, sim_pin = ctx.sample_effective_raster_point("soil_moisture", 12.0, 20.0)
    assert st_pin == EpistemicState.PINNED
    assert eff_pin == pytest.approx(0.90)
    assert sim_pin == pytest.approx(0.40)

    st_der, eff_der, sim_der = ctx.sample_effective_raster_point("soil_moisture", 28.0, 20.0)
    assert st_der == EpistemicState.DERIVED
    assert eff_der == pytest.approx(0.40)
    assert sim_der == pytest.approx(0.40)

    # 3. Halo-padded tile preserves explicit unknown mask (valid=False) on uncharted west neighbor (-1, 0)
    padded, h = ctx.get_halo_padded_raster(
        "soil_moisture", cx=0, cy=0, target_cell_size_m=8.0, halo_meters=16.0
    )
    assert h == 2
    assert padded.cells_per_side == 36
    # West halo columns [0, 2) lie in uncharted chunk (-1, 0) -> valid is strictly False!
    assert not np.any(padded.valid[2:34, 0:2])
    # Interior pinned cell at (row=2+h=4, col=1+h=3) carries pinned 0.90!
    assert padded.valid[4, 3]
    assert float(padded.values[4, 3]) == pytest.approx(0.90)

    # 4. Deterministic PRNG substream reproducibility
    r1 = [ctx.rng("chunk_0_0").random() for _ in range(5)]
    r2 = [ctx.rng("chunk_0_0").random() for _ in range(5)]
    r3 = [ctx.rng("chunk_1_0").random() for _ in range(5)]
    assert r1 == r2
    assert r1 != r3
