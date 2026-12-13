"""Cross-chunk halo assembly, bounding-box invalidation, and mask-aware power-of-two resampling (ADR-002)."""

from __future__ import annotations

import math
from collections.abc import Callable

import numpy as np

from world_studio.core.errors import ValidationError
from world_studio.spatial.coords import BBox, bbox_to_chunks
from world_studio.spatial.raster import RasterTile

ChunkTileFetcher = Callable[[int, int], RasterTile | None]


def assemble_halo_padded_tile(
    tile_fetcher: ChunkTileFetcher,
    *,
    cx: int,
    cy: int,
    cells_per_side: int,
    cell_size_m: float,
    halo_meters: float,
) -> tuple[RasterTile, int]:
    """Assemble an (N + 2*h, N + 2*h) padded RasterTile around target chunk (cx, cy).

    Missing or unactivated neighbor chunks remain valid=False (explicitly unknown, never valid 0.0).
    Returns (padded_tile, halo_cells).
    """
    if halo_meters < 0.0:
        raise ValidationError(f"halo_meters must be >= 0, got {halo_meters}")
    n = cells_per_side
    h = int(math.ceil(halo_meters / cell_size_m)) if halo_meters > 0.0 else 0
    padded_n = n + 2 * h
    padded_vals = np.zeros((padded_n, padded_n), dtype=np.float32)
    padded_valid = np.zeros((padded_n, padded_n), dtype=np.bool_)

    # Global cell range for target chunk + halo in layer-wide cell coordinates:
    # Target chunk interior covers global cols [cx*n, (cx+1)*n) and global rows [cy*n, (cy+1)*n).
    g_col_min = cx * n - h
    g_col_max = (cx + 1) * n + h
    g_row_min = cy * n - h
    g_row_max = (cy + 1) * n + h

    ncx_min = math.floor(g_col_min / n)
    ncx_max = math.floor((g_col_max - 1) / n)
    ncy_min = math.floor(g_row_min / n)
    ncy_max = math.floor((g_row_max - 1) / n)

    for ncy in range(ncy_min, ncy_max + 1):
        for ncx in range(ncx_min, ncx_max + 1):
            neighbor = tile_fetcher(ncx, ncy)
            if neighbor is None:
                continue
            if neighbor.cells_per_side != n:
                neighbor = resample_tile_power_of_two(neighbor, n)

            # Intersection in global cell coordinates
            ic0 = max(g_col_min, ncx * n)
            ic1 = min(g_col_max, (ncx + 1) * n)
            ir0 = max(g_row_min, ncy * n)
            ir1 = min(g_row_max, (ncy + 1) * n)
            if ic0 >= ic1 or ir0 >= ir1:
                continue

            src_c0 = ic0 - ncx * n
            src_c1 = ic1 - ncx * n
            src_r0 = ir0 - ncy * n
            src_r1 = ir1 - ncy * n

            dst_c0 = ic0 - g_col_min
            dst_c1 = ic1 - g_col_min
            dst_r0 = ir0 - g_row_min
            dst_r1 = ir1 - g_row_min

            padded_vals[dst_r0:dst_r1, dst_c0:dst_c1] = neighbor.values[
                src_r0:src_r1, src_c0:src_c1
            ]
            padded_valid[dst_r0:dst_r1, dst_c0:dst_c1] = neighbor.valid[
                src_r0:src_r1, src_c0:src_c1
            ]

    return RasterTile(values=padded_vals, valid=padded_valid), h


def compute_invalidated_chunks(
    *,
    modified_bbox: BBox,
    halo_meters: float,
    chunk_size_m: float,
    active_chunks: set[tuple[int, int]],
) -> list[tuple[int, int]]:
    """Expand modified_bbox by halo_meters and return sorted intersecting active chunks."""
    expanded = modified_bbox.expanded(halo_meters)
    candidates = bbox_to_chunks(expanded, chunk_size_m=chunk_size_m)
    return sorted(c for c in candidates if c in active_chunks)


def resample_tile_power_of_two(tile: RasterTile, target_cells_per_side: int) -> RasterTile:
    """Resample a square power-of-two RasterTile while preserving explicit unknown masks."""
    src_n = tile.cells_per_side
    dst_n = target_cells_per_side
    if dst_n <= 0 or (dst_n & (dst_n - 1)) != 0:
        raise ValidationError(f"target_cells_per_side must be a power of two, got {dst_n}")
    if src_n == dst_n:
        return tile

    if dst_n < src_n:
        # Downsample by block factor k = src_n // dst_n: mean of valid sub-cells
        k = src_n // dst_n
        vals_4d = tile.values.reshape((dst_n, k, dst_n, k)).astype(np.float64)
        valid_4d = tile.valid.reshape((dst_n, k, dst_n, k))
        masked_vals = np.where(valid_4d, vals_4d, 0.0)
        counts = valid_4d.sum(axis=(1, 3))
        sums = masked_vals.sum(axis=(1, 3))
        out_valid = counts > 0
        out_vals = np.zeros((dst_n, dst_n), dtype=np.float32)
        out_vals[out_valid] = (sums[out_valid] / counts[out_valid]).astype(np.float32)
        return RasterTile(values=out_vals, valid=out_valid)

    # Upsample by integer repeat factor k = dst_n // src_n (nearest cell, exact mask preservation)
    k = dst_n // src_n
    out_vals = np.repeat(np.repeat(tile.values, k, axis=0), k, axis=1).astype(np.float32)
    out_valid = np.repeat(np.repeat(tile.valid, k, axis=0), k, axis=1).astype(np.bool_)
    return RasterTile(values=out_vals, valid=out_valid)
