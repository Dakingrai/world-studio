# World Studio — Vision & Design Philosophy

## The First Rule: The World Comes First

The biggest risk to this project is not technical scalability or computational cost. It is spending so much time developing the infrastructure that I never get to enjoy the world itself.

* Time in the world comes first. Build what is found missing while living in, exploring, and shaping the world.
* Measure progress through experience. Each development milestone should produce something that can be seen, felt, explored, or experienced in the world. Prolonged infrastructure-only development is a warning sign.
* Enjoyment does not require progress. Spending time observing, exploring, or simply enjoying the world is itself a worthwhile outcome.
* When in doubt between more foundation and more world, choose more world.

The world is the lifelong project. The software is merely the tool that helps bring it to life.

## The World Is the Interface

The primary website should be the world itself, not a dashboard for managing it. Opening the application should feel like visiting a place rather than operating a simulation.

* The 3D world is the default experience. Technical controls, schemas, simulation rules, administrative tools and debugging belong in a separate Studio workspace.
* The distinction between experiencing the world and engineering it should be reflected in the interface itself.
* Where possible, creative interactions should happen directly within the world, while underlying configuration remains accessible through the Studio.
* Both interfaces operate on the same authoritative backend and persistent world.

## Natural Language & Authoritative World State

Natural language is the primary authoring interface, backed by structured, validated world data underneath (*natural language by default, structured data underneath, numerical control when necessary*).

* The backend should be able to accept natural-language specifications, accurately reflect and describe the current authoritative world state in natural language, and support incremental updates without regenerating or overwriting existing world identity and history.
* The Studio should evolve toward being organized primarily around individual villages and settlements (each with its own editable descriptions of geography, environment, vegetation, animals, inhabitants, architecture, technology, and everyday life), while reusable definitions (plant species, animal species, materials, architectural designs, and visual assets) live in a shared world catalog.
* Ecological compositions (pastures, woodlands, riverbank vegetation) should gradually be authored as combinations of existing species rather than manually placing every organism.

### The World and Its Many Perspectives

The world should be richly and accurately described in natural language, alongside its structured physical and simulation state.

Every inhabitant should possess an individual, persistent representation of the world shaped by their background, personality, experiences, observations, conversations and reasoning.

An inhabitant's understanding of the world may be incomplete, uncertain, outdated or incorrect. Different inhabitants may hold conflicting beliefs about the same objective reality.

Knowledge should not automatically be shared between inhabitants or acquired from the authoritative world database. It should emerge through experience, exploration, observation, communication and inference.

Inhabitants should be able to discover new information, preserve their experiences in text, revise existing beliefs, develop misconceptions and transmit knowledge to others.

The world engine establishes what is physically real. Each inhabitant develops their own understanding of that reality.

Natural language is therefore not only an authoring interface but also a primary medium through which knowledge, memory, culture and history accumulate within the world.

Introduce these capabilities incrementally, beginning with simple persistent text-based knowledge and memory records rather than a comprehensive cognitive or knowledge-management framework.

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

Milestones **1a, 1b, 1c, 2, M2.1 (M2.1a & M2.1b), and Milestone 3** are complete:

- **M2.1 — Declared Roles/Semantics & Tropical Rainfall Seasonality (Prerequisite to M3):** Closed `ArchetypeRole` / `FieldSemantic` bindings (`M2.1a`, completed) plus wet/dry seasonal rainfall modulation and joint hydrothermal growing-season evaluation (`M2.1b`) so soil moisture and crop growth vary meaningfully across tropical wet and dry seasons.
- **M3 — Active Clock, Validated Proposals & Fundamental Ecological/Settlement Mechanisms:** Deterministic active world clock ([ADR-004](docs/decisions/ADR-004-stateful-clock-proposals-and-snapshot-retention.md), [ADR-005](docs/decisions/ADR-005-constraint-taxonomy-and-mechanisms-not-institutions.md)), tiered auto-snapshot retention (`keep last K + one per season`), action-proposal validation via `CommandBus` under a four-kind constraint taxonomy (`Structural`, `Physical law`, `Capability`, `Cultural norm`), and fundamental natural vs. actor-driven mechanisms (`bio.plant_growth`, `bio.aging_and_spoilage`, `act.harvest`, `act.eat`)—validated on a sandbox tropical river village (~10 adults, 6 children, households/kinship, wood/stone houses, storage, fields, schoolhouse, carts & iron tools) stepped deterministically through a full year.
- **Post-M3 Roadmap (`M3.5+` / `M4` / `M5`):**
  - **ADR-003 Aggregate vs. Instance Vegetation Coexistence (`M3.5+`):** Deferred past M3; cultivated fields and notable trees are `Instances` while wider vegetation stays as M2 suitability rasters (no `Promote`/`Demote` commands yet).
  - **M4 — Pluggable 3D Client & Explorability (`M4a` Rough Viewer -> Review -> `M4b` Painterly Style; [ADR-006](docs/decisions/ADR-006-pluggable-readonly-3d-client.md)):** Read-only Three.js 3D viewer over the existing HTTP API (world state, rasters, geometries, instances, clock, and read-only historical snapshot inspection; may trigger existing clock-advance endpoints on the live world, never calls `RestoreSnapshot`, never writes world data, and embeds zero simulation logic). Visual mappings (models, colors, materials) remain strictly client-side (or read plain descriptive fields), never engine `FieldSemantic`s or roles. Delivered in two stages: **M4a** rough viewer (elevation terrain, river strip, simple shapes for buildings, growth-scaled fields/plants, storage indicators, day/season time controls, Three.js orbit camera — stop for review) followed by **M4b** painterly presentation (toon shading, Kuwahara post-pass, reflective water, painted clouds).
  - **M5 — Subjective Memory & Tiered Autonomous Cognition:** Strictly separated subjective memory graphs per inhabitant (isolated from objective world tables and author notes), driven by tiered cognition (`rules -> SLMs -> LLMs`) under the same *Agent Proposes, World Engine Validates & Executes via Command Layer* contract, with nondeterministic external outputs logged inside immutable event payloads for replay.
