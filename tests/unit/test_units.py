"""Unit tests for SI unit conversions and range validation."""

from __future__ import annotations

import math

import pytest

from world_studio.core.errors import UnitConversionError, ValidationError
from world_studio.schemas_entities.units import (
    from_si,
    is_compatible_unit,
    to_si,
    validate_si_range,
)


def test_length_conversions() -> None:
    assert math.isclose(to_si(1.5, "km", "m"), 1500.0)
    assert math.isclose(to_si(250.0, "mm", "m"), 0.25)
    assert math.isclose(from_si(0.8, "m", "mm"), 800.0)


def test_temperature_affine_and_delta_conversions() -> None:
    # Absolute temperature
    assert math.isclose(to_si(20.0, "C", "K"), 293.15)
    assert math.isclose(to_si(32.0, "F", "K"), 273.15)
    assert math.isclose(from_si(293.15, "K", "C"), 20.0)
    assert math.isclose(from_si(373.15, "K", "F"), 212.0)

    # Temperature delta (for seasonal amplitude / offsets)
    assert math.isclose(to_si(10.0, "dC", "dK"), 10.0)
    assert math.isclose(to_si(18.0, "dF", "dK"), 10.0)


def test_density_time_angle_and_fraction_conversions() -> None:
    assert math.isclose(to_si(100.0, "1/ha", "1/m^2"), 0.01)
    assert math.isclose(from_si(0.05, "1/m^2", "1/ha"), 500.0)
    assert math.isclose(to_si(24.0, "h", "s"), 86400.0)
    assert math.isclose(to_si(math.pi, "rad", "deg"), 180.0, rel_tol=1e-9)
    assert math.isclose(to_si(45.0, "%", "1"), 0.45)


def test_incompatible_units_raise_error() -> None:
    assert is_compatible_unit("mm", "m")
    assert not is_compatible_unit("C", "m")
    with pytest.raises(UnitConversionError):
        to_si(10.0, "C", "m")
    with pytest.raises(UnitConversionError):
        to_si(10.0, "unknown_unit_xyz", "m")


def test_validate_si_range() -> None:
    validate_si_range(290.0, min_value=200.0, max_value=350.0, field_name="temp_k")
    with pytest.raises(ValidationError):
        validate_si_range(-5.0, min_value=0.0, max_value=1.0, field_name="moisture")
    with pytest.raises(ValidationError):
        validate_si_range(1.5, min_value=0.0, max_value=1.0, field_name="moisture")
