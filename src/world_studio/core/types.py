"""Core domain primitives: epistemic provenance, canonical values, IDs, and UTC timestamps."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from enum import StrEnum
from math import isfinite
from typing import Any

from pydantic import BaseModel, ConfigDict, model_validator

JsonScalar = float | int | str | bool | None
JsonValue = JsonScalar | list[Any] | dict[str, Any]


class EpistemicState(StrEnum):
    UNKNOWN = "unknown"
    AUTHORED = "authored"
    SIMULATED = "simulated"
    DERIVED = "derived"
    CONSTRAINED = "constrained"
    PINNED = "pinned"


def normalize_numbers(obj: Any) -> Any:
    """Recursively normalize -0.0 -> 0.0 and reject NaN/Infinity floats."""
    if isinstance(obj, bool) or obj is None or isinstance(obj, (int, str)):
        return obj
    if isinstance(obj, float):
        if not isfinite(obj):
            raise ValueError("NaN and Infinity are forbidden in World Studio values")
        return 0.0 if obj == 0.0 else obj
    if isinstance(obj, list):
        return [normalize_numbers(item) for item in obj]
    if isinstance(obj, tuple):
        return [normalize_numbers(item) for item in obj]
    if isinstance(obj, dict):
        return {str(k): normalize_numbers(v) for k, v in obj.items()}
    return obj


class ProvenanceValue(BaseModel):
    """Any typed property on Singletons, Definitions, or Instances with explicit epistemic state."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    value: JsonValue = None
    si_unit: str | None = None
    epistemic_state: EpistemicState = EpistemicState.UNKNOWN
    simulated_value: JsonValue = None
    producing_rule_id: str | None = None
    producing_rule_version: str | None = None
    constraint_note: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _normalize_floats(cls, data: Any) -> Any:
        if isinstance(data, dict):
            cleaned = dict(data)
            if "value" in cleaned:
                cleaned["value"] = normalize_numbers(cleaned["value"])
            if "simulated_value" in cleaned:
                cleaned["simulated_value"] = normalize_numbers(cleaned["simulated_value"])
            return cleaned
        return data

    @model_validator(mode="after")
    def _validate_invariants(self) -> ProvenanceValue:
        if self.epistemic_state == EpistemicState.UNKNOWN:
            if self.value is not None:
                raise ValueError(
                    "UNKNOWN epistemic state must have value=None (never default to 0)"
                )
            if self.simulated_value is not None:
                raise ValueError("UNKNOWN epistemic state cannot carry simulated_value")
        else:
            if self.value is None:
                raise ValueError(f"{self.epistemic_state} requires a non-null value")
        return self

    @classmethod
    def unknown(cls, si_unit: str | None = None) -> ProvenanceValue:
        return cls(value=None, si_unit=si_unit, epistemic_state=EpistemicState.UNKNOWN)

    @classmethod
    def authored(cls, value: JsonValue, si_unit: str | None = None) -> ProvenanceValue:
        return cls(value=value, si_unit=si_unit, epistemic_state=EpistemicState.AUTHORED)

    @classmethod
    def simulated(
        cls,
        value: JsonValue,
        producing_rule_id: str,
        producing_rule_version: str,
        si_unit: str | None = None,
    ) -> ProvenanceValue:
        return cls(
            value=value,
            si_unit=si_unit,
            epistemic_state=EpistemicState.SIMULATED,
            producing_rule_id=producing_rule_id,
            producing_rule_version=producing_rule_version,
        )

    @classmethod
    def derived(
        cls,
        value: JsonValue,
        producing_rule_id: str,
        producing_rule_version: str,
        si_unit: str | None = None,
    ) -> ProvenanceValue:
        return cls(
            value=value,
            si_unit=si_unit,
            epistemic_state=EpistemicState.DERIVED,
            producing_rule_id=producing_rule_id,
            producing_rule_version=producing_rule_version,
        )

    @classmethod
    def constrained(
        cls,
        value: JsonValue,
        constraint_note: str,
        si_unit: str | None = None,
    ) -> ProvenanceValue:
        return cls(
            value=value,
            si_unit=si_unit,
            epistemic_state=EpistemicState.CONSTRAINED,
            constraint_note=constraint_note,
        )

    @classmethod
    def pinned(
        cls,
        value: JsonValue,
        simulated_value: JsonValue = None,
        si_unit: str | None = None,
        producing_rule_id: str | None = None,
        producing_rule_version: str | None = None,
    ) -> ProvenanceValue:
        return cls(
            value=value,
            si_unit=si_unit,
            epistemic_state=EpistemicState.PINNED,
            simulated_value=simulated_value,
            producing_rule_id=producing_rule_id,
            producing_rule_version=producing_rule_version,
        )

    def pin(self, override_value: JsonValue) -> ProvenanceValue:
        """Pin this property to override_value while retaining any underlying simulated value."""
        if self.epistemic_state == EpistemicState.PINNED:
            sim_val = self.simulated_value
        elif self.epistemic_state in (EpistemicState.DERIVED, EpistemicState.SIMULATED):
            sim_val = self.value
        else:
            sim_val = None
        return ProvenanceValue(
            value=override_value,
            si_unit=self.si_unit,
            epistemic_state=EpistemicState.PINNED,
            simulated_value=sim_val,
            producing_rule_id=self.producing_rule_id,
            producing_rule_version=self.producing_rule_version,
            constraint_note=self.constraint_note,
        )

    def unpin(
        self,
        *,
        restore_state: EpistemicState = EpistemicState.DERIVED,
    ) -> ProvenanceValue:
        """Remove author pin, restoring underlying DERIVED/SIMULATED value or reverting to UNKNOWN."""
        if self.epistemic_state != EpistemicState.PINNED:
            return self
        if self.simulated_value is not None:
            target_state = (
                EpistemicState.SIMULATED
                if restore_state == EpistemicState.SIMULATED
                else EpistemicState.DERIVED
            )
            return ProvenanceValue(
                value=self.simulated_value,
                si_unit=self.si_unit,
                epistemic_state=target_state,
                producing_rule_id=self.producing_rule_id or target_state.value,
                producing_rule_version=self.producing_rule_version or "0.0.0",
            )
        return ProvenanceValue.unknown(si_unit=self.si_unit)


def utc_now_iso() -> str:
    """Return current UTC timestamp in canonical ISO-8601 format with microsecond Z precision."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def normalize_utc_iso(timestamp_str: str) -> str:
    """Normalize any valid ISO-8601 timestamp to canonical UTC YYYY-MM-DDTHH:MM:SS.ffffffZ."""
    raw = timestamp_str.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    dt = datetime.fromisoformat(raw)
    dt = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def new_id(prefix: str) -> str:
    """Generate a stable prefixed random UUIDv4 identifier."""
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


class GeometryType(StrEnum):
    POINT = "Point"
    LINESTRING = "LineString"
    POLYGON = "Polygon"


def _extract_xy_pairs(geom_type: GeometryType, coords: Any) -> list[tuple[float, float]]:
    def _pair(pt: Any) -> tuple[float, float]:
        if (
            not isinstance(pt, (list, tuple))
            or len(pt) != 2
            or isinstance(pt[0], bool)
            or isinstance(pt[1], bool)
            or not isinstance(pt[0], (int, float))
            or not isinstance(pt[1], (int, float))
        ):
            raise ValueError("Coordinate point must be a [x_m, y_m] numeric pair")
        x, y = float(pt[0]), float(pt[1])
        if not (isfinite(x) and isfinite(y)):
            raise ValueError("Geometry coordinates must be finite")
        return (0.0 if x == 0.0 else x, 0.0 if y == 0.0 else y)

    if geom_type == GeometryType.POINT:
        return [_pair(coords)]
    if geom_type == GeometryType.LINESTRING:
        if not isinstance(coords, (list, tuple)) or len(coords) < 2:
            raise ValueError("LineString requires at least 2 points")
        return [_pair(p) for p in coords]
    if geom_type == GeometryType.POLYGON:
        if not isinstance(coords, (list, tuple)) or len(coords) < 1:
            raise ValueError("Polygon requires at least an exterior ring")
        pts: list[tuple[float, float]] = []
        for ring in coords:
            if not isinstance(ring, (list, tuple)) or len(ring) < 4:
                raise ValueError("Polygon linear ring requires at least 4 points (closed)")
            ring_pts = [_pair(p) for p in ring]
            if ring_pts[0] != ring_pts[-1]:
                raise ValueError("Polygon linear ring must be closed (first == last point)")
            pts.extend(ring_pts)
        return pts
    raise ValueError(f"Unsupported geometry_type: {geom_type}")


class PlanarGeometry(BaseModel):
    """Planar metric geometry (in meters relative to origin (0, 0)) with explicit bounds."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    geometry_type: GeometryType
    coordinates: Any
    min_x: float
    min_y: float
    max_x: float
    max_y: float

    @model_validator(mode="before")
    @classmethod
    def _compute_bounds_if_omitted(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        cleaned = dict(data)
        gtype_raw = cleaned.get("geometry_type")
        if gtype_raw is None:
            return cleaned
        gtype = GeometryType(gtype_raw)
        coords = normalize_numbers(cleaned.get("coordinates"))
        pts = _extract_xy_pairs(gtype, coords)
        # Canonicalize point coordinates to float lists
        if gtype == GeometryType.POINT:
            cleaned["coordinates"] = [pts[0][0], pts[0][1]]
        elif gtype == GeometryType.LINESTRING:
            cleaned["coordinates"] = [[x, y] for x, y in pts]
        elif gtype == GeometryType.POLYGON:
            cleaned["coordinates"] = [
                [
                    [
                        0.0 if float(p[0]) == 0.0 else float(p[0]),
                        0.0 if float(p[1]) == 0.0 else float(p[1]),
                    ]
                    for p in ring
                ]
                for ring in coords
            ]
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        calc_min_x, calc_max_x = min(xs), max(xs)
        calc_min_y, calc_max_y = min(ys), max(ys)
        for key, calc in (
            ("min_x", calc_min_x),
            ("min_y", calc_min_y),
            ("max_x", calc_max_x),
            ("max_y", calc_max_y),
        ):
            if key not in cleaned or cleaned[key] is None:
                cleaned[key] = calc
            else:
                cleaned[key] = 0.0 if float(cleaned[key]) == 0.0 else float(cleaned[key])
        return cleaned

    @model_validator(mode="after")
    def _validate_bounds(self) -> PlanarGeometry:
        pts = _extract_xy_pairs(self.geometry_type, self.coordinates)
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        if (
            abs(self.min_x - min(xs)) > 1e-9
            or abs(self.max_x - max(xs)) > 1e-9
            or abs(self.min_y - min(ys)) > 1e-9
            or abs(self.max_y - max(ys)) > 1e-9
        ):
            raise ValueError("Geometry bounds do not match coordinates")
        return self

    @classmethod
    def point(cls, x_m: float, y_m: float) -> PlanarGeometry:
        return cls(
            geometry_type=GeometryType.POINT,
            coordinates=[x_m, y_m],
            min_x=x_m,
            min_y=y_m,
            max_x=x_m,
            max_y=y_m,
        )


def canonical_json_dumps(obj: Any, *, indent: int | None = None) -> str:
    """Serialize obj as deterministic UTF-8 JSON (-0.0 -> 0.0, sorted keys, no NaN/Inf)."""
    normalized = normalize_numbers(obj)
    if indent is None:
        return json.dumps(
            normalized,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
    return (
        json.dumps(
            normalized,
            sort_keys=True,
            indent=indent,
            ensure_ascii=False,
            allow_nan=False,
        )
        + "\n"
    )


def canonical_json_bytes(obj: Any) -> bytes:
    """Compact canonical UTF-8 JSON bytes used for all SHA-256 content hashes."""
    return canonical_json_dumps(obj, indent=None).encode("utf-8")
