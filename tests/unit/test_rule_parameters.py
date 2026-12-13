"""Tests for typed rule parameters (float, int, bool, enum with SI units & ranges)."""

from __future__ import annotations

from pathlib import Path

import pytest

from world_studio.core.commands.bus import CommandBus
from world_studio.core.commands.models import (
    CreateSnapshotCommand,
    CreateWorldCommand,
    RestoreSnapshotCommand,
    UndoCommand,
    UpdateRuleConfigCommand,
)
from world_studio.core.errors import ValidationError
from world_studio.persistence.canonical_hash import compute_canonical_world_hash
from world_studio.persistence.db import Database
from world_studio.persistence.export_import import export_world, import_world
from world_studio.persistence.queries import ReadRepository
from world_studio.persistence.schema import initialize_database
from world_studio.schemas_entities.models import RuleParameterSpec, RuleParameterType
from world_studio.schemas_entities.validator import validate_rule_parameters


def _sample_specs() -> list[RuleParameterSpec]:
    return [
        RuleParameterSpec(
            name="seepage_decay_m",
            label="Seepage Decay Distance",
            param_type=RuleParameterType.FLOAT,
            si_unit="m",
            display_unit="km",
            default=500.0,
            min_value=1.0,
            max_value=5000.0,
        ),
        RuleParameterSpec(
            name="stencil_rings",
            label="Slope Stencil Rings",
            param_type=RuleParameterType.INT,
            default=2,
            min_value=1,
            max_value=8,
        ),
        RuleParameterSpec(
            name="enable_water_seepage",
            label="Enable Water Seepage",
            param_type=RuleParameterType.BOOL,
            default=True,
        ),
        RuleParameterSpec(
            name="falloff_curve",
            label="Falloff Curve",
            param_type=RuleParameterType.ENUM,
            enum_values=["linear", "exponential", "smoothstep"],
            default="exponential",
        ),
    ]


def test_rule_parameter_spec_and_validation_with_si_conversion_and_strict_types() -> None:
    specs = _sample_specs()

    # Converts 0.75 km -> 750.0 m, keeps omitted defaults, preserves strict bool/int/str types
    validated = validate_rule_parameters(
        specs,
        {
            "seepage_decay_m": {"value": 0.75, "unit": "km"},
            "stencil_rings": 4,
            "enable_water_seepage": False,
        },
    )
    assert validated == {
        "seepage_decay_m": 750.0,
        "stencil_rings": 4,
        "enable_water_seepage": False,
        "falloff_curve": "exponential",
    }
    assert isinstance(validated["seepage_decay_m"], float)
    assert type(validated["stencil_rings"]) is int
    assert type(validated["enable_water_seepage"]) is bool
    assert type(validated["falloff_curve"]) is str

    # Reject bool passed to int or float!
    with pytest.raises(ValidationError, match="stencil_rings"):
        validate_rule_parameters(specs, {"stencil_rings": True})
    with pytest.raises(ValidationError, match="seepage_decay_m"):
        validate_rule_parameters(specs, {"seepage_decay_m": False})

    # Reject float passed to int or int passed to bool!
    with pytest.raises(ValidationError, match="stencil_rings"):
        validate_rule_parameters(specs, {"stencil_rings": 2.5})
    with pytest.raises(ValidationError, match="enable_water_seepage"):
        validate_rule_parameters(specs, {"enable_water_seepage": 1})

    # Reject out-of-range after SI conversion (10 km = 10,000 m > max 5,000 m)
    with pytest.raises(ValidationError, match="seepage_decay_m"):
        validate_rule_parameters(specs, {"seepage_decay_m": {"value": 10.0, "unit": "km"}})

    # Reject invalid enum option and unknown parameter name
    with pytest.raises(ValidationError, match="falloff_curve"):
        validate_rule_parameters(specs, {"falloff_curve": "cubic_spline"})
    with pytest.raises(ValidationError, match="Unrecognized"):
        validate_rule_parameters(specs, {"nonexistent_param": 1.0})


def test_typed_rule_parameters_persist_across_undo_snapshot_and_export_roundtrip(
    tmp_path: Path,
) -> None:
    db_a = Database(tmp_path / "db_a.sqlite")
    initialize_database(db_a)
    bus = CommandBus(db_a)
    repo = ReadRepository(db_a)
    specs = _sample_specs()

    world_id = bus.execute(CreateWorldCommand(name="test_world_rules")).world_id

    bus.execute(
        UpdateRuleConfigCommand(
            world_id=world_id,
            rule_id="env.soil_moisture",
            rule_version="1.0.0",
            enabled=True,
            parameters={
                "seepage_decay_m": {"value": 1.2, "unit": "km"},
                "stencil_rings": 3,
                "enable_water_seepage": True,
                "falloff_curve": "smoothstep",
            },
            parameter_specs=specs,
        )
    )
    rc = repo.list_rule_configs(world_id)[0]
    assert rc.parameters == {
        "seepage_decay_m": 1200.0,
        "stencil_rings": 3,
        "enable_water_seepage": True,
        "falloff_curve": "smoothstep",
    }
    assert type(rc.parameters["enable_water_seepage"]) is bool
    assert type(rc.parameters["stencil_rings"]) is int

    # Snapshot S1 -> mutate -> undo & restore preserve exact bool/int/float/enum types
    bus.execute(CreateSnapshotCommand(world_id=world_id, snapshot_id="s1", label="S1"))
    bus.execute(
        UpdateRuleConfigCommand(
            world_id=world_id,
            rule_id="env.soil_moisture",
            rule_version="1.0.0",
            enabled=True,
            parameters={"enable_water_seepage": False, "falloff_curve": "linear"},
            parameter_specs=specs,
        )
    )
    assert repo.list_rule_configs(world_id)[0].parameters["enable_water_seepage"] is False

    bus.execute(UndoCommand(world_id=world_id))
    assert repo.list_rule_configs(world_id)[0].parameters["enable_water_seepage"] is True
    assert repo.list_rule_configs(world_id)[0].parameters["falloff_curve"] == "smoothstep"

    bus.execute(RestoreSnapshotCommand(world_id=world_id, snapshot_id="s1"))

    # Export -> Import into fresh SQLite DB preserves exact types and canonical hash!
    exp_dir = tmp_path / "export_rules"
    h_a = compute_canonical_world_hash(db_a, world_id)
    export_world(db_a, world_id, exp_dir)

    db_b = Database(tmp_path / "db_b.sqlite")
    import_world(exp_dir, db_b)
    h_b = compute_canonical_world_hash(db_b, world_id)
    assert h_b == h_a

    rc_b = ReadRepository(db_b).list_rule_configs(world_id)[0]
    assert type(rc_b.parameters["enable_water_seepage"]) is bool
    assert type(rc_b.parameters["stencil_rings"]) is int
    assert rc_b.parameters["falloff_curve"] == "smoothstep"
