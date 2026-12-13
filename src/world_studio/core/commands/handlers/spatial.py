"""Spatial chunk activation, raster layer creation, and stroke-level RasterPatch command handlers."""

from __future__ import annotations

from typing import Any

import numpy as np

import world_studio.persistence._writers as _writers
from world_studio.core.commands.bus import CommandBus, HandlerContext, HandlerOutput
from world_studio.core.commands.models import (
    ActivateChunksCommand,
    CreateRasterLayerCommand,
    RasterPatchCommand,
)
from world_studio.core.errors import ConflictError, NotFoundError, ValidationError
from world_studio.schemas_entities.units import is_canonical_si_unit
from world_studio.spatial.coords import chunk_bounds
from world_studio.spatial.raster import (
    RasterTile,
    compress_wsr1,
    decode_wsr1,
    encode_wsr1,
    wsr1_sha256,
)

_ALLOWED_CELL_SIZES = {1.0, 2.0, 4.0, 8.0, 16.0, 32.0, 64.0}


def _apply_activate_chunks(ctx: HandlerContext, world_id: str, payload: dict[str, Any]) -> None:
    for entry in payload["chunks"]:
        _writers.upsert_active_chunk(
            ctx.tx,
            world_id=world_id,
            cx=int(entry["cx"]),
            cy=int(entry["cy"]),
            is_active=bool(entry["is_active"]),
            activated_event_seq=int(entry.get("activated_event_seq", ctx.seq)),
        )


def _handle_activate_chunks(ctx: HandlerContext, cmd: ActivateChunksCommand) -> HandlerOutput:
    ctx.repo.get_world(cmd.world_id)
    prev_map = {
        (int(r["cx"]), int(r["cy"])): r for r in ctx.repo.list_all_chunk_records(cmd.world_id)
    }
    fwd_entries: list[dict[str, Any]] = []
    inv_entries: list[dict[str, Any]] = []
    targets: list[str] = []

    for cx, cy in sorted(set(cmd.chunks)):
        prev = prev_map.get((cx, cy))
        fwd_entries.append({"cx": cx, "cy": cy, "is_active": True, "activated_event_seq": ctx.seq})
        inv_entries.append(
            {
                "cx": cx,
                "cy": cy,
                "is_active": bool(prev["is_active"]) if prev is not None else False,
                "activated_event_seq": int(prev["activated_event_seq"])
                if prev is not None
                else ctx.seq,
            }
        )
        targets.append(f"chunk:{cx}:{cy}")

    fwd = {"chunks": fwd_entries}
    inv = {"chunks": inv_entries}
    _apply_activate_chunks(ctx, cmd.world_id, fwd)
    return HandlerOutput(
        world_id=cmd.world_id,
        forward_payload=fwd,
        inverse_payload=inv,
        undoable=True,
        affected_targets=targets,
        result_data={"activated_count": len(fwd_entries)},
    )


def _handle_create_raster_layer(
    ctx: HandlerContext, cmd: CreateRasterLayerCommand
) -> HandlerOutput:
    world = ctx.repo.get_world(cmd.world_id)
    if cmd.cell_size_m not in _ALLOWED_CELL_SIZES or cmd.cell_size_m > world.chunk_size_m:
        raise ValidationError(
            f"Invalid cell_size_m {cmd.cell_size_m} for chunk size {world.chunk_size_m}"
        )
    if not is_canonical_si_unit(cmd.si_unit):
        raise ValidationError(f"Raster layer si_unit '{cmd.si_unit}' must be a canonical SI unit")
    existing = {ly.layer_id for ly in ctx.repo.list_raster_layers(cmd.world_id)}
    if cmd.layer_id in existing:
        raise ConflictError(f"Raster layer '{cmd.layer_id}' already exists")

    _writers.upsert_raster_layer(
        ctx.tx,
        world_id=cmd.world_id,
        layer_id=cmd.layer_id,
        name=cmd.name.strip(),
        kind=cmd.kind,
        cell_size_m=cmd.cell_size_m,
        si_unit=cmd.si_unit,
        value_min=cmd.value_min,
        value_max=cmd.value_max,
        producing_rule_id=cmd.producing_rule_id,
        producing_rule_version=cmd.producing_rule_version,
        target_definition_id=cmd.target_definition_id,
        target_definition_version=cmd.target_definition_version,
        created_event_seq=ctx.seq,
    )
    payload = {
        "layer_id": cmd.layer_id,
        "name": cmd.name.strip(),
        "kind": cmd.kind,
        "cell_size_m": cmd.cell_size_m,
        "si_unit": cmd.si_unit,
        "value_min": cmd.value_min,
        "value_max": cmd.value_max,
        "producing_rule_id": cmd.producing_rule_id,
        "producing_rule_version": cmd.producing_rule_version,
        "target_definition_id": cmd.target_definition_id,
        "target_definition_version": cmd.target_definition_version,
    }
    return HandlerOutput(
        world_id=cmd.world_id,
        forward_payload=payload,
        inverse_payload=None,
        undoable=False,
        affected_targets=[f"layer:{cmd.layer_id}"],
        result_data={"layer_id": cmd.layer_id},
    )


def _apply_raster_patch(ctx: HandlerContext, world_id: str, payload: dict[str, Any]) -> None:
    layer_id = str(payload["layer_id"])
    plane = str(payload["plane"])
    for item in payload["transitions"]:
        _writers.set_raster_chunk_ref(
            ctx.tx,
            world_id=world_id,
            layer_id=layer_id,
            plane=plane,
            cx=int(item["cx"]),
            cy=int(item["cy"]),
            blob_sha256=item["target_blob_sha256"],
            updated_event_seq=ctx.seq,
        )


def _diff_tile_bbox_m(
    *,
    cx: int,
    cy: int,
    chunk_size_m: float,
    cell_size_m: float,
    old_tile: RasterTile | None,
    new_tile: RasterTile | None,
) -> list[float] | None:
    """Compute exact planar [min_x, min_y, max_x, max_y] bounding box of changed cells in (cx, cy)."""
    if old_tile is None and new_tile is None:
        return None
    if old_tile is None and new_tile is not None:
        diff_mask = new_tile.valid
    elif old_tile is not None and new_tile is None:
        diff_mask = old_tile.valid
    else:
        assert old_tile is not None and new_tile is not None
        diff_mask = (old_tile.valid != new_tile.valid) | (
            old_tile.valid & new_tile.valid & (old_tile.values != new_tile.values)
        )
    if not np.any(diff_mask):
        return None
    rows, cols = np.nonzero(diff_mask)
    r_min, r_max = int(rows.min()), int(rows.max())
    c_min, c_max = int(cols.min()), int(cols.max())
    base_x = float(cx) * chunk_size_m
    base_y = float(cy) * chunk_size_m
    eps = 1e-6
    return [
        base_x + c_min * cell_size_m,
        base_y + r_min * cell_size_m,
        base_x + (c_max + 1) * cell_size_m - eps,
        base_y + (r_max + 1) * cell_size_m - eps,
    ]


def _handle_raster_patch(ctx: HandlerContext, cmd: RasterPatchCommand) -> HandlerOutput:
    world = ctx.repo.get_world(cmd.world_id)
    layers_by_id = {ly.layer_id: ly for ly in ctx.repo.list_raster_layers(cmd.world_id)}
    layer = layers_by_id.get(cmd.layer_id)
    if layer is None:
        raise NotFoundError(f"Raster layer '{cmd.layer_id}' not found")
    if layer.kind == "authored" and cmd.plane != "authored":
        raise ValidationError("Authored raster layers only accept plane='authored'")
    if layer.kind == "derived" and cmd.plane != "pin_override":
        raise ValidationError(
            "Derived raster layers only accept author mutations on plane='pin_override'"
        )

    expected_n = int(round(world.chunk_size_m / layer.cell_size_m))
    active_set = set(ctx.repo.list_active_chunks(cmd.world_id))
    existing_refs = {
        (r["layer_id"], r["plane"], int(r["cx"]), int(r["cy"])): str(r["blob_sha256"])
        for r in ctx.repo.list_raster_chunk_refs(cmd.world_id)
    }

    fwd_transitions: list[dict[str, Any]] = []
    inv_transitions: list[dict[str, Any]] = []
    targets: list[str] = []

    for ch in cmd.chunks:
        if (ch.cx, ch.cy) not in active_set:
            raise ValidationError(
                f"Chunk ({ch.cx}, {ch.cy}) is not active in world '{cmd.world_id}'; activate it first"
            )
        old_sha = existing_refs.get((cmd.layer_id, cmd.plane, ch.cx, ch.cy))
        old_tile = (
            ctx.repo.get_raster_chunk_tile(cmd.world_id, cmd.layer_id, cmd.plane, ch.cx, ch.cy)
            if old_sha is not None
            else None
        )
        new_sha: str | None
        effective_new_tile: RasterTile | None
        if ch.wsr1_bytes is None:
            new_sha = None
            effective_new_tile = None
        else:
            tile = decode_wsr1(ch.wsr1_bytes)
            if tile.cells_per_side != expected_n:
                raise ValidationError(
                    f"Chunk ({ch.cx}, {ch.cy}) cells_per_side={tile.cells_per_side} != expected {expected_n}"
                )
            if not np.any(tile.valid):
                # 100% unknown chunk -> remove ref rather than storing empty unknown chunk
                new_sha = None
                effective_new_tile = None
            else:
                effective_new_tile = tile
                canonical_wsr = encode_wsr1(tile)
                new_sha = wsr1_sha256(canonical_wsr)
                _writers.insert_immutable_raster_blob_if_absent(
                    ctx.tx,
                    blob_sha256=new_sha,
                    cells_per_side=expected_n,
                    raw_byte_len=len(canonical_wsr),
                    compressed_data=compress_wsr1(canonical_wsr),
                    world_id=cmd.world_id,
                )

        mod_bbox = _diff_tile_bbox_m(
            cx=ch.cx,
            cy=ch.cy,
            chunk_size_m=world.chunk_size_m,
            cell_size_m=layer.cell_size_m,
            old_tile=old_tile,
            new_tile=effective_new_tile,
        )
        if mod_bbox is None and old_sha != new_sha:
            cb = chunk_bounds(ch.cx, ch.cy, world.chunk_size_m)
            mod_bbox = [cb.min_x, cb.min_y, cb.max_x, cb.max_y]

        fwd_transitions.append(
            {
                "cx": ch.cx,
                "cy": ch.cy,
                "old_blob_sha256": old_sha,
                "new_blob_sha256": new_sha,
                "target_blob_sha256": new_sha,
                "modified_bbox": mod_bbox,
            }
        )
        inv_transitions.append(
            {
                "cx": ch.cx,
                "cy": ch.cy,
                "old_blob_sha256": old_sha,
                "new_blob_sha256": new_sha,
                "target_blob_sha256": old_sha,
            }
        )
        targets.append(f"raster:{cmd.layer_id}:{cmd.plane}:{ch.cx}:{ch.cy}")

    fwd = {
        "layer_id": cmd.layer_id,
        "plane": cmd.plane,
        "brush_meta": cmd.brush_meta,
        "transitions": fwd_transitions,
    }
    inv = {
        "layer_id": cmd.layer_id,
        "plane": cmd.plane,
        "brush_meta": cmd.brush_meta,
        "transitions": inv_transitions,
    }
    _apply_raster_patch(ctx, cmd.world_id, fwd)
    return HandlerOutput(
        world_id=cmd.world_id,
        forward_payload=fwd,
        inverse_payload=inv,
        undoable=True,
        affected_targets=targets,
        result_data={"patched_chunks": len(fwd_transitions)},
    )


def register_spatial_handlers(bus: CommandBus) -> None:
    bus.register_handler("ActivateChunks", _handle_activate_chunks, applier=_apply_activate_chunks)
    bus.register_handler("CreateRasterLayer", _handle_create_raster_layer)
    bus.register_handler("RasterPatch", _handle_raster_patch, applier=_apply_raster_patch)
