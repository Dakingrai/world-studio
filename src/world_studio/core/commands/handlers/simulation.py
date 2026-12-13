"""Simulation configuration and metadata-only recalculation event handlers."""

from __future__ import annotations

from typing import Any

import world_studio.persistence._writers as _writers
from world_studio.core.commands.bus import CommandBus, HandlerContext, HandlerOutput
from world_studio.core.commands.models import (
    RecordSimulationEventCommand,
    UpdateRuleConfigCommand,
)
from world_studio.schemas_entities.validator import (
    normalize_untyped_rule_parameters,
    validate_rule_parameters,
)


def _apply_rule_config_payload(ctx: HandlerContext, world_id: str, payload: dict[str, Any]) -> None:
    if not payload.get("exists", True):
        _writers.delete_rule_config(ctx.tx, world_id=world_id, rule_id=str(payload["rule_id"]))
        return
    params = normalize_untyped_rule_parameters(dict(payload["parameters"]))
    _writers.upsert_rule_config(
        ctx.tx,
        world_id=world_id,
        rule_id=str(payload["rule_id"]),
        rule_version=str(payload["rule_version"]),
        enabled=bool(payload["enabled"]),
        parameters=params,
        updated_event_seq=ctx.seq,
    )


def _handle_update_rule_config(ctx: HandlerContext, cmd: UpdateRuleConfigCommand) -> HandlerOutput:
    ctx.repo.get_world(cmd.world_id)
    existing = {rc.rule_id: rc for rc in ctx.repo.list_rule_configs(cmd.world_id)}.get(cmd.rule_id)
    prev_params = dict(existing.parameters) if existing is not None else None

    if cmd.parameter_specs is not None:
        validated_params = validate_rule_parameters(
            cmd.parameter_specs, cmd.parameters, existing=prev_params
        )
    else:
        validated_params = normalize_untyped_rule_parameters(cmd.parameters, existing=prev_params)

    fwd: dict[str, Any] = {
        "exists": True,
        "rule_id": cmd.rule_id,
        "rule_version": cmd.rule_version,
        "enabled": cmd.enabled,
        "parameters": validated_params,
    }
    inv: dict[str, Any] = (
        {
            "exists": True,
            "rule_id": existing.rule_id,
            "rule_version": existing.rule_version,
            "enabled": existing.enabled,
            "parameters": dict(existing.parameters),
        }
        if existing is not None
        else {"exists": False, "rule_id": cmd.rule_id}
    )
    _apply_rule_config_payload(ctx, cmd.world_id, fwd)
    return HandlerOutput(
        world_id=cmd.world_id,
        forward_payload=fwd,
        inverse_payload=inv,
        undoable=True,
        affected_targets=[f"rule:{cmd.rule_id}"],
        result_data={"rule_id": cmd.rule_id, "parameters": validated_params},
    )


def _handle_record_simulation_event(
    ctx: HandlerContext, cmd: RecordSimulationEventCommand
) -> HandlerOutput:
    ctx.repo.get_world(cmd.world_id)
    snap_dict = cmd.rule_snapshot.model_dump(mode="json")
    payload = {
        "rule_id": cmd.rule_snapshot.rule_id,
        "rule_version": cmd.rule_snapshot.rule_version,
        "params_sha256": cmd.rule_snapshot.params_sha256,
        "touched_chunks": [[int(cx), int(cy)] for cx, cy in cmd.touched_chunks],
        "output_sha256": cmd.output_sha256,
    }
    return HandlerOutput(
        world_id=cmd.world_id,
        forward_payload=payload,
        inverse_payload=None,
        undoable=False,
        simulation_mode=cmd.simulation_mode,
        affected_targets=list(cmd.affected_targets),
        rule_snapshot=snap_dict,
        result_data={"rule_id": cmd.rule_snapshot.rule_id, "output_sha256": cmd.output_sha256},
    )


def register_simulation_handlers(bus: CommandBus) -> None:
    bus.register_handler(
        "UpdateRuleConfig", _handle_update_rule_config, applier=_apply_rule_config_payload
    )
    bus.register_handler("RecordSimulationEvent", _handle_record_simulation_event)
