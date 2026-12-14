"""Synthesizes deterministic WSR1 RasterPatch payloads from natural-language terrain regions."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from world_studio.core.errors import ValidationError
from world_studio.persistence.queries import ReadRepository
from world_studio.spatial.coords import chunk_bounds
from world_studio.spatial.raster import RasterTile, encode_wsr1


def synthesize_terrain_patch_payload(
    repo: ReadRepository,
    world_id: str,
    payload: dict[str, Any],
    *,
    extra_active_chunks: set[tuple[int, int]] | None = None,
) -> dict[str, Any]:
    """Build a validated RasterPatch payload from a PaintTerrainRegion specification."""
    world = repo.get_world(world_id)
    layer_id = str(payload.get("layer_id") or "elevation")
    layer = repo.get_raster_layer(world_id, layer_id)
    if layer.kind != "authored":
        raise ValidationError(f"Layer '{layer_id}' is not an authored raster layer")

    active_set = set(repo.list_active_chunks(world_id))
    if extra_active_chunks:
        active_set |= extra_active_chunks

    chunk_size = world.chunk_size_m
    cells_per_side = int(round(chunk_size / layer.cell_size_m))

    # Resolve bounding box in meters (either explicit min/max or from target chunks)
    raw_chunks = payload.get("chunks")
    if isinstance(raw_chunks, list) and raw_chunks:
        target_chunks = [(int(c[0]), int(c[1])) for c in raw_chunks]
        min_x = min(c[0] for c in target_chunks) * chunk_size
        max_x = (max(c[0] for c in target_chunks) + 1) * chunk_size
        min_y = min(c[1] for c in target_chunks) * chunk_size
        max_y = (max(c[1] for c in target_chunks) + 1) * chunk_size
    else:
        min_x = float(payload["min_x"])
        max_x = float(payload["max_x"])
        min_y = float(payload["min_y"])
        max_y = float(payload["max_y"])
        if min_x >= max_x or min_y >= max_y:
            raise ValidationError("PaintTerrainRegion requires min_x < max_x and min_y < max_y")
        cx0 = math.floor(min_x / chunk_size)
        cx1 = math.floor((max_x - 1e-6) / chunk_size)
        cy0 = math.floor(min_y / chunk_size)
        cy1 = math.floor((max_y - 1e-6) / chunk_size)
        target_chunks = [
            (cx, cy)
            for cx in range(cx0, cx1 + 1)
            for cy in range(cy0, cy1 + 1)
            if (cx, cy) in active_set
        ]

    if not target_chunks:
        raise ValidationError("PaintTerrainRegion does not overlap any active chunks")

    for cx, cy in target_chunks:
        if (cx, cy) not in active_set:
            raise ValidationError(
                f"Chunk ({cx}, {cy}) must be activated before painting terrain on it"
            )

    base_elev = float(payload.get("base_elevation_m", 15.0))
    ref_x = float(payload.get("reference_x_m", (min_x + max_x) * 0.5))
    ref_y = float(payload.get("reference_y_m", (min_y + max_y) * 0.5))
    slope_x = float(payload.get("slope_x_m_per_100m", 0.0)) / 100.0
    slope_y = float(payload.get("slope_y_m_per_100m", 0.0)) / 100.0
    hill_amp = float(payload.get("hill_amplitude_m", 0.0))
    hill_wl = max(20.0, float(payload.get("hill_wavelength_m", 120.0)))
    only_unknown = bool(payload.get("only_unknown", True))

    chunk_inputs: list[dict[str, Any]] = []
    two_pi = 2.0 * math.pi

    for cx, cy in sorted(set(target_chunks)):
        existing = repo.get_raster_chunk_tile(world_id, layer_id, "authored", cx, cy)
        if existing is not None:
            values = existing.values.copy()
            valid = existing.valid.copy()
        else:
            values = np.full((cells_per_side, cells_per_side), np.nan, dtype=np.float32)
            valid = np.zeros((cells_per_side, cells_per_side), dtype=np.bool_)

        bbox = chunk_bounds(cx, cy, chunk_size)
        cell_m = layer.cell_size_m
        xs = bbox.min_x + (np.arange(cells_per_side, dtype=np.float64) + 0.5) * cell_m
        ys = bbox.min_y + (np.arange(cells_per_side, dtype=np.float64) + 0.5) * cell_m
        grid_x, grid_y = np.meshgrid(xs, ys)

        in_region = (
            (grid_x >= min_x) & (grid_x <= max_x) & (grid_y >= min_y) & (grid_y <= max_y)
        )
        write_mask = in_region & (~valid) if only_unknown else in_region

        if not np.any(write_mask):
            continue

        elev = base_elev + slope_x * (grid_x - ref_x) + slope_y * (grid_y - ref_y)
        if abs(hill_amp) > 1e-6:
            elev = elev + hill_amp * (
                0.6 * np.sin(two_pi * grid_x / hill_wl) * np.cos(two_pi * grid_y / hill_wl)
                + 0.4 * np.sin(two_pi * (grid_x + grid_y) / (hill_wl * 1.45))
            )

        if layer.value_min is not None:
            elev = np.maximum(elev, layer.value_min)
        if layer.value_max is not None:
            elev = np.minimum(elev, layer.value_max)

        values[write_mask] = elev[write_mask].astype(np.float32)
        valid[write_mask] = True
        values[~valid] = np.nan

        tile = RasterTile(values=values, valid=valid)
        chunk_inputs.append({"cx": cx, "cy": cy, "wsr1_bytes": encode_wsr1(tile)})

    if not chunk_inputs:
        raise ValidationError(
            "PaintTerrainRegion had no unpainted cells to update (set only_unknown: false to overwrite existing terrain)"
        )

    return {
        "layer_id": layer_id,
        "plane": "authored",
        "brush_meta": {
            "source": "geography_assistant",
            "base_elevation_m": base_elev,
            "slope_x_m_per_100m": slope_x * 100.0,
            "slope_y_m_per_100m": slope_y * 100.0,
            "hill_amplitude_m": hill_amp,
            "only_unknown": only_unknown,
        },
        "chunks": chunk_inputs,
    }
