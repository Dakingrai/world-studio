"""SimulationRunner: role/semantic dirty tracking, DAG recalculation, input bindings & explain()."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np

from world_studio.core.clock import (
    WorldClockState,
    derive_seasons_from_astronomy,
    derive_substream_seed,
    resolve_calendar_readout,
    ticks_until_calendar_target,
)
from world_studio.core.commands.bus import CommandBus
from world_studio.core.commands.models import (
    ApplyDerivedSimulationCommand,
    ApplyStatefulTickCommand,
    ConsistencyWarningInput,
    CreateSnapshotCommand,
    DerivedChunkCacheInput,
    DerivedInstancePropertyInput,
    DerivedLayerUpsertInput,
    StatefulRuleWarningBatch,
)
from world_studio.core.errors import NotFoundError, ValidationError
from world_studio.core.types import EpistemicState, ProvenanceValue, canonical_json_bytes
from world_studio.persistence.queries import ReadRepository
from world_studio.schemas_entities.models import (
    DefinitionRecord,
    EventRecord,
    InstanceRecord,
    RasterLayerRecord,
    RegisteredArchetype,
    RelationshipRecord,
    RuleConfigRecord,
    RuleExecutionSnapshot,
    RuleParameterValue,
)
from world_studio.schemas_entities.semantics import (
    ArchetypeRole,
    FieldSemantic,
    RelationshipSemantic,
)
from world_studio.simulation.dag import HaloDependencyDAG, MutationChange, MutationKind
from world_studio.simulation.plugin import (
    ExplainInputTerm,
    ExplainIntermediateTerm,
    ExplainPinComparison,
    ExplainTarget,
    ExplainTrace,
    InputBindingStatus,
    RulePlugin,
    RuleReadContext,
    UpdateMode,
)
from world_studio.simulation.proposals import ProposalValidator
from world_studio.simulation.registry import RuleRegistry
from world_studio.simulation.rules._shared import list_archetypes_with_role
from world_studio.spatial.coords import BBox, chunk_bounds
from world_studio.spatial.geometry import geometry_bbox
from world_studio.spatial.raster import (
    RasterTile,
    compress_wsr1,
    decode_wsr1,
    decompress_wsr1,
    encode_wsr1,
    wsr1_sha256,
)


@dataclass(frozen=True)
class RuleRuntimeStatus:
    rule_id: str
    version: str
    display_name: str
    description: str
    enabled: bool
    halo_meters: float
    parameters: dict[str, RuleParameterValue]
    input_bindings: list[InputBindingStatus]
    has_unbound_inputs: bool
    dirty_chunks: list[tuple[int, int]]
    needs_layer_sync: bool
    needs_entity_evaluation: bool
    direct_upstream: list[str]
    direct_downstream: list[str]
    last_computed_event_seq: int | None


def _geom_dict_to_bbox(geom_raw: Any) -> BBox | None:
    if not isinstance(geom_raw, dict):
        return None
    if all(k in geom_raw for k in ("min_x", "min_y", "max_x", "max_y")):
        return BBox(
            min_x=float(geom_raw["min_x"]),
            min_y=float(geom_raw["min_y"]),
            max_x=float(geom_raw["max_x"]),
            max_y=float(geom_raw["max_y"]),
        )
    return None


def _lookup_archetype_from_snap(
    snap: dict[str, Any] | None,
    archetypes_by_ver: dict[tuple[str, int], RegisteredArchetype],
    latest_arch_by_id: dict[str, RegisteredArchetype],
) -> RegisteredArchetype | None:
    if not isinstance(snap, dict):
        return None
    arch_id = snap.get("archetype_id")
    if not isinstance(arch_id, str) or not arch_id:
        return None
    arch_ver = snap.get("archetype_version")
    if isinstance(arch_ver, int):
        found = archetypes_by_ver.get((arch_id, arch_ver))
        if found is not None:
            return found
    return latest_arch_by_id.get(arch_id)


def _extract_changes_from_payload_pair(
    command_type: str,
    fwd: dict[str, Any],
    inv: dict[str, Any] | None,
    chunk_size_m: float,
    archetypes_by_ver: dict[tuple[str, int], RegisteredArchetype],
    latest_arch_by_id: dict[str, RegisteredArchetype],
    defs_by_ver: dict[tuple[str, int], DefinitionRecord],
) -> list[MutationChange]:
    changes: list[MutationChange] = []

    if command_type == "RasterPatch":
        layer_id = str(fwd.get("layer_id", ""))
        plane = str(fwd.get("plane", "authored"))
        kind: MutationKind = (
            "raster_pin_override" if plane == "pin_override" else "raster_authored"
        )
        for tr in fwd.get("transitions", []):
            if tr.get("old_blob_sha256") == tr.get("new_blob_sha256") and not tr.get(
                "modified_bbox"
            ):
                continue
            mb = tr.get("modified_bbox")
            if isinstance(mb, list) and len(mb) == 4:
                bbox = BBox(float(mb[0]), float(mb[1]), float(mb[2]), float(mb[3]))
            else:
                cb = chunk_bounds(int(tr["cx"]), int(tr["cy"]), chunk_size_m)
                bbox = BBox(cb.min_x, cb.min_y, cb.max_x - 1e-6, cb.max_y - 1e-6)
            changes.append(MutationChange(kind=kind, key=layer_id, bbox=bbox))
        return changes

    if command_type == "ActivateChunks":
        for ch in fwd.get("chunks", []):
            cb = chunk_bounds(int(ch["cx"]), int(ch["cy"]), chunk_size_m)
            bbox = BBox(cb.min_x, cb.min_y, cb.max_x - 1e-6, cb.max_y - 1e-6)
            changes.append(MutationChange(kind="chunk_activated", key="*", bbox=bbox))
        return changes

    if command_type == "CreateRasterLayer":
        layer_id = str(fwd.get("layer_id", ""))
        if layer_id and fwd.get("kind") == "authored":
            changes.append(MutationChange(kind="raster_authored", key=layer_id, bbox=None))
        return changes

    if command_type in (
        "UpsertSingletonInstance",
        "CreateInstance",
        "UpdateInstance",
        "DeleteInstance",
        "MigrateInstanceDefinition",
        "PinInstanceProperty",
        "UnpinInstanceProperty",
    ):
        is_singleton = bool(fwd.get("is_singleton")) or (
            bool(inv.get("is_singleton")) if isinstance(inv, dict) else False
        )
        arch_fwd = _lookup_archetype_from_snap(fwd, archetypes_by_ver, latest_arch_by_id)
        arch_inv = _lookup_archetype_from_snap(inv, archetypes_by_ver, latest_arch_by_id)
        arch = arch_fwd or arch_inv

        if is_singleton:
            if arch is None:
                return changes
            field_to_sem = {
                f.name: f.semantics.value
                for f in arch.spec.instance_fields
                if f.semantics is not None
            }
            fwd_props = fwd.get("properties", {}) if not fwd.get("is_deleted") else {}
            inv_props = (
                inv.get("properties", {})
                if isinstance(inv, dict) and not inv.get("is_deleted")
                else {}
            )
            for fname in sorted(set(fwd_props) | set(inv_props)):
                if fwd_props.get(fname) != inv_props.get(fname) and fname in field_to_sem:
                    changes.append(
                        MutationChange(kind="singleton_semantic", key=field_to_sem[fname])
                    )
            return changes

        roles: set[str] = set()
        for a_cand in (arch_fwd, arch_inv):
            if a_cand is not None:
                for r in a_cand.spec.roles:
                    roles.add(r.value)
        if not roles:
            return changes

        bboxes: list[BBox] = []
        for snap in (fwd, inv):
            if isinstance(snap, dict) and not snap.get("is_deleted"):
                bb = _geom_dict_to_bbox(snap.get("geometry"))
                if bb is not None:
                    bboxes.append(bb)

        for role_val in sorted(roles):
            if bboxes:
                for bb in bboxes:
                    changes.append(
                        MutationChange(kind="instance_role_geometry", key=role_val, bbox=bb)
                    )
            else:
                changes.append(
                    MutationChange(kind="instance_role_properties", key=role_val, bbox=None)
                )
        return changes

    if command_type in ("CreateDefinition", "UpdateDefinition", "SetDefinitionArchival"):
        arch = _lookup_archetype_from_snap(fwd, archetypes_by_ver, latest_arch_by_id)
        if arch is None:
            def_id = fwd.get("definition_id")
            def_ver = fwd.get("definition_version")
            if isinstance(def_id, str) and isinstance(def_ver, int):
                defn = defs_by_ver.get((def_id, def_ver))
                if defn is not None:
                    arch = archetypes_by_ver.get(
                        (defn.archetype_id, defn.archetype_version)
                    ) or latest_arch_by_id.get(defn.archetype_id)
        if arch is not None:
            for r in arch.spec.roles:
                changes.append(MutationChange(kind="definition_role", key=r.value, bbox=None))
        return changes

    if command_type == "UpdateRuleConfig":
        rule_id = str(fwd.get("rule_id") or (inv.get("rule_id") if inv else ""))
        if rule_id:
            changes.append(MutationChange(kind="rule_config", key=rule_id, bbox=None))
        return changes

    if command_type == "RestoreSnapshot":
        changes.append(MutationChange(kind="chunk_activated", key="*", bbox=None))
        return changes

    if command_type in ("StepClock", "ConfigureClock"):
        if (
            inv is None
            or fwd.get("current_tick") != inv.get("current_tick")
            or fwd.get("seconds_per_tick") != inv.get("seconds_per_tick")
        ):
            changes.append(MutationChange(kind="world_clock", key="orbital_day", bbox=None))
        return changes

    if command_type == "ApplyStatefulTick":
        if fwd.get("current_tick") != fwd.get("previous_tick"):
            changes.append(MutationChange(kind="world_clock", key="orbital_day", bbox=None))
        seen_roles: set[str] = set()
        for mut in fwd.get("mutated_instances", ()):
            arch_id = mut.get("archetype_id") if isinstance(mut, dict) else None
            if isinstance(arch_id, str) and arch_id in latest_arch_by_id:
                for r in latest_arch_by_id[arch_id].spec.roles:
                    if r.value not in seen_roles:
                        seen_roles.add(r.value)
                        changes.append(
                            MutationChange(kind="instance_role_properties", key=r.value, bbox=None)
                        )
        return changes

    return changes


def _extract_event_changes(
    ev: EventRecord,
    events_by_seq: dict[int, EventRecord],
    repo: ReadRepository,
    world_id: str,
    chunk_size_m: float,
    archetypes_by_ver: dict[tuple[str, int], RegisteredArchetype],
    latest_arch_by_id: dict[str, RegisteredArchetype],
    defs_by_ver: dict[tuple[str, int], DefinitionRecord],
) -> list[MutationChange]:
    if ev.actor_kind == "simulation" and ev.simulation_mode == "stateless_derived":
        return []

    target_ev = ev
    if ev.command_type == "Undo" and ev.reverts_seq is not None:
        target_ev = events_by_seq.get(ev.reverts_seq) or repo.get_event(world_id, ev.reverts_seq)
    elif ev.command_type == "Redo" and ev.reapplies_seq is not None:
        target_ev = events_by_seq.get(ev.reapplies_seq) or repo.get_event(
            world_id, ev.reapplies_seq
        )

    return _extract_changes_from_payload_pair(
        target_ev.command_type,
        target_ev.forward_payload,
        target_ev.inverse_payload,
        chunk_size_m,
        archetypes_by_ver,
        latest_arch_by_id,
        defs_by_ver,
    )


def _compute_input_bindings(plugin: RulePlugin, ctx: RuleReadContext) -> list[InputBindingStatus]:
    bindings: list[InputBindingStatus] = []
    layers = {ly.layer_id: ly for ly in ctx.repo.list_raster_layers(ctx.world_id)}

    for in_ref in plugin.metadata.inputs:
        if in_ref.kind == "world_clock":
            bindings.append(
                InputBindingStatus(
                    kind=in_ref.kind,
                    key=in_ref.key,
                    status="bound",
                    matched_sources=["world_clock"],
                    message=f"Bound to world_clock ({in_ref.key})",
                )
            )
        elif in_ref.kind == "singleton_semantic":
            sem = FieldSemantic(in_ref.key)
            sb = ctx.get_singleton_semantic(sem)
            if not sb.is_bound:
                bindings.append(
                    InputBindingStatus(
                        kind=in_ref.kind,
                        key=in_ref.key,
                        status="optional_unbound" if in_ref.optional else "unbound",
                        matched_sources=[],
                        message=(
                            f"Optional semantic '{in_ref.key}' not declared; unmodulated baseline active"
                            if in_ref.optional
                            else f"No registered singleton archetype declares semantics '{in_ref.key}'"
                        ),
                    )
                )
            elif not sb.is_known:
                src = f"{sb.archetype_id}@v{sb.archetype_version}.{sb.field_name}"
                bindings.append(
                    InputBindingStatus(
                        kind=in_ref.kind,
                        key=in_ref.key,
                        status="bound_unknown",
                        matched_sources=[src],
                        message=f"Declared on {src}, but value is currently unknown",
                    )
                )
            else:
                src = f"{sb.archetype_id}@v{sb.archetype_version}.{sb.field_name}"
                bindings.append(
                    InputBindingStatus(
                        kind=in_ref.kind,
                        key=in_ref.key,
                        status="bound",
                        matched_sources=[src],
                        message=f"Bound to {src}",
                    )
                )
        elif in_ref.kind == "raster_layer":
            ly = layers.get(in_ref.key)
            if ly is None:
                bindings.append(
                    InputBindingStatus(
                        kind=in_ref.kind,
                        key=in_ref.key,
                        status="unbound",
                        matched_sources=[],
                        message=f"Raster layer '{in_ref.key}' has not been created yet",
                    )
                )
            else:
                bindings.append(
                    InputBindingStatus(
                        kind=in_ref.kind,
                        key=in_ref.key,
                        status="bound",
                        matched_sources=[f"{ly.layer_id} ({ly.kind})"],
                        message=f"Bound to {ly.kind} raster layer '{ly.layer_id}'",
                    )
                )
        elif in_ref.kind == "raster_layer_prefix":
            matched_layers = sorted(
                lid for lid in layers if lid.startswith(in_ref.key)
            )
            if not matched_layers:
                bindings.append(
                    InputBindingStatus(
                        kind=in_ref.kind,
                        key=in_ref.key,
                        status="unbound",
                        matched_sources=[],
                        message=f"No derived raster layers matching '{in_ref.key}*' exist yet",
                    )
                )
            else:
                bindings.append(
                    InputBindingStatus(
                        kind=in_ref.kind,
                        key=in_ref.key,
                        status="bound",
                        matched_sources=matched_layers,
                        message=f"Bound to {len(matched_layers)} raster layer(s)",
                    )
                )
        elif in_ref.kind in ("instance_role", "definition_role"):
            role = ArchetypeRole(in_ref.key)
            matched_archs = list_archetypes_with_role(ctx, role)
            if not matched_archs:
                bindings.append(
                    InputBindingStatus(
                        kind=in_ref.kind,
                        key=in_ref.key,
                        status="optional_unbound" if in_ref.optional else "unbound",
                        matched_sources=[],
                        message=f"0 registered archetypes declare role '{in_ref.key}'",
                    )
                )
            else:
                srcs = [f"{a.archetype_id}@v{a.archetype_version}" for a in matched_archs]
                bindings.append(
                    InputBindingStatus(
                        kind=in_ref.kind,
                        key=in_ref.key,
                        status="bound",
                        matched_sources=srcs,
                        message=f"Bound to {len(srcs)} archetype(s) declaring role '{in_ref.key}'",
                    )
                )
        elif in_ref.kind == "relationship_semantic":
            rsem = RelationshipSemantic(in_ref.key)
            latest_archs: dict[str, RegisteredArchetype] = {}
            for a in ctx.repo.list_archetypes(ctx.world_id):
                cur = latest_archs.get(a.archetype_id)
                if cur is None or a.archetype_version > cur.archetype_version:
                    latest_archs[a.archetype_id] = a
            rel_srcs: list[str] = []
            for _, a in sorted(latest_archs.items()):
                for rspec in a.spec.relationships:
                    if rspec.semantics == rsem:
                        rel_srcs.append(f"{a.archetype_id}@v{a.archetype_version}.{rspec.name}")
            if not rel_srcs:
                bindings.append(
                    InputBindingStatus(
                        kind=in_ref.kind,
                        key=in_ref.key,
                        status="optional_unbound" if in_ref.optional else "unbound",
                        matched_sources=[],
                        message=f"0 registered archetypes declare relationship semantics '{in_ref.key}'",
                    )
                )
            else:
                bindings.append(
                    InputBindingStatus(
                        kind=in_ref.kind,
                        key=in_ref.key,
                        status="bound",
                        matched_sources=rel_srcs,
                        message=f"Bound to {len(rel_srcs)} declared relationship(s) for '{in_ref.key}'",
                    )
                )
    return bindings


class SimulationRunner:
    """Orchestrates halo-aware DAG invalidation, pure rule evaluation, and explainability."""

    def __init__(
        self,
        *,
        bus: CommandBus,
        repo: ReadRepository,
        registry: RuleRegistry,
    ) -> None:
        self._bus = bus
        self._repo = repo
        self._registry = registry
        self._dag = HaloDependencyDAG(registry)

    @property
    def registry(self) -> RuleRegistry:
        return self._registry

    @property
    def dag(self) -> HaloDependencyDAG:
        return self._dag

    def _build_read_context(
        self,
        bound_repo: ReadRepository,
        world_id: str,
        plugin: RulePlugin,
        configured_params: dict[str, Any] | None,
    ) -> RuleReadContext:
        world = bound_repo.get_world(world_id)
        clock = bound_repo.get_world_clock(world_id)
        resolved = plugin.resolve_parameters(configured_params)
        eff_halo = plugin.effective_halo_meters(configured_params)
        return RuleReadContext(
            repo=bound_repo,
            world=world,
            clock=clock,
            rule_id=plugin.metadata.rule_id,
            rule_version=plugin.metadata.version,
            parameters=resolved,
            effective_halo_meters=eff_halo,
        )

    def inspect_rule_states(self, world_id: str) -> list[RuleRuntimeStatus]:
        """Inspect per-rule enabled status, input bindings, DAG links, and dirty chunks."""
        with self._repo.snapshot_session() as repo:
            world = repo.get_world(world_id)
            active_list = repo.list_active_chunks(world_id)
            active_set = set(active_list)
            configs_by_id = {rc.rule_id: rc for rc in repo.list_rule_configs(world_id)}
            cache_rows = repo.list_derived_cache_metadata(world_id)

            all_archs = repo.list_archetypes(world_id)
            archetypes_by_ver = {
                (a.archetype_id, a.archetype_version): a for a in all_archs
            }
            latest_arch_by_id: dict[str, RegisteredArchetype] = {}
            for a in all_archs:
                cur = latest_arch_by_id.get(a.archetype_id)
                if cur is None or a.archetype_version > cur.archetype_version:
                    latest_arch_by_id[a.archetype_id] = a
            defs_by_ver = {
                (d.definition_id, d.definition_version): d
                for d in repo.list_definitions(
                    world_id, include_archived=True, include_retracted=True
                )
            }

            cache_by_layer_chunk: dict[tuple[str, int, int], dict[str, Any]] = {
                (str(r["layer_id"]), int(r["cx"]), int(r["cy"])): r for r in cache_rows
            }
            existing_derived_layers_by_rule: dict[str, set[str]] = {}
            for ly in repo.list_raster_layers(world_id):
                if ly.kind == "derived" and ly.producing_rule_id:
                    existing_derived_layers_by_rule.setdefault(ly.producing_rule_id, set()).add(
                        ly.layer_id
                    )

            resolved_params_by_rule: dict[str, dict[str, RuleParameterValue]] = {}
            enabled_by_rule: dict[str, bool] = {}
            target_layers_by_rule: dict[str, list[str]] = {}
            produces_rasters_by_rule: dict[str, bool] = {}
            needs_layer_sync_by_rule: dict[str, bool] = {}
            input_bindings_by_rule: dict[str, list[InputBindingStatus]] = {}

            for rid in self._dag.topological_order():
                plugin = self._registry.get(rid)
                rc = configs_by_id.get(rid)
                enabled_by_rule[rid] = rc.enabled if rc is not None else True
                raw_params = dict(rc.parameters) if rc is not None else None
                ctx = self._build_read_context(repo, world_id, plugin, raw_params)
                resolved_params_by_rule[rid] = ctx.parameters
                input_bindings_by_rule[rid] = _compute_input_bindings(plugin, ctx)
                specs = plugin.target_layer_specs(ctx)
                lids = [s.layer_id for s in specs]
                target_layers_by_rule[rid] = lids
                produces_rasters = any(
                    o.kind in ("raster_layer", "raster_layer_prefix")
                    for o in plugin.metadata.outputs
                )
                produces_rasters_by_rule[rid] = produces_rasters
                needs_layer_sync_by_rule[rid] = (
                    set(lids) != existing_derived_layers_by_rule.get(rid, set())
                    if produces_rasters
                    else False
                )

            all_events = repo.list_events(world_id)
            events_by_seq = {ev.seq: ev for ev in all_events}
            last_sim_seq_by_rule: dict[str, int] = {}
            for ev in all_events:
                if ev.command_type in ("ApplyDerivedSimulation", "RecordSimulationEvent"):
                    ev_rid = str(ev.forward_payload.get("rule_id", ""))
                    if ev_rid:
                        last_sim_seq_by_rule[ev_rid] = ev.seq
                elif ev.command_type == "ApplyStatefulTick":
                    for rs in ev.forward_payload.get("rule_snapshots", ()):
                        if isinstance(rs, dict) and rs.get("rule_id"):
                            last_sim_seq_by_rule[str(rs["rule_id"])] = ev.seq

            is_stateful_by_rule: dict[str, bool] = {
                rid: (self._registry.get(rid).metadata.update_mode == UpdateMode.STATEFUL_TICK)
                for rid in self._dag.topological_order()
            }

            base_dirty_by_rule: dict[str, set[tuple[int, int]]] = {
                rid: set() for rid in self._dag.topological_order()
            }
            min_clean_seq_by_rule: dict[str, int | None] = {}
            max_computed_seq_by_rule: dict[str, int | None] = {}

            for rid in self._dag.topological_order():
                plugin = self._registry.get(rid)
                if is_stateful_by_rule[rid]:
                    min_clean_seq_by_rule[rid] = None
                    max_computed_seq_by_rule[rid] = last_sim_seq_by_rule.get(rid)
                    continue
                expected_params_hash = hashlib.sha256(
                    canonical_json_bytes(resolved_params_by_rule[rid])
                ).hexdigest()
                lids = target_layers_by_rule[rid]

                if produces_rasters_by_rule[rid]:
                    clean_seqs: list[int] = []
                    all_seqs: list[int] = []
                    for lid in lids:
                        for cx, cy in active_list:
                            row = cache_by_layer_chunk.get((lid, cx, cy))
                            if row is None:
                                base_dirty_by_rule[rid].add((cx, cy))
                                continue
                            seq_val = row["computed_at_event_seq"]
                            if seq_val is not None:
                                all_seqs.append(int(seq_val))
                            if (
                                bool(row["is_dirty"])
                                or row["rule_version"] != plugin.metadata.version
                                or row["params_hash"] != expected_params_hash
                                or seq_val is None
                            ):
                                base_dirty_by_rule[rid].add((cx, cy))
                            else:
                                clean_seqs.append(int(seq_val))
                    min_clean_seq_by_rule[rid] = min(clean_seqs) if clean_seqs else None
                    max_computed_seq_by_rule[rid] = (
                        max(all_seqs) if all_seqs else last_sim_seq_by_rule.get(rid)
                    )
                else:
                    last_seq = last_sim_seq_by_rule.get(rid)
                    # Check if rule_configs changed parameters after last_seq
                    rc = configs_by_id.get(rid)
                    if rc is not None and (last_seq is None or rc.updated_event_seq > last_seq):
                        min_clean_seq_by_rule[rid] = None
                    else:
                        min_clean_seq_by_rule[rid] = last_seq
                    max_computed_seq_by_rule[rid] = last_seq

            known_clean_seqs = [
                s
                for rid, s in min_clean_seq_by_rule.items()
                if not is_stateful_by_rule[rid] and s is not None
            ]
            earliest_seq = min(known_clean_seqs) if known_clean_seqs else 0
            recent_events = [ev for ev in all_events if ev.seq > earliest_seq]

            entity_dirty_by_rule: dict[str, bool] = {
                rid: (
                    not is_stateful_by_rule[rid]
                    and not produces_rasters_by_rule[rid]
                    and min_clean_seq_by_rule[rid] is None
                )
                for rid in self._dag.topological_order()
            }

            for ev in recent_events:
                ev_changes = _extract_event_changes(
                    ev,
                    events_by_seq,
                    repo,
                    world_id,
                    world.chunk_size_m,
                    archetypes_by_ver,
                    latest_arch_by_id,
                    defs_by_ver,
                )
                if not ev_changes:
                    continue

                # 1. Direct entity-rule dirtying (independent of active_chunks, so instances in
                #    uncharted chunks ALWAYS dirty eco.plant_instance_check!)
                for rid in self._dag.topological_order():
                    if not is_stateful_by_rule[rid] and not produces_rasters_by_rule[rid]:
                        last_seq = min_clean_seq_by_rule.get(rid) or 0
                        if last_seq < ev.seq and any(
                            self._dag.change_matches_rule(ch, rid) for ch in ev_changes
                        ):
                            entity_dirty_by_rule[rid] = True

                # 2. Spatial raster-rule cross-chunk halo invalidation
                if active_set:
                    ev_dirty = self._dag.compute_dirty_chunks(
                        changes=ev_changes,
                        chunk_size_m=world.chunk_size_m,
                        active_chunks=active_set,
                        rule_parameters=resolved_params_by_rule,
                    )
                    for rid, hit_chunks in ev_dirty.items():
                        if is_stateful_by_rule[rid]:
                            continue
                        if produces_rasters_by_rule[rid]:
                            lids = target_layers_by_rule[rid]
                            for cx, cy in hit_chunks:
                                for lid in lids:
                                    row = cache_by_layer_chunk.get((lid, cx, cy))
                                    row_seq = (
                                        int(row["computed_at_event_seq"])
                                        if row is not None
                                        and row["computed_at_event_seq"] is not None
                                        else 0
                                    )
                                    if row_seq < ev.seq:
                                        base_dirty_by_rule[rid].add((cx, cy))
                        else:
                            last_seq = min_clean_seq_by_rule.get(rid) or 0
                            if last_seq < ev.seq:
                                entity_dirty_by_rule[rid] = True

            # Propagate dirty chunks AND computed_at_event_seq watermarks transitively down the DAG
            final_dirty: dict[str, set[tuple[int, int]]] = {
                rid: set(base_dirty_by_rule[rid]) for rid in self._dag.topological_order()
            }
            for rid in self._dag.topological_order():
                if is_stateful_by_rule[rid]:
                    continue
                plugin = self._registry.get(rid)
                halo_m = plugin.effective_halo_meters(resolved_params_by_rule[rid])
                down_lids = target_layers_by_rule[rid]

                for up_id in self._dag.direct_upstream(rid):
                    up_chunks = final_dirty[up_id]
                    up_lids = target_layers_by_rule[up_id]
                    up_max_seq = max_computed_seq_by_rule.get(up_id) or 0

                    if not produces_rasters_by_rule[rid]:
                        down_clean_seq = min_clean_seq_by_rule.get(rid) or 0
                        if (
                            up_chunks
                            or needs_layer_sync_by_rule.get(up_id, False)
                            or up_max_seq > down_clean_seq
                        ):
                            entity_dirty_by_rule[rid] = True
                        continue

                    # Propagate dirty upstream chunks
                    if up_chunks:
                        if halo_m == 0.0:
                            final_dirty[rid].update(up_chunks)
                        else:
                            for ucx, ucy in up_chunks:
                                cb = chunk_bounds(ucx, ucy, world.chunk_size_m).expanded(halo_m)
                                for acx, acy in active_set:
                                    if cb.intersects(chunk_bounds(acx, acy, world.chunk_size_m)):
                                        final_dirty[rid].add((acx, acy))

                    # Also check watermark skew (e.g. upstream recomputed after cache GC)
                    if produces_rasters_by_rule[up_id] and up_lids and down_lids:
                        for ucx, ucy in active_list:
                            up_chunk_seq = max(
                                (
                                    int(cache_by_layer_chunk[(ulid, ucx, ucy)]["computed_at_event_seq"])
                                    for ulid in up_lids
                                    if (ulid, ucx, ucy) in cache_by_layer_chunk
                                    and cache_by_layer_chunk[(ulid, ucx, ucy)][
                                        "computed_at_event_seq"
                                    ]
                                    is not None
                                ),
                                default=0,
                            )
                            if up_chunk_seq <= 0:
                                continue
                            affected_down = (
                                [(ucx, ucy)]
                                if halo_m == 0.0
                                else [
                                    (acx, acy)
                                    for acx, acy in active_list
                                    if chunk_bounds(ucx, ucy, world.chunk_size_m)
                                    .expanded(halo_m)
                                    .intersects(chunk_bounds(acx, acy, world.chunk_size_m))
                                ]
                            )
                            for dcx, dcy in affected_down:
                                for dlid in down_lids:
                                    drow = cache_by_layer_chunk.get((dlid, dcx, dcy))
                                    dseq = (
                                        int(drow["computed_at_event_seq"])
                                        if drow is not None
                                        and drow["computed_at_event_seq"] is not None
                                        else 0
                                    )
                                    if dseq < up_chunk_seq:
                                        final_dirty[rid].add((dcx, dcy))

            statuses: list[RuleRuntimeStatus] = []
            for rid in self._dag.topological_order():
                plugin = self._registry.get(rid)
                ib = input_bindings_by_rule[rid]
                has_unbound = any(b.status == "unbound" for b in ib)
                statuses.append(
                    RuleRuntimeStatus(
                        rule_id=rid,
                        version=plugin.metadata.version,
                        display_name=plugin.metadata.display_name,
                        description=plugin.metadata.description,
                        enabled=enabled_by_rule[rid],
                        halo_meters=plugin.effective_halo_meters(resolved_params_by_rule[rid]),
                        parameters=resolved_params_by_rule[rid],
                        input_bindings=ib,
                        has_unbound_inputs=has_unbound,
                        dirty_chunks=sorted(final_dirty[rid]),
                        needs_layer_sync=needs_layer_sync_by_rule[rid],
                        needs_entity_evaluation=entity_dirty_by_rule[rid],
                        direct_upstream=self._dag.direct_upstream(rid),
                        direct_downstream=self._dag.direct_downstream(rid),
                        last_computed_event_seq=max_computed_seq_by_rule[rid],
                    )
                )
            return statuses

    def recalculate(
        self,
        world_id: str,
        *,
        only_dirty: bool = True,
        rule_ids: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Execute dirty (or all) enabled rules in topological DAG order via CommandBus."""
        statuses = {s.rule_id: s for s in self.inspect_rule_states(world_id)}
        active_chunks = self._repo.list_active_chunks(world_id)
        allowed_set = set(rule_ids) if rule_ids is not None else None
        executed_runs: list[dict[str, Any]] = []

        for rid in self._dag.topological_order():
            if allowed_set is not None and rid not in allowed_set:
                continue
            st = statuses[rid]
            if not st.enabled:
                continue

            plugin = self._registry.get(rid)
            if plugin.metadata.update_mode == UpdateMode.STATEFUL_TICK:
                continue
            produces_rasters = any(
                o.kind in ("raster_layer", "raster_layer_prefix") for o in plugin.metadata.outputs
            )

            if only_dirty:
                if produces_rasters:
                    if not st.dirty_chunks and not st.needs_layer_sync:
                        continue
                    target_chunks = st.dirty_chunks
                else:
                    if not st.needs_entity_evaluation:
                        continue
                    target_chunks = []
            else:
                target_chunks = active_chunks

            with self._repo.snapshot_session() as snap_repo:
                ctx = self._build_read_context(snap_repo, world_id, plugin, st.parameters)
                eval_res = plugin.evaluate(ctx, target_chunks=target_chunks)
                params_sha = ctx.params_sha256()
                prng_seed = derive_substream_seed(
                    ctx.world.prng_seed,
                    f"{rid}@{plugin.metadata.version}",
                    tick=ctx.clock.current_tick,
                )

            chunk_inputs: list[DerivedChunkCacheInput] = []
            hash_items: list[str] = []
            for cr in sorted(eval_res.chunk_results, key=lambda c: (c.layer_id, c.cx, c.cy)):
                raw_wsr = encode_wsr1(cr.tile)
                sha = wsr1_sha256(raw_wsr)
                chunk_inputs.append(
                    DerivedChunkCacheInput(
                        layer_id=cr.layer_id,
                        cx=cr.cx,
                        cy=cr.cy,
                        cells_per_side=cr.tile.cells_per_side,
                        blob_sha256=sha,
                        compressed_wsr1=compress_wsr1(raw_wsr),
                    )
                )
                hash_items.append(f"chunk:{cr.layer_id}:{cr.cx}:{cr.cy}:{sha}")

            warn_inputs = [
                ConsistencyWarningInput(
                    warning_id=w.warning_id,
                    severity=w.severity,
                    target_kind=w.target_kind,
                    target_id=w.target_id,
                    x_m=w.x_m,
                    y_m=w.y_m,
                    code=w.code,
                    message=w.message,
                    details=w.details,
                )
                for w in sorted(eval_res.warnings, key=lambda w: w.warning_id)
            ]
            for w in warn_inputs:
                hash_items.append(f"warn:{w.warning_id}:{w.code}")

            prop_inputs = [
                DerivedInstancePropertyInput(
                    instance_id=iid,
                    field_name=fname,
                    derived_value=dval,
                )
                for iid, fname, dval in sorted(
                    eval_res.instance_property_updates, key=lambda x: (x[0], x[1])
                )
            ]
            for p in prop_inputs:
                hash_items.append(f"prop:{p.instance_id}:{p.field_name}:{p.derived_value!r}")

            output_sha256 = hashlib.sha256("\n".join(hash_items).encode()).hexdigest()

            cmd = ApplyDerivedSimulationCommand(
                world_id=world_id,
                rule_snapshot=RuleExecutionSnapshot(
                    rule_id=rid,
                    rule_version=plugin.metadata.version,
                    params_sha256=params_sha,
                    prng_seed=prng_seed,
                ),
                derived_layers=[
                    DerivedLayerUpsertInput(
                        layer_id=dl.layer_id,
                        name=dl.name,
                        cell_size_m=dl.cell_size_m,
                        si_unit=dl.si_unit,
                        value_min=dl.value_min,
                        value_max=dl.value_max,
                        target_definition_id=dl.target_definition_id,
                        target_definition_version=dl.target_definition_version,
                    )
                    for dl in eval_res.derived_layers
                ],
                prune_layer_ids=eval_res.prune_layer_ids,
                chunk_outputs=chunk_inputs,
                instance_property_updates=prop_inputs,
                replace_warnings=eval_res.replace_warnings_for_rule,
                warnings=warn_inputs,
                output_sha256=output_sha256,
            )
            cmd_res = self._bus.execute(cmd)
            executed_runs.append(cmd_res.data)

            # Re-inspect statuses so downstream rules see updated watermarks & layers
            statuses = {s.rule_id: s for s in self.inspect_rule_states(world_id)}

        return executed_runs

    def _effective_cadence_ticks(
        self,
        plugin: RulePlugin,
        resolved_params: dict[str, RuleParameterValue],
        clock: WorldClockState,
        day_len_pv: Any,
    ) -> int:
        meta = plugin.metadata
        if meta.cadence_param_name is not None:
            raw = resolved_params.get(meta.cadence_param_name, meta.cadence_ticks)
            if isinstance(raw, int) and not isinstance(raw, bool):
                return max(1, raw)
        if meta.cadence_mode == "per_world_day":
            if (
                day_len_pv is not None
                and day_len_pv.epistemic_state != EpistemicState.UNKNOWN
                and isinstance(day_len_pv.value, (int, float))
                and float(day_len_pv.value) > 0.0
            ):
                return max(1, int(round(float(day_len_pv.value) / float(clock.seconds_per_tick))))
            return 1
        return max(1, int(meta.cadence_ticks))

    def advance_ticks(
        self,
        world_id: str,
        *,
        ticks: int | None = None,
        until: Literal["next_day", "next_season"] | None = None,
    ) -> dict[str, Any]:
        """Advance the active WorldClock deterministically by N ticks or until next_day/next_season (ADR-004 / ADR-005)."""
        if (ticks is None) == (until is None):
            raise ValidationError("Specify exactly one of 'ticks' or 'until'")

        init_clock = self._repo.get_world_clock(world_id)
        start_tick = init_clock.current_tick
        if until is not None:
            day_len_pv, days_yr_pv, seasons_pv = self._repo.get_calendar_semantic_pvs(world_id)
            resolved_ticks = ticks_until_calendar_target(
                init_clock,
                until,
                day_length_pv=day_len_pv,
                days_per_year_pv=days_yr_pv,
                seasons_pv=seasons_pv,
            )
        else:
            assert ticks is not None
            if ticks < 1:
                raise ValidationError(f"ticks must be >= 1, got {ticks}")
            resolved_ticks = int(ticks)

        total_proposals = 0
        total_auto_snapshots = 0

        for _ in range(resolved_ticks):
            tick_info = self._execute_single_stateful_tick(world_id)
            total_proposals += tick_info["proposal_count"]
            total_auto_snapshots += tick_info["auto_snapshot_created"]

        final_clock = self._repo.get_world_clock(world_id)
        final_cal = self._repo.get_calendar_readout(world_id)
        return {
            "world_id": world_id,
            "start_tick": start_tick,
            "end_tick": final_clock.current_tick,
            "advanced_ticks": resolved_ticks,
            "proposal_count": total_proposals,
            "auto_snapshots_created": total_auto_snapshots,
            "calendar": final_cal.model_dump(mode="json"),
        }

    def _execute_single_stateful_tick(self, world_id: str) -> dict[str, Any]:
        with self._repo.snapshot_session() as snap_repo:
            world = snap_repo.get_world(world_id)
            prev_clock = snap_repo.get_world_clock(world_id)
            tau = prev_clock.current_tick + 1
            next_clock = prev_clock.model_copy(
                update={
                    "current_tick": tau,
                    "prng_step_counter": prev_clock.prng_step_counter + 1,
                }
            )

            day_len_pv, days_yr_pv, seasons_pv = snap_repo.get_calendar_semantic_pvs(world_id)
            prev_cal = resolve_calendar_readout(
                prev_clock,
                day_length_pv=day_len_pv,
                days_per_year_pv=days_yr_pv,
                seasons_pv=seasons_pv,
            )
            next_cal = resolve_calendar_readout(
                next_clock,
                day_length_pv=day_len_pv,
                days_per_year_pv=days_yr_pv,
                seasons_pv=seasons_pv,
            )

            configs_by_id = {rc.rule_id: rc for rc in snap_repo.list_rule_configs(world_id)}
            active_chunks = snap_repo.list_active_chunks(world_id)
            tick_cache: dict[str, Any] = {}

            # Refresh seasonal env.soil_moisture inside this tick when active chunks exist
            # and either the orbital day changed or cache rows are missing/dirty.
            staged_tiles: dict[tuple[str, int, int], RasterTile] = {}
            derived_layer_inputs: list[DerivedLayerUpsertInput] = []
            derived_chunk_inputs: list[DerivedChunkCacheInput] = []
            derived_rid: str | None = None
            derived_rver: str | None = None
            derived_psha: str | None = None

            sm_plugin = self._registry.find("env.soil_moisture")
            sm_cfg = configs_by_id.get("env.soil_moisture")
            sm_enabled = sm_cfg.enabled if sm_cfg is not None else True
            if sm_plugin is not None and sm_enabled and active_chunks:
                sm_params = sm_plugin.resolve_parameters(
                    dict(sm_cfg.parameters) if sm_cfg is not None else None
                )
                sm_ctx = RuleReadContext(
                    repo=snap_repo,
                    world=world,
                    clock=next_clock,
                    rule_id=sm_plugin.metadata.rule_id,
                    rule_version=sm_plugin.metadata.version,
                    parameters=sm_params,
                    effective_halo_meters=sm_plugin.effective_halo_meters(
                        dict(sm_cfg.parameters) if sm_cfg is not None else None
                    ),
                    shared_cache=tick_cache,
                )
                amp_bind = sm_ctx.get_singleton_semantic(
                    FieldSemantic.SEASONAL_RAINFALL_AMPLITUDE
                )
                seasonality_active = (
                    amp_bind.is_known
                    and isinstance(amp_bind.provenance.value, (int, float))
                    and float(amp_bind.provenance.value) > 0.0
                )
                day_changed = prev_cal.day_of_year != next_cal.day_of_year
                cache_meta = {
                    (str(r["layer_id"]), int(r["cx"]), int(r["cy"])): r
                    for r in snap_repo.list_derived_cache_metadata(world_id)
                }
                missing_or_dirty = any(
                    ("soil_moisture", cx, cy) not in cache_meta
                    or bool(cache_meta[("soil_moisture", cx, cy)]["is_dirty"])
                    for cx, cy in active_chunks
                )
                if missing_or_dirty or (seasonality_active and day_changed):
                    sm_res = sm_plugin.evaluate(sm_ctx, target_chunks=active_chunks)
                    derived_rid = sm_plugin.metadata.rule_id
                    derived_rver = sm_plugin.metadata.version
                    derived_psha = sm_ctx.params_sha256()
                    derived_layer_inputs = [
                        DerivedLayerUpsertInput(
                            layer_id=dl.layer_id,
                            name=dl.name,
                            cell_size_m=dl.cell_size_m,
                            si_unit=dl.si_unit,
                            value_min=dl.value_min,
                            value_max=dl.value_max,
                            target_definition_id=dl.target_definition_id,
                            target_definition_version=dl.target_definition_version,
                        )
                        for dl in sm_res.derived_layers
                    ]
                    for cr in sorted(
                        sm_res.chunk_results, key=lambda c: (c.layer_id, c.cx, c.cy)
                    ):
                        staged_tiles[(cr.layer_id, cr.cx, cr.cy)] = cr.tile
                        raw_wsr = encode_wsr1(cr.tile)
                        derived_chunk_inputs.append(
                            DerivedChunkCacheInput(
                                layer_id=cr.layer_id,
                                cx=cr.cx,
                                cy=cr.cy,
                                cells_per_side=cr.tile.cells_per_side,
                                blob_sha256=wsr1_sha256(raw_wsr),
                                compressed_wsr1=compress_wsr1(raw_wsr),
                            )
                        )

            validator = ProposalValidator(repo=snap_repo, world_id=world_id)
            proposal_outcomes: list[dict[str, Any]] = []
            warning_batches: list[StatefulRuleWarningBatch] = []
            rule_snapshots: list[RuleExecutionSnapshot] = []

            for rid in self._dag.topological_order():
                plugin = self._registry.get(rid)
                if plugin.metadata.update_mode != UpdateMode.STATEFUL_TICK:
                    continue
                rc = configs_by_id.get(rid)
                enabled = rc.enabled if rc is not None else True
                if not enabled:
                    continue
                raw_params = dict(rc.parameters) if rc is not None else None
                resolved_params = plugin.resolve_parameters(raw_params)
                eff_cadence = self._effective_cadence_ticks(
                    plugin, resolved_params, next_clock, day_len_pv
                )
                if tau % eff_cadence != 0:
                    continue

                ctx = RuleReadContext(
                    repo=snap_repo,
                    world=world,
                    clock=next_clock,
                    rule_id=rid,
                    rule_version=plugin.metadata.version,
                    parameters=resolved_params,
                    effective_halo_meters=plugin.effective_halo_meters(raw_params),
                    effective_cadence_ticks=eff_cadence,
                    staged_instances=validator.staged_instances,
                    staged_derived_tiles=staged_tiles if staged_tiles else None,
                    shared_cache=tick_cache,
                )
                tick_res = plugin.evaluate_tick(ctx)
                for prop in tick_res.proposals:
                    outcome = validator.apply_proposal(prop)
                    proposal_outcomes.append(outcome.model_dump(mode="json"))

                rule_warns = sorted(
                    validator.warnings_for_rule(rid), key=lambda w: w.warning_id
                )
                if tick_res.replace_warnings_for_rule or rule_warns:
                    warning_batches.append(
                        StatefulRuleWarningBatch(
                            rule_id=rid,
                            replace_for_rule=tick_res.replace_warnings_for_rule,
                            warnings=rule_warns,
                        )
                    )

                rule_snapshots.append(
                    RuleExecutionSnapshot(
                        rule_id=rid,
                        rule_version=plugin.metadata.version,
                        params_sha256=ctx.params_sha256(),
                        prng_seed=derive_substream_seed(
                            world.prng_seed,
                            f"{rid}@{plugin.metadata.version}",
                            tick=tau,
                        ),
                    )
                )

            mutated_inputs = validator.mutated_instance_inputs()

        self._bus.execute(
            ApplyStatefulTickCommand(
                world_id=world_id,
                next_tick=tau,
                next_prng_step_counter=next_clock.prng_step_counter,
                derived_layers=derived_layer_inputs,
                derived_chunk_outputs=derived_chunk_inputs,
                derived_rule_id=derived_rid,
                derived_rule_version=derived_rver,
                derived_params_sha256=derived_psha,
                instance_mutations=mutated_inputs,
                warning_batches=warning_batches,
                proposal_outcomes=proposal_outcomes,
                rule_snapshots=rule_snapshots,
            )
        )

        # Tiered Auto-Snapshot & Retention Check (ADR-004 §2.2)
        auto_created = 0
        interval = next_clock.auto_snapshot_interval_ticks
        if interval is not None:
            season_key = (
                f"y{next_cal.year}:{next_cal.active_season_id}"
                if (next_cal.year is not None and next_cal.active_season_id is not None)
                else None
            )
            prev_season_key = (
                f"y{prev_cal.year}:{prev_cal.active_season_id}"
                if (prev_cal.year is not None and prev_cal.active_season_id is not None)
                else None
            )
            season_crossed = (
                next_clock.auto_snapshot_keep_one_per_season
                and season_key is not None
                and season_key != prev_season_key
            )
            if (tau % interval == 0) or season_crossed:
                lbl = (
                    f"Auto @ Tick {tau} ({season_key})"
                    if season_key is not None
                    else f"Auto @ Tick {tau}"
                )
                self._bus.execute(
                    CreateSnapshotCommand(
                        world_id=world_id,
                        label=lbl,
                        is_auto=True,
                        season_key=season_key,
                    )
                )
                auto_created = 1

        return {
            "tick": tau,
            "proposal_count": len(proposal_outcomes),
            "auto_snapshot_created": auto_created,
        }

    def explain(self, world_id: str, target: ExplainTarget) -> ExplainTrace:
        """Produce a two-tier causal explanation trace for a coordinate, instance property, or singleton."""
        with self._repo.snapshot_session() as repo:
            configs_by_id = {rc.rule_id: rc for rc in repo.list_rule_configs(world_id)}

            if target.target_kind == "raster_point":
                if not target.layer_id:
                    raise NotFoundError("layer_id is required when explaining a raster_point")
                plugin = self._registry.find_producer_for_layer(target.layer_id)
                if plugin is None:
                    layer = repo.get_raster_layer(world_id, target.layer_id)
                    if layer.producing_rule_id:
                        plugin = self._registry.get(layer.producing_rule_id)
                if plugin is None:
                    raise NotFoundError(
                        f"Layer '{target.layer_id}' is an authored layer without a producing RulePlugin"
                    )
            elif target.target_kind == "instance_property":
                if not target.instance_id or not target.field_name:
                    raise NotFoundError(
                        "instance_id and field_name are required for instance_property explain"
                    )
                inst = repo.get_instance(world_id, target.instance_id)
                arch = repo.get_archetype(world_id, inst.archetype_id, inst.archetype_version)
                fspec = next(
                    (f for f in arch.spec.instance_fields if f.name == target.field_name), None
                )
                if (
                    inst.is_singleton
                    and fspec is not None
                    and fspec.semantics == FieldSemantic.SEASONS
                ):
                    return self._explain_singleton_seasons(repo, world_id, inst.instance_id, target)
                plugin = None
                if fspec is not None and fspec.derived_by_rule is not None:
                    plugin = self._registry.find(fspec.derived_by_rule)
                if plugin is None:
                    pv = inst.properties.get(target.field_name)
                    if pv is not None and pv.producing_rule_id is not None:
                        plugin = self._registry.find(pv.producing_rule_id)
                if plugin is None and fspec is not None and fspec.semantics is not None:
                    plugin = self._registry.find_producer_for_instance_semantic(fspec.semantics)
                if plugin is None:
                    raise NotFoundError(
                        f"No RulePlugin registered for instance property '{target.field_name}'"
                    )
            elif target.target_kind == "singleton_field":
                if target.field_name == "seasons" or self._is_seasons_field(
                    repo, world_id, target.instance_id, target.field_name
                ):
                    return self._explain_singleton_seasons(
                        repo, world_id, target.instance_id, target
                    )
                raise NotFoundError(
                    f"No RulePlugin registered for singleton field '{target.field_name}'"
                )
            else:
                raise NotFoundError(f"Unsupported explain target_kind: {target.target_kind}")

            rc = configs_by_id.get(plugin.metadata.rule_id)
            raw_params = dict(rc.parameters) if rc is not None else None
            ctx = self._build_read_context(repo, world_id, plugin, raw_params)
            trace = plugin.explain(ctx, target)
            dependents = self._dag.downstream_dependents_summary(plugin.metadata.rule_id)
            return trace.model_copy(update={"downstream_dependents": dependents})

    def _is_seasons_field(
        self,
        repo: ReadRepository,
        world_id: str,
        instance_id: str | None,
        field_name: str | None,
    ) -> bool:
        if not field_name:
            return False
        candidates = (
            [repo.get_instance(world_id, instance_id)]
            if instance_id is not None
            else repo.list_instances(world_id, only_singletons=True)
        )
        for inst in candidates:
            arch = repo.get_archetype(world_id, inst.archetype_id, inst.archetype_version)
            for f in arch.spec.instance_fields:
                if f.name == field_name and f.semantics == FieldSemantic.SEASONS:
                    return True
        return False

    def _explain_singleton_seasons(
        self,
        repo: ReadRepository,
        world_id: str,
        instance_id: str | None,
        target: ExplainTarget,
    ) -> ExplainTrace:
        singletons = (
            [repo.get_instance(world_id, instance_id)]
            if instance_id is not None
            else repo.list_instances(world_id, only_singletons=True)
        )
        inst = None
        arch = None
        for cand in singletons:
            cand_arch = repo.get_archetype(world_id, cand.archetype_id, cand.archetype_version)
            if any(f.semantics == FieldSemantic.SEASONS for f in cand_arch.spec.instance_fields):
                inst = cand
                arch = cand_arch
                break
        if inst is None or arch is None:
            raise NotFoundError("No singleton declaring semantics='seasons' found in world")

        sem_to_field = {
            f.semantics: f for f in arch.spec.instance_fields if f.semantics is not None
        }
        days_f = sem_to_field.get(FieldSemantic.DAYS_PER_YEAR)
        tilt_f = sem_to_field.get(FieldSemantic.AXIAL_TILT)
        lat_f = sem_to_field.get(FieldSemantic.REFERENCE_LATITUDE)
        seasons_f = sem_to_field[FieldSemantic.SEASONS]

        days_pv = inst.properties.get(days_f.name) if days_f else None
        tilt_pv = inst.properties.get(tilt_f.name) if tilt_f else None
        lat_pv = inst.properties.get(lat_f.name) if lat_f else None
        seasons_pv = inst.properties.get(seasons_f.name)

        def _mk_term(sem: FieldSemantic, f_obj: Any, pv_obj: Any, unit: str) -> ExplainInputTerm:
            fname = f_obj.name if f_obj else sem.value
            return ExplainInputTerm(
                name=sem.value,
                source=f"singleton:{arch.archetype_id}@v{arch.archetype_version}.{fname}",
                epistemic_state=pv_obj.epistemic_state if pv_obj else EpistemicState.UNKNOWN,
                value=pv_obj.value if pv_obj else None,
                si_unit=unit,
                note=(
                    f"Matched field '{fname}' on singleton '{arch.archetype_id}@v{arch.archetype_version}' "
                    f"declaring semantics '{sem.value}'"
                ),
            )

        inputs = [
            _mk_term(FieldSemantic.DAYS_PER_YEAR, days_f, days_pv, "day"),
            _mk_term(FieldSemantic.AXIAL_TILT, tilt_f, tilt_pv, "deg"),
            _mk_term(FieldSemantic.REFERENCE_LATITUDE, lat_f, lat_pv, "deg"),
        ]

        ready = (
            days_pv is not None
            and days_pv.epistemic_state != EpistemicState.UNKNOWN
            and isinstance(days_pv.value, (int, float))
            and tilt_pv is not None
            and tilt_pv.epistemic_state != EpistemicState.UNKNOWN
            and isinstance(tilt_pv.value, (int, float))
            and lat_pv is not None
            and lat_pv.epistemic_state != EpistemicState.UNKNOWN
            and isinstance(lat_pv.value, (int, float))
        )
        sim_seasons = (
            derive_seasons_from_astronomy(
                days_per_year=float(days_pv.value),  # type: ignore[arg-type, union-attr]
                axial_tilt_deg=float(tilt_pv.value),  # type: ignore[arg-type, union-attr]
                reference_latitude_deg=float(lat_pv.value),  # type: ignore[arg-type, union-attr]
            )
            if ready
            else None
        )
        is_pinned = seasons_pv is not None and seasons_pv.epistemic_state == EpistemicState.PINNED
        eff_state = (
            seasons_pv.epistemic_state
            if seasons_pv is not None
            else (EpistemicState.DERIVED if sim_seasons is not None else EpistemicState.UNKNOWN)
        )
        eff_val = seasons_pv.value if seasons_pv is not None else sim_seasons

        return ExplainTrace(
            target=target,
            producing_rule_id="astro.seasonal_cycle",
            producing_rule_version="1.0.0",
            producing_rule_name="Astronomical Seasonal Cycle",
            halo_meters=0.0,
            epistemic_state=eff_state,
            effective_value=eff_val,
            summary=(
                "Single-authority seasonal cycle derived from axial_tilt, reference_latitude, and days_per_year"
                + (" (pinned author override active)." if is_pinned else ".")
            ),
            inputs=inputs,
            parameters=[],
            intermediate_terms=[
                ExplainIntermediateTerm(
                    name="season_count",
                    label="Derived Season Count",
                    value=len(sim_seasons) if sim_seasons is not None else 0,
                )
            ],
            pin_comparison=ExplainPinComparison(
                is_pinned=is_pinned,
                effective_state=eff_state,
                effective_value=eff_val,
                simulated_state=EpistemicState.DERIVED
                if sim_seasons is not None
                else EpistemicState.UNKNOWN,
                simulated_value=sim_seasons,
                pinned_value=seasons_pv.value if (is_pinned and seasons_pv is not None) else None,
            ),
            downstream_dependents=[
                "env.growing_season (raster_layer:growing_season_days)",
                "eco.species_suitability (raster_layer_prefix:suitability__)",
                "eco.plant_instance_check (consistency_warning:plant_habitat)",
            ],
        )

    def get_readonly_snapshot_state(self, world_id: str, snapshot_id: str) -> dict[str, Any]:
        """Reconstruct a complete read-only historical world state (entities, clock, calendar, and
        effective rasters) from a stored snapshot bundle without mutating any SQLite table (ADR-006).
        """
        with self._repo.snapshot_session() as repo:
            world = repo.get_world(world_id)
            snap = repo.get_snapshot(world_id, snapshot_id)
            bundle = snap.state_bundle

            snap_clock = WorldClockState.model_validate(bundle["clock"])
            archetypes = [
                a for a in repo.list_archetypes(world_id) if a.registered_event_seq <= snap.event_seq
            ]
            archs_by_ver = {(a.archetype_id, a.archetype_version): a for a in archetypes}

            status_map = {
                (str(s["definition_id"]), int(s["definition_version"])): s
                for s in bundle.get("definition_statuses", [])
            }
            definitions: list[DefinitionRecord] = []
            for d in repo.list_definitions(world_id, include_archived=True, include_retracted=True):
                st = status_map.get((d.definition_id, d.definition_version))
                if st is not None and not bool(st["is_retracted"]):
                    definitions.append(d)

            all_instances = [
                InstanceRecord.model_validate(i)
                for i in bundle.get("instances", [])
                if not bool(i["is_deleted"])
            ]
            singletons = [i for i in all_instances if i.is_singleton]
            non_singletons = [i for i in all_instances if not i.is_singleton]
            relationships = [
                RelationshipRecord.model_validate(r)
                for r in bundle.get("relationships", [])
                if not bool(r["is_deleted"])
            ]
            rule_configs = {
                str(rc["rule_id"]): RuleConfigRecord.model_validate(
                    {"world_id": world_id, **rc} if "world_id" not in rc else rc
                )
                for rc in bundle.get("rule_configs", [])
            }
            active_chunks = sorted(
                (int(c["cx"]), int(c["cy"])) for c in bundle.get("active_chunks", [])
            )
            layers_by_id: dict[str, RasterLayerRecord] = {
                str(ly["layer_id"]): RasterLayerRecord.model_validate(ly)
                for ly in bundle.get("raster_layers", [])
            }

            # Resolve calendar readout purely from snapshot singletons
            day_len_pv: ProvenanceValue | None = None
            days_yr_pv: ProvenanceValue | None = None
            seasons_pv: ProvenanceValue | None = None
            for sing in sorted(singletons, key=lambda s: s.archetype_id):
                s_arch = archs_by_ver.get((sing.archetype_id, sing.archetype_version))
                if s_arch is None:
                    continue
                for f in s_arch.spec.instance_fields:
                    pv = sing.properties.get(f.name)
                    if pv is None:
                        continue
                    if f.semantics == FieldSemantic.DAY_LENGTH and day_len_pv is None:
                        day_len_pv = pv
                    elif f.semantics == FieldSemantic.DAYS_PER_YEAR and days_yr_pv is None:
                        days_yr_pv = pv
                    elif f.semantics == FieldSemantic.SEASONS and seasons_pv is None:
                        seasons_pv = pv

            snap_cal = resolve_calendar_readout(
                snap_clock,
                day_length_pv=day_len_pv,
                days_per_year_pv=days_yr_pv,
                seasons_pv=seasons_pv,
            )

            # Decode immutable content-addressed raster blobs referenced by the snapshot
            plane_tiles: dict[tuple[str, str, int, int], RasterTile] = {}
            for ref in bundle.get("raster_chunk_refs", []):
                blob = repo.get_raster_blob(str(ref["blob_sha256"]))
                tile = decode_wsr1(decompress_wsr1(blob["data"]))
                plane_tiles[
                    (str(ref["layer_id"]), str(ref["plane"]), int(ref["cx"]), int(ref["cy"]))
                ] = tile

            derived_tiles: dict[tuple[str, int, int], RasterTile] = {}

            class _SnapshotReadView(ReadRepository):
                def list_active_chunks(self, _wid: str) -> list[tuple[int, int]]:
                    return list(active_chunks)

                def list_raster_layers(self, _wid: str) -> list[RasterLayerRecord]:
                    return [layers_by_id[k] for k in sorted(layers_by_id)]

                def list_archetypes(self, _wid: str) -> list[RegisteredArchetype]:
                    return list(archetypes)

                def get_archetype(
                    self, _wid: str, arch_id: str, arch_ver: int | None = None
                ) -> RegisteredArchetype:
                    if arch_ver is not None:
                        found = archs_by_ver.get((arch_id, arch_ver))
                        if found is not None:
                            return found
                    matches = [a for a in archetypes if a.archetype_id == arch_id]
                    if not matches:
                        raise NotFoundError(f"Archetype '{arch_id}' not found in snapshot")
                    return max(matches, key=lambda a: a.archetype_version)

                def list_definitions(
                    self,
                    _wid: str,
                    *,
                    archetype_id: str | None = None,
                    include_archived: bool = False,
                    include_retracted: bool = False,
                ) -> list[DefinitionRecord]:
                    out: list[DefinitionRecord] = []
                    for d in definitions:
                        if archetype_id is not None and d.archetype_id != archetype_id:
                            continue
                        st = status_map.get((d.definition_id, d.definition_version))
                        is_arch = bool(st["is_archived"]) if st is not None else False
                        if not include_archived and is_arch:
                            continue
                        out.append(d)
                    return out

                def list_instances(
                    self,
                    _wid: str,
                    *,
                    archetype_id: str | None = None,
                    definition_id: str | None = None,
                    definition_version: int | None = None,
                    only_singletons: bool | None = None,
                    include_deleted: bool = False,
                ) -> list[InstanceRecord]:
                    src = (
                        singletons
                        if only_singletons is True
                        else (non_singletons if only_singletons is False else all_instances)
                    )
                    return [
                        i
                        for i in src
                        if (archetype_id is None or i.archetype_id == archetype_id)
                        and (definition_id is None or i.definition_id == definition_id)
                        and (
                            definition_version is None
                            or i.definition_version == definition_version
                        )
                    ]

                def list_relationships(
                    self,
                    _wid: str,
                    *,
                    rel_type: str | None = None,
                    endpoint_id: str | None = None,
                    include_deleted: bool = False,
                ) -> list[RelationshipRecord]:
                    return [
                        r
                        for r in relationships
                        if (rel_type is None or r.rel_type == rel_type)
                        and (
                            endpoint_id is None
                            or r.source_id == endpoint_id
                            or r.target_id == endpoint_id
                        )
                    ]

                def list_rule_configs(self, _wid: str) -> list[RuleConfigRecord]:
                    return [rule_configs[k] for k in sorted(rule_configs)]

                def get_raster_chunk_tile(
                    self, _wid: str, lid: str, plane: str, cx: int, cy: int
                ) -> RasterTile | None:
                    return plane_tiles.get((lid, plane, cx, cy))

                def get_derived_cache_tile(
                    self, _wid: str, lid: str, cx: int, cy: int
                ) -> RasterTile | None:
                    return derived_tiles.get((lid, cx, cy))

                def query_instances_in_bbox(
                    self,
                    _wid: str,
                    bbox: BBox,
                    *,
                    archetype_id: str | None = None,
                ) -> list[InstanceRecord]:
                    hits: list[InstanceRecord] = []
                    for inst in non_singletons:
                        if (
                            (archetype_id is None or inst.archetype_id == archetype_id)
                            and inst.geometry is not None
                            and geometry_bbox(inst.geometry).intersects(bbox)
                        ):
                            hits.append(inst)
                    return hits

            # Recompute stateless derived rasters in-memory at the snapshot's historical clock & entities
            if active_chunks:
                snap_view = _SnapshotReadView(repo._db)
                for rid in self._dag.topological_order():
                    plugin = self._registry.get(rid)
                    if plugin.metadata.update_mode != UpdateMode.STATELESS_DERIVED:
                        continue
                    if not any(
                        o.kind in ("raster_layer", "raster_layer_prefix")
                        for o in plugin.metadata.outputs
                    ):
                        continue
                    rc = rule_configs.get(rid)
                    if rc is not None and not rc.enabled:
                        continue
                    raw_params = dict(rc.parameters) if rc is not None else None
                    ctx = RuleReadContext(
                        repo=snap_view,
                        world=world,
                        clock=snap_clock,
                        rule_id=rid,
                        rule_version=plugin.metadata.version,
                        parameters=plugin.resolve_parameters(raw_params),
                        effective_halo_meters=plugin.effective_halo_meters(raw_params),
                    )
                    res = plugin.evaluate(ctx, target_chunks=active_chunks)
                    for dl in res.derived_layers:
                        if dl.layer_id not in layers_by_id:
                            layers_by_id[dl.layer_id] = RasterLayerRecord(
                                world_id=world_id,
                                layer_id=dl.layer_id,
                                name=dl.name,
                                kind="derived",
                                cell_size_m=dl.cell_size_m,
                                si_unit=dl.si_unit,
                                value_min=dl.value_min,
                                value_max=dl.value_max,
                                producing_rule_id=rid,
                                producing_rule_version=plugin.metadata.version,
                                target_definition_id=dl.target_definition_id,
                                target_definition_version=dl.target_definition_version,
                                created_event_seq=snap.event_seq,
                            )
                    for cr in res.chunk_results:
                        derived_tiles[(cr.layer_id, cr.cx, cr.cy)] = cr.tile

            # Assemble effective WSR1 chunk payloads for each layer
            layers_out: list[dict[str, Any]] = []
            for lid in sorted(layers_by_id):
                ly = layers_by_id[lid]
                chunk_payloads: list[dict[str, Any]] = []
                for cx, cy in active_chunks:
                    eff_tile: RasterTile | None = None
                    if ly.kind == "authored":
                        eff_tile = plane_tiles.get((lid, "authored", cx, cy))
                    else:
                        der = derived_tiles.get((lid, cx, cy))
                        pin = plane_tiles.get((lid, "pin_override", cx, cy))
                        if der is not None and pin is None:
                            eff_tile = der
                        elif pin is not None and der is None:
                            eff_tile = pin
                        elif der is not None and pin is not None:
                            vals = np.where(pin.valid, pin.values, der.values).astype(np.float32)
                            eff_tile = RasterTile(values=vals, valid=der.valid | pin.valid)
                    if eff_tile is not None and bool(np.any(eff_tile.valid)):
                        chunk_payloads.append(
                            {
                                "cx": cx,
                                "cy": cy,
                                "wsr1_bytes": encode_wsr1(eff_tile),
                            }
                        )
                layers_out.append(
                    {
                        "layer": ly.model_dump(mode="json"),
                        "chunks": chunk_payloads,
                    }
                )

            enriched_defs: list[dict[str, Any]] = []
            for d in definitions:
                st = status_map.get((d.definition_id, d.definition_version))
                is_arch = bool(st["is_archived"]) if st is not None else False
                bound_cnt = sum(
                    1
                    for i in non_singletons
                    if i.definition_id == d.definition_id
                    and i.definition_version == d.definition_version
                )
                enriched_defs.append(
                    {
                        **d.model_dump(mode="json"),
                        "is_archived": is_arch,
                        "bound_instance_count": bound_cnt,
                    }
                )

            return {
                "snapshot": {
                    "snapshot_id": snap.snapshot_id,
                    "label": snap.label,
                    "description": snap.description,
                    "event_seq": snap.event_seq,
                    "world_tick": snap.world_tick,
                    "is_auto": snap.is_auto,
                    "season_key": snap.season_key,
                    "canonical_root_sha256": snap.canonical_root_sha256,
                    "created_at": snap.created_at,
                },
                "clock": snap_clock.model_dump(mode="json"),
                "calendar": snap_cal.model_dump(mode="json"),
                "active_chunks": [[cx, cy] for cx, cy in active_chunks],
                "archetypes": [a.model_dump(mode="json") for a in archetypes],
                "definitions": enriched_defs,
                "singletons": [s.model_dump(mode="json") for s in singletons],
                "instances": [i.model_dump(mode="json") for i in non_singletons],
                "relationships": [r.model_dump(mode="json") for r in relationships],
                "layers": layers_out,
            }
