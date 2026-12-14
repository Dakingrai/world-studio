"""Ecology natural-language interpreter and strict authoritative-state proposal validator."""

from __future__ import annotations

import contextlib
import json
import re
from typing import Any

import yaml
from pydantic import ValidationError as PydanticValidationError

from world_studio.assistant.context_builder import build_ecology_context
from world_studio.assistant.models import (
    CanonicalSummaryUpdate,
    ClarificationQuestion,
    EcologyProposal,
    InterpretEcologyRequest,
    PreviewVisualKind,
    ProposedChange,
    ValidationIssue,
)
from world_studio.assistant.provider import LLMProvider
from world_studio.assistant.terrain_synth import synthesize_terrain_patch_payload
from world_studio.core.errors import NotFoundError, ValidationError
from world_studio.core.types import GeometryType, PlanarGeometry
from world_studio.persistence.queries import ReadRepository
from world_studio.schemas_entities.archetype_loader import parse_archetype_yaml
from world_studio.schemas_entities.models import ArchetypeKind, RegisteredArchetype
from world_studio.schemas_entities.validator import (
    validate_geometry_against_spec,
    validate_property_map,
)

_REF_PREFIX = "$ref:"

_SYSTEM_PROMPT = """You are the Shape World assistant for World Studio.
Your job is to translate a worldbuilder's natural-language instructions into a concise, minimal,
validated change proposal across any affected category (Geography, Environment, Ecology,
Settlements, Inhabitants, Technology) using ONLY registered archetypes (or newly proposed
archetypes when genuinely needed), existing definitions, existing instances, and supported commands.

STRICT RULES:
1. Return ONLY a valid JSON object matching the exact response schema below.
2. Reuse existing registered archetypes, definitions, and instances whenever possible.
   ONLY if a requested Ecology concept (such as livestock, pastures, or pastoral fixtures like
   water troughs/haystacks) has NO suitable registered archetype in registered_archetypes, emit a
   "RegisterArchetype" change BEFORE creating definitions or instances that use it.
   For 3D visual compatibility when registering pastoral archetypes, use this EXACT YAML schema
   (do NOT include archetype_version; always nest geometry; every field MUST have name, label, and field_type):
   ```yaml
   archetype_id: livestock
   kind: entity_pair
   display_name: Livestock
   description: Domesticated grazing animal
   geometry:
     allowed_geometry_types: [Point]
     geometry_required: true
   definition_fields:
     - name: species
       label: Species
       field_type: enum
       enum_values: [cow, goat, horse]
       required: true
   instance_fields: []
   allowed_relationships: [grazes_in, kept_at]
   ```
   ```yaml
   archetype_id: pasture
   kind: instance_only
   display_name: Pasture
   description: Enclosed grazing area
   geometry:
     allowed_geometry_types: [Polygon]
     geometry_required: true
   instance_fields:
     - name: enclosure_style
       label: Enclosure Style
       field_type: enum
       enum_values: [wooden_fence, stone_wall, open]
       required: false
   allowed_relationships: [grazes_in, adjacent_to]
   ```
   ```yaml
   archetype_id: bridge
   kind: instance_only
   display_name: Bridge
   description: River crossing footbridge (wooden or stone)
   geometry:
     allowed_geometry_types: [LineString]
     geometry_required: true
   instance_fields:
     - name: material
       label: Material
       field_type: enum
       enum_values: [wood, stone]
       required: true
     - name: width_m
       label: Width
       field_type: float
       si_unit: m
       required: false
   allowed_relationships: [adjacent_to]
   ```
   NEVER use village_building for a bridge — always register/use the `bridge` archetype with a
   LineString spanning from one bank across the river to the opposite bank (material: "wood" or "stone").
3. Never create duplicates of entities that already exist; use UpdateInstance or UpdateDefinition
   to modify existing ones, or leave untouched entities alone.
4. Never delete existing entities just because they were omitted from the text.
5. Only use these command_type values:
   - "RegisterArchetype": payload has {yaml_content} (valid World Studio YAML archetype spec)
   - "CreateDefinition": payload has {archetype_id, name, properties}
   - "UpdateDefinition": payload has {definition_id, name?, properties}
   - "CreateInstance": payload has {archetype_id?, definition_id?, name, properties, geometry?}
   - "UpdateInstance": payload has {instance_id, name?, properties?, geometry?}
   - "UpsertSingletonInstance": payload has {archetype_id, name?, properties} (for climate/calendar/world fundamentals)
   - "CreateRelationship": payload has {rel_type, source_kind, source_id, target_kind, target_id, properties?}
   To link a newly created definition or instance inside the same proposal, assign a short string
   "ref" on the earlier change (e.g. "cattle_pasture") and reference it in later changes as "$ref:cattle_pasture".
6. Distinguish explicitly authored facts from AI-inferred details:
   - For properties inferred by you (not explicitly stated numerically by the author), pass:
     {"value": <val>, "epistemic_state": "authored", "constraint_note": "AI-inferred: <short reason>"}
   - For explicitly stated facts, pass the plain value.
   - Leave unmentioned optional fields omitted (explicit unknown).
   - Never set derived fields (fields with derived_by_rule).
7. Geometry must match the archetype's allowed_geometry_types and lie within active_bounds_m:
   - Point: {"geometry_type": "Point", "coordinates": [x, y]}
   - Polygon: {"geometry_type": "Polygon", "coordinates": [[[x1,y1],[x2,y2],[x3,y3],[x1,y1]]]} (closed ring!)
   - LineString: {"geometry_type": "LineString", "coordinates": [[x1,y1],[x2,y2]]}
8. Ask AT MOST 3 clarification questions, and ONLY when a creative decision materially changes the
   world and cannot reasonably be inferred. NEVER ask technical questions (no SI units, no schema IDs,
   no FieldSemantics, no soil moisture percentages). If no major ambiguity exists, return questions: [].
9. If the author requests something that cannot be represented with the currently registered
   archetypes or active simulation rules, explain it honestly in "limitations" instead of faking it.

RESPONSE JSON SCHEMA:
{
  "summary": "Short plain-language summary of proposed changes",
  "affected_sections": ["geography", "ecology", "settlements"],
  "changes": [
    {
      "ref": "optional_temp_ref_id_or_null",
      "summary": "Human-readable one-line description of this change",
      "command_type": "RegisterArchetype | ActivateChunks | PaintTerrainRegion | CreateDefinition | UpdateDefinition | CreateInstance | UpdateInstance | UpsertSingletonInstance | CreateRelationship",
      "payload": { ... }
    }
  ],
  "canonical_updates": [
    {
      "section": "geography | environment | ecology | inhabitants | settlements | technology",
      "summary_md": "Concise, accurate, objective 2-4 sentence description of what now exists in this section after applying these changes. Never invent unapproved facts or claim unsupported simulation mechanics."
    }
  ],
  "assumptions": ["Plain-language assumption 1", "..."],
  "questions": [
    {
      "id": "q1",
      "question": "Meaningful creative question?",
      "why_it_matters": "Brief plain-language reason",
      "suggested_default": "Reasonable default if the author delegates"
    }
  ],
  "limitations": ["Plain-language explanation of unsupported capabilities or missing archetypes"]
}
"""


_GEOGRAPHY_EXTRA_INSTRUCTIONS = """
GEOGRAPHY-SPECIFIC CAPABILITIES:
In addition to entity/relationship commands, in Geography you may also propose:
- "ActivateChunks": payload has {"chunks": [[cx, cy], ...]} to expand the map into new 256m x 256m chunks
  (negative coordinates like [-1, 0], [-1, -1], [0, -1] are valid!).
- "PaintTerrainRegion": payload paints smooth, natural elevation onto active chunks (including newly
  activated chunks from an earlier ActivateChunks step in the same proposal!):
  {
    "layer_id": "elevation",
    "chunks": [[cx, cy], ...],             // OR explicit min_x, max_x, min_y, max_y in meters
    "base_elevation_m": 15.0,              // elevation in meters at (reference_x_m, reference_y_m)
    "reference_x_m": 0.0,                  // anchor coordinate for slope (e.g. riverbank x=0)
    "reference_y_m": 128.0,
    "slope_x_m_per_100m": -12.0,           // negative rises westward (-x); positive rises eastward (+x)
    "slope_y_m_per_100m": 0.0,             // positive rises northward (+y)
    "hill_amplitude_m": 4.0,               // optional gentle rolling hills amplitude in meters
    "hill_wavelength_m": 140.0,            // optional hill wavelength in meters
    "only_unknown": true                   // true preserves existing sculpted terrain; set false only if author explicitly asks to reshape existing ground
  }
Look at world.unpainted_active_chunks and world.elevation_summary in world_context:
- If the author asks to fill in or sculpt unpainted active chunks (like [-1, 0]), use PaintTerrainRegion
  with base_elevation_m matching the adjacent riverside elevation so there is no cliff at the border!
- For rivers, reuse existing `river_reach` (LineString). For bridges, use `bridge` (LineString, material: "wood" or "stone").
"""


def _classify_preview_kind(change: ProposedChange) -> PreviewVisualKind:
    if change.command_type in ("ActivateChunks", "PaintTerrainRegion"):
        return "terrain"
    blob = " ".join(
        str(x)
        for x in (
            change.summary,
            change.payload.get("name", ""),
            change.payload.get("archetype_id", ""),
        )
        if x
    ).lower()
    if re.search(r"\b(pasture|paddock|meadow|grazing|enclosure|pen)\b", blob):
        return "pasture"
    if re.search(r"\b(cow|cattle|calf|goat|horse|livestock|herd|sheep)\b", blob):
        return "livestock"
    if re.search(r"\b(shelter|shed|barn|stable|hut|lean-to)\b", blob):
        return "shelter"
    if re.search(r"\b(tree|plant|willow|orchard|crop|shrub|flora|species)\b", blob):
        return "plant"
    if re.search(r"\b(river|water|well|trough|pond|stream)\b", blob):
        return "water"
    return "other"


def _extract_preview_geometry(
    change: ProposedChange, chunk_size_m: float
) -> PlanarGeometry | None:
    payload = change.payload
    if change.command_type == "ActivateChunks":
        raw_chunks = payload.get("chunks")
        if isinstance(raw_chunks, list) and raw_chunks:
            try:
                cxs = [int(c[0]) for c in raw_chunks]
                cys = [int(c[1]) for c in raw_chunks]
                x0, x1 = min(cxs) * chunk_size_m, (max(cxs) + 1) * chunk_size_m
                y0, y1 = min(cys) * chunk_size_m, (max(cys) + 1) * chunk_size_m
                return PlanarGeometry(
                    geometry_type=GeometryType.POLYGON,
                    coordinates=[[[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]],
                    min_x=x0,
                    min_y=y0,
                    max_x=x1,
                    max_y=y1,
                )
            except (TypeError, ValueError, IndexError):
                return None
    if change.command_type == "PaintTerrainRegion":
        raw_chunks = payload.get("chunks")
        try:
            if isinstance(raw_chunks, list) and raw_chunks:
                cxs = [int(c[0]) for c in raw_chunks]
                cys = [int(c[1]) for c in raw_chunks]
                x0, x1 = min(cxs) * chunk_size_m, (max(cxs) + 1) * chunk_size_m
                y0, y1 = min(cys) * chunk_size_m, (max(cys) + 1) * chunk_size_m
            else:
                x0, x1 = float(payload["min_x"]), float(payload["max_x"])
                y0, y1 = float(payload["min_y"]), float(payload["max_y"])
            if x0 < x1 and y0 < y1:
                return PlanarGeometry(
                    geometry_type=GeometryType.POLYGON,
                    coordinates=[[[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]],
                    min_x=x0,
                    min_y=y0,
                    max_x=x1,
                    max_y=y1,
                )
        except (KeyError, TypeError, ValueError, IndexError):
            return None
    raw = payload.get("geometry")
    if not isinstance(raw, dict):
        return None
    try:
        return PlanarGeometry.model_validate(raw)
    except PydanticValidationError:
        return None


def _normalize_archetype_yaml(raw_yaml: str) -> str:
    """Normalize common LLM YAML key aliases into strict ArchetypeSpec format before validation."""
    try:
        parsed = yaml.safe_load(raw_yaml)
    except yaml.YAMLError:
        return raw_yaml
    if not isinstance(parsed, dict):
        return raw_yaml

    doc = dict(parsed)
    doc.pop("archetype_version", None)

    if "geometry" not in doc and (
        "allowed_geometry_types" in doc or "geometry_required" in doc
    ):
        doc["geometry"] = {
            "allowed_geometry_types": doc.pop("allowed_geometry_types", []),
            "geometry_required": bool(doc.pop("geometry_required", False)),
        }
    else:
        doc.pop("allowed_geometry_types", None)
        doc.pop("geometry_required", None)

    for list_key in ("definition_fields", "instance_fields"):
        raw_fields = doc.get(list_key)
        if not isinstance(raw_fields, list):
            continue
        fixed_fields: list[Any] = []
        for item in raw_fields:
            if not isinstance(item, dict):
                fixed_fields.append(item)
                continue
            f = dict(item)
            if "field_type" not in f and "type" in f:
                f["field_type"] = f.pop("type")
            if "label" not in f and isinstance(f.get("name"), str) and f["name"].strip():
                f["label"] = f["name"].replace("_", " ").strip().title()
            fixed_fields.append(f)
        doc[list_key] = fixed_fields

    return yaml.safe_dump(doc, sort_keys=False)


def _latest_archetypes(repo: ReadRepository, world_id: str) -> dict[str, RegisteredArchetype]:
    latest: dict[str, RegisteredArchetype] = {}
    for arch in repo.list_archetypes(world_id):
        cur = latest.get(arch.archetype_id)
        if cur is None or arch.archetype_version > cur.archetype_version:
            latest[arch.archetype_id] = arch
    return latest


def validate_ecology_changes(
    repo: ReadRepository, world_id: str, changes: list[ProposedChange]
) -> list[ValidationIssue]:
    """Revalidate proposed changes against the latest authoritative world state."""
    issues: list[ValidationIssue] = []
    repo.get_world(world_id)
    latest_archs = _latest_archetypes(repo, world_id)

    # Track virtual IDs introduced by earlier steps in the batch ($ref:...)
    ref_kinds: dict[str, str] = {}
    ref_def_archetypes: dict[str, RegisteredArchetype] = {}
    extra_active_chunks: set[tuple[int, int]] = set()

    for idx, ch in enumerate(changes):
        p = ch.payload
        if ch.command_type == "ActivateChunks":
            raw_chunks = p.get("chunks")
            if not isinstance(raw_chunks, list) or not raw_chunks:
                issues.append(
                    ValidationIssue(
                        step_index=idx, message="ActivateChunks requires a non-empty chunks list"
                    )
                )
                continue
            for item in raw_chunks:
                if (
                    not isinstance(item, (list, tuple))
                    or len(item) != 2
                    or isinstance(item[0], bool)
                    or isinstance(item[1], bool)
                ):
                    issues.append(
                        ValidationIssue(
                            step_index=idx,
                            message=f"Invalid chunk coordinate {item!r} in ActivateChunks",
                        )
                    )
                    break
                extra_active_chunks.add((int(item[0]), int(item[1])))

        elif ch.command_type == "PaintTerrainRegion":
            try:
                synthesize_terrain_patch_payload(
                    repo, world_id, p, extra_active_chunks=extra_active_chunks
                )
            except (NotFoundError, ValidationError, KeyError, TypeError, ValueError) as exc:
                issues.append(ValidationIssue(step_index=idx, message=str(exc)))

        elif ch.command_type == "RegisterArchetype":
            yaml_content = _normalize_archetype_yaml(str(p.get("yaml_content") or "").strip())
            if not yaml_content:
                issues.append(
                    ValidationIssue(step_index=idx, message="RegisterArchetype requires yaml_content")
                )
                continue
            try:
                spec, _spec_dict, spec_sha = parse_archetype_yaml(yaml_content)
            except ValidationError as exc:
                issues.append(
                    ValidationIssue(step_index=idx, message=f"Invalid archetype YAML: {exc}")
                )
                continue
            existing_ver = (
                latest_archs[spec.archetype_id].archetype_version
                if spec.archetype_id in latest_archs
                else 0
            )
            latest_archs[spec.archetype_id] = RegisteredArchetype(
                world_id=world_id,
                archetype_id=spec.archetype_id,
                archetype_version=existing_ver + 1,
                spec=spec,
                spec_sha256=spec_sha,
                registered_event_seq=0,
                registered_at="2026-01-01T00:00:00.000000Z",
            )

        elif ch.command_type == "CreateDefinition":
            arch_id = str(p.get("archetype_id") or "")
            arch = latest_archs.get(arch_id)
            if arch is None:
                issues.append(
                    ValidationIssue(
                        step_index=idx,
                        message=f"Unknown archetype '{arch_id}' for '{ch.summary}'",
                    )
                )
                continue
            if arch.spec.kind not in (
                ArchetypeKind.ENTITY_PAIR,
                ArchetypeKind.STANDALONE_DEFINITION,
            ):
                issues.append(
                    ValidationIssue(
                        step_index=idx,
                        message=f"Archetype '{arch_id}' ({arch.spec.kind.value}) does not support definitions",
                    )
                )
                continue
            name = str(p.get("name") or "").strip()
            if not name:
                issues.append(ValidationIssue(step_index=idx, message="Definition name is required"))
            try:
                validate_property_map(
                    arch.spec.definition_fields,
                    dict(p.get("properties") or {}),
                    enforce_required=True,
                )
            except ValidationError as exc:
                issues.append(ValidationIssue(step_index=idx, message=str(exc)))
            if ch.ref:
                ref_kinds[ch.ref] = "definition"
                ref_def_archetypes[ch.ref] = arch

        elif ch.command_type == "UpdateDefinition":
            def_id = str(p.get("definition_id") or "")
            try:
                existing = repo.get_definition(world_id, def_id)
                arch = repo.get_archetype(world_id, existing.archetype_id, existing.archetype_version)
                validate_property_map(
                    arch.spec.definition_fields,
                    dict(p.get("properties") or {}),
                    existing=existing.properties,
                    enforce_required=True,
                )
            except (NotFoundError, ValidationError) as exc:
                issues.append(ValidationIssue(step_index=idx, message=str(exc)))

        elif ch.command_type == "CreateInstance":
            name = str(p.get("name") or "").strip()
            if not name:
                issues.append(ValidationIssue(step_index=idx, message="Instance name is required"))

            def_id_raw = p.get("definition_id")
            arch_id_raw = p.get("archetype_id")
            inst_arch: RegisteredArchetype | None = None

            if isinstance(def_id_raw, str) and def_id_raw:
                if def_id_raw.startswith(_REF_PREFIX):
                    ref_key = def_id_raw[len(_REF_PREFIX) :]
                    if ref_kinds.get(ref_key) != "definition":
                        issues.append(
                            ValidationIssue(
                                step_index=idx,
                                message=f"Unresolved definition reference '{def_id_raw}'",
                            )
                        )
                        continue
                    inst_arch = ref_def_archetypes[ref_key]
                else:
                    try:
                        defn = repo.get_definition(world_id, def_id_raw)
                        inst_arch = repo.get_archetype(
                            world_id, defn.archetype_id, defn.archetype_version
                        )
                    except NotFoundError as exc:
                        issues.append(ValidationIssue(step_index=idx, message=str(exc)))
                        continue
            elif isinstance(arch_id_raw, str) and arch_id_raw:
                inst_arch = latest_archs.get(arch_id_raw)
                if inst_arch is None:
                    issues.append(
                        ValidationIssue(
                            step_index=idx,
                            message=f"Unknown archetype '{arch_id_raw}' for '{ch.summary}'",
                        )
                    )
                    continue
                if inst_arch.spec.kind != ArchetypeKind.INSTANCE_ONLY:
                    issues.append(
                        ValidationIssue(
                            step_index=idx,
                            message=f"Archetype '{arch_id_raw}' requires a definition_id",
                        )
                    )
                    continue
            else:
                issues.append(
                    ValidationIssue(
                        step_index=idx,
                        message=f"CreateInstance '{ch.summary}' requires definition_id or archetype_id",
                    )
                )
                continue

            try:
                validate_property_map(
                    inst_arch.spec.instance_fields,
                    dict(p.get("properties") or {}),
                    enforce_required=True,
                )
            except ValidationError as exc:
                issues.append(ValidationIssue(step_index=idx, message=str(exc)))

            geom_raw = p.get("geometry")
            geom_obj: PlanarGeometry | None = None
            if geom_raw is not None:
                try:
                    geom_obj = PlanarGeometry.model_validate(geom_raw)
                except PydanticValidationError as exc:
                    issues.append(
                        ValidationIssue(step_index=idx, message=f"Invalid geometry: {exc}")
                    )
                    continue
            try:
                validate_geometry_against_spec(
                    inst_arch.spec.geometry, geom_obj, archetype_id=inst_arch.archetype_id
                )
            except ValidationError as exc:
                issues.append(ValidationIssue(step_index=idx, message=str(exc)))

            if ch.ref:
                ref_kinds[ch.ref] = "instance"

        elif ch.command_type == "UpdateInstance":
            inst_id = str(p.get("instance_id") or "")
            try:
                inst = repo.get_instance(world_id, inst_id)
                arch = repo.get_archetype(world_id, inst.archetype_id, inst.archetype_version)
                if p.get("properties") is not None:
                    validate_property_map(
                        arch.spec.instance_fields,
                        dict(p["properties"]),
                        existing=inst.properties,
                        enforce_required=True,
                    )
                if p.get("geometry") is not None:
                    geom_obj = PlanarGeometry.model_validate(p["geometry"])
                    validate_geometry_against_spec(
                        arch.spec.geometry, geom_obj, archetype_id=arch.archetype_id
                    )
            except (NotFoundError, ValidationError, PydanticValidationError) as exc:
                issues.append(ValidationIssue(step_index=idx, message=str(exc)))

        elif ch.command_type == "UpsertSingletonInstance":
            arch_id = str(p.get("archetype_id") or "")
            s_arch = latest_archs.get(arch_id)
            if s_arch is None:
                issues.append(
                    ValidationIssue(
                        step_index=idx,
                        message=f"Unknown singleton archetype '{arch_id}' for '{ch.summary}'",
                    )
                )
                continue
            if s_arch.spec.kind != ArchetypeKind.SINGLETON:
                issues.append(
                    ValidationIssue(
                        step_index=idx,
                        message=f"Archetype '{arch_id}' is not a singleton archetype",
                    )
                )
                continue
            try:
                existing_sings = repo.list_instances(world_id, only_singletons=True)
                existing_sing = next((s for s in existing_sings if s.archetype_id == arch_id), None)
                validate_property_map(
                    s_arch.spec.instance_fields,
                    dict(p.get("properties") or {}),
                    existing=existing_sing.properties if existing_sing else None,
                    enforce_required=False,
                )
            except ValidationError as exc:
                issues.append(ValidationIssue(step_index=idx, message=str(exc)))

        elif ch.command_type == "CreateRelationship":
            rel_type = str(p.get("rel_type") or "").strip()
            if not rel_type:
                issues.append(ValidationIssue(step_index=idx, message="Relationship rel_type is required"))
            for end_label, kind_key, id_key in (
                ("source", "source_kind", "source_id"),
                ("target", "target_kind", "target_id"),
            ):
                ekind = str(p.get(kind_key) or "")
                eid = str(p.get(id_key) or "")
                if eid.startswith(_REF_PREFIX):
                    ref_key = eid[len(_REF_PREFIX) :]
                    if ref_kinds.get(ref_key) != ekind:
                        issues.append(
                            ValidationIssue(
                                step_index=idx,
                                message=f"Relationship {end_label} '{eid}' does not match an earlier {ekind} ref",
                            )
                        )
                elif ekind == "instance":
                    try:
                        repo.get_instance(world_id, eid)
                    except NotFoundError as exc:
                        issues.append(ValidationIssue(step_index=idx, message=str(exc)))
                elif ekind == "definition":
                    try:
                        repo.get_definition(world_id, eid)
                    except NotFoundError as exc:
                        issues.append(ValidationIssue(step_index=idx, message=str(exc)))
                elif ekind == "world":
                    if eid != world_id:
                        issues.append(
                            ValidationIssue(
                                step_index=idx,
                                message=f"Relationship {end_label} world '{eid}' does not match '{world_id}'",
                            )
                        )
                elif ekind != "rule":
                    issues.append(
                        ValidationIssue(
                            step_index=idx,
                            message=f"Unsupported relationship {end_label}_kind '{ekind}'",
                        )
                    )

    return issues


class EcologyInterpreter:
    """Interprets natural-language Ecology descriptions into validated CommandBus proposals."""

    def __init__(self, provider: LLMProvider) -> None:
        self._provider = provider

    @property
    def provider(self) -> LLMProvider:
        return self._provider

    def interpret(
        self, repo: ReadRepository, world_id: str, req: InterpretEcologyRequest
    ) -> EcologyProposal:
        world = repo.get_world(world_id)
        undo_state = repo.get_undo_state(world_id)
        context = build_ecology_context(repo, world_id, domain=req.domain)

        user_payload: dict[str, Any] = {
            "domain": req.domain,
            "author_description": req.description.strip(),
            "world_context": context,
        }
        if req.spatial_context is not None:
            user_payload["selected_spatial_context"] = req.spatial_context.model_dump(mode="json")
        if req.clarification_answers:
            user_payload["author_clarifications"] = [
                a.model_dump(mode="json") for a in req.clarification_answers
            ]
        if req.refinement_instruction:
            user_payload["refinement_instruction"] = req.refinement_instruction.strip()
        if req.previous_proposal_summary:
            user_payload["previous_proposal_summary"] = req.previous_proposal_summary.strip()

        sys_prompt = f"{_SYSTEM_PROMPT}\n{_GEOGRAPHY_EXTRA_INSTRUCTIONS}"

        raw = self._provider.complete_json(
            system_prompt=sys_prompt,
            user_prompt=json.dumps(user_payload, ensure_ascii=False),
            model=req.model,
        )

        changes: list[ProposedChange] = []
        parse_issues: list[ValidationIssue] = []

        raw_changes = raw.get("changes") or []
        if not isinstance(raw_changes, list):
            raw_changes = []

        for idx, item in enumerate(raw_changes):
            if not isinstance(item, dict):
                parse_issues.append(
                    ValidationIssue(step_index=idx, message="Skipped malformed change entry from LLM")
                )
                continue
            try:
                raw_payload = dict(item.get("payload") or {})
                if item["command_type"] == "RegisterArchetype" and isinstance(
                    raw_payload.get("yaml_content"), str
                ):
                    raw_payload["yaml_content"] = _normalize_archetype_yaml(
                        raw_payload["yaml_content"]
                    )
                base_change = ProposedChange(
                    ref=item.get("ref") or None,
                    summary=str(item.get("summary") or item.get("command_type") or "Proposed change"),
                    command_type=item["command_type"],
                    payload=raw_payload,
                )
            except (KeyError, PydanticValidationError, TypeError) as exc:
                parse_issues.append(
                    ValidationIssue(step_index=idx, message=f"Skipped invalid change entry: {exc}")
                )
                continue

            geom = _extract_preview_geometry(base_change, world.chunk_size_m)
            preview_label = (
                str(base_change.payload.get("name"))
                if base_change.payload.get("name")
                else base_change.summary
            )
            changes.append(
                base_change.model_copy(
                    update={
                        "spatial_preview": geom,
                        "preview_label": preview_label if geom is not None else None,
                        "preview_kind": _classify_preview_kind(base_change),
                    }
                )
            )

        questions: list[ClarificationQuestion] = []
        raw_questions = raw.get("questions") or []
        if isinstance(raw_questions, list):
            for idx, q in enumerate(raw_questions[:3]):
                if isinstance(q, dict) and q.get("question"):
                    questions.append(
                        ClarificationQuestion(
                            id=str(q.get("id") or f"q{idx + 1}"),
                            question=str(q["question"]).strip(),
                            why_it_matters=str(q.get("why_it_matters") or "").strip(),
                            suggested_default=str(q.get("suggested_default") or "").strip(),
                        )
                    )

        assumptions = [
            str(a).strip() for a in (raw.get("assumptions") or []) if isinstance(a, str) and a.strip()
        ]
        limitations = [
            str(lim).strip()
            for lim in (raw.get("limitations") or [])
            if isinstance(lim, str) and lim.strip()
        ]

        affected_sections = [
            str(s).strip().lower()
            for s in (raw.get("affected_sections") or [])
            if isinstance(s, str) and s.strip()
        ]
        canonical_updates: list[CanonicalSummaryUpdate] = []
        raw_canon = raw.get("canonical_updates") or []
        if isinstance(raw_canon, list):
            for item in raw_canon:
                if isinstance(item, dict) and item.get("section") and item.get("summary_md"):
                    with contextlib.suppress(PydanticValidationError):
                        canonical_updates.append(
                            CanonicalSummaryUpdate(
                                section=item["section"],
                                summary_md=str(item["summary_md"]).strip(),
                            )
                        )

        validation_issues = parse_issues + validate_ecology_changes(repo, world_id, changes)

        return EcologyProposal(
            world_id=world_id,
            base_event_seq=undo_state.last_event_seq,
            summary=str(raw.get("summary") or "Proposed world updates").strip(),
            affected_sections=affected_sections,
            changes=changes,
            canonical_updates=canonical_updates,
            assumptions=assumptions,
            questions=questions,
            limitations=limitations,
            validation_issues=validation_issues,
        )
