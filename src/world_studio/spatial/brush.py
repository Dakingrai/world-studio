"""Multi-chunk circular metric brush stroke applicator producing stroke-level WSR1 chunk deltas."""

from __future__ import annotations

import math
from typing import Literal

import numpy as np

from world_studio.core.errors import ValidationError
from world_studio.spatial.coords import BBox, bbox_to_chunks
from world_studio.spatial.geometry import distance_point_to_segment
from world_studio.spatial.halo import ChunkTileFetcher
from world_studio.spatial.raster import RasterTile, encode_wsr1


def _densify_polyline(
    points: list[tuple[float, float]], step_m: float
) -> list[tuple[float, float]]:
    if not points:
        return []
    if len(points) == 1:
        return list(points)
    out: list[tuple[float, float]] = [points[0]]
    for i in range(len(points) - 1):
        x0, y0 = points[i]
        x1, y1 = points[i + 1]
        dist = math.hypot(x1 - x0, y1 - y0)
        steps = max(1, int(math.ceil(dist / max(step_m, 1e-3))))
        for s in range(1, steps + 1):
            t = s / steps
            out.append((x0 + t * (x1 - x0), y0 + t * (y1 - y0)))
    return out


def compute_brush_stroke_patch(
    *,
    existing_tile_fetcher: ChunkTileFetcher,
    active_chunks: set[tuple[int, int]],
    chunk_size_m: float,
    cell_size_m: float,
    points: list[tuple[float, float]],
    radius_m: float,
    mode: Literal["paint", "erase_unknown"],
    paint_value: float | None = None,
) -> list[tuple[int, int, bytes | None]]:
    """Apply a circular brush along points across active_chunks and return touched (cx, cy, wsr1_bytes).

    Returns wsr1_bytes=None for chunks erased completely back to 100% unknown.
    """
    if not points:
        raise ValidationError("Brush stroke requires at least one coordinate point")
    if radius_m <= 0.0 or not math.isfinite(radius_m):
        raise ValidationError("Brush radius_m must be finite and > 0")
    if mode == "paint":
        if paint_value is None or not math.isfinite(paint_value):
            raise ValidationError("mode='paint' requires a finite paint_value")
    elif mode != "erase_unknown":
        raise ValidationError(f"Unsupported brush mode: {mode}")

    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    stroke_bbox = BBox(min(xs), min(ys), max(xs), max(ys)).expanded(radius_m)
    candidate_chunks = [
        c for c in bbox_to_chunks(stroke_bbox, chunk_size_m=chunk_size_m) if c in active_chunks
    ]
    if not candidate_chunks:
        return []

    n = int(round(chunk_size_m / cell_size_m))
    local_offsets = (np.arange(n, dtype=np.float64) + 0.5) * cell_size_m
    r_sq = radius_m * radius_m
    sampled_pts = _densify_polyline(points, step_m=min(cell_size_m * 0.5, radius_m * 0.5))

    results: list[tuple[int, int, bytes | None]] = []
    for cx, cy in candidate_chunks:
        cell_xs = cx * chunk_size_m + local_offsets  # shape (N,)
        cell_ys = cy * chunk_size_m + local_offsets  # shape (N,)
        grid_x, grid_y = np.meshgrid(cell_xs, cell_ys)  # shape (N, N), row=y, col=x

        hit_mask = np.zeros((n, n), dtype=np.bool_)
        if len(points) == 1:
            px, py = points[0]
            hit_mask = ((grid_x - px) ** 2 + (grid_y - py) ** 2) <= r_sq
        else:
            for px, py in sampled_pts:
                # Fast row/col range guard
                if (
                    px + radius_m < cell_xs[0] - cell_size_m
                    or px - radius_m > cell_xs[-1] + cell_size_m
                    or py + radius_m < cell_ys[0] - cell_size_m
                    or py - radius_m > cell_ys[-1] + cell_size_m
                ):
                    continue
                hit_mask |= ((grid_x - px) ** 2 + (grid_y - py) ** 2) <= r_sq
            # Also check exact segment distance for thin brushes whereradius < cell_size
            if radius_m < cell_size_m:
                for i in range(len(points) - 1):
                    ax, ay = points[i]
                    bx, by = points[i + 1]
                    for r in range(n):
                        for c in range(n):
                            if not hit_mask[r, c] and (
                                distance_point_to_segment(
                                    float(grid_x[r, c]), float(grid_y[r, c]), ax, ay, bx, by
                                )
                                <= radius_m
                            ):
                                hit_mask[r, c] = True

        if not np.any(hit_mask):
            continue

        prev = existing_tile_fetcher(cx, cy)
        if prev is None:
            if mode == "erase_unknown":
                continue
            vals = np.zeros((n, n), dtype=np.float32)
            valid = np.zeros((n, n), dtype=np.bool_)
        else:
            vals = prev.values.copy()
            valid = prev.valid.copy()

        if mode == "paint":
            assert paint_value is not None
            vals[hit_mask] = np.float32(0.0 if paint_value == 0.0 else paint_value)
            valid[hit_mask] = True
        else:
            vals[hit_mask] = np.float32(0.0)
            valid[hit_mask] = False

        if not np.any(valid):
            if prev is not None:
                results.append((cx, cy, None))
        else:
            results.append((cx, cy, encode_wsr1(RasterTile(values=vals, valid=valid))))

    return results
