"""Planar metric geometry bounding-box, hit-testing, and exact Euclidean distance operations."""

from __future__ import annotations

import math

import numpy as np

from world_studio.core.types import GeometryType, PlanarGeometry
from world_studio.spatial.coords import BBox


def geometry_bbox(geom: PlanarGeometry) -> BBox:
    return BBox(min_x=geom.min_x, min_y=geom.min_y, max_x=geom.max_x, max_y=geom.max_y)


def _ring_area_m2(ring: list[list[float]]) -> float:
    n = len(ring)
    if n < 3:
        return 0.0
    acc = 0.0
    for i in range(n - 1):
        x1, y1 = float(ring[i][0]), float(ring[i][1])
        x2, y2 = float(ring[i + 1][0]), float(ring[i + 1][1])
        acc += x1 * y2 - x2 * y1
    # Close unclosed rings defensively
    if float(ring[0][0]) != float(ring[-1][0]) or float(ring[0][1]) != float(ring[-1][1]):
        acc += float(ring[-1][0]) * float(ring[0][1]) - float(ring[0][0]) * float(ring[-1][1])
    return 0.5 * abs(acc)


def polygon_area_m2(geom: PlanarGeometry) -> float:
    """Compute exact planar area in m^2 for a Polygon (exterior ring minus interior hole rings)."""
    if geom.geometry_type != GeometryType.POLYGON:
        return 0.0
    rings: list[list[list[float]]] = geom.coordinates
    if not rings:
        return 0.0
    exterior = _ring_area_m2(rings[0])
    holes = sum(_ring_area_m2(h) for h in rings[1:])
    return max(0.0, exterior - holes)


def distance_point_to_segment(
    px: float,
    py: float,
    ax: float,
    ay: float,
    bx: float,
    by: float,
) -> float:
    dx = bx - ax
    dy = by - ay
    seg_len_sq = dx * dx + dy * dy
    if seg_len_sq == 0.0:
        return math.hypot(px - ax, py - ay)
    t = ((px - ax) * dx + (py - ay) * dy) / seg_len_sq
    t_clamped = 0.0 if t < 0.0 else (1.0 if t > 1.0 else t)
    proj_x = ax + t_clamped * dx
    proj_y = ay + t_clamped * dy
    return math.hypot(px - proj_x, py - proj_y)


def _point_in_ring(px: float, py: float, ring: list[list[float]]) -> bool:
    inside = False
    n = len(ring)
    for i in range(n - 1):
        x1, y1 = float(ring[i][0]), float(ring[i][1])
        x2, y2 = float(ring[i + 1][0]), float(ring[i + 1][1])
        if ((y1 > py) != (y2 > py)) and (px < (x2 - x1) * (py - y1) / (y2 - y1) + x1):
            inside = not inside
    return inside


def point_in_polygon(px: float, py: float, geom: PlanarGeometry) -> bool:
    """Ray-casting containment test supporting exterior ring and optional interior hole rings."""
    if geom.geometry_type != GeometryType.POLYGON:
        return False
    if px < geom.min_x or px > geom.max_x or py < geom.min_y or py > geom.max_y:
        return False
    rings: list[list[list[float]]] = geom.coordinates
    if not _point_in_ring(px, py, rings[0]):
        return False
    return all(not _point_in_ring(px, py, hole) for hole in rings[1:])


def distance_point_to_geometry(px: float, py: float, geom: PlanarGeometry) -> float:
    """Return exact planar Euclidean distance in meters from (px, py) to geom (0.0 if inside polygon)."""
    if geom.geometry_type == GeometryType.POINT:
        cx, cy = float(geom.coordinates[0]), float(geom.coordinates[1])
        return math.hypot(px - cx, py - cy)

    if geom.geometry_type == GeometryType.LINESTRING:
        pts: list[list[float]] = geom.coordinates
        best = math.inf
        for i in range(len(pts) - 1):
            d = distance_point_to_segment(
                px,
                py,
                float(pts[i][0]),
                float(pts[i][1]),
                float(pts[i + 1][0]),
                float(pts[i + 1][1]),
            )
            if d < best:
                best = d
        return best

    if geom.geometry_type == GeometryType.POLYGON:
        if point_in_polygon(px, py, geom):
            return 0.0
        rings: list[list[list[float]]] = geom.coordinates
        best = math.inf
        for ring in rings:
            for i in range(len(ring) - 1):
                d = distance_point_to_segment(
                    px,
                    py,
                    float(ring[i][0]),
                    float(ring[i][1]),
                    float(ring[i + 1][0]),
                    float(ring[i + 1][1]),
                )
                if d < best:
                    best = d
        return best

    raise ValueError(f"Unsupported geometry_type: {geom.geometry_type}")


def _distance_grid_to_segment(
    xs: np.ndarray,
    ys: np.ndarray,
    ax: float,
    ay: float,
    bx: float,
    by: float,
) -> np.ndarray:
    dx = bx - ax
    dy = by - ay
    seg_len_sq = dx * dx + dy * dy
    if seg_len_sq == 0.0:
        return np.hypot(xs - ax, ys - ay)
    t = np.clip(((xs - ax) * dx + (ys - ay) * dy) / seg_len_sq, 0.0, 1.0)
    proj_x = ax + t * dx
    proj_y = ay + t * dy
    return np.hypot(xs - proj_x, ys - proj_y)


def _grid_in_ring(xs: np.ndarray, ys: np.ndarray, ring: list[list[float]]) -> np.ndarray:
    inside = np.zeros(xs.shape, dtype=np.bool_)
    n = len(ring)
    for i in range(n - 1):
        x1, y1 = float(ring[i][0]), float(ring[i][1])
        x2, y2 = float(ring[i + 1][0]), float(ring[i + 1][1])
        dy = y2 - y1
        if dy == 0.0:
            continue
        cond_y = (y1 > ys) != (y2 > ys)
        x_intersect = (x2 - x1) * (ys - y1) / dy + x1
        inside ^= cond_y & (xs < x_intersect)
    return inside


def distance_grid_to_geometry(
    xs: np.ndarray, ys: np.ndarray, geom: PlanarGeometry
) -> np.ndarray:
    """Vectorized Euclidean distance in meters from coordinate arrays (xs, ys) to geom."""
    if geom.geometry_type == GeometryType.POINT:
        cx, cy = float(geom.coordinates[0]), float(geom.coordinates[1])
        return np.hypot(xs - cx, ys - cy)

    if geom.geometry_type == GeometryType.LINESTRING:
        pts: list[list[float]] = geom.coordinates
        best = np.full(xs.shape, np.inf, dtype=np.float64)
        for i in range(len(pts) - 1):
            d = _distance_grid_to_segment(
                xs,
                ys,
                float(pts[i][0]),
                float(pts[i][1]),
                float(pts[i + 1][0]),
                float(pts[i + 1][1]),
            )
            best = np.minimum(best, d)
        return best

    if geom.geometry_type == GeometryType.POLYGON:
        rings: list[list[list[float]]] = geom.coordinates
        in_poly = _grid_in_ring(xs, ys, rings[0])
        for hole in rings[1:]:
            in_poly &= ~_grid_in_ring(xs, ys, hole)

        best = np.full(xs.shape, np.inf, dtype=np.float64)
        for ring in rings:
            for i in range(len(ring) - 1):
                d = _distance_grid_to_segment(
                    xs,
                    ys,
                    float(ring[i][0]),
                    float(ring[i][1]),
                    float(ring[i + 1][0]),
                    float(ring[i + 1][1]),
                )
                best = np.minimum(best, d)
        best[in_poly] = 0.0
        return best

    raise ValueError(f"Unsupported geometry_type: {geom.geometry_type}")
