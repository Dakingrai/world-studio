# ADR-002: Planar Chunk Layout, Explicit Unknown Masks & Cross-Chunk Halo Reads

- **Status:** Accepted (Pre-M1b Gate; Data Structures Locked Pre-M1a)
- **Date:** 2026-12-13
- **Deciders:** World Studio Architecture
- **Related:** `ARCHITECTURE.md`, `docs/schemas/data-model.md`, `docs/schemas/canonical-export-hash.md`, `docs/rules/rule-plugin-contract.md`

---

## 1. Context

World Studio models spatial worlds starting small (e.g., a single clearing or village) and expanding outward in any direction over years without coordinate shifts or Earth-specific Web Mercator GIS assumptions. It requires:
1. A planar metric coordinate system centered at `(0, 0)` supporting negative and positive `X` (East/West) and `Y` (North/South) in meters.
2. Multi-resolution raster layers aligned cleanly to shared power-of-two chunk boundaries.
3. Explicit distinction between `unknown` / uncharted cells and numerical `0.0` (e.g., sea-level elevation `0.0m` vs. unauthored space).
4. Seamless cross-chunk rule evaluation using `halo_meters` so no visual or numerical seams ever appear across chunk edges.
5. Ability to pin/override derived spatial cells while preserving the underlying simulated value for `rule.explain(x, y)`.
6. Bit-identical cross-platform binary chunk serialization for canonical SHA-256 content-hash equivalence.

---

## 2. Coordinate System & Chunk Indexing

### Planar Metric Coordinates
- Coordinates are IEEE 754 `float64` meters `(x_m, y_m)` relative to `(0.0, 0.0)`.
- `+X` = East, `-X` = West, `+Y` = North, `-Y` = South (right-handed Cartesian plane; the 2D Canvas viewport applies a display Y-flip strictly at render time).

### Power-of-Two Chunk Partitioning
- Default chunk side length: `S = 256.0` meters (`chunk_size_m` stored on `worlds`, restricted to power-of-two values `{64, 128, 256, 512}`).
- **Signed integer chunk coordinates `(cx, cy)` use Euclidean floor division**—never truncation toward zero:
  $$cx = \left\lfloor \frac{x}{S} \right\rfloor, \qquad cy = \left\lfloor \frac{y}{S} \right\rfloor$$
  - Example (`S = 256m`): `x ∈ [0, 256)` → `cx = 0`; `x ∈ [-256, 0)` → `cx = -1`. Chunk `(0, 0)` covers `[0, 256) × [0, 256)` and chunk `(-1, -1)` covers `[-256, 0) × [-256, 0)`. There is no double-wide bucket around zero.

### Multi-Resolution Layer Alignment
- Each raster layer declares `cell_size_m` as a power-of-two divisor of `S` (e.g., `1.0`, `2.0`, `4.0`, `8.0`, `16.0`, `32.0`).
- Cells per side is always an exact power-of-two integer: $N = S / \text{cell\_size\_m}$.
  - Example: `elevation` at `2m/cell` → `N = 128` (`128 × 128 = 16,384` cells/chunk).
  - Example: `soil_moisture` or `species_suitability` at `8m/cell` or `16m/cell` → `N = 32` or `N = 16`.
- Local cell indices `(col, row)` inside chunk `(cx, cy)`:
  $$\text{col} = \left\lfloor \frac{x - cx \cdot S}{\text{cell\_size\_m}} \right\rfloor \in [0, N-1], \qquad \text{row} = \left\lfloor \frac{y - cy \cdot S}{\text{cell\_size\_m}} \right\rfloor \in [0, N-1]$$
- Cell center coordinate in world meters:
  $$x_{\text{center}} = cx \cdot S + (\text{col} + 0.5) \cdot \text{cell\_size\_m}, \qquad y_{\text{center}} = cy \cdot S + (\text{row} + 0.5) \cdot \text{cell\_size\_m}$$
- Row-major memory index: `idx = row * N + col` (`row = 0` is the southern edge of the chunk, increasing northward).

---

## 3. Explicit Unknown Mask Representation

### Options Considered
1. **Option 1: `NaN` Sentinel in `float32` Only**
   - *Pros:* Single array; zero extra bytes.
   - *Cons:*
     - IEEE 754 allows many distinct NaN bit patterns (`0x7fc00000`, negative NaN, signaling vs. quiet NaN) that vary across CPUs/NumPy ops, threatening bit-exact canonical SHA-256 hashes.
     - Conflates **epistemic unknown** ("author has not charted this land") with **numerical defects** (e.g., an accidental `0.0 / 0.0` bug inside a rule plugin).
2. **Option 2 (Chosen): Explicit Packed Validity Bitmask + Canonical `float32` Value Buffer**
   - Every chunk blob consists of:
     - **Validity bitmask:** `ceil(N * N / 8)` bytes, LSB-first (`bit i = (mask_bytes[i >> 3] >> (i & 7)) & 1`). `1` = known/valid, `0` = unknown/uncharted. Unused trailing bits in the final byte MUST be `0`.
     - **Canonical `float32` buffer:** `N * N * 4` bytes, little-endian IEEE 754 `float32`, with three hard invariants enforced on write:
       1. For every cell where `valid == 0`, the stored float MUST be canonical `+0.0f` (`0x00000000`).
       2. For every cell where `valid == 1`, `-0.0f` (`0x80000000`) is normalized to `+0.0f` (`0x00000000`).
       3. Any `NaN` or `±Inf` in a `valid == 1` cell is rejected immediately with `InvalidRasterValueError`.

**Why Option 2 wins:**
- Cleanly separates epistemic `unknown` from arithmetic `NaN` bugs.
- Compact: only `1 bit/cell` (`2 KB` mask for a `128 × 128` chunk; `32 bytes` for `16 × 16`).
- 100% cross-platform bit-identical SHA-256 hashes.
- Exposes cleanly to NumPy rules as a typed `RasterTile(values: NDArray[float32], valid: NDArray[bool_])` (convertible to `numpy.ma.MaskedArray` in O(1)).

---

## 4. Separation of Authoritative Immutable Blobs vs. Mutable Derived Cache

Per Section 3 & 5, authors must be able to **pin/override** derived spatial cells while still inspecting the underlying **simulated** value in `rule.explain(x, y)` without storing per-pixel rows in SQLite, while keeping derived raster caches garbage-collectible and excluded from authoritative canonical hashing.

We separate raster storage into **two distinct stores**:

1. **Authoritative Immutable Store (`raster_blobs` + `raster_chunk_refs`)**
   - `plane ∈ ('authored', 'pin_override')` only.
   - `raster_blobs` is content-addressed and strictly **immutable** (enforced by SQLite triggers) so every historical brush stroke, pin override, undo step, and snapshot remains permanently restorable.
   - Included in `canonical_root_sha256`.
   - `pin_override` is sparse: only chunks containing at least one author-pinned cell have a `pin_override` row.

2. **Mutable Derived Cache Store (`derived_raster_cache`)**
   - Stores rule-computed derived chunks (`soil_moisture`, `growing_season`, `species_suitability`, etc.) keyed by `(world_id, layer_id, cx, cy)` with `blob_sha256`, compressed `wsr1_zlib` `data`, `is_dirty`, `rule_version`, `params_hash`, and `computed_at_event_seq`.
   - **Mutable & garbage-collectible:** May be overwritten in place on recalculation, cleared, or evicted on demand without polluting immutable `raster_blobs`.
   - **Excluded from `canonical_root_sha256`** (recalculable deterministically from authoritative inputs + rule versions/parameters).
   - Recalculation events in `events` record **metadata only** (`rule_id`, `rule_version`, `params_hash`, `touched_chunks`, `output_hash`)—never raw derived raster blobs.

**Effective Resolution at `(x, y)` on a derived layer:**
1. If `raster_chunk_refs(plane='pin_override')` exists and `pin_override.valid[row, col] == True`:
   - `epistemic_state = PINNED`
   - `effective_value = pin_override.values[row, col]`
   - `simulated_value = derived_cache.values[row, col]` (or `None` if derived cache is unknown/uncomputed)
2. Else if `derived_raster_cache` exists and `derived_cache.valid[row, col] == True`:
   - `epistemic_state = DERIVED`
   - `effective_value = derived_cache.values[row, col]`
3. Else:
   - `epistemic_state = UNKNOWN`, `effective_value = None`.

Downstream rules always read the **effective** value (`where(pin_override.valid, pin_override.values, derived_cache.values)`), so author pins propagate causally downstream!

---

## 5. Cross-Chunk Halo Reads & Invalidation

### Halo-Padded Array Assembly
When a rule with `halo_meters = R` evaluates target chunk `(cx, cy)` on an input layer of resolution `cell_size_m`:
1. `halo_cells = ceil(R / cell_size_m)` (`0` when `R == 0`).
2. `chunk_span = ceil(R / chunk_size_m)`.
3. Allocate padded arrays of shape `(N + 2 * halo_cells, N + 2 * halo_cells)`:
   - `padded_values = np.zeros(..., dtype=np.float32)`
   - `padded_valid = np.zeros(..., dtype=np.bool_)` (all `False` = explicitly `unknown`!)
4. For each neighbor `(cx + dx, cy + dy)` with `dx, dy ∈ [-chunk_span, +chunk_span]`:
   - If the neighbor chunk exists in `raster_chunk_refs`, slice the intersecting strip into `padded_values` and `padded_valid`.
   - If the neighbor chunk is unactivated or has no data for that layer, its cells remain `padded_valid = False` (**never filled with `0.0` as valid data!**).
5. The rule evaluates on the padded array and slices out the interior `[halo_cells : halo_cells + N, halo_cells : halo_cells + N]`.
   - **Invariant:** Evaluating a finite-difference slope or distance-to-water kernel on two adjacent chunks produces identical values at shared boundary cells—zero chunk seams.

### Multi-Resolution Resampling Across Layers
When an output layer (`out_cell_m`) reads an input layer of different power-of-two resolution (`in_cell_m`):
- **Downsampling (`in_cell_m < out_cell_m`, factor $k = \text{out}/\text{in} \in \{2, 4, 8, \dots\}$):** Block-reduce $k \times k$ sub-cells using mask-aware aggregation (default: mean of valid sub-cells; output cell marked `unknown` if `valid_count == 0`, or configurable `min_valid_fraction`).
- **Upsampling (`in_cell_m > out_cell_m`):** Nearest-cell or mask-aware bilinear interpolation (explicitly declared by the rule) that never interpolates across `valid == False` boundaries without respecting unknown masks.

### Bounding-Box Cross-Chunk Invalidation
Whenever a command modifies a raster region or vector geometry covering world-meter bounding box:
$$B = [x_{\min}, x_{\max}] \times [y_{\min}, y_{\max}]$$
(for vector updates/deletes, $B = B_{\text{old}} \cup B_{\text{new}}$; for raster strokes, $B$ is the tight metric bounds of modified cells):

For each downstream rule $r$ in topological DAG order with spatial radius $R_r = \text{halo\_meters}(r)$:
1. Expand the dirty bounding box:
   $$B_r = [x_{\min} - R_r,\; x_{\max} + R_r] \times [y_{\min} - R_r,\; y_{\max} + R_r]$$
2. Compute candidate chunks:
   $$cx \in \left[\left\lfloor \frac{x_{\min} - R_r}{S} \right\rfloor,\; \left\lfloor \frac{x_{\max} + R_r}{S} \right\rfloor\right], \qquad cy \in \left[\left\lfloor \frac{y_{\min} - R_r}{S} \right\rfloor,\; \left\lfloor \frac{y_{\max} + R_r}{S} \right\rfloor\right]$$
3. Intersect with `active_chunks` (unactivated space is never dirtied or materialized).
4. Mark matching `(layer_id, cx, cy)` rows in `derived_raster_cache` `is_dirty = 1`, and propagate the union bounding box of newly dirtied chunks forward to downstream rules in the DAG.
5. Global fundamental edits (e.g., latitude, rainfall baseline, calendar) mark **all** `active_chunks` dirty for dependent rules.

---

## 6. Consequences

- **No chunk seams:** Neighbor halo assembly guarantees exact agreement across chunk boundaries for any `halo_meters` (e.g., `16m` for terrain slope, `500m` for water-feature moisture seepage).
- **Content-addressed storage efficiency:** Because chunk blobs are compressed and deduplicated by `blob_sha256`, unchanged chunks across undo steps or snapshots consume zero extra storage.
- **Uncharted integrity:** Newly activated chunks start with zero `raster_chunk_refs` rows (implicitly 100% `unknown`), and missing neighbor chunks automatically present `valid = False` in halos.
