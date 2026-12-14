# World Studio — Guidance for Coding Agents

Before making architectural or UX decisions, read [VISION.md](VISION.md) and [ARCHITECTURE.md](ARCHITECTURE.md).

## Core Product Principles

1. **The World Comes First**: Prioritize features that make living in, exploring, and shaping the world more enjoyable over building speculative infrastructure. When in doubt between more foundation and more world, choose more world.
2. **The World Is the Interface**: The 3D world is the default surface. Authoring, configuration, and schemas live in the separate Studio workspace, with raw technical controls tucked behind progressive disclosure (`Description → World Contents → Technical Details` and `Administration`).
3. **Natural Language by Default, Structured Data Underneath**:
   - The backend must support natural-language world specification AND accurately describe the current authoritative world state in natural language (while letting the author choose when and how to update it).
   - Never replace structured SQLite world state with unstructured text, and never bypass `CommandBus` validation, history, or undo.
4. **Settlement-First Authoring + Shared World Catalog**:
   - Organize everyday authoring around individual villages and settlements (with editable descriptions of geography, environment, vegetation, animals, inhabitants, architecture, technology, and everyday life).
   - Keep reusable definitions (plant/animal species, materials, architectural designs, visual assets) in a shared world catalog.
   - Prefer ecological compositions (pastures, woodlands, riverbanks) built from combinations of species over manually placing every individual organism.
5. **The World and Its Many Perspectives**:
   - The world engine establishes objective physical reality; each inhabitant gradually develops their own persistent, subjective representation of the world (which may be incomplete, outdated, or wrong).
   - Never leak authoritative database state directly into an inhabitant's knowledge—knowledge emerges through experience, observation, communication, and reasoning.
   - Natural language is both an authoring interface and a primary medium for inhabitant memory, knowledge, culture, and history. Introduce these capabilities incrementally, starting with simple persistent text-based knowledge and memory records rather than a heavy cognitive framework.

## Architectural Invariants (Enforced by Tests)

- **Single Transactional Command Layer**: Every mutation flows through `world_studio.core.commands.CommandBus` (`tests/architecture/test_import_boundaries.py` enforces that `_writers` and `sqlite3` are never imported outside `persistence` / `core.commands`).
- **Explicit Epistemic Rigor**: Never coerce `unknown` to `0`. Preserve author pins, explicit unknowns, and provenance.
- **Read-Only 3D Client**: `studio-web/src/viewer3d/` reads authoritative state over HTTP and embeds zero simulation logic or writes.
- **No Hardcoded Demo Worlds**: The platform runtime starts empty; world canon lives in user SQLite workspaces and canonical exports.
