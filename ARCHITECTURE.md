# World Studio — System Architecture

## 1. Architectural Overview

World Studio is a **modular, local-first monolith** built with a Python 3.11+ backend (FastAPI, SQLite in WAL mode, Pydantic v2, NumPy, PyYAML) and a React + TypeScript + Vite web studio with a custom planar HTML5 Canvas/WebGL 2D map viewport.

Three architectural invariants govern the entire system:

1. **Single Authoritative Working Store + Canonical Portability:** SQLite is the sole working truth (including immutable copies of registered YAML/JSON Archetypes). Deterministic directory exports verified by SHA-256 canonical content hashes provide Git-friendly longevity.
2. **Single Transactional Command Layer:** Every state mutation—author edits, archetype registration, definition versioning/migration, raster brush strokes, vector edits, snapshot restores, undo/redo, and simulation commits—flows through `world_studio.core.commands.CommandBus`, updating working tables and appending an immutable event record in **one atomic SQLite transaction**.
3. **Explicit Epistemic & Spatial Rigor:** Every property carries an explicit epistemic state (`unknown`, `authored`, `simulated`, `derived`, `constrained`, `pinned`), every raster chunk carries an explicit validity mask, and spatial rules evaluate seamlessly across chunk borders via `halo_meters`-padded neighbor buffers.

```mermaid
flowchart TB
    UI["studio-web (React + TS + Planar 2D Canvas)"]
    API["world_studio.api (FastAPI Routers & DTOs)"]
    CMD["world_studio.core.commands (CommandBus & Handlers)"]
    SIM["world_studio.simulation (RulePlugins, Halo DAG, explain)"]
    SE["world_studio.schemas_entities (Archetypes, SI Units, Validation)"]
    SP["world_studio.spatial (Planar Chunks, Masks, Halos, Vectors)"]
    QRY["world_studio.persistence.queries (Read-Only Repositories)"]
    WRT["world_studio.persistence._writers (Restricted SQLite Writes)"]
    EXP["world_studio.persistence.export (Canonical Export/Import & Hasher)"]
    DB[("SQLite WAL Database")]

    UI --> API
    API --> CMD
    API --> QRY
    API --> SIM
    API --> EXP
    CMD --> SE
    CMD --> SP
    CMD --> QRY
    CMD --> WRT
    SIM --> SE
    SIM --> SP
    SIM --> QRY
    SIM -. "commits via CommandBus" .-> CMD
    EXP --> QRY
    EXP -. "imports via CommandBus" .-> CMD
    QRY --> DB
    WRT --> DB
```

---

## 2. Proposed Repository Structure

```text
daydream/
├── VISION.md
├── ARCHITECTURE.md
├── ROADMAP.md
├── pyproject.toml                       # Python 3.11+, uv, pytest, ruff, mypy, import-linter
├── docs/
│   ├── decisions/
│   │   ├── ADR-001-non-destructive-undo.md
│   │   ├── ADR-002-planar-chunks-halos-unknown-masks.md
│   │   ├── ADR-003-aggregate-vs-instance-vegetation.md
│   │   └── ADR-004-stateful-clock-proposals-and-snapshot-retention.md
│   ├── schemas/
│   │   ├── data-model.md                # Authoritative SQLite DDL + Pydantic v2 models
│   │   └── canonical-export-hash.md     # Export directory layout & SHA-256 hash spec
│   └── rules/
│       └── rule-plugin-contract.md      # RulePlugin ABC, halo DAG, explain() contract
├── src/
│   └── world_studio/
│       ├── __init__.py
│       ├── core/
│       │   ├── __init__.py
│       │   ├── types.py                 # Stable IDs, EpistemicState, ProvenanceValue, SI units
│       │   ├── errors.py                # Typed domain & validation exceptions
│       │   ├── clock.py                 # WorldClock, astronomical calendar math, PRNG seeding
│       │   └── commands/                # SINGLE TRANSACTIONAL COMMAND LAYER
│       │       ├── __init__.py
│       │       ├── models.py            # Command & Event Pydantic envelopes + payloads
│       │       ├── bus.py               # CommandBus, WriteTransaction token, atomic commit
│       │       └── handlers/
│       │           ├── world.py         # CreateWorld, UpdateFundamentals, StepClock
│       │           ├── archetypes.py    # RegisterArchetype
│       │           ├── entities.py      # Definitions, Instances, Migrations, Pins, Relationships
│       │           ├── spatial.py       # ActivateChunks, RasterPatch, VectorMutations
│       │           ├── notes.py         # Markdown Notes & Attachments
│       │           ├── history.py       # Undo, Redo, CreateSnapshot, RestoreSnapshot, BranchWorld
│       │           └── simulation.py    # UpdateRuleConfig, CommitDerivedOutputs
│       ├── schemas_entities/
│       │   ├── __init__.py
│       │   ├── units.py                 # SI unit registry, display conversion, range checks
│       │   ├── archetype_loader.py      # YAML/JSON parsing, schema validation, canonicalization
│       │   ├── validator.py             # Property validation against registered Archetype specs
│       │   └── migration.py             # Same-archetype Definition v1 -> v2 migration logic
│       ├── spatial/
│       │   ├── __init__.py
│       │   ├── coords.py                # Planar metric coords, floor-div chunk indexing, BBox
│       │   ├── raster.py                # Float32 + packed validity bitmask codec (.wsr / zlib)
│       │   ├── halo.py                  # Cross-chunk halo assembly & bbox invalidation math
│       │   └── geometry.py              # Planar Point/LineString/Polygon bounds & distance ops
│       ├── persistence/
│       │   ├── __init__.py
│       │   ├── db.py                    # SQLite connection factory (WAL, FK, busy_timeout)
│       │   ├── schema.py                # DDL initialization & immutability triggers
│       │   ├── queries.py               # Read-only repositories (query_only=ON connections)
│       │   ├── _writers.py              # PRIVATE: SQLite mutations gated by WriteTransaction
│       │   ├── canonical_hash.py        # Deterministic JSON/WSR canonicalizer & SHA-256 Merkle hasher
│       │   └── export_import.py         # Git-friendly directory exporter & validated importer
│       ├── simulation/
│       │   ├── __init__.py
│       │   ├── plugin.py                # RulePlugin ABC, RuleMetadata, ParameterSpec, ExplainTrace
│       │   ├── registry.py              # Plugin discovery & registration
│       │   ├── dag.py                   # Halo-aware dependency DAG & dirty chunk propagation
│       │   ├── runner.py                # Chunked NumPy evaluation & CommandBus commit
│       │   └── rules/                   # M2 modular causal slice plugins
│       │       ├── soil_moisture.py
│       │       ├── growing_season.py
│       │       └── species_suitability.py
│       └── api/
│           ├── __init__.py
│           ├── app.py                   # FastAPI application & dependency wiring
│           ├── deps.py                  # Workspace session, CommandBus, ReadRepo injection
│           └── routers/                 # worlds, catalog, entities, spatial, rules, history, notes, export
├── studio-web/                          # React + TypeScript + Vite (M1b & M1c)
│   ├── package.json
│   └── src/
│       ├── map/                         # Custom planar HTML5 Canvas/WebGL 2D viewport
│       ├── forms/                       # Archetype-driven unit- & provenance-aware form renderer
│       └── workspaces/                  # World, Catalog, Entities, Rules, History, Notes
└── tests/
    ├── architecture/
    │   └── test_import_boundaries.py    # AST + import-linter guard enforcing Command Layer
    ├── fixtures/
    │   └── synthetic_worlds.py          # Synthetic disposable worlds (test_world_alpha, synthetic_shrub)
    ├── unit/
    ├── integration/
    └── portability/
        └── test_canonical_roundtrip.py  # Export -> fresh DB import -> SHA-256 equivalence tests
```

---

## 3. Strict Package Import Rules (Enforcing the Single Command Layer)

To make out-of-band database writes structurally impossible—not merely discouraged—the backend enforces a strict acyclic package dependency graph.

### Allowed Import Matrix

| Package | May Import From | Strictly Forbidden From Importing |
| --- | --- | --- |
| `core.types`, `core.errors`, `core.clock` | Standard library, `pydantic` | Any other `world_studio.*` package, `sqlite3` |
| `schemas_entities` | `core.types`, `core.errors`, `pydantic`, `yaml` | `persistence.*`, `core.commands.*`, `simulation.*`, `api.*`, `sqlite3` |
| `spatial` | `core.types`, `core.errors`, `numpy` | `persistence.*`, `core.commands.*`, `simulation.*`, `api.*`, `sqlite3` |
| `persistence.db`, `persistence.schema` | `core.errors`, `sqlite3` | `core.commands.*`, `simulation.*`, `api.*` |
| `persistence.queries` | `core.types`, `core.errors`, `core.clock`, `spatial`, `persistence.db` | `persistence._writers`, `core.commands.*`, `simulation.*`, `api.*` |
| `persistence._writers` | `core.types`, `core.errors`, `persistence.db` | `core.commands.handlers.*`, `simulation.*`, `api.*` |
| `persistence.canonical_hash` | `core.types`, `spatial.raster`, `persistence.queries` | `persistence._writers`, `api.*` |
| `persistence.export_import` | `core.types`, `core.commands`, `persistence.queries`, `persistence.canonical_hash` | `persistence._writers`, `api.*` |
| `core.commands` | `core.*`, `schemas_entities`, `spatial`, `persistence.db`, `persistence.queries`, `persistence._writers`, `persistence.canonical_hash` | `api.*`, `simulation.rules.*` |
| `simulation` | `core.types`, `core.errors`, `core.clock`, `core.commands.models`, `core.commands.bus`, `schemas_entities`, `spatial`, `persistence.queries` | `persistence._writers`, `api.*`, `sqlite3` |
| `api` | `core.types`, `core.errors`, `core.commands`, `schemas_entities`, `spatial`, `persistence.queries`, `persistence.export_import`, `simulation` | `persistence._writers`, `persistence.db` (write paths), `sqlite3` |

### Three-Layer Enforcement Mechanism

1. **Static Import Guard (CI / pytest):**
   - `tests/architecture/test_import_boundaries.py` parses every `.py` file in `src/world_studio/` with Python's `ast` module and asserts the import matrix above.
   - Additionally asserts that `sqlite3` is imported **only** inside `persistence/db.py`, `persistence/schema.py`, `persistence/queries.py`, and `persistence/_writers.py`, and that SQL write keywords (`INSERT`, `UPDATE`, `DELETE`, `REPLACE`) appear **only** inside `persistence/_writers.py` and `persistence/schema.py`.
   - Complemented by `import-linter` configuration in `pyproject.toml`.
2. **Runtime Transaction Token (`WriteTransaction`):**
   - Every function in `persistence._writers` requires a `tx: WriteTransaction` argument as its first parameter.
   - `WriteTransaction` is constructed exclusively inside `CommandBus._open_write_tx()`, which opens a SQLite `BEGIN IMMEDIATE` transaction, guarantees an event row is appended via `_writers.append_event(tx, ...)` before `COMMIT`, and rolls back completely if any validation, state mutation, or event write fails.
3. **Read-Only Query Connections:**
   - `persistence.queries` opens SQLite connections with `PRAGMA query_only = ON`, making accidental writes from API read paths or rule plugins fail immediately at the SQLite engine level.
4. **Database-Level Immutability Triggers:**
   - SQLite `BEFORE UPDATE` and `BEFORE DELETE` triggers on `events`, `registered_archetypes`, and `raster_blobs` reject any attempt to alter or erase immutable history, schemas, or content-addressed chunk blobs.

---

## 4. Core Domain Subsystems

### 4.1 Archetype Registration & Single Source of Truth
- Archetypes are authored externally as YAML/JSON files and registered into a world via `RegisterArchetypeCommand`.
- Upon registration, the spec is validated, canonicalized, hashed (`spec_sha256`), and copied into `registered_archetypes(world_id, archetype_id, archetype_version)`.
- Runtime evaluation, form generation, validation, and canonical exports read **exclusively** from SQLite—never from external YAML files on disk.
- Registering a modified YAML file creates `archetype_version + 1` without mutating or breaking existing definitions or instances bound to earlier versions.

### 4.2 Epistemic State & Provenance Model
Every entity property and spatial value distinguishes six epistemic states:
- `unknown` — Unauthored / uncharted. Never coerced to `0`.
- `authored` — Directly entered by the human author.
- `simulated` — Persistent world state evolved over time by a `STATEFUL_TICK` `RulePlugin` (included in authoritative state hashes).
- `derived` — Stateless derived value computed by a versioned `RulePlugin` from current upstream state (excluded from authoritative state hashes).
- `constrained` — Bounded or governed by an author-defined invariant/constraint.
- `pinned` — Author override on a derived or simulated property; **preserves both the pinned value and the underlying simulated value** for side-by-side inspection.

### 4.3 Time, Calendar & Reproducibility
- An explicit `WorldClock` tracks monotonic integer simulation `current_tick` independent of wall-clock time.
- Mapping `tick <-> world calendar date/season` is defined strictly by the world's registered astronomical fundamentals (`day_length_seconds`, `days_per_year`, `seasons`, `reference_latitude_deg`).
- Each world holds a deterministic `prng_seed` (`int64`); rule executions derive deterministic substreams via `SHA-256(world_seed || rule_id || rule_version || tick || chunk_coord)` so evaluation order never alters stochastic results.
- Every simulation command records active rule versions, parameter hashes, PRNG seed, and (in future M5) external nondeterministic inputs inside `events.rule_snapshot_json`.

### 4.4 World Studio Web Workspaces (M1c & M2)
- **World:** Planar 2D Canvas map (pan/zoom across negative & positive metric coordinates), chunk activation, layer stack/opacity, raster brushes (paint & erase-to-unknown), vector drawing, sky/climate fundamentals panel, and point inspection with Causal Explanations.
- **Catalog:** Read-only Archetype Schema Inspector + "Register Archetype from YAML" action; full versioned CRUD for reusable Definitions with SI unit conversion and provenance badges.
- **Entities:** Searchable/filterable Instances table & detail inspector, provenance badges, relationship navigation, jump-to-map, property pinning/unpinning, and same-archetype `v1 -> v2` definition upgrade controls.
- **Rules:** Registered `RulePlugin` list, SI-validated parameter editors, halo/dependency DAG viewer, dirty/recalculation status, and global consistency warnings.
- **History:** Unified command/event timeline (author vs. simulation filter), snapshot manager (create, restore, branch), and non-destructive undo/redo.
- **Notes & References:** Markdown notes and tags (`open-question`, `canon`, etc.) attachable to worlds, regions, definitions, instances, and rules.

---

## 5. Architecture Decision Records

- [ADR-001: Non-Destructive Undo, Redo & Snapshot Branching](docs/decisions/ADR-001-non-destructive-undo.md)
- [ADR-002: Planar Chunk Layout, Explicit Unknown Masks & Cross-Chunk Halo Reads](docs/decisions/ADR-002-planar-chunks-halos-unknown-masks.md)
- [ADR-003: Aggregate Raster vs. Individual Instance Vegetation Coexistence (Design Doc Only — Deferred Past M3)](docs/decisions/ADR-003-aggregate-vs-instance-vegetation.md)
- [ADR-004: Active World Clock, Multi-Rate Stateful Simulation, Action-Proposal Contract & Auto-Snapshot Retention](docs/decisions/ADR-004-stateful-clock-proposals-and-snapshot-retention.md)
- [ADR-005: Constraint Taxonomy, Mechanisms Over Institutions & Minimal Milestone 3 Architecture](docs/decisions/ADR-005-constraint-taxonomy-and-mechanisms-not-institutions.md)
- [ADR-006: Pluggable Read-Only 3D Client, Client-Side Visual Mapping & Two-Stage Delivery (M4a / M4b)](docs/decisions/ADR-006-pluggable-readonly-3d-client.md)
