# World Studio — Canonical Export Format & Content Hash Specification

This document defines the deterministic, Git-friendly export/import format and the **Canonical Content Hash** algorithm used to verify round-trip equivalence across fresh SQLite databases without relying on SQLite file byte-identity or internal `rowid` values.

---

## 1. Key Scope Invariant: Authoritative State Only

- **Derived and cached data are excluded from `canonical_root_sha256` and omitted from canonical exports:** `derived_raster_cache` and `consistency_warnings` are mutable, garbage-collectible caches deterministically reconstructible from authoritative inputs + rule versions/parameters.
- Only **authoritative immutable raster blobs** (`plane ∈ ('authored', 'pin_override')`) are exported and hashed.
- Recalculation events in `events/events.jsonl` contain **metadata only** (`rule_id`, `rule_version`, `params_sha256`, `touched_chunks`, `output_sha256`).
- Fundamentals live inside `instances/` as singleton instances of registered `kind: singleton` Archetypes, and planar vector/point locations live in `instance_geometries` embedded cleanly inside each exported `InstanceRecord`.

---

## 2. Export Directory Layout

Exporting a world produces a self-contained directory `<export_dir>/`:

```text
<export_dir>/
├── manifest.json                         # World metadata, format version, section hashes, canonical_root_sha256
├── clock.json                            # Canonical WorldClockState
├── undo_state.json                       # Canonical undo_stack / redo_stack / last_event_seq
├── archetypes/
│   └── <archetype_id>__v<version>.json   # Immutable registered Archetype specs from SQLite
├── definitions/
│   └── <definition_id>__v<version>.json  # Immutable versioned DefinitionRecord JSONs
├── definition_status.json                # Sorted array of mutable DefinitionStatusRecord entries
├── instances/
│   └── <instance_id>.json                # All Instances (singletons, direct features, entity_pair instances + planar geometry)
├── relationships/
│   └── <relationship_id>.json
├── notes/
│   └── <note_id>.json
├── rules/
│   └── rule_configs.json                 # Sorted by rule_id
├── spatial/
│   ├── active_chunks.json                # Sorted array of [cx, cy] (active chunks)
│   ├── layers.json                       # Sorted array of RasterLayer descriptors
│   └── chunks/
│       └── <layer_id>/
│           ├── authored/c_<cx>_<cy>.wsr  # Uncompressed deterministic WSR1 binary
│           └── pin_override/c_<cx>_<cy>.wsr
├── blobs/
│   └── <blob_sha256>.wsr                 # Historical authored/pin_override blobs referenced by events/snapshots
├── snapshots/
│   └── <snapshot_id>.json
└── events/
    └── events.jsonl                      # Strictly ordered seq = 1..N, one canonical JSON object per line
```

---

## 3. Canonicalization Rules

### 3.1 Canonical JSON Serialization
1. **Encoding:** UTF-8, no BOM, LF (`\n`) line endings, trailing newline at EOF.
2. **Key ordering:** Object keys sorted lexicographically by Unicode code point (`sort_keys=True`).
3. **Numbers:**
   - Integers serialized without decimal point (`0`, `-42`).
   - IEEE 754 `float64`: `NaN` and `±Infinity` strictly forbidden (`allow_nan=False`).
   - Negative zero `-0.0` normalized to `0.0` recursively across all nested lists and dicts before serialization.
4. **Timestamps:** UTC ISO-8601 with microsecond precision and `Z` suffix (`YYYY-MM-DDTHH:MM:SS.ffffffZ`).
5. **Hash serialization:** Before hashing any JSON logical record, serialize in compact canonical form: `separators=(",", ":")`, `sort_keys=True`, `ensure_ascii=False`, `allow_nan=False`, UTF-8 encoded.

### 3.2 Canonical Binary Raster Format (`WSR1`)
Every `authored` and `pin_override` raster chunk is hashed and exported in the uncompressed **WSR1** byte layout:

| Offset | Size (Bytes) | Field | Encoding & Invariants |
| --- | --- | --- | --- |
| `0` | `4` | Magic | ASCII `b"WSR1"` |
| `4` | `4` | `cells_per_side` ($N$) | Little-endian `uint32` (power of two) |
| `8` | `4` | `flags` | Little-endian `uint32` (`0` in v1) |
| `12` | `4` | `reserved` | Little-endian `uint32` (`0` in v1) |
| `16` | $M = \lceil N^2 / 8 \rceil$ | `validity_bitmask` | Packed LSB-first bitmask (`1=valid`, `0=unknown`); unused high bits in final byte MUST be `0` |
| `16 + M` | $4 N^2$ | `values` | Little-endian IEEE 754 `float32`, row-major (`row * N + col`) |

**Mandatory float32 normalization:**
- Every cell with `valid == 0` MUST have bit pattern `0x00000000` (`+0.0f`).
- Every cell with `valid == 1` and bit pattern `0x80000000` (`-0.0f`) MUST be rewritten to `0x00000000` (`+0.0f`).
- Any cell with `valid == 1` whose float is `NaN` or `±Inf` raises `InvalidRasterValueError`.

`blob_sha256 = SHA-256(wsr1_bytes).hexdigest()` (always over uncompressed `wsr1_bytes`).

---

## 4. Hierarchical Canonical Content Hash (Merkle Digest)

For each collection section containing `(canonical_key, item_bytes)` pairs:
1. Sort entries strictly by `canonical_key`.
2. Compute `item_hash = SHA-256(item_bytes).hexdigest()`.
3. Concatenate `f"{canonical_key}\0{item_hash}\n".encode("utf-8")`.
4. `section_sha256 = SHA-256(concatenated_lines).hexdigest()` (empty section hashes `b""`).

### Authoritative Sections Included in `canonical_root_sha256`

| Section Key | Canonical Items Included |
| --- | --- |
| `world_meta` | Single canonical JSON of `worlds` row |
| `clock` | Single canonical JSON of `WorldClockState` (including PRNG state, scheduled events, and auto-snapshot retention settings) |
| `archetypes` | Key: `f"{archetype_id}__v{archetype_version}"`, value: canonical JSON of `RegisteredArchetype` |
| `definitions` | Key: `f"{definition_id}__v{definition_version}"`, value: canonical JSON of immutable `DefinitionRecord` |
| `definition_status` | Key: `f"{definition_id}__v{definition_version}"`, value: canonical JSON of `DefinitionStatusRecord` |
| `instances` | Key: `instance_id`, value: canonical JSON of `InstanceRecord` (includes singleton fundamentals & optional `PlanarGeometry`) |
| `relationships` | Key: `relationship_id`, value: canonical JSON of `RelationshipRecord` |
| `notes` | Key: `note_id`, value: canonical JSON of `NoteRecord` |
| `rule_configs` | Key: `rule_id`, value: canonical JSON of `RuleConfigRecord` |
| `spatial_active_chunks` | Canonical JSON sorted array of active `[cx, cy]` pairs |
| `spatial_layers` | Key: `layer_id`, value: canonical JSON of `RasterLayerRecord` |
| `spatial_authored_rasters` | Key: `f"{layer_id}/{plane}/{cx}/{cy}"` for `plane in ("authored", "pin_override")`, value: `wsr1_bytes` |
| `historical_raster_blobs` | Key: `blob_sha256` for all blobs in `raster_blobs` referenced by world chunks/events/snapshots, value: `wsr1_bytes` |
| `snapshots` | Key: `snapshot_id`, value: canonical JSON of `SnapshotRecord` (including `is_auto`, `season_key`, and `canonical_root_sha256` current-state-only fingerprint `compute_current_state_hash`) |
| `undo_state` | Single canonical JSON of `undo_stack`, `redo_stack`, `last_event_seq`, `event_chain_sha256` |
| `events` | Running SHA-256 event-chain commitment (`H_0 = SHA-256(b"")`, `H_i = SHA-256(f"{H_{i-1}}:{seq:012d}:{event_sha256}\n")`), maintained in O(1) on append in `undo_state.event_chain_sha256` and recomputed from every line of `events/events.jsonl` on import |

### Root Digest
```python
canonical_root_sha256 = sha256(canonical_json_bytes(section_hashes)).hexdigest()
```
*(Notice `derived_raster_cache` and `consistency_warnings` are completely excluded from `canonical_root_sha256`; garbage-collecting or recomputing derived caches never changes `canonical_root_sha256`!)*

---

## 5. Round-Trip Equivalence Criterion

For any world in `db_a` (even if `db_a` also has populated or dirty rows in `derived_raster_cache`):
1. `h1 = compute_canonical_world_hash(db_a, world_id)`
2. `export_world(db_a, world_id, dir_1)`
3. `import_world(dir_1, db_b)` *(brand-new SQLite database)*
4. `h2 = compute_canonical_world_hash(db_b, world_id)`
5. `export_world(db_b, world_id, dir_2)`

**Pass conditions:**
- `h1.section_hashes == h2.section_hashes`
- `h1.canonical_root_sha256 == h2.canonical_root_sha256`
- Clearing `derived_raster_cache` in `db_a` leaves `compute_canonical_world_hash(db_a, world_id)` unchanged.
- Every file path and file byte sequence in `dir_1` is **100% identical** to `dir_2`.
- Modifying any single byte in `dir_1` before `import_world` raises `CanonicalHashMismatchError`.
