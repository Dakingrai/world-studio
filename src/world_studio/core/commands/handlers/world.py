"""World lifecycle and WorldClock command handlers."""

from __future__ import annotations

from typing import Any

import world_studio.persistence._writers as _writers
from world_studio.core.commands.bus import CommandBus, HandlerContext, HandlerOutput
from world_studio.core.commands.models import (
    ConfigureClockCommand,
    CreateWorldCommand,
    StepClockCommand,
)
from world_studio.core.errors import ConflictError, ValidationError
from world_studio.core.types import new_id

_VALID_CHUNK_SIZES = {64.0, 128.0, 256.0, 512.0}


def _handle_create_world(ctx: HandlerContext, cmd: CreateWorldCommand) -> HandlerOutput:
    if cmd.chunk_size_m not in _VALID_CHUNK_SIZES:
        raise ValidationError(
            f"chunk_size_m must be one of {sorted(_VALID_CHUNK_SIZES)}, got {cmd.chunk_size_m}"
        )
    world_id = cmd.world_id or new_id("world")
    existing = [w.world_id for w in ctx.repo.list_worlds()]
    if world_id in existing:
        raise ConflictError(f"World '{world_id}' already exists")

    _writers.insert_world(
        ctx.tx,
        world_id=world_id,
        name=cmd.name.strip(),
        description=cmd.description,
        chunk_size_m=cmd.chunk_size_m,
        prng_seed=cmd.prng_seed,
        parent_world_id=None,
        branched_from_event_seq=None,
        branched_from_snapshot_id=None,
        timestamp=ctx.timestamp,
    )
    _writers.upsert_world_clock(
        ctx.tx,
        world_id=world_id,
        current_tick=0,
        seconds_per_tick=cmd.seconds_per_tick,
        is_paused=True,
        prng_seed=cmd.prng_seed,
        prng_step_counter=0,
        scheduled_events=[],
        updated_event_seq=ctx.seq,
    )

    payload = {
        "world_id": world_id,
        "name": cmd.name.strip(),
        "description": cmd.description,
        "chunk_size_m": cmd.chunk_size_m,
        "prng_seed": cmd.prng_seed,
        "seconds_per_tick": cmd.seconds_per_tick,
    }
    return HandlerOutput(
        world_id=world_id,
        forward_payload=payload,
        inverse_payload=None,
        undoable=False,
        affected_targets=[f"world:{world_id}"],
        result_data={"world_id": world_id},
    )


def _apply_clock_payload(ctx: HandlerContext, world_id: str, payload: dict[str, Any]) -> None:
    _writers.upsert_world_clock(
        ctx.tx,
        world_id=world_id,
        current_tick=int(payload["current_tick"]),
        seconds_per_tick=float(payload["seconds_per_tick"]),
        is_paused=bool(payload["is_paused"]),
        prng_seed=int(payload["prng_seed"]),
        prng_step_counter=int(payload["prng_step_counter"]),
        scheduled_events=list(payload.get("scheduled_events", [])),
        updated_event_seq=ctx.seq,
        auto_snapshot_interval_ticks=payload.get("auto_snapshot_interval_ticks"),
        auto_snapshot_keep_recent=int(payload.get("auto_snapshot_keep_recent", 10)),
        auto_snapshot_keep_one_per_season=bool(
            payload.get("auto_snapshot_keep_one_per_season", True)
        ),
    )


def _handle_step_clock(ctx: HandlerContext, cmd: StepClockCommand) -> HandlerOutput:
    ctx.repo.get_world(cmd.world_id)
    prev = ctx.repo.get_world_clock(cmd.world_id)
    new_tick = prev.current_tick + cmd.ticks
    prev_payload = prev.model_dump(mode="json")
    next_payload = {
        **prev_payload,
        "current_tick": new_tick,
        "prng_step_counter": prev.prng_step_counter + cmd.ticks,
    }
    _apply_clock_payload(ctx, cmd.world_id, next_payload)
    return HandlerOutput(
        world_id=cmd.world_id,
        forward_payload=next_payload,
        inverse_payload=prev_payload,
        undoable=True,
        affected_targets=["clock"],
        result_data={"current_tick": new_tick},
    )


def _handle_configure_clock(ctx: HandlerContext, cmd: ConfigureClockCommand) -> HandlerOutput:
    ctx.repo.get_world(cmd.world_id)
    prev = ctx.repo.get_world_clock(cmd.world_id)
    prev_payload = prev.model_dump(mode="json")
    if cmd.clear_auto_snapshot_interval and cmd.auto_snapshot_interval_ticks is not None:
        raise ValidationError(
            "Cannot set both auto_snapshot_interval_ticks and clear_auto_snapshot_interval=True"
        )
    next_interval = (
        None
        if cmd.clear_auto_snapshot_interval
        else (
            cmd.auto_snapshot_interval_ticks
            if cmd.auto_snapshot_interval_ticks is not None
            else prev.auto_snapshot_interval_ticks
        )
    )
    next_payload = {
        **prev_payload,
        "seconds_per_tick": (
            cmd.seconds_per_tick if cmd.seconds_per_tick is not None else prev.seconds_per_tick
        ),
        "is_paused": cmd.is_paused if cmd.is_paused is not None else prev.is_paused,
        "auto_snapshot_interval_ticks": next_interval,
        "auto_snapshot_keep_recent": (
            cmd.auto_snapshot_keep_recent
            if cmd.auto_snapshot_keep_recent is not None
            else prev.auto_snapshot_keep_recent
        ),
        "auto_snapshot_keep_one_per_season": (
            cmd.auto_snapshot_keep_one_per_season
            if cmd.auto_snapshot_keep_one_per_season is not None
            else prev.auto_snapshot_keep_one_per_season
        ),
    }
    _apply_clock_payload(ctx, cmd.world_id, next_payload)
    return HandlerOutput(
        world_id=cmd.world_id,
        forward_payload=next_payload,
        inverse_payload=prev_payload,
        undoable=True,
        affected_targets=["clock"],
        result_data={
            "seconds_per_tick": next_payload["seconds_per_tick"],
            "is_paused": next_payload["is_paused"],
            "auto_snapshot_interval_ticks": next_payload["auto_snapshot_interval_ticks"],
            "auto_snapshot_keep_recent": next_payload["auto_snapshot_keep_recent"],
            "auto_snapshot_keep_one_per_season": next_payload[
                "auto_snapshot_keep_one_per_season"
            ],
        },
    )


def register_world_handlers(bus: CommandBus) -> None:
    bus.register_handler("CreateWorld", _handle_create_world)
    bus.register_handler("StepClock", _handle_step_clock, applier=_apply_clock_payload)
    bus.register_handler("ConfigureClock", _handle_configure_clock, applier=_apply_clock_payload)
