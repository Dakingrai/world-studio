"""Archetype registration command handler (YAML/JSON -> immutable SQLite record)."""

from __future__ import annotations

import world_studio.persistence._writers as _writers
from world_studio.core.commands.bus import CommandBus, HandlerContext, HandlerOutput
from world_studio.core.commands.models import RegisterArchetypeCommand
from world_studio.core.errors import DuplicateArchetypeVersionError, ValidationError
from world_studio.schemas_entities.archetype_loader import (
    load_archetype_from_file,
    parse_archetype_yaml,
)


def _handle_register_archetype(ctx: HandlerContext, cmd: RegisterArchetypeCommand) -> HandlerOutput:
    ctx.repo.get_world(cmd.world_id)
    if (cmd.yaml_content is None) == (cmd.yaml_path is None):
        raise ValidationError("Provide exactly one of yaml_content or yaml_path")

    source_filename: str | None
    if cmd.yaml_path is not None:
        spec, spec_dict, spec_sha256, inferred_filename = load_archetype_from_file(cmd.yaml_path)
        source_filename = cmd.source_filename or inferred_filename
    else:
        assert cmd.yaml_content is not None
        spec, spec_dict, spec_sha256 = parse_archetype_yaml(cmd.yaml_content)
        source_filename = cmd.source_filename

    existing_versions = ctx.repo.list_archetype_versions(cmd.world_id, spec.archetype_id)
    for existing in existing_versions:
        if existing.spec_sha256 == spec_sha256:
            raise DuplicateArchetypeVersionError(
                f"Archetype '{spec.archetype_id}' already has an identical registered specification "
                f"at v{existing.archetype_version} (sha256={spec_sha256})"
            )

    next_version = existing_versions[-1].archetype_version + 1 if existing_versions else 1

    _writers.insert_registered_archetype(
        ctx.tx,
        world_id=cmd.world_id,
        archetype_id=spec.archetype_id,
        archetype_version=next_version,
        kind=spec.kind.value,
        display_name=spec.display_name,
        description=spec.description,
        spec_dict=spec_dict,
        spec_sha256=spec_sha256,
        source_filename=source_filename,
        registered_event_seq=ctx.seq,
        registered_at=ctx.timestamp,
    )

    payload = {
        "archetype_id": spec.archetype_id,
        "archetype_version": next_version,
        "kind": spec.kind.value,
        "spec": spec_dict,
        "spec_sha256": spec_sha256,
        "source_filename": source_filename,
    }
    return HandlerOutput(
        world_id=cmd.world_id,
        forward_payload=payload,
        inverse_payload=None,
        undoable=False,
        affected_targets=[f"archetype:{spec.archetype_id}@v{next_version}"],
        result_data={
            "archetype_id": spec.archetype_id,
            "archetype_version": next_version,
            "spec_sha256": spec_sha256,
        },
    )


def register_archetype_handlers(bus: CommandBus) -> None:
    bus.register_handler("RegisterArchetype", _handle_register_archetype)
