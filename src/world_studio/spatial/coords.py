"""Planar metric coordinate math and Euclidean floor-division chunk/cell indexing (ADR-002)."""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class BBox:
    min_x: float
    min_y: float
    max_x: float
    max_y: float

    def expanded(self, radius_m: float) -> BBox:
        if radius_m < 0.0:
            raise ValueError("Expansion radius must be >= 0")
        return BBox(
            min_x=self.min_x - radius_m,
            min_y=self.min_y - radius_m,
            max_x=self.max_x + radius_m,
            max_y=self.max_y + radius_m,
        )

    def intersects(self, other: BBox) -> bool:
        return not (
            self.max_x < other.min_x
            or self.min_x > other.max_x
            or self.max_y < other.min_y
            or self.min_y > other.max_y
        )


def chunk_bounds(cx: int, cy: int, chunk_size_m: float = 256.0) -> BBox:
    min_x = float(cx) * chunk_size_m
    min_y = float(cy) * chunk_size_m
    return BBox(
        min_x=min_x,
        min_y=min_y,
        max_x=min_x + chunk_size_m,
        max_y=min_y + chunk_size_m,
    )


def world_to_chunk(x_m: float, y_m: float, chunk_size_m: float = 256.0) -> tuple[int, int]:
    """Map planar world meters (x_m, y_m) to signed chunk indices (cx, cy) via floor division."""
    return (math.floor(x_m / chunk_size_m), math.floor(y_m / chunk_size_m))


def world_to_chunk_cell(
    x_m: float,
    y_m: float,
    chunk_size_m: float = 256.0,
    cell_size_m: float = 16.0,
) -> tuple[int, int, int, int]:
    """Map planar world meters (x_m, y_m) to (cx, cy, col, row)."""
    cx = math.floor(x_m / chunk_size_m)
    cy = math.floor(y_m / chunk_size_m)
    n = int(round(chunk_size_m / cell_size_m))
    col = min(max(math.floor((x_m - cx * chunk_size_m) / cell_size_m), 0), n - 1)
    row = min(max(math.floor((y_m - cy * chunk_size_m) / cell_size_m), 0), n - 1)
    return (cx, cy, col, row)


def chunk_cell_center(
    cx: int,
    cy: int,
    col: int,
    row: int,
    chunk_size_m: float = 256.0,
    cell_size_m: float = 16.0,
) -> tuple[float, float]:
    """Return world-meter center (x_m, y_m) of cell (col, row) in chunk (cx, cy)."""
    x_center = cx * chunk_size_m + (col + 0.5) * cell_size_m
    y_center = cy * chunk_size_m + (row + 0.5) * cell_size_m
    return (x_center, y_center)


def bbox_to_chunks(bbox: BBox, chunk_size_m: float = 256.0) -> list[tuple[int, int]]:
    """Return sorted (cx, cy) chunks intersecting bbox."""
    cx_min = math.floor(bbox.min_x / chunk_size_m)
    cx_max = math.floor(bbox.max_x / chunk_size_m)
    cy_min = math.floor(bbox.min_y / chunk_size_m)
    cy_max = math.floor(bbox.max_y / chunk_size_m)
    return [(cx, cy) for cx in range(cx_min, cx_max + 1) for cy in range(cy_min, cy_max + 1)]
