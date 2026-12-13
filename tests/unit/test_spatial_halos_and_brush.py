"""Unit tests for planar floor-division coords, WSR1 unknown masks, cross-chunk halos,
power-of-two resampling, planar geometry distance, and multi-chunk brush strokes (ADR-002).
"""

from __future__ import annotations

import numpy as np
import pytest

from world_studio.core.errors import InvalidRasterValueError
from world_studio.core.types import GeometryType, PlanarGeometry
from world_studio.spatial.brush import compute_brush_stroke_patch
from world_studio.spatial.coords import (
    BBox,
    chunk_bounds,
    chunk_cell_center,
    world_to_chunk,
    world_to_chunk_cell,
)
from world_studio.spatial.geometry import distance_point_to_geometry, point_in_polygon
from world_studio.spatial.halo import (
    assemble_halo_padded_tile,
    compute_invalidated_chunks,
    resample_tile_power_of_two,
)
from world_studio.spatial.raster import RasterTile, decode_wsr1, encode_wsr1


def test_floor_division_chunk_and_cell_indexing_across_origin() -> None:
    assert world_to_chunk(0.0, 0.0, 256.0) == (0, 0)
    assert world_to_chunk(255.99, 255.99, 256.0) == (0, 0)
    assert world_to_chunk(-0.01, -0.01, 256.0) == (-1, -1)
    assert world_to_chunk(-256.0, -256.0, 256.0) == (-1, -1)
    assert world_to_chunk(-256.01, 10.0, 256.0) == (-2, 0)

    # Cell indexing with cell_size_m = 16.0 (N = 16)
    assert world_to_chunk_cell(0.1, 0.1, 256.0, 16.0) == (0, 0, 0, 0)
    assert world_to_chunk_cell(-0.1, -0.1, 256.0, 16.0) == (-1, -1, 15, 15)

    cx, cy, col, row = -1, 2, 5, 11
    xc, yc = chunk_cell_center(cx, cy, col, row, 256.0, 16.0)
    assert world_to_chunk_cell(xc, yc, 256.0, 16.0) == (cx, cy, col, row)

    b = chunk_bounds(-1, 0, 256.0)
    assert (b.min_x, b.min_y, b.max_x, b.max_y) == (-256.0, 0.0, 0.0, 256.0)


def test_wsr1_distinguishes_zero_from_unknown_and_rejects_nan() -> None:
    vals = np.zeros((16, 16), dtype=np.float32)
    valid = np.zeros((16, 16), dtype=np.bool_)
    vals[2, 3] = np.float32(0.0)
    valid[2, 3] = True
    vals[5, 5] = np.float32(999.0)  # invalid cell -> must encode as +0.0f on wire

    decoded = decode_wsr1(encode_wsr1(RasterTile(values=vals, valid=valid)))
    assert bool(decoded.valid[2, 3]) is True
    assert float(decoded.values[2, 3]) == 0.0
    assert bool(decoded.valid[5, 5]) is False
    assert float(decoded.values[5, 5]) == 0.0

    bad_vals = vals.copy()
    bad_vals[2, 3] = np.float32(np.nan)
    with pytest.raises(InvalidRasterValueError):
        encode_wsr1(RasterTile(values=bad_vals, valid=valid))


def test_cross_chunk_halo_seamless_gradient_and_unknown_neighbor_preservation() -> None:
    # Chunk size 256m, cell_size 16m -> N = 16 cells/side.
    # Define a smooth linear elevation field z(x, y) = 0.5 * x + 0.25 * y + 100.0
    # across chunks (-1, 0) and (0, 0), leaving all other neighbor chunks uncharted (missing).
    chunk_size_m = 256.0
    cell_size_m = 16.0
    n = 16

    tiles: dict[tuple[int, int], RasterTile] = {}
    for cx in (-1, 0):
        cy = 0
        vals = np.zeros((n, n), dtype=np.float32)
        valid = np.ones((n, n), dtype=np.bool_)
        for r in range(n):
            for c in range(n):
                xm, ym = chunk_cell_center(cx, cy, c, r, chunk_size_m, cell_size_m)
                vals[r, c] = np.float32(0.5 * xm + 0.25 * ym + 100.0)
        tiles[(cx, cy)] = RasterTile(values=vals, valid=valid)

    # Assemble halo with R = 32m (halo_cells = 2) for chunk (0, 0)
    padded_0, h = assemble_halo_padded_tile(
        lambda c_x, c_y: tiles.get((c_x, c_y)),
        cx=0,
        cy=0,
        cells_per_side=n,
        cell_size_m=cell_size_m,
        halo_meters=32.0,
    )
    assert h == 2
    assert padded_0.values.shape == (20, 20)

    # West halo columns [0..1] on interior rows [2..17] came from chunk (-1, 0) -> MUST be valid!
    assert np.all(padded_0.valid[2:18, 0:2])
    # East halo columns [18..19] came from unactivated chunk (1, 0) -> MUST be unknown (False)!
    assert not np.any(padded_0.valid[:, 18:20])
    # North & South halo rows came from unactivated chunks (0, 1) and (0, -1) -> MUST be unknown!
    assert not np.any(padded_0.valid[0:2, :])
    assert not np.any(padded_0.valid[18:20, :])

    # Verify central-difference dZ/dX across the chunk boundary (col=0 of chunk (0,0) and col=15 of chunk (-1,0))
    # matches exact analytical slope 0.5 with zero seam!
    dz_dx_at_border_east = (
        float(padded_0.values[h + 5, h + 1]) - float(padded_0.values[h + 5, h - 1])
    ) / (2.0 * cell_size_m)
    assert dz_dx_at_border_east == pytest.approx(0.5, rel=1e-5)

    padded_neg1, _ = assemble_halo_padded_tile(
        lambda c_x, c_y: tiles.get((c_x, c_y)),
        cx=-1,
        cy=0,
        cells_per_side=n,
        cell_size_m=cell_size_m,
        halo_meters=32.0,
    )
    dz_dx_at_border_west = (
        float(padded_neg1.values[h + 5, h + 15 + 1]) - float(padded_neg1.values[h + 5, h + 15 - 1])
    ) / (2.0 * cell_size_m)
    assert dz_dx_at_border_west == pytest.approx(0.5, rel=1e-5)


def test_halo_invalidation_expands_across_chunk_borders_intersected_with_active() -> None:
    active = {(-1, 0), (0, 0), (1, 0), (0, 1)}
    # Edit at x = -5m (inside chunk (-1, 0) near x=0 border), halo = 300m -> reaches x = +295m (chunks 0 and 1!)
    dirty = compute_invalidated_chunks(
        modified_bbox=BBox(-10.0, 20.0, -5.0, 30.0),
        halo_meters=300.0,
        chunk_size_m=256.0,
        active_chunks=active,
    )
    assert dirty == [(-1, 0), (0, 0), (0, 1), (1, 0)]


def test_power_of_two_mask_aware_resampling() -> None:
    vals = np.zeros((4, 4), dtype=np.float32)
    valid = np.zeros((4, 4), dtype=np.bool_)
    # Top-left 2x2 block has 2 valid cells (10.0, 30.0) and 2 unknown cells -> mean = 20.0, valid=True
    vals[0, 0] = 10.0
    vals[0, 1] = 30.0
    valid[0, 0] = True
    valid[0, 1] = True
    # Other three 2x2 blocks are 100% unknown -> must stay valid=False!

    down = resample_tile_power_of_two(RasterTile(values=vals, valid=valid), 2)
    assert down.values.shape == (2, 2)
    assert bool(down.valid[0, 0]) is True
    assert float(down.values[0, 0]) == pytest.approx(20.0)
    assert bool(down.valid[0, 1]) is False
    assert bool(down.valid[1, 0]) is False
    assert bool(down.valid[1, 1]) is False

    up = resample_tile_power_of_two(down, 4)
    assert up.values.shape == (4, 4)
    assert np.all(up.valid[0:2, 0:2])
    assert not np.any(up.valid[2:4, :])


def test_planar_geometry_distance_and_polygon_containment() -> None:
    line = PlanarGeometry(
        geometry_type=GeometryType.LINESTRING,
        coordinates=[[-100.0, 0.0], [100.0, 0.0]],
        min_x=-100.0,
        min_y=0.0,
        max_x=100.0,
        max_y=0.0,
    )
    assert distance_point_to_geometry(0.0, -25.0, line) == pytest.approx(25.0)
    assert distance_point_to_geometry(130.0, 40.0, line) == pytest.approx(50.0)

    poly = PlanarGeometry(
        geometry_type=GeometryType.POLYGON,
        coordinates=[[[-50.0, -50.0], [50.0, -50.0], [50.0, 50.0], [-50.0, 50.0], [-50.0, -50.0]]],
        min_x=-50.0,
        min_y=-50.0,
        max_x=50.0,
        max_y=50.0,
    )
    assert point_in_polygon(-10.0, 10.0, poly) is True
    assert point_in_polygon(-80.0, 0.0, poly) is False
    assert distance_point_to_geometry(-10.0, 10.0, poly) == 0.0
    assert distance_point_to_geometry(-80.0, 0.0, poly) == pytest.approx(30.0)


def test_multi_chunk_brush_stroke_paint_zero_and_erase_to_unknown() -> None:
    active = {(-1, -1), (-1, 0), (0, -1), (0, 0)}
    # Paint 0.0m sea-level elevation along a stroke crossing (-20, -20) -> (20, 20)
    patches = compute_brush_stroke_patch(
        existing_tile_fetcher=lambda cx, cy: None,
        active_chunks=active,
        chunk_size_m=256.0,
        cell_size_m=16.0,
        points=[(-24.0, -24.0), (24.0, 24.0)],
        radius_m=24.0,
        mode="paint",
        paint_value=0.0,
    )
    touched_coords = {(p[0], p[1]) for p in patches}
    assert touched_coords == {(-1, -1), (-1, 0), (0, -1), (0, 0)}
    for _cx, _cy, wsr_bytes in patches:
        assert wsr_bytes is not None
        tile = decode_wsr1(wsr_bytes)
        # Painted cells are valid=True with value 0.0, while untouched cells remain valid=False!
        assert np.any(tile.valid)
        assert not np.all(tile.valid)
        assert np.all(tile.values[tile.valid] == 0.0)

    # Erase everything back to unknown with a wide brush -> all chunks return wsr_bytes=None!
    tile_map = {(cx, cy): decode_wsr1(b) for cx, cy, b in patches if b is not None}
    erased = compute_brush_stroke_patch(
        existing_tile_fetcher=lambda cx, cy: tile_map.get((cx, cy)),
        active_chunks=active,
        chunk_size_m=256.0,
        cell_size_m=16.0,
        points=[(0.0, 0.0)],
        radius_m=120.0,
        mode="erase_unknown",
        paint_value=None,
    )
    assert len(erased) == 4
    assert all(wsr_bytes is None for _cx, _cy, wsr_bytes in erased)
