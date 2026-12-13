# ADR-001: Non-Destructive Undo, Redo, and Snapshot-Based Branching

- **Status:** Accepted (Pre-M1a Gate)
- **Date:** 2026-12-13
- **Deciders:** World Studio Architecture
- **Related:** `ARCHITECTURE.md`, `docs/schemas/data-model.md`, `docs/schemas/canonical-export-hash.md`

---

## 1. Context

World Studio requires:
1. **Single Transactional Command Layer:** Every state change—including undo and redo—must update working tables and append an immutable event record in one atomic SQLite transaction.
2. **Non-destructive history:** Undoing an edit must **never delete rows** from the `events` table or erase past world history.
3. **Interactive latency for spatial and entity edits:** Undoing a raster brush stroke (`RasterPatch`), vector edit, or entity edit must execute in milliseconds even after thousands of prior events.
4. **Canonical portability & deterministic hashing:** Exported event logs and working states must serialize deterministically with zero orphaned ambiguity.
5. **Branching readiness:** Authors must be able to checkpoint worlds via snapshots and branch alternate timelines ("what if this river dried up?" or "what if the settlement developed differently?") without corrupting the original timeline.

We must choose an undo/redo mechanism explicitly before writing Milestone 1a code.

---

## 2. Options Considered

### Option A: Pure Branching Event DAG with Mutable Head Pointer (Git-like)
- Every event carries `parent_event_id`. A `branches` table stores a mutable `head_event_id`.
- **Undo** moves `head_event_id` backward to `parent_event_id` and reconstructs working state (either by replaying from the nearest snapshot or applying inverse deltas without recording an undo event).
- **Edit after Undo** creates a new child event branching off the older `parent_event_id`, leaving previously undone events on an anonymous side branch.

**Trade-offs:**
- *Pros:* Naturally represents arbitrary micro-branches if an author frequently explores alternate undo paths.
- *Cons:*
  - **Violates pure append-only event auditing:** Moving `head_event_id` backward is a side-channel mutation rather than a recorded event in the timeline.
  - **Proliferation of anonymous dead branches:** Every routine "brush stroke → undo → paint again" creates an unnamed orphaned DAG branch that clutters History UI, bloats canonical exports, and complicates deterministic content hashing (do dead branches get hashed or pruned?).
  - **Replay cost or duplicated inverse logic:** Without storing inverse payloads anyway, moving `head_event_id` backward requires replaying from a snapshot—slow for large raster histories.

### Option B: Pure Compensating Append-Only Events (No Snapshot/Branch Support)
- Every undoable command stores both `forward_payload_json` and `inverse_payload_json`.
- **Undo** executes an `UndoCommand` that applies the inverse payload and appends a new immutable event (`command_type = "Undo"`, `reverts_seq = k`).
- **Redo** executes a `RedoCommand` that re-applies the forward payload and appends a new immutable event (`command_type = "Redo"`, `reapplies_seq = k`).
- No built-in snapshot/branch model.

**Trade-offs:**
- *Pros:* Strictly linear `seq = 1..N` immutable log; O(1) undo/redo; fully compliant with Single Command Layer; trivially canonical-hashable.
- *Cons:* Doesn't by itself satisfy explicit "what-if" timeline branching or instant checkpoint restores.

### Option C (Chosen): Compensating Append-Only Events for Undo/Redo + Content-Addressed Snapshots for Explicit World Branching
Combine Option B's clean linear compensating undo/redo with lightweight, content-addressed `snapshots` and explicit `BranchWorldFromSnapshot`:
1. **Linear Append-Only Event Stream (`seq = 1..N`) per World:**
   - Every mutation—including `Undo`, `Redo`, and `RestoreSnapshot`—appends an immutable row to `events` in the same SQLite transaction that updates working state.
   - SQLite `BEFORE UPDATE` and `BEFORE DELETE` triggers make `events` strictly append-only.
2. **Explicit `forward_payload_json` and `inverse_payload_json`:**
   - Every undoable command captures its exact minimal pre-image inside `inverse_payload_json` at execution time.
   - For spatial raster strokes (`RasterPatch`), payloads reference **immutable content-addressed chunk blobs** (`old_blob_sha256` → `new_blob_sha256` per touched chunk) rather than storing pixel diffs inline. Undo/redo swaps blob SHA-256 pointers in O(touched chunks) time with zero blob duplication.
3. **Explicit Persisted `undo_state` (Stack Cursors):**
   - A small `undo_state(world_id)` row maintains `undo_stack_json` (list of active undoable `seq` IDs) and `redo_stack_json` (list of recently undone `seq` IDs) atomically inside the same transaction:
     - On normal undoable command `seq = S`: push `S` onto `undo_stack`; clear `redo_stack` (events remain permanently in `events`!).
     - On `Undo`: pop `S` from `undo_stack`, apply `events[S].inverse_payload_json`, append new event `seq = U` (`command_type = "Undo"`, `reverts_seq = S`), push `S` onto `redo_stack`.
     - On `Redo`: pop `S` from `redo_stack`, apply `events[S].forward_payload_json`, append new event `seq = R` (`command_type = "Redo"`, `reapplies_seq = S`), push `S` back onto `undo_stack`.
4. **Non-Undoable Boundary Commands:**
   - Structural genesis or immutable catalog commands (`CreateWorld`, `RegisterArchetype`) set `undoable = 0` and are not pushed onto `undo_stack`. (Author edits *before* a `RegisterArchetype` remain safely undoable as long as they don't violate FK integrity—and because `RegisterArchetype` only adds an immutable catalog version, earlier entity edits stay independent.)
   - `UpdateDefinition` (creating v2) is undoable **only while zero active instances reference v2**; if an instance was migrated to v2, the user undoes the migration first (which is on top of the stack anyway!).
5. **Derived State Interaction on Undo/Redo:**
   - Undo/redo reverts **authoritative state** (singleton fundamental instances, definition status, instances, instance geometries, pins/overrides, authored rasters, notes) and marks affected downstream derived chunks/properties dirty in the mutable `derived_raster_cache` via the halo-aware dependency DAG.
   - Because derived state lives in a separate mutable, garbage-collectible cache store and recalculation events record metadata only (`rule_id`, `rule_version`, `params_hash`, `touched_chunks`, `output_hash`), recalculation restores consistent derived values without storing derived raster blobs in immutable history.
   - Pinned overrides (`pin_override` plane / `EpistemicState.PINNED`) *are* authoritative author state and therefore have exact inverse payloads restored on undo/redo.
6. **Snapshots & Explicit Timeline Branching:**
   - `CreateSnapshot` records an immutable checkpoint (`snapshot_id`, `event_seq`, `world_tick`, `canonical_root_sha256`, and a compact `state_bundle_json` referencing content-addressed `raster_blobs`).
   - `RestoreSnapshot` replaces working state with the snapshot's state inside a single transaction and records a `RestoreSnapshot` event whose `inverse_payload_json` references an automatic pre-restore state snapshot—meaning even a snapshot restore is 100% undoable!
   - `BranchWorldFromSnapshot` creates a new independent `world_id` initialized from snapshot `S` with provenance pointers (`parent_world_id`, `branched_from_event_seq`, `branched_from_snapshot_id`). Intentional world branching gets a clean, named world timeline without polluting everyday undo/redo with dead DAG branches.

---

## 3. Decision

Adopt **Option C**: Compensating Append-Only Events with persisted `undo_stack` / `redo_stack` for everyday non-destructive undo/redo, paired with content-addressed `snapshots` for checkpoint restore and explicit `BranchWorldFromSnapshot` timeline branching.

---

## 4. Consequences & Safeguards

- **Blob retention invariant:** Content-addressed `raster_blobs` referenced by any row in `events` or `snapshots` are never deleted (enforced by immutability trigger on `raster_blobs`), guaranteeing every historical event and snapshot remains restorable forever.
- **Deterministic Canonical Export:** Because `events` is a strictly ordered `1..N` sequence and `undo_state` is a deterministic function of `events`, canonical export/import reproduces exact undo/redo stack state across fresh SQLite databases.
- **Trade-off accepted:** If a user performs `Edit A → Undo A → Edit B`, the UI's linear Redo button cannot re-apply `A` directly (standard creative-tool UX); however, `A` and its full payload remain permanently visible in the History timeline and can be inspected or restored via prior snapshots.

---

## 5. Known Limitation (Stateful Simulation Interaction)

Compensating-event undo works cleanly for stateless author edits and stateless derived recalculations (Milestones 1–2). However, **once stateful tick-driven simulation exists (Milestone 3+)**, undoing an earlier author edit after subsequent stateful simulation events have mutated the same entities or spatial targets can violate causal consistency across intermediate ticks.

- **Policy:** When later stateful simulation events (`actor_kind = "simulation"` with `simulation_mode = "stateful_tick"`) have touched any target overlapping the candidate undo event's `affected_targets`, `UndoCommand` MUST **refuse the undo** (`UndoBlockedBySimulationError`) and direct the user to **`RestoreSnapshot`** instead.
