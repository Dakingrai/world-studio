"""Milestone 2 integration tests: First Causal Slice, cross-chunk halos, warnings, pins & explain()."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from world_studio.core.commands.bus import CommandBus
from world_studio.core.commands.models import (
    ActivateChunksCommand,
    CreateDefinitionCommand,
    CreateInstanceCommand,
    CreateRasterLayerCommand,
    CreateSnapshotCommand,
    CreateWorldCommand,
    MigrateInstanceDefinitionCommand,
    PinInstancePropertyCommand,
    RasterChunkInput,
    RasterPatchCommand,
    RegisterArchetypeCommand,
    RestoreSnapshotCommand,
    UndoCommand,
    UpdateDefinitionCommand,
    UpdateRuleConfigCommand,
    UpsertSingletonInstanceCommand,
)
from world_studio.core.types import EpistemicState, GeometryType, PlanarGeometry
from world_studio.persistence.canonical_hash import (
    compute_canonical_world_hash,
    compute_current_state_hash,
)
from world_studio.persistence.db import Database
from world_studio.persistence.export_import import export_world, import_world
from world_studio.persistence.queries import ReadRepository
from world_studio.persistence.schema import initialize_database
from world_studio.simulation.plugin import ExplainTarget
from world_studio.simulation.rules import build_default_rule_registry
from world_studio.simulation.runner import SimulationRunner
from world_studio.spatial.coords import chunk_cell_center, world_to_chunk_cell
from world_studio.spatial.raster import RasterTile, encode_wsr1

SYNTHETIC_SKY_YAML = """
archetype_id: synthetic_sky_calendar
kind: singleton
display_name: Synthetic Sky & Calendar
instance_fields:
  - name: day_length_seconds
    label: Day Length
    field_type: float
    si_unit: s
    semantics: day_length
    min_value: 60.0
  - name: days_per_year
    label: Days per Year
    field_type: float
    si_unit: day
    semantics: days_per_year
    min_value: 1.0
  - name: axial_tilt_deg
    label: Axial Tilt
    field_type: float
    si_unit: deg
    semantics: axial_tilt
    min_value: -90.0
    max_value: 90.0
  - name: reference_latitude_deg
    label: Reference Latitude
    field_type: float
    si_unit: deg
    semantics: reference_latitude
    min_value: -90.0
    max_value: 90.0
  - name: seasons
    label: Seasonal Cycle
    field_type: season_list
    semantics: seasons
    derived_by_rule: astro.seasonal_cycle
"""

SYNTHETIC_CLIMATE_YAML = """
archetype_id: synthetic_regional_climate
kind: singleton
display_name: Synthetic Regional Climate
instance_fields:
  - name: mean_annual_rainfall_m
    label: Mean Annual Rainfall
    field_type: float
    si_unit: m
    display_unit: mm
    semantics: mean_annual_rainfall
    min_value: 0.0
  - name: mean_annual_temp_k
    label: Mean Annual Temperature
    field_type: float
    si_unit: K
    display_unit: C
    semantics: mean_annual_temp
    min_value: 150.0
    max_value: 350.0
  - name: seasonal_temp_amplitude_k
    label: Seasonal Temperature Amplitude
    field_type: float
    si_unit: dK
    display_unit: dC
    semantics: seasonal_temp_amplitude
    min_value: 0.0
    max_value: 80.0
  - name: lapse_rate_k_per_m
    label: Elevation Lapse Rate
    field_type: float
    si_unit: K/m
    display_unit: K/km
    semantics: lapse_rate
    min_value: 0.0
    max_value: 0.05
"""

SYNTHETIC_STREAM_YAML = """
archetype_id: synthetic_watercourse
kind: instance_only
display_name: Synthetic Watercourse
roles: [surface_water]
geometry:
  allowed_geometry_types: [LineString, Polygon, Point]
  geometry_required: true
instance_fields:
  - name: channel_width_m
    label: Channel Width
    field_type: float
    si_unit: m
    semantics: water_channel_width
    min_value: 0.1
"""

SYNTHETIC_PLANT_YAML = """
archetype_id: synthetic_plant_species
kind: entity_pair
display_name: Synthetic Plant Species
roles: [habitat_species]
geometry:
  allowed_geometry_types: [Point]
  geometry_required: false
definition_fields:
  - name: soil_moisture_range
    label: Soil Moisture Range
    field_type: range_float
    si_unit: "1"
    semantics: habitat_moisture_range
    min_value: 0.0
    max_value: 1.0
    required: true
  - name: min_growing_days
    label: Minimum Growing Season
    field_type: float
    si_unit: day
    semantics: habitat_growing_days_min
    min_value: 0.0
    required: true
  - name: elevation_range_m
    label: Elevation Range
    field_type: range_float
    si_unit: m
    semantics: habitat_elevation_range
    min_value: -500.0
    max_value: 5000.0
  - name: temperature_range_k
    label: Mean Temperature Range
    field_type: range_float
    si_unit: K
    semantics: habitat_temperature_range
    min_value: 200.0
    max_value: 330.0
instance_fields:
  - name: age_days
    label: Plant Age
    field_type: float
    si_unit: day
    min_value: 0.0
  - name: habitat_suitability
    label: Local Habitat Suitability
    field_type: float
    si_unit: "1"
    semantics: habitat_suitability
    min_value: 0.0
    max_value: 1.0
    derived_by_rule: eco.plant_instance_check
"""


def _make_inclined_elevation_tile(
    cx: int,
    cy: int,
    *,
    chunk_size_m: float = 256.0,
    cell_size_m: float = 8.0,
    uncharted_box: tuple[int, int, int, int] | None = None,
) -> RasterTile:
    """Build smooth inclined plane z(x, y) = 150.0 + 0.125 * x across chunk boundaries."""
    n = int(round(chunk_size_m / cell_size_m))
    vals = np.zeros((n, n), dtype=np.float32)
    valid = np.ones((n, n), dtype=np.bool_)
    for r in range(n):
        for c in range(n):
            xm, _ = chunk_cell_center(cx, cy, c, r, chunk_size_m, cell_size_m)
            vals[r, c] = np.float32(150.0 + 0.125 * xm)
    if uncharted_box is not None:
        r0, r1, c0, c1 = uncharted_box
        vals[r0:r1, c0:c1] = np.float32(0.0)
        valid[r0:r1, c0:c1] = False
    return RasterTile(values=vals, valid=valid)


def test_first_causal_slice_cross_chunk_seamlessness_warnings_pins_and_explain(
    tmp_path: Path,
) -> None:
    db = Database(tmp_path / "m2_causal.sqlite3")
    initialize_database(db)
    bus = CommandBus(db)
    repo = ReadRepository(db)
    registry = build_default_rule_registry()
    runner = SimulationRunner(bus=bus, repo=repo, registry=registry)

    w_res = bus.execute(
        CreateWorldCommand(name="test_world_m2_slice", chunk_size_m=256.0, prng_seed=77)
    )
    world_id = str(w_res.data["world_id"])

    # Register synthetic archetypes
    for yml in (
        SYNTHETIC_SKY_YAML,
        SYNTHETIC_CLIMATE_YAML,
        SYNTHETIC_STREAM_YAML,
        SYNTHETIC_PLANT_YAML,
    ):
        bus.execute(RegisterArchetypeCommand(world_id=world_id, yaml_content=yml))

    # Configure non-Earth sky/calendar & climate singletons
    bus.execute(
        UpsertSingletonInstanceCommand(
            world_id=world_id,
            archetype_id="synthetic_sky_calendar",
            properties={
                "day_length_seconds": 72000.0,  # 20-hour day
                "days_per_year": 320.0,  # 320-day year
                "axial_tilt_deg": 22.0,
                "reference_latitude_deg": 42.0,
            },
        )
    )
    bus.execute(
        UpsertSingletonInstanceCommand(
            world_id=world_id,
            archetype_id="synthetic_regional_climate",
            properties={
                "mean_annual_rainfall_m": 0.65,
                "mean_annual_temp_k": 286.15,  # 13 °C at sea level
                "seasonal_temp_amplitude_k": 12.0,
                "lapse_rate_k_per_m": 0.0065,
            },
        )
    )

    # Activate chunks (-2, 0), (-1, 0), and (0, 0) spanning x in [-512, +256)
    bus.execute(ActivateChunksCommand(world_id=world_id, chunks=[(-2, 0), (-1, 0), (0, 0)]))
    bus.execute(
        CreateRasterLayerCommand(
            world_id=world_id,
            layer_id="elevation",
            name="Elevation",
            kind="authored",
            cell_size_m=8.0,
            si_unit="m",
        )
    )

    # Paint smooth inclined elevation across (-2, 0), (-1, 0), and (0, 0),
    # leaving rows [24:32], cols [24:32] in chunk (0, 0) (around x=220m, y=220m) UNCHARTED!
    tile_m2 = _make_inclined_elevation_tile(-2, 0)
    tile_m1 = _make_inclined_elevation_tile(-1, 0)
    tile_0 = _make_inclined_elevation_tile(0, 0, uncharted_box=(24, 32, 24, 32))
    bus.execute(
        RasterPatchCommand(
            world_id=world_id,
            layer_id="elevation",
            plane="authored",
            chunks=[
                RasterChunkInput(cx=-2, cy=0, wsr1_bytes=encode_wsr1(tile_m2)),
                RasterChunkInput(cx=-1, cy=0, wsr1_bytes=encode_wsr1(tile_m1)),
                RasterChunkInput(cx=0, cy=0, wsr1_bytes=encode_wsr1(tile_0)),
            ],
        )
    )

    # Draw a north-south stream inside chunk (-1, 0) right near the x=0 border at x = -12.0 m
    bus.execute(
        CreateInstanceCommand(
            world_id=world_id,
            archetype_id="synthetic_watercourse",
            name="Border Brook",
            properties={"channel_width_m": 2.5},
            geometry=PlanarGeometry(
                geometry_type=GeometryType.LINESTRING,
                coordinates=[[-12.0, 0.0], [-12.0, 256.0]],
            ),
        )
    )

    # Define a riparian moss species v1 requiring moist conditions (0.50..0.95) and >= 170 growing days
    def_res = bus.execute(
        CreateDefinitionCommand(
            world_id=world_id,
            archetype_id="synthetic_plant_species",
            name="Riparian Moss",
            properties={
                "soil_moisture_range": {"min": 0.50, "max": 0.95},
                "min_growing_days": 170.0,
                "elevation_range_m": {"min": 50.0, "max": 220.0},
            },
        )
    )
    moss_def_id = str(def_res.data["definition_id"])
    suit_layer_v1 = f"suitability__{moss_def_id}__v1"

    # Place 3 plant instances:
    # 1. Near stream across chunk border in chunk (0, 0) at (+4.0, 124.0) -> wet & suitable!
    p_suitable = bus.execute(
        CreateInstanceCommand(
            world_id=world_id,
            definition_id=moss_def_id,
            definition_version=1,
            name="Moss by Brook",
            geometry=PlanarGeometry(geometry_type=GeometryType.POINT, coordinates=[4.0, 124.0]),
        )
    )
    inst_suitable_id = str(p_suitable.data["instance_id"])

    # 2. Far from stream at (+220.0, 40.0) -> dry & higher elevation -> unsuitable!
    p_unsuitable = bus.execute(
        CreateInstanceCommand(
            world_id=world_id,
            definition_id=moss_def_id,
            definition_version=1,
            name="Moss on Dry Ridge",
            geometry=PlanarGeometry(geometry_type=GeometryType.POINT, coordinates=[220.0, 40.0]),
        )
    )
    inst_unsuitable_id = str(p_unsuitable.data["instance_id"])

    # 3. Inside the uncharted elevation patch at (+220.0, 220.0) -> uncharted!
    p_uncharted = bus.execute(
        CreateInstanceCommand(
            world_id=world_id,
            definition_id=moss_def_id,
            definition_version=1,
            name="Moss in Uncharted Fog",
            geometry=PlanarGeometry(geometry_type=GeometryType.POINT, coordinates=[220.0, 220.0]),
        )
    )
    inst_uncharted_id = str(p_uncharted.data["instance_id"])

    # Capture current authored state hash BEFORE stateless recalculation
    state_hash_before_sim = compute_current_state_hash(repo, world_id)

    # Execute full DAG recalculation
    runs = runner.recalculate(world_id, only_dirty=True)
    assert [r["rule_id"] for r in runs] == [
        "env.growing_season",
        "env.soil_moisture",
        "eco.species_suitability",
        "eco.plant_instance_check",
    ]
    # Stateless derived recalculation NEVER mutates authoritative current-state hash!
    assert compute_current_state_hash(repo, world_id) == state_hash_before_sim

    # Re-running recalculate(only_dirty=True) with no edits performs zero work
    assert runner.recalculate(world_id, only_dirty=True) == []

    # --- 1. Cross-Chunk Seamlessness & Unknown Mask Propagation ---
    sm_m1 = repo.get_derived_cache_tile(world_id, "soil_moisture", -1, 0)
    sm_0 = repo.get_derived_cache_tile(world_id, "soil_moisture", 0, 0)
    gs_0 = repo.get_derived_cache_tile(world_id, "growing_season_days", 0, 0)
    suit_0 = repo.get_derived_cache_tile(world_id, suit_layer_v1, 0, 0)
    assert sm_m1 is not None and sm_0 is not None and gs_0 is not None and suit_0 is not None

    # Cell (-1, 0)[row=15, col=31] is at x = -4.0 m (8.0 m east of stream at x = -12.0 m)
    # Cell (0, 0)[row=15, col=0] is at x = +4.0 m (16.0 m east of stream at x = -12.0 m)
    # Cell (0, 0)[row=15, col=27] is at x = +220.0 m (232.0 m east of stream -> much drier!)
    m_border_west = float(sm_m1.values[15, 31])
    m_border_east = float(sm_0.values[15, 0])
    m_far_east = float(sm_0.values[15, 27])
    assert m_border_west > m_border_east > m_far_east
    # Smooth transition across chunk seam x = 0 (only 8m apart on identical 0.125 slope)
    assert abs(m_border_west - m_border_east) < 0.04

    # Verify explain() on both sides of the chunk seam sees the exact 0.125 m/m terrain slope!
    trace_west = runner.explain(
        world_id,
        ExplainTarget(target_kind="raster_point", layer_id="soil_moisture", x_m=-4.0, y_m=124.0),
    )
    trace_east = runner.explain(
        world_id,
        ExplainTarget(target_kind="raster_point", layer_id="soil_moisture", x_m=4.0, y_m=124.0),
    )
    slope_west = next(t.value for t in trace_west.intermediate_terms if t.name == "terrain_slope")
    slope_east = next(t.value for t in trace_east.intermediate_terms if t.name == "terrain_slope")
    assert slope_west == pytest.approx(0.125, rel=1e-4)
    assert slope_east == pytest.approx(0.125, rel=1e-4)
    assert any("eco.species_suitability" in d for d in trace_east.downstream_dependents)

    # Uncharted cells in (0, 0)[24:32, 24:32] propagate valid=False across ALL derived rasters!
    assert not np.any(sm_0.valid[24:32, 24:32])
    assert not np.any(gs_0.valid[24:32, 24:32])
    assert not np.any(suit_0.valid[24:32, 24:32])

    # --- 2. Consistency Warnings ---
    warnings = repo.list_consistency_warnings(world_id)
    warn_by_target = {w["target_id"]: w for w in warnings}
    assert inst_suitable_id not in warn_by_target
    assert warn_by_target[inst_unsuitable_id]["code"] == "UNSUITABLE_HABITAT"
    assert warn_by_target[inst_uncharted_id]["code"] == "UNCHARTED_LOCATION"

    # --- 3. Sub-Chunk Halo-Aware Dirty Invalidation ---
    # Tune seepage_halo_m to 64.0 m and recalculate once so all 3 chunks are clean
    bus.execute(
        UpdateRuleConfigCommand(
            world_id=world_id,
            rule_id="env.soil_moisture",
            rule_version="1.0.0",
            enabled=True,
            parameters={"seepage_halo_m": 64.0},
            parameter_specs=registry.get("env.soil_moisture").metadata.parameters,
        )
    )
    runner.recalculate(world_id, only_dirty=True)

    # Case A: Edit a single cell near west end of chunk (-2, 0) at x = -500 m (col=1, row=5)
    # With 64m halo, [-504, -496] expanded by 64m = [-568, -432] -> ONLY chunk (-2, 0) is dirtied!
    tile_m2_west_edit = RasterTile(tile_m2.values.copy(), tile_m2.valid.copy())
    tile_m2_west_edit.values[5, 1] += np.float32(10.0)
    bus.execute(
        RasterPatchCommand(
            world_id=world_id,
            layer_id="elevation",
            plane="authored",
            chunks=[RasterChunkInput(cx=-2, cy=0, wsr1_bytes=encode_wsr1(tile_m2_west_edit))],
        )
    )
    statuses_a = {s.rule_id: s for s in runner.inspect_rule_states(world_id)}
    assert statuses_a["env.soil_moisture"].dirty_chunks == [(-2, 0)]
    assert statuses_a["env.growing_season"].dirty_chunks == [(-2, 0)]
    runner.recalculate(world_id, only_dirty=True)

    # Case B: Edit a single cell in chunk (-1, 0) near x = 0 seam (col=31 -> [-8, 0])
    # With 64m halo, [-8, 0] expanded by 64m = [-72, +64] -> BOTH (-1, 0) AND (0, 0) are dirtied,
    # while growing_season (halo=0m) is ONLY dirtied on (-1, 0)!
    tile_m1_seam_edit = RasterTile(tile_m1.values.copy(), tile_m1.valid.copy())
    tile_m1_seam_edit.values[5, 31] += np.float32(5.0)
    bus.execute(
        RasterPatchCommand(
            world_id=world_id,
            layer_id="elevation",
            plane="authored",
            chunks=[RasterChunkInput(cx=-1, cy=0, wsr1_bytes=encode_wsr1(tile_m1_seam_edit))],
        )
    )
    statuses_b = {s.rule_id: s for s in runner.inspect_rule_states(world_id)}
    assert statuses_b["env.soil_moisture"].dirty_chunks == [(-1, 0), (0, 0)]
    assert statuses_b["eco.species_suitability"].dirty_chunks == [(-1, 0), (0, 0)]
    assert statuses_b["env.growing_season"].dirty_chunks == [(-1, 0)]
    runner.recalculate(world_id, only_dirty=True)

    # --- 4. Pin/Override Propagation & Causal Trace Comparison ---
    # Pin soil_moisture at Dry Ridge (+220.0, 40.0) to 0.75 (simulated was dry < 0.40)
    cx_dry, cy_dry, col_dry, row_dry = world_to_chunk_cell(220.0, 40.0, 256.0, 8.0)
    pin_vals = np.zeros((32, 32), dtype=np.float32)
    pin_valid = np.zeros((32, 32), dtype=np.bool_)
    pin_vals[row_dry, col_dry] = np.float32(0.75)
    pin_valid[row_dry, col_dry] = True
    bus.execute(
        RasterPatchCommand(
            world_id=world_id,
            layer_id="soil_moisture",
            plane="pin_override",
            chunks=[
                RasterChunkInput(
                    cx=cx_dry, cy=cy_dry, wsr1_bytes=encode_wsr1(RasterTile(pin_vals, pin_valid))
                )
            ],
        )
    )
    # Pinning soil_moisture dirties downstream suitability & plant check, NOT soil_moisture itself!
    statuses_pin = {s.rule_id: s for s in runner.inspect_rule_states(world_id)}
    assert statuses_pin["env.soil_moisture"].dirty_chunks == []
    assert statuses_pin["eco.species_suitability"].dirty_chunks == [(0, 0)]
    runner.recalculate(world_id, only_dirty=True)

    sm_pin_trace = runner.explain(
        world_id,
        ExplainTarget(target_kind="raster_point", layer_id="soil_moisture", x_m=220.0, y_m=40.0),
    )
    assert sm_pin_trace.epistemic_state == EpistemicState.PINNED
    assert sm_pin_trace.pin_comparison.is_pinned is True
    assert sm_pin_trace.pin_comparison.pinned_value == pytest.approx(0.75)
    assert sm_pin_trace.pin_comparison.simulated_value is not None
    assert sm_pin_trace.pin_comparison.simulated_value < 0.45

    # Because soil_moisture at (220.0, 40.0) is now pinned to 0.75 (inside [0.50, 0.95]) and
    # elevation is 150 + 0.125*220 = 177.5m (inside [50, 220]), Moss on Dry Ridge is now suitable!
    warnings_after_pin = {w["target_id"]: w for w in repo.list_consistency_warnings(world_id)}
    assert inst_unsuitable_id not in warnings_after_pin

    # Also test pinning the derived instance property habitat_suitability directly on an instance
    bus.execute(
        PinInstancePropertyCommand(
            world_id=world_id,
            instance_id=inst_suitable_id,
            field_name="habitat_suitability",
            pinned_value=0.12,
        )
    )
    runner.recalculate(world_id, only_dirty=True)
    inst_trace = runner.explain(
        world_id,
        ExplainTarget(
            target_kind="instance_property",
            instance_id=inst_suitable_id,
            field_name="habitat_suitability",
        ),
    )
    assert inst_trace.epistemic_state == EpistemicState.PINNED
    assert inst_trace.pin_comparison.is_pinned is True
    assert inst_trace.pin_comparison.pinned_value == pytest.approx(0.12)
    assert inst_trace.pin_comparison.simulated_value is not None
    assert inst_trace.pin_comparison.simulated_value > 0.5

    # Undo the instance property pin -> non-destructive undo works cleanly alongside simulation events
    bus.execute(UndoCommand(world_id=world_id))
    runner.recalculate(world_id, only_dirty=True)
    assert (
        repo.get_instance(world_id, inst_suitable_id)
        .properties["habitat_suitability"]
        .epistemic_state
        == EpistemicState.DERIVED
    )

    # --- 5. Species Definition v1 -> v2 & Scoped Instance Migration ---
    bus.execute(
        UpdateDefinitionCommand(
            world_id=world_id,
            definition_id=moss_def_id,
            properties={
                "soil_moisture_range": {"min": 0.50, "max": 0.95},
                "min_growing_days": 310.0,
                "elevation_range_m": {"min": 0.0, "max": 80.0},  # Lowland-only v2 -> unsuitable at 150.5m
            },
        )
    )
    runner.recalculate(world_id, only_dirty=True)
    # Moss by Brook is STILL on v1 -> still suitable!
    assert inst_suitable_id not in {
        w["target_id"] for w in repo.list_consistency_warnings(world_id)
    }

    # Migrate Moss by Brook to v2 -> now checked against suitability__<id>__v2 and warns!
    bus.execute(
        MigrateInstanceDefinitionCommand(
            world_id=world_id,
            instance_id=inst_suitable_id,
            target_definition_version=2,
        )
    )
    runner.recalculate(world_id, only_dirty=True)
    warnings_v2 = {w["target_id"]: w for w in repo.list_consistency_warnings(world_id)}
    assert warnings_v2[inst_suitable_id]["code"] == "UNSUITABLE_HABITAT"

    # --- 6. Snapshot Restore, Derived Cache GC & Canonical Export/Import Equivalence ---
    snap_res = bus.execute(CreateSnapshotCommand(world_id=world_id, label="M2 Causal Checkpoint"))
    snap_id = str(snap_res.data["snapshot_id"])
    snap_sha = str(snap_res.data["canonical_root_sha256"])

    # Garbage-collecting derived_raster_cache does NOT alter canonical world hash or state hash!
    sm_before_gc = repo.get_derived_cache_tile(world_id, "soil_moisture", 0, 0)
    assert sm_before_gc is not None
    canon_before_gc = compute_canonical_world_hash(db, world_id).canonical_root_sha256
    deleted_cache_rows = bus.garbage_collect_derived_cache(world_id=world_id)
    assert deleted_cache_rows > 0
    assert compute_canonical_world_hash(db, world_id).canonical_root_sha256 == canon_before_gc
    assert compute_current_state_hash(repo, world_id) == snap_sha

    # Recalculating reconstructs the derived tiles cleanly
    runner.recalculate(world_id, only_dirty=True)
    rebuilt_sm = repo.get_derived_cache_tile(world_id, "soil_moisture", 0, 0)
    assert rebuilt_sm is not None
    assert np.array_equal(rebuilt_sm.valid, sm_before_gc.valid)
    assert np.allclose(rebuilt_sm.values[sm_before_gc.valid], sm_before_gc.values[sm_before_gc.valid])

    # Snapshot restore preserves exact current-state hash even after simulation runs
    bus.execute(RestoreSnapshotCommand(world_id=world_id, snapshot_id=snap_id))
    assert compute_current_state_hash(repo, world_id) == snap_sha

    # Canonical export/import round-trip equivalence
    export_dir = tmp_path / "m2_export"
    exported_sha = export_world(db, world_id, export_dir)
    fresh_db = Database(tmp_path / "m2_imported.sqlite3")
    initialize_database(fresh_db)
    imported_world_id = import_world(export_dir, fresh_db)
    assert imported_world_id == world_id
    assert compute_canonical_world_hash(fresh_db, world_id).canonical_root_sha256 == exported_sha
