"""Atomic batch command handler enabling single-click undo/redo for multi-entity proposals."""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError as PydanticValidationError

from world_studio.core.commands.bus import CommandBus, HandlerContext, HandlerOutput
from world_studio.core.commands.models import (
    ActivateChunksCommand,
    BaseCommand,
    CreateDefinitionCommand,
    CreateInstanceCommand,
    CreateRelationshipCommand,
    ExecuteCommandBatchCommand,
    RasterPatchCommand,
    UpdateDefinitionCommand,
    UpdateInstanceCommand,
    UpsertNoteCommand,
    UpsertSingletonInstanceCommand,
)
from world_studio.core.errors import ValidationError

_STEP_COMMAND_MODELS: dict[str, type[BaseCommand]] = {
    "CreateDefinition": CreateDefinitionCommand,
    "UpdateDefinition": UpdateDefinitionCommand,
    "CreateInstance": CreateInstanceCommand,
    "UpdateInstance": UpdateInstanceCommand,
    "UpsertSingletonInstance": UpsertSingletonInstanceCommand,
    "CreateRelationship": CreateRelationshipCommand,
    "UpsertNote": UpsertNoteCommand,
    "ActivateChunks": ActivateChunksCommand,
    "RasterPatch": RasterPatchCommand,
}

_REF_PREFIX = "$ref:"


def _resolve_refs(value: Any, ref_map: dict[str, str]) -> Any:
    """Recursively resolve '$ref:<key>' placeholders inside step payloads."""
    if isinstance(value, str) and value.startswith(_REF_PREFIX):
        key = value[len(_REF_PREFIX) :]
        if key not in ref_map:
            raise ValidationError(
                f"Batch step references unknown placeholder '{value}'. "
                f"Available refs: {sorted(ref_map.keys())}"
            )
        return ref_map[key]
    if isinstance(value, list):
        return [_resolve_refs(item, ref_map) for item in value]
    if isinstance(value, dict):
        return {k: _resolve_refs(v, ref_map) for k, v in value.items()}
    return value


def _extract_primary_id(result_data: dict[str, Any]) -> str | None:
    for key in ("instance_id", "definition_id", "relationship_id", "note_id"):
        val = result_data.get(key)
        if isinstance(val, str) and val:
            return val
    return None


def register_batch_handlers(bus: CommandBus) -> None:
    def _apply_batch_payload(
        ctx: HandlerContext, world_id: str, payload: dict[str, Any]
    ) -> None:
        for step in payload.get("steps", []):
            cmd_type = str(step["command_type"])
            step_payload = dict(step["payload"])
            applier = bus.get_applier(cmd_type)
            applier(ctx, world_id, step_payload)

    def _handle_execute_command_batch(
        ctx: HandlerContext, cmd: ExecuteCommandBatchCommand
    ) -> HandlerOutput:
        ctx.repo.get_world(cmd.world_id)
        ref_map: dict[str, str] = {}
        forward_steps: list[dict[str, Any]] = []
        inverse_steps: list[dict[str, Any]] = []
        affected_targets: list[str] = []
        step_results: list[dict[str, Any]] = []

        for idx, step in enumerate(cmd.steps):
            model_cls = _STEP_COMMAND_MODELS.get(step.command_type)
            if model_cls is None:
                raise ValidationError(
                    f"Command type '{step.command_type}' is not allowed inside ExecuteCommandBatch"
                )

            resolved_payload = _resolve_refs(dict(step.payload), ref_map)
            resolved_payload["world_id"] = cmd.world_id
            resolved_payload["actor_kind"] = cmd.actor_kind
            resolved_payload["command_type"] = step.command_type

            try:
                sub_cmd = model_cls.model_validate(resolved_payload)
            except PydanticValidationError as exc:
                raise ValidationError(
                    f"Batch step {idx + 1} ({step.command_type}) failed validation: {exc}"
                ) from exc

            handler = bus.get_handler(sub_cmd.command_type)
            out = handler(ctx, sub_cmd)

            if not out.undoable or out.inverse_payload is None:
                raise ValidationError(
                    f"Batch step {idx + 1} ({step.command_type}) is not undoable"
                )

            forward_steps.append(
                {
                    "command_type": sub_cmd.command_type,
                    "payload": out.forward_payload,
                }
            )
            inverse_steps.append(
                {
                    "command_type": sub_cmd.command_type,
                    "payload": out.inverse_payload,
                }
            )
            affected_targets.extend(out.affected_targets)

            primary_id = _extract_primary_id(out.result_data)
            if step.ref:
                if step.ref in ref_map:
                    raise ValidationError(f"Duplicate batch step ref '{step.ref}'")
                if primary_id is None:
                    raise ValidationError(
                        f"Batch step {idx + 1} ({step.command_type}) produced no ID for ref '{step.ref}'"
                    )
                ref_map[step.ref] = primary_id

            step_results.append(
                {
                    "ref": step.ref,
                    "command_type": sub_cmd.command_type,
                    "data": out.result_data,
                }
            )

        fwd = {"label": cmd.label, "steps": forward_steps}
        inv = {"label": cmd.label, "steps": list(reversed(inverse_steps))}
        return HandlerOutput(
            world_id=cmd.world_id,
            forward_payload=fwd,
            inverse_payload=inv,
            undoable=True,
            affected_targets=sorted(set(affected_targets)),
            result_data={
                "label": cmd.label,
                "step_count": len(step_results),
                "steps": step_results,
                "refs": ref_map,
            },
        )

    bus.register_handler(
        "ExecuteCommandBatch",
        _handle_execute_command_batch,
        applier=_apply_batch_payload,
    )
