"""Integration tests for Milestone 1c FastAPI endpoints: Catalog versioning/archival,
Entities migration/pinning/relationships, Notes & References, Clock/Singletons, and Snapshots/Branching.
"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from tests.fixtures.synthetic_worlds import (
    SYNTHETIC_CALENDAR_SINGLETON_YAML,
    SYNTHETIC_SHRUB_ARCHETYPE_YAML,
    SYNTHETIC_WATERCOURSE_ARCHETYPE_YAML,
)

from world_studio.api.app import create_app


def test_full_m1c_workspaces_api_flow(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "m1c_api.sqlite")
    client = TestClient(app)

    # 1. Create world & register archetypes
    w = client.post("/api/worlds", json={"name": "test_world_m1c", "prng_seed": 314}).json()
    world_id = w["world_id"]

    for doc in (
        SYNTHETIC_CALENDAR_SINGLETON_YAML,
        SYNTHETIC_SHRUB_ARCHETYPE_YAML,
        SYNTHETIC_WATERCOURSE_ARCHETYPE_YAML,
    ):
        r = client.post(f"/api/worlds/{world_id}/archetypes", json={"yaml_content": doc})
        assert r.status_code == 201

    # 2. Singleton fundamentals & Clock stepping
    r_sing = client.put(
        f"/api/worlds/{world_id}/singletons/synthetic_astronomy_calendar",
        json={
            "properties": {
                "day_length_seconds": {"value": 24.0, "unit": "h"},
                "days_per_year": 360.0,
                "axial_tilt_deg": 23.0,
                "reference_latitude_deg": 40.0,
            }
        },
    )
    assert r_sing.status_code == 200
    singletons = client.get(f"/api/worlds/{world_id}/singletons").json()
    assert len(singletons) == 1
    assert singletons[0]["properties"]["seasons"]["epistemic_state"] == "derived"

    r_step = client.post(f"/api/worlds/{world_id}/clock/step", json={"ticks": 24})
    assert r_step.status_code == 200
    summary = client.get(f"/api/worlds/{world_id}").json()
    assert summary["clock"]["current_tick"] == 24
    assert summary["calendar"]["day_of_year"] == 24

    # 3. Catalog: Definition v1 -> v2 + archival status + bound instance counts
    d_v1 = client.post(
        f"/api/worlds/{world_id}/definitions",
        json={
            "definition_id": "def_shrub_m1c",
            "archetype_id": "synthetic_shrub",
            "name": "Meadow Shrub",
            "properties": {
                "optimal_moisture": {"min": 0.25, "max": 0.65},
                "min_growing_days": 90.0,
            },
        },
    )
    assert d_v1.status_code == 201
    assert d_v1.json()["definition_version"] == 1

    # Place shrub_01 bound to v1 and brook_01 direct watercourse
    i_shrub = client.post(
        f"/api/worlds/{world_id}/instances",
        json={
            "instance_id": "shrub_01",
            "definition_id": "def_shrub_m1c",
            "definition_version": 1,
            "name": "North Meadow Shrub",
            "properties": {"age_days": 150.0},
            "geometry": {"geometry_type": "Point", "coordinates": [-32.0, 48.0]},
        },
    )
    assert i_shrub.status_code == 201

    i_brook = client.post(
        f"/api/worlds/{world_id}/instances",
        json={
            "instance_id": "brook_01",
            "archetype_id": "synthetic_watercourse",
            "name": "North Brook",
            "properties": {"channel_width_m": 2.4},
            "geometry": {
                "geometry_type": "LineString",
                "coordinates": [[-80.0, 40.0], [20.0, 55.0]],
            },
        },
    )
    assert i_brook.status_code == 201

    # Create v2 of def_shrub_m1c -> shrub_01 remains bound to v1!
    d_v2 = client.post(
        f"/api/worlds/{world_id}/definitions/def_shrub_m1c/versions",
        json={
            "properties": {"min_growing_days": 105.0, "canopy_radius_m": 1.3},
        },
    )
    assert d_v2.status_code == 201
    assert d_v2.json()["definition_version"] == 2
    assert (
        client.get(f"/api/worlds/{world_id}/instances/shrub_01").json()["definition_version"] == 1
    )

    # Migrate shrub_01 from v1 -> v2 via API
    r_mig = client.post(
        f"/api/worlds/{world_id}/instances/shrub_01/migrate",
        json={"target_definition_version": 2},
    )
    assert r_mig.status_code == 200
    assert r_mig.json()["definition_version"] == 2

    # Archive v1 now that no active instances need it for new placements
    r_arch = client.patch(
        f"/api/worlds/{world_id}/definitions/def_shrub_m1c/versions/1/archival",
        json={"is_archived": True},
    )
    assert r_arch.status_code == 200
    defs_with_archived = client.get(
        f"/api/worlds/{world_id}/definitions", params={"include_archived": True}
    ).json()
    by_ver = {d["definition_version"]: d for d in defs_with_archived}
    assert by_ver[1]["is_archived"] is True
    assert by_ver[2]["is_archived"] is False

    # 4. Pin and unpin derived instance property via API
    r_pin = client.post(
        f"/api/worlds/{world_id}/instances/shrub_01/pin",
        json={"field_name": "health_score", "pinned_value": 0.92},
    )
    assert r_pin.status_code == 200
    assert r_pin.json()["properties"]["health_score"]["epistemic_state"] == "pinned"
    assert r_pin.json()["properties"]["health_score"]["value"] == 0.92

    r_unpin = client.post(
        f"/api/worlds/{world_id}/instances/shrub_01/unpin",
        json={"field_name": "health_score"},
    )
    assert r_unpin.status_code == 200
    assert r_unpin.json()["properties"]["health_score"]["epistemic_state"] == "unknown"

    # 5. Relationships CRUD
    r_rel = client.post(
        f"/api/worlds/{world_id}/relationships",
        json={
            "rel_type": "grows_near",
            "source_kind": "instance",
            "source_id": "shrub_01",
            "target_kind": "instance",
            "target_id": "brook_01",
            "properties": {"distance_m": 4.2},
        },
    )
    assert r_rel.status_code == 201
    rel_id = r_rel.json()["relationship_id"]
    assert len(client.get(f"/api/worlds/{world_id}/relationships").json()) == 1

    # 6. Markdown Notes & References CRUD
    r_note = client.post(
        f"/api/worlds/{world_id}/notes",
        json={
            "note_id": "note_shrub_canon",
            "title": "Meadow Shrub Frost Question",
            "body_md": "## Open Question\nCheck frost hardiness near North Brook.",
            "tags": ["open-question", "canon"],
            "attachments": [
                {"target_kind": "definition", "target_id": "def_shrub_m1c"},
                {"target_kind": "instance", "target_id": "shrub_01"},
            ],
        },
    )
    assert r_note.status_code == 201
    notes = client.get(f"/api/worlds/{world_id}/notes", params={"tag": "open-question"}).json()
    assert len(notes) == 1
    assert notes[0]["title"] == "Meadow Shrub Frost Question"

    # 7. Snapshots, Restore, and Branching via API
    r_snap = client.post(
        f"/api/worlds/{world_id}/snapshots",
        json={"snapshot_id": "snap_m1c", "label": "M1c Checkpoint"},
    )
    assert r_snap.status_code == 201

    # Delete relationship & note after snapshot, then restore snapshot!
    assert client.delete(f"/api/worlds/{world_id}/relationships/{rel_id}").status_code == 200
    assert client.delete(f"/api/worlds/{world_id}/notes/note_shrub_canon").status_code == 200
    assert client.get(f"/api/worlds/{world_id}/relationships").json() == []
    assert client.get(f"/api/worlds/{world_id}/notes").json() == []

    r_restore = client.post(f"/api/worlds/{world_id}/snapshots/snap_m1c/restore")
    assert r_restore.status_code == 200
    assert len(client.get(f"/api/worlds/{world_id}/relationships").json()) == 1
    assert len(client.get(f"/api/worlds/{world_id}/notes").json()) == 1

    # Branch new world from snapshot
    r_branch = client.post(
        f"/api/worlds/{world_id}/snapshots/snap_m1c/branch",
        json={"new_world_name": "test_world_m1c_branch"},
    )
    assert r_branch.status_code == 201
    branched_id = r_branch.json()["world_id"]
    assert (
        len(client.get(f"/api/worlds/{branched_id}/instances").json()) == 3
    )  # singleton + shrub + brook

    # 8. Hash inspection endpoint
    r_hash = client.get(f"/api/worlds/{world_id}/hash")
    assert r_hash.status_code == 200
    assert len(r_hash.json()["current_state_sha256"]) == 64
    assert len(r_hash.json()["canonical_root_sha256"]) == 64
