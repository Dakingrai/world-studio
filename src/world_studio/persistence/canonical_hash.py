"""Deterministic Canonical Content Hash (Merkle SHA-256) for World Studio worlds.

Excludes mutable derived caches (derived_raster_cache, consistency_warnings) and SQLite internals.
"""

from __future__ import annotations

import hashlib
from typing import Any

from pydantic import BaseModel, ConfigDict

from world_studio.core.types import canonical_json_bytes
from world_studio.persistence.db import Database
from world_studio.persistence.queries import ReadRepository
from world_studio.spatial.raster import decompress_wsr1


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


def _extract_referenced_blob_shas(obj: Any, out: set[str]) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if (
                k in ("blob_sha256", "old_blob_sha256", "new_blob_sha256")
                and isinstance(v, str)
                and v
            ):
                out.add(v)
            else:
                _extract_referenced_blob_shas(v, out)
    elif isinstance(obj, list):
        for item in obj:
            _extract_referenced_blob_shas(item, out)


def collect_world_referenced_blob_shas(repo: ReadRepository, world_id: str) -> list[str]:
    """Collect all authoritative immutable raster_blobs SHA-256 digests referenced by world_id."""
    shas: set[str] = set()
    for ref in repo.list_raster_chunk_refs(world_id):
        shas.add(str(ref["blob_sha256"]))
    for snap in repo.list_snapshots(world_id):
        _extract_referenced_blob_shas(snap.state_bundle, shas)
    for ev in repo.list_events(world_id):
        _extract_referenced_blob_shas(ev.forward_payload, shas)
        if ev.inverse_payload is not None:
            _extract_referenced_blob_shas(ev.inverse_payload, shas)
    return sorted(shas)


def compute_canonical_world_hash(
    source: Database | ReadRepository,
    world_id: str,
) -> CanonicalWorldDigest:
    """Compute the authoritative Merkle SHA-256 content digest for world_id."""
    repo = source if isinstance(source, ReadRepository) else ReadRepository(source)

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
    events = repo.list_events(world_id)

    referenced_shas = collect_world_referenced_blob_shas(repo, world_id)
    raw_wsr_by_sha: dict[str, bytes] = {}
    for sha in referenced_shas:
        blob = repo.get_raster_blob(sha)
        raw_wsr_by_sha[sha] = decompress_wsr1(blob["data"])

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
        "spatial_authored_rasters": _hash_collection(
            [
                (
                    f"{ref['layer_id']}/{ref['plane']}/{ref['cx']}/{ref['cy']}",
                    raw_wsr_by_sha[str(ref["blob_sha256"])],
                )
                for ref in chunk_refs
            ]
        ),
        "historical_raster_blobs": _hash_collection(
            [(sha, raw_wsr_by_sha[sha]) for sha in referenced_shas]
        ),
        "snapshots": _hash_collection(
            [(s.snapshot_id, canonical_json_bytes(s.model_dump(mode="json"))) for s in snapshots]
        ),
        "undo_state": _hash_bytes(canonical_json_bytes(undo_state.model_dump(mode="json"))),
        "events": _hash_collection(
            [(f"{ev.seq:012d}", canonical_json_bytes(ev.model_dump(mode="json"))) for ev in events]
        ),
    }

    root_sha256 = _hash_bytes(canonical_json_bytes(section_hashes))
    return CanonicalWorldDigest(
        world_id=world_id,
        section_hashes=section_hashes,
        canonical_root_sha256=root_sha256,
    )
