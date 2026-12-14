# ADR-004: Active World Clock, Multi-Rate Stateful Simulation, Action-Proposal Contract & Auto-Snapshot Retention

- **Status:** Accepted — Amended by [ADR-005](ADR-005-constraint-taxonomy-and-mechanisms-not-institutions.md) (`seconds_per_tick = 86400.0 s` daily default, `EpistemicState.SIMULATED`, 4-kind constraint taxonomy, `ScheduledEvent` queue deferred)
- **Date:** 2026-12-13
- **Deciders:** World Studio Architecture
- **Related:** `docs/decisions/ADR-001-non-destructive-undo.md`, `docs/schemas/data-model.md`, `docs/rules/rule-plugin-contract.md`, `docs/schemas/canonical-export-hash.md`

---

## 1. Context

Milestones 1 and 2 established World Studio's single transactional Command Layer, registered YAML Archetypes with closed `roles` and `semantics`, planar chunked rasters with unknown masks and cross-chunk halos, non-destructive undo/redo, content-addressed snapshots, and **stateless derived** environmental rules (`UpdateMode.STATELESS_DERIVED`).

Milestone 3 introduces **time-stepped stateful world evolution** (`UpdateMode.STATEFUL_TICK`) and validates it end-to-end on a pre-industrial **tropical river village** (~10 adults, 6 children, households with kinship, wood/stone shelters, storage, cultivated fields, a village school, and pre-industrial carts + iron/mechanical tools) stepped deterministically across at least **one full orbital year** (incorporating the **M2.1** wet/dry tropical rainfall seasonality prerequisite).

Before writing M3 application code, four architectural mechanisms must be locked down explicitly:

1. **Tick Pipeline & Stateless/Stateful Ordering:** How advancing the `WorldClock` interleaves due scheduled events, time/season-dependent stateless environmental rasters (such as wet/dry season soil moisture), and multi-rate stateful tick rules (`cadence_ticks`).
2. **Action-Proposal Contract (*Rule/Agent Proposes, World Engine Validates & Executes*):** How `STATEFUL_TICK` rules (and future M5 SLM/LLM inhabitant agents) propose authoritative world mutations without bypassing `CommandBus`, violating schema/unit/conservation invariants, or overwriting author `PINNED` overrides.
3. **Determinism & Batch-Invariance:** Ensuring `same start state + prng_seed + N ticks` produces an identical `compute_current_state_hash` regardless of step batch size (`step(N)` vs. `N × step(1)`) or intermediate export/import across SQLite files.
4. **Periodic Auto-Snapshots & Bounded Storage Retention:** Because ADR-001 §5 refuses linear compensating `Undo` across overlapping `stateful_tick` events and directs authors to `RestoreSnapshot`, active clock runs must automatically checkpoint the world—without unbounded linear growth of the `snapshots` table over years of simulation.

---

## 2. Options Considered

### 2.1 Stateful Rule Mutation Model

- **Option A — Direct In-Memory Entity Mutation Inside `evaluate_tick()`:**
  - *Pros:* Less boilerplate inside rule code.
  - *Cons:* Order-dependent side effects if two rules touch the same household or storage building; easy to violate SI ranges or overwrite `EpistemicState.PINNED` properties; incompatible with Milestone 5's *"Agent Proposes, World Engine Validates & Executes via Command Layer"* architecture.
- **Option B (Chosen) — Declarative `StateTransitionProposal` Envelopes Validated by Engine & Committed via `CommandBus`:**
  - Every `STATEFUL_TICK` rule reads from a read-only `RuleReadContext` (`PRAGMA query_only = ON`) and returns typed `StateTransitionProposal` records (`set_property`, `adjust_quantity`, `transfer_inventory`, `schedule_event`, `emit_warning`).
  - A deterministic `ProposalValidator` checks every proposal against registered Archetype `FieldSpec` bounds, SI units, conservation/capacity invariants, and `EpistemicState.PINNED` locks over an in-tick staging snapshot before committing one atomic `ApplyStatefulTickCommand` per active tick (or coalesced quiet tick) through `CommandBus`.

### 2.2 Auto-Snapshot Retention Strategy

- **Option A — Keep Every Auto-Snapshot Forever:**
  - *Cons:* Daily auto-snapshots over a 15-year simulated village timeline create ~5,400+ full `state_bundle_json` rows in `snapshots`, bloating SQLite file size and cluttering the History workspace.
- **Option B — Simple Ring Buffer (Keep Last `K` Only):**
  - *Cons:* Stepping through one year with daily auto-snapshots and `K = 10` discards every checkpoint older than 10 days, losing seasonal historical restore/branch points (e.g., "branch from last wet-season planting").
- **Option C (Chosen) — Tiered Retention (`Keep Last K` + `One Anchor Snapshot per Elapsed Season`) with Manual Snapshot Immunity:**
  - Manual author snapshots (`is_auto = False`) are **never** auto-pruned.
  - Auto-snapshots (`is_auto = True`) retain the union of:
    1. The **`K` most recent** auto-snapshots (fine-grained recent rollback window, e.g., `K = 10`), and
    2. The **earliest auto-snapshot recorded in each `(year, season_id)`** (or `(year, quarter)` when calendar seasons are `unknown`), preserving one seasonal checkpoint across multi-year runs.
  - Older non-anchor auto-snapshots outside this union are pruned atomically inside the Command Layer when a new auto-snapshot is recorded, bounding auto-snapshot row count to `<= K + seasons_elapsed`.

### 2.3 Continuous Play/Pause Execution Model

- **Option A — Background Server Thread Mutating SQLite Asynchronously:**
  - *Cons:* Races with author edits, complicates FastAPI request lifecycles, and hides errors.
- **Option B (Chosen) — Stateless Deterministic Backend `AdvanceClock` Endpoint + Cancelable Client-Paced Play Loop:**
  - Backend exposes deterministic, synchronous tick advancement (`POST /api/worlds/{world_id}/clock/advance` accepting `ticks` or `until: "next_day" | "next_season"`).
  - Studio Web's **Play / Pause** toggle drives cancelable sequential step requests while unpaused, immediately pausing if the author starts painting, editing an entity, or encounters an error.

---

## 3. Decision & Detailed Contract

### 3.1 Deterministic Single-Tick Pipeline (`τ = t + 1`) & Default Tick Length

- **Default Tick Length ([ADR-005](ADR-005-constraint-taxonomy-and-mechanisms-not-institutions.md)):** `seconds_per_tick = 86400.0` SI seconds (`1 standard day/tick`; configurable per world via `CreateWorldCommand` / `ConfigureClockCommand`). For an `86,400 s` world day and `360`-day orbital year, `1 day = 1 tick`, `1 season (90 d) = 90 ticks`, and `1 full year = 360 ticks`. Daily rules scale rates by `dt_days = seconds_per_tick / day_length` so non-Earth day lengths and sub-daily tick configurations remain exact without quiet-tick coalescing machinery.
- **1-Year Acceptance Runtime Target:** At default `seconds_per_tick = 86400.0 s` (`360` ticks), advancing the M3 tropical river village sandbox world across **1 full orbital year**—including seasonal raster refreshes and tiered auto-snapshots—MUST complete in **`< 2.0 seconds`** on a standard developer laptop while preserving exact tick-by-tick equivalence (`advance_ticks(N) == N × advance_ticks(1)` on `compute_current_state_hash`).

When advancing from `current_tick = t` by `N >= 1` ticks, the engine executes each tick `τ` in `t + 1 .. t + N` identically:

1. **Clock & Calendar Resolution:**
   - Advance logical clock cursor to `τ` (`elapsed_seconds = τ * seconds_per_tick`) and resolve `CalendarReadout(τ)` (`year`, `day_of_year`, `day_fraction`, `active_season_id`) from the world's calendar singleton semantics.
2. **Seasonal Stateless Environmental Refresh:**
   - When `τ` crosses an integer `day_of_year` boundary (or any upstream authoritative input is dirty) and climate rainfall seasonality (`seasonal_rainfall_amplitude`) is active, refresh `env.soil_moisture` into `derived_raster_cache` so stateful rules read up-to-date seasonal moisture.
3. **Multi-Rate `STATEFUL_TICK` Rule Evaluation:**
   - Iterate enabled `STATEFUL_TICK` rules in topological DAG order.
   - Each due rule receives a read-only `RuleReadContext` reflecting prior rules' accepted proposals within tick `τ` (staged overlay) and a deterministic PRNG substream `derive_substream_seed(world.prng_seed, f"{rule_id}@{version}", tick=τ)`.
4. **Proposal Validation & Atomic `CommandBus` Commit:**
   - `ProposalValidator` validates every proposal under [ADR-005](ADR-005-constraint-taxonomy-and-mechanisms-not-institutions.md):
     - **Structural integrity:** Target instance/field exists and value satisfies `FieldSpec` type, canonical SI unit, and `[min_value, max_value]`.
     - **Pin immunity & `EpistemicState.SIMULATED`:** If a target property has `epistemic_state == EpistemicState.PINNED`, its effective `value` is **never** overwritten (`simulated_value` records what the rule computed); unpinned properties updated by stateful proposals carry `EpistemicState.SIMULATED`.
     - **Physical conservation, non-negativity & capacity:** `transfer_quantity` / `adjust_quantity` proposals cannot drive mass/count fields below `0.0` or above declared capacity (`storage_capacity_mass`); clamped or rejected proposals record an explicit `ProposalOutcome`.
     - **Capability enforcement:** Proposals activating or referencing a `power_source` outside the world's `permitted_power_sources` singleton are rejected (`rejected_capability`), whereas author edits remain non-blocking warnings.
   - Commit via `ApplyStatefulTickCommand` (`actor_kind = "simulation"`, `simulation_mode = "stateful_tick"`, `undoable = False`):
     - Updates `world_clock` (`current_tick = τ`, `prng_step_counter`), mutates affected `instances`, updates `consistency_warnings`, and appends one immutable `events` row listing exact `affected_targets` and `rule_snapshot`.
5. **Auto-Snapshot & Retention Check:**
   - If `clock.auto_snapshot_interval_ticks` is set (`M >= 1`) and `τ % M == 0` (or `auto_snapshot_keep_one_per_season` is enabled and `active_season_id` changed at `τ`):
     - Execute `CreateSnapshotCommand(is_auto=True, season_key=f"y{year}:{active_season_id}")` followed atomically by retention pruning (`keep_recent = K` + earliest auto-snapshot per `season_key`).

### 3.2 Typed `StateTransitionProposal` Vocabulary

```python
class SetPropertyProposal(BaseModel):
    kind: Literal["set_property"] = "set_property"
    proposer_rule_id: str
    instance_id: str
    field_name: str
    new_value: Any
    using_power_source: str | None = None
    reason: str

class AdjustQuantityProposal(BaseModel):
    kind: Literal["adjust_quantity"] = "adjust_quantity"
    proposer_rule_id: str
    instance_id: str
    field_name: str
    delta: float
    min_floor: float | None = 0.0
    max_ceiling: float | None = None
    max_ceiling_field: str | None = None
    using_power_source: str | None = None
    reason: str

class TransferQuantityProposal(BaseModel):
    kind: Literal["transfer_quantity"] = "transfer_quantity"
    proposer_rule_id: str
    source_instance_id: str
    source_field: str
    target_instance_id: str
    target_field: str
    target_capacity_field: str | None = None
    amount: float = Field(gt=0.0)
    allow_partial: bool = True
    using_power_source: str | None = None
    reason: str

class EmitWarningProposal(BaseModel):
    kind: Literal["emit_warning"] = "emit_warning"
    proposer_rule_id: str
    warning_id: str
    severity: Literal["info", "warning"] = "warning"
    target_kind: str = "instance"
    target_id: str
    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)
```

### 3.3 Technology as World Content, Zero Magic Numbers in Rules & M5 Cognition Boundary

1. **Technology level is world content, never engine vocabulary:**
   - The platform MUST NOT hardcode `"pre-industrial"` power enums (such as banning `"motorized"` or `"electric"` in engine code), because a world's technology evolves over years and different worlds have different tech eras.
   - Instead, a world's technology singleton fundamental declares `permitted_power_sources` (`FieldSemantic.PERMITTED_POWER_SOURCES`, `FieldType.JSON` list of strings, e.g., `["manual", "animal_draft", "mechanical"]` in the M3 pre-industrial tropical village sandbox).
   - Equipment, tool, vehicle, or machine definitions/instances may declare `power_source` (`FieldSemantic.POWER_SOURCE`). Under [ADR-005](ADR-005-constraint-taxonomy-and-mechanisms-not-institutions.md)'s **Capability** constraint tier, authoring an entity whose `power_source` is outside `permitted_power_sources` is **never blocked** (it surfaces a non-blocking `CAPABILITY_POWER_SOURCE_MISMATCH` warning so authors can introduce relics, prototypes, or exceptions), while `ProposalValidator` **enforces** capability constraints on simulation proposals.
2. **Zero world numbers in rule code (enforced by AST architecture test):**
   - Every domain quantity used by any `RulePlugin`—including adult/child daily food rations (`kg/day`), crop maturation days (`day`), base yields (`kg/m^2`), moisture/temperature thresholds (`1`, `K`), adulthood and school age thresholds (`yr`), daily school instruction duration (`s`), storage spoilage rates (`1/day`), structural decay/maintenance rates (`1/yr`), and tool/cart multipliers—MUST come from either:
     - An **authored Archetype/Definition/Instance/Singleton field** (via `FieldSemantic`), or
     - A **declared typed `RuleParameterSpec`** on `RuleMetadata.parameters` with canonical `si_unit` and valid range,
     and MUST be surfaced in `rule.explain(target)` (`inputs` and `parameters`).
   - An AST architecture guard test (`tests/architecture/test_import_boundaries.py`) scans `src/world_studio/simulation/rules/*.py` outside `RuleMetadata` declarations and rejects bare domain numeric literals in rule evaluation logic (permitting only structural math identities `{-1, 0, 0.5, 1, 2, 100}` and floating-point zero-division epsilons `<= 1e-6`).
3. **Zero hardcoded village entities & strict M5 cognition separation:**
   - All M3 rules select entities exclusively via closed `ArchetypeRole`, `FieldSemantic`, and `RelationshipSemantic` contracts (`SCHEMA_SEMANTICS_VERSION = 2`) with zero string name-guessing.
   - M3 inhabitants operate solely on objective world state and deterministic Tier-0 rule proposals. Per-inhabitant subjective belief graphs and SLM/LLM cognition remain strictly deferred to Milestone 5 (after Milestone 4's read-only 3D client), and will emit the same `StateTransitionProposal` envelopes into `ProposalValidator`.

---

## 4. Consequences & Verification Gates

1. **Bit-Exact Determinism Gate:** Stepping two identical worlds (or one exported/imported clone) by `N` ticks with identical `prng_seed`—whether via `advance(N)` or `N × advance(1)`—must produce identical `compute_current_state_hash` digests.
2. **ADR-001 Undo Safety Preserved:** Because `ApplyStatefulTickCommand` populates exact `affected_targets` with `simulation_mode = "stateful_tick"`, `UndoCommand` automatically blocks unsafe linear undo on simulation-mutated targets while still permitting undo on unrelated author notes or untouched entities, and periodic auto-snapshots guarantee a nearby `RestoreSnapshot` checkpoint is always available.
3. **Bounded Snapshot Storage Gate:** Over multi-year runs, auto-snapshot count is strictly bounded by `K + elapsed_seasons` while all manual author snapshots remain untouched.
