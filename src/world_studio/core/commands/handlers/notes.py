"""Command handlers for Markdown Notes & References."""

from __future__ import annotations

from typing import Any

import world_studio.persistence._writers as _writers
from world_studio.core.commands.bus import CommandBus, HandlerContext, HandlerOutput
from world_studio.core.commands.models import DeleteNoteCommand, UpsertNoteCommand
from world_studio.core.errors import NotFoundError
from world_studio.core.types import new_id


def _apply_note_payload(ctx: HandlerContext, world_id: str, payload: dict[str, Any]) -> None:
    _writers.upsert_note(
        ctx.tx,
        world_id=world_id,
        note_id=str(payload["note_id"]),
        title=str(payload["title"]),
        body_md=str(payload["body_md"]),
        tags=list(payload["tags"]),
        attachments=list(payload["attachments"]),
        is_deleted=bool(payload["is_deleted"]),
        created_event_seq=int(payload["created_event_seq"]),
        updated_event_seq=ctx.seq,
    )


def _handle_upsert_note(ctx: HandlerContext, cmd: UpsertNoteCommand) -> HandlerOutput:
    ctx.repo.get_world(cmd.world_id)
    note_id = cmd.note_id or new_id("note")
    existing = None
    if cmd.note_id is not None:
        try:
            existing = ctx.repo.get_note(cmd.world_id, cmd.note_id, include_deleted=True)
        except NotFoundError:
            existing = None

    created_seq = existing.created_event_seq if existing is not None else ctx.seq
    attachments_raw = [a.model_dump(mode="json") for a in cmd.attachments]
    tags_sorted = sorted(set(cmd.tags))

    fwd = {
        "note_id": note_id,
        "title": cmd.title.strip(),
        "body_md": cmd.body_md,
        "tags": tags_sorted,
        "attachments": attachments_raw,
        "is_deleted": False,
        "created_event_seq": created_seq,
    }
    if existing is None or existing.is_deleted:
        inv = {**fwd, "is_deleted": True}
    else:
        inv = {
            "note_id": existing.note_id,
            "title": existing.title,
            "body_md": existing.body_md,
            "tags": existing.tags,
            "attachments": [a.model_dump(mode="json") for a in existing.attachments],
            "is_deleted": existing.is_deleted,
            "created_event_seq": existing.created_event_seq,
        }

    _apply_note_payload(ctx, cmd.world_id, fwd)
    return HandlerOutput(
        world_id=cmd.world_id,
        forward_payload=fwd,
        inverse_payload=inv,
        undoable=True,
        affected_targets=[f"note:{note_id}"],
        result_data={"note_id": note_id},
    )


def _handle_delete_note(ctx: HandlerContext, cmd: DeleteNoteCommand) -> HandlerOutput:
    existing = ctx.repo.get_note(cmd.world_id, cmd.note_id)
    inv = {
        "note_id": existing.note_id,
        "title": existing.title,
        "body_md": existing.body_md,
        "tags": existing.tags,
        "attachments": [a.model_dump(mode="json") for a in existing.attachments],
        "is_deleted": False,
        "created_event_seq": existing.created_event_seq,
    }
    fwd = {**inv, "is_deleted": True}
    _apply_note_payload(ctx, cmd.world_id, fwd)
    return HandlerOutput(
        world_id=cmd.world_id,
        forward_payload=fwd,
        inverse_payload=inv,
        undoable=True,
        affected_targets=[f"note:{existing.note_id}"],
        result_data={"note_id": existing.note_id, "is_deleted": True},
    )


def register_note_handlers(bus: CommandBus) -> None:
    bus.register_handler("UpsertNote", _handle_upsert_note, applier=_apply_note_payload)
    bus.register_handler("DeleteNote", _handle_delete_note, applier=_apply_note_payload)
