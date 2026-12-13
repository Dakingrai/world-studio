"""Deterministic Canonical Content Hash & O(1) Current-State Snapshot Fingerprinting.

- Excludes mutable derived caches (derived_raster_cache, consistency_warnings) and SQLite internals.
- Never decompresses raster blobs when hashing from SQLite (uses immutable verified blob_sha256).
- Uses undo_state.event_chain_sha256 for O(1) event-journal commitment without scanning events.
- compute_current_state_hash hashes current logical working state only (sub-100ms at 5,000+ events).
"""

from __future__ import annotations

import hashlib
from typing import Any

from pydantic import BaseModel, ConfigDict

from world_studio.core.types import EpistemicState, ProvenanceValue, canonical_json_bytes
from world_studio.persistence.db import Database
from world_studio.persistence.queries import ReadRepository
from world_studio.schemas_entities.models import EMPTY_EVENT_CHAIN_SHA256


class CanonicalWorldDigest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    world_id: str
    section_hashes: dict[str, str]
    canonical_root_sha256: str


def _hash_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _hash_collection(items: list[tuple[str, bytes]]) -> str:
    if not items:
        return _hash_bytes(b"")
    sorted_items = sorted(items, key=lambda kv: kv[0])
    lines = b"".join(f"{key}\0{_hash_bytes(val)}\n".encode() for key, val in sorted_items)
    return _hash_bytes(lines)


def _hash_prehashed_collection(items: list[tuple[str, str]]) -> str:
    """Merkle digest over (canonical_key, already_verified_item_sha256) pairs without blob decompression."""
    if not items:
        return _hash_bytes(b"")
    sorted_items = sorted(items, key=lambda kv: kv[0])
    lines = b"".join(f"{key}\0{item_sha}\n".encode() for key, item_sha in sorted_items)
    return _hash_bytes(lines)


def advance_event_chain(prev_chain_sha256: str, seq: int, event_sha256: str) -> str:
    """Advance the running O(1) event-chain SHA-256 commitment."""
    return hashlib.sha256(f"{prev_chain_sha256}:{seq:012d}:{event_sha256}\n".encode()).hexdigest()


def compute_event_envelope_sha256(ev: dict[str, Any]) -> str:
    """Compute canonical SHA-256 of an event envelope from its logical payload fields."""
    envelope = {
        "world_id": ev["world_id"],
        "seq": int(ev["seq"]),
        "event_id": ev["event_id"],
        "command_type": ev["command_type"],
        "actor_kind": ev["actor_kind"],
        "simulation_mode": ev.get("simulation_mode"),
        "world_tick": int(ev["world_tick"]),
        "created_at": ev["created_at"],
        "undoable": bool(ev["undoable"]),
        "reverts_seq": ev.get("reverts_seq"),
        "reapplies_seq": ev.get("reapplies_seq"),
        "affected_targets": list(ev.get("affected_targets", [])),
        "forward_payload": ev["forward_payload"],
        "inverse_payload": ev.get("inverse_payload"),
        "rule_snapshot": ev.get("rule_snapshot"),
    }
    return _hash_bytes(canonical_json_bytes(envelope))


def collect_world_referenced_blob_shas(repo: ReadRepository, world_id: str) -> list[str]:
    """Return sorted authoritative raster_blobs SHA-256 digests referenced by world_id in O(blobs)."""
    indexed = set(repo.list_world_raster_blob_shas(world_id))
    for ref in repo.list_raster_chunk_refs(world_id):
        indexed.add(str(ref["blob_sha256"]))
    return sorted(indexed)


def compute_current_state_hash(
    source: Database | ReadRepository,
    world_id: str,
) -> str:
    """Compute a fast (<10ms) SHA-256 fingerprint of current authoritative world state ONLY.

    Excludes historical events, undo/redo stacks, prior snapshots, historical unreferenced blobs,
    soft-deleted tombstones, retracted definitions, and audit sequence/wall-clock timestamps.
    """
    outer_repo = source if isinstance(source, ReadRepository) else ReadRepository(source)
    with outer_repo.snapshot_session() as repo:
        return _compute_current_state_hash_bound(repo, world_id)


def _normalize_instance_props_for_state_hash(
    is_singleton: bool, props: dict[str, ProvenanceValue]
) -> dict[str, Any]:
    if is_singleton:
        return {k: v.model_dump(mode="json") for k, v in props.items()}
    out: dict[str, Any] = {}
    for k, v in props.items():
        if v.epistemic_state == EpistemicState.DERIVED:
            out[k] = ProvenanceValue.unknown(si_unit=v.si_unit).model_dump(mode="json")
        elif v.epistemic_state == EpistemicState.PINNED:
            out[k] = ProvenanceValue.pinned(
                v.value, si_unit=v.si_unit, simulated_value=None
            ).model_dump(mode="json")
        else:
            out[k] = v.model_dump(mode="json")
    return out


def _compute_current_state_hash_bound(repo: ReadRepository, world_id: str) -> str:

    world = repo.get_world(world_id)
    clock = repo.get_world_clock(world_id)
    archetypes = repo.list_archetypes(world_id)
    active_defs = repo.list_definitions(world_id, include_archived=True, include_retracted=False)
    status_by_key = {
        (s.definition_id, s.definition_version): s
        for s in repo.list_all_definition_statuses(world_id)
    }
    active_instances = repo.list_instances(world_id, include_deleted=False)
    active_rels = repo.list_relationships(world_id, include_deleted=False)
    active_notes = repo.list_notes(world_id, include_deleted=False)
    rule_configs = repo.list_rule_configs(world_id)
    active_chunks = repo.list_active_chunks(world_id)
    layers = repo.list_raster_layers(world_id)
    chunk_refs = repo.list_raster_chunk_refs(world_id)
    pinned_layer_ids = {str(ref["layer_id"]) for ref in chunk_refs}
    authoritative_layers = [
        ly for ly in layers if ly.kind == "authored" or ly.layer_id in pinned_layer_ids
    ]

    state_sections: dict[str, str] = {
        "world_config": _hash_bytes(
            canonical_json_bytes(
                {
                    "world_id": world.world_id,
                    "schema_format_version": world.schema_format_version,
                    "chunk_size_m": world.chunk_size_m,
                }
            )
        ),
        "clock": _hash_bytes(canonical_json_bytes(clock.model_dump(mode="json"))),
        "archetypes": _hash_collection(
            [
                (
                    f"{a.archetype_id}__v{a.archetype_version}",
                    canonical_json_bytes(
                        {
                            "archetype_id": a.archetype_id,
                            "archetype_version": a.archetype_version,
                            "spec_sha256": a.spec_sha256,
                        }
                    ),
                )
                for a in archetypes
            ]
        ),
        "definitions": _hash_collection(
            [
                (
                    f"{d.definition_id}__v{d.definition_version}",
                    canonical_json_bytes(
                        {
                            "definition_id": d.definition_id,
                            "definition_version": d.definition_version,
                            "archetype_id": d.archetype_id,
                            "archetype_version": d.archetype_version,
                            "name": d.name,
                            "slug": d.slug,
                            "properties": {
                                k: v.model_dump(mode="json") for k, v in d.properties.items()
                            },
                            "is_archived": (
                                status_by_key[(d.definition_id, d.definition_version)].is_archived
                                if (d.definition_id, d.definition_version) in status_by_key
                                else False
                            ),
                        }
                    ),
                )
                for d in active_defs
            ]
        ),
        "instances": _hash_collection(
            [
                (
                    i.instance_id,
                    canonical_json_bytes(
                        {
                            "instance_id": i.instance_id,
                            "archetype_id": i.archetype_id,
                            "archetype_version": i.archetype_version,
                            "definition_id": i.definition_id,
                            "definition_version": i.definition_version,
                            "is_singleton": i.is_singleton,
                            "name": i.name,
                            "properties": _normalize_instance_props_for_state_hash(
                                i.is_singleton, i.properties
                            ),
                            "geometry": (
                                i.geometry.model_dump(mode="json")
                                if i.geometry is not None
                                else None
                            ),
                        }
                    ),
                )
                for i in active_instances
            ]
        ),
        "relationships": _hash_collection(
            [
                (
                    r.relationship_id,
                    canonical_json_bytes(
                        {
                            "relationship_id": r.relationship_id,
                            "rel_type": r.rel_type,
                            "source_kind": r.source_kind,
                            "source_id": r.source_id,
                            "target_kind": r.target_kind,
                            "target_id": r.target_id,
                            "properties": r.properties,
                        }
                    ),
                )
                for r in active_rels
            ]
        ),
        "notes": _hash_collection(
            [
                (
                    n.note_id,
                    canonical_json_bytes(
                        {
                            "note_id": n.note_id,
                            "title": n.title,
                            "body_md": n.body_md,
                            "tags": n.tags,
                            "attachments": [a.model_dump(mode="json") for a in n.attachments],
                        }
                    ),
                )
                for n in active_notes
            ]
        ),
        "rule_configs": _hash_collection(
            [
                (
                    rc.rule_id,
                    canonical_json_bytes(
                        {
                            "rule_id": rc.rule_id,
                            "rule_version": rc.rule_version,
                            "enabled": rc.enabled,
                            "parameters": rc.parameters,
                        }
                    ),
                )
                for rc in rule_configs
            ]
        ),
        "spatial_active_chunks": _hash_bytes(
            canonical_json_bytes([[cx, cy] for cx, cy in active_chunks])
        ),
        "spatial_layers": _hash_collection(
            [
                (
                    ly.layer_id,
                    canonical_json_bytes(
                        {
                            "layer_id": ly.layer_id,
                            "name": ly.name,
                            "kind": ly.kind,
                            "cell_size_m": ly.cell_size_m,
                            "si_unit": ly.si_unit,
                            "value_min": ly.value_min,
                            "value_max": ly.value_max,
                            "producing_rule_id": ly.producing_rule_id,
                            "producing_rule_version": ly.producing_rule_version,
                            "target_definition_id": ly.target_definition_id,
                            "target_definition_version": ly.target_definition_version,
                        }
                    ),
                )
                for ly in authoritative_layers
            ]
        ),
        "spatial_authored_rasters": _hash_prehashed_collection(
            [
                (
                    f"{ref['layer_id']}/{ref['plane']}/{ref['cx']}/{ref['cy']}",
                    str(ref["blob_sha256"]),
                )
                for ref in chunk_refs
            ]
        ),
    }
    return _hash_bytes(canonical_json_bytes(state_sections))


def compute_canonical_world_hash(
    source: Database | ReadRepository,
    world_id: str,
) -> CanonicalWorldDigest:
    """Compute the full archive Merkle SHA-256 content digest for export/import equivalence.

    Uses content-addressed blob_sha256 digests directly (zero blob decompression) and the
    running O(1) undo_state.event_chain_sha256 commitment (zero full events table scan).
    """
    outer_repo = source if isinstance(source, ReadRepository) else ReadRepository(source)
    with outer_repo.snapshot_session() as repo:
        return _compute_canonical_world_hash_bound(repo, world_id)


def _compute_canonical_world_hash_bound(
    repo: ReadRepository, world_id: str
) -> CanonicalWorldDigest:

    world = repo.get_world(world_id)
    clock = repo.get_world_clock(world_id)
    archetypes = repo.list_archetypes(world_id)
    definitions = repo.list_definitions(world_id, include_archived=True, include_retracted=True)
    def_statuses = repo.list_all_definition_statuses(world_id)
    instances = repo.list_instances(world_id, include_deleted=True)
    relationships = repo.list_relationships(world_id, include_deleted=True)
    notes = repo.list_notes(world_id, include_deleted=True)
    rule_configs = repo.list_rule_configs(world_id)
    chunk_records = repo.list_all_chunk_records(world_id)
    layers = repo.list_raster_layers(world_id)
    chunk_refs = repo.list_raster_chunk_refs(world_id)
    snapshots = repo.list_snapshots(world_id)
    undo_state = repo.get_undo_state(world_id)
    referenced_shas = collect_world_referenced_blob_shas(repo, world_id)

    section_hashes: dict[str, str] = {
        "world_meta": _hash_bytes(canonical_json_bytes(world.model_dump(mode="json"))),
        "clock": _hash_bytes(canonical_json_bytes(clock.model_dump(mode="json"))),
        "archetypes": _hash_collection(
            [
                (
                    f"{a.archetype_id}__v{a.archetype_version}",
                    canonical_json_bytes(a.model_dump(mode="json")),
                )
                for a in archetypes
            ]
        ),
        "definitions": _hash_collection(
            [
                (
                    f"{d.definition_id}__v{d.definition_version}",
                    canonical_json_bytes(d.model_dump(mode="json")),
                )
                for d in definitions
            ]
        ),
        "definition_status": _hash_collection(
            [
                (
                    f"{s.definition_id}__v{s.definition_version}",
                    canonical_json_bytes(s.model_dump(mode="json")),
                )
                for s in def_statuses
            ]
        ),
        "instances": _hash_collection(
            [(i.instance_id, canonical_json_bytes(i.model_dump(mode="json"))) for i in instances]
        ),
        "relationships": _hash_collection(
            [
                (r.relationship_id, canonical_json_bytes(r.model_dump(mode="json")))
                for r in relationships
            ]
        ),
        "notes": _hash_collection(
            [(n.note_id, canonical_json_bytes(n.model_dump(mode="json"))) for n in notes]
        ),
        "rule_configs": _hash_collection(
            [(rc.rule_id, canonical_json_bytes(rc.model_dump(mode="json"))) for rc in rule_configs]
        ),
        "spatial_active_chunks": _hash_bytes(canonical_json_bytes(chunk_records)),
        "spatial_layers": _hash_collection(
            [(ly.layer_id, canonical_json_bytes(ly.model_dump(mode="json"))) for ly in layers]
        ),
        "spatial_authored_rasters": _hash_prehashed_collection(
            [
                (
                    f"{ref['layer_id']}/{ref['plane']}/{ref['cx']}/{ref['cy']}",
                    str(ref["blob_sha256"]),
                )
                for ref in chunk_refs
            ]
        ),
        "historical_raster_blobs": _hash_prehashed_collection(
            [(sha, sha) for sha in referenced_shas]
        ),
        "snapshots": _hash_collection(
            [(s.snapshot_id, canonical_json_bytes(s.model_dump(mode="json"))) for s in snapshots]
        ),
        "undo_state": _hash_bytes(canonical_json_bytes(undo_state.model_dump(mode="json"))),
        "events": undo_state.event_chain_sha256 or EMPTY_EVENT_CHAIN_SHA256,
    }

    root_sha256 = _hash_bytes(canonical_json_bytes(section_hashes))
    return CanonicalWorldDigest(
        world_id=world_id,
        section_hashes=section_hashes,
        canonical_root_sha256=root_sha256,
    )
