"""Milestone 4a integration test: Read-only historical snapshot inspection endpoint (ADR-006).

Verifies GET /api/worlds/{id}/snapshots/{snap_id}/state returns the exact historical entities,
relationships, clock, calendar, and effective rasters (including historical seasonal soil_moisture)
without mutating the live world state or appending any command events.
"""

from __future__ import annotations

import base64
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from tests.integration.test_m3_tropical_village_year import (
    _populate_sandbox_tropical_river_village,
)

from world_studio.api.app import create_app
from world_studio.core.commands.bus import CommandBus
from world_studio.core.commands.models import CreateWorldCommand
from world_studio.persistence.canonical_hash import compute_current_state_hash
from world_studio.persistence.db import Database
from world_studio.persistence.queries import ReadRepository
from world_studio.persistence.schema import initialize_database
from world_studio.spatial.raster import decode_wsr1


def test_readonly_snapshot_state_endpoint_returns_historical_world_without_mutating_live_state(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "m4a_readonly_snap.sqlite3"
    db = Database(db_path)
    initialize_database(db)
    bus = CommandBus(db)
    wid = "w_m4a_snap_test"
    bus.execute(
        CreateWorldCommand(
            world_id=wid,
            name="M4a Snapshot Read-Only Test",
            chunk_size_m=256.0,
            prng_seed=202603,
        )
    )
    _populate_sandbox_tropical_river_village(bus, wid)
    db.close()

    app = create_app(db_path=db_path)
    client = TestClient(app)

    # Advance 115 ticks into Peak Monsoon (wet_peak_day = 115) and capture a manual checkpoint
    r_adv1 = client.post(f"/api/worlds/{wid}/clock/advance", json={"ticks": 115})
    assert r_adv1.status_code == 200
    r_snap = client.post(
        f"/api/worlds/{wid}/snapshots",
        json={"snapshot_id": "snap_peak_monsoon", "label": "Peak Monsoon Day 115"},
    )
    assert r_snap.status_code == 201

    # Now advance live world 180 ticks further to Day 295 (deep dry trough!) and delete palm_grove_01
    r_adv2 = client.post(f"/api/worlds/{wid}/clock/advance", json={"ticks": 180})
    assert r_adv2.status_code == 200
    assert r_adv2.json()["clock"]["current_tick"] == 295
    assert client.delete(f"/api/worlds/{wid}/instances/palm_grove_01").status_code == 200

    # Record live state hash & event sequence BEFORE inspecting historical snapshot
    check_db = Database(db_path)
    check_repo = ReadRepository(check_db)
    hash_before = compute_current_state_hash(check_repo, wid)
    seq_before = check_repo.get_undo_state(wid).last_event_seq
    live_koa_age = float(
        check_repo.get_instance(wid, "villager_c01").properties["age_years"].value
    )

    # Fetch historical snapshot state via read-only GET endpoint
    r_state = client.get(f"/api/worlds/{wid}/snapshots/snap_peak_monsoon/state")
    assert r_state.status_code == 200
    snap_payload = r_state.json()

    # 1. Live world was NOT mutated in any way (zero events, identical state hash, live tick still 295!)
    assert compute_current_state_hash(check_repo, wid) == hash_before
    assert check_repo.get_undo_state(wid).last_event_seq == seq_before
    assert check_repo.get_world_clock(wid).current_tick == 295

    # 2. Returned payload reflects historical Tick 115 state (including deleted palm_grove_01 & younger Koa!)
    assert snap_payload["snapshot"]["label"] == "Peak Monsoon Day 115"
    assert snap_payload["clock"]["current_tick"] == 115
    assert snap_payload["calendar"]["day_of_year"] == 115
    assert snap_payload["calendar"]["active_season_id"] == "peak_wet"

    inst_ids = {i["instance_id"] for i in snap_payload["instances"]}
    assert "palm_grove_01" in inst_ids
    snap_koa = next(i for i in snap_payload["instances"] if i["instance_id"] == "villager_c01")
    snap_koa_age = float(snap_koa["properties"]["age_years"]["value"])
    assert snap_koa_age < live_koa_age
    assert snap_koa_age == pytest.approx(15.5 + 115.0 / 360.0, rel=1e-5)

    # 3. Historical rasters include both authored elevation and Peak-Monsoon derived soil_moisture!
    layers_by_id = {entry["layer"]["layer_id"]: entry for entry in snap_payload["layers"]}
    assert "elevation" in layers_by_id
    assert "soil_moisture" in layers_by_id

    # Upland chunk (1, 0) soil_moisture at Peak Monsoon (Day 115) is wet (> 0.65), unlike live dry Day 295 (< 0.25)
    upland_sm_chunk = next(
        c for c in layers_by_id["soil_moisture"]["chunks"] if c["cx"] == 1 and c["cy"] == 0
    )
    sm_tile = decode_wsr1(base64.b64decode(upland_sm_chunk["wsr1_b64"]))
    assert float(sm_tile.values.mean()) > 0.65

    check_db.close()
