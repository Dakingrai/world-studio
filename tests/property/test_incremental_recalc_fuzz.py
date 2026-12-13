"""Randomized property tests verifying recalculate(only_dirty=True) == recalculate(only_dirty=False)."""

from __future__ import annotations

import random
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from world_studio.core.commands.bus import CommandBus
from world_studio.core.commands.models import (
    ActivateChunksCommand,
    CreateDefinitionCommand,
    CreateInstanceCommand,
    CreateRasterLayerCommand,
    CreateWorldCommand,
    DeleteInstanceCommand,
    MigrateInstanceDefinitionCommand,
    PinInstancePropertyCommand,
    RasterChunkInput,
    RasterPatchCommand,
    RedoCommand,
    RegisterArchetypeCommand,
    SetDefinitionArchivalCommand,
    StepClockCommand,
    UndoCommand,
    UnpinInstancePropertyCommand,
    UpdateDefinitionCommand,
    UpdateInstanceCommand,
    UpdateRuleConfigCommand,
    UpsertSingletonInstanceCommand,
)
from world_studio.core.errors import WorldStudioError
from world_studio.core.types import GeometryType, PlanarGeometry
from world_studio.persistence.db import Database
from world_studio.persistence.queries import ReadRepository
from world_studio.persistence.schema import initialize_database
from world_studio.simulation.rules import build_default_rule_registry
from world_studio.simulation.runner import SimulationRunner
from world_studio.spatial.raster import RasterTile, encode_wsr1

_FUZZ_FUNDAMENTALS_YAML = """
archetype_id: fuzz_world_fundamentals
kind: singleton
display_name: Fuzz Fundamentals
instance_fields:
  - name: spin_s
    label: Spin
    field_type: float
    si_unit: s
    semantics: day_length
  - name: year_d
    label: Year
    field_type: float
    si_unit: day
    semantics: days_per_year
  - name: tilt_deg
    label: Tilt
    field_type: float
    si_unit: deg
    semantics: axial_tilt
  - name: lat_deg
    label: Latitude
    field_type: float
    si_unit: deg
    semantics: reference_latitude
  - name: orbital_seasons
    label: Seasons
    field_type: season_list
    semantics: seasons
    derived_by_rule: astro.seasonal_cycle
  - name: rain_m
    label: Rain
    field_type: float
    si_unit: m
    semantics: mean_annual_rainfall
  - name: rain_amp
    label: Rain Amplitude
    field_type: float
    si_unit: "1"
    semantics: seasonal_rainfall_amplitude
  - name: wet_peak_d
    label: Wet Peak Day
    field_type: float
    si_unit: day
    semantics: wet_season_peak_day
  - name: temp_k
    label: Temp
    field_type: float
    si_unit: K
    semantics: mean_annual_temp
  - name: amp_dk
    label: Amp
    field_type: float
    si_unit: dK
    semantics: seasonal_temp_amplitude
  - name: lapse_km
    label: Lapse
    field_type: float
    si_unit: K/m
    semantics: lapse_rate
"""

_FUZZ_TAAL_WATER_YAML = """
archetype_id: taal
kind: instance_only
display_name: Taal Waterbody
roles: [surface_water]
geometry:
  allowed_geometry_types: [LineString, Point]
  geometry_required: true
instance_fields:
  - name: width_m
    label: Width
    field_type: float
    si_unit: m
    semantics: water_channel_width
"""

_FUZZ_DECOY_BUILDING_YAML = """
archetype_id: springfield_riverside_cottage
kind: instance_only
display_name: Decoy Cottage
geometry:
  allowed_geometry_types: [Point]
  geometry_required: true
instance_fields:
  - name: stories
    label: Stories
    field_type: int
"""

_FUZZ_FLORA_YAML = """
archetype_id: fuzz_flora
kind: entity_pair
display_name: Fuzz Flora
roles: [habitat_species]
geometry:
  allowed_geometry_types: [Point]
  geometry_required: false
definition_fields:
  - name: moist_tol
    label: Moisture Tolerance
    field_type: range_float
    si_unit: "1"
    semantics: habitat_moisture_range
    min_value: 0.0
    max_value: 1.0
    required: true
  - name: grow_min
    label: Growing Days Min
    field_type: float
    si_unit: day
    semantics: habitat_growing_days_min
    min_value: 0.0
    required: true
  - name: elev_tol
    label: Elevation Tolerance
    field_type: range_float
    si_unit: m
    semantics: habitat_elevation_range
instance_fields:
  - name: local_suit
    label: Local Suitability
    field_type: float
    si_unit: "1"
    semantics: habitat_suitability
    min_value: 0.0
    max_value: 1.0
    derived_by_rule: eco.plant_instance_check
"""


def _capture_derived_world_snapshot(repo: ReadRepository, world_id: str) -> dict[str, Any]:
    active = repo.list_active_chunks(world_id)
    derived_layers = [
        ly.layer_id for ly in repo.list_raster_layers(world_id) if ly.kind == "derived"
    ]
    tiles: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    for lid in sorted(derived_layers):
        for cx, cy in active:
            t = repo.get_derived_cache_tile(world_id, lid, cx, cy)
            if t is None:
                tiles[f"{lid}:{cx}:{cy}"] = (
                    np.zeros((8, 8), dtype=np.bool_),
                    np.zeros((8, 8), dtype=np.float32),
                )
            else:
                masked_vals = np.where(t.valid, t.values, np.float32(0.0))
                tiles[f"{lid}:{cx}:{cy}"] = (t.valid.copy(), masked_vals.copy())

    inst_props = {
        inst.instance_id: {
            k: v.model_dump(mode="json") for k, v in sorted(inst.properties.items())
        }
        for inst in repo.list_instances(world_id, only_singletons=False)
        if not inst.is_singleton
    }
    warnings = [
        {k: v for k, v in w.items() if k != "computed_at_event_seq"}
        for w in repo.list_consistency_warnings(world_id)
    ]
    return {
        "derived_layers": sorted(derived_layers),
        "tiles": tiles,
        "inst_props": inst_props,
        "warnings": warnings,
    }


def _assert_derived_snapshots_equal(
    inc: dict[str, Any], full: dict[str, Any], *, seed: int, step: int
) -> None:
    ctx_msg = f"seed={seed}, step={step}"
    assert inc["derived_layers"] == full["derived_layers"], (
        f"Derived layers mismatch ({ctx_msg}): {inc['derived_layers']} vs {full['derived_layers']}"
    )
    assert set(inc["tiles"].keys()) == set(full["tiles"].keys()), f"Tile keys mismatch ({ctx_msg})"
    for k in sorted(inc["tiles"]):
        v_inc, arr_inc = inc["tiles"][k]
        v_full, arr_full = full["tiles"][k]
        assert np.array_equal(v_inc, v_full), f"Validity mask mismatch on {k} ({ctx_msg})"
        assert np.allclose(arr_inc, arr_full, atol=1e-6, rtol=1e-6), (
            f"Derived values mismatch on {k} ({ctx_msg})"
        )
    assert inc["inst_props"] == full["inst_props"], (
        f"Derived instance properties mismatch ({ctx_msg})"
    )
    assert inc["warnings"] == full["warnings"], f"Consistency warnings mismatch ({ctx_msg})"


def _run_incremental_equivalence_trial(tmp_path: Path, *, seed: int, steps: int) -> None:
    rng = random.Random(seed)
    db = Database(tmp_path / f"inc_fuzz_{seed}.sqlite3")
    initialize_database(db)
    bus = CommandBus(db)
    repo = ReadRepository(db)
    registry = build_default_rule_registry()
    runner = SimulationRunner(bus=bus, repo=repo, registry=registry)

    # Use 64m chunks with 8m cells (8x8 per chunk) so borders occur frequently every 64m
    w_res = bus.execute(
        CreateWorldCommand(name=f"fuzz_inc_{seed}", chunk_size_m=64.0, prng_seed=seed + 1)
    )
    world_id = str(w_res.data["world_id"])

    for yml in (
        _FUZZ_FUNDAMENTALS_YAML,
        _FUZZ_TAAL_WATER_YAML,
        _FUZZ_DECOY_BUILDING_YAML,
        _FUZZ_FLORA_YAML,
    ):
        bus.execute(RegisterArchetypeCommand(world_id=world_id, yaml_content=yml))

    bus.execute(
        UpsertSingletonInstanceCommand(
            world_id=world_id,
            archetype_id="fuzz_world_fundamentals",
            properties={
                "spin_s": 86400.0,
                "year_d": 360.0,
                "tilt_deg": 23.0,
                "lat_deg": 40.0,
                "rain_m": 0.90,
                "rain_amp": 0.65,
                "wet_peak_d": 90.0,
                "temp_k": 286.15,
                "amp_dk": 11.0,
                "lapse_km": 0.0065,
            },
        )
    )
    bus.execute(ActivateChunksCommand(world_id=world_id, chunks=[(-1, 0), (0, 0)]))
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
    sp_res = bus.execute(
        CreateDefinitionCommand(
            world_id=world_id,
            archetype_id="fuzz_flora",
            name="Alpha Flora",
            properties={
                "moist_tol": {"min": 0.45, "max": 0.95},
                "grow_min": 150.0,
                "elev_tol": {"min": 20.0, "max": 240.0},
            },
        )
    )
    def_ids = [str(sp_res.data["definition_id"])]

    runner.recalculate(world_id, only_dirty=True)

    candidate_chunks = [(cx, cy) for cx in (-2, -1, 0, 1) for cy in (-1, 0, 1)]

    for step in range(steps):
        batch_len = rng.randint(1, 3)
        for _ in range(batch_len):
            op = rng.choice(
                [
                    "patch_elev",
                    "patch_elev",
                    "erase_elev",
                    "pin_derived_cell",
                    "activate_chunk",
                    "water_mut",
                    "water_mut",
                    "decoy_building",
                    "climate_mut",
                    "halo_param_mut",
                    "species_def_mut",
                    "plant_mut",
                    "plant_mut",
                    "step_clock",
                    "undo_or_redo",
                    "gc_cache",
                ]
            )
            try:
                active_chunks = repo.list_active_chunks(world_id)
                if op in ("patch_elev", "erase_elev") and active_chunks:
                    cx, cy = rng.choice(active_chunks)
                    existing = repo.get_raster_chunk_tile(world_id, "elevation", "authored", cx, cy)
                    vals = (
                        existing.values.copy()
                        if existing is not None
                        else np.zeros((8, 8), dtype=np.float32)
                    )
                    valid = (
                        existing.valid.copy()
                        if existing is not None
                        else np.zeros((8, 8), dtype=np.bool_)
                    )
                    # Focus edits near chunk borders (cols/rows 0, 1, 6, 7) and interior
                    r0 = rng.choice([0, 1, 3, 6, 7])
                    c0 = rng.choice([0, 1, 3, 6, 7])
                    r1 = min(8, r0 + rng.randint(1, 3))
                    c1 = min(8, c0 + rng.randint(1, 3))
                    if op == "patch_elev":
                        vals[r0:r1, c0:c1] = np.float32(rng.uniform(40.0, 280.0))
                        valid[r0:r1, c0:c1] = True
                    else:
                        vals[r0:r1, c0:c1] = np.float32(0.0)
                        valid[r0:r1, c0:c1] = False
                    wsr = encode_wsr1(RasterTile(vals, valid)) if bool(np.any(valid)) else None
                    bus.execute(
                        RasterPatchCommand(
                            world_id=world_id,
                            layer_id="elevation",
                            plane="authored",
                            chunks=[RasterChunkInput(cx=cx, cy=cy, wsr1_bytes=wsr)],
                        )
                    )
                elif op == "pin_derived_cell" and active_chunks:
                    der_layers = [
                        ly.layer_id
                        for ly in repo.list_raster_layers(world_id)
                        if ly.kind == "derived"
                    ]
                    if der_layers:
                        lid = rng.choice(der_layers)
                        cx, cy = rng.choice(active_chunks)
                        prev_pin = repo.get_raster_chunk_tile(
                            world_id, lid, "pin_override", cx, cy
                        )
                        vals = (
                            prev_pin.values.copy()
                            if prev_pin is not None
                            else np.zeros((8, 8), dtype=np.float32)
                        )
                        valid = (
                            prev_pin.valid.copy()
                            if prev_pin is not None
                            else np.zeros((8, 8), dtype=np.bool_)
                        )
                        rr, cc = rng.randint(0, 7), rng.randint(0, 7)
                        if rng.random() < 0.65:
                            p_val = (
                                rng.uniform(50.0, 300.0)
                                if lid == "growing_season_days"
                                else rng.uniform(0.05, 0.95)
                            )
                            vals[rr, cc] = np.float32(p_val)
                            valid[rr, cc] = True
                        else:
                            vals[rr, cc] = np.float32(0.0)
                            valid[rr, cc] = False
                        wsr = encode_wsr1(RasterTile(vals, valid)) if bool(np.any(valid)) else None
                        bus.execute(
                            RasterPatchCommand(
                                world_id=world_id,
                                layer_id=lid,
                                plane="pin_override",
                                chunks=[RasterChunkInput(cx=cx, cy=cy, wsr1_bytes=wsr)],
                            )
                        )
                elif op == "activate_chunk":
                    inactive = [c for c in candidate_chunks if c not in set(active_chunks)]
                    if inactive:
                        bus.execute(
                            ActivateChunksCommand(
                                world_id=world_id, chunks=[rng.choice(inactive)]
                            )
                        )
                elif op == "water_mut":
                    waters = repo.list_instances(world_id, archetype_id="taal")
                    sub = rng.choice(["create", "move", "delete"]) if waters else "create"
                    if sub == "create" or not waters:
                        x0 = round(rng.uniform(-90.0, 90.0), 2)
                        y0 = round(rng.uniform(-40.0, 90.0), 2)
                        geom = (
                            PlanarGeometry(
                                geometry_type=GeometryType.LINESTRING,
                                coordinates=[
                                    [x0, y0],
                                    [
                                        round(x0 + rng.uniform(-30.0, 30.0), 2),
                                        round(y0 + rng.uniform(5.0, 40.0), 2),
                                    ],
                                ],
                            )
                            if rng.random() < 0.7
                            else PlanarGeometry(
                                geometry_type=GeometryType.POINT, coordinates=[x0, y0]
                            )
                        )
                        bus.execute(
                            CreateInstanceCommand(
                                world_id=world_id,
                                archetype_id="taal",
                                name=f"Taal_{step}",
                                properties={"width_m": round(rng.uniform(1.0, 8.0), 2)},
                                geometry=geom,
                            )
                        )
                    elif sub == "move":
                        target_w = rng.choice(waters)
                        nx = round(rng.uniform(-90.0, 90.0), 2)
                        ny = round(rng.uniform(-40.0, 90.0), 2)
                        bus.execute(
                            UpdateInstanceCommand(
                                world_id=world_id,
                                instance_id=target_w.instance_id,
                                geometry=PlanarGeometry(
                                    geometry_type=GeometryType.POINT, coordinates=[nx, ny]
                                ),
                            )
                        )
                    else:
                        bus.execute(
                            DeleteInstanceCommand(
                                world_id=world_id,
                                instance_id=rng.choice(waters).instance_id,
                            )
                        )
                elif op == "decoy_building":
                    buildings = repo.list_instances(
                        world_id, archetype_id="springfield_riverside_cottage"
                    )
                    if not buildings or rng.random() < 0.6:
                        bus.execute(
                            CreateInstanceCommand(
                                world_id=world_id,
                                archetype_id="springfield_riverside_cottage",
                                name=f"RiverSpringHouse_{step}",
                                properties={"stories": rng.randint(1, 3)},
                                geometry=PlanarGeometry(
                                    geometry_type=GeometryType.POINT,
                                    coordinates=[
                                        round(rng.uniform(-60.0, 60.0), 2),
                                        round(rng.uniform(-20.0, 60.0), 2),
                                    ],
                                ),
                            )
                        )
                    else:
                        bus.execute(
                            DeleteInstanceCommand(
                                world_id=world_id,
                                instance_id=rng.choice(buildings).instance_id,
                            )
                        )
                elif op == "climate_mut":
                    if rng.random() < 0.15:
                        # Occasionally set rain_m, rain_amp, or lapse_km back to UNKNOWN (None)
                        prop_patch: dict[str, Any] = {
                            rng.choice(["rain_m", "rain_amp", "lapse_km"]): None
                        }
                    else:
                        prop_patch = {
                            "rain_m": round(rng.uniform(0.30, 1.50), 3),
                            "rain_amp": round(rng.uniform(0.0, 0.85), 3),
                            "wet_peak_d": round(rng.uniform(0.0, 350.0), 1),
                            "temp_k": round(rng.uniform(279.0, 300.0), 2),
                            "lapse_km": round(rng.uniform(0.004, 0.009), 5),
                            "lat_deg": round(rng.uniform(8.0, 60.0), 1),
                        }
                    bus.execute(
                        UpsertSingletonInstanceCommand(
                            world_id=world_id,
                            archetype_id="fuzz_world_fundamentals",
                            properties=prop_patch,
                        )
                    )
                elif op == "step_clock":
                    bus.execute(
                        StepClockCommand(
                            world_id=world_id,
                            ticks=rng.choice([6, 24, 24 * 30, 24 * 90]),
                        )
                    )
                elif op == "halo_param_mut":
                    bus.execute(
                        UpdateRuleConfigCommand(
                            world_id=world_id,
                            rule_id="env.soil_moisture",
                            rule_version="1.0.0",
                            enabled=True,
                            parameters={
                                "seepage_halo_m": round(rng.choice([32.0, 72.0, 140.0, 260.0]), 1)
                            },
                            parameter_specs=registry.get("env.soil_moisture").metadata.parameters,
                        )
                    )
                elif op == "species_def_mut":
                    if len(def_ids) < 2 and rng.random() < 0.4:
                        d_res = bus.execute(
                            CreateDefinitionCommand(
                                world_id=world_id,
                                archetype_id="fuzz_flora",
                                name=f"Flora_{step}",
                                properties={
                                    "moist_tol": {"min": 0.25, "max": 0.75},
                                    "grow_min": round(rng.uniform(80.0, 260.0), 1),
                                },
                            )
                        )
                        def_ids.append(str(d_res.data["definition_id"]))
                    else:
                        did = rng.choice(def_ids)
                        if rng.random() < 0.7:
                            bus.execute(
                                UpdateDefinitionCommand(
                                    world_id=world_id,
                                    definition_id=did,
                                    properties={
                                        "moist_tol": {
                                            "min": round(rng.uniform(0.2, 0.5), 2),
                                            "max": round(rng.uniform(0.6, 0.98), 2),
                                        },
                                        "grow_min": round(rng.uniform(90.0, 300.0), 1),
                                    },
                                )
                            )
                        else:
                            vers = [
                                d
                                for d in repo.list_definitions(world_id, include_archived=True)
                                if d.definition_id == did
                            ]
                            if len(vers) > 1:
                                chosen = rng.choice(vers[:-1])
                                st = repo.get_definition_status(
                                    world_id, did, chosen.definition_version
                                )
                                bus.execute(
                                    SetDefinitionArchivalCommand(
                                        world_id=world_id,
                                        definition_id=did,
                                        definition_version=chosen.definition_version,
                                        is_archived=not st.is_archived,
                                    )
                                )
                elif op == "plant_mut":
                    plants = repo.list_instances(world_id, archetype_id="fuzz_flora")
                    sub_p = (
                        rng.choice(["create", "move", "clear_geom", "pin", "unpin", "migrate", "delete"])
                        if plants
                        else "create"
                    )
                    if sub_p == "create" or not plants:
                        non_arch_defs = [
                            d
                            for d in repo.list_definitions(world_id, include_archived=False)
                            if d.archetype_id == "fuzz_flora"
                        ]
                        if non_arch_defs:
                            chosen_d = rng.choice(non_arch_defs)
                            # Include uncharted coordinates outside [-128..128] too!
                            px = round(rng.uniform(-180.0, 180.0), 2)
                            py = round(rng.uniform(-100.0, 150.0), 2)
                            bus.execute(
                                CreateInstanceCommand(
                                    world_id=world_id,
                                    definition_id=chosen_d.definition_id,
                                    definition_version=chosen_d.definition_version,
                                    name=f"Plant_{step}",
                                    geometry=PlanarGeometry(
                                        geometry_type=GeometryType.POINT,
                                        coordinates=[px, py],
                                    ),
                                )
                            )
                    else:
                        target_p = rng.choice(plants)
                        if sub_p == "move":
                            bus.execute(
                                UpdateInstanceCommand(
                                    world_id=world_id,
                                    instance_id=target_p.instance_id,
                                    geometry=PlanarGeometry(
                                        geometry_type=GeometryType.POINT,
                                        coordinates=[
                                            round(rng.uniform(-180.0, 180.0), 2),
                                            round(rng.uniform(-100.0, 150.0), 2),
                                        ],
                                    ),
                                )
                            )
                        elif sub_p == "clear_geom":
                            bus.execute(
                                UpdateInstanceCommand(
                                    world_id=world_id,
                                    instance_id=target_p.instance_id,
                                    clear_geometry=True,
                                )
                            )
                        elif sub_p == "pin":
                            bus.execute(
                                PinInstancePropertyCommand(
                                    world_id=world_id,
                                    instance_id=target_p.instance_id,
                                    field_name="local_suit",
                                    pinned_value=round(rng.uniform(0.05, 0.95), 3),
                                )
                            )
                        elif sub_p == "unpin":
                            bus.execute(
                                UnpinInstancePropertyCommand(
                                    world_id=world_id,
                                    instance_id=target_p.instance_id,
                                    field_name="local_suit",
                                )
                            )
                        elif sub_p == "migrate" and target_p.definition_id:
                            vers = [
                                d.definition_version
                                for d in repo.list_definitions(world_id, include_archived=False)
                                if d.definition_id == target_p.definition_id
                                and d.definition_version != target_p.definition_version
                            ]
                            if vers:
                                bus.execute(
                                    MigrateInstanceDefinitionCommand(
                                        world_id=world_id,
                                        instance_id=target_p.instance_id,
                                        target_definition_version=rng.choice(vers),
                                    )
                                )
                        elif sub_p == "delete":
                            bus.execute(
                                DeleteInstanceCommand(
                                    world_id=world_id, instance_id=target_p.instance_id
                                )
                            )
                elif op == "undo_or_redo":
                    us = repo.get_undo_state(world_id)
                    if us.redo_stack and rng.random() < 0.45:
                        bus.execute(RedoCommand(world_id=world_id))
                    elif us.undo_stack:
                        bus.execute(UndoCommand(world_id=world_id))
                elif op == "gc_cache":
                    bus.garbage_collect_derived_cache(world_id=world_id)
            except WorldStudioError:
                # Expected domain rejections (e.g. non-undoable boundary) roll back atomically
                pass

        # 1. Incremental dirty-only recalculation
        runner.recalculate(world_id, only_dirty=True)
        inc_snap = _capture_derived_world_snapshot(repo, world_id)

        # 2. Wipe derived_raster_cache and run full clean recalculation (only_dirty=False)
        bus.garbage_collect_derived_cache(world_id=world_id)
        runner.recalculate(world_id, only_dirty=False)
        full_snap = _capture_derived_world_snapshot(repo, world_id)

        _assert_derived_snapshots_equal(inc_snap, full_snap, seed=seed, step=step)


def test_incremental_vs_full_recalculate_fuzz_fast(tmp_path: Path) -> None:
    """Default fast CI guard: 4 seeds x 35 randomized multi-edit batches."""
    for seed in range(4):
        _run_incremental_equivalence_trial(tmp_path, seed=100 + seed, steps=35)


@pytest.mark.slow
def test_incremental_vs_full_recalculate_fuzz_thorough(tmp_path: Path) -> None:
    """Thorough property run: 16 seeds x 80 randomized multi-edit batches."""
    for seed in range(16):
        _run_incremental_equivalence_trial(tmp_path, seed=500 + seed, steps=80)
