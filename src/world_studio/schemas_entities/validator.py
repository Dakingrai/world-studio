"""Property, SI unit, range, geometry, and single-authority derivation validation."""

from __future__ import annotations

import math
from typing import Any

from pydantic import ValidationError as PydanticValidationError

from world_studio.core.clock import derive_seasons_from_astronomy, validate_season_list
from world_studio.core.errors import ValidationError
from world_studio.core.types import EpistemicState, PlanarGeometry, ProvenanceValue
from world_studio.schemas_entities.models import (
    FieldSpec,
    FieldType,
    RuleParameterSpec,
    RuleParameterType,
    SpatialGeometrySpec,
)
from world_studio.schemas_entities.semantics import FIELD_SEMANTIC_CONTRACTS, FieldSemantic
from world_studio.schemas_entities.units import to_si, validate_si_range


def coerce_single_field_value(
    field: FieldSpec,
    raw_input: ProvenanceValue | Any,
    *,
    input_unit: str | None = None,
    allow_authored_on_derived: bool = False,
) -> ProvenanceValue:
    """Coerce and validate a single property input against FieldSpec into a canonical SI ProvenanceValue."""
    if isinstance(raw_input, ProvenanceValue):
        pv = raw_input
    elif isinstance(raw_input, dict) and "epistemic_state" in raw_input:
        try:
            pv = ProvenanceValue.model_validate(raw_input)
        except PydanticValidationError as exc:
            raise ValidationError(f"Invalid ProvenanceValue for '{field.name}': {exc}") from exc
    elif (
        isinstance(raw_input, dict)
        and set(raw_input.keys()) <= {"value", "unit"}
        and "value" in raw_input
    ):
        val = raw_input["value"]
        unit = raw_input.get("unit")
        if val is None:
            pv = ProvenanceValue.unknown(si_unit=field.si_unit)
        else:
            converted = _convert_unit_if_needed(field, val, unit)
            pv = ProvenanceValue.authored(converted, si_unit=field.si_unit)
    elif raw_input is None:
        pv = ProvenanceValue.unknown(si_unit=field.si_unit)
    else:
        converted = _convert_unit_if_needed(field, raw_input, input_unit)
        pv = ProvenanceValue.authored(converted, si_unit=field.si_unit)

    # Enforce single-authority rule on derived fields
    if (
        field.derived_by_rule is not None
        and not allow_authored_on_derived
        and pv.epistemic_state == EpistemicState.AUTHORED
    ):
        raise ValidationError(
            f"Field '{field.name}' is derived by '{field.derived_by_rule}' and cannot be dual-authored; "
            f"use PinInstanceProperty to override a derived field."
        )

    # Canonicalize si_unit on the ProvenanceValue
    if pv.si_unit is not None and field.si_unit is not None and pv.si_unit != field.si_unit:
        # Convert numeric value if a display unit was placed in si_unit
        if (
            pv.value is not None
            and isinstance(pv.value, (int, float))
            and not isinstance(pv.value, bool)
        ):
            new_val = to_si(float(pv.value), pv.si_unit, field.si_unit)
            sim_val = (
                to_si(float(pv.simulated_value), pv.si_unit, field.si_unit)
                if isinstance(pv.simulated_value, (int, float))
                and not isinstance(pv.simulated_value, bool)
                else pv.simulated_value
            )
            pv = ProvenanceValue(
                value=new_val,
                si_unit=field.si_unit,
                epistemic_state=pv.epistemic_state,
                simulated_value=sim_val,
                producing_rule_id=pv.producing_rule_id,
                producing_rule_version=pv.producing_rule_version,
                constraint_note=pv.constraint_note,
            )
        else:
            raise ValidationError(
                f"Field '{field.name}' expects SI unit '{field.si_unit}', got '{pv.si_unit}'"
            )
    elif pv.si_unit is None and field.si_unit is not None:
        pv = ProvenanceValue(
            value=pv.value,
            si_unit=field.si_unit,
            epistemic_state=pv.epistemic_state,
            simulated_value=pv.simulated_value,
            producing_rule_id=pv.producing_rule_id,
            producing_rule_version=pv.producing_rule_version,
            constraint_note=pv.constraint_note,
        )

    if pv.epistemic_state != EpistemicState.UNKNOWN:
        _validate_typed_value(field, pv.value)
        if pv.simulated_value is not None:
            _validate_typed_value(field, pv.simulated_value)

    return pv


def _convert_unit_if_needed(field: FieldSpec, val: Any, unit: str | None) -> Any:
    if unit is None:
        return val
    if field.si_unit is None:
        raise ValidationError(
            f"Field '{field.name}' is dimensionless/non-unit but unit '{unit}' was given"
        )
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValidationError(f"Unit conversion on field '{field.name}' requires a numeric value")
    return to_si(float(val), unit, field.si_unit)


def _validate_typed_value(field: FieldSpec, val: Any) -> None:
    ft = field.field_type
    if ft == FieldType.FLOAT:
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            raise ValidationError(f"Field '{field.name}' expects float, got {type(val).__name__}")
        fval = float(val)
        validate_si_range(
            fval, min_value=field.min_value, max_value=field.max_value, field_name=field.name
        )
        if field.semantics is not None:
            sc = FIELD_SEMANTIC_CONTRACTS[field.semantics]
            if sc.min_si_value is not None and fval < sc.min_si_value:
                raise ValidationError(
                    f"Field '{field.name}' with semantic '{field.semantics.value}' must be >= {sc.min_si_value}, got {fval}"
                )
            if sc.max_si_value is not None and fval > sc.max_si_value:
                raise ValidationError(
                    f"Field '{field.name}' with semantic '{field.semantics.value}' must be <= {sc.max_si_value}, got {fval}"
                )
    elif ft == FieldType.INT:
        if isinstance(val, bool) or not isinstance(val, int):
            raise ValidationError(f"Field '{field.name}' expects int, got {type(val).__name__}")
        validate_si_range(
            float(val), min_value=field.min_value, max_value=field.max_value, field_name=field.name
        )
        if field.semantics is not None:
            sc = FIELD_SEMANTIC_CONTRACTS[field.semantics]
            if sc.min_si_value is not None and float(val) < sc.min_si_value:
                raise ValidationError(
                    f"Field '{field.name}' with semantic '{field.semantics.value}' must be >= {sc.min_si_value}, got {val}"
                )
            if sc.max_si_value is not None and float(val) > sc.max_si_value:
                raise ValidationError(
                    f"Field '{field.name}' with semantic '{field.semantics.value}' must be <= {sc.max_si_value}, got {val}"
                )
    elif ft == FieldType.STRING:
        if not isinstance(val, str):
            raise ValidationError(f"Field '{field.name}' expects string")
        if field.semantics == FieldSemantic.LIFE_STAGE and val not in ("child", "adult"):
            raise ValidationError(
                f"Field '{field.name}' with semantic 'life_stage' must be 'child' or 'adult', got {val!r}"
            )
    elif ft == FieldType.BOOL:
        if not isinstance(val, bool):
            raise ValidationError(f"Field '{field.name}' expects bool")
    elif ft == FieldType.ENUM:
        if not isinstance(val, str) or (field.enum_values and val not in field.enum_values):
            raise ValidationError(
                f"Field '{field.name}' value {val!r} not in allowed enum {field.enum_values}"
            )
        if field.semantics == FieldSemantic.LIFE_STAGE and val not in ("child", "adult"):
            raise ValidationError(
                f"Field '{field.name}' with semantic 'life_stage' must be 'child' or 'adult', got {val!r}"
            )
    elif ft == FieldType.RANGE_FLOAT:
        if not isinstance(val, dict) or set(val.keys()) != {"min", "max"}:
            raise ValidationError(f"Field '{field.name}' expects {{'min': float, 'max': float}}")
        lo, hi = val["min"], val["max"]
        if (
            isinstance(lo, bool)
            or isinstance(hi, bool)
            or not isinstance(lo, (int, float))
            or not isinstance(hi, (int, float))
        ):
            raise ValidationError(f"Field '{field.name}' range bounds must be numeric")
        lo_f, hi_f = float(lo), float(hi)
        if not (math.isfinite(lo_f) and math.isfinite(hi_f)) or lo_f > hi_f:
            raise ValidationError(
                f"Field '{field.name}' requires finite min <= max, got [{lo}, {hi}]"
            )
        validate_si_range(
            lo_f, min_value=field.min_value, max_value=field.max_value, field_name=field.name
        )
        validate_si_range(
            hi_f, min_value=field.min_value, max_value=field.max_value, field_name=field.name
        )
    elif ft == FieldType.SEASON_LIST:
        if not isinstance(val, list) or not val:
            raise ValidationError(f"Field '{field.name}' expects a non-empty list of season dicts")
    elif ft == FieldType.JSON:
        if not isinstance(val, (list, dict)):
            raise ValidationError(f"Field '{field.name}' expects a JSON list or object")
        if field.semantics == FieldSemantic.PERMITTED_POWER_SOURCES:
            if not isinstance(val, list) or any(
                not isinstance(item, str) or not item.strip() for item in val
            ):
                raise ValidationError(
                    f"Field '{field.name}' with semantic 'permitted_power_sources' expects a JSON list of non-empty strings"
                )
        elif field.semantics == FieldSemantic.EQUIPMENT_INVENTORY and (
            not isinstance(val, dict)
            or any(
                not isinstance(k, str)
                or isinstance(v, bool)
                or not isinstance(v, (int, float))
                or float(v) < 0.0
                for k, v in val.items()
            )
        ):
            raise ValidationError(
                f"Field '{field.name}' with semantic 'equipment_inventory' expects a JSON object mapping item keys to non-negative counts"
            )


def validate_property_map(
    fields: list[FieldSpec],
    provided: dict[str, Any],
    *,
    existing: dict[str, ProvenanceValue] | None = None,
    enforce_required: bool = True,
) -> dict[str, ProvenanceValue]:
    """Validate a map of properties against FieldSpec list; omitted fields become explicit UNKNOWN."""
    by_name = {f.name: f for f in fields}
    unknown_keys = sorted(set(provided.keys()) - set(by_name.keys()))
    if unknown_keys:
        raise ValidationError(f"Unrecognized fields not in registered archetype: {unknown_keys}")

    result: dict[str, ProvenanceValue] = {}
    for f in fields:
        if f.name in provided:
            pv = coerce_single_field_value(f, provided[f.name])
            # Normalize int -> float for FLOAT fields
            if (
                f.field_type == FieldType.FLOAT
                and isinstance(pv.value, int)
                and not isinstance(pv.value, bool)
            ):
                pv = ProvenanceValue(
                    value=float(pv.value),
                    si_unit=pv.si_unit,
                    epistemic_state=pv.epistemic_state,
                    simulated_value=pv.simulated_value,
                    producing_rule_id=pv.producing_rule_id,
                    producing_rule_version=pv.producing_rule_version,
                    constraint_note=pv.constraint_note,
                )
            result[f.name] = pv
        elif existing is not None and f.name in existing:
            result[f.name] = existing[f.name]
        else:
            result[f.name] = ProvenanceValue.unknown(si_unit=f.si_unit)

        if (
            enforce_required
            and f.required
            and result[f.name].epistemic_state == EpistemicState.UNKNOWN
        ):
            raise ValidationError(f"Required field '{f.name}' cannot be left UNKNOWN")

    result = reconcile_singleton_astronomy_seasons(fields, result)
    return result


def reconcile_singleton_astronomy_seasons(
    fields: list[FieldSpec],
    props: dict[str, ProvenanceValue],
) -> dict[str, ProvenanceValue]:
    """Maintain single-authority astronomical season derivation and contiguity invariants via FieldSemantic."""
    season_fields = [
        f
        for f in fields
        if f.semantics == FieldSemantic.SEASONS or f.field_type == FieldType.SEASON_LIST
    ]
    if not season_fields:
        return props

    sem_to_name = {f.semantics: f.name for f in fields if f.semantics is not None}
    days_field_name = sem_to_name.get(FieldSemantic.DAYS_PER_YEAR)
    tilt_field_name = sem_to_name.get(FieldSemantic.AXIAL_TILT)
    lat_field_name = sem_to_name.get(FieldSemantic.REFERENCE_LATITUDE)

    updated = dict(props)
    days_pv = updated.get(days_field_name) if days_field_name is not None else None
    days_known = (
        days_pv is not None
        and days_pv.epistemic_state != EpistemicState.UNKNOWN
        and isinstance(days_pv.value, (int, float))
    )
    days_val = float(days_pv.value) if days_known and days_pv is not None else None  # type: ignore[arg-type]

    for sf in season_fields:
        cur = updated[sf.name]
        if sf.derived_by_rule == "astro.seasonal_cycle":
            tilt_pv = updated.get(tilt_field_name) if tilt_field_name is not None else None
            lat_pv = updated.get(lat_field_name) if lat_field_name is not None else None
            inputs_ready = (
                days_val is not None
                and tilt_pv is not None
                and lat_pv is not None
                and tilt_pv.epistemic_state != EpistemicState.UNKNOWN
                and lat_pv.epistemic_state != EpistemicState.UNKNOWN
                and isinstance(tilt_pv.value, (int, float))
                and isinstance(lat_pv.value, (int, float))
            )
            if inputs_ready and days_val is not None and tilt_pv is not None and lat_pv is not None:
                derived_list = derive_seasons_from_astronomy(
                    days_per_year=days_val,
                    axial_tilt_deg=float(tilt_pv.value),  # type: ignore[arg-type]
                    reference_latitude_deg=float(lat_pv.value),  # type: ignore[arg-type]
                )
                if cur.epistemic_state == EpistemicState.PINNED:
                    assert isinstance(cur.value, list)
                    validate_season_list(cur.value, days_per_year=days_val)
                    updated[sf.name] = ProvenanceValue.pinned(
                        cur.value,
                        simulated_value=derived_list,
                        producing_rule_id="astro.seasonal_cycle",
                        producing_rule_version="1.0.0",
                    )
                else:
                    updated[sf.name] = ProvenanceValue.derived(
                        derived_list,
                        producing_rule_id="astro.seasonal_cycle",
                        producing_rule_version="1.0.0",
                    )
            else:
                if cur.epistemic_state == EpistemicState.PINNED:
                    if days_val is not None and isinstance(cur.value, list):
                        validate_season_list(cur.value, days_per_year=days_val)
                    updated[sf.name] = ProvenanceValue.pinned(
                        cur.value,
                        simulated_value=None,
                        producing_rule_id="astro.seasonal_cycle",
                        producing_rule_version="1.0.0",
                    )
                else:
                    updated[sf.name] = ProvenanceValue.unknown()
        else:
            # Authored seasons field: validate contiguity against days_per_year whenever both are known
            if cur.epistemic_state != EpistemicState.UNKNOWN and days_val is not None:
                assert isinstance(cur.value, list)
                validate_season_list(cur.value, days_per_year=days_val)

    return updated


def validate_geometry_against_spec(
    geom_spec: SpatialGeometrySpec,
    geometry: PlanarGeometry | None,
    *,
    archetype_id: str,
) -> None:
    if geometry is None:
        if geom_spec.geometry_required:
            raise ValidationError(
                f"Archetype '{archetype_id}' requires geometry of type "
                f"{[g.value for g in geom_spec.allowed_geometry_types]}"
            )
        return
    if not geom_spec.allowed_geometry_types:
        raise ValidationError(f"Archetype '{archetype_id}' does not allow spatial geometry")
    if geometry.geometry_type not in geom_spec.allowed_geometry_types:
        raise ValidationError(
            f"Geometry type '{geometry.geometry_type.value}' is not allowed for '{archetype_id}'; "
            f"expected {[g.value for g in geom_spec.allowed_geometry_types]}"
        )


def _coerce_single_rule_param(spec: RuleParameterSpec, raw: Any) -> bool | int | float | str:
    unit: str | None = None
    val = raw
    if isinstance(raw, dict) and set(raw.keys()) <= {"value", "unit"} and "value" in raw:
        val = raw["value"]
        unit = raw.get("unit")

    if unit is not None:
        if spec.si_unit is None:
            raise ValidationError(
                f"Rule parameter '{spec.name}' does not take a unit, got '{unit}'"
            )
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            raise ValidationError(
                f"Rule parameter '{spec.name}' unit conversion requires numeric input"
            )
        val = to_si(float(val), unit, spec.si_unit)

    if spec.param_type == RuleParameterType.BOOL:
        if not isinstance(val, bool):
            raise ValidationError(
                f"Rule parameter '{spec.name}' expects bool, got {type(val).__name__}"
            )
        return val

    if spec.param_type == RuleParameterType.INT:
        if isinstance(val, bool):
            raise ValidationError(f"Rule parameter '{spec.name}' expects int, got bool")
        if isinstance(val, float):
            if not math.isfinite(val) or not val.is_integer():
                raise ValidationError(
                    f"Rule parameter '{spec.name}' expects exact integer, got {val}"
                )
            ival = int(val)
        elif isinstance(val, int):
            ival = val
        else:
            raise ValidationError(
                f"Rule parameter '{spec.name}' expects int, got {type(val).__name__}"
            )
        validate_si_range(
            float(ival), min_value=spec.min_value, max_value=spec.max_value, field_name=spec.name
        )
        return ival

    if spec.param_type == RuleParameterType.FLOAT:
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            raise ValidationError(
                f"Rule parameter '{spec.name}' expects float, got {type(val).__name__}"
            )
        fval = float(val)
        validate_si_range(
            fval, min_value=spec.min_value, max_value=spec.max_value, field_name=spec.name
        )
        return 0.0 if fval == 0.0 else fval

    if spec.param_type == RuleParameterType.ENUM:
        if not isinstance(val, str) or (spec.enum_values and val not in spec.enum_values):
            raise ValidationError(
                f"Rule parameter '{spec.name}' value {val!r} not in {spec.enum_values}"
            )
        return val

    raise ValidationError(f"Unsupported param_type: {spec.param_type}")


def validate_rule_parameters(
    specs: list[RuleParameterSpec],
    provided: dict[str, Any],
    *,
    existing: dict[str, bool | int | float | str] | None = None,
) -> dict[str, bool | int | float | str]:
    """Validate and convert rule parameters against typed RuleParameterSpec definitions."""
    by_name = {s.name: s for s in specs}
    unknown = sorted(set(provided.keys()) - set(by_name.keys()))
    if unknown:
        raise ValidationError(f"Unrecognized rule parameters: {unknown}")

    out: dict[str, bool | int | float | str] = {}
    for s in specs:
        if s.name in provided:
            out[s.name] = _coerce_single_rule_param(s, provided[s.name])
        elif existing is not None and s.name in existing:
            out[s.name] = _coerce_single_rule_param(s, existing[s.name])
        else:
            out[s.name] = _coerce_single_rule_param(s, s.default)
    return dict(sorted(out.items()))


def normalize_untyped_rule_parameters(
    provided: dict[str, Any],
    *,
    existing: dict[str, bool | int | float | str] | None = None,
) -> dict[str, bool | int | float | str]:
    """Preserve strict bool/int/float/str scalars when no RuleParameterSpec list is supplied."""
    merged: dict[str, bool | int | float | str] = dict(existing) if existing is not None else {}
    for k, v in provided.items():
        if isinstance(v, (bool, int)):
            merged[str(k)] = v
        elif isinstance(v, float):
            if not math.isfinite(v):
                raise ValidationError(f"Rule parameter '{k}' must be finite")
            merged[str(k)] = 0.0 if v == 0.0 else v
        elif isinstance(v, str):
            merged[str(k)] = v
        else:
            raise ValidationError(
                f"Rule parameter '{k}' must be bool, int, float, or str (or pass parameter_specs for unit dicts)"
            )
    return dict(sorted(merged.items()))
