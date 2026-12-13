"""Integration tests for FastAPI spatial, entity, brush stroke, point inspection, and undo endpoints."""

from __future__ import annotations

import base64
from pathlib import Path

from fastapi.testclient import TestClient
from tests.fixtures.synthetic_worlds import SYNTHETIC_WATERCOURSE_ARCHETYPE_YAML

from world_studio.api.app import create_app
from world_studio.spatial.raster import decode_wsr1


def test_empty_workspace_and_full_m1b_spatial_http_loop(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "api_studio.sqlite")
    client = TestClient(app)

    # 1. Workspace begins completely empty (zero pre-seeded demo worlds)
    r_worlds = client.get("/api/worlds")
    assert r_worlds.status_code == 200
    assert r_worlds.json() == []

    # 2. Create world around (0, 0)
    r_create = client.post(
        "/api/worlds",
        json={"name": "test_world_spatial_m1b", "chunk_size_m": 256.0, "prng_seed": 123},
    )
    assert r_create.status_code == 201
    world_id = r_create.json()["world_id"]

    # 3. Activate chunks across negative and positive coordinates: (-1, -1), (-1, 0), (0, -1), (0, 0)
    r_act = client.post(
        f"/api/worlds/{world_id}/spatial/chunks/activate",
        json={"chunks": [[-1, -1], [-1, 0], [0, -1], [0, 0]]},
    )
    assert r_act.status_code == 200
    assert client.get(f"/api/worlds/{world_id}/spatial/chunks").json()["active_chunks"] == [
        [-1, -1],
        [-1, 0],
        [0, -1],
        [0, 0],
    ]

    # 4. Create elevation raster layer (8m/cell -> 32x32 cells per 256m chunk)
    r_layer = client.post(
        f"/api/worlds/{world_id}/spatial/layers",
        json={
            "layer_id": "elevation",
            "name": "Elevation",
            "kind": "authored",
            "cell_size_m": 8.0,
            "si_unit": "m",
        },
    )
    assert r_layer.status_code == 201

    # 5. Inspect unauthored coordinate (-12.0, 12.0) -> chunk (-1, 0) is active, elevation is UNKNOWN
    r_insp_0 = client.get(
        f"/api/worlds/{world_id}/spatial/inspect", params={"x_m": -12.0, "y_m": 12.0}
    )
    assert r_insp_0.status_code == 200
    insp_0 = r_insp_0.json()
    assert insp_0["chunk"] == [-1, 0]
    assert insp_0["is_chunk_active"] is True
    assert insp_0["rasters"]["elevation"]["epistemic_state"] == "unknown"
    assert insp_0["rasters"]["elevation"]["value"] is None

    # 6. Paint elevation stroke crossing negative -> positive chunk border as ONE RasterPatch event!
    events_before = len(client.get(f"/api/worlds/{world_id}/history").json()["events"])
    r_stroke = client.post(
        f"/api/worlds/{world_id}/spatial/layers/elevation/stroke",
        json={
            "points": [[-30.0, -20.0], [0.0, 0.0], [35.0, 25.0]],
            "radius_m": 20.0,
            "mode": "paint",
            "paint_value": 145.5,
        },
    )
    assert r_stroke.status_code == 200
    history_after = client.get(f"/api/worlds/{world_id}/history").json()
    assert len(history_after["events"]) == events_before + 1
    assert history_after["events"][-1]["command_type"] == "RasterPatch"

    # Verify WSR1 chunk payloads are served cleanly
    r_chunks = client.get(f"/api/worlds/{world_id}/spatial/layers/elevation/chunks")
    assert r_chunks.status_code == 200
    chunk_items = r_chunks.json()["chunks"]
    assert len(chunk_items) == 4
    sample_tile = decode_wsr1(base64.b64decode(chunk_items[0]["wsr1_b64"]))
    assert sample_tile.cells_per_side == 32

    # 7. Paint explicit 0.0m sea-level at (-12.0, 12.0) and confirm it inspects as authored 0.0m (NOT unknown!)
    client.post(
        f"/api/worlds/{world_id}/spatial/layers/elevation/stroke",
        json={
            "points": [[-12.0, 12.0]],
            "radius_m": 12.0,
            "mode": "paint",
            "paint_value": 0.0,
        },
    )
    insp_zero = client.get(
        f"/api/worlds/{world_id}/spatial/inspect", params={"x_m": -12.0, "y_m": 12.0}
    ).json()
    assert insp_zero["rasters"]["elevation"]["epistemic_state"] == "authored"
    assert insp_zero["rasters"]["elevation"]["value"] == 0.0

    # 8. Erase (-12.0, 12.0) back to unknown and verify epistemic_state returns to 'unknown'
    client.post(
        f"/api/worlds/{world_id}/spatial/layers/elevation/stroke",
        json={
            "points": [[-12.0, 12.0]],
            "radius_m": 16.0,
            "mode": "erase_unknown",
        },
    )
    insp_erased = client.get(
        f"/api/worlds/{world_id}/spatial/inspect", params={"x_m": -12.0, "y_m": 12.0}
    ).json()
    assert insp_erased["rasters"]["elevation"]["epistemic_state"] == "unknown"
    assert insp_erased["rasters"]["elevation"]["value"] is None

    # 9. Register watercourse archetype and draw a planar water vector crossing (-100, -40) -> (120, 60)
    r_arch = client.post(
        f"/api/worlds/{world_id}/archetypes",
        json={"yaml_content": SYNTHETIC_WATERCOURSE_ARCHETYPE_YAML},
    )
    assert r_arch.status_code == 201

    r_water = client.post(
        f"/api/worlds/{world_id}/instances",
        json={
            "archetype_id": "synthetic_watercourse",
            "name": "Millrace Brook",
            "properties": {"channel_width_m": 3.2, "is_perennial": True},
            "geometry": {
                "geometry_type": "LineString",
                "coordinates": [[-100.0, -40.0], [0.0, 0.0], [120.0, 60.0]],
            },
        },
    )
    assert r_water.status_code == 201

    # Point inspection near (0.0, 2.0) finds Millrace Brook with planar distance ~1.79m
    insp_near_brook = client.get(
        f"/api/worlds/{world_id}/spatial/inspect",
        params={"x_m": 0.0, "y_m": 2.0, "hit_radius_m": 10.0},
    ).json()
    assert len(insp_near_brook["instances"]) == 1
    assert insp_near_brook["instances"][0]["name"] == "Millrace Brook"

    # 10. Undo water vector creation and redo it via API
    r_undo = client.post(f"/api/worlds/{world_id}/history/undo")
    assert r_undo.status_code == 200
    assert client.get(f"/api/worlds/{world_id}/instances").json() == []

    r_redo = client.post(f"/api/worlds/{world_id}/history/redo")
    assert r_redo.status_code == 200
    assert len(client.get(f"/api/worlds/{world_id}/instances").json()) == 1


def test_cors_restricted_to_studio_dev_origins(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "cors_test.sqlite")
    client = TestClient(app)

    # Studio Vite dev origin is explicitly permitted
    ok_res = client.get("/api/worlds", headers={"Origin": "http://localhost:5173"})
    assert ok_res.status_code == 200
    assert ok_res.headers.get("access-control-allow-origin") == "http://localhost:5173"

    ok_127 = client.get("/api/worlds", headers={"Origin": "http://127.0.0.1:5173"})
    assert ok_127.headers.get("access-control-allow-origin") == "http://127.0.0.1:5173"

    # Untrusted external origin MUST NOT receive access-control-allow-origin
    blocked = client.get("/api/worlds", headers={"Origin": "https://malicious.example.com"})
    assert "access-control-allow-origin" not in blocked.headers

    # Wildcard "*" in cors_origins is explicitly rejected
    import pytest

    from world_studio.core.errors import ValidationError

    with pytest.raises(ValidationError, match="Wildcard"):
        create_app(db_path=tmp_path / "cors_bad.sqlite", cors_origins=["*"])
