"""Milestone 3 Step 6 integration tests: Natural processes (bio.plant_growth, bio.aging_and_spoilage)
and actor-driven resource transfers (act.harvest, act.eat) over direct and 1-hop member_of graphs.
"""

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
    CreateRelationshipCommand,
    CreateWorldCommand,
    RasterChunkInput,
    RasterPatchCommand,
    RegisterArchetypeCommand,
    UpsertSingletonInstanceCommand,
)
from world_studio.core.types import EpistemicState, GeometryType, PlanarGeometry
from world_studio.persistence.db import Database
from world_studio.persistence.queries import ReadRepository
from world_studio.persistence.schema import initialize_database
from world_studio.simulation.plugin import ExplainTarget
from world_studio.simulation.rules import build_default_rule_registry
from world_studio.simulation.runner import SimulationRunner
from world_studio.spatial.raster import RasterTile, encode_wsr1

WORLD_SINGLETON_YAML = """
archetype_id: synthetic_tropical_world
kind: singleton
display_name: Tropical World Climate & Calendar
instance_fields:
  - name: day_len_s
    label: Day Length
    field_type: float
    si_unit: s
    semantics: day_length
  - name: year_days
    label: Days Per Year
    field_type: float
    si_unit: day
    semantics: days_per_year
  - name: seasons
    label: Seasons
    field_type: season_list
    semantics: seasons
  - name: mean_temp_k
    label: Mean Annual Temperature
    field_type: float
    si_unit: K
    semantics: mean_annual_temp
  - name: temp_amp_k
    label: Seasonal Temperature Amplitude
    field_type: float
    si_unit: dK
    semantics: seasonal_temp_amplitude
  - name: lapse_k_m
    label: Lapse Rate
    field_type: float
    si_unit: K/m
    semantics: lapse_rate
  - name: mean_rain_m
    label: Mean Annual Rainfall
    field_type: float
    si_unit: m
    semantics: mean_annual_rainfall
  - name: rain_amp
    label: Seasonal Rainfall Amplitude
    field_type: float
    si_unit: "1"
    semantics: seasonal_rainfall_amplitude
  - name: wet_peak_day
    label: Wet Season Peak Day
    field_type: float
    si_unit: day
    semantics: wet_season_peak_day
  - name: allowed_power
    label: Permitted Power Sources
    field_type: json
    semantics: permitted_power_sources
"""

RIVER_YAML = """
archetype_id: synthetic_river
kind: instance_only
display_name: River
roles: [surface_water]
geometry:
  allowed_geometry_types: [LineString]
  geometry_required: true
instance_fields:
  - name: width_m
    label: Width
    field_type: float
    si_unit: m
    required: true
"""

UNIFIED_PLANT_YAML = """
archetype_id: synthetic_plant_species
kind: entity_pair
display_name: Unified Plant Species
roles: [habitat_species]
geometry:
  allowed_geometry_types: [Point, Polygon]
  geometry_required: true
definition_fields:
  - name: moisture_range
    label: Moisture Range
    field_type: range_float
    si_unit: "1"
    semantics: habitat_moisture_range
    required: true
  - name: temp_range
    label: Temperature Range
    field_type: range_float
    si_unit: K
    semantics: habitat_temperature_range
  - name: maturation_days
    label: Maturation Days
    field_type: float
    si_unit: day
    semantics: crop_maturation_days
  - name: base_yield_kg_m2
    label: Base Yield
    field_type: float
    si_unit: kg/m^2
    semantics: crop_base_yield
instance_fields:
  - name: growth_progress
    label: Growth Progress
    field_type: float
    si_unit: "1"
    semantics: crop_growth_progress
    min_value: 0.0
    max_value: 1.0
  - name: health
    label: Crop Health
    field_type: float
    si_unit: "1"
    semantics: crop_health
    min_value: 0.0
    max_value: 1.0
  - name: ripe_yield_kg
    label: Harvestable Yield
    field_type: float
    si_unit: kg
    semantics: harvestable_yield_mass
    min_value: 0.0
"""

PERSON_YAML = """
archetype_id: synthetic_person
kind: instance_only
display_name: Person
roles: [inhabitant]
geometry:
  allowed_geometry_types: [Point]
  geometry_required: false
relationships:
  - name: member_of
    semantics: member_of
  - name: cultivates
    semantics: cultivates
  - name: uses_storage
    semantics: uses_storage
  - name: uses_tool
    semantics: uses_tool
instance_fields:
  - name: age_yr
    label: Age
    field_type: float
    si_unit: yr
    semantics: inhabitant_age
    min_value: 0.0
    required: true
  - name: food_need_kg_day
    label: Daily Food Need
    field_type: float
    si_unit: kg/day
    semantics: daily_food_need
    min_value: 0.0
    required: true
"""

GROUP_YAML = """
archetype_id: synthetic_household_group
kind: instance_only
display_name: Household Group (Pure Organizational Entity, Zero Engine Role)
geometry:
  allowed_geometry_types: [Point]
  geometry_required: false
relationships:
  - name: cultivates
    semantics: cultivates
  - name: uses_storage
    semantics: uses_storage
  - name: uses_tool
    semantics: uses_tool
instance_fields:
  - name: motto
    label: Household Motto
    field_type: string
"""

GRANARY_YAML = """
archetype_id: synthetic_granary
kind: instance_only
display_name: Granary
roles: [storage]
geometry:
  allowed_geometry_types: [Point]
  geometry_required: false
instance_fields:
  - name: capacity_kg
    label: Capacity
    field_type: float
    si_unit: kg
    semantics: storage_capacity_mass
    min_value: 0.0
    required: true
  - name: stock_kg
    label: Food Stock
    field_type: float
    si_unit: kg
    semantics: food_stock_mass
    min_value: 0.0
    required: true
  - name: spoil_rate
    label: Spoilage Rate
    field_type: float
    si_unit: 1/day
    semantics: storage_spoilage_rate
    min_value: 0.0
"""

TOOL_YAML = """
archetype_id: synthetic_tool
kind: entity_pair
display_name: Tool
geometry:
  allowed_geometry_types: [Point]
  geometry_required: false
definition_fields:
  - name: power_mode
    label: Power Source
    field_type: enum
    enum_values: [manual, animal_draft, mechanical, electric]
    semantics: power_source
    required: true
"""


def _build_mechanism_world(
    tmp_path: Path, name: str
) -> tuple[Database, ReadRepository, CommandBus, SimulationRunner, str]:
    db = Database(tmp_path / f"{name}.sqlite")
    initialize_database(db)
    repo = ReadRepository(db)
    bus = CommandBus(db)
    runner = SimulationRunner(bus=bus, repo=repo, registry=build_default_rule_registry())

    wid = f"w_{name}"
    bus.execute(
        CreateWorldCommand(world_id=wid, name=f"Mechanism Test {name}", chunk_size_m=256.0, prng_seed=777)
    )
    for yml in (
        WORLD_SINGLETON_YAML,
        RIVER_YAML,
        UNIFIED_PLANT_YAML,
        PERSON_YAML,
        GROUP_YAML,
        GRANARY_YAML,
        TOOL_YAML,
    ):
        bus.execute(RegisterArchetypeCommand(world_id=wid, yaml_content=yml))

    # 120-day year with wet peak at day 20 and dry trough around day 80
    bus.execute(
        UpsertSingletonInstanceCommand(
            world_id=wid,
            archetype_id="synthetic_tropical_world",
            properties={
                "day_len_s": 86400.0,
                "year_days": 120.0,
                "seasons": [
                    {"season_id": "wet", "name": "Wet", "start_day_of_year": 0.0, "duration_days": 60.0},
                    {"season_id": "dry", "name": "Dry", "start_day_of_year": 60.0, "duration_days": 60.0},
                ],
                "mean_temp_k": 299.15,
                "temp_amp_k": 1.5,
                "lapse_k_m": 0.006,
                "mean_rain_m": 1.4,
                "rain_amp": 0.80,
                "wet_peak_day": 20.0,
                "allowed_power": ["manual", "animal_draft", "mechanical"],
            },
        )
    )

    bus.execute(ActivateChunksCommand(world_id=wid, chunks=[(0, 0)]))
    bus.execute(
        CreateRasterLayerCommand(
            world_id=wid,
            layer_id="elevation",
            name="Elevation",
            kind="authored",
            cell_size_m=16.0,
            si_unit="m",
        )
    )
    # Flat riparian floodplain (x <= 80m at 15m) rising to sloped upland hill (x > 80m)
    xs = np.linspace(8.0, 248.0, 16, dtype=np.float32)
    elev_1d = np.where(xs <= 80.0, 15.0, 15.0 + 0.35 * (xs - 80.0)).astype(np.float32)
    elev_grid = np.broadcast_to(elev_1d, (16, 16)).copy()
    tile = RasterTile(values=elev_grid, valid=np.ones((16, 16), dtype=np.bool_))
    bus.execute(
        RasterPatchCommand(
            world_id=wid,
            layer_id="elevation",
            chunks=[RasterChunkInput(cx=0, cy=0, wsr1_bytes=encode_wsr1(tile))],
        )
    )
    bus.execute(
        CreateInstanceCommand(
            world_id=wid,
            instance_id="river_main",
            archetype_id="synthetic_river",
            name="Tropical River",
            geometry=PlanarGeometry(
                geometry_type=GeometryType.LINESTRING,
                coordinates=[[16.0, 4.0], [16.0, 252.0]],
            ),
            properties={"width_m": 12.0},
        )
    )
    return db, repo, bus, runner, wid


def test_riparian_vs_dry_upland_plant_growth_and_explain(tmp_path: Path) -> None:
    """Verify bio.plant_growth reuses unified habitat_species moisture/temperature tolerances:
    a riparian rice paddy matures at full health and yield, while an identical upland plot in the dry
    season experiences moisture stress, lower health, slower maturation, and lower yield.
    """
    db, repo, bus, runner, wid = _build_mechanism_world(tmp_path, "plant_growth")

    bus.execute(
        CreateDefinitionCommand(
            world_id=wid,
            definition_id="paddy_rice",
            archetype_id="synthetic_plant_species",
            name="Wetland Paddy Rice",
            properties={
                "moisture_range": {"min": 0.45, "max": 1.0},
                "temp_range": {"min": 292.15, "max": 308.15},
                "maturation_days": 10.0,
                "base_yield_kg_m2": 0.5,
            },
        )
    )

    # Start at day 65 (dry season): river seepage keeps x=20..30m moist, while x=210..220m upland is dry!
    runner.advance_ticks(wid, ticks=65)

    # 10m x 10m = 100 m^2 polygons -> full-health yield = 100 * 0.5 = 50.0 kg
    bus.execute(
        CreateInstanceCommand(
            world_id=wid,
            instance_id="paddy_riparian",
            definition_id="paddy_rice",
            definition_version=1,
            name="Riparian Paddy",
            geometry=PlanarGeometry(
                geometry_type=GeometryType.POLYGON,
                coordinates=[[[16.0, 40.0], [26.0, 40.0], [26.0, 50.0], [16.0, 50.0], [16.0, 40.0]]],
            ),
            properties={"growth_progress": 0.0, "health": 1.0, "ripe_yield_kg": 0.0},
        )
    )
    bus.execute(
        CreateInstanceCommand(
            world_id=wid,
            instance_id="paddy_upland",
            definition_id="paddy_rice",
            definition_version=1,
            name="Dry Upland Paddy",
            geometry=PlanarGeometry(
                geometry_type=GeometryType.POLYGON,
                coordinates=[[[210.0, 40.0], [220.0, 40.0], [220.0, 50.0], [210.0, 50.0], [210.0, 40.0]]],
            ),
            properties={"growth_progress": 0.0, "health": 1.0, "ripe_yield_kg": 0.0},
        )
    )

    # Advance 10 days: riparian paddy reaches 1.0 progress & 50 kg yield; stressed upland paddy lags!
    runner.advance_ticks(wid, ticks=10)

    rip = repo.get_instance(wid, "paddy_riparian")
    upl = repo.get_instance(wid, "paddy_upland")

    assert rip.properties["growth_progress"].epistemic_state == EpistemicState.SIMULATED
    assert rip.properties["growth_progress"].value == pytest.approx(1.0)
    assert rip.properties["health"].value == pytest.approx(1.0)
    assert rip.properties["ripe_yield_kg"].value == pytest.approx(50.0)

    assert upl.properties["growth_progress"].value < 0.5
    assert upl.properties["health"].value < 1.0
    assert upl.properties["ripe_yield_kg"].value == pytest.approx(0.0)

    trace = runner.explain(
        wid,
        ExplainTarget(
            target_kind="instance_property",
            instance_id="paddy_riparian",
            field_name="ripe_yield_kg",
        ),
    )
    assert trace.producing_rule_id == "bio.plant_growth"
    assert trace.effective_value == pytest.approx(50.0)

    db.close()


def test_household_1hop_harvest_seasonal_fallow_eating_aging_spoilage_and_shortage(
    tmp_path: Path,
) -> None:
    """Verify 1-hop member_of household harvest & eating (without a HOUSEHOLD engine role),
    capability enforcement on unpermitted tools, continuous aging (15.5 -> 16.5 yr with zero fixed
    life-stage enum), passive spoilage, and soft FOOD_SHORTAGE warnings.
    """
    db, repo, bus, runner, wid = _build_mechanism_world(tmp_path, "transfers")

    bus.execute(
        CreateDefinitionCommand(
            world_id=wid,
            definition_id="upland_millet",
            archetype_id="synthetic_plant_species",
            name="Rain-Fed Millet",
            properties={
                "moisture_range": {"min": 0.35, "max": 1.0},
                "maturation_days": 5.0,
                "base_yield_kg_m2": 0.4,
            },
        )
    )
    bus.execute(
        CreateDefinitionCommand(
            world_id=wid,
            definition_id="iron_sickle",
            archetype_id="synthetic_tool",
            name="Iron Sickle",
            properties={"power_mode": "manual"},
        )
    )
    bus.execute(
        CreateDefinitionCommand(
            world_id=wid,
            definition_id="electric_harvester",
            archetype_id="synthetic_tool",
            name="Anachronistic Electric Harvester",
            properties={"power_mode": "electric"},
        )
    )

    # Pure organizational household instance (NO engine role)
    bus.execute(
        CreateInstanceCommand(
            world_id=wid,
            instance_id="hh_river",
            archetype_id="synthetic_household_group",
            name="Riverbend Household",
            properties={"motto": "Steady hands"},
        )
    )
    bus.execute(
        CreateInstanceCommand(
            world_id=wid,
            instance_id="granary_main",
            archetype_id="synthetic_granary",
            name="Village Granary",
            properties={"capacity_kg": 500.0, "stock_kg": 10.0, "spoil_rate": 0.01},
        )
    )
    # 10m x 10m = 100 m^2 riparian field -> 40 kg ripe yield every 5 days
    bus.execute(
        CreateInstanceCommand(
            world_id=wid,
            instance_id="field_1",
            definition_id="upland_millet",
            definition_version=1,
            name="East Field",
            geometry=PlanarGeometry(
                geometry_type=GeometryType.POLYGON,
                coordinates=[[[25.0, 80.0], [35.0, 80.0], [35.0, 90.0], [25.0, 90.0], [25.0, 80.0]]],
            ),
            properties={"growth_progress": 0.0, "health": 1.0, "ripe_yield_kg": 0.0},
        )
    )

    # Youth starting at 15.5 yr linked via 1-hop member_of -> hh_river -> cultivates / uses_storage
    bus.execute(
        CreateInstanceCommand(
            world_id=wid,
            instance_id="person_youth",
            archetype_id="synthetic_person",
            name="Koa",
            properties={"age_yr": 15.5, "food_need_kg_day": 0.8},
        )
    )
    bus.execute(
        CreateRelationshipCommand(
            world_id=wid,
            rel_type="member_of",
            source_kind="instance",
            source_id="person_youth",
            target_kind="instance",
            target_id="hh_river",
        )
    )
    bus.execute(
        CreateRelationshipCommand(
            world_id=wid,
            rel_type="cultivates",
            source_kind="instance",
            source_id="hh_river",
            target_kind="instance",
            target_id="field_1",
        )
    )
    bus.execute(
        CreateRelationshipCommand(
            world_id=wid,
            rel_type="uses_storage",
            source_kind="instance",
            source_id="hh_river",
            target_kind="instance",
            target_id="granary_main",
        )
    )
    bus.execute(
        CreateRelationshipCommand(
            world_id=wid,
            rel_type="uses_tool",
            source_kind="instance",
            source_id="person_youth",
            target_kind="definition",
            target_id="iron_sickle",
        )
    )

    # Step 5 days: field_1 matures (40 kg), Koa harvests 40 kg into granary_main and replants field_1!
    runner.advance_ticks(wid, ticks=5)
    granary = repo.get_instance(wid, "granary_main")
    field = repo.get_instance(wid, "field_1")
    assert granary.properties["stock_kg"].value > 40.0
    assert field.properties["growth_progress"].value == pytest.approx(0.0)
    assert field.properties["ripe_yield_kg"].value == pytest.approx(0.0)

    # Step remaining 115 days to complete 1 full 120-day orbital year: Koa ages continuously 15.5 -> 16.5 yr
    runner.advance_ticks(wid, ticks=115)
    koa = repo.get_instance(wid, "person_youth")
    assert koa.properties["age_yr"].value == pytest.approx(16.5, rel=1e-5)

    age_trace = runner.explain(
        wid,
        ExplainTarget(
            target_kind="instance_property",
            instance_id="person_youth",
            field_name="age_yr",
        ),
    )
    assert age_trace.producing_rule_id == "bio.aging_and_spoilage"

    # Verify capability rejection when an uncultivated ripe field is assigned to an actor with electric_harvester
    bus.execute(
        CreateInstanceCommand(
            world_id=wid,
            instance_id="field_relic_test",
            definition_id="upland_millet",
            definition_version=1,
            name="Relic Test Plot",
            geometry=PlanarGeometry(
                geometry_type=GeometryType.POLYGON,
                coordinates=[[[25.0, 110.0], [35.0, 110.0], [35.0, 120.0], [25.0, 120.0], [25.0, 110.0]]],
            ),
            properties={"growth_progress": 1.0, "health": 1.0, "ripe_yield_kg": 25.0},
        )
    )
    bus.execute(
        CreateInstanceCommand(
            world_id=wid,
            instance_id="empty_bin",
            archetype_id="synthetic_granary",
            name="Empty Bin",
            properties={"capacity_kg": 100.0, "stock_kg": 0.0, "spoil_rate": 0.0},
        )
    )
    bus.execute(
        CreateInstanceCommand(
            world_id=wid,
            instance_id="person_relic_worker",
            archetype_id="synthetic_person",
            name="Taro",
            properties={"age_yr": 28.0, "food_need_kg_day": 1.0},
        )
    )
    for rtype, tkind, tid in (
        ("cultivates", "instance", "field_relic_test"),
        ("uses_storage", "instance", "empty_bin"),
        ("uses_tool", "definition", "electric_harvester"),
    ):
        bus.execute(
            CreateRelationshipCommand(
                world_id=wid,
                rel_type=rtype,
                source_kind="instance",
                source_id="person_relic_worker",
                target_kind=tkind,
                target_id=tid,
            )
        )

    runner.advance_ticks(wid, ticks=1)
    # Harvest using electric_harvester was rejected by Capability check -> empty_bin remained 0.0 kg,
    # and Taro's daily consumption recorded a soft FOOD_SHORTAGE warning without crashing!
    assert repo.get_instance(wid, "empty_bin").properties["stock_kg"].value == pytest.approx(0.0)
    assert repo.get_instance(wid, "field_relic_test").properties["ripe_yield_kg"].value == pytest.approx(25.0)
    shortages = [
        w
        for w in repo.list_consistency_warnings(wid)
        if w["code"] == "FOOD_SHORTAGE" and w["target_id"] == "person_relic_worker"
    ]
    assert len(shortages) == 1

    db.close()


def test_declared_relationship_semantics_custom_names_and_zero_name_guessing(
    tmp_path: Path,
) -> None:
    """Verify act.harvest and act.eat resolve relationships strictly via declared RelationshipSemantic
    (allowing arbitrary world-specific relationship names while refusing to guess undeclared string names).
    """
    db, repo, bus, runner, wid = _build_mechanism_world(tmp_path, "rel_semantics")

    custom_folk_yaml = """
archetype_id: custom_folk
kind: instance_only
display_name: Custom Folk
roles: [inhabitant]
geometry:
  allowed_geometry_types: [Point]
  geometry_required: false
relationships:
  - name: belongs_to_hearth
    semantics: member_of
  - name: sworn_friend_of
instance_fields:
  - name: age_yr
    label: Age
    field_type: float
    si_unit: yr
    semantics: inhabitant_age
    required: true
  - name: ration_kg
    label: Daily Food
    field_type: float
    si_unit: kg/day
    semantics: daily_food_need
    required: true
"""
    custom_hearth_yaml = """
archetype_id: custom_hearth
kind: instance_only
display_name: Custom Hearth
relationships:
  - name: tends_terrace
    semantics: cultivates
  - name: draws_grain_from
    semantics: uses_storage
instance_fields:
  - name: banner
    label: Banner
    field_type: string
"""
    # Decoy person with NO RelationshipSemantic declared (even if using literal "cultivates" / "uses_storage"!)
    decoy_folk_yaml = """
archetype_id: unsemanticized_decoy_folk
kind: instance_only
display_name: Unsemanticized Decoy Folk
roles: [inhabitant]
geometry:
  allowed_geometry_types: [Point]
  geometry_required: false
allowed_relationships: [cultivates, uses_storage]
instance_fields:
  - name: age_yr
    label: Age
    field_type: float
    si_unit: yr
    semantics: inhabitant_age
    required: true
  - name: ration_kg
    label: Daily Food
    field_type: float
    si_unit: kg/day
    semantics: daily_food_need
    required: true
"""
    for yml in (custom_folk_yaml, custom_hearth_yaml, decoy_folk_yaml):
        bus.execute(RegisterArchetypeCommand(world_id=wid, yaml_content=yml))

    bus.execute(
        CreateDefinitionCommand(
            world_id=wid,
            definition_id="terrace_grain",
            archetype_id="synthetic_plant_species",
            name="Terrace Grain",
            properties={
                "moisture_range": {"min": 0.30, "max": 1.0},
                "maturation_days": 5.0,
                "base_yield_kg_m2": 0.3,
            },
        )
    )

    # 1. Custom relationship names with declared semantics -> harvest & eating work!
    bus.execute(
        CreateInstanceCommand(
            world_id=wid,
            instance_id="terrace_custom",
            definition_id="terrace_grain",
            definition_version=1,
            name="Custom Terrace",
            geometry=PlanarGeometry(
                geometry_type=GeometryType.POLYGON,
                coordinates=[[[20.0, 20.0], [30.0, 20.0], [30.0, 30.0], [20.0, 30.0], [20.0, 20.0]]],
            ),
            properties={"growth_progress": 1.0, "health": 1.0, "ripe_yield_kg": 30.0},
        )
    )
    bus.execute(
        CreateInstanceCommand(
            world_id=wid,
            instance_id="bin_custom",
            archetype_id="synthetic_granary",
            name="Custom Bin",
            properties={"capacity_kg": 200.0, "stock_kg": 5.0, "spoil_rate": 0.0},
        )
    )
    bus.execute(
        CreateInstanceCommand(
            world_id=wid,
            instance_id="hearth_1",
            archetype_id="custom_hearth",
            name="First Hearth",
            properties={"banner": "Sun"},
        )
    )
    bus.execute(
        CreateInstanceCommand(
            world_id=wid,
            instance_id="folk_custom",
            archetype_id="custom_folk",
            name="Sora",
            properties={"age_yr": 24.0, "ration_kg": 1.0},
        )
    )
    for rtype, src, tgt in (
        ("belongs_to_hearth", "folk_custom", "hearth_1"),
        ("tends_terrace", "hearth_1", "terrace_custom"),
        ("draws_grain_from", "hearth_1", "bin_custom"),
    ):
        bus.execute(
            CreateRelationshipCommand(
                world_id=wid,
                rel_type=rtype,
                source_kind="instance",
                source_id=src,
                target_kind="instance",
                target_id=tgt,
            )
        )

    # 2. Decoy literal "cultivates" & "uses_storage" WITHOUT declared semantics -> NEVER guessed!
    bus.execute(
        CreateInstanceCommand(
            world_id=wid,
            instance_id="terrace_decoy",
            definition_id="terrace_grain",
            definition_version=1,
            name="Decoy Terrace",
            geometry=PlanarGeometry(
                geometry_type=GeometryType.POLYGON,
                coordinates=[[[20.0, 40.0], [30.0, 40.0], [30.0, 50.0], [20.0, 50.0], [20.0, 40.0]]],
            ),
            properties={"growth_progress": 1.0, "health": 1.0, "ripe_yield_kg": 30.0},
        )
    )
    bus.execute(
        CreateInstanceCommand(
            world_id=wid,
            instance_id="bin_decoy",
            archetype_id="synthetic_granary",
            name="Decoy Bin",
            properties={"capacity_kg": 200.0, "stock_kg": 5.0, "spoil_rate": 0.0},
        )
    )
    bus.execute(
        CreateInstanceCommand(
            world_id=wid,
            instance_id="folk_decoy",
            archetype_id="unsemanticized_decoy_folk",
            name="Decoy",
            properties={"age_yr": 24.0, "ration_kg": 1.0},
        )
    )
    for rtype, src, tgt in (
        ("cultivates", "folk_decoy", "terrace_decoy"),
        ("uses_storage", "folk_decoy", "bin_decoy"),
    ):
        bus.execute(
            CreateRelationshipCommand(
                world_id=wid,
                rel_type=rtype,
                source_kind="instance",
                source_id=src,
                target_kind="instance",
                target_id=tgt,
            )
        )

    runner.advance_ticks(wid, ticks=1)

    # Custom semanticized links harvested 30 kg into bin_custom (5 + 30 - 1 = 34 kg)!
    assert repo.get_instance(wid, "bin_custom").properties["stock_kg"].value == pytest.approx(34.0)
    assert repo.get_instance(wid, "terrace_custom").properties["ripe_yield_kg"].value == pytest.approx(0.0)

    # Decoy unsemanticized links were NOT guessed: terrace_decoy kept 30 kg, bin_decoy stayed at 5 kg,
    # and folk_decoy emitted a FOOD_SHORTAGE warning because no USES_STORAGE semantic was declared!
    assert repo.get_instance(wid, "terrace_decoy").properties["ripe_yield_kg"].value == pytest.approx(30.0)
    assert repo.get_instance(wid, "bin_decoy").properties["stock_kg"].value == pytest.approx(5.0)
    shortages = [
        w
        for w in repo.list_consistency_warnings(wid)
        if w["code"] == "FOOD_SHORTAGE" and w["target_id"] == "folk_decoy"
    ]
    assert len(shortages) == 1

    db.close()
