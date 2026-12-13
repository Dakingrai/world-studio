"""Deterministic Git-friendly canonical world exporter and hash-verifying importer."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from world_studio.core.commands.bus import CommandBus
from world_studio.core.errors import CanonicalHashMismatchError, ValidationError
from world_studio.core.types import canonical_json_bytes, canonical_json_dumps
from world_studio.persistence.canonical_hash import (
    advance_event_chain,
    collect_world_referenced_blob_shas,
    compute_canonical_world_hash,
    compute_event_envelope_sha256,
)
from world_studio.persistence.db import Database
from world_studio.persistence.queries import ReadRepository
from world_studio.persistence.schema import initialize_database
from world_studio.schemas_entities.models import EMPTY_EVENT_CHAIN_SHA256
from world_studio.spatial.raster import decode_wsr1, decompress_wsr1, encode_wsr1, wsr1_sha256

EXPORT_FORMAT_VERSION = 1


def _hash_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _hash_collection(items: list[tuple[str, bytes]]) -> str:
    if not items:
        return _hash_bytes(b"")
    sorted_items = sorted(items, key=lambda kv: kv[0])
    lines = b"".join(f"{key}\0{_hash_bytes(val)}\n".encode() for key, val in sorted_items)
    return _hash_bytes(lines)


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(canonical_json_dumps(data, indent=2), encoding="utf-8")


def _read_json(path: Path) -> Any:
    if not path.is_file():
        raise CanonicalHashMismatchError(f"Missing expected export file: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def export_world(db: Database, world_id: str, export_dir: Path | str) -> str:
    """Export world_id to a deterministic, Git-clean directory; returns canonical_root_sha256."""
    out = Path(export_dir)
    if out.exists() and any(out.iterdir()):
        raise ValidationError(f"Export directory '{out}' must be empty or non-existent")
    out.mkdir(parents=True, exist_ok=True)

    outer_repo = ReadRepository(db)
    with outer_repo.snapshot_session() as repo:
        digest = compute_canonical_world_hash(repo, world_id)

        world = repo.get_world(world_id)
        clock = repo.get_world_clock(world_id)
        undo_state = repo.get_undo_state(world_id)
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
        events = repo.list_events(world_id)

        referenced_shas = collect_world_referenced_blob_shas(repo, world_id)
        raw_wsr_by_sha: dict[str, bytes] = {}
        for sha in referenced_shas:
            blob = repo.get_raster_blob(sha)
            raw_wsr_by_sha[sha] = decompress_wsr1(blob["data"])

    manifest = {
        "export_format_version": EXPORT_FORMAT_VERSION,
        "world_meta": world.model_dump(mode="json"),
        "section_hashes": digest.section_hashes,
        "canonical_root_sha256": digest.canonical_root_sha256,
    }
    _write_json(out / "manifest.json", manifest)
    _write_json(out / "clock.json", clock.model_dump(mode="json"))
    _write_json(out / "undo_state.json", undo_state.model_dump(mode="json"))
    _write_json(out / "definition_status.json", [s.model_dump(mode="json") for s in def_statuses])
    _write_json(
        out / "rules" / "rule_configs.json", [rc.model_dump(mode="json") for rc in rule_configs]
    )
    _write_json(out / "spatial" / "active_chunks.json", chunk_records)
    _write_json(out / "spatial" / "layers.json", [ly.model_dump(mode="json") for ly in layers])
    _write_json(out / "spatial" / "chunk_refs.json", chunk_refs)

    (out / "archetypes").mkdir(parents=True, exist_ok=True)
    for arch in archetypes:
        _write_json(
            out / "archetypes" / f"{arch.archetype_id}__v{arch.archetype_version}.json",
            arch.model_dump(mode="json"),
        )

    (out / "definitions").mkdir(parents=True, exist_ok=True)
    for defn in definitions:
        _write_json(
            out / "definitions" / f"{defn.definition_id}__v{defn.definition_version}.json",
            defn.model_dump(mode="json"),
        )

    (out / "instances").mkdir(parents=True, exist_ok=True)
    for inst in instances:
        _write_json(out / "instances" / f"{inst.instance_id}.json", inst.model_dump(mode="json"))

    (out / "relationships").mkdir(parents=True, exist_ok=True)
    for rel in relationships:
        _write_json(
            out / "relationships" / f"{rel.relationship_id}.json", rel.model_dump(mode="json")
        )

    (out / "notes").mkdir(parents=True, exist_ok=True)
    for note in notes:
        _write_json(out / "notes" / f"{note.note_id}.json", note.model_dump(mode="json"))

    # Write active authoritative chunk files (.wsr) AND content-addressed blobs/
    for ref in chunk_refs:
        sha = str(ref["blob_sha256"])
        chunk_file = (
            out
            / "spatial"
            / "chunks"
            / str(ref["layer_id"])
            / str(ref["plane"])
            / f"c_{ref['cx']}_{ref['cy']}.wsr"
        )
        chunk_file.parent.mkdir(parents=True, exist_ok=True)
        chunk_file.write_bytes(raw_wsr_by_sha[sha])

    (out / "blobs").mkdir(parents=True, exist_ok=True)
    for sha, raw_bytes in sorted(raw_wsr_by_sha.items()):
        (out / "blobs" / f"{sha}.wsr").write_bytes(raw_bytes)

    (out / "snapshots").mkdir(parents=True, exist_ok=True)
    for snap in snapshots:
        _write_json(out / "snapshots" / f"{snap.snapshot_id}.json", snap.model_dump(mode="json"))

    events_dir = out / "events"
    events_dir.mkdir(parents=True, exist_ok=True)
    lines = "".join(canonical_json_dumps(ev.model_dump(mode="json")) + "\n" for ev in events)
    (events_dir / "events.jsonl").write_text(lines, encoding="utf-8")

    return digest.canonical_root_sha256


def _read_json_dir(dir_path: Path) -> list[dict[str, Any]]:
    if not dir_path.is_dir():
        return []
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(dir_path.glob("*.json"))]


def import_world(export_dir: Path | str, target_db: Database) -> str:
    """Verify every section digest & canonical_root_sha256 of export_dir, then import atomically."""
    src = Path(export_dir)
    manifest = _read_json(src / "manifest.json")
    if manifest.get("export_format_version") != EXPORT_FORMAT_VERSION:
        raise ValidationError(
            f"Unsupported export_format_version: {manifest.get('export_format_version')}"
        )

    world_meta = manifest["world_meta"]
    expected_sections: dict[str, str] = manifest["section_hashes"]
    expected_root: str = manifest["canonical_root_sha256"]

    clock = _read_json(src / "clock.json")
    undo_state = _read_json(src / "undo_state.json")
    def_statuses = _read_json(src / "definition_status.json")
    rule_configs = _read_json(src / "rules" / "rule_configs.json")
    active_chunks = _read_json(src / "spatial" / "active_chunks.json")
    raster_layers = _read_json(src / "spatial" / "layers.json")
    chunk_refs = _read_json(src / "spatial" / "chunk_refs.json")

    archetypes = _read_json_dir(src / "archetypes")
    definitions = _read_json_dir(src / "definitions")
    instances = _read_json_dir(src / "instances")
    relationships = _read_json_dir(src / "relationships")
    notes = _read_json_dir(src / "notes")
    snapshots = _read_json_dir(src / "snapshots")

    events_file = src / "events" / "events.jsonl"
    if not events_file.is_file():
        raise CanonicalHashMismatchError(f"Missing {events_file}")
    events = [
        json.loads(line)
        for line in events_file.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    raw_blobs: dict[str, dict[str, Any]] = {}
    blobs_dir = src / "blobs"
    if blobs_dir.is_dir():
        for wsr_file in sorted(blobs_dir.glob("*.wsr")):
            raw = wsr_file.read_bytes()
            tile = decode_wsr1(raw)
            canonical_raw = encode_wsr1(tile)
            actual_sha = wsr1_sha256(raw)
            if raw != canonical_raw or actual_sha != wsr_file.stem:
                raise CanonicalHashMismatchError(
                    f"Corrupted or non-canonical raster blob '{wsr_file.name}'"
                )
            raw_blobs[actual_sha] = {
                "wsr1_bytes": raw,
                "cells_per_side": tile.cells_per_side,
            }

    # Verify spatial/chunks/.../*.wsr files match chunk_refs and blobs/ identically
    spatial_chunk_items: list[tuple[str, bytes]] = []
    for ref in chunk_refs:
        chunk_file = (
            src
            / "spatial"
            / "chunks"
            / str(ref["layer_id"])
            / str(ref["plane"])
            / f"c_{ref['cx']}_{ref['cy']}.wsr"
        )
        if not chunk_file.is_file():
            raise CanonicalHashMismatchError(f"Missing chunk binary file: {chunk_file}")
        chunk_bytes = chunk_file.read_bytes()
        expected_sha = str(ref["blob_sha256"])
        if wsr1_sha256(chunk_bytes) != expected_sha or expected_sha not in raw_blobs:
            raise CanonicalHashMismatchError(
                f"Chunk binary '{chunk_file}' does not match expected blob SHA-256 '{expected_sha}'"
            )
        spatial_chunk_items.append(
            (f"{ref['layer_id']}/{ref['plane']}/{ref['cx']}/{ref['cy']}", chunk_bytes)
        )

    # Recompute running event chain directly from logical fields of every line in events.jsonl!
    running_event_chain = EMPTY_EVENT_CHAIN_SHA256
    for idx, ev in enumerate(events, start=1):
        seq_num = int(ev["seq"])
        if seq_num != idx:
            raise CanonicalHashMismatchError(
                f"Non-contiguous event seq in events.jsonl: expected {idx}, got {seq_num}"
            )
        recomputed_ev_sha = compute_event_envelope_sha256(ev)
        if recomputed_ev_sha != ev.get("event_sha256"):
            raise CanonicalHashMismatchError(
                f"Tampered event payload at seq={seq_num}: expected {ev.get('event_sha256')}, "
                f"computed {recomputed_ev_sha}"
            )
        running_event_chain = advance_event_chain(running_event_chain, seq_num, recomputed_ev_sha)

    # Recompute all 16 section digests from disk artifacts BEFORE touching target_db!
    disk_sections: dict[str, str] = {
        "world_meta": _hash_bytes(canonical_json_bytes(world_meta)),
        "clock": _hash_bytes(canonical_json_bytes(clock)),
        "archetypes": _hash_collection(
            [
                (f"{a['archetype_id']}__v{a['archetype_version']}", canonical_json_bytes(a))
                for a in archetypes
            ]
        ),
        "definitions": _hash_collection(
            [
                (f"{d['definition_id']}__v{d['definition_version']}", canonical_json_bytes(d))
                for d in definitions
            ]
        ),
        "definition_status": _hash_collection(
            [
                (f"{s['definition_id']}__v{s['definition_version']}", canonical_json_bytes(s))
                for s in def_statuses
            ]
        ),
        "instances": _hash_collection(
            [(str(i["instance_id"]), canonical_json_bytes(i)) for i in instances]
        ),
        "relationships": _hash_collection(
            [(str(r["relationship_id"]), canonical_json_bytes(r)) for r in relationships]
        ),
        "notes": _hash_collection([(str(n["note_id"]), canonical_json_bytes(n)) for n in notes]),
        "rule_configs": _hash_collection(
            [(str(rc["rule_id"]), canonical_json_bytes(rc)) for rc in rule_configs]
        ),
        "spatial_active_chunks": _hash_bytes(canonical_json_bytes(active_chunks)),
        "spatial_layers": _hash_collection(
            [(str(ly["layer_id"]), canonical_json_bytes(ly)) for ly in raster_layers]
        ),
        "spatial_authored_rasters": _hash_collection(spatial_chunk_items),
        "historical_raster_blobs": _hash_collection(
            [(sha, info["wsr1_bytes"]) for sha, info in sorted(raw_blobs.items())]
        ),
        "snapshots": _hash_collection(
            [(str(s["snapshot_id"]), canonical_json_bytes(s)) for s in snapshots]
        ),
        "undo_state": _hash_bytes(canonical_json_bytes(undo_state)),
        "events": running_event_chain,
    }
    disk_root = _hash_bytes(canonical_json_bytes(disk_sections))

    if disk_sections != expected_sections or disk_root != expected_root:
        mismatched = [
            k for k in expected_sections if disk_sections.get(k) != expected_sections.get(k)
        ]
        raise CanonicalHashMismatchError(
            f"Export bundle integrity check failed (mismatched sections: {mismatched}, "
            f"expected root={expected_root}, actual={disk_root})"
        )

    initialize_database(target_db)
    bus = CommandBus(target_db)
    world_id = bus.import_canonical_bundle(
        {
            "world_meta": world_meta,
            "clock": clock,
            "undo_state": undo_state,
            "archetypes": archetypes,
            "definitions": definitions,
            "definition_status": def_statuses,
            "instances": instances,
            "relationships": relationships,
            "notes": notes,
            "rule_configs": rule_configs,
            "raw_blobs": raw_blobs,
            "active_chunks": active_chunks,
            "raster_layers": raster_layers,
            "raster_chunk_refs": chunk_refs,
            "snapshots": snapshots,
            "events": events,
        }
    )

    # Post-import verification directly from SQLite tables
    sqlite_digest = compute_canonical_world_hash(target_db, world_id)
    if sqlite_digest.canonical_root_sha256 != expected_root:
        raise CanonicalHashMismatchError(
            f"Post-import SQLite canonical hash {sqlite_digest.canonical_root_sha256} != {expected_root}"
        )

    return world_id
