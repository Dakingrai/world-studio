"""World-agnostic entity & definition capability discovery helpers for causal slice rules."""

from __future__ import annotations

from dataclasses import dataclass

from world_studio.core.errors import NotFoundError
from world_studio.core.types import EpistemicState, ProvenanceValue
from world_studio.schemas_entities.models import (
    ArchetypeKind,
    DefinitionRecord,
    FieldSpec,
    InstanceRecord,
)
from world_studio.simulation.plugin import RuleReadContext

_WATER_ARCHETYPE_TOKENS = (
    "water",
    "stream",
    "river",
    "pond",
    "spring",
    "lake",
    "brook",
    "creek",
    "canal",
    "wetland",
    "aquifer",
)

_WATER_FIELD_NAMES = {
    "is_water_source",
    "water_body",
    "surface_water",
    "flow_rate_m3_s",
    "discharge_m3_s",
    "channel_width_m",
    "water_depth_m",
    "water_level_m",
}

MOISTURE_RANGE_FIELDS = ("soil_moisture_range", "optimal_moisture", "moisture_range")
GROWING_RANGE_FIELDS = ("growing_season_days_range", "optimal_growing_days")
GROWING_MIN_FIELDS = ("min_growing_days", "min_growing_season_days")
ELEVATION_RANGE_FIELDS = ("elevation_range_m", "elevation_range", "optimal_elevation_m")
TEMP_RANGE_FIELDS = ("temperature_range_k", "mean_temp_range_k", "optimal_temp_k")


def is_water_feature_instance(ctx: RuleReadContext, inst: InstanceRecord) -> bool:
    """Identify surface-water spatial instances via schema properties or water archetype naming."""
    if inst.is_deleted or inst.is_singleton or inst.geometry is None:
        return False

    # Explicit boolean flag on instance takes priority if present
    for flag_key in ("is_water_source", "water_body", "surface_water"):
        pv = inst.properties.get(flag_key)
        if pv is not None and pv.epistemic_state != EpistemicState.UNKNOWN:
            return bool(pv.value)

    arch_low = inst.archetype_id.lower()
    if any(tok in arch_low for tok in _WATER_ARCHETYPE_TOKENS):
        return True

    if any(k in _WATER_FIELD_NAMES for k in inst.properties):
        return True

    try:
        arch = ctx.repo.get_archetype(ctx.world_id, inst.archetype_id, inst.archetype_version)
        if any(f.name in _WATER_FIELD_NAMES for f in arch.spec.instance_fields):
            return True
    except NotFoundError:
        pass

    return False


@dataclass(frozen=True)
class SpeciesHabitatSpec:
    definition: DefinitionRecord
    layer_id: str
    moisture_field: str | None
    moisture_bounds: tuple[float, float] | None
    moisture_unknown: bool
    growing_field: str | None
    growing_bounds: tuple[float, float] | None
    growing_unknown: bool
    elevation_field: str | None
    elevation_bounds: tuple[float, float] | None
    elevation_unknown: bool
    temp_field: str | None
    temp_bounds: tuple[float, float] | None
    temp_unknown: bool


def suitability_layer_id(definition_id: str, definition_version: int) -> str:
    return f"suitability__{definition_id}__v{definition_version}"


def _extract_range(
    field_names: tuple[str, ...],
    schema_fields: dict[str, FieldSpec],
    props: dict[str, ProvenanceValue],
) -> tuple[str | None, tuple[float, float] | None, bool]:
    for fname in field_names:
        if fname in schema_fields or fname in props:
            pv = props.get(fname)
            if pv is None or pv.epistemic_state == EpistemicState.UNKNOWN or pv.value is None:
                return fname, None, True
            if isinstance(pv.value, dict) and "min" in pv.value and "max" in pv.value:
                return fname, (float(pv.value["min"]), float(pv.value["max"])), False
    return None, None, False


def _extract_min_bound(
    field_names: tuple[str, ...],
    schema_fields: dict[str, FieldSpec],
    props: dict[str, ProvenanceValue],
) -> tuple[str | None, tuple[float, float] | None, bool]:
    for fname in field_names:
        if fname in schema_fields or fname in props:
            pv = props.get(fname)
            if pv is None or pv.epistemic_state == EpistemicState.UNKNOWN or pv.value is None:
                return fname, None, True
            if isinstance(pv.value, (int, float)):
                return fname, (float(pv.value), float("inf")), False
    return None, None, False


def parse_species_habitat_spec(
    ctx: RuleReadContext, defn: DefinitionRecord
) -> SpeciesHabitatSpec | None:
    """Inspect a registered entity_pair Definition to see if it declares habitat requirements."""
    try:
        arch = ctx.repo.get_archetype(ctx.world_id, defn.archetype_id, defn.archetype_version)
    except NotFoundError:
        return None
    if arch.spec.kind != ArchetypeKind.ENTITY_PAIR:
        return None

    schema_fields = {f.name: f for f in arch.spec.definition_fields}
    m_field, m_bounds, m_unk = _extract_range(MOISTURE_RANGE_FIELDS, schema_fields, defn.properties)
    g_field, g_bounds, g_unk = _extract_range(GROWING_RANGE_FIELDS, schema_fields, defn.properties)
    if g_field is None:
        g_field, g_bounds, g_unk = _extract_min_bound(
            GROWING_MIN_FIELDS, schema_fields, defn.properties
        )
    e_field, e_bounds, e_unk = _extract_range(
        ELEVATION_RANGE_FIELDS, schema_fields, defn.properties
    )
    t_field, t_bounds, t_unk = _extract_range(TEMP_RANGE_FIELDS, schema_fields, defn.properties)

    # Recognize as a habitat-evaluated plant/species definition if it declares moisture or growing season
    if m_field is None and g_field is None:
        return None

    return SpeciesHabitatSpec(
        definition=defn,
        layer_id=suitability_layer_id(defn.definition_id, defn.definition_version),
        moisture_field=m_field,
        moisture_bounds=m_bounds,
        moisture_unknown=m_unk,
        growing_field=g_field,
        growing_bounds=g_bounds,
        growing_unknown=g_unk,
        elevation_field=e_field,
        elevation_bounds=e_bounds,
        elevation_unknown=e_unk,
        temp_field=t_field,
        temp_bounds=t_bounds,
        temp_unknown=t_unk,
    )


def list_active_species_habitat_specs(ctx: RuleReadContext) -> list[SpeciesHabitatSpec]:
    """Return habitat specs for all active (non-archived, or actively bound to instances) species versions."""
    non_archived = ctx.repo.list_definitions(
        ctx.world_id, include_archived=False, include_retracted=False
    )
    all_non_retracted = ctx.repo.list_definitions(
        ctx.world_id, include_archived=True, include_retracted=False
    )
    bound_keys = {
        (inst.definition_id, inst.definition_version)
        for inst in ctx.list_non_singleton_instances()
        if inst.definition_id is not None and inst.definition_version is not None
    }
    included_keys = {(d.definition_id, d.definition_version) for d in non_archived} | bound_keys

    specs: list[SpeciesHabitatSpec] = []
    for defn in all_non_retracted:
        if (defn.definition_id, defn.definition_version) not in included_keys:
            continue
        spec = parse_species_habitat_spec(ctx, defn)
        if spec is not None:
            specs.append(spec)
    return specs
