# ADR-004: Active World Clock, Multi-Rate Stateful Simulation, Action-Proposal Contract & Auto-Snapshot Retention

- **Status:** Proposed (Pre-M3 Gate — Awaiting Review)
- **Date:** 2026-12-13
- **Deciders:** World Studio Architecture
- **Related:** `docs/decisions/ADR-001-non-destructive-undo.md`, `docs/schemas/data-model.md`, `docs/rules/rule-plugin-contract.md`, `docs/schemas/canonical-export-hash.md`

---

## 1. Context

Milestones 1 and 2 established World Studio's single transactional Command Layer, registered YAML Archetypes with closed `roles` and `semantics`, planar chunked rasters with unknown masks and cross-chunk halos, non-destructive undo/redo, content-addressed snapshots, and **stateless derived** environmental rules (`UpdateMode.STATELESS_DERIVED`).

Milestone 3 introduces **time-stepped stateful world evolution** (`UpdateMode.STATEFUL_TICK`) and validates it end-to-end on a pre-industrial **tropical river village** (~10 adults, 6 children, households with kinship, wood/stone shelters, storage, cultivated fields, a village school, and pre-industrial carts + iron/mechanical tools) stepped deterministically across at least **one full orbital year** (incorporating the **M2.1** wet/dry tropical rainfall seasonality prerequisite).

Before writing M3 application code, four architectural mechanisms must be locked down explicitly:

1. **Tick Pipeline & Stateless/Stateful Ordering:** How advancing the `WorldClock` interleaves due scheduled events, time/season-dependent stateless environmental rasters (such as wet/dry season soil moisture), and multi-rate stateful tick rules (`cadence_ticks`).
2. **Action-Proposal Contract (*Rule/Agent Proposes, World Engine Validates & Executes*):** How `STATEFUL_TICK` rules (and future M4 SLM/LLM inhabitant agents) propose authoritative world mutations without bypassing `CommandBus`, violating schema/unit/conservation invariants, or overwriting author `PINNED` overrides.
3. **Determinism & Batch-Invariance:** Ensuring `same start state + prng_seed + N ticks` produces an identical `compute_current_state_hash` regardless of step batch size (`step(N)` vs. `N × step(1)`) or intermediate export/import across SQLite files.
4. **Periodic Auto-Snapshots & Bounded Storage Retention:** Because ADR-001 §5 refuses linear compensating `Undo` across overlapping `stateful_tick` events and directs authors to `RestoreSnapshot`, active clock runs must automatically checkpoint the world—without unbounded linear growth of the `snapshots` table over years of simulation.

---

## 2. Options Considered

### 2.1 Stateful Rule Mutation Model

- **Option A — Direct In-Memory Entity Mutation Inside `evaluate_tick()`:**
  - *Pros:* Less boilerplate inside rule code.
  - *Cons:* Order-dependent side effects if two rules touch the same household or storage building; easy to violate SI ranges or overwrite `EpistemicState.PINNED` properties; incompatible with Milestone 4's *"Agent Proposes, World Engine Validates & Executes via Command Layer"* architecture.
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

### 3.1 Deterministic Single-Tick Pipeline (`τ = t + 1`)

When advancing from `current_tick = t` by `N >= 1` ticks, the engine executes each tick `τ` in `t + 1 .. t + N` identically:

1. **Clock & Calendar Resolution:**
   - Advance logical clock cursor to `τ` (`elapsed_seconds = τ * seconds_per_tick`) and resolve `CalendarReadout(τ)` (`year`, `day_of_year`, `day_fraction`, `active_season_id`) from the world's calendar singleton semantics.
2. **Scheduled Events Dispatch (`due_tick == τ`):**
   - Partition `clock.scheduled_events` into due (`due_tick <= τ`) and future (`due_tick > τ`).
   - Sort due events canonically by `(due_tick, priority, event_id)` and convert their payloads into validated `StateTransitionProposal` entries at the head of tick `τ`.
3. **Seasonal Stateless Environmental Refresh:**
   - When `τ` crosses an orbital day boundary (or any upstream authoritative input is dirty) and climate rainfall seasonality (`seasonal_rainfall_amplitude`) is active, mark time-modulated `STATELESS_DERIVED` layers (`env.soil_moisture`) dirty and recalculate dirty `STATELESS_DERIVED` rules in topological order into `derived_raster_cache` so stateful rules read up-to-date seasonal moisture.
4. **Multi-Rate `STATEFUL_TICK` Rule Evaluation:**
   - Iterate enabled `STATEFUL_TICK` rules in topological DAG order.
   - A rule executes on tick `τ` iff `τ % effective_cadence_ticks == 0` (where `effective_cadence_ticks` comes from `RuleMetadata.cadence_ticks` or an integer parameter named by `cadence_param_name`, or defaults to `ticks_per_world_day` when `cadence_mode = "per_world_day"`).
   - Each due rule receives a read-only `RuleReadContext` reflecting prior rules' accepted proposals within tick `τ` (staged overlay) and a deterministic PRNG substream `derive_substream_seed(world.prng_seed, f"{rule_id}@{version}", tick=τ)`.
5. **Proposal Validation & Atomic `CommandBus` Commit:**
   - `ProposalValidator` validates every proposal:
     - **Target existence & schema conformance:** Target instance/field exists and value satisfies `FieldSpec` type, canonical SI unit, and `[min_value, max_value]`.
     - **Pin immunity:** If a target property has `epistemic_state == EpistemicState.PINNED`, its effective `value` is **never** overwritten; `simulated_value` records what the rule computed and the pin remains intact.
     - **Conservation & non-negativity:** `transfer_inventory` / `adjust_quantity` proposals cannot drive mass/count fields below `0.0` or above declared capacity; partial/clamped or rejected proposals record an explicit `ProposalOutcome` reason rather than silently corrupting totals.
   - Commit via `ApplyStatefulTickCommand` (`actor_kind = "simulation"`, `simulation_mode = "stateful_tick"`, `undoable = False`):
     - Updates `world_clock` (`current_tick = τ`, `prng_step_counter`, remaining + newly scheduled `scheduled_events`), mutates affected `instances`, updates `consistency_warnings`, and appends one immutable `events` row listing exact `affected_targets` (e.g., `["clock", "instance:inst_field_01", "instance:inst_granary_01"]`) and `rule_snapshot`.
6. **Auto-Snapshot & Retention Check:**
   - If `clock.auto_snapshot_interval_ticks` is set (`M >= 1`) and `τ % M == 0` (or `auto_snapshot_keep_one_per_season` is enabled and `active_season_id` changed at `τ`):
     - Execute `CreateSnapshotCommand(is_auto=True, season_key=f"y{year}:{active_season_id}")` followed atomically by retention pruning (`keep_recent = K` + earliest auto-snapshot per `season_key`).

### 3.2 Typed `StateTransitionProposal` Vocabulary

```python
class SetInstancePropertyProposal(BaseModel):
    kind: Literal["set_instance_property"] = "set_instance_property"
    proposer_rule_id: str
    instance_id: str
    field_name: str
    new_value: Any
    epistemic_state: Literal["authored", "derived"] = "authored"
    reason: str

class AdjustInventoryProposal(BaseModel):
    kind: Literal["adjust_inventory"] = "adjust_inventory"
    proposer_rule_id: str
    instance_id: str
    inventory_field: str
    item_key: str          # Definition slug/id or resource key (e.g. "rice_grain", "iron_hoe")
    delta_quantity: float  # Canonical SI (kg for bulk commodities, count "1" for discrete tools/carts)
    reason: str

class TransferInventoryProposal(BaseModel):
    kind: Literal["transfer_inventory"] = "transfer_inventory"
    proposer_rule_id: str
    source_instance_id: str
    source_inventory_field: str
    target_instance_id: str
    target_inventory_field: str
    item_key: str
    quantity: float = Field(gt=0.0)
    reason: str

class ScheduleEventProposal(BaseModel):
    kind: Literal["schedule_event"] = "schedule_event"
    proposer_rule_id: str
    due_tick: int = Field(ge=1)
    event_type: str
    target_id: str
    priority: int = 100
    payload: dict[str, Any] = Field(default_factory=dict)
    reason: str
```

### 3.3 Pre-Industrial Domain Constraint & M4 Boundary

- **Zero hardcoded village entities:** All M3 rules select entities exclusively via closed `ArchetypeRole` and `FieldSemantic` contracts (`SCHEMA_SEMANTICS_VERSION = 2`) and navigable `relationships` (`member_of_household`, `parent_of`, `partner_of`, `kin_of`, `occupies_shelter`, `tends_field`, `uses_storage`, `enrolled_at`, `teaches_at`).
- **Pre-industrial equipment semantics:** `tool_or_vehicle` definitions declare `power_mode: Literal["manual", "animal_draft", "mechanical_water_wind"]` (validated enum; motorized/electrical power modes do not exist in the M3 vocabulary).
- **Strict M4 separation:** M3 inhabitants operate solely on objective world state and deterministic Tier-0 rule proposals. Per-inhabitant subjective belief graphs and SLM/LLM cognition remain strictly deferred to Milestone 4, which will emit the same `StateTransitionProposal` envelopes into `ProposalValidator`.

---

## 4. Consequences & Verification Gates

1. **Bit-Exact Determinism Gate:** Stepping two identical worlds (or one exported/imported clone) by `N` ticks with identical `prng_seed`—whether via `advance(N)` or `N × advance(1)`—must produce identical `compute_current_state_hash` digests.
2. **ADR-001 Undo Safety Preserved:** Because `ApplyStatefulTickCommand` populates exact `affected_targets` with `simulation_mode = "stateful_tick"`, `UndoCommand` automatically blocks unsafe linear undo on simulation-mutated targets while still permitting undo on unrelated author notes or untouched entities, and periodic auto-snapshots guarantee a nearby `RestoreSnapshot` checkpoint is always available.
3. **Bounded Snapshot Storage Gate:** Over multi-year runs, auto-snapshot count is strictly bounded by `K + elapsed_seasons` while all manual author snapshots remain untouched.
