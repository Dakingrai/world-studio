"""Non-destructive Undo/Redo, Content-Addressed Snapshots, and World Branching (ADR-001)."""

from __future__ import annotations

from typing import Any

import world_studio.persistence._writers as _writers
from world_studio.core.commands.bus import CommandBus, HandlerContext, HandlerOutput
from world_studio.core.commands.handlers.entities import refresh_world_capability_warnings
from world_studio.core.commands.models import (
    BranchWorldFromSnapshotCommand,
    CreateSnapshotCommand,
    RedoCommand,
    RestoreSnapshotCommand,
    UndoCommand,
)
from world_studio.core.errors import (
    ConflictError,
    RedoNothingToRedoError,
    UndoBlockedBySimulationError,
    UndoNothingToUndoError,
)
from world_studio.core.types import PlanarGeometry, ProvenanceValue, new_id
from world_studio.persistence.canonical_hash import compute_current_state_hash
from world_studio.persistence.queries import ReadRepository


def capture_working_state_bundle(repo: ReadRepository, world_id: str) -> dict[str, Any]:
    """Capture a compact, lossless authoritative working-state bundle referencing content-addressed blobs."""
    clock = repo.get_world_clock(world_id)
    def_statuses = repo.list_all_definition_statuses(world_id)
    instances = repo.list_instances(world_id, include_deleted=True)
    relationships = repo.list_relationships(world_id, include_deleted=True)
    notes = repo.list_notes(world_id, include_deleted=True)
    rule_configs = repo.list_rule_configs(world_id)
    chunk_records = repo.list_all_chunk_records(world_id)
    layers = repo.list_raster_layers(world_id)
    chunk_refs = repo.list_raster_chunk_refs(world_id)

    return {
        "clock": clock.model_dump(mode="json"),
        "definition_statuses": [s.model_dump(mode="json") for s in def_statuses],
        "instances": [i.model_dump(mode="json") for i in instances],
        "relationships": [r.model_dump(mode="json") for r in relationships],
        "notes": [n.model_dump(mode="json") for n in notes],
        "rule_configs": [rc.model_dump(mode="json") for rc in rule_configs],
        "active_chunks": chunk_records,
        "raster_layers": [ly.model_dump(mode="json") for ly in layers],
        "raster_chunk_refs": chunk_refs,
    }


def apply_working_state_bundle(
    ctx: HandlerContext, target_world_id: str, bundle: dict[str, Any]
) -> None:
    """Materialize a captured working-state bundle into target_world_id atomically."""
    _writers.wipe_mutable_world_working_state_for_restore(ctx.tx, world_id=target_world_id)

    clock = bundle["clock"]
    _writers.upsert_world_clock(
        ctx.tx,
        world_id=target_world_id,
        current_tick=int(clock["current_tick"]),
        seconds_per_tick=float(clock["seconds_per_tick"]),
        is_paused=bool(clock["is_paused"]),
        prng_seed=int(clock["prng_seed"]),
        prng_step_counter=int(clock["prng_step_counter"]),
        scheduled_events=list(clock.get("scheduled_events", [])),
        updated_event_seq=ctx.seq,
        auto_snapshot_interval_ticks=clock.get("auto_snapshot_interval_ticks"),
        auto_snapshot_keep_recent=int(clock.get("auto_snapshot_keep_recent", 10)),
        auto_snapshot_keep_one_per_season=bool(
            clock.get("auto_snapshot_keep_one_per_season", True)
        ),
    )

    # Any definition version existing in target_world_id that was created AFTER the snapshot
    # must be marked is_retracted=True; definitions present in the snapshot get their exact status.
    snap_status_map = {
        (str(s["definition_id"]), int(s["definition_version"])): s
        for s in bundle.get("definition_statuses", [])
    }
    all_defs = ctx.repo.list_definitions(
        target_world_id, include_archived=True, include_retracted=True
    )
    for d in all_defs:
        key = (d.definition_id, d.definition_version)
        if key in snap_status_map:
            st = snap_status_map[key]
            _writers.upsert_definition_status(
                ctx.tx,
                world_id=target_world_id,
                definition_id=d.definition_id,
                definition_version=d.definition_version,
                is_archived=bool(st["is_archived"]),
                is_retracted=bool(st["is_retracted"]),
                updated_event_seq=ctx.seq,
                updated_at=ctx.timestamp,
            )
        else:
            _writers.upsert_definition_status(
                ctx.tx,
                world_id=target_world_id,
                definition_id=d.definition_id,
                definition_version=d.definition_version,
                is_archived=False,
                is_retracted=True,
                updated_event_seq=ctx.seq,
                updated_at=ctx.timestamp,
            )

    for inst in bundle.get("instances", []):
        props = {k: ProvenanceValue.model_validate(v) for k, v in inst["properties"].items()}
        is_del = bool(inst["is_deleted"])
        _writers.upsert_instance(
            ctx.tx,
            world_id=target_world_id,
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
            updated_event_seq=ctx.seq,
        )
        geom_raw = inst.get("geometry")
        if geom_raw is not None and not is_del:
            _writers.set_instance_geometry(
                ctx.tx,
                world_id=target_world_id,
                instance_id=str(inst["instance_id"]),
                geometry=PlanarGeometry.model_validate(geom_raw),
                updated_event_seq=ctx.seq,
            )

    for rel in bundle.get("relationships", []):
        _writers.upsert_relationship(
            ctx.tx,
            world_id=target_world_id,
            relationship_id=str(rel["relationship_id"]),
            rel_type=str(rel["rel_type"]),
            source_kind=str(rel["source_kind"]),
            source_id=str(rel["source_id"]),
            target_kind=str(rel["target_kind"]),
            target_id=str(rel["target_id"]),
            properties=dict(rel.get("properties", {})),
            is_deleted=bool(rel["is_deleted"]),
            created_event_seq=int(rel["created_event_seq"]),
            updated_event_seq=ctx.seq,
        )

    for note in bundle.get("notes", []):
        _writers.upsert_note(
            ctx.tx,
            world_id=target_world_id,
            note_id=str(note["note_id"]),
            title=str(note["title"]),
            body_md=str(note["body_md"]),
            tags=list(note["tags"]),
            attachments=list(note["attachments"]),
            is_deleted=bool(note["is_deleted"]),
            created_event_seq=int(note["created_event_seq"]),
            updated_event_seq=ctx.seq,
        )

    for rc in bundle.get("rule_configs", []):
        _writers.upsert_rule_config(
            ctx.tx,
            world_id=target_world_id,
            rule_id=str(rc["rule_id"]),
            rule_version=str(rc["rule_version"]),
            enabled=bool(rc["enabled"]),
            parameters=dict(rc["parameters"]),
            updated_event_seq=ctx.seq,
        )

    for ch in bundle.get("active_chunks", []):
        _writers.upsert_active_chunk(
            ctx.tx,
            world_id=target_world_id,
            cx=int(ch["cx"]),
            cy=int(ch["cy"]),
            is_active=bool(ch["is_active"]),
            activated_event_seq=int(ch["activated_event_seq"]),
        )

    for ly in bundle.get("raster_layers", []):
        _writers.upsert_raster_layer(
            ctx.tx,
            world_id=target_world_id,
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

    for ref in bundle.get("raster_chunk_refs", []):
        _writers.set_raster_chunk_ref(
            ctx.tx,
            world_id=target_world_id,
            layer_id=str(ref["layer_id"]),
            plane=str(ref["plane"]),
            cx=int(ref["cx"]),
            cy=int(ref["cy"]),
            blob_sha256=str(ref["blob_sha256"]),
            updated_event_seq=ctx.seq,
        )
    refresh_world_capability_warnings(ctx, target_world_id)


def register_history_handlers(bus: CommandBus) -> None:
    def _handle_undo(ctx: HandlerContext, cmd: UndoCommand) -> HandlerOutput:
        ctx.repo.get_world(cmd.world_id)
        undo_state = ctx.repo.get_undo_state(cmd.world_id)
        if not undo_state.undo_stack:
            raise UndoNothingToUndoError(
                f"No undoable commands available in world '{cmd.world_id}'"
            )

        target_seq = undo_state.undo_stack[-1]
        target_ev = ctx.repo.get_event(cmd.world_id, target_seq)
        if not target_ev.undoable or target_ev.inverse_payload is None:
            raise UndoNothingToUndoError(f"Event seq={target_seq} is not undoable")

        # ADR-001 §5 Known Limitation: refuse undo when subsequent stateful simulation events
        # touched overlapping targets, and direct the author to RestoreSnapshot instead.
        target_set = set(target_ev.affected_targets)
        for later_ev in ctx.repo.list_stateful_simulation_events_after(cmd.world_id, target_seq):
            later_targets = set(later_ev.affected_targets)
            overlap = target_set & later_targets
            if "*" in later_targets or "*" in target_set or overlap:
                raise UndoBlockedBySimulationError(
                    f"Cannot undo event seq={target_seq} ({target_ev.command_type}) because "
                    f"later stateful simulation event seq={later_ev.seq} touched overlapping "
                    f"target(s) {sorted(overlap or later_targets)}. Use RestoreSnapshot instead."
                )

        applier = bus.get_applier(target_ev.command_type)
        applier(ctx, cmd.world_id, target_ev.inverse_payload)

        new_undo = list(undo_state.undo_stack[:-1])
        new_redo = list(undo_state.redo_stack) + [target_seq]
        return HandlerOutput(
            world_id=cmd.world_id,
            forward_payload={
                "reverted_seq": target_seq,
                "reverted_command_type": target_ev.command_type,
            },
            inverse_payload=None,
            undoable=False,
            reverts_seq=target_seq,
            affected_targets=list(target_ev.affected_targets),
            result_data={
                "reverted_seq": target_seq,
                "reverted_command_type": target_ev.command_type,
            },
            custom_undo_stack=new_undo,
            custom_redo_stack=new_redo,
        )

    def _handle_redo(ctx: HandlerContext, cmd: RedoCommand) -> HandlerOutput:
        ctx.repo.get_world(cmd.world_id)
        undo_state = ctx.repo.get_undo_state(cmd.world_id)
        if not undo_state.redo_stack:
            raise RedoNothingToRedoError(
                f"No undone commands available to redo in world '{cmd.world_id}'"
            )

        target_seq = undo_state.redo_stack[-1]
        target_ev = ctx.repo.get_event(cmd.world_id, target_seq)
        applier = bus.get_applier(target_ev.command_type)
        applier(ctx, cmd.world_id, target_ev.forward_payload)

        new_undo = list(undo_state.undo_stack) + [target_seq]
        new_redo = list(undo_state.redo_stack[:-1])
        return HandlerOutput(
            world_id=cmd.world_id,
            forward_payload={
                "reapplied_seq": target_seq,
                "reapplied_command_type": target_ev.command_type,
            },
            inverse_payload=None,
            undoable=False,
            reapplies_seq=target_seq,
            affected_targets=list(target_ev.affected_targets),
            result_data={
                "reapplied_seq": target_seq,
                "reapplied_command_type": target_ev.command_type,
            },
            custom_undo_stack=new_undo,
            custom_redo_stack=new_redo,
        )

    def _handle_create_snapshot(ctx: HandlerContext, cmd: CreateSnapshotCommand) -> HandlerOutput:
        ctx.repo.get_world(cmd.world_id)
        snap_id = cmd.snapshot_id or new_id("snap")
        existing_ids = {s.snapshot_id for s in ctx.repo.list_snapshots(cmd.world_id)}
        if snap_id in existing_ids:
            raise ConflictError(f"Snapshot '{snap_id}' already exists in world '{cmd.world_id}'")

        state_sha256 = compute_current_state_hash(ctx.repo, cmd.world_id)
        bundle = capture_working_state_bundle(ctx.repo, cmd.world_id)
        prev_seq = ctx.seq - 1

        _writers.insert_snapshot(
            ctx.tx,
            world_id=cmd.world_id,
            snapshot_id=snap_id,
            label=cmd.label.strip(),
            description=cmd.description,
            event_seq=prev_seq,
            world_tick=ctx.world_tick,
            canonical_root_sha256=state_sha256,
            state_bundle=bundle,
            created_at=ctx.timestamp,
            is_auto=cmd.is_auto,
            season_key=cmd.season_key,
        )

        pruned_ids: list[str] = []
        if cmd.is_auto:
            clock_cfg = ctx.repo.get_world_clock(cmd.world_id)
            auto_snaps = [s for s in ctx.repo.list_snapshots(cmd.world_id) if s.is_auto]
            keep_recent = max(1, int(clock_cfg.auto_snapshot_keep_recent))
            keep_ids = {s.snapshot_id for s in auto_snaps[-keep_recent:]}
            if clock_cfg.auto_snapshot_keep_one_per_season:
                seen_seasons: set[str] = set()
                for s in auto_snaps:
                    if s.season_key is not None and s.season_key not in seen_seasons:
                        seen_seasons.add(s.season_key)
                        keep_ids.add(s.snapshot_id)
            pruned_ids = [s.snapshot_id for s in auto_snaps if s.snapshot_id not in keep_ids]
            if pruned_ids:
                _writers.delete_snapshots_by_ids(
                    ctx.tx, world_id=cmd.world_id, snapshot_ids=pruned_ids
                )

        payload = {
            "snapshot_id": snap_id,
            "label": cmd.label.strip(),
            "description": cmd.description,
            "is_auto": cmd.is_auto,
            "season_key": cmd.season_key,
            "checkpoint_event_seq": prev_seq,
            "canonical_root_sha256": state_sha256,
            "pruned_auto_snapshot_ids": pruned_ids,
        }
        return HandlerOutput(
            world_id=cmd.world_id,
            forward_payload=payload,
            inverse_payload=None,
            undoable=False,
            affected_targets=[f"snapshot:{snap_id}"],
            result_data={
                "snapshot_id": snap_id,
                "is_auto": cmd.is_auto,
                "season_key": cmd.season_key,
                "canonical_root_sha256": state_sha256,
                "pruned_count": len(pruned_ids),
            },
        )

    def _apply_restore_bundle(ctx: HandlerContext, world_id: str, payload: dict[str, Any]) -> None:
        apply_working_state_bundle(ctx, world_id, payload["state_bundle"])

    def _handle_restore_snapshot(ctx: HandlerContext, cmd: RestoreSnapshotCommand) -> HandlerOutput:
        ctx.repo.get_world(cmd.world_id)
        snap = ctx.repo.get_snapshot(cmd.world_id, cmd.snapshot_id)
        pre_restore_bundle = capture_working_state_bundle(ctx.repo, cmd.world_id)

        fwd = {"snapshot_id": snap.snapshot_id, "state_bundle": snap.state_bundle}
        inv = {"snapshot_id": "pre_restore_state", "state_bundle": pre_restore_bundle}
        _apply_restore_bundle(ctx, cmd.world_id, fwd)
        return HandlerOutput(
            world_id=cmd.world_id,
            forward_payload=fwd,
            inverse_payload=inv,
            undoable=True,
            affected_targets=["*"],
            result_data={"restored_snapshot_id": snap.snapshot_id},
        )

    def _handle_branch_world(
        ctx: HandlerContext, cmd: BranchWorldFromSnapshotCommand
    ) -> HandlerOutput:
        src_world = ctx.repo.get_world(cmd.source_world_id)
        snap = ctx.repo.get_snapshot(cmd.source_world_id, cmd.snapshot_id)
        new_world_id = cmd.new_world_id or new_id("world")
        if new_world_id in {w.world_id for w in ctx.repo.list_worlds()}:
            raise ConflictError(f"World '{new_world_id}' already exists")

        seed = cmd.prng_seed if cmd.prng_seed is not None else src_world.prng_seed
        _writers.insert_world(
            ctx.tx,
            world_id=new_world_id,
            name=cmd.new_world_name.strip(),
            description=cmd.description,
            chunk_size_m=src_world.chunk_size_m,
            prng_seed=seed,
            parent_world_id=src_world.world_id,
            branched_from_event_seq=snap.event_seq,
            branched_from_snapshot_id=snap.snapshot_id,
            timestamp=ctx.timestamp,
        )

        # Copy immutable registered archetypes registered at or before snap.event_seq
        for arch in ctx.repo.list_archetypes(src_world.world_id):
            if arch.registered_event_seq <= snap.event_seq:
                _writers.insert_registered_archetype(
                    ctx.tx,
                    world_id=new_world_id,
                    archetype_id=arch.archetype_id,
                    archetype_version=arch.archetype_version,
                    kind=arch.spec.kind.value,
                    display_name=arch.spec.display_name,
                    description=arch.spec.description,
                    spec_dict=arch.spec.model_dump(mode="json"),
                    spec_sha256=arch.spec_sha256,
                    source_filename=arch.source_filename,
                    registered_event_seq=1,
                    registered_at=arch.registered_at,
                )

        # Copy immutable definitions present in snapshot's definition_statuses
        snap_def_keys = {
            (str(s["definition_id"]), int(s["definition_version"]))
            for s in snap.state_bundle.get("definition_statuses", [])
        }
        for defn in ctx.repo.list_definitions(
            src_world.world_id, include_archived=True, include_retracted=True
        ):
            if (defn.definition_id, defn.definition_version) in snap_def_keys:
                _writers.insert_definition(
                    ctx.tx,
                    world_id=new_world_id,
                    definition_id=defn.definition_id,
                    definition_version=defn.definition_version,
                    archetype_id=defn.archetype_id,
                    archetype_version=defn.archetype_version,
                    name=defn.name,
                    slug=defn.slug,
                    properties=defn.properties,
                    created_event_seq=1,
                    created_at=defn.created_at,
                )

        branched_bundle = dict(snap.state_bundle)
        branched_clock = dict(branched_bundle["clock"])
        branched_clock["prng_seed"] = seed
        branched_bundle["clock"] = branched_clock
        for ref in branched_bundle.get("raster_chunk_refs", []):
            _writers.register_world_raster_blob(
                ctx.tx, world_id=new_world_id, blob_sha256=str(ref["blob_sha256"])
            )
        apply_working_state_bundle(ctx, new_world_id, branched_bundle)

        payload = {
            "new_world_id": new_world_id,
            "new_world_name": cmd.new_world_name.strip(),
            "source_world_id": src_world.world_id,
            "branched_from_snapshot_id": snap.snapshot_id,
            "branched_from_event_seq": snap.event_seq,
        }
        return HandlerOutput(
            world_id=new_world_id,
            forward_payload=payload,
            inverse_payload=None,
            undoable=False,
            affected_targets=[f"world:{new_world_id}"],
            result_data={"world_id": new_world_id},
        )

    bus.register_handler("Undo", _handle_undo)
    bus.register_handler("Redo", _handle_redo)
    bus.register_handler("CreateSnapshot", _handle_create_snapshot)
    bus.register_handler("RestoreSnapshot", _handle_restore_snapshot, applier=_apply_restore_bundle)
    bus.register_handler("BranchWorldFromSnapshot", _handle_branch_world)
