# World Studio — Vision & Design Philosophy

## 1. Vision

**World Studio** is a personal, local-first, extensible worldbuilding platform designed to be progressively developed and used over a 10–15 year horizon.

The long-term trajectory is a persistent, explorable virtual world where natural environments evolve, autonomous inhabitants live and interact, knowledge spreads through experience and communication, and societies gradually develop—starting from a small, peaceful, preindustrial village and expanding organically in geographic extent, ecological complexity, population, technology, culture, and history.

## 2. Scope Boundary

- **Build the platform, not the world.** This repository implements the world-agnostic authoring, spatial, simulation, and persistence platform through which worlds are created.
- **Empty runtime workspace.** World Studio always starts completely empty—independent of any specific world, lore, rendering engine, or language model. Demo worlds and pre-seeded villages are strictly forbidden in runtime workspaces.
- **Separation from world canon (e.g., Daydream / The Clearing).** Personal world lore, canon documents, species definitions, and open questions do not live in this platform codebase. They are authored inside user world workspaces as World Data (Archetypes, Definitions, Instances, Spatial Layers) and attached Markdown Notes.
- **Synthetic test fixtures exception.** Automated tests under `tests/` construct clearly synthetic, disposable fixture worlds (e.g., `test_world_alpha`, `synthetic_shrub`) strictly confined to `tests/fixtures/` and ephemeral temporary databases. No fixture data is ever imported by application runtime code.

## 3. Design Philosophy

Every architectural choice in World Studio is evaluated against ten governing principles:

1. **Progressive Worldbuilding** — Start with a small geographic footprint and expand both spatial extent and systemic complexity incrementally without coordinate shifts or rewrites.
2. **Explicit Epistemic Boundaries** — Unauthored or unexplored space and properties are represented explicitly as `unknown` / uncharted—never silently defaulting to `0` or empty assumptions.
3. **Causal Consistency** — World properties emerge from underlying astronomical, climatic, topographic, and ecological conditions wherever appropriate, surfacing inconsistencies as non-blocking warnings.
4. **Human Authorship** — The human author retains full authority to define, constrain, pin, and override any simulation output while keeping underlying simulated values inspectable.
5. **Configuration Over Hardcoding** — Creating worlds, registering archetypes, authoring definitions/instances, and tuning rule parameters require zero changes to application code.
6. **Inspectability** — For any derived property or spatial cell, the author can inspect why it exists, which rule version and inputs produced it, intermediate calculation terms, and what depends on it.
7. **Persistence & Longevity** — World data, registered schemas, spatial rasters, and complete event history must survive 10–15 years of framework, simulation engine, and AI model churn via SQLite plus deterministic Git-friendly canonical exports.
8. **Modularity** — Environmental, biological, technological, and social processes are introduced incrementally as versioned, isolated rule plugins.
9. **Plausibility Over Realism** — The goal is an internally consistent, believable world rather than an exhaustively slow scientific simulator.
10. **Progressive Fidelity & Multi-Scale Representation** — Different regions coexist at different levels of detail (e.g., coarse aggregate vegetation density rasters vs. fine individually placed plant instances) with explicit rules preventing double-counting and enabling scale transitions (see [ADR-003](docs/decisions/ADR-003-aggregate-vs-instance-vegetation.md)).

## 4. Milestone Progression & Future Boundaries

Milestones **1a, 1b, 1c, 2, and M2.1a** (closed roles/semantics replacing name guessing) are complete. Current active work targets **M2.1b** (tropical wet/dry rainfall seasonality) and **Milestone 3**:

- **M2.1 — Declared Roles/Semantics & Tropical Rainfall Seasonality (Prerequisite to M3):** Closed `ArchetypeRole` / `FieldSemantic` bindings (`M2.1a`, completed) plus wet/dry seasonal rainfall modulation and joint hydrothermal growing-season evaluation (`M2.1b`) so soil moisture and crop growth vary meaningfully across tropical wet and dry seasons.
- **M3 — Pre-Industrial Settlements, Households/Kinship, School & Active Clock:** Deterministic multi-rate active world clock ([ADR-004](docs/decisions/ADR-004-stateful-clock-proposals-and-snapshot-retention.md)), scheduled events, tiered auto-snapshot retention (`keep last K + one per season`), action-proposal validation via `CommandBus`, and pre-industrial settlement dynamics (households, kinship, adult/child aging, wood/stone shelters, storage, village school, carts, iron/mechanical tools, and seasonal fields—validated on a sandbox tropical river village stepped deterministically through a full year).
- **Post-M3 Boundaries (Strictly Deferred Past M3):**
  - **ADR-003 Aggregate vs. Instance Vegetation Coexistence (`M3.5+`):** Deferred past M3; in M3, cultivated fields and notable trees are `Instances` while wider vegetation stays as M2 suitability rasters (no `Promote`/`Demote` commands yet).
  - **M4 — Subjective Memory & Tiered Autonomous Cognition:** Strictly separated subjective memory graphs per inhabitant (isolated from objective world tables), driven by tiered cognition (`rules -> SLMs -> LLMs`) under the same *Agent Proposes, World Engine Validates & Executes via Command Layer* contract, with nondeterministic external outputs logged inside immutable event payloads for replay.
  - **M5 — 3D Client & Explorability:** External/pluggable 3D rendering clients consuming canonical planar coordinates, rasters, vectors, and instances without coupling to the persistence or simulation kernel.
