"""Command handlers for Definitions, Archival Status, Singleton Fundamentals, Instances, Migrations, Pinning, and Relationships."""

from __future__ import annotations

import re
from typing import Any

import world_studio.persistence._writers as _writers
from world_studio.core.commands.bus import CommandBus, HandlerContext, HandlerOutput
from world_studio.core.commands.models import (
    CreateDefinitionCommand,
    CreateInstanceCommand,
    CreateRelationshipCommand,
    DeleteInstanceCommand,
    DeleteRelationshipCommand,
    MigrateInstanceDefinitionCommand,
    PinInstancePropertyCommand,
    SetDefinitionArchivalCommand,
    SetDerivedInstancePropertyCommand,
    UnpinInstancePropertyCommand,
    UpdateDefinitionCommand,
    UpdateInstanceCommand,
    UpsertSingletonInstanceCommand,
)
from world_studio.core.errors import ConflictError, NotFoundError, ValidationError
from world_studio.core.types import EpistemicState, PlanarGeometry, ProvenanceValue, new_id
from world_studio.schemas_entities.migration import validate_same_schema_instance_migration
from world_studio.schemas_entities.models import (
    ArchetypeKind,
    FieldSpec,
    InstanceRecord,
    RelationshipRecord,
)
from world_studio.schemas_entities.semantics import (
    SETTLEMENT_RELATIONSHIP_ROLE_CONTRACTS,
    FieldSemantic,
)
from world_studio.schemas_entities.validator import (
    coerce_single_field_value,
    reconcile_singleton_astronomy_seasons,
    validate_geometry_against_spec,
    validate_property_map,
)


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.strip().lower()).strip("-")
    return slug or "definition"


def _resolve_world_permitted_power_sources(
    ctx: HandlerContext, world_id: str
) -> tuple[list[str] | None, str | None]:
    """Return (permitted_list, source_label) when a world singleton authors permitted_power_sources."""
    for sing in ctx.repo.list_instances(world_id, only_singletons=True):
        try:
            arch = ctx.repo.get_archetype(world_id, sing.archetype_id, sing.archetype_version)
        except NotFoundError:
            continue
        for f in arch.spec.instance_fields:
            if f.semantics == FieldSemantic.PERMITTED_POWER_SOURCES:
                pv = sing.properties.get(f.name)
                if (
                    pv is not None
                    and pv.epistemic_state != EpistemicState.UNKNOWN
                    and isinstance(pv.value, list)
                ):
                    return (
                        [str(x) for x in pv.value],
                        f"{arch.archetype_id}@v{arch.archetype_version}.{f.name}",
                    )
    return None, None


def _enforce_world_permitted_power_sources(
    ctx: HandlerContext,
    world_id: str,
    fields: list[FieldSpec],
    props: dict[str, ProvenanceValue],
) -> None:
    power_fields = [f for f in fields if f.semantics == FieldSemantic.POWER_SOURCE]
    if not power_fields:
        return
    permitted, source_label = _resolve_world_permitted_power_sources(ctx, world_id)
    if permitted is None:
        return
    allowed_set = set(permitted)
    for f in power_fields:
        pv = props.get(f.name)
        if (
            pv is not None
            and pv.epistemic_state != EpistemicState.UNKNOWN
            and isinstance(pv.value, str)
            and pv.value not in allowed_set
        ):
            raise ValidationError(
                f"Power source {pv.value!r} on field '{f.name}' is not allowed by world "
                f"permitted_power_sources ({source_label}: {permitted})"
            )


# ============================================================================
# DEFINITIONS & ARCHIVAL STATUS
# ============================================================================
def _apply_definition_status_payload(
    ctx: HandlerContext, world_id: str, payload: dict[str, Any]
) -> None:
    def_id = str(payload["definition_id"])
    def_ver = int(payload["definition_version"])
    is_retracted = bool(payload["is_retracted"])
    if is_retracted:
        bound = ctx.repo.list_instances(
            world_id, definition_id=def_id, definition_version=def_ver, include_deleted=False
        )
        if bound:
            raise ConflictError(
                f"Cannot retract definition '{def_id}@v{def_ver}' while {len(bound)} active "
                f"instance(s) bind to it; undo instance creation or migration first."
            )
    _writers.upsert_definition_status(
        ctx.tx,
        world_id=world_id,
        definition_id=def_id,
        definition_version=def_ver,
        is_archived=bool(payload["is_archived"]),
        is_retracted=is_retracted,
        updated_event_seq=ctx.seq,
        updated_at=ctx.timestamp,
    )


def _handle_create_definition(ctx: HandlerContext, cmd: CreateDefinitionCommand) -> HandlerOutput:
    ctx.repo.get_world(cmd.world_id)
    arch = ctx.repo.get_archetype(cmd.world_id, cmd.archetype_id, cmd.archetype_version)
    if arch.spec.kind not in (ArchetypeKind.ENTITY_PAIR, ArchetypeKind.STANDALONE_DEFINITION):
        raise ValidationError(
            f"Archetype '{arch.archetype_id}' of kind '{arch.spec.kind.value}' does not support Catalog Definitions"
        )

    def_id = cmd.definition_id or new_id("def")
    if ctx.repo.max_definition_version(cmd.world_id, def_id) > 0:
        raise ConflictError(f"Definition '{def_id}' already exists; use UpdateDefinition")

    validated_props = validate_property_map(
        arch.spec.definition_fields,
        cmd.properties,
        enforce_required=True,
    )
    _enforce_world_permitted_power_sources(
        ctx, cmd.world_id, arch.spec.definition_fields, validated_props
    )
    slug = cmd.slug or _slugify(cmd.name)

    _writers.insert_definition(
        ctx.tx,
        world_id=cmd.world_id,
        definition_id=def_id,
        definition_version=1,
        archetype_id=arch.archetype_id,
        archetype_version=arch.archetype_version,
        name=cmd.name.strip(),
        slug=slug,
        properties=validated_props,
        created_event_seq=ctx.seq,
        created_at=ctx.timestamp,
    )
    _writers.upsert_definition_status(
        ctx.tx,
        world_id=cmd.world_id,
        definition_id=def_id,
        definition_version=1,
        is_archived=False,
        is_retracted=False,
        updated_event_seq=ctx.seq,
        updated_at=ctx.timestamp,
    )

    fwd = {
        "definition_id": def_id,
        "definition_version": 1,
        "archetype_id": arch.archetype_id,
        "archetype_version": arch.archetype_version,
        "name": cmd.name.strip(),
        "slug": slug,
        "properties": {k: v.model_dump(mode="json") for k, v in validated_props.items()},
        "is_archived": False,
        "is_retracted": False,
    }
    inv = {
        "definition_id": def_id,
        "definition_version": 1,
        "is_archived": False,
        "is_retracted": True,
    }
    return HandlerOutput(
        world_id=cmd.world_id,
        forward_payload=fwd,
        inverse_payload=inv,
        undoable=True,
        affected_targets=[f"definition:{def_id}@v1"],
        result_data={"definition_id": def_id, "definition_version": 1},
    )


def _handle_update_definition(ctx: HandlerContext, cmd: UpdateDefinitionCommand) -> HandlerOutput:
    ctx.repo.get_world(cmd.world_id)
    latest = ctx.repo.get_definition(cmd.world_id, cmd.definition_id)
    target_arch_ver = (
        cmd.archetype_version if cmd.archetype_version is not None else latest.archetype_version
    )
    arch = ctx.repo.get_archetype(cmd.world_id, latest.archetype_id, target_arch_ver)

    merged_props = validate_property_map(
        arch.spec.definition_fields,
        cmd.properties,
        existing=latest.properties,
        enforce_required=True,
    )
    _enforce_world_permitted_power_sources(
        ctx, cmd.world_id, arch.spec.definition_fields, merged_props
    )
    new_version = ctx.repo.max_definition_version(cmd.world_id, cmd.definition_id) + 1
    new_name = cmd.name.strip() if cmd.name is not None else latest.name
    new_slug = cmd.slug if cmd.slug is not None else latest.slug

    _writers.insert_definition(
        ctx.tx,
        world_id=cmd.world_id,
        definition_id=cmd.definition_id,
        definition_version=new_version,
        archetype_id=arch.archetype_id,
        archetype_version=arch.archetype_version,
        name=new_name,
        slug=new_slug,
        properties=merged_props,
        created_event_seq=ctx.seq,
        created_at=ctx.timestamp,
    )
    _writers.upsert_definition_status(
        ctx.tx,
        world_id=cmd.world_id,
        definition_id=cmd.definition_id,
        definition_version=new_version,
        is_archived=False,
        is_retracted=False,
        updated_event_seq=ctx.seq,
        updated_at=ctx.timestamp,
    )

    fwd = {
        "definition_id": cmd.definition_id,
        "definition_version": new_version,
        "archetype_id": arch.archetype_id,
        "archetype_version": arch.archetype_version,
        "name": new_name,
        "slug": new_slug,
        "properties": {k: v.model_dump(mode="json") for k, v in merged_props.items()},
        "is_archived": False,
        "is_retracted": False,
    }
    inv = {
        "definition_id": cmd.definition_id,
        "definition_version": new_version,
        "is_archived": False,
        "is_retracted": True,
    }
    return HandlerOutput(
        world_id=cmd.world_id,
        forward_payload=fwd,
        inverse_payload=inv,
        undoable=True,
        affected_targets=[f"definition:{cmd.definition_id}@v{new_version}"],
        result_data={"definition_id": cmd.definition_id, "definition_version": new_version},
    )


def _handle_set_definition_archival(
    ctx: HandlerContext, cmd: SetDefinitionArchivalCommand
) -> HandlerOutput:
    ctx.repo.get_definition(cmd.world_id, cmd.definition_id, cmd.definition_version)
    prev_status = ctx.repo.get_definition_status(
        cmd.world_id, cmd.definition_id, cmd.definition_version
    )
    fwd = {
        "definition_id": cmd.definition_id,
        "definition_version": cmd.definition_version,
        "is_archived": cmd.is_archived,
        "is_retracted": prev_status.is_retracted,
    }
    inv = {
        "definition_id": cmd.definition_id,
        "definition_version": cmd.definition_version,
        "is_archived": prev_status.is_archived,
        "is_retracted": prev_status.is_retracted,
    }
    _apply_definition_status_payload(ctx, cmd.world_id, fwd)
    return HandlerOutput(
        world_id=cmd.world_id,
        forward_payload=fwd,
        inverse_payload=inv,
        undoable=True,
        affected_targets=[f"definition:{cmd.definition_id}@v{cmd.definition_version}"],
        result_data={"is_archived": cmd.is_archived},
    )


# ============================================================================
# INSTANCES, SINGLETON FUNDAMENTALS, MIGRATIONS & PINNING
# ============================================================================
def _serialize_instance_snapshot(inst: InstanceRecord) -> dict[str, Any]:
    return {
        "instance_id": inst.instance_id,
        "archetype_id": inst.archetype_id,
        "archetype_version": inst.archetype_version,
        "definition_id": inst.definition_id,
        "definition_version": inst.definition_version,
        "is_singleton": inst.is_singleton,
        "name": inst.name,
        "properties": {k: v.model_dump(mode="json") for k, v in inst.properties.items()},
        "geometry": inst.geometry.model_dump(mode="json") if inst.geometry is not None else None,
        "is_deleted": inst.is_deleted,
        "created_event_seq": inst.created_event_seq,
    }


def _apply_instance_snapshot_payload(
    ctx: HandlerContext, world_id: str, payload: dict[str, Any]
) -> None:
    props = {k: ProvenanceValue.model_validate(v) for k, v in payload["properties"].items()}
    is_deleted = bool(payload["is_deleted"])
    geom_raw = payload.get("geometry")
    geom = (
        PlanarGeometry.model_validate(geom_raw) if geom_raw is not None and not is_deleted else None
    )
    _writers.upsert_instance(
        ctx.tx,
        world_id=world_id,
        instance_id=str(payload["instance_id"]),
        archetype_id=str(payload["archetype_id"]),
        archetype_version=int(payload["archetype_version"]),
        definition_id=payload.get("definition_id"),
        definition_version=payload.get("definition_version"),
        is_singleton=bool(payload["is_singleton"]),
        name=str(payload["name"]),
        properties=props,
        is_deleted=is_deleted,
        created_event_seq=int(payload["created_event_seq"]),
        updated_event_seq=ctx.seq,
    )
    _writers.set_instance_geometry(
        ctx.tx,
        world_id=world_id,
        instance_id=str(payload["instance_id"]),
        geometry=geom,
        updated_event_seq=ctx.seq,
    )


def _handle_upsert_singleton_instance(
    ctx: HandlerContext, cmd: UpsertSingletonInstanceCommand
) -> HandlerOutput:
    ctx.repo.get_world(cmd.world_id)
    arch = ctx.repo.get_archetype(cmd.world_id, cmd.archetype_id, cmd.archetype_version)
    if arch.spec.kind != ArchetypeKind.SINGLETON:
        raise ValidationError(
            f"Archetype '{arch.archetype_id}' has kind '{arch.spec.kind.value}', expected 'singleton'"
        )

    existing = ctx.repo.find_singleton_instance(cmd.world_id, arch.archetype_id)
    validated_props = validate_property_map(
        arch.spec.instance_fields,
        cmd.properties,
        existing=existing.properties if existing is not None else None,
        # Singletons support progressive authoring; unauthored fields remain explicitly UNKNOWN
        enforce_required=False,
    )

    if existing is None:
        instance_id = f"singleton_{arch.archetype_id}_{new_id('s')[-8:]}"
        created_seq = ctx.seq
        name = cmd.name.strip() if cmd.name else arch.spec.display_name
        inv = {
            "instance_id": instance_id,
            "archetype_id": arch.archetype_id,
            "archetype_version": arch.archetype_version,
            "definition_id": None,
            "definition_version": None,
            "is_singleton": True,
            "name": name,
            "properties": {k: v.model_dump(mode="json") for k, v in validated_props.items()},
            "geometry": None,
            "is_deleted": True,
            "created_event_seq": created_seq,
        }
    else:
        instance_id = existing.instance_id
        created_seq = existing.created_event_seq
        name = cmd.name.strip() if cmd.name else existing.name
        inv = _serialize_instance_snapshot(existing)

    fwd = {
        "instance_id": instance_id,
        "archetype_id": arch.archetype_id,
        "archetype_version": arch.archetype_version,
        "definition_id": None,
        "definition_version": None,
        "is_singleton": True,
        "name": name,
        "properties": {k: v.model_dump(mode="json") for k, v in validated_props.items()},
        "geometry": None,
        "is_deleted": False,
        "created_event_seq": created_seq,
    }
    _apply_instance_snapshot_payload(ctx, cmd.world_id, fwd)
    return HandlerOutput(
        world_id=cmd.world_id,
        forward_payload=fwd,
        inverse_payload=inv,
        undoable=True,
        affected_targets=[f"instance:{instance_id}", f"singleton:{arch.archetype_id}"],
        result_data={"instance_id": instance_id, "archetype_id": arch.archetype_id},
    )


def _handle_create_instance(ctx: HandlerContext, cmd: CreateInstanceCommand) -> HandlerOutput:
    ctx.repo.get_world(cmd.world_id)

    if cmd.definition_id is not None:
        defn = ctx.repo.get_definition(cmd.world_id, cmd.definition_id, cmd.definition_version)
        arch = ctx.repo.get_archetype(cmd.world_id, defn.archetype_id, defn.archetype_version)
        if arch.spec.kind != ArchetypeKind.ENTITY_PAIR:
            raise ValidationError(
                f"Archetype '{arch.archetype_id}' of kind '{arch.spec.kind.value}' cannot instantiate via Definition"
            )
        if cmd.archetype_id is not None and cmd.archetype_id != arch.archetype_id:
            raise ValidationError(
                f"archetype_id '{cmd.archetype_id}' conflicts with definition's archetype '{arch.archetype_id}'"
            )
        resolved_def_id: str | None = defn.definition_id
        resolved_def_ver: int | None = defn.definition_version
    else:
        if cmd.archetype_id is None:
            raise ValidationError(
                "CreateInstance requires either definition_id (for entity_pair) or archetype_id (for instance_only)"
            )
        arch = ctx.repo.get_archetype(cmd.world_id, cmd.archetype_id, cmd.archetype_version)
        if arch.spec.kind == ArchetypeKind.ENTITY_PAIR:
            raise ValidationError(
                f"Archetype '{arch.archetype_id}' is an 'entity_pair' and requires definition_id"
            )
        if arch.spec.kind == ArchetypeKind.SINGLETON:
            raise ValidationError(
                f"Archetype '{arch.archetype_id}' is a 'singleton'; use UpsertSingletonInstance"
            )
        if arch.spec.kind == ArchetypeKind.STANDALONE_DEFINITION:
            raise ValidationError(
                f"Archetype '{arch.archetype_id}' is 'standalone_definition' and cannot be instantiated"
            )
        resolved_def_id = None
        resolved_def_ver = None

    validate_geometry_against_spec(arch.spec.geometry, cmd.geometry, archetype_id=arch.archetype_id)
    validated_props = validate_property_map(
        arch.spec.instance_fields,
        cmd.properties,
        enforce_required=True,
    )
    _enforce_world_permitted_power_sources(
        ctx, cmd.world_id, arch.spec.instance_fields, validated_props
    )

    instance_id = cmd.instance_id or new_id("inst")
    try:
        ctx.repo.get_instance(cmd.world_id, instance_id, include_deleted=True)
        raise ConflictError(f"Instance '{instance_id}' already exists")
    except NotFoundError:
        pass

    fwd = {
        "instance_id": instance_id,
        "archetype_id": arch.archetype_id,
        "archetype_version": arch.archetype_version,
        "definition_id": resolved_def_id,
        "definition_version": resolved_def_ver,
        "is_singleton": False,
        "name": cmd.name.strip(),
        "properties": {k: v.model_dump(mode="json") for k, v in validated_props.items()},
        "geometry": cmd.geometry.model_dump(mode="json") if cmd.geometry is not None else None,
        "is_deleted": False,
        "created_event_seq": ctx.seq,
    }
    inv = {**fwd, "is_deleted": True, "geometry": None}
    _apply_instance_snapshot_payload(ctx, cmd.world_id, fwd)
    return HandlerOutput(
        world_id=cmd.world_id,
        forward_payload=fwd,
        inverse_payload=inv,
        undoable=True,
        affected_targets=[f"instance:{instance_id}"],
        result_data={"instance_id": instance_id},
    )


def _handle_update_instance(ctx: HandlerContext, cmd: UpdateInstanceCommand) -> HandlerOutput:
    inst = ctx.repo.get_instance(cmd.world_id, cmd.instance_id)
    if inst.is_singleton:
        raise ValidationError("Use UpsertSingletonInstance to update singleton fundamentals")
    arch = ctx.repo.get_archetype(cmd.world_id, inst.archetype_id, inst.archetype_version)

    if cmd.clear_geometry and cmd.geometry is not None:
        raise ValidationError("Cannot set both geometry and clear_geometry=True")
    new_geom = (
        None
        if cmd.clear_geometry
        else (cmd.geometry if cmd.geometry is not None else inst.geometry)
    )
    validate_geometry_against_spec(arch.spec.geometry, new_geom, archetype_id=arch.archetype_id)

    new_props = (
        validate_property_map(
            arch.spec.instance_fields,
            cmd.properties,
            existing=inst.properties,
            enforce_required=True,
        )
        if cmd.properties is not None
        else inst.properties
    )
    _enforce_world_permitted_power_sources(
        ctx, cmd.world_id, arch.spec.instance_fields, new_props
    )
    new_name = cmd.name.strip() if cmd.name is not None else inst.name

    inv = _serialize_instance_snapshot(inst)
    fwd = {
        **inv,
        "name": new_name,
        "properties": {k: v.model_dump(mode="json") for k, v in new_props.items()},
        "geometry": new_geom.model_dump(mode="json") if new_geom is not None else None,
    }
    _apply_instance_snapshot_payload(ctx, cmd.world_id, fwd)
    return HandlerOutput(
        world_id=cmd.world_id,
        forward_payload=fwd,
        inverse_payload=inv,
        undoable=True,
        affected_targets=[f"instance:{inst.instance_id}"],
        result_data={"instance_id": inst.instance_id},
    )


def _handle_delete_instance(ctx: HandlerContext, cmd: DeleteInstanceCommand) -> HandlerOutput:
    inst = ctx.repo.get_instance(cmd.world_id, cmd.instance_id)
    inv = _serialize_instance_snapshot(inst)
    fwd = {**inv, "is_deleted": True, "geometry": None}
    _apply_instance_snapshot_payload(ctx, cmd.world_id, fwd)
    return HandlerOutput(
        world_id=cmd.world_id,
        forward_payload=fwd,
        inverse_payload=inv,
        undoable=True,
        affected_targets=[f"instance:{inst.instance_id}"],
        result_data={"instance_id": inst.instance_id, "is_deleted": True},
    )


def _handle_migrate_instance_definition(
    ctx: HandlerContext, cmd: MigrateInstanceDefinitionCommand
) -> HandlerOutput:
    inst = ctx.repo.get_instance(cmd.world_id, cmd.instance_id)
    if inst.definition_id is None or inst.definition_version is None:
        raise ValidationError(f"Instance '{inst.instance_id}' is not bound to a catalog Definition")

    source_def = ctx.repo.get_definition(cmd.world_id, inst.definition_id, inst.definition_version)
    target_def = ctx.repo.get_definition(
        cmd.world_id, inst.definition_id, cmd.target_definition_version
    )
    validate_same_schema_instance_migration(inst, source_def, target_def)

    inv = _serialize_instance_snapshot(inst)
    fwd = {
        **inv,
        "definition_version": target_def.definition_version,
    }
    _apply_instance_snapshot_payload(ctx, cmd.world_id, fwd)
    return HandlerOutput(
        world_id=cmd.world_id,
        forward_payload=fwd,
        inverse_payload=inv,
        undoable=True,
        affected_targets=[f"instance:{inst.instance_id}"],
        result_data={
            "instance_id": inst.instance_id,
            "from_version": source_def.definition_version,
            "to_version": target_def.definition_version,
        },
    )


def _handle_pin_instance_property(
    ctx: HandlerContext, cmd: PinInstancePropertyCommand
) -> HandlerOutput:
    inst = ctx.repo.get_instance(cmd.world_id, cmd.instance_id)
    arch = ctx.repo.get_archetype(cmd.world_id, inst.archetype_id, inst.archetype_version)
    fields_by_name = {f.name: f for f in arch.spec.instance_fields}
    field = fields_by_name.get(cmd.field_name)
    if field is None:
        raise ValidationError(
            f"Field '{cmd.field_name}' does not exist on archetype '{arch.archetype_id}'"
        )

    coerced = coerce_single_field_value(
        field,
        cmd.pinned_value,
        input_unit=cmd.input_unit,
        allow_authored_on_derived=True,
    )
    if coerced.epistemic_state == EpistemicState.UNKNOWN:
        raise ValidationError(
            "Pinned override value cannot be None/UNKNOWN; use UnpinInstanceProperty"
        )

    current_pv = inst.properties.get(cmd.field_name, ProvenanceValue.unknown(si_unit=field.si_unit))
    pinned_pv = current_pv.pin(coerced.value)

    new_props = dict(inst.properties)
    new_props[cmd.field_name] = pinned_pv
    if inst.is_singleton:
        new_props = reconcile_singleton_astronomy_seasons(arch.spec.instance_fields, new_props)
    else:
        _enforce_world_permitted_power_sources(
            ctx, cmd.world_id, arch.spec.instance_fields, new_props
        )

    inv = _serialize_instance_snapshot(inst)
    fwd = {
        **inv,
        "properties": {k: v.model_dump(mode="json") for k, v in new_props.items()},
    }
    _apply_instance_snapshot_payload(ctx, cmd.world_id, fwd)
    targets = [f"instance:{inst.instance_id}"]
    if inst.is_singleton:
        targets.append(f"singleton:{inst.archetype_id}")
    return HandlerOutput(
        world_id=cmd.world_id,
        forward_payload=fwd,
        inverse_payload=inv,
        undoable=True,
        affected_targets=targets,
        result_data={"instance_id": inst.instance_id, "field_name": cmd.field_name},
    )


def _handle_unpin_instance_property(
    ctx: HandlerContext, cmd: UnpinInstancePropertyCommand
) -> HandlerOutput:
    inst = ctx.repo.get_instance(cmd.world_id, cmd.instance_id)
    arch = ctx.repo.get_archetype(cmd.world_id, inst.archetype_id, inst.archetype_version)
    if cmd.field_name not in inst.properties:
        raise ValidationError(
            f"Field '{cmd.field_name}' not found on instance '{inst.instance_id}'"
        )

    new_props = dict(inst.properties)
    new_props[cmd.field_name] = inst.properties[cmd.field_name].unpin()
    if inst.is_singleton:
        new_props = reconcile_singleton_astronomy_seasons(arch.spec.instance_fields, new_props)

    inv = _serialize_instance_snapshot(inst)
    fwd = {
        **inv,
        "properties": {k: v.model_dump(mode="json") for k, v in new_props.items()},
    }
    _apply_instance_snapshot_payload(ctx, cmd.world_id, fwd)
    targets = [f"instance:{inst.instance_id}"]
    if inst.is_singleton:
        targets.append(f"singleton:{inst.archetype_id}")
    return HandlerOutput(
        world_id=cmd.world_id,
        forward_payload=fwd,
        inverse_payload=inv,
        undoable=True,
        affected_targets=targets,
        result_data={"instance_id": inst.instance_id, "field_name": cmd.field_name},
    )


def _handle_set_derived_instance_property(
    ctx: HandlerContext, cmd: SetDerivedInstancePropertyCommand
) -> HandlerOutput:
    inst = ctx.repo.get_instance(cmd.world_id, cmd.instance_id)
    arch = ctx.repo.get_archetype(cmd.world_id, inst.archetype_id, inst.archetype_version)
    fields_by_name = {f.name: f for f in arch.spec.instance_fields}
    field = fields_by_name.get(cmd.field_name)
    if field is None:
        raise ValidationError(f"Field '{cmd.field_name}' does not exist on '{arch.archetype_id}'")

    if cmd.derived_value is None:
        next_sim = ProvenanceValue.unknown(si_unit=field.si_unit)
    else:
        coerced = coerce_single_field_value(
            field, cmd.derived_value, allow_authored_on_derived=True
        )
        next_sim = ProvenanceValue.derived(
            coerced.value,
            producing_rule_id=cmd.producing_rule_id,
            producing_rule_version=cmd.producing_rule_version,
            si_unit=field.si_unit,
        )

    cur = inst.properties.get(cmd.field_name, ProvenanceValue.unknown(si_unit=field.si_unit))
    if cur.epistemic_state == EpistemicState.PINNED:
        updated_pv = ProvenanceValue.pinned(
            cur.value,
            simulated_value=next_sim.value,
            si_unit=field.si_unit,
            producing_rule_id=cmd.producing_rule_id,
            producing_rule_version=cmd.producing_rule_version,
        )
    else:
        updated_pv = next_sim

    new_props = dict(inst.properties)
    new_props[cmd.field_name] = updated_pv
    fwd = {
        **_serialize_instance_snapshot(inst),
        "properties": {k: v.model_dump(mode="json") for k, v in new_props.items()},
    }
    _apply_instance_snapshot_payload(ctx, cmd.world_id, fwd)
    return HandlerOutput(
        world_id=cmd.world_id,
        forward_payload={
            "instance_id": inst.instance_id,
            "field_name": cmd.field_name,
            "producing_rule_id": cmd.producing_rule_id,
            "producing_rule_version": cmd.producing_rule_version,
        },
        inverse_payload=None,
        undoable=False,
        simulation_mode="stateless_derived",
        affected_targets=[f"instance:{inst.instance_id}"],
        result_data={"instance_id": inst.instance_id, "field_name": cmd.field_name},
    )


# ============================================================================
# RELATIONSHIPS
# ============================================================================
def _serialize_relationship(rel: RelationshipRecord) -> dict[str, Any]:
    return rel.model_dump(mode="json")


def _apply_relationship_payload(
    ctx: HandlerContext, world_id: str, payload: dict[str, Any]
) -> None:
    _writers.upsert_relationship(
        ctx.tx,
        world_id=world_id,
        relationship_id=str(payload["relationship_id"]),
        rel_type=str(payload["rel_type"]),
        source_kind=str(payload["source_kind"]),
        source_id=str(payload["source_id"]),
        target_kind=str(payload["target_kind"]),
        target_id=str(payload["target_id"]),
        properties=dict(payload.get("properties", {})),
        is_deleted=bool(payload["is_deleted"]),
        created_event_seq=int(payload["created_event_seq"]),
        updated_event_seq=ctx.seq,
    )


def _validate_relationship_constraints(
    ctx: HandlerContext, cmd: CreateRelationshipCommand
) -> None:
    if cmd.rel_type == "parent_of":
        if cmd.source_kind == cmd.target_kind and cmd.source_id == cmd.target_id:
            raise ValidationError(
                f"Invalid 'parent_of' relationship: '{cmd.source_id}' cannot be parent of itself"
            )
        # Check directed cycle: would adding source_id -> target_id create a cycle?
        children_by_parent: dict[str, set[str]] = {}
        for rel in ctx.repo.list_relationships(cmd.world_id):
            if rel.rel_type == "parent_of":
                children_by_parent.setdefault(rel.source_id, set()).add(rel.target_id)
        visited: set[str] = set()
        stack = [cmd.target_id]
        while stack:
            cur = stack.pop()
            if cur == cmd.source_id:
                raise ValidationError(
                    f"Kinship 'parent_of' cycle detected between '{cmd.source_id}' and '{cmd.target_id}'"
                )
            if cur not in visited:
                visited.add(cur)
                stack.extend(children_by_parent.get(cur, ()))

    src_inst: InstanceRecord | None = None
    tgt_inst: InstanceRecord | None = None
    if cmd.source_kind == "instance":
        try:
            src_inst = ctx.repo.get_instance(cmd.world_id, cmd.source_id)
        except NotFoundError:
            src_inst = None
    if cmd.target_kind == "instance":
        try:
            tgt_inst = ctx.repo.get_instance(cmd.world_id, cmd.target_id)
        except NotFoundError:
            tgt_inst = None

    if src_inst is not None:
        src_arch = ctx.repo.get_archetype(
            cmd.world_id, src_inst.archetype_id, src_inst.archetype_version
        )
        if (
            src_arch.spec.allowed_relationships
            and cmd.rel_type not in src_arch.spec.allowed_relationships
        ):
            raise ValidationError(
                f"Relationship '{cmd.rel_type}' is not in allowed_relationships "
                f"{src_arch.spec.allowed_relationships} of archetype '{src_arch.archetype_id}'"
            )

    if cmd.rel_type in SETTLEMENT_RELATIONSHIP_ROLE_CONTRACTS:
        expected_src_role, expected_tgt_role = SETTLEMENT_RELATIONSHIP_ROLE_CONTRACTS[cmd.rel_type]
        if cmd.source_kind != "instance" or cmd.target_kind != "instance":
            raise ValidationError(
                f"Relationship '{cmd.rel_type}' requires instance -> instance endpoints"
            )
        if src_inst is not None:
            src_arch = ctx.repo.get_archetype(
                cmd.world_id, src_inst.archetype_id, src_inst.archetype_version
            )
            if expected_src_role not in src_arch.spec.roles:
                raise ValidationError(
                    f"Relationship '{cmd.rel_type}' requires source archetype role "
                    f"'{expected_src_role.value}', but '{src_arch.archetype_id}' has "
                    f"{[r.value for r in src_arch.spec.roles]}"
                )
        if tgt_inst is not None:
            tgt_arch = ctx.repo.get_archetype(
                cmd.world_id, tgt_inst.archetype_id, tgt_inst.archetype_version
            )
            if expected_tgt_role not in tgt_arch.spec.roles:
                raise ValidationError(
                    f"Relationship '{cmd.rel_type}' requires target archetype role "
                    f"'{expected_tgt_role.value}', but '{tgt_arch.archetype_id}' has "
                    f"{[r.value for r in tgt_arch.spec.roles]}"
                )


def _handle_create_relationship(
    ctx: HandlerContext, cmd: CreateRelationshipCommand
) -> HandlerOutput:
    ctx.repo.get_world(cmd.world_id)
    _validate_relationship_constraints(ctx, cmd)
    rel_id = cmd.relationship_id or new_id("rel")
    fwd = {
        "world_id": cmd.world_id,
        "relationship_id": rel_id,
        "rel_type": cmd.rel_type,
        "source_kind": cmd.source_kind,
        "source_id": cmd.source_id,
        "target_kind": cmd.target_kind,
        "target_id": cmd.target_id,
        "properties": cmd.properties,
        "is_deleted": False,
        "created_event_seq": ctx.seq,
        "updated_event_seq": ctx.seq,
    }
    inv = {**fwd, "is_deleted": True}
    _apply_relationship_payload(ctx, cmd.world_id, fwd)
    return HandlerOutput(
        world_id=cmd.world_id,
        forward_payload=fwd,
        inverse_payload=inv,
        undoable=True,
        affected_targets=[f"relationship:{rel_id}"],
        result_data={"relationship_id": rel_id},
    )


def _handle_delete_relationship(
    ctx: HandlerContext, cmd: DeleteRelationshipCommand
) -> HandlerOutput:
    rel = ctx.repo.get_relationship(cmd.world_id, cmd.relationship_id)
    inv = _serialize_relationship(rel)
    fwd = {**inv, "is_deleted": True}
    _apply_relationship_payload(ctx, cmd.world_id, fwd)
    return HandlerOutput(
        world_id=cmd.world_id,
        forward_payload=fwd,
        inverse_payload=inv,
        undoable=True,
        affected_targets=[f"relationship:{rel.relationship_id}"],
        result_data={"relationship_id": rel.relationship_id, "is_deleted": True},
    )


def register_entity_handlers(bus: CommandBus) -> None:
    bus.register_handler(
        "CreateDefinition", _handle_create_definition, applier=_apply_definition_status_payload
    )
    bus.register_handler(
        "UpdateDefinition", _handle_update_definition, applier=_apply_definition_status_payload
    )
    bus.register_handler(
        "SetDefinitionArchival",
        _handle_set_definition_archival,
        applier=_apply_definition_status_payload,
    )
    bus.register_handler(
        "UpsertSingletonInstance",
        _handle_upsert_singleton_instance,
        applier=_apply_instance_snapshot_payload,
    )
    bus.register_handler(
        "CreateInstance", _handle_create_instance, applier=_apply_instance_snapshot_payload
    )
    bus.register_handler(
        "UpdateInstance", _handle_update_instance, applier=_apply_instance_snapshot_payload
    )
    bus.register_handler(
        "DeleteInstance", _handle_delete_instance, applier=_apply_instance_snapshot_payload
    )
    bus.register_handler(
        "MigrateInstanceDefinition",
        _handle_migrate_instance_definition,
        applier=_apply_instance_snapshot_payload,
    )
    bus.register_handler(
        "PinInstanceProperty",
        _handle_pin_instance_property,
        applier=_apply_instance_snapshot_payload,
    )
    bus.register_handler(
        "UnpinInstanceProperty",
        _handle_unpin_instance_property,
        applier=_apply_instance_snapshot_payload,
    )
    bus.register_handler("SetDerivedInstanceProperty", _handle_set_derived_instance_property)
    bus.register_handler(
        "CreateRelationship", _handle_create_relationship, applier=_apply_relationship_payload
    )
    bus.register_handler(
        "DeleteRelationship", _handle_delete_relationship, applier=_apply_relationship_payload
    )
