"""Builds a compact, read-only Ecology world context for LLM interpretation."""

from __future__ import annotations

from typing import Any

import numpy as np

from world_studio.core.types import EpistemicState, PlanarGeometry, ProvenanceValue
from world_studio.persistence.queries import ReadRepository
from world_studio.schemas_entities.models import FieldSpec, RegisteredArchetype
from world_studio.spatial.raster import decode_wsr1, decompress_wsr1


def _summarize_fields(fields: list[FieldSpec]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for f in fields:
        if f.derived_by_rule is not None:
            continue
        item: dict[str, Any] = {
            "name": f.name,
            "type": f.field_type.value,
            "required": f.required,
        }
        if f.si_unit:
            item["si_unit"] = f.si_unit
        if f.enum_values:
            item["enum_values"] = f.enum_values
        if f.min_value is not None:
            item["min"] = f.min_value
        if f.max_value is not None:
            item["max"] = f.max_value
        if f.description:
            item["description"] = f.description[:120]
        out.append(item)
    return out


def _plain_properties(props: dict[str, ProvenanceValue]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, pv in props.items():
        if pv.epistemic_state != EpistemicState.UNKNOWN and pv.value is not None:
            out[k] = pv.value
    return out


def _summarize_geometry(geom: PlanarGeometry | None) -> dict[str, Any] | None:
    if geom is None:
        return None
    cx = round((geom.min_x + geom.max_x) / 2.0, 1)
    cy = round((geom.min_y + geom.max_y) / 2.0, 1)
    summary: dict[str, Any] = {
        "type": geom.geometry_type.value,
        "center": [cx, cy],
        "bbox": [
            round(geom.min_x, 1),
            round(geom.min_y, 1),
            round(geom.max_x, 1),
            round(geom.max_y, 1),
        ],
    }
    if geom.geometry_type.value == "Point" and isinstance(geom.coordinates, list):
        summary["coordinates"] = [
            round(float(geom.coordinates[0]), 1),
            round(float(geom.coordinates[1]), 1),
        ]
    elif geom.geometry_type.value == "LineString" and isinstance(geom.coordinates, list):
        summary["coordinates"] = [
            [round(float(pt[0]), 1), round(float(pt[1]), 1)]
            for pt in geom.coordinates[:32]
            if isinstance(pt, (list, tuple)) and len(pt) == 2
        ]
    return summary


def _summarize_elevation(repo: ReadRepository, world_id: str, chunk_size_m: float) -> dict[str, Any] | None:
    layers = repo.list_raster_layers(world_id)
    elev = next((ly for ly in layers if ly.layer_id == "elevation"), None)
    if elev is None:
        return None

    refs = [
        r
        for r in repo.list_raster_chunk_refs(world_id)
        if r["layer_id"] == "elevation" and r["plane"] == "authored"
    ]
    if not refs:
        return None

    low_samples: list[tuple[float, float, float]] = []
    high_samples: list[tuple[float, float, float]] = []
    min_z = float("inf")
    max_z = float("-inf")

    for ref in refs[:16]:
        cx, cy = int(ref["cx"]), int(ref["cy"])
        blob = repo.get_raster_blob(str(ref["blob_sha256"]))
        if blob is None:
            continue
        tile = decode_wsr1(decompress_wsr1(blob["data"]))
        valid_idx = np.argwhere(tile.valid)
        if len(valid_idx) == 0:
            continue
        vals = tile.values[tile.valid]
        min_z = min(min_z, float(np.min(vals)))
        max_z = max(max_z, float(np.max(vals)))

        cell_m = chunk_size_m / tile.cells_per_side
        q20 = float(np.percentile(vals, 20))
        q80 = float(np.percentile(vals, 80))

        low_mask = tile.valid & (tile.values <= q20)
        high_mask = tile.valid & (tile.values >= q80)
        if np.any(low_mask):
            rows, cols = np.nonzero(low_mask)
            lx = cx * chunk_size_m + (float(np.mean(cols)) + 0.5) * cell_m
            ly = cy * chunk_size_m + (float(np.mean(rows)) + 0.5) * cell_m
            low_samples.append((float(np.mean(tile.values[low_mask])), round(lx, 1), round(ly, 1)))
        if np.any(high_mask):
            rows, cols = np.nonzero(high_mask)
            hx = cx * chunk_size_m + (float(np.mean(cols)) + 0.5) * cell_m
            hy = cy * chunk_size_m + (float(np.mean(rows)) + 0.5) * cell_m
            high_samples.append((float(np.mean(tile.values[high_mask])), round(hx, 1), round(hy, 1)))

    if not np.isfinite(min_z):
        return None

    low_samples.sort(key=lambda t: t[0])
    high_samples.sort(key=lambda t: t[0], reverse=True)
    return {
        "min_m": round(min_z, 1),
        "max_m": round(max_z, 1),
        "lower_ground_sample": [low_samples[0][1], low_samples[0][2]] if low_samples else None,
        "higher_ground_sample": [high_samples[0][1], high_samples[0][2]] if high_samples else None,
    }


def build_ecology_context(
    repo: ReadRepository, world_id: str, *, domain: str = "ecology"
) -> dict[str, Any]:
    """Assemble a concise, domain-scoped JSON context of authoritative world state."""
    world = repo.get_world(world_id)
    active_chunks = repo.list_active_chunks(world_id)

    elev_chunk_coords = {
        (int(r["cx"]), int(r["cy"]))
        for r in repo.list_raster_chunk_refs(world_id)
        if r["layer_id"] == "elevation" and r["plane"] == "authored"
    }
    unpainted_chunks = sorted(set(active_chunks) - elev_chunk_coords)

    bounds: dict[str, float] | None = None
    if active_chunks:
        cxs = [c[0] for c in active_chunks]
        cys = [c[1] for c in active_chunks]
        bounds = {
            "min_x": min(cxs) * world.chunk_size_m,
            "max_x": (max(cxs) + 1) * world.chunk_size_m,
            "min_y": min(cys) * world.chunk_size_m,
            "max_y": (max(cys) + 1) * world.chunk_size_m,
        }

    # Latest version per archetype_id
    latest_archs: dict[str, RegisteredArchetype] = {}
    for arch in repo.list_archetypes(world_id):
        cur = latest_archs.get(arch.archetype_id)
        if cur is None or arch.archetype_version > cur.archetype_version:
            latest_archs[arch.archetype_id] = arch

    archetypes_summary = [
        {
            "archetype_id": a.archetype_id,
            "archetype_version": a.archetype_version,
            "kind": a.spec.kind.value,
            "display_name": a.spec.display_name,
            "roles": [r.value for r in a.spec.roles],
            "allowed_geometry_types": [g.value for g in a.spec.geometry.allowed_geometry_types],
            "geometry_required": a.spec.geometry.geometry_required,
            "allowed_relationships": list(a.spec.allowed_relationships),
            "definition_fields": _summarize_fields(a.spec.definition_fields),
            "instance_fields": _summarize_fields(a.spec.instance_fields),
        }
        for a in sorted(latest_archs.values(), key=lambda x: x.archetype_id)
    ]

    singletons = repo.list_instances(world_id, only_singletons=True, include_deleted=False)
    singletons_summary = [
        {
            "instance_id": s.instance_id,
            "archetype_id": s.archetype_id,
            "name": s.name,
            "properties": _plain_properties(s.properties),
        }
        for s in singletons
    ]

    definitions = repo.list_definitions(world_id, include_archived=False, include_retracted=False)
    defs_summary = [
        {
            "definition_id": d.definition_id,
            "definition_version": d.definition_version,
            "archetype_id": d.archetype_id,
            "name": d.name,
            "properties": _plain_properties(d.properties),
        }
        for d in definitions
    ]

    instances = repo.list_instances(world_id, only_singletons=False, include_deleted=False)
    insts_summary = [
        {
            "instance_id": i.instance_id,
            "archetype_id": i.archetype_id,
            "definition_id": i.definition_id,
            "name": i.name,
            "geometry": _summarize_geometry(i.geometry),
            "properties": _plain_properties(i.properties),
        }
        for i in instances
        if not i.is_singleton
    ]

    relationships = repo.list_relationships(world_id, include_deleted=False)
    rels_summary = [
        {
            "rel_type": r.rel_type,
            "source_kind": r.source_kind,
            "source_id": r.source_id,
            "target_kind": r.target_kind,
            "target_id": r.target_id,
        }
        for r in relationships
    ]

    all_notes = repo.list_notes(world_id, include_deleted=False)
    if domain == "world":
        domain_notes = [
            {"note_id": n.note_id, "title": n.title, "tags": n.tags, "body_md": n.body_md[:800]}
            for n in all_notes
            if "kind:canonical-summary" in n.tags
            or "kind:author-note" in n.tags
            or "world-description" in n.tags
        ][:12]
    else:
        domain_tag = f"domain:{domain}"
        domain_notes = [
            {"note_id": n.note_id, "title": n.title, "tags": n.tags, "body_md": n.body_md[:800]}
            for n in all_notes
            if domain_tag in n.tags or domain in n.tags
        ]

    return {
        "world": {
            "world_id": world.world_id,
            "name": world.name,
            "description": world.description,
            "chunk_size_m": world.chunk_size_m,
            "active_chunks": [list(c) for c in sorted(active_chunks)],
            "elevation_painted_chunks": [list(c) for c in sorted(elev_chunk_coords)],
            "unpainted_active_chunks": [list(c) for c in unpainted_chunks],
            "active_bounds_m": bounds,
            "elevation_summary": _summarize_elevation(repo, world_id, world.chunk_size_m),
        },
        "capabilities": {
            "supported_3d_pastoral_visuals": [
                "livestock (cows, goats, horses — placed inside linked pasture or at Point geometry)",
                "pasture polygons (wooden fence, stone wall, or open meadow with wooden gate)",
                "bridges (arched wood or stone river bridges — LineString crossing from one bank to the other, material: 'wood' or 'stone')",
                "shelters/buildings (animal_shed, barn, stable, house, school, granary)",
                "fixtures (well, water_trough, haystack) and trees/plants/fields/rivers",
            ],
            "active_simulation_rules": [
                "soil_moisture",
                "growing_season",
                "species_suitability",
                "plant_instance_check",
                "plant_growth",
                "harvest_and_sustenance",
                "aging_and_spoilage",
            ],
            "not_yet_simulated": [
                "dynamic livestock grazing, herding movement rules, or animal reproduction",
                "fencing maintenance or shelter durability mechanics",
            ],
        },
        "registered_archetypes": archetypes_summary,
        "singleton_fundamentals": singletons_summary,
        "existing_definitions": defs_summary,
        "existing_instances": insts_summary,
        "existing_relationships": rels_summary,
        "domain_notes": domain_notes,
    }
