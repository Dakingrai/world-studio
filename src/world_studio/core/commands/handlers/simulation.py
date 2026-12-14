"""Simulation configuration and metadata-only recalculation event handlers."""

from __future__ import annotations

from typing import Any

import world_studio.persistence._writers as _writers
from world_studio.core.commands.bus import CommandBus, HandlerContext, HandlerOutput
from world_studio.core.commands.models import (
    ApplyDerivedSimulationCommand,
    ApplyStatefulTickCommand,
    RecordSimulationEventCommand,
    UpdateRuleConfigCommand,
)
from world_studio.core.types import EpistemicState, ProvenanceValue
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


def _handle_apply_derived_simulation(
    ctx: HandlerContext, cmd: ApplyDerivedSimulationCommand
) -> HandlerOutput:
    ctx.repo.get_world(cmd.world_id)
    rule_id = cmd.rule_snapshot.rule_id
    rule_version = cmd.rule_snapshot.rule_version
    params_sha = cmd.rule_snapshot.params_sha256

    existing_layers = {ly.layer_id: ly for ly in ctx.repo.list_raster_layers(cmd.world_id)}
    for dly in cmd.derived_layers:
        prev_ly = existing_layers.get(dly.layer_id)
        created_seq = prev_ly.created_event_seq if prev_ly is not None else ctx.seq
        _writers.upsert_raster_layer(
            ctx.tx,
            world_id=cmd.world_id,
            layer_id=dly.layer_id,
            name=dly.name,
            kind="derived",
            cell_size_m=dly.cell_size_m,
            si_unit=dly.si_unit,
            value_min=dly.value_min,
            value_max=dly.value_max,
            producing_rule_id=rule_id,
            producing_rule_version=rule_version,
            target_definition_id=dly.target_definition_id,
            target_definition_version=dly.target_definition_version,
            created_event_seq=created_seq,
        )

    for prune_id in cmd.prune_layer_ids:
        _writers.prune_unpinned_derived_layer(ctx.tx, world_id=cmd.world_id, layer_id=prune_id)

    touched_set: set[tuple[int, int]] = set()
    targets: list[str] = []
    seen_targets: set[str] = set()

    for ch in cmd.chunk_outputs:
        _writers.upsert_derived_raster_cache(
            ctx.tx,
            world_id=cmd.world_id,
            layer_id=ch.layer_id,
            cx=ch.cx,
            cy=ch.cy,
            cells_per_side=ch.cells_per_side,
            blob_sha256=ch.blob_sha256,
            data=ch.compressed_wsr1,
            is_dirty=False,
            rule_id=rule_id,
            rule_version=rule_version,
            params_hash=params_sha,
            computed_at_event_seq=ctx.seq,
        )
        touched_set.add((ch.cx, ch.cy))
        t_key = f"derived_layer:{ch.layer_id}:{ch.cx}:{ch.cy}"
        if t_key not in seen_targets:
            seen_targets.add(t_key)
            targets.append(t_key)

    for prop_upd in cmd.instance_property_updates:
        inst = ctx.repo.get_instance(cmd.world_id, prop_upd.instance_id)
        props = dict(inst.properties)
        prev_pv = props.get(prop_upd.field_name, ProvenanceValue.unknown())
        if prev_pv.epistemic_state == EpistemicState.PINNED:
            props[prop_upd.field_name] = ProvenanceValue.pinned(
                prev_pv.value,
                si_unit=prev_pv.si_unit,
                simulated_value=prop_upd.derived_value,
            )
        elif prop_upd.derived_value is None:
            props[prop_upd.field_name] = ProvenanceValue.unknown(si_unit=prev_pv.si_unit)
        else:
            props[prop_upd.field_name] = ProvenanceValue.derived(
                prop_upd.derived_value,
                si_unit=prev_pv.si_unit,
                producing_rule_id=rule_id,
                producing_rule_version=rule_version,
            )
        _writers.upsert_instance(
            ctx.tx,
            world_id=cmd.world_id,
            instance_id=inst.instance_id,
            archetype_id=inst.archetype_id,
            archetype_version=inst.archetype_version,
            definition_id=inst.definition_id,
            definition_version=inst.definition_version,
            is_singleton=inst.is_singleton,
            name=inst.name,
            properties=props,
            is_deleted=inst.is_deleted,
            created_event_seq=inst.created_event_seq,
            updated_event_seq=inst.updated_event_seq,
        )
        t_key = f"derived_prop:{inst.instance_id}:{prop_upd.field_name}"
        if t_key not in seen_targets:
            seen_targets.add(t_key)
            targets.append(t_key)

    if cmd.replace_warnings:
        _writers.delete_consistency_warnings_for_rule(
            ctx.tx, world_id=cmd.world_id, rule_id=rule_id
        )
    for w in cmd.warnings:
        _writers.upsert_consistency_warning(
            ctx.tx,
            world_id=cmd.world_id,
            warning_id=w.warning_id,
            rule_id=rule_id,
            severity=w.severity,
            target_kind=w.target_kind,
            target_id=w.target_id,
            x_m=w.x_m,
            y_m=w.y_m,
            code=w.code,
            message=w.message,
            details=w.details,
            computed_at_event_seq=ctx.seq,
        )

    touched_sorted = [[cx, cy] for cx, cy in sorted(touched_set)]
    snap_dict = cmd.rule_snapshot.model_dump(mode="json")
    # Metadata-only forward_payload (zero raster blob bytes stored in events!)
    metadata_payload: dict[str, Any] = {
        "rule_id": rule_id,
        "rule_version": rule_version,
        "params_sha256": params_sha,
        "touched_chunks": touched_sorted,
        "warning_count": len(cmd.warnings),
        "output_sha256": cmd.output_sha256,
    }
    return HandlerOutput(
        world_id=cmd.world_id,
        forward_payload=metadata_payload,
        inverse_payload=None,
        undoable=False,
        simulation_mode="stateless_derived",
        affected_targets=targets,
        rule_snapshot=snap_dict,
        result_data=metadata_payload,
    )


def _handle_apply_stateful_tick(
    ctx: HandlerContext, cmd: ApplyStatefulTickCommand
) -> HandlerOutput:
    ctx.repo.get_world(cmd.world_id)
    prev_clock = ctx.repo.get_world_clock(cmd.world_id)

    _writers.upsert_world_clock(
        ctx.tx,
        world_id=cmd.world_id,
        current_tick=cmd.next_tick,
        seconds_per_tick=prev_clock.seconds_per_tick,
        is_paused=prev_clock.is_paused,
        prng_seed=prev_clock.prng_seed,
        prng_step_counter=cmd.next_prng_step_counter,
        scheduled_events=prev_clock.scheduled_events,
        updated_event_seq=ctx.seq,
        auto_snapshot_interval_ticks=prev_clock.auto_snapshot_interval_ticks,
        auto_snapshot_keep_recent=prev_clock.auto_snapshot_keep_recent,
        auto_snapshot_keep_one_per_season=prev_clock.auto_snapshot_keep_one_per_season,
    )

    targets: list[str] = ["clock"]
    seen_targets: set[str] = {"clock"}

    if cmd.derived_layers and cmd.derived_rule_id and cmd.derived_rule_version:
        existing_layers = {ly.layer_id: ly for ly in ctx.repo.list_raster_layers(cmd.world_id)}
        for dly in cmd.derived_layers:
            prev_ly = existing_layers.get(dly.layer_id)
            created_seq = prev_ly.created_event_seq if prev_ly is not None else ctx.seq
            _writers.upsert_raster_layer(
                ctx.tx,
                world_id=cmd.world_id,
                layer_id=dly.layer_id,
                name=dly.name,
                kind="derived",
                cell_size_m=dly.cell_size_m,
                si_unit=dly.si_unit,
                value_min=dly.value_min,
                value_max=dly.value_max,
                producing_rule_id=cmd.derived_rule_id,
                producing_rule_version=cmd.derived_rule_version,
                target_definition_id=dly.target_definition_id,
                target_definition_version=dly.target_definition_version,
                created_event_seq=created_seq,
            )

    for ch in cmd.derived_chunk_outputs:
        _writers.upsert_derived_raster_cache(
            ctx.tx,
            world_id=cmd.world_id,
            layer_id=ch.layer_id,
            cx=ch.cx,
            cy=ch.cy,
            cells_per_side=ch.cells_per_side,
            blob_sha256=ch.blob_sha256,
            data=ch.compressed_wsr1,
            is_dirty=False,
            rule_id=cmd.derived_rule_id,
            rule_version=cmd.derived_rule_version,
            params_hash=cmd.derived_params_sha256,
            computed_at_event_seq=ctx.seq,
        )

    mutated_summary: list[dict[str, Any]] = []
    for mut in cmd.instance_mutations:
        inst = ctx.repo.get_instance(cmd.world_id, mut.instance_id)
        _writers.upsert_instance(
            ctx.tx,
            world_id=cmd.world_id,
            instance_id=inst.instance_id,
            archetype_id=inst.archetype_id,
            archetype_version=inst.archetype_version,
            definition_id=inst.definition_id,
            definition_version=inst.definition_version,
            is_singleton=inst.is_singleton,
            name=inst.name,
            properties=dict(mut.properties),
            is_deleted=inst.is_deleted,
            created_event_seq=inst.created_event_seq,
            updated_event_seq=ctx.seq,
        )
        t_key = f"instance:{inst.instance_id}"
        if t_key not in seen_targets:
            seen_targets.add(t_key)
            targets.append(t_key)
        mutated_summary.append(
            {
                "instance_id": inst.instance_id,
                "archetype_id": inst.archetype_id,
            }
        )

    warning_count = 0
    for batch in cmd.warning_batches:
        if batch.replace_for_rule:
            _writers.delete_consistency_warnings_for_rule(
                ctx.tx, world_id=cmd.world_id, rule_id=batch.rule_id
            )
        for w in batch.warnings:
            _writers.upsert_consistency_warning(
                ctx.tx,
                world_id=cmd.world_id,
                warning_id=w.warning_id,
                rule_id=batch.rule_id,
                severity=w.severity,
                target_kind=w.target_kind,
                target_id=w.target_id,
                x_m=w.x_m,
                y_m=w.y_m,
                code=w.code,
                message=w.message,
                details=w.details,
                computed_at_event_seq=ctx.seq,
            )
            warning_count += 1

    rule_snaps_json = [rs.model_dump(mode="json") for rs in cmd.rule_snapshots]
    primary_snap = rule_snaps_json[0] if len(rule_snaps_json) == 1 else None
    payload: dict[str, Any] = {
        "previous_tick": prev_clock.current_tick,
        "current_tick": cmd.next_tick,
        "mutated_instances": mutated_summary,
        "proposal_outcomes": cmd.proposal_outcomes,
        "rule_snapshots": rule_snaps_json,
        "warning_count": warning_count,
    }
    return HandlerOutput(
        world_id=cmd.world_id,
        forward_payload=payload,
        inverse_payload=None,
        undoable=False,
        simulation_mode="stateful_tick",
        affected_targets=targets,
        rule_snapshot=primary_snap,
        result_data={
            "current_tick": cmd.next_tick,
            "mutated_instance_count": len(mutated_summary),
            "proposal_count": len(cmd.proposal_outcomes),
        },
    )


def register_simulation_handlers(bus: CommandBus) -> None:
    bus.register_handler(
        "UpdateRuleConfig", _handle_update_rule_config, applier=_apply_rule_config_payload
    )
    bus.register_handler("RecordSimulationEvent", _handle_record_simulation_event)
    bus.register_handler("ApplyDerivedSimulation", _handle_apply_derived_simulation)
    bus.register_handler("ApplyStatefulTick", _handle_apply_stateful_tick)
