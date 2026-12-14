"""Explicit ArchetypeRole & FieldSemantic resolution helpers for causal slice rules."""

from __future__ import annotations

from dataclasses import dataclass

from world_studio.core.errors import NotFoundError
from world_studio.core.types import EpistemicState, ProvenanceValue
from world_studio.schemas_entities.models import (
    ArchetypeKind,
    DefinitionRecord,
    FieldSpec,
    InstanceRecord,
    RegisteredArchetype,
)
from world_studio.schemas_entities.semantics import ArchetypeRole, FieldSemantic
from world_studio.simulation.plugin import RuleReadContext


def match_surface_water_instance(
    ctx: RuleReadContext, inst: InstanceRecord
) -> tuple[bool, RegisteredArchetype | None]:
    """Match spatial surface-water instances strictly via explicit ArchetypeRole.SURFACE_WATER."""
    if inst.is_deleted or inst.is_singleton or inst.geometry is None:
        return False, None
    try:
        arch = ctx.get_archetype(inst.archetype_id, inst.archetype_version)
    except NotFoundError:
        return False, None
    if ArchetypeRole.SURFACE_WATER in arch.spec.roles:
        return True, arch
    return False, None


def list_archetypes_with_role(
    ctx: RuleReadContext, role: ArchetypeRole
) -> list[RegisteredArchetype]:
    """Return latest registered archetype record per archetype_id declaring role."""
    latest: dict[str, RegisteredArchetype] = {}
    for arch in ctx.repo.list_archetypes(ctx.world_id):
        cur = latest.get(arch.archetype_id)
        if cur is None or arch.archetype_version > cur.archetype_version:
            latest[arch.archetype_id] = arch
    return [a for _, a in sorted(latest.items()) if role in a.spec.roles]


@dataclass(frozen=True)
class SpeciesHabitatSpec:
    definition: DefinitionRecord
    archetype: RegisteredArchetype
    layer_id: str
    moisture_field: str | None
    moisture_bounds: tuple[float, float] | None
    moisture_unknown: bool
    growing_field: str | None
    growing_semantic: FieldSemantic | None
    growing_bounds: tuple[float, float] | None
    growing_unknown: bool
    elevation_field: str | None
    elevation_bounds: tuple[float, float] | None
    elevation_unknown: bool
    temp_field: str | None
    temp_bounds: tuple[float, float] | None
    temp_unknown: bool
    maturation_field: str | None = None
    maturation_days: float | None = None
    maturation_unknown: bool = False


def suitability_layer_id(definition_id: str, definition_version: int) -> str:
    return f"suitability__{definition_id}__v{definition_version}"


def _extract_range_by_semantic(
    semantic: FieldSemantic,
    fields_by_semantic: dict[FieldSemantic, FieldSpec],
    props: dict[str, ProvenanceValue],
) -> tuple[str | None, tuple[float, float] | None, bool]:
    fspec = fields_by_semantic.get(semantic)
    if fspec is None:
        return None, None, False
    pv = props.get(fspec.name)
    if pv is None or pv.epistemic_state == EpistemicState.UNKNOWN or pv.value is None:
        return fspec.name, None, True
    if isinstance(pv.value, dict) and "min" in pv.value and "max" in pv.value:
        return fspec.name, (float(pv.value["min"]), float(pv.value["max"])), False
    return fspec.name, None, True


def _extract_min_by_semantic(
    semantic: FieldSemantic,
    fields_by_semantic: dict[FieldSemantic, FieldSpec],
    props: dict[str, ProvenanceValue],
) -> tuple[str | None, tuple[float, float] | None, bool]:
    fspec = fields_by_semantic.get(semantic)
    if fspec is None:
        return None, None, False
    pv = props.get(fspec.name)
    if pv is None or pv.epistemic_state == EpistemicState.UNKNOWN or pv.value is None:
        return fspec.name, None, True
    if isinstance(pv.value, (int, float)):
        return fspec.name, (float(pv.value), float("inf")), False
    return fspec.name, None, True


def parse_species_habitat_spec(
    ctx: RuleReadContext, defn: DefinitionRecord
) -> SpeciesHabitatSpec | None:
    """Resolve habitat requirements strictly from entity_pair archetypes with role habitat_species."""
    try:
        arch = ctx.get_archetype(defn.archetype_id, defn.archetype_version)
    except NotFoundError:
        return None
    if (
        arch.spec.kind != ArchetypeKind.ENTITY_PAIR
        or ArchetypeRole.HABITAT_SPECIES not in arch.spec.roles
    ):
        return None

    by_sem = {f.semantics: f for f in arch.spec.definition_fields if f.semantics is not None}

    m_field, m_bounds, m_unk = _extract_range_by_semantic(
        FieldSemantic.HABITAT_MOISTURE_RANGE, by_sem, defn.properties
    )
    g_sem: FieldSemantic | None = None
    g_field, g_bounds, g_unk = _extract_range_by_semantic(
        FieldSemantic.HABITAT_GROWING_DAYS_RANGE, by_sem, defn.properties
    )
    if g_field is not None:
        g_sem = FieldSemantic.HABITAT_GROWING_DAYS_RANGE
    else:
        g_field, g_bounds, g_unk = _extract_min_by_semantic(
            FieldSemantic.HABITAT_GROWING_DAYS_MIN, by_sem, defn.properties
        )
        if g_field is not None:
            g_sem = FieldSemantic.HABITAT_GROWING_DAYS_MIN

    e_field, e_bounds, e_unk = _extract_range_by_semantic(
        FieldSemantic.HABITAT_ELEVATION_RANGE, by_sem, defn.properties
    )
    t_field, t_bounds, t_unk = _extract_range_by_semantic(
        FieldSemantic.HABITAT_TEMPERATURE_RANGE, by_sem, defn.properties
    )
    mat_field, mat_bounds, mat_unk = _extract_min_by_semantic(
        FieldSemantic.CROP_MATURATION_DAYS, by_sem, defn.properties
    )
    mat_days = mat_bounds[0] if mat_bounds is not None else None

    if all(x is None for x in (m_field, g_field, e_field, t_field, mat_field)):
        return None

    return SpeciesHabitatSpec(
        definition=defn,
        archetype=arch,
        layer_id=suitability_layer_id(defn.definition_id, defn.definition_version),
        moisture_field=m_field,
        moisture_bounds=m_bounds,
        moisture_unknown=m_unk,
        growing_field=g_field,
        growing_semantic=g_sem,
        growing_bounds=g_bounds,
        growing_unknown=g_unk,
        elevation_field=e_field,
        elevation_bounds=e_bounds,
        elevation_unknown=e_unk,
        temp_field=t_field,
        temp_bounds=t_bounds,
        temp_unknown=t_unk,
        maturation_field=mat_field,
        maturation_days=mat_days,
        maturation_unknown=mat_unk,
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
