"""Simulation configuration and metadata-only recalculation event handlers."""

from __future__ import annotations

from typing import Any

import world_studio.persistence._writers as _writers
from world_studio.core.commands.bus import CommandBus, HandlerContext, HandlerOutput
from world_studio.core.commands.models import (
    RecordSimulationEventCommand,
    UpdateRuleConfigCommand,
)


def _apply_rule_config_payload(ctx: HandlerContext, world_id: str, payload: dict[str, Any]) -> None:
    _writers.upsert_rule_config(
        ctx.tx,
        world_id=world_id,
        rule_id=str(payload["rule_id"]),
        rule_version=str(payload["rule_version"]),
        enabled=bool(payload["enabled"]),
        parameters={str(k): float(v) for k, v in payload["parameters"].items()},
        updated_event_seq=ctx.seq,
    )


def _handle_update_rule_config(ctx: HandlerContext, cmd: UpdateRuleConfigCommand) -> HandlerOutput:
    ctx.repo.get_world(cmd.world_id)
    existing = {rc.rule_id: rc for rc in ctx.repo.list_rule_configs(cmd.world_id)}.get(cmd.rule_id)
    fwd = {
        "rule_id": cmd.rule_id,
        "rule_version": cmd.rule_version,
        "enabled": cmd.enabled,
        "parameters": dict(sorted(cmd.parameters.items())),
    }
    inv = (
        {
            "rule_id": existing.rule_id,
            "rule_version": existing.rule_version,
            "enabled": existing.enabled,
            "parameters": existing.parameters,
        }
        if existing is not None
        else {**fwd, "enabled": False, "parameters": {}}
    )
    _apply_rule_config_payload(ctx, cmd.world_id, fwd)
    return HandlerOutput(
        world_id=cmd.world_id,
        forward_payload=fwd,
        inverse_payload=inv,
        undoable=True,
        affected_targets=[f"rule:{cmd.rule_id}"],
        result_data={"rule_id": cmd.rule_id},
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
