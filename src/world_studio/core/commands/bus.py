"""Single Transactional Command Layer: atomic working-state mutation + event journal append."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import world_studio.persistence._writers as _writers
from world_studio.core.commands.models import BaseCommand, CommandResult
from world_studio.core.errors import ValidationError
from world_studio.core.types import new_id, utc_now_iso
from world_studio.persistence.db import Database
from world_studio.persistence.queries import ReadRepository
from world_studio.schemas_entities.models import EMPTY_EVENT_CHAIN_SHA256


@dataclass
class HandlerContext:
    db: Database
    tx: _writers.WriteTransaction
    repo: ReadRepository
    seq: int
    timestamp: str
    world_tick: int


@dataclass
class HandlerOutput:
    world_id: str
    forward_payload: dict[str, Any]
    inverse_payload: dict[str, Any] | None = None
    undoable: bool = True
    reverts_seq: int | None = None
    reapplies_seq: int | None = None
    affected_targets: list[str] = field(default_factory=list)
    simulation_mode: str | None = None
    rule_snapshot: dict[str, Any] | None = None
    result_data: dict[str, Any] = field(default_factory=dict)
    # Optional custom undo stack override (used by UndoCommand and RedoCommand themselves)
    custom_undo_stack: list[int] | None = None
    custom_redo_stack: list[int] | None = None


CommandHandlerFn = Callable[[HandlerContext, Any], HandlerOutput]
PayloadApplierFn = Callable[[HandlerContext, str, dict[str, Any]], None]


class CommandBus:
    """Dispatches commands inside atomic SQLite BEGIN IMMEDIATE transactions."""

    def __init__(self, db: Database) -> None:
        self._db = db
        self._handlers: dict[str, CommandHandlerFn] = {}
        self._appliers: dict[str, PayloadApplierFn] = {}
        self._register_builtin_handlers()

    @property
    def db(self) -> Database:
        return self._db

    def register_handler(
        self,
        command_type: str,
        handler: CommandHandlerFn,
        *,
        applier: PayloadApplierFn | None = None,
    ) -> None:
        self._handlers[command_type] = handler
        if applier is not None:
            self._appliers[command_type] = applier

    def get_handler(self, command_type: str) -> CommandHandlerFn:
        handler = self._handlers.get(command_type)
        if handler is None:
            raise ValidationError(f"Unregistered command_type '{command_type}'")
        return handler

    def get_applier(self, command_type: str) -> PayloadApplierFn:
        applier = self._appliers.get(command_type)
        if applier is None:
            raise ValidationError(
                f"Command type '{command_type}' does not support state replay/undo"
            )
        return applier

    def garbage_collect_derived_cache(self, *, world_id: str | None = None) -> int:
        """Garbage-collect mutable derived_raster_cache entries cleanly."""
        return _writers.garbage_collect_derived_cache(self._db, world_id=world_id)

    def execute(self, cmd: BaseCommand) -> CommandResult:
        handler = self._handlers.get(cmd.command_type)
        if handler is None:
            raise ValidationError(f"Unregistered command_type '{cmd.command_type}'")

        with _writers.open_command_transaction(self._db, require_event=True) as tx:
            repo = ReadRepository.on_connection(self._db, tx.conn)
            timestamp = utc_now_iso()

            # Resolve target world_id, next seq, and current world_tick if world already exists
            candidate_world_id = getattr(cmd, "world_id", None)
            existing_world_ids = {w.world_id for w in repo.list_worlds()}
            if candidate_world_id is not None and candidate_world_id in existing_world_ids:
                undo_state = repo.get_undo_state(candidate_world_id)
                next_seq = undo_state.last_event_seq + 1
                clock = repo.get_world_clock(candidate_world_id)
                world_tick = clock.current_tick
            else:
                next_seq = 1
                world_tick = 0
                undo_state = None

            ctx = HandlerContext(
                db=self._db,
                tx=tx,
                repo=repo,
                seq=next_seq,
                timestamp=timestamp,
                world_tick=world_tick,
            )

            out = handler(ctx, cmd)
            world_id = out.world_id

            # Re-fetch clock tick if the command itself stepped or created the clock
            final_clock = repo.get_world_clock(world_id)
            event_id = new_id("evt")

            event_sha = _writers.append_event(
                tx,
                world_id=world_id,
                seq=ctx.seq,
                event_id=event_id,
                command_type=cmd.command_type,
                actor_kind=cmd.actor_kind,
                simulation_mode=out.simulation_mode,
                world_tick=final_clock.current_tick,
                created_at=timestamp,
                undoable=out.undoable,
                reverts_seq=out.reverts_seq,
                reapplies_seq=out.reapplies_seq,
                affected_targets=out.affected_targets,
                forward_payload=out.forward_payload,
                inverse_payload=out.inverse_payload,
                rule_snapshot=out.rule_snapshot,
            )

            prev_chain = (
                undo_state.event_chain_sha256
                if undo_state is not None
                else EMPTY_EVENT_CHAIN_SHA256
            )
            next_chain = _writers.advance_event_chain_sha256(prev_chain, ctx.seq, event_sha)

            if out.custom_undo_stack is not None and out.custom_redo_stack is not None:
                new_undo_stack = out.custom_undo_stack
                new_redo_stack = out.custom_redo_stack
            else:
                current_undo = list(undo_state.undo_stack) if undo_state is not None else []
                current_redo = list(undo_state.redo_stack) if undo_state is not None else []
                if out.undoable:
                    new_undo_stack = current_undo + [ctx.seq]
                    new_redo_stack = []
                else:
                    new_undo_stack = current_undo
                    new_redo_stack = current_redo

            _writers.upsert_undo_state(
                tx,
                world_id=world_id,
                undo_stack=new_undo_stack,
                redo_stack=new_redo_stack,
                last_event_seq=ctx.seq,
                event_chain_sha256=next_chain,
            )
            _writers.touch_world_updated_at(tx, world_id=world_id, timestamp=timestamp)

            return CommandResult(
                world_id=world_id,
                event_seq=ctx.seq,
                event_id=event_id,
                command_type=cmd.command_type,
                data=out.result_data,
            )

    def _register_builtin_handlers(self) -> None:
        from world_studio.core.commands.handlers.archetypes import register_archetype_handlers
        from world_studio.core.commands.handlers.batch import register_batch_handlers
        from world_studio.core.commands.handlers.entities import register_entity_handlers
        from world_studio.core.commands.handlers.history import register_history_handlers
        from world_studio.core.commands.handlers.notes import register_note_handlers
        from world_studio.core.commands.handlers.simulation import register_simulation_handlers
        from world_studio.core.commands.handlers.spatial import register_spatial_handlers
        from world_studio.core.commands.handlers.world import register_world_handlers

        register_world_handlers(self)
        register_archetype_handlers(self)
        register_entity_handlers(self)
        register_note_handlers(self)
        register_spatial_handlers(self)
        register_simulation_handlers(self)
        register_history_handlers(self)
        register_batch_handlers(self)

    def import_canonical_bundle(self, bundle: dict[str, Any]) -> str:
        """Atomically import a hash-verified canonical world bundle through the Command Layer."""
        from world_studio.core.errors import CanonicalHashMismatchError, ConflictError
        from world_studio.core.types import PlanarGeometry, ProvenanceValue
        from world_studio.spatial.raster import compress_wsr1

        with _writers.open_command_transaction(self._db, require_event=True) as tx:
            repo = ReadRepository.on_connection(self._db, tx.conn)
            world = bundle["world_meta"]
            world_id = str(world["world_id"])
            if world_id in {w.world_id for w in repo.list_worlds()}:
                raise ConflictError(f"World '{world_id}' already exists in target database")

            _writers.insert_world(
                tx,
                world_id=world_id,
                name=str(world["name"]),
                description=str(world.get("description", "")),
                chunk_size_m=float(world["chunk_size_m"]),
                prng_seed=int(world["prng_seed"]),
                parent_world_id=world.get("parent_world_id"),
                branched_from_event_seq=world.get("branched_from_event_seq"),
                branched_from_snapshot_id=world.get("branched_from_snapshot_id"),
                timestamp=str(world["created_at"]),
                schema_format_version=int(world.get("schema_format_version", 1)),
            )
            _writers.touch_world_updated_at(
                tx, world_id=world_id, timestamp=str(world["updated_at"])
            )

            clock = bundle["clock"]
            _writers.upsert_world_clock(
                tx,
                world_id=world_id,
                current_tick=int(clock["current_tick"]),
                seconds_per_tick=float(clock["seconds_per_tick"]),
                is_paused=bool(clock["is_paused"]),
                prng_seed=int(clock["prng_seed"]),
                prng_step_counter=int(clock["prng_step_counter"]),
                scheduled_events=list(clock.get("scheduled_events", [])),
                updated_event_seq=int(bundle["undo_state"]["last_event_seq"]),
                auto_snapshot_interval_ticks=clock.get("auto_snapshot_interval_ticks"),
                auto_snapshot_keep_recent=int(clock.get("auto_snapshot_keep_recent", 10)),
                auto_snapshot_keep_one_per_season=bool(
                    clock.get("auto_snapshot_keep_one_per_season", True)
                ),
            )

            for arch in bundle["archetypes"]:
                _writers.insert_registered_archetype(
                    tx,
                    world_id=world_id,
                    archetype_id=str(arch["archetype_id"]),
                    archetype_version=int(arch["archetype_version"]),
                    kind=str(arch["spec"]["kind"]),
                    display_name=str(arch["spec"]["display_name"]),
                    description=str(arch["spec"].get("description", "")),
                    spec_dict=dict(arch["spec"]),
                    spec_sha256=str(arch["spec_sha256"]),
                    source_filename=arch.get("source_filename"),
                    registered_event_seq=int(arch["registered_event_seq"]),
                    registered_at=str(arch["registered_at"]),
                )

            for defn in bundle["definitions"]:
                props = {
                    k: ProvenanceValue.model_validate(v) for k, v in defn["properties"].items()
                }
                _writers.insert_definition(
                    tx,
                    world_id=world_id,
                    definition_id=str(defn["definition_id"]),
                    definition_version=int(defn["definition_version"]),
                    archetype_id=str(defn["archetype_id"]),
                    archetype_version=int(defn["archetype_version"]),
                    name=str(defn["name"]),
                    slug=str(defn["slug"]),
                    properties=props,
                    created_event_seq=int(defn["created_event_seq"]),
                    created_at=str(defn["created_at"]),
                )

            for st in bundle["definition_status"]:
                _writers.upsert_definition_status(
                    tx,
                    world_id=world_id,
                    definition_id=str(st["definition_id"]),
                    definition_version=int(st["definition_version"]),
                    is_archived=bool(st["is_archived"]),
                    is_retracted=bool(st["is_retracted"]),
                    updated_event_seq=int(st["updated_event_seq"]),
                    updated_at=str(st["updated_at"]),
                )

            for inst in bundle["instances"]:
                props = {
                    k: ProvenanceValue.model_validate(v) for k, v in inst["properties"].items()
                }
                is_del = bool(inst["is_deleted"])
                _writers.upsert_instance(
                    tx,
                    world_id=world_id,
                    instance_id=str(inst["instance_id"]),
                    archetype_id=str(inst["archetype_id"]),
                    archetype_version=int(inst["archetype_version"]),
                    definition_id=inst.get("definition_id"),
                    definition_version=inst.get("definition_version"),
                    is_singleton=bool(inst["is_singleton"]),
                    name=str(inst["name"]),
                    properties=props,
                    is_deleted=is_del,
                    created_event_seq=int(inst["created_event_seq"]),
                    updated_event_seq=int(inst["updated_event_seq"]),
                )
                geom_raw = inst.get("geometry")
                if geom_raw is not None and not is_del:
                    _writers.set_instance_geometry(
                        tx,
                        world_id=world_id,
                        instance_id=str(inst["instance_id"]),
                        geometry=PlanarGeometry.model_validate(geom_raw),
                        updated_event_seq=int(inst["updated_event_seq"]),
                    )

            for rel in bundle["relationships"]:
                _writers.upsert_relationship(
                    tx,
                    world_id=world_id,
                    relationship_id=str(rel["relationship_id"]),
                    rel_type=str(rel["rel_type"]),
                    source_kind=str(rel["source_kind"]),
                    source_id=str(rel["source_id"]),
                    target_kind=str(rel["target_kind"]),
                    target_id=str(rel["target_id"]),
                    properties=dict(rel.get("properties", {})),
                    is_deleted=bool(rel["is_deleted"]),
                    created_event_seq=int(rel["created_event_seq"]),
                    updated_event_seq=int(rel["updated_event_seq"]),
                )

            for note in bundle["notes"]:
                _writers.upsert_note(
                    tx,
                    world_id=world_id,
                    note_id=str(note["note_id"]),
                    title=str(note["title"]),
                    body_md=str(note["body_md"]),
                    tags=list(note["tags"]),
                    attachments=list(note["attachments"]),
                    is_deleted=bool(note["is_deleted"]),
                    created_event_seq=int(note["created_event_seq"]),
                    updated_event_seq=int(note["updated_event_seq"]),
                )

            for rc in bundle["rule_configs"]:
                _writers.upsert_rule_config(
                    tx,
                    world_id=world_id,
                    rule_id=str(rc["rule_id"]),
                    rule_version=str(rc["rule_version"]),
                    enabled=bool(rc["enabled"]),
                    parameters=dict(rc["parameters"]),
                    updated_event_seq=int(rc["updated_event_seq"]),
                )

            for sha, blob_info in sorted(bundle["raw_blobs"].items()):
                raw_wsr: bytes = blob_info["wsr1_bytes"]
                _writers.insert_immutable_raster_blob_if_absent(
                    tx,
                    blob_sha256=sha,
                    cells_per_side=int(blob_info["cells_per_side"]),
                    raw_byte_len=len(raw_wsr),
                    compressed_data=compress_wsr1(raw_wsr),
                    world_id=world_id,
                )

            for ch in bundle["active_chunks"]:
                _writers.upsert_active_chunk(
                    tx,
                    world_id=world_id,
                    cx=int(ch["cx"]),
                    cy=int(ch["cy"]),
                    is_active=bool(ch["is_active"]),
                    activated_event_seq=int(ch["activated_event_seq"]),
                )

            for ly in bundle["raster_layers"]:
                _writers.upsert_raster_layer(
                    tx,
                    world_id=world_id,
                    layer_id=str(ly["layer_id"]),
                    name=str(ly["name"]),
                    kind=str(ly["kind"]),
                    cell_size_m=float(ly["cell_size_m"]),
                    si_unit=str(ly["si_unit"]),
                    value_min=ly.get("value_min"),
                    value_max=ly.get("value_max"),
                    producing_rule_id=ly.get("producing_rule_id"),
                    producing_rule_version=ly.get("producing_rule_version"),
                    target_definition_id=ly.get("target_definition_id"),
                    target_definition_version=ly.get("target_definition_version"),
                    created_event_seq=int(ly["created_event_seq"]),
                )

            for ref in bundle["raster_chunk_refs"]:
                _writers.set_raster_chunk_ref(
                    tx,
                    world_id=world_id,
                    layer_id=str(ref["layer_id"]),
                    plane=str(ref["plane"]),
                    cx=int(ref["cx"]),
                    cy=int(ref["cy"]),
                    blob_sha256=str(ref["blob_sha256"]),
                    updated_event_seq=int(ref["updated_event_seq"]),
                )

            for snap in bundle["snapshots"]:
                _writers.insert_snapshot(
                    tx,
                    world_id=world_id,
                    snapshot_id=str(snap["snapshot_id"]),
                    label=str(snap["label"]),
                    description=str(snap.get("description", "")),
                    event_seq=int(snap["event_seq"]),
                    world_tick=int(snap["world_tick"]),
                    canonical_root_sha256=str(snap["canonical_root_sha256"]),
                    state_bundle=dict(snap["state_bundle"]),
                    created_at=str(snap["created_at"]),
                    is_auto=bool(snap.get("is_auto", False)),
                    season_key=snap.get("season_key"),
                )

            running_chain = EMPTY_EVENT_CHAIN_SHA256
            for ev in bundle["events"]:
                seq_num = int(ev["seq"])
                computed_sha = _writers.compute_event_sha256(
                    world_id=world_id,
                    seq=seq_num,
                    event_id=str(ev["event_id"]),
                    command_type=str(ev["command_type"]),
                    actor_kind=str(ev["actor_kind"]),
                    simulation_mode=ev.get("simulation_mode"),
                    world_tick=int(ev["world_tick"]),
                    created_at=str(ev["created_at"]),
                    undoable=bool(ev["undoable"]),
                    reverts_seq=ev.get("reverts_seq"),
                    reapplies_seq=ev.get("reapplies_seq"),
                    affected_targets=list(ev.get("affected_targets", [])),
                    forward_payload=dict(ev["forward_payload"]),
                    inverse_payload=ev.get("inverse_payload"),
                    rule_snapshot=ev.get("rule_snapshot"),
                )
                if computed_sha != ev["event_sha256"]:
                    raise CanonicalHashMismatchError(
                        f"Event seq={seq_num} SHA-256 mismatch: expected {ev['event_sha256']}, got {computed_sha}"
                    )
                _writers.append_event(
                    tx,
                    world_id=world_id,
                    seq=seq_num,
                    event_id=str(ev["event_id"]),
                    command_type=str(ev["command_type"]),
                    actor_kind=str(ev["actor_kind"]),
                    simulation_mode=ev.get("simulation_mode"),
                    world_tick=int(ev["world_tick"]),
                    created_at=str(ev["created_at"]),
                    undoable=bool(ev["undoable"]),
                    reverts_seq=ev.get("reverts_seq"),
                    reapplies_seq=ev.get("reapplies_seq"),
                    affected_targets=list(ev.get("affected_targets", [])),
                    forward_payload=dict(ev["forward_payload"]),
                    inverse_payload=ev.get("inverse_payload"),
                    rule_snapshot=ev.get("rule_snapshot"),
                    event_sha256=computed_sha,
                )
                running_chain = _writers.advance_event_chain_sha256(
                    running_chain, seq_num, computed_sha
                )

            us = bundle["undo_state"]
            expected_chain = str(us.get("event_chain_sha256", running_chain))
            if running_chain != expected_chain:
                raise CanonicalHashMismatchError(
                    f"Event chain SHA-256 mismatch: expected {expected_chain}, got {running_chain}"
                )
            _writers.upsert_undo_state(
                tx,
                world_id=world_id,
                undo_stack=[int(x) for x in us["undo_stack"]],
                redo_stack=[int(x) for x in us["redo_stack"]],
                last_event_seq=int(us["last_event_seq"]),
                event_chain_sha256=running_chain,
            )
            return world_id
