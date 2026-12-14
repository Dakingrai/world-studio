"""Milestone 2.1b tests: tropical wet/dry rainfall seasonality & joint hydrothermal growing season."""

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
    CreateWorldCommand,
    RasterChunkInput,
    RasterPatchCommand,
    RegisterArchetypeCommand,
    StepClockCommand,
    UndoCommand,
    UpsertSingletonInstanceCommand,
)
from world_studio.core.errors import ValidationError
from world_studio.core.types import GeometryType, PlanarGeometry
from world_studio.persistence.db import Database
from world_studio.persistence.queries import ReadRepository
from world_studio.persistence.schema import initialize_database
from world_studio.simulation.plugin import ExplainTarget
from world_studio.simulation.rules import build_default_rule_registry
from world_studio.simulation.runner import SimulationRunner
from world_studio.spatial.raster import RasterTile, encode_wsr1

TROPICAL_CALENDAR_YAML = """
archetype_id: tropical_calendar
kind: singleton
display_name: Tropical Calendar
instance_fields:
  - name: day_len_s
    label: Day Length
    field_type: float
    si_unit: s
    semantics: day_length
    min_value: 60.0
  - name: year_days
    label: Days Per Year
    field_type: float
    si_unit: day
    semantics: days_per_year
    min_value: 1.0
  - name: ref_lat_deg
    label: Reference Latitude
    field_type: float
    si_unit: deg
    semantics: reference_latitude
    min_value: -90.0
    max_value: 90.0
  - name: seasons
    label: Wet & Dry Seasons
    field_type: season_list
    semantics: seasons
"""

TROPICAL_CLIMATE_YAML = """
archetype_id: tropical_monsoon_climate
kind: singleton
display_name: Tropical Monsoon Climate
instance_fields:
  - name: mean_rain_m
    label: Mean Annual Rainfall
    field_type: float
    si_unit: m
    display_unit: mm
    semantics: mean_annual_rainfall
    min_value: 0.0
  - name: rain_seasonality_amp
    label: Seasonal Rainfall Amplitude
    field_type: float
    si_unit: "1"
    semantics: seasonal_rainfall_amplitude
    min_value: 0.0
    max_value: 1.0
  - name: wet_peak_day
    label: Wet Season Peak Day
    field_type: float
    si_unit: day
    semantics: wet_season_peak_day
    min_value: 0.0
  - name: mean_temp_k
    label: Mean Annual Temperature
    field_type: float
    si_unit: K
    display_unit: C
    semantics: mean_annual_temp
  - name: temp_amp_dk
    label: Seasonal Temperature Amplitude
    field_type: float
    si_unit: dK
    semantics: seasonal_temp_amplitude
    min_value: 0.0
  - name: lapse_k_per_m
    label: Elevation Lapse Rate
    field_type: float
    si_unit: K/m
    semantics: lapse_rate
    min_value: 0.0
"""

TROPICAL_RIVER_YAML = """
archetype_id: tropical_river
kind: instance_only
display_name: Tropical River
roles: [surface_water]
geometry:
  allowed_geometry_types: [LineString, Polygon]
  geometry_required: true
instance_fields:
  - name: width_m
    label: Channel Width
    field_type: float
    si_unit: m
"""

TROPICAL_CROP_SHRUB_YAML = """
archetype_id: tropical_plant
kind: entity_pair
display_name: Tropical Plant
roles: [habitat_species]
geometry:
  allowed_geometry_types: [Point]
  geometry_required: false
definition_fields:
  - name: moisture_tol
    label: Moisture Tolerance
    field_type: range_float
    si_unit: "1"
    semantics: habitat_moisture_range
    required: true
  - name: growing_days_min
    label: Minimum Growing Days
    field_type: float
    si_unit: day
    semantics: habitat_growing_days_min
    required: true
  - name: maturation_d
    label: Maturation Days
    field_type: float
    si_unit: day
    semantics: crop_maturation_days
    required: false
instance_fields:
  - name: local_suitability
    label: Local Suitability
    field_type: float
    si_unit: "1"
    semantics: habitat_suitability
    derived_by_rule: eco.plant_instance_check
"""


def _setup_tropical_world(tmp_path: Path) -> tuple[CommandBus, ReadRepository, SimulationRunner, str]:
    db = Database(tmp_path / "tropical_m2_1.sqlite3")
    initialize_database(db)
    bus = CommandBus(db)
    repo = ReadRepository(db)
    runner = SimulationRunner(bus=bus, repo=repo, registry=build_default_rule_registry())

    res = bus.execute(
        CreateWorldCommand(
            name="sandbox_tropics",
            chunk_size_m=256.0,
            prng_seed=42,
            # Default seconds_per_tick = 86400.0 (1 world day per tick!)
        )
    )
    world_id = str(res.data["world_id"])

    for yml in (
        TROPICAL_CALENDAR_YAML,
        TROPICAL_CLIMATE_YAML,
        TROPICAL_RIVER_YAML,
        TROPICAL_CROP_SHRUB_YAML,
    ):
        bus.execute(RegisterArchetypeCommand(world_id=world_id, yaml_content=yml))

    # 360-day tropical year: Wet season [0, 180) peaking at day 90; Dry season [180, 360) trough at day 270
    bus.execute(
        UpsertSingletonInstanceCommand(
            world_id=world_id,
            archetype_id="tropical_calendar",
            properties={
                "day_len_s": 86400.0,
                "year_days": 360.0,
                "ref_lat_deg": 12.0,
                "seasons": [
                    {
                        "season_id": "wet",
                        "name": "Wet Monsoon",
                        "start_day_of_year": 0.0,
                        "duration_days": 180.0,
                        "temp_offset_factor": 0.4,
                    },
                    {
                        "season_id": "dry",
                        "name": "Dry Season",
                        "start_day_of_year": 180.0,
                        "duration_days": 180.0,
                        "temp_offset_factor": -0.4,
                    },
                ],
            },
        )
    )
    bus.execute(
        UpsertSingletonInstanceCommand(
            world_id=world_id,
            archetype_id="tropical_monsoon_climate",
            properties={
                "mean_rain_m": 1.00,           # 1,000 mm/yr annual mean
                "rain_seasonality_amp": 0.80,  # Wet peak: 1.80 m/yr; Dry trough: 0.20 m/yr
                "wet_peak_day": 90.0,
                "mean_temp_k": 299.15,         # 26 °C warm frost-free lowland
                "temp_amp_dk": 3.0,
                "lapse_k_per_m": 0.0065,
            },
        )
    )

    # Activate lowland chunk (0, 0) [x in 0..256] and distant upland/highland chunk (3, 0) [x in 768..1024]
    bus.execute(ActivateChunksCommand(world_id=world_id, chunks=[(0, 0), (3, 0)]))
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

    # Chunk (0, 0): flat lowland river floodplain at 40 m
    lowland_tile = RasterTile(
        values=np.full((32, 32), 40.0, dtype=np.float32),
        valid=np.ones((32, 32), dtype=np.bool_),
    )
    # Chunk (3, 0): rows 0..16 are 120 m tropical upland (> 750 m from river -> zero seepage);
    # rows 16..32 are 3,900 m tropical alpine summit (cold frost-limited!)
    upland_vals = np.full((32, 32), 120.0, dtype=np.float32)
    upland_vals[16:32, :] = np.float32(3900.0)
    upland_tile = RasterTile(values=upland_vals, valid=np.ones((32, 32), dtype=np.bool_))

    bus.execute(
        RasterPatchCommand(
            world_id=world_id,
            layer_id="elevation",
            plane="authored",
            chunks=[
                RasterChunkInput(cx=0, cy=0, wsr1_bytes=encode_wsr1(lowland_tile)),
                RasterChunkInput(cx=3, cy=0, wsr1_bytes=encode_wsr1(upland_tile)),
            ],
        )
    )

    # Place tropical river along x = 16.0 m in chunk (0, 0)
    bus.execute(
        CreateInstanceCommand(
            world_id=world_id,
            archetype_id="tropical_river",
            name="Rio Verde",
            properties={"width_m": 18.0},
            geometry=PlanarGeometry(
                geometry_type=GeometryType.LINESTRING,
                coordinates=[[16.0, 0.0], [16.0, 256.0]],
            ),
        )
    )
    return bus, repo, runner, world_id


def test_rejects_invalid_rainfall_seasonality_units_and_bounds(tmp_path: Path) -> None:
    db = Database(tmp_path / "bad_seasonality.sqlite3")
    initialize_database(db)
    bus = CommandBus(db)
    world_id = str(bus.execute(CreateWorldCommand(name="w")).data["world_id"])

    bad_amp_unit_yaml = """
archetype_id: bad_rain_amp
kind: singleton
display_name: Bad Rain Amp
instance_fields:
  - name: amp
    label: Amp
    field_type: float
    si_unit: m
    semantics: seasonal_rainfall_amplitude
"""
    with pytest.raises(ValidationError, match="seasonal_rainfall_amplitude"):
        bus.execute(RegisterArchetypeCommand(world_id=world_id, yaml_content=bad_amp_unit_yaml))

    bad_peak_unit_yaml = """
archetype_id: bad_wet_peak
kind: singleton
display_name: Bad Wet Peak
instance_fields:
  - name: peak
    label: Peak
    field_type: float
    si_unit: s
    semantics: wet_season_peak_day
"""
    with pytest.raises(ValidationError, match="wet_season_peak_day"):
        bus.execute(RegisterArchetypeCommand(world_id=world_id, yaml_content=bad_peak_unit_yaml))

    valid_yaml = """
archetype_id: ok_rain_amp
kind: singleton
display_name: OK Rain Amp
instance_fields:
  - name: amp
    label: Amp
    field_type: float
    si_unit: "1"
    semantics: seasonal_rainfall_amplitude
"""
    bus.execute(RegisterArchetypeCommand(world_id=world_id, yaml_content=valid_yaml))
    # Amplitude > 1.0 would imply negative dry-season rainfall -> must be rejected!
    with pytest.raises(ValidationError, match="seasonal_rainfall_amplitude"):
        bus.execute(
            UpsertSingletonInstanceCommand(
                world_id=world_id,
                archetype_id="ok_rain_amp",
                properties={"amp": 1.35},
            )
        )


def test_tropical_wet_vs_dry_season_soil_moisture_riparian_buffer_and_clock_invalidation(
    tmp_path: Path,
) -> None:
    bus, repo, runner, world_id = _setup_tropical_world(tmp_path)

    # Create a moisture-demanding perennial wetland plant (requires >= 0.55 moisture year-round)
    # and a seasonal wet-season annual upland crop (maturation_d = 100 d, moisture [0.45, 0.98])
    sp_res = bus.execute(
        CreateDefinitionCommand(
            world_id=world_id,
            archetype_id="tropical_plant",
            name="Wetland Taro",
            properties={
                "moisture_tol": {"min": 0.58, "max": 1.00},
                "growing_days_min": 180.0,
            },
        )
    )
    taro_def_id = str(sp_res.data["definition_id"])
    upland_crop_def_id = str(
        bus.execute(
            CreateDefinitionCommand(
                world_id=world_id,
                archetype_id="tropical_plant",
                name="Wet-Season Millet",
                properties={
                    "moisture_tol": {"min": 0.45, "max": 0.98},
                    "growing_days_min": 100.0,
                    "maturation_d": 100.0,
                },
            )
        ).data["definition_id"]
    )
    upland_plant_id = str(
        bus.execute(
            CreateInstanceCommand(
                world_id=world_id,
                definition_id=taro_def_id,
                definition_version=1,
                name="Upland Taro",
                geometry=PlanarGeometry(geometry_type=GeometryType.POINT, coordinates=[800.0, 40.0]),
            )
        ).data["instance_id"]
    )
    riparian_plant_id = str(
        bus.execute(
            CreateInstanceCommand(
                world_id=world_id,
                definition_id=taro_def_id,
                definition_version=1,
                name="Riparian Taro",
                geometry=PlanarGeometry(geometry_type=GeometryType.POINT, coordinates=[20.0, 40.0]),
            )
        ).data["instance_id"]
    )
    upland_seasonal_crop_id = str(
        bus.execute(
            CreateInstanceCommand(
                world_id=world_id,
                definition_id=upland_crop_def_id,
                definition_version=1,
                name="Upland Millet Plot",
                geometry=PlanarGeometry(geometry_type=GeometryType.POINT, coordinates=[800.0, 60.0]),
            )
        ).data["instance_id"]
    )

    # 1. Step clock to peak WET season: day 90 (90 daily ticks at default 86,400 s/tick)
    bus.execute(StepClockCommand(world_id=world_id, ticks=90))
    cal_wet = repo.get_calendar_readout(world_id)
    assert cal_wet.day_of_year == 90
    assert cal_wet.active_season_id == "wet"

    runner.recalculate(world_id, only_dirty=True)
    sm_rip_wet = repo.get_derived_cache_tile(world_id, "soil_moisture", 0, 0)
    sm_up_wet = repo.get_derived_cache_tile(world_id, "soil_moisture", 3, 0)
    assert sm_rip_wet is not None and sm_up_wet is not None

    # At day 90 (peak wet: 1.80 m/yr), even upland (chunk 3, row 5, col 4 -> x=804, y=44) is moist (> 0.70)!
    upland_wet_val = float(sm_up_wet.values[5, 4])
    riparian_wet_val = float(sm_rip_wet.values[5, 2])
    assert upland_wet_val > 0.70
    assert riparian_wet_val > 0.85

    # Growing-period check (ADR-005 §2.4): even in peak wet season, perennial Upland Taro warns
    # consistently because conditions fall outside [0.55, 0.98] for most of the 360-day year,
    # whereas Riparian Taro (river seepage) and 100-day seasonal Upland Millet have zero warnings!
    warns_wet = {w["target_id"]: w for w in repo.list_consistency_warnings(world_id)}
    assert upland_plant_id in warns_wet
    assert warns_wet[upland_plant_id]["code"] == "UNSUITABLE_HABITAT"
    assert riparian_plant_id not in warns_wet
    assert upland_seasonal_crop_id not in warns_wet

    # 2. Step clock 180 days forward to peak DRY season: day 270 (+180 daily ticks)
    bus.execute(StepClockCommand(world_id=world_id, ticks=180))
    cal_dry = repo.get_calendar_readout(world_id)
    assert cal_dry.day_of_year == 270
    assert cal_dry.active_season_id == "dry"

    # Stepping the clock dirties env.soil_moisture, eco.species_suitability, and eco.plant_instance_check,
    # while env.growing_season (full-year orbital integral) remains clean!
    dirty_states = {s.rule_id: s for s in runner.inspect_rule_states(world_id)}
    assert dirty_states["env.soil_moisture"].dirty_chunks == [(0, 0), (3, 0)]
    assert dirty_states["eco.species_suitability"].dirty_chunks == [(0, 0), (3, 0)]
    assert dirty_states["env.growing_season"].dirty_chunks == []

    runner.recalculate(world_id, only_dirty=True)
    sm_rip_dry = repo.get_derived_cache_tile(world_id, "soil_moisture", 0, 0)
    sm_up_dry = repo.get_derived_cache_tile(world_id, "soil_moisture", 3, 0)
    assert sm_rip_dry is not None and sm_up_dry is not None

    # At day 270 (peak dry: 0.20 m/yr -> rain_term = 0.60 * (0.20 / 1.20) = 0.10):
    # Upland drops to ~0.10 (drought!), while riparian next to Rio Verde stays buffered (~0.53)!
    upland_dry_val = float(sm_up_dry.values[5, 4])
    riparian_dry_val = float(sm_rip_dry.values[5, 2])
    assert upland_dry_val == pytest.approx(0.10, abs=0.02)
    assert riparian_dry_val > 0.48
    assert upland_wet_val - upland_dry_val > 0.55

    # Warnings DO NOT FLIP across wet vs. dry seasons: Upland Taro still warns, and neither
    # Riparian Taro nor 100-day seasonal Upland Millet emits a false dry-season warning!
    warns_dry = {w["target_id"]: w for w in repo.list_consistency_warnings(world_id)}
    assert set(warns_dry.keys()) == {upland_plant_id}
    assert warns_dry[upland_plant_id]["code"] == "UNSUITABLE_HABITAT"

    # Verify explain() exposes orbital day and seasonal rainfall modulation terms
    trace_dry = runner.explain(
        world_id,
        ExplainTarget(target_kind="raster_point", layer_id="soil_moisture", x_m=800.0, y_m=40.0),
    )
    term_names = {t.name: t.value for t in trace_dry.intermediate_terms}
    assert term_names["orbital_day_of_year"] == pytest.approx(270.0, abs=1e-3)
    assert term_names["seasonal_rainfall_multiplier"] == pytest.approx(0.20, abs=1e-3)
    assert term_names["effective_seasonal_rainfall_m"] == pytest.approx(0.20, abs=1e-3)

    # Undoing StepClock marks env.soil_moisture dirty again and restores wet-season moisture!
    bus.execute(UndoCommand(world_id=world_id))
    runner.recalculate(world_id, only_dirty=True)
    sm_up_restored = repo.get_derived_cache_tile(world_id, "soil_moisture", 3, 0)
    assert sm_up_restored is not None
    assert float(sm_up_restored.values[5, 4]) == pytest.approx(upland_wet_val, abs=1e-5)


def test_tropical_growing_season_is_hydrothermally_bounded_not_whole_year_everywhere(
    tmp_path: Path,
) -> None:
    bus, repo, runner, world_id = _setup_tropical_world(tmp_path)
    runner.recalculate(world_id, only_dirty=True)

    gs_low = repo.get_derived_cache_tile(world_id, "growing_season_days", 0, 0)
    gs_high = repo.get_derived_cache_tile(world_id, "growing_season_days", 3, 0)
    assert gs_low is not None and gs_high is not None

    # Tropical lowland (26 °C, frost-free 360/360 days, but dry season drops below 0.50 m/yr threshold):
    # cos(theta) >= (0.50/1.00 - 1)/0.80 = -0.625 -> ~233 days/yr (strictly < 360 days!)
    lowland_days = float(gs_low.values[4, 4])
    assert 200.0 < lowland_days < 260.0

    # High tropical alpine summit (3,900 m -> local mean ~0.8 °C < 5 °C frost threshold) is frost-limited (~0 d)
    alpine_days = float(gs_high.values[24, 4])
    assert alpine_days < 30.0

    # Explain exposes thermal_favorable_fraction, hygric_favorable_fraction, and frost_and_moisture_fraction
    gs_trace = runner.explain(
        world_id,
        ExplainTarget(target_kind="raster_point", layer_id="growing_season_days", x_m=40.0, y_m=40.0),
    )
    inter = {t.name: t.value for t in gs_trace.intermediate_terms}
    assert inter["frost_free_fraction"] == pytest.approx(1.0, abs=1e-3)
    assert 0.55 < float(inter["moisture_favorable_fraction"]) < 0.75
    assert float(inter["joint_growing_fraction"]) == pytest.approx(
        float(inter["moisture_favorable_fraction"]), abs=1e-3
    )

    # Arid warm desert (mean_rain_m = 0.15 m, rain_seasonality_amp = 0.0 -> never reaches 0.50 m/yr)
    bus.execute(
        UpsertSingletonInstanceCommand(
            world_id=world_id,
            archetype_id="tropical_monsoon_climate",
            properties={
                "mean_rain_m": 0.15,
                "rain_seasonality_amp": 0.0,
                "wet_peak_day": 90.0,
                "mean_temp_k": 299.15,
                "temp_amp_dk": 3.0,
                "lapse_k_per_m": 0.0065,
            },
        )
    )
    runner.recalculate(world_id, only_dirty=True)
    gs_desert = repo.get_derived_cache_tile(world_id, "growing_season_days", 0, 0)
    assert gs_desert is not None
    assert float(gs_desert.values[4, 4]) == pytest.approx(0.0, abs=1e-5)


def test_unknown_seasonal_rainfall_fields_propagate_unknown_without_silent_zero_default(
    tmp_path: Path,
) -> None:
    bus, repo, runner, world_id = _setup_tropical_world(tmp_path)

    # Leave rain_seasonality_amp UNKNOWN (value=None) on a schema that declares it!
    bus.execute(
        UpsertSingletonInstanceCommand(
            world_id=world_id,
            archetype_id="tropical_monsoon_climate",
            properties={
                "mean_rain_m": 1.20,
                "rain_seasonality_amp": None,
                "wet_peak_day": 90.0,
                "mean_temp_k": 299.15,
                "temp_amp_dk": 3.0,
                "lapse_k_per_m": 0.0065,
            },
        )
    )
    runner.recalculate(world_id, only_dirty=True)

    sm_tile = repo.get_derived_cache_tile(world_id, "soil_moisture", 0, 0)
    gs_tile = repo.get_derived_cache_tile(world_id, "growing_season_days", 0, 0)
    assert sm_tile is not None and gs_tile is not None
    assert not np.any(sm_tile.valid)
    assert not np.any(gs_tile.valid)
