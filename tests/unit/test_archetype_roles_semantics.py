"""Tests for closed ArchetypeRole and FieldSemantic vocabularies and RegisterArchetype validation."""

from __future__ import annotations

from pathlib import Path

import pytest

from world_studio.core.commands.bus import CommandBus
from world_studio.core.commands.models import (
    CreateWorldCommand,
    RegisterArchetypeCommand,
    UpsertSingletonInstanceCommand,
)
from world_studio.core.errors import ConflictError, ValidationError
from world_studio.core.types import EpistemicState
from world_studio.persistence.db import Database
from world_studio.persistence.queries import ReadRepository
from world_studio.persistence.schema import initialize_database


def _make_world(tmp_path: Path) -> tuple[CommandBus, ReadRepository, str]:
    db = Database(tmp_path / "roles_semantics.sqlite3")
    initialize_database(db)
    bus = CommandBus(db)
    repo = ReadRepository(db)
    res = bus.execute(CreateWorldCommand(name="test_world_semantics"))
    return bus, repo, str(res.data["world_id"])


def test_rejects_unknown_archetype_role_and_unknown_field_semantic(tmp_path: Path) -> None:
    bus, _, world_id = _make_world(tmp_path)

    unknown_role_yaml = """
archetype_id: bad_role_arch
kind: instance_only
display_name: Bad Role
roles: [magical_leyline]
geometry:
  allowed_geometry_types: [LineString]
  geometry_required: true
"""
    with pytest.raises(ValidationError, match="roles"):
        bus.execute(RegisterArchetypeCommand(world_id=world_id, yaml_content=unknown_role_yaml))

    unknown_semantic_yaml = """
archetype_id: bad_sem_arch
kind: singleton
display_name: Bad Semantic
instance_fields:
  - name: weird_field
    label: Weird
    field_type: float
    si_unit: m
    semantics: nonexistent_semantic_key
"""
    with pytest.raises(ValidationError, match="semantics"):
        bus.execute(RegisterArchetypeCommand(world_id=world_id, yaml_content=unknown_semantic_yaml))


def test_rejects_wrong_unit_or_type_or_placement_for_field_semantic(tmp_path: Path) -> None:
    bus, _, world_id = _make_world(tmp_path)

    # 1. Wrong SI unit: lapse_rate declared with 'K' instead of 'K/m'
    wrong_unit_yaml = """
archetype_id: bad_lapse_unit
kind: singleton
display_name: Bad Lapse Unit
instance_fields:
  - name: lapse
    label: Lapse
    field_type: float
    si_unit: K
    semantics: lapse_rate
"""
    with pytest.raises(ValidationError, match="K/m"):
        bus.execute(RegisterArchetypeCommand(world_id=world_id, yaml_content=wrong_unit_yaml))

    # 2. Wrong SI unit: seasonal_temp_amplitude declared with 'K' instead of 'dK'
    wrong_amp_unit_yaml = """
archetype_id: bad_amp_unit
kind: singleton
display_name: Bad Amp Unit
instance_fields:
  - name: amp
    label: Amplitude
    field_type: float
    si_unit: K
    semantics: seasonal_temp_amplitude
"""
    with pytest.raises(ValidationError, match="dK"):
        bus.execute(RegisterArchetypeCommand(world_id=world_id, yaml_content=wrong_amp_unit_yaml))

    # 3. Wrong field_type: habitat_moisture_range declared as float instead of range_float
    wrong_type_yaml = """
archetype_id: bad_moisture_type
kind: entity_pair
display_name: Bad Moisture Type
roles: [habitat_species]
geometry:
  allowed_geometry_types: [Point]
definition_fields:
  - name: moisture
    label: Moisture
    field_type: float
    si_unit: "1"
    semantics: habitat_moisture_range
"""
    with pytest.raises(ValidationError, match="range_float"):
        bus.execute(RegisterArchetypeCommand(world_id=world_id, yaml_content=wrong_type_yaml))

    # 4. Wrong placement: habitat_moisture_range placed on instance_fields instead of definition_fields
    wrong_placement_yaml = """
archetype_id: bad_placement
kind: entity_pair
display_name: Bad Placement
roles: [habitat_species]
geometry:
  allowed_geometry_types: [Point]
definition_fields:
  - name: grow_min
    label: Grow Min
    field_type: float
    si_unit: day
    semantics: habitat_growing_days_min
instance_fields:
  - name: moisture
    label: Moisture
    field_type: range_float
    si_unit: "1"
    semantics: habitat_moisture_range
"""
    with pytest.raises(ValidationError, match="definition_fields"):
        bus.execute(RegisterArchetypeCommand(world_id=world_id, yaml_content=wrong_placement_yaml))

    # 5. surface_water role without spatial geometry allowed
    no_geom_water_yaml = """
archetype_id: non_spatial_water
kind: instance_only
display_name: Non Spatial Water
roles: [surface_water]
instance_fields:
  - name: width
    label: Width
    field_type: float
    si_unit: m
"""
    with pytest.raises(ValidationError, match="geometry"):
        bus.execute(RegisterArchetypeCommand(world_id=world_id, yaml_content=no_geom_water_yaml))


def test_singleton_semantic_single_authority_and_arbitrary_field_names(tmp_path: Path) -> None:
    bus, repo, world_id = _make_world(tmp_path)

    # Arbitrary field names ('spin_sec', 'orbit_days', 'obliquity', 'lat_ref', 'cycle_table')
    # work seamlessly for calendar readout and season derivation via FieldSemantic!
    custom_sky_yaml = """
archetype_id: orbital_sky
kind: singleton
display_name: Orbital Sky
instance_fields:
  - name: spin_sec
    label: Spin Duration
    field_type: float
    si_unit: s
    semantics: day_length
  - name: orbit_days
    label: Orbit Days
    field_type: float
    si_unit: day
    semantics: days_per_year
  - name: obliquity
    label: Obliquity
    field_type: float
    si_unit: deg
    semantics: axial_tilt
  - name: lat_ref
    label: Reference Latitude
    field_type: float
    si_unit: deg
    semantics: reference_latitude
  - name: cycle_table
    label: Cycle Table
    field_type: season_list
    semantics: seasons
    derived_by_rule: astro.seasonal_cycle
"""
    bus.execute(RegisterArchetypeCommand(world_id=world_id, yaml_content=custom_sky_yaml))

    # Registering a DIFFERENT singleton archetype claiming 'days_per_year' is rejected (single-authority)
    conflicting_singleton_yaml = """
archetype_id: duplicate_calendar
kind: singleton
display_name: Duplicate Calendar
instance_fields:
  - name: year_len
    label: Year Len
    field_type: float
    si_unit: day
    semantics: days_per_year
"""
    with pytest.raises((ConflictError, ValidationError), match="days_per_year"):
        bus.execute(
            RegisterArchetypeCommand(world_id=world_id, yaml_content=conflicting_singleton_yaml)
        )

    # Authoring orbital_sky derives cycle_table and drives WorldClock CalendarReadout!
    bus.execute(
        UpsertSingletonInstanceCommand(
            world_id=world_id,
            archetype_id="orbital_sky",
            properties={
                "spin_sec": 72000.0,
                "orbit_days": 300.0,
                "obliquity": 20.0,
                "lat_ref": 35.0,
            },
        )
    )
    sing = repo.find_singleton_instance(world_id, "orbital_sky")
    assert sing is not None
    assert sing.properties["cycle_table"].epistemic_state == EpistemicState.DERIVED
    cal = repo.get_calendar_readout(world_id)
    assert cal.epistemic_state == EpistemicState.DERIVED
    assert cal.active_season_id == "spring"


def test_springfield_cottage_and_riverside_inn_ignored_while_taal_water_role_affects_moisture(
    tmp_path: Path,
) -> None:
    """Reproduce and guard the exact review scenario:
    - Building archetypes 'springfield_cottage' and 'riverside_inn' (no surface_water role)
      MUST NOT affect soil_moisture or dirty env.soil_moisture.
    - Arbitrary-named water archetype 'taal' declaring roles: [surface_water] MUST affect
      soil_moisture, and explain() must state why 'taal' was counted as water.
    """
    import numpy as np

    from world_studio.core.commands.models import (
        ActivateChunksCommand,
        CreateInstanceCommand,
        CreateRasterLayerCommand,
        RasterChunkInput,
        RasterPatchCommand,
    )
    from world_studio.core.types import GeometryType, PlanarGeometry
    from world_studio.simulation.plugin import ExplainTarget
    from world_studio.simulation.rules import build_default_rule_registry
    from world_studio.simulation.runner import SimulationRunner
    from world_studio.spatial.raster import RasterTile, encode_wsr1

    bus, repo, world_id = _make_world(tmp_path)
    runner = SimulationRunner(bus=bus, repo=repo, registry=build_default_rule_registry())

    # Before any archetypes/layers exist, rules report explicit unbound input_bindings!
    init_states = {s.rule_id: s for s in runner.inspect_rule_states(world_id)}
    assert init_states["env.soil_moisture"].has_unbound_inputs is True
    unbound_keys = {
        b.key for b in init_states["env.soil_moisture"].input_bindings if b.status == "unbound"
    }
    assert unbound_keys == {"mean_annual_rainfall", "elevation", "surface_water"}

    # Register minimal climate singleton (rainfall authored, lapse_rate left unknown)
    climate_yaml = """
archetype_id: region_atmo
kind: singleton
display_name: Region Atmo
instance_fields:
  - name: annual_rain
    label: Annual Rain
    field_type: float
    si_unit: m
    semantics: mean_annual_rainfall
  - name: lapse
    label: Lapse
    field_type: float
    si_unit: K/m
    semantics: lapse_rate
"""
    cottage_yaml = """
archetype_id: springfield_cottage
kind: instance_only
display_name: Springfield Cottage
geometry:
  allowed_geometry_types: [Point]
  geometry_required: true
instance_fields:
  - name: roof_pitch_deg
    label: Roof Pitch
    field_type: float
    si_unit: deg
"""
    inn_yaml = """
archetype_id: riverside_inn
kind: instance_only
display_name: Riverside Inn
geometry:
  allowed_geometry_types: [Polygon, Point]
  geometry_required: true
instance_fields:
  - name: hearth_count
    label: Hearth Count
    field_type: int
"""
    taal_yaml = """
archetype_id: taal
kind: instance_only
display_name: Caldera Basin
roles: [surface_water]
geometry:
  allowed_geometry_types: [Polygon, Point]
  geometry_required: true
instance_fields:
  - name: mean_depth_m
    label: Mean Depth
    field_type: float
    si_unit: m
"""
    for yml in (climate_yaml, cottage_yaml, inn_yaml, taal_yaml):
        bus.execute(RegisterArchetypeCommand(world_id=world_id, yaml_content=yml))

    bus.execute(
        UpsertSingletonInstanceCommand(
            world_id=world_id,
            archetype_id="region_atmo",
            properties={"annual_rain": 0.60},
        )
    )
    bus.execute(ActivateChunksCommand(world_id=world_id, chunks=[(0, 0)]))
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
    flat_elev = RasterTile(
        values=np.full((32, 32), 100.0, dtype=np.float32),
        valid=np.ones((32, 32), dtype=np.bool_),
    )
    bus.execute(
        RasterPatchCommand(
            world_id=world_id,
            layer_id="elevation",
            plane="authored",
            chunks=[RasterChunkInput(cx=0, cy=0, wsr1_bytes=encode_wsr1(flat_elev))],
        )
    )

    # Baseline moisture with zero water instances (flat 100m, rainfall 0.60m -> 0.60 * (0.60/1.20) = 0.30)
    runner.recalculate(world_id, only_dirty=True)
    sm_base = repo.get_derived_cache_tile(world_id, "soil_moisture", 0, 0)
    assert sm_base is not None
    assert float(sm_base.values[4, 4]) == pytest.approx(0.30, abs=1e-5)

    # Growing season has NO silent Earth lapse_rate fallback -> strictly UNKNOWN (all valid=False)!
    gs_tile = repo.get_derived_cache_tile(world_id, "growing_season_days", 0, 0)
    assert gs_tile is not None
    assert not np.any(gs_tile.valid)

    # Place 'springfield_cottage' and 'riverside_inn' right on cell (4, 4) -> (36.0, 36.0) m!
    bus.execute(
        CreateInstanceCommand(
            world_id=world_id,
            archetype_id="springfield_cottage",
            name="Old Spring Cottage",
            geometry=PlanarGeometry(geometry_type=GeometryType.POINT, coordinates=[36.0, 36.0]),
        )
    )
    bus.execute(
        CreateInstanceCommand(
            world_id=world_id,
            archetype_id="riverside_inn",
            name="The River Inn",
            geometry=PlanarGeometry(geometry_type=GeometryType.POINT, coordinates=[36.0, 36.0]),
        )
    )

    # Neither building dirties env.soil_moisture, AND even a forced full recalculate leaves moisture at 0.30!
    post_building_states = {s.rule_id: s for s in runner.inspect_rule_states(world_id)}
    assert post_building_states["env.soil_moisture"].dirty_chunks == []
    runner.recalculate(world_id, only_dirty=False)
    sm_after_buildings = repo.get_derived_cache_tile(world_id, "soil_moisture", 0, 0)
    assert sm_after_buildings is not None
    assert float(sm_after_buildings.values[4, 4]) == pytest.approx(0.30, abs=1e-5)

    # Now place 'taal' (declaring roles: [surface_water]) at (36.0, 36.0) m -> dirties & raises moisture!
    bus.execute(
        CreateInstanceCommand(
            world_id=world_id,
            archetype_id="taal",
            name="Lake Taal",
            properties={"mean_depth_m": 45.0},
            geometry=PlanarGeometry(geometry_type=GeometryType.POINT, coordinates=[36.0, 36.0]),
        )
    )
    post_taal_states = {s.rule_id: s for s in runner.inspect_rule_states(world_id)}
    assert post_taal_states["env.soil_moisture"].dirty_chunks == [(0, 0)]
    runner.recalculate(world_id, only_dirty=True)

    sm_after_taal = repo.get_derived_cache_tile(world_id, "soil_moisture", 0, 0)
    assert sm_after_taal is not None
    assert float(sm_after_taal.values[4, 4]) == pytest.approx(0.75, abs=1e-4)

    # Explain explicitly states WHY Lake Taal was counted as surface water!
    trace = runner.explain(
        world_id,
        ExplainTarget(target_kind="raster_point", layer_id="soil_moisture", x_m=36.0, y_m=36.0),
    )
    water_in = next(i for i in trace.inputs if i.name == "nearest_surface_water_distance_m")
    assert "Lake Taal" in water_in.note
    assert "taal@v1" in water_in.note
    assert "declares role 'surface_water'" in water_in.note


def test_rule_registry_rejects_invalid_role_semantic_or_output_unit() -> None:
    from collections.abc import Sequence

    from world_studio.simulation.plugin import (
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

    class _BadPlugin(RulePlugin):
        def __init__(self, meta: RuleMetadata) -> None:
            self._m = meta

        @property
        def metadata(self) -> RuleMetadata:
            return self._m

        def evaluate(
            self, ctx: RuleReadContext, target_chunks: Sequence[tuple[int, int]] | None = None
        ) -> RuleEvaluationResult:
            return RuleEvaluationResult()

        def explain(self, ctx: RuleReadContext, target: ExplainTarget) -> ExplainTrace:
            return ExplainTrace(
                target=target,
                producing_rule_id=self._m.rule_id,
                producing_rule_version=self._m.version,
                producing_rule_name=self._m.display_name,
                halo_meters=0.0,
                epistemic_state=EpistemicState.UNKNOWN,
                summary="",
                inputs=[],
                parameters=[],
                intermediate_terms=[],
                pin_comparison=ExplainPinComparison(
                    is_pinned=False,
                    effective_state=EpistemicState.UNKNOWN,
                    simulated_state=EpistemicState.UNKNOWN,
                ),
            )

    reg = RuleRegistry()
    # Unknown role
    with pytest.raises(ValidationError, match="unknown instance_role"):
        reg.register(
            _BadPlugin(
                RuleMetadata(
                    rule_id="bad.role",
                    version="1.0.0",
                    display_name="Bad",
                    description="Bad",
                    update_mode=UpdateMode.STATELESS_DERIVED,
                    halo_meters=0.0,
                    inputs=[InputRef(kind="instance_role", key="leyline")],
                    outputs=[],
                )
            )
        )

    # Wrong output unit for instance_property_semantic habitat_suitability (expects '1', got 'm')
    with pytest.raises(ValidationError, match="expects.*si_unit='1'"):
        reg.register(
            _BadPlugin(
                RuleMetadata(
                    rule_id="bad.unit",
                    version="1.0.0",
                    display_name="Bad",
                    description="Bad",
                    update_mode=UpdateMode.STATELESS_DERIVED,
                    halo_meters=0.0,
                    inputs=[],
                    outputs=[
                        OutputRef(
                            kind="instance_property_semantic",
                            key="habitat_suitability",
                            si_unit="m",
                        )
                    ],
                )
            )
        )
