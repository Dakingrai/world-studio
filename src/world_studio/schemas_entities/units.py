"""Canonical SI unit registry, display conversions, and range validation."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

from world_studio.core.errors import UnitConversionError, ValidationError


@dataclass(frozen=True)
class UnitDef:
    symbol: str
    canonical_si: str
    to_si_fn: Callable[[float], float]
    from_si_fn: Callable[[float], float]


def _linear(scale: float) -> tuple[Callable[[float], float], Callable[[float], float]]:
    return (lambda x: x * scale, lambda x: x / scale)


_UNITS: dict[str, UnitDef] = {}


def _reg(
    symbol: str,
    canonical_si: str,
    to_si_fn: Callable[[float], float],
    from_si_fn: Callable[[float], float],
) -> None:
    _UNITS[symbol] = UnitDef(
        symbol=symbol,
        canonical_si=canonical_si,
        to_si_fn=to_si_fn,
        from_si_fn=from_si_fn,
    )


# Dimensionless / ratio
_reg("1", "1", *_linear(1.0))
_reg("%", "1", *_linear(0.01))

# Length (canonical: m)
_reg("m", "m", *_linear(1.0))
_reg("mm", "m", *_linear(0.001))
_reg("cm", "m", *_linear(0.01))
_reg("km", "m", *_linear(1000.0))
_reg("ft", "m", *_linear(0.3048))

# Area (canonical: m^2)
_reg("m^2", "m^2", *_linear(1.0))
_reg("ha", "m^2", *_linear(10_000.0))
_reg("km^2", "m^2", *_linear(1_000_000.0))

# Area density (canonical: 1/m^2)
_reg("1/m^2", "1/m^2", *_linear(1.0))
_reg("1/ha", "1/m^2", *_linear(1e-4))
_reg("1/km^2", "1/m^2", *_linear(1e-6))

# Absolute temperature (canonical: K)
_reg("K", "K", *_linear(1.0))
_reg("C", "K", lambda c: c + 273.15, lambda k: k - 273.15)
_reg("degC", "K", lambda c: c + 273.15, lambda k: k - 273.15)
_reg("F", "K", lambda f: (f - 32.0) * (5.0 / 9.0) + 273.15, lambda k: (k - 273.15) * 1.8 + 32.0)
_reg("degF", "K", lambda f: (f - 32.0) * (5.0 / 9.0) + 273.15, lambda k: (k - 273.15) * 1.8 + 32.0)

# Temperature difference / amplitude (canonical: dK)
_reg("dK", "dK", *_linear(1.0))
_reg("dC", "dK", *_linear(1.0))
_reg("dF", "dK", *_linear(5.0 / 9.0))

# Lapse rate (canonical: K/m)
_reg("K/m", "K/m", *_linear(1.0))
_reg("K/km", "K/m", *_linear(0.001))
_reg("C/km", "K/m", *_linear(0.001))

# Time duration in SI seconds (canonical: s)
_reg("s", "s", *_linear(1.0))
_reg("min", "s", *_linear(60.0))
_reg("h", "s", *_linear(3600.0))
_reg("hr", "s", *_linear(3600.0))

# Calendar day & orbital year counts (world-local, not fixed to Earth 86,400s / 365.25d!)
_reg("day", "day", *_linear(1.0))
_reg("yr", "yr", *_linear(1.0))

# Per-day and per-year fractional rates (spoilage, wear/durability)
_reg("1/day", "1/day", *_linear(1.0))
_reg("%/day", "1/day", *_linear(0.01))
_reg("1/yr", "1/yr", *_linear(1.0))
_reg("%/yr", "1/yr", *_linear(0.01))

# Angle (canonical: deg)
_reg("deg", "deg", *_linear(1.0))
_reg("rad", "deg", *_linear(180.0 / math.pi))

# Slope (canonical: m/m)
_reg("m/m", "m/m", *_linear(1.0))
_reg("pct_slope", "m/m", *_linear(0.01))

# Mass (canonical: kg)
_reg("kg", "kg", *_linear(1.0))
_reg("g", "kg", *_linear(0.001))
_reg("t", "kg", *_linear(1000.0))

# Area mass yield (canonical: kg/m^2)
_reg("kg/m^2", "kg/m^2", *_linear(1.0))
_reg("kg/ha", "kg/m^2", *_linear(1e-4))
_reg("t/ha", "kg/m^2", *_linear(0.1))

# Daily mass consumption / production rate (canonical: kg/day)
_reg("kg/day", "kg/day", *_linear(1.0))
_reg("g/day", "kg/day", *_linear(0.001))


def is_known_unit(unit: str) -> bool:
    return unit in _UNITS


def is_canonical_si_unit(unit: str) -> bool:
    u = _UNITS.get(unit)
    return u is not None and u.canonical_si == unit


def canonical_si_unit_for(unit: str) -> str:
    u = _UNITS.get(unit)
    if u is None:
        raise UnitConversionError(f"Unrecognized unit '{unit}'")
    return u.canonical_si


def is_compatible_unit(from_unit: str, expected_si_unit: str) -> bool:
    u_from = _UNITS.get(from_unit)
    u_to = _UNITS.get(expected_si_unit)
    if u_from is None or u_to is None:
        return False
    return u_from.canonical_si == u_to.canonical_si and u_to.canonical_si == expected_si_unit


def to_si(value: float, from_unit: str, expected_si_unit: str) -> float:
    """Convert value from from_unit into expected_si_unit."""
    if not math.isfinite(value):
        raise ValidationError(f"Non-finite numeric value: {value}")
    u_from = _UNITS.get(from_unit)
    if u_from is None:
        raise UnitConversionError(f"Unrecognized source unit '{from_unit}'")
    u_target = _UNITS.get(expected_si_unit)
    if u_target is None or u_target.canonical_si != expected_si_unit:
        raise UnitConversionError(f"Target '{expected_si_unit}' is not a canonical SI unit")
    if u_from.canonical_si != expected_si_unit:
        raise UnitConversionError(
            f"Incompatible units: cannot convert '{from_unit}' (dimension '{u_from.canonical_si}') "
            f"to '{expected_si_unit}'"
        )
    res = u_from.to_si_fn(float(value))
    return 0.0 if res == 0.0 else res


def from_si(si_value: float, si_unit: str, to_display_unit: str) -> float:
    """Convert a canonical SI value into to_display_unit."""
    if not math.isfinite(si_value):
        raise ValidationError(f"Non-finite SI value: {si_value}")
    u_si = _UNITS.get(si_unit)
    if u_si is None or u_si.canonical_si != si_unit:
        raise UnitConversionError(f"'{si_unit}' is not a canonical SI unit")
    u_disp = _UNITS.get(to_display_unit)
    if u_disp is None:
        raise UnitConversionError(f"Unrecognized display unit '{to_display_unit}'")
    if u_disp.canonical_si != si_unit:
        raise UnitConversionError(
            f"Incompatible units: cannot convert '{si_unit}' to '{to_display_unit}'"
        )
    res = u_disp.from_si_fn(float(si_value))
    return 0.0 if res == 0.0 else res


def validate_si_range(
    si_value: float,
    *,
    min_value: float | None,
    max_value: float | None,
    field_name: str,
) -> None:
    if not math.isfinite(si_value):
        raise ValidationError(f"Field '{field_name}' must be finite, got {si_value}")
    if min_value is not None and si_value < min_value:
        raise ValidationError(f"Field '{field_name}' value {si_value} is below minimum {min_value}")
    if max_value is not None and si_value > max_value:
        raise ValidationError(f"Field '{field_name}' value {si_value} exceeds maximum {max_value}")
