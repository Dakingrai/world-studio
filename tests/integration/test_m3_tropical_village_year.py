"""Milestone 3 Acceptance Test: 1-Year Sandbox Tropical River Village stepped deterministically
through 360 daily ticks using fundamental mechanisms (not predefined institutional engines).
"""

from __future__ import annotations

import time
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from world_studio.api.app import create_app
from world_studio.core.commands.bus import CommandBus
from world_studio.core.commands.models import (
    ActivateChunksCommand,
    BranchWorldFromSnapshotCommand,
    ConfigureClockCommand,
    CreateDefinitionCommand,
    CreateInstanceCommand,
    CreateRasterLayerCommand,
    CreateRelationshipCommand,
    CreateSnapshotCommand,
    CreateWorldCommand,
    DeleteInstanceCommand,
    RasterChunkInput,
    RasterPatchCommand,
    RegisterArchetypeCommand,
    UpdateRuleConfigCommand,
    UpsertNoteCommand,
    UpsertSingletonInstanceCommand,
)
from world_studio.core.types import EpistemicState, GeometryType, PlanarGeometry
from world_studio.persistence.canonical_hash import compute_current_state_hash
from world_studio.persistence.db import Database
from world_studio.persistence.export_import import export_world, import_world
from world_studio.persistence.queries import ReadRepository
from world_studio.persistence.schema import initialize_database
from world_studio.schemas_entities.models import NoteAttachment
from world_studio.simulation.rules import build_default_rule_registry
from world_studio.simulation.runner import SimulationRunner
from world_studio.spatial.raster import RasterTile, encode_wsr1

VILLAGE_WORLD_SINGLETON_YAML = """
archetype_id: tropical_world_fundamentals
kind: singleton
display_name: Tropical World Climate, Calendar & Technology
instance_fields:
  - name: day_length_s
    label: Day Length
    field_type: float
    si_unit: s
    semantics: day_length
  - name: days_per_year
    label: Days Per Year
    field_type: float
    si_unit: day
    semantics: days_per_year
  - name: ref_latitude_deg
    label: Reference Latitude
    field_type: float
    si_unit: deg
    semantics: reference_latitude
  - name: seasons
    label: Seasons
    field_type: season_list
    semantics: seasons
  - name: mean_annual_temp_k
    label: Mean Annual Temperature
    field_type: float
    si_unit: K
    semantics: mean_annual_temp
  - name: seasonal_temp_amp_dk
    label: Seasonal Temperature Amplitude
    field_type: float
    si_unit: dK
    semantics: seasonal_temp_amplitude
  - name: lapse_rate_k_m
    label: Lapse Rate
    field_type: float
    si_unit: K/m
    semantics: lapse_rate
  - name: mean_annual_rain_m
    label: Mean Annual Rainfall
    field_type: float
    si_unit: m
    semantics: mean_annual_rainfall
  - name: seasonal_rain_amp
    label: Seasonal Rainfall Amplitude
    field_type: float
    si_unit: "1"
    semantics: seasonal_rainfall_amplitude
  - name: wet_peak_day
    label: Wet Season Peak Day
    field_type: float
    si_unit: day
    semantics: wet_season_peak_day
  - name: permitted_power
    label: Permitted Power Sources
    field_type: json
    semantics: permitted_power_sources
"""

RIVER_ARCH_YAML = """
archetype_id: river_reach
kind: instance_only
display_name: River Reach
roles: [surface_water]
geometry:
  allowed_geometry_types: [LineString]
  geometry_required: true
instance_fields:
  - name: channel_width_m
    label: Channel Width
    field_type: float
    si_unit: m
    required: true
"""

PLANT_SPECIES_ARCH_YAML = """
archetype_id: plant_species
kind: entity_pair
display_name: Plant Species (Wild & Cultivated)
roles: [habitat_species]
geometry:
  allowed_geometry_types: [Point, Polygon]
  geometry_required: true
definition_fields:
  - name: moisture_range
    label: Habitat Moisture Range
    field_type: range_float
    si_unit: "1"
    semantics: habitat_moisture_range
    required: true
  - name: temp_range_k
    label: Habitat Temperature Range
    field_type: range_float
    si_unit: K
    semantics: habitat_temperature_range
  - name: min_growing_days
    label: Minimum Growing Days
    field_type: float
    si_unit: day
    semantics: habitat_growing_days_min
  - name: maturation_days
    label: Crop Maturation Days
    field_type: float
    si_unit: day
    semantics: crop_maturation_days
  - name: base_yield_kg_m2
    label: Base Harvest Yield
    field_type: float
    si_unit: kg/m^2
    semantics: crop_base_yield
instance_fields:
  - name: suitability
    label: Habitat Suitability
    field_type: float
    si_unit: "1"
    semantics: habitat_suitability
    derived_by_rule: eco.plant_instance_check
  - name: growth_progress
    label: Crop Growth Progress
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
  - name: harvestable_kg
    label: Harvestable Yield Mass
    field_type: float
    si_unit: kg
    semantics: harvestable_yield_mass
    min_value: 0.0
"""

VILLAGER_ARCH_YAML = """
archetype_id: villager
kind: instance_only
display_name: Villager
roles: [inhabitant]
geometry:
  allowed_geometry_types: [Point]
  geometry_required: false
relationships:
  - name: member_of
    semantics: member_of
  - name: lives_in
  - name: parent_of
  - name: partner_of
  - name: kin_of
  - name: teaches_at
  - name: attends
instance_fields:
  - name: age_years
    label: Age
    field_type: float
    si_unit: yr
    semantics: inhabitant_age
    min_value: 0.0
    required: true
  - name: daily_food_kg
    label: Daily Food Need
    field_type: float
    si_unit: kg/day
    semantics: daily_food_need
    min_value: 0.0
    required: true
  - name: craft_notes
    label: Descriptive Role / Background
    field_type: string
"""

HOUSEHOLD_ARCH_YAML = """
archetype_id: household
kind: instance_only
display_name: Household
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
  - name: lives_in
instance_fields:
  - name: lineage_note
    label: Lineage Description
    field_type: string
"""

MATERIAL_ARCH_YAML = """
archetype_id: building_material
kind: standalone_definition
display_name: Building Material
definition_fields:
  - name: origin_description
    label: Material Origin
    field_type: string
  - name: density_kg_m3
    label: Bulk Density
    field_type: float
"""

BUILDING_ARCH_YAML = """
archetype_id: village_building
kind: instance_only
display_name: Village Building
geometry:
  allowed_geometry_types: [Point, Polygon]
  geometry_required: true
instance_fields:
  - name: building_kind
    label: Building Function
    field_type: string
    required: true
  - name: primary_material_id
    label: Primary Material Definition ID
    field_type: string
    required: true
  - name: height_m
    label: Exterior Wall Eave Height
    field_type: float
    si_unit: m
    min_value: 0.0
    description: Exterior vertical wall eave height above local ground base (excludes pitched roof rise)
  - name: orientation_deg
    label: Explicit Orientation
    field_type: float
    si_unit: deg
    description: Optional visual ridge/facade orientation override in planar degrees CCW from +X
"""

GRANARY_ARCH_YAML = """
archetype_id: granary_store
kind: instance_only
display_name: Granary Storage
roles: [storage]
geometry:
  allowed_geometry_types: [Point, Polygon]
  geometry_required: true
instance_fields:
  - name: capacity_kg
    label: Storage Capacity
    field_type: float
    si_unit: kg
    semantics: storage_capacity_mass
    min_value: 0.0
    required: true
  - name: stock_kg
    label: Stored Food Mass
    field_type: float
    si_unit: kg
    semantics: food_stock_mass
    min_value: 0.0
    required: true
  - name: daily_spoilage
    label: Daily Spoilage Rate
    field_type: float
    si_unit: 1/day
    semantics: storage_spoilage_rate
    min_value: 0.0
    required: true
  - name: primary_material_id
    label: Primary Material Definition ID
    field_type: string
  - name: height_m
    label: Exterior Wall Eave Height
    field_type: float
    si_unit: m
    min_value: 0.0
    description: Exterior vertical wall eave height above local ground base (excludes pitched roof rise)
  - name: orientation_deg
    label: Explicit Orientation
    field_type: float
    si_unit: deg
    description: Optional visual orientation override in planar degrees CCW from +X
"""

EQUIPMENT_ARCH_YAML = """
archetype_id: tool_or_cart
kind: entity_pair
display_name: Tool or Cart
geometry:
  allowed_geometry_types: [Point]
  geometry_required: false
definition_fields:
  - name: power_mode
    label: Power Source
    field_type: enum
    enum_values: [manual, animal_draft, mechanical, internal_combustion, electric]
    semantics: power_source
    required: true
  - name: craft_material
    label: Craft Material
    field_type: string
instance_fields:
  - name: condition_note
    label: Descriptive Condition Note
    field_type: string
"""


def _populate_sandbox_tropical_river_village(bus: CommandBus, wid: str) -> None:
    """Populate the sandbox tropical river village strictly via CommandBus (confined to tests/)."""
    for yml in (
        VILLAGE_WORLD_SINGLETON_YAML,
        RIVER_ARCH_YAML,
        PLANT_SPECIES_ARCH_YAML,
        VILLAGER_ARCH_YAML,
        HOUSEHOLD_ARCH_YAML,
        MATERIAL_ARCH_YAML,
        BUILDING_ARCH_YAML,
        GRANARY_ARCH_YAML,
        EQUIPMENT_ARCH_YAML,
    ):
        bus.execute(RegisterArchetypeCommand(world_id=wid, yaml_content=yml))

    # 360-day tropical river climate with wet & dry monsoon seasons; no engines or electricity
    bus.execute(
        UpsertSingletonInstanceCommand(
            world_id=wid,
            archetype_id="tropical_world_fundamentals",
            properties={
                "day_length_s": 86400.0,
                "days_per_year": 360.0,
                "ref_latitude_deg": 8.0,
                "seasons": [
                    {
                        "season_id": "early_wet",
                        "name": "Early Monsoon",
                        "start_day_of_year": 0.0,
                        "duration_days": 90.0,
                        "temp_offset_factor": 0.3,
                    },
                    {
                        "season_id": "peak_wet",
                        "name": "Peak Monsoon",
                        "start_day_of_year": 90.0,
                        "duration_days": 90.0,
                        "temp_offset_factor": 0.5,
                    },
                    {
                        "season_id": "dry",
                        "name": "Cool Dry",
                        "start_day_of_year": 180.0,
                        "duration_days": 90.0,
                        "temp_offset_factor": -0.5,
                    },
                    {
                        "season_id": "late_dry",
                        "name": "Warm Pre-Monsoon",
                        "start_day_of_year": 270.0,
                        "duration_days": 90.0,
                        "temp_offset_factor": 0.8,
                    },
                ],
                "mean_annual_temp_k": 299.15,
                "seasonal_temp_amp_dk": 2.0,
                "lapse_rate_k_m": 0.006,
                "mean_annual_rain_m": 1.55,
                "seasonal_rain_amp": 0.78,
                "wet_peak_day": 115.0,
                "permitted_power": ["manual", "animal_draft", "mechanical"],
            },
        )
    )

    # Spatial terrain across two adjacent 256m chunks: (0,0) river floodplain + (1,0) upland ridge
    bus.execute(ActivateChunksCommand(world_id=wid, chunks=[(0, 0), (1, 0)]))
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
    xs_0 = np.linspace(8.0, 248.0, 16, dtype=np.float32)
    elev_0 = np.where(xs_0 <= 96.0, 12.0, 12.0 + 0.25 * (xs_0 - 96.0)).astype(np.float32)
    tile_0 = RasterTile(
        values=np.broadcast_to(elev_0, (16, 16)).copy(),
        valid=np.ones((16, 16), dtype=np.bool_),
    )
    xs_1 = np.linspace(264.0, 504.0, 16, dtype=np.float32)
    elev_1 = (52.0 + 0.30 * (xs_1 - 256.0)).astype(np.float32)
    tile_1 = RasterTile(
        values=np.broadcast_to(elev_1, (16, 16)).copy(),
        valid=np.ones((16, 16), dtype=np.bool_),
    )
    bus.execute(
        RasterPatchCommand(
            world_id=wid,
            layer_id="elevation",
            chunks=[
                RasterChunkInput(cx=0, cy=0, wsr1_bytes=encode_wsr1(tile_0)),
                RasterChunkInput(cx=1, cy=0, wsr1_bytes=encode_wsr1(tile_1)),
            ],
        )
    )

    # Tropical river: meandering lowland river crossing both south (y=0) and north (y=256) map edges
    bus.execute(
        CreateInstanceCommand(
            world_id=wid,
            instance_id="river_emerald",
            archetype_id="river_reach",
            name="Emerald Bend River",
            geometry=PlanarGeometry(
                geometry_type=GeometryType.LINESTRING,
                coordinates=[
                    [14.0, 0.0],
                    [11.0, 28.0],
                    [16.5, 62.0],
                    [11.5, 96.0],
                    [17.0, 130.0],
                    [11.0, 168.0],
                    [16.5, 206.0],
                    [12.5, 234.0],
                    [17.0, 256.0],
                ],
            ),
            properties={"channel_width_m": 16.0},
        )
    )

    # Materials (descriptive definitions)
    bus.execute(
        CreateDefinitionCommand(
            world_id=wid,
            definition_id="mat_timber_wood",
            archetype_id="building_material",
            name="Seasoned River Hardwood",
            properties={"origin_description": "Felled and seasoned floodplain timber", "density_kg_m3": 720.0},
        )
    )
    bus.execute(
        CreateDefinitionCommand(
            world_id=wid,
            definition_id="mat_cut_stone",
            archetype_id="building_material",
            name="Quarried Upland Stone",
            properties={"origin_description": "Dressed hillside sandstone blocks", "density_kg_m3": 2350.0},
        )
    )

    # Carts, iron tools, plus an author-placed mysterious electric relic (non-blocking capability warning!)
    bus.execute(
        CreateDefinitionCommand(
            world_id=wid,
            definition_id="iron_farm_tools",
            archetype_id="tool_or_cart",
            name="Forged Iron Hoes & Sickles",
            properties={"power_mode": "manual", "craft_material": "wrought_iron_and_wood"},
        )
    )
    bus.execute(
        CreateDefinitionCommand(
            world_id=wid,
            definition_id="wooden_hand_cart",
            archetype_id="tool_or_cart",
            name="Two-Wheeled Wooden Hand Cart",
            properties={"power_mode": "manual", "craft_material": "mat_timber_wood"},
        )
    )
    bus.execute(
        CreateDefinitionCommand(
            world_id=wid,
            definition_id="ancient_electric_beacon",
            archetype_id="tool_or_cart",
            name="Dormant Electric Survey Beacon (Historical Remnant)",
            properties={"power_mode": "electric", "craft_material": "copper_and_glass"},
        )
    )
    bus.execute(
        CreateInstanceCommand(
            world_id=wid,
            instance_id="cart_village_01",
            definition_id="wooden_hand_cart",
            definition_version=1,
            name="Granary Hand Cart #1",
            geometry=PlanarGeometry.point(64.0, 124.0),
            properties={"condition_note": "Well-greased wooden axle"},
        )
    )

    # Unified plant species (cultivated crops + wild riparian tree sharing habitat_species!)
    bus.execute(
        CreateDefinitionCommand(
            world_id=wid,
            definition_id="paddy_rice",
            archetype_id="plant_species",
            name="Floodplain Paddy Rice",
            properties={
                "moisture_range": {"min": 0.45, "max": 1.0},
                "temp_range_k": {"min": 292.15, "max": 308.15},
                "min_growing_days": 120.0,
                "maturation_days": 60.0,
                "base_yield_kg_m2": 0.55,
            },
        )
    )
    bus.execute(
        CreateDefinitionCommand(
            world_id=wid,
            definition_id="upland_cassava",
            archetype_id="plant_species",
            name="Hillside Rain-Fed Cassava",
            properties={
                "moisture_range": {"min": 0.32, "max": 0.92},
                "temp_range_k": {"min": 291.15, "max": 308.15},
                "min_growing_days": 120.0,
                "maturation_days": 75.0,
                "base_yield_kg_m2": 0.45,
            },
        )
    )
    bus.execute(
        CreateDefinitionCommand(
            world_id=wid,
            definition_id="wild_river_palm",
            archetype_id="plant_species",
            name="Wild Riparian Palm",
            properties={
                "moisture_range": {"min": 0.45, "max": 1.0},
                "temp_range_k": {"min": 292.15, "max": 309.15},
                "min_growing_days": 180.0,
            },
        )
    )
    bus.execute(
        CreateInstanceCommand(
            world_id=wid,
            instance_id="palm_grove_01",
            definition_id="wild_river_palm",
            definition_version=1,
            name="North Riverbank Palm",
            geometry=PlanarGeometry.point(24.0, 210.0),
            properties={},
        )
    )

    def _rect_poly(cx: float, cy: float, w: float, d: float) -> PlanarGeometry:
        hx, hy = w * 0.5, d * 0.5
        return PlanarGeometry(
            geometry_type=GeometryType.POLYGON,
            coordinates=[
                [
                    [cx - hx, cy - hy],
                    [cx + hx, cy - hy],
                    [cx + hx, cy + hy],
                    [cx - hx, cy + hy],
                    [cx - hx, cy - hy],
                ]
            ],
        )

    # Houses (wood & stone), School building, and Communal Granary with Polygon footprints & authored eave heights
    houses = [
        ("house_1", "Riverbend Timber House", "mat_timber_wood", 68.0, 60.0, 8.0, 6.0, 3.4),
        ("house_2", "Banyan Timber House", "mat_timber_wood", 68.0, 90.0, 8.0, 6.0, 3.5),
        ("house_3", "East Terrace Stone House", "mat_cut_stone", 86.0, 90.0, 6.5, 8.5, 3.7),
        ("house_4", "South Ford Stone House", "mat_cut_stone", 86.0, 60.0, 6.5, 8.5, 3.6),
    ]
    for hid, hname, mat_id, hx, hy, hw, hd, hh_m in houses:
        bus.execute(
            CreateInstanceCommand(
                world_id=wid,
                instance_id=hid,
                archetype_id="village_building",
                name=hname,
                geometry=_rect_poly(hx, hy, hw, hd),
                properties={
                    "building_kind": "dwelling_house",
                    "primary_material_id": mat_id,
                    "height_m": hh_m,
                },
            )
        )

    bus.execute(
        CreateInstanceCommand(
            world_id=wid,
            instance_id="school_building_01",
            archetype_id="village_building",
            name="Village Riverstone Schoolhouse",
            geometry=_rect_poly(76.0, 145.0, 12.5, 8.5),
            properties={
                "building_kind": "school",
                "primary_material_id": "mat_cut_stone",
                "height_m": 4.3,
            },
        )
    )
    bus.execute(
        CreateInstanceCommand(
            world_id=wid,
            instance_id="granary_communal",
            archetype_id="granary_store",
            name="Stone Communal Granary",
            geometry=_rect_poly(64.0, 128.0, 9.0, 9.0),
            properties={
                "capacity_kg": 6000.0,
                "stock_kg": 1400.0,
                "daily_spoilage": 0.0004,
                "primary_material_id": "mat_cut_stone",
                "height_m": 4.8,
            },
        )
    )

    # Cultivated fields: 3 riparian paddy fields in chunk (0,0) + 1 upland cassava field in chunk (1,0)
    fields = [
        ("field_paddy_1", "paddy_rice", "North Floodplain Paddy", 26.0, 30.0, 0.25),
        ("field_paddy_2", "paddy_rice", "Central Floodplain Paddy", 26.0, 80.0, 0.50),
        ("field_paddy_3", "paddy_rice", "South Floodplain Paddy", 26.0, 130.0, 0.0),
        ("field_upland_4", "upland_cassava", "East Upland Cassava Plot", 440.0, 80.0, 0.0),
    ]
    for fid, def_id, fname, fx, fy, init_prog in fields:
        bus.execute(
            CreateInstanceCommand(
                world_id=wid,
                instance_id=fid,
                definition_id=def_id,
                definition_version=1,
                name=fname,
                geometry=PlanarGeometry(
                    geometry_type=GeometryType.POLYGON,
                    coordinates=[
                        [
                            [fx, fy],
                            [fx + 20.0, fy],
                            [fx + 20.0, fy + 20.0],
                            [fx, fy + 20.0],
                            [fx, fy],
                        ]
                    ],
                ),
                properties={"growth_progress": init_prog, "health": 1.0, "harvestable_kg": 0.0},
            )
        )

    # 4 Households linked to houses, fields, communal granary, and iron tools
    hh_specs = [
        ("hh_1", "First Ford Household", "house_1", "field_paddy_1"),
        ("hh_2", "Banyan Shade Household", "house_2", "field_paddy_2"),
        ("hh_3", "Terrace Mason Household", "house_3", "field_paddy_3"),
        ("hh_4", "Upland Clearing Household", "house_4", "field_upland_4"),
    ]
    for hhid, hhname, house_id, field_id in hh_specs:
        bus.execute(
            CreateInstanceCommand(
                world_id=wid,
                instance_id=hhid,
                archetype_id="household",
                name=hhname,
                properties={"lineage_note": f"Co-resident household at {house_id}"},
            )
        )
        for rtype, tkind, tid in (
            ("lives_in", "instance", house_id),
            ("cultivates", "instance", field_id),
            ("uses_storage", "instance", "granary_communal"),
            ("uses_tool", "definition", "iron_farm_tools"),
        ):
            bus.execute(
                CreateRelationshipCommand(
                    world_id=wid,
                    rel_type=rtype,
                    source_kind="instance",
                    source_id=hhid,
                    target_kind=tkind,
                    target_id=tid,
                )
            )

    # 16 Villagers: 10 older inhabitants (22..56 yr) + 6 younger inhabitants (6..15.5 yr)
    adults = [
        ("villager_a01", "Amina", 38.0, 0.72, "hh_1", "Paddy tender & village elder"),
        ("villager_a02", "Bako", 41.0, 0.75, "hh_1", "Carpenter & boat repairer"),
        ("villager_a03", "Chandra", 29.0, 0.70, "hh_2", "Paddy planter"),
        ("villager_a04", "Davi", 31.0, 0.74, "hh_2", "Cartwright"),
        ("villager_a05", "Esi", 46.0, 0.68, "hh_2", "Schoolteacher & chronicler"),
        ("villager_a06", "Farai", 35.0, 0.75, "hh_3", "Stonemason & paddy worker"),
        ("villager_a07", "Gita", 33.0, 0.70, "hh_3", "Granary keeper"),
        ("villager_a08", "Hadi", 55.0, 0.66, "hh_3", "Toolsmith"),
        ("villager_a09", "Ines", 27.0, 0.71, "hh_4", "Upland cultivator"),
        ("villager_a10", "Juma", 28.0, 0.74, "hh_4", "Upland cultivator"),
    ]
    youths = [
        ("villager_c01", "Koa", 15.5, 0.64, "hh_1", "Apprentice rower & morning student"),
        ("villager_c02", "Lina", 12.0, 0.52, "hh_1", "Morning lesson student"),
        ("villager_c03", "Milo", 10.0, 0.48, "hh_2", "Morning lesson student"),
        ("villager_c04", "Nia", 8.0, 0.45, "hh_2", "Morning lesson student"),
        ("villager_c05", "Oren", 13.5, 0.56, "hh_3", "Morning lesson student"),
        ("villager_c06", "Pia", 6.5, 0.42, "hh_4", "Youngest villager"),
    ]

    for vid, vname, age_yr, food_kg, hhid, bio in adults + youths:
        bus.execute(
            CreateInstanceCommand(
                world_id=wid,
                instance_id=vid,
                archetype_id="villager",
                name=vname,
                geometry=None,
                properties={"age_years": age_yr, "daily_food_kg": food_kg, "craft_notes": bio},
            )
        )
        bus.execute(
            CreateRelationshipCommand(
                world_id=wid,
                rel_type="member_of",
                source_kind="instance",
                source_id=vid,
                target_kind="instance",
                target_id=hhid,
            )
        )

    # Open kinship & schooling relationships (persistent social graph, zero hardcoded enum constraints)
    kin_edges = [
        ("partner_of", "villager_a01", "villager_a02"),
        ("parent_of", "villager_a01", "villager_c01"),
        ("parent_of", "villager_a02", "villager_c02"),
        ("partner_of", "villager_a03", "villager_a04"),
        ("parent_of", "villager_a03", "villager_c03"),
        ("kin_of", "villager_a05", "villager_a03"),
        ("parent_of", "villager_a06", "villager_c05"),
        ("partner_of", "villager_a09", "villager_a10"),
        ("parent_of", "villager_a09", "villager_c06"),
        ("teaches_at", "villager_a05", "school_building_01"),
    ]
    for rtype, src_id, tgt_id in kin_edges:
        bus.execute(
            CreateRelationshipCommand(
                world_id=wid,
                rel_type=rtype,
                source_kind="instance",
                source_id=src_id,
                target_kind="instance",
                target_id=tgt_id,
            )
        )
    for student_id in ("villager_c01", "villager_c02", "villager_c03", "villager_c04", "villager_c05"):
        bus.execute(
            CreateRelationshipCommand(
                world_id=wid,
                rel_type="attends",
                source_kind="instance",
                source_id=student_id,
                target_kind="instance",
                target_id="school_building_01",
            )
        )

    # Author-scoped Markdown notes for school curriculum & village customs
    bus.execute(
        UpsertNoteCommand(
            world_id=wid,
            note_id="note_school_lessons",
            title="Morning Lessons at Riverstone Schoolhouse",
            body_md=(
                "Esi holds morning reading, river-gauge measurement, and grain-tally lessons during "
                "non-harvest mornings. Older youths like Koa help with harvest hauling when paddies ripen."
            ),
            tags=["culture", "lessons"],
            attachments=[
                NoteAttachment(target_kind="instance", target_id="school_building_01"),
                NoteAttachment(target_kind="instance", target_id="villager_a05"),
            ],
        )
    )

    bus.execute(
        ConfigureClockCommand(
            world_id=wid,
            auto_snapshot_interval_ticks=30,
            auto_snapshot_keep_recent=4,
            auto_snapshot_keep_one_per_season=True,
        )
    )
    bus.execute(CreateSnapshotCommand(world_id=wid, label="Year 0 Baseline"))


def test_m3_sandbox_tropical_river_village_one_year_determinism_and_api(
    tmp_path: Path,
) -> None:
    """Step the complete 16-villager sandbox tropical river village through 1 full 360-day year:
    verify runtime performance, capability warnings, riparian vs upland agricultural dynamics,
    continuous aging without life-stage enums, peaceful sustenance without food shortages,
    tiered seasonal auto-snapshots, and bit-exact determinism across replay and export/import.
    """
    db_1 = Database(tmp_path / "village_run1.sqlite")
    initialize_database(db_1)
    repo_1 = ReadRepository(db_1)
    bus_1 = CommandBus(db_1)
    runner_1 = SimulationRunner(bus=bus_1, repo=repo_1, registry=build_default_rule_registry())

    wid = "w_tropical_river_village"
    bus_1.execute(
        CreateWorldCommand(
            world_id=wid,
            name="Emerald Bend Village",
            chunk_size_m=256.0,
            prng_seed=202603,
        )
    )
    _populate_sandbox_tropical_river_village(bus_1, wid)

    # Verify non-blocking CAPABILITY_POWER_SOURCE_MISMATCH warning on the dormant electric relic
    init_warns = repo_1.list_consistency_warnings(wid)
    cap_warns = [w for w in init_warns if w["code"] == "CAPABILITY_POWER_SOURCE_MISMATCH"]
    assert len(cap_warns) == 1
    assert cap_warns[0]["target_id"] == "ancient_electric_beacon@v1"

    # Export initial world state before stepping so Run 2 (via FastAPI /clock/advance) starts bit-identically
    start_bundle = tmp_path / "village_year0_bundle"
    export_world(db_1, wid, start_bundle)

    # Run 1: Advance 360 daily ticks (1 full orbital year) directly via SimulationRunner
    t0 = time.perf_counter()
    res_year = runner_1.advance_ticks(wid, ticks=360)
    elapsed_s = time.perf_counter() - t0
    assert elapsed_s < 8.0
    assert res_year["end_tick"] == 360
    assert res_year["calendar"]["year"] == 1
    assert res_year["calendar"]["day_of_year"] == 0

    # Run stateless derived ecology check at end of year: zero false warnings on suitable riparian plants!
    runner_1.recalculate(wid)
    eoy_warns = repo_1.list_consistency_warnings(wid)
    assert not [w for w in eoy_warns if w["code"] == "FOOD_SHORTAGE"]
    assert not [
        w
        for w in eoy_warns
        if w["rule_id"] == "eco.plant_instance_check"
        and w["target_id"] in ("field_paddy_1", "field_paddy_2", "field_paddy_3", "palm_grove_01")
    ]

    # Continuous aging: Koa aged smoothly from 15.5 -> 16.5 yr with zero fixed life-stage enum flips
    koa = repo_1.get_instance(wid, "villager_c01")
    assert koa.properties["age_years"].epistemic_state == EpistemicState.SIMULATED
    assert koa.properties["age_years"].value == pytest.approx(16.5, rel=1e-5)
    amina = repo_1.get_instance(wid, "villager_a01")
    assert amina.properties["age_years"].value == pytest.approx(39.0, rel=1e-5)

    # Granary mass balance: 16 villagers consume ~10.22 kg/day (~3,679 kg/year) + spoilage;
    # starting from 1,400 kg, surviving the year with zero shortages proves repeated multi-season harvests!
    granary = repo_1.get_instance(wid, "granary_communal")
    final_stock = float(granary.properties["stock_kg"].value)
    assert 0.0 < final_stock <= 6000.0
    assert final_stock > 1400.0  # Net surplus accumulated from floodplain rice + wet-season cassava!

    # Upland cassava vs riparian paddy differentiation: at day 360 (end of late_dry / start of early_wet),
    # upland cassava experienced dry-season stress (< 1.0 health or fallow cycle) compared to riparian paddies
    upland = repo_1.get_instance(wid, "field_upland_4")
    paddy_1 = repo_1.get_instance(wid, "field_paddy_1")
    assert float(paddy_1.properties["health"].value) >= float(upland.properties["health"].value)

    # Tiered auto-snapshot retention: manual baseline preserved + seasonal anchors + bounded total count
    snaps = repo_1.list_snapshots(wid)
    manual_snaps = [s for s in snaps if not s.is_auto]
    auto_snaps = [s for s in snaps if s.is_auto]
    assert [s.label for s in manual_snaps] == ["Year 0 Baseline"]
    assert len(auto_snaps) <= 9  # <= 4 recent + 5 season keys (y0:4 seasons + y1:early_wet)
    season_keys = {s.season_key for s in auto_snaps if s.season_key is not None}
    assert {"y0:early_wet", "y0:peak_wet", "y0:dry", "y0:late_dry", "y1:early_wet"}.issubset(
        season_keys
    )

    hash_run1 = compute_current_state_hash(repo_1, wid)

    # Run 2: Import Year 0 bundle into FastAPI app DB and step 1 year using /api/worlds/{id}/clock/advance
    # mixing next_season, next_day, and multi-tick batches!
    api_sqlite = tmp_path / "village_api_run2.sqlite"
    db_2 = Database(api_sqlite)
    initialize_database(db_2)
    wid_2 = import_world(start_bundle, db_2)
    db_2.close()

    app = create_app(db_path=api_sqlite)
    client = TestClient(app)

    r_s1 = client.post(f"/api/worlds/{wid_2}/clock/advance", json={"until": "next_season"})
    assert r_s1.status_code == 200
    assert r_s1.json()["clock"]["current_tick"] == 90

    r_d = client.post(f"/api/worlds/{wid_2}/clock/advance", json={"until": "next_day"})
    assert r_d.status_code == 200
    assert r_d.json()["clock"]["current_tick"] == 91

    r_s2 = client.post(f"/api/worlds/{wid_2}/clock/advance", json={"until": "next_season"})
    assert r_s2.status_code == 200
    assert r_s2.json()["clock"]["current_tick"] == 180

    r_rest = client.post(f"/api/worlds/{wid_2}/clock/advance", json={"ticks": 180})
    assert r_rest.status_code == 200
    assert r_rest.json()["clock"]["current_tick"] == 360

    api_snaps = client.get(f"/api/worlds/{wid_2}/snapshots").json()
    assert any(s["is_auto"] is True and s["season_key"] == "y0:dry" for s in api_snaps)

    api_hashes = client.get(f"/api/worlds/{wid_2}/hash").json()
    assert api_hashes["current_state_sha256"] == hash_run1

    # End-of-year canonical export -> import round-trip preserves current_state_hash bit-identically
    eoy_bundle = tmp_path / "village_year1_bundle"
    export_world(db_1, wid, eoy_bundle)
    db_3 = Database(tmp_path / "village_imported.sqlite")
    wid_3 = import_world(eoy_bundle, db_3)
    assert compute_current_state_hash(db_3, wid_3) == hash_run1

    db_1.close()
    db_3.close()


def test_m3_tropical_village_causal_counterfactuals_river_seepage_and_harvest_sustenance(
    tmp_path: Path,
) -> None:
    """Prove via controlled counterfactual branches from 'Year 0 Baseline' that:
    1. River seepage causally sustains dry-trough (Day 295) floodplain soil_moisture (> 0.45 vs < 0.25
       without the river) and drives strictly higher annual food reserves (> 800 kg higher).
    2. Within the intact village at Day 295, floodplain paddies in chunk (0,0) stay healthy (1.0) while
       distant upland cassava in chunk (1,0) experiences dry-season moisture stress (< 1.0 health).
    3. Disabling act.harvest causes the initial 1,400 kg granary stock to run out mid-year (0.0 kg),
       triggering FOOD_SHORTAGE warnings across all 16 villagers.
    """
    db = Database(tmp_path / "village_causal.sqlite")
    initialize_database(db)
    repo = ReadRepository(db)
    bus = CommandBus(db)
    runner = SimulationRunner(bus=bus, repo=repo, registry=build_default_rule_registry())

    wid_base = "w_village_base"
    bus.execute(
        CreateWorldCommand(
            world_id=wid_base,
            name="Emerald Bend Village",
            chunk_size_m=256.0,
            prng_seed=202603,
        )
    )
    _populate_sandbox_tropical_river_village(bus, wid_base)
    baseline_snap = next(
        s for s in repo.list_snapshots(wid_base) if not s.is_auto and s.label == "Year 0 Baseline"
    )

    # Counterfactual A: Remove river_emerald at Year 0
    wid_no_river = str(
        bus.execute(
            BranchWorldFromSnapshotCommand(
                source_world_id=wid_base,
                snapshot_id=baseline_snap.snapshot_id,
                new_world_name="Counterfactual: Riverless Village",
            )
        ).world_id
    )
    bus.execute(DeleteInstanceCommand(world_id=wid_no_river, instance_id="river_emerald"))

    # Counterfactual B: Disable act.harvest at Year 0
    wid_no_harvest = str(
        bus.execute(
            BranchWorldFromSnapshotCommand(
                source_world_id=wid_base,
                snapshot_id=baseline_snap.snapshot_id,
                new_world_name="Counterfactual: Unharvested Village",
            )
        ).world_id
    )
    bus.execute(
        UpdateRuleConfigCommand(
            world_id=wid_no_harvest,
            rule_id="act.harvest",
            rule_version="1.0.0",
            enabled=False,
        )
    )

    # Step intact village and riverless village to Day 295 (exact dry-season rainfall trough: 115 + 180)
    runner.advance_ticks(wid_base, ticks=295)
    runner.advance_ticks(wid_no_river, ticks=295)

    sm_floodplain_with_river = repo.inspect_point(wid_base, 36.0, 40.0)["rasters"]["soil_moisture"]["value"]
    sm_upland_with_river = repo.inspect_point(wid_base, 450.0, 90.0)["rasters"]["soil_moisture"]["value"]
    sm_floodplain_no_river = repo.inspect_point(wid_no_river, 36.0, 40.0)["rasters"]["soil_moisture"]["value"]

    assert sm_floodplain_with_river is not None and sm_floodplain_with_river > 0.45
    assert sm_upland_with_river is not None and sm_upland_with_river < 0.25
    assert sm_floodplain_no_river is not None and sm_floodplain_no_river < 0.25

    paddy_dry_health = float(repo.get_instance(wid_base, "field_paddy_1").properties["health"].value)
    upland_dry_health = float(repo.get_instance(wid_base, "field_upland_4").properties["health"].value)
    assert paddy_dry_health == pytest.approx(1.0)
    assert upland_dry_health < paddy_dry_health

    # Complete full 360-day year on intact vs riverless village: river seepage yields > 800 kg more stored grain
    runner.advance_ticks(wid_base, ticks=65)
    runner.advance_ticks(wid_no_river, ticks=65)
    intact_eoy_stock = float(repo.get_instance(wid_base, "granary_communal").properties["stock_kg"].value)
    no_river_eoy_stock = float(repo.get_instance(wid_no_river, "granary_communal").properties["stock_kg"].value)
    assert intact_eoy_stock > no_river_eoy_stock + 800.0
    assert not [w for w in repo.list_consistency_warnings(wid_base) if w["code"] == "FOOD_SHORTAGE"]

    # Step unharvested counterfactual 160 days: initial 1,400 kg depletes completely -> 16 FOOD_SHORTAGE warnings
    runner.advance_ticks(wid_no_harvest, ticks=160)
    assert repo.get_instance(wid_no_harvest, "granary_communal").properties["stock_kg"].value == pytest.approx(0.0)
    famine_warns = [
        w for w in repo.list_consistency_warnings(wid_no_harvest) if w["code"] == "FOOD_SHORTAGE"
    ]
    assert len(famine_warns) == 16

    db.close()
