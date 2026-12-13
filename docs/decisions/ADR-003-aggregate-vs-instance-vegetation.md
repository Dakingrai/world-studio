# ADR-003: Aggregate Raster vs. Individual Instance Vegetation Coexistence

- **Status:** Design Document Only — Deferred Past Milestone 3 (Not Implemented in M1, M2, or M3)
- **Date:** 2026-12-13
- **Deciders:** World Studio Architecture
- **Related:** `VISION.md` (Principle 10), `docs/decisions/ADR-002-planar-chunks-halos-unknown-masks.md`, `docs/rules/rule-plugin-contract.md`

---

## 1. Context

World Studio embraces **progressive fidelity & multi-scale representation**:
- At coarse scale (e.g., a distant hillside or `4km × 4km` surrounding woodland), representing every individual tree as a SQLite `Instance` row would create tens of thousands of unauthored entities that add authoring friction and storage overhead without narrative value. Here, vegetation is naturally represented as an **aggregate raster density layer** (e.g., `vegetation_density` in stems/m² or canopy cover fraction `[0, 1]`, optionally per species/archetype group).
- At fine scale (e.g., an orchard behind a mill or named landmark trees in a focal clearing), individual plants are authored as placed **`Instance`** entities with coordinates `(x_m, y_m)`, stable IDs, relationships, notes, and per-instance provenance/pins.

**The Core Risk — Double-Counting:**
If an author paints a broad aggregate woodland density across a valley *and* places individual plant instances in a clearing or along a road inside that valley, any ecological or resource rule (canopy shade, evapotranspiration, biomass, wood/fruit yield, wildlife habitat, future settlement foraging) that naively sums `aggregate_raster + placed_instances` will **double-count** vegetation. Conversely, if an author clears trees inside a village clearing, background aggregate woodland must not silently "bleed back in" underneath.

We must lock down the coexistence, reconciliation, and scale-transition contract before Milestone 2/3.

---

## 2. Options Considered

### Option A: Chunk-Level Mutually Exclusive Mode (`aggregate` XOR `instance`)
- Every `256m × 256m` chunk is flagged either `aggregate_only` or `instance_only`.
- *Pros:* Trivial accounting—no overlap possible within a chunk.
- *Cons:*
  - A `256m × 256m` chunk is 6.55 hectares (thousands of forest trees). Placing a single named oak tree near the edge of a forest would force either banning the instance or authoring thousands of individual trees across the entire chunk.
  - Hard square chunk-edge transitions look unnatural and clash with organic worldbuilding boundaries (clearings, orchards, riverbanks).

### Option B: Destructive Raster Carving on Instance Placement
- Placing an instance automatically subtracts its stem/canopy contribution from the authored `aggregate_density` raster.
- *Pros:* Single raster + instance sum works without reconciliation math.
- *Cons:*
  - **Destroys author intent and provenance:** Moving or deleting an instance leaves a permanent scar in the authored aggregate raster unless complex undo coupling is maintained.
  - Confuses authored background density with derived instance footprint subtraction.

### Option C (Chosen): Non-Destructive Two-Layer Reconciliation (Explicit `representation_mode` Polygons + Per-Cell Residual Accounting)
Keep authored aggregate rasters and placed instances **completely independent as authored inputs**, and reconcile them deterministically inside a shared `spatial.vegetation` utility consumed by all ecological rules:

#### Layer 1 — Explicit Region/Polygon `representation_mode` (Vector Features)
Vector features of `feature_type = "vegetation_zone"` (or any `region`/`field` polygon) may carry an explicit `representation_mode` property (optionally scoped to an `archetype_id` or `definition_id`, or `"all_vegetation"`):
- `hybrid` *(default outside explicit zones)*: Aggregate raster and individual instances may coexist; double-counting is prevented via Residual Accounting (Layer 2).
- `instance_only` *(e.g., an authored Village Clearing, Orchard, or Managed Field)*: Inside this polygon, the **residual aggregate contribution is unconditionally suppressed to `0.0`** during effective vegetation evaluation—even if `N_inst == 0` (so an empty cleared meadow stays cleared without erasing the underlying valley-wide raster).
- `aggregate_only` *(e.g., Distant Wildlands)*: Aggregate density governs; placing individual instances inside an `aggregate_only` zone is still permitted by human authority but emits a **non-blocking consistency warning** (`INSTANCE_IN_AGGREGATE_ONLY_ZONE`) prompting the author to switch the zone to `hybrid` or `instance_only`.

*(If overlapping zones exist, the polygon with higher `priority`—or smaller area on tie—wins deterministically.)*

#### Layer 2 — Per-Cell Residual Accounting (in `hybrid` Space)
For any raster cell $c$ of area $A_c = \text{cell\_size\_m}^2$ in `hybrid` space:
- Let $D_{\text{agg}}(c)$ be the authored aggregate density (stems/m²) in cell $c$, giving aggregate stem count $N_{\text{agg}}(c) = D_{\text{agg}}(c) \cdot A_c$ (when `valid == True`).
- Let $N_{\text{inst}}(c)$ be the count (or weighted canopy area) of active placed plant instances whose `(x_m, y_m)` falls in cell $c$.
- Define the **residual aggregate** (unrepresented background plants) as:
  $$N_{\text{agg,residual}}(c) = \begin{cases} 0 & \text{if cell } c \text{ is inside an } \texttt{instance\_only} \text{ zone} \\ \max\big(0,\; N_{\text{agg}}(c) - N_{\text{inst}}(c)\big) & \text{if } \texttt{hybrid} \text{ and } D_{\text{agg}}(c) \text{ is known} \\ \text{unknown} & \text{if } \texttt{hybrid} \text{ and } D_{\text{agg}}(c) \text{ is unknown} \end{cases}$$
- Then the **effective total population** is strictly additive without double-counting:
  $$N_{\text{eff}}(c) = N_{\text{inst}}(c) + N_{\text{agg,residual}}(c) = \max\big(N_{\text{agg}}(c),\; N_{\text{inst}}(c)\big) \quad (\text{in hybrid known cells})$$

**Behavior Check:**
| Scenario (cell $c$) | $N_{\text{agg}}$ | $N_{\text{inst}}$ | Zone Mode | $N_{\text{agg,residual}}$ | $N_{\text{eff}}$ | Why It Works |
| --- | --- | --- | --- | --- | --- | --- |
| Distant forest | 10 | 0 | `hybrid` | 10 | 10 | Pure aggregate density |
| 2 landmark trees in forest | 10 | 2 | `hybrid` | 8 | 10 | **Zero double-counting**: 2 named + 8 background |
| Dense planted orchard | 3 | 12 | `hybrid` | 0 | 12 | Author-placed instances override lower background |
| Cleared village square | 10 | 0 | `instance_only` | 0 | 0 | Clearing stays empty; valley raster untouched |
| 1 tree in uncharted space | `unknown` | 1 | `hybrid` | `unknown` | `1 + unknown_bg` | Placed tree is known (`authored`); background explicitly reported `unknown` (never coerced to 0!) |

*(Canopy cover fraction $C \in [0, 1]$ uses the same non-overlapping residual formula: $C_{\text{agg,residual}}(c) = \max(0, C_{\text{agg}}(c) - C_{\text{inst}}(c))$ where $C_{\text{inst}}(c) = \min(1, \sum_i \pi r_i^2 / A_c)$.)*

---

## 3. Deterministic Scale Transitions (M2/M3 Commands)

Because both representations share the same reconciliation contract, transitioning a region between coarse and fine detail is a clean, reversible Command Layer operation:

1. **`PromoteRegionToInstancesCommand` (Aggregate → Instances):**
   - Inputs: `region_feature_id`, target `(definition_id, definition_version)`, optional spacing/min-suitability filter, deterministic `prng_seed`.
   - Samples instance positions inside the polygon via seeded Poisson-disk sampling matched to the cell's `N_agg` (weighted by `species_suitability` if available).
   - Creates `Instance` rows and sets the region's `representation_mode = "instance_only"` inside **one atomic transaction** (100% undoable in a single `Undo`).
   - Leaves the underlying `aggregate_density` raster intact (suppressed by `instance_only`).
2. **`DemoteRegionToAggregateCommand` (Instances → Aggregate):**
   - Inputs: `region_feature_id`, target `aggregate_layer_id`.
   - Rasterizes active instances inside the polygon into `aggregate_density` (as a `RasterPatch`), soft-deletes those instances, and switches the region to `aggregate_only` inside **one atomic transaction** (100% undoable in a single `Undo`).

---

## 4. Scope Across Milestones

> [!IMPORTANT]
> **Implementation Deferral:** ADR-003 is retained as an architectural design record only. **None of ADR-003 (neither `vegetation_zone` reconciliation nor `Promote`/`Demote` commands) is implemented in Milestone 1, Milestone 2, or Milestone 3.** In Milestone 3, cultivated fields and notable trees are authored as individual `Instances`, while wider vegetation remains represented by the Milestone 2 species suitability rasters. Because spatial features are archetype-driven instances with optional planar geometries (`instance_geometries`), this design can be introduced cleanly after Milestone 3 without altering the M1–M3 data kernel.

- **M1–M3:** Not implemented (cultivated fields and notable trees are `Instances`; broader vegetation stays as M2 suitability rasters; no `Promote`/`Demote` commands).
- **Post-M3 (M3.5+):** Register a vegetation zone archetype (carrying `representation_mode`), implement `spatial/vegetation.py` residual reconciliation, and add `PromoteRegionToInstancesCommand` / `DemoteRegionToAggregateCommand`.

---

## 5. Consequences

- **Zero double-counting by construction:** Every ecological rule reads through `reconcile_vegetation(cell)` instead of naively summing raw layers and instances.
- **Non-destructive authoring:** Moving or removing an individual tree never leaves permanent scars on painted woodland rasters.
- **Explicit epistemic honesty:** Placing an instance in an uncharted cell never fabricates a `0.0` aggregate background; `explain()` explicitly shows `authored_instances = 1, aggregate_background = unknown`.
