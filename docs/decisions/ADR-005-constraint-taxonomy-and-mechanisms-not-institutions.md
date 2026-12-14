# ADR-005: Constraint Taxonomy, Mechanisms Over Institutions & Minimal Milestone 3 Architecture

- **Status:** Accepted (Amends ADR-004)
- **Date:** 2026-12-13
- **Deciders:** World Studio Architecture
- **Related:** `VISION.md`, `ROADMAP.md`, `docs/decisions/ADR-004-stateful-clock-proposals-and-snapshot-retention.md`, `docs/schemas/data-model.md`, `docs/rules/rule-plugin-contract.md`

---

## 1. Context

During Milestone 3 preparation (`M3.1` and `ADR-004`), World Studio accumulated ~30 pre-declared settlement semantics, 8 specialized roles (`education_building`, `household`, `shelter`, `cultivated_field`, `tool_or_vehicle`, `construction_material`, etc.), hardcoded relationship role contracts (`SETTLEMENT_RELATIONSHIP_ROLE_CONTRACTS`), a binary `("child", "adult")` `LIFE_STAGE` validator check, blocking `ValidationError` enforcement on `permitted_power_sources` during author CRUD, and an `8,640`-tick/year hourly default clock requiring quiet-tick coalescing.

Left unchecked, encoding institutions (classroom schooling, nuclear households, binary adulthood thresholds, daily auto-repaired building wear) directly into engine vocabulary restricts the kinds of worlds, life cycles, cultures, and histories an author can build—turning a world-agnostic platform into a rigid village simulator.

---

## 2. Decisions

### 2.1 Four-Kind Constraint Taxonomy

Every invariant or rule in World Studio falls into one of four constraint kinds with distinct authoring vs. simulation semantics:

| Kind | Example | Defined by | Author edits | Simulation (`ProposalValidator` / Rules) |
| --- | --- | --- | --- | --- |
| **Structural** | Valid target/source references; valid `FieldType`, canonical SI units, closed polygons | Engine | **Blocked** (`ValidationError` / `NotFoundError`) | **Blocked** |
| **Physical law** | Cannot withdraw more food than a store holds; quantities `>= 0`; mass conserved across transfers; container capacity ceilings | Engine mechanisms + world parameters | **Warning** (unless structural integrity/bounds are violated) | **Enforced** through rejection or explicit clamping |
| **Capability** | Iron tools and animal draft exist; electricity does not yet exist (`permitted_power_sources`) | World data (changes over history) | **Warning** (`CAPABILITY_POWER_SOURCE_MISMATCH` in `consistency_warnings`; author may place relics, anomalies, or prototypes freely) | **Enforced** (`ProposalValidator` rejects simulation proposals using disallowed `power_source` unless pinned) |
| **Cultural norm** | Children attend lessons; coming-of-age customs; kinship conventions | World data, optional | **Free** | **Soft**: shapes scheduled/agent behaviour; violations or shortages are recorded as warnings/events (`FOOD_SHORTAGE`), never validation errors |

### 2.2 Fundamental Mechanisms Over Predefined Institutions

1. **Separate natural processes (no actor) from actor-driven activities:**
   - *Natural processes* operate without an actor: `env.soil_moisture`, `env.growing_season`, `bio.plant_growth`, and `bio.aging_and_spoilage`.
   - *Actor-driven activities* require inhabitants interacting with resources or places: `act.harvest` (resource transfer from ripe plant stand to storage + seasonal replanting) and `act.eat` (daily food withdrawal from storage).
2. **Distinguish descriptive knowledge, persistent state, and executable mechanics:**
   - Concepts that do not require state-mutating simulation logic in M3—such as a village schoolhouse, lessons, wood/stone houses, construction materials, carts, tools, households, and kinship graphs—exist as **persistent entities/relationships** and **descriptive knowledge** (ordinary archetype fields without `FieldSemantic` bindings + Markdown `notes`), not dedicated engine roles or fake progress bars (`EDUCATION_PROGRESS`).
   - Author `notes` and unsemanticized lore descriptions remain strictly separated from future Milestone 5 subjective inhabitant knowledge (while Milestone 4's read-only 3D viewer maps visual appearance strictly client-side or from plain descriptive fields without adding engine `FieldSemantic`s or roles).
3. **Unify plant biology (`ArchetypeRole.HABITAT_SPECIES`):**
   - A cultivated crop is a plant. `CROP_MOISTURE_RANGE`, `CROP_TEMPERATURE_RANGE`, and `ArchetypeRole.CULTIVATED_FIELD` are removed; cultivated plants reuse `HABITAT_SPECIES` and `HABITAT_*` tolerances so every crop automatically participates in M2 `eco.species_suitability` rasters and growing-period `eco.plant_instance_check` warnings alongside optional growth/yield semantics (`crop_maturation_days`, `crop_base_yield`, `crop_growth_progress`, `crop_health`, `harvestable_yield_mass`).
4. **Generalize storage & metabolic food need; remove society-specific enums:**
   - `ArchetypeRole.STORAGE` (`requires_geometry = False`) replaces separate `STORAGE_STRUCTURE` and `HOUSEHOLD` storage roles.
   - `FieldSemantic.DAILY_FOOD_NEED` (`kg/day`, allowed on `definition_fields` or `instance_fields`) replaces `ADULT_DAILY_RATION`, `CHILD_DAILY_RATION`, `ADULTHOOD_AGE`, `SCHOOL_AGE_RANGE`, and `LIFE_STAGE`.
   - Relationships consumed by active mechanisms (`cultivates`, `uses_storage`, `member_of`, `uses_tool`) are bound via declared `RelationshipSemantic` entries on the source archetype's `relationships` spec—never guessed by raw relationship string names—resolving either directly from an `inhabitant` or 1-hop via a `MEMBER_OF` group (allowing households in a village without requiring households in other societies). All other social/kinship relationships (`parent_of`, `partner_of`, `kin_of`, `teaches_at`, `attends`, `lives_in`, etc.) carry `semantics: None`, checked only for **Structural** endpoint existence and optional declared outgoing relationship lists.

### 2.3 `EpistemicState.SIMULATED` Provenance

- `EpistemicState.SIMULATED = "simulated"` represents authoritative persistent state evolved by `STATEFUL_TICK` rules (carrying `producing_rule_id` and `producing_rule_version`).
- Unlike `EpistemicState.DERIVED` (stateless derived cache values normalized out of `compute_current_state_hash`), `SIMULATED` values **are included** in `compute_current_state_hash` and preserved as `simulated_value` beneath `EpistemicState.PINNED` overrides—keeping human-authored initial values (`AUTHORED`) distinct from simulation-evolved history (`SIMULATED`).

### 2.4 Daily Default Temporal Resolution & Growing-Period Plant Warnings (Amending ADR-004)

- **Default tick length:** `seconds_per_tick` defaults to `86400.0` SI seconds (`1` standard day/tick; `360` ticks per `360`-day year), remaining configurable per world via `CreateWorldCommand` and `ConfigureClockCommand`.
- **Rate scaling & no quiet-tick coalescing:** Daily stateful rules scale rates by `dt_days = seconds_per_tick / day_length` so custom planetary day lengths (e.g., `72,000 s` 20-hour days) and sub-daily tick configurations remain exact without quiet-tick coalescing machinery. `ScheduledEvent` queue commands/proposals/UI are deferred until a concrete mechanism consumes them.
- **Seasonally stable plant suitability warnings:** `env.soil_moisture` quantizes seasonal phase to integer `day_of_year`, while `eco.plant_instance_check` evaluates suitability across `K` orbital sample days over the plant's growing period—warning (`UNSUITABLE_HABITAT`) only when conditions fall outside tolerance for most of that period rather than flipping every wet/dry season.

---

## 3. Consequences

- **Drastically smaller M3 vocabulary:** Only 4 `ArchetypeRole` values (`surface_water`, `habitat_species`, `inhabitant`, `storage`), 4 `RelationshipSemantic` values (`member_of`, `cultivates`, `uses_storage`, `uses_tool`), and zero unconsumed `FieldSemantic`s (removing speculative M3.1 fields as well as unconsumed `water_channel_width`).
- **Richer worldbuilding freedom:** Authors can create non-human life cycles, non-household social structures, unusual technological relics, and custom kinship systems without fighting hardcoded engine rules, while the M3 1-year sandbox tropical river village runs deterministically in `< 1 second` as **a few fundamental mechanisms configured as a village**.
