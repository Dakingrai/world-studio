"""Integration tests for the Ecology AI authoring assistant and atomic batch undo."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from world_studio.api.app import create_app
from world_studio.assistant.models import AssistantStatus
from world_studio.core.errors import AssistantUnavailableError

PASTURE_ARCHETYPE_YAML = """
archetype_id: pasture_parcel
kind: instance_only
display_name: Pasture Parcel
description: Enclosed grazing area
geometry:
  allowed_geometry_types: [Polygon]
  geometry_required: true
instance_fields:
  - name: enclosure_style
    label: Enclosure Style
    field_type: enum
    enum_values: [wooden_fence, stone_wall, open]
    required: false
allowed_relationships: [grazes_in, adjacent_to]
"""

LIVESTOCK_ARCHETYPE_YAML = """
archetype_id: livestock_animal
kind: entity_pair
display_name: Livestock
description: Domesticated herd animal
geometry:
  allowed_geometry_types: [Point]
  geometry_required: true
definition_fields:
  - name: species
    label: Species
    field_type: enum
    enum_values: [cow, goat, horse]
    required: true
instance_fields:
  - name: life_stage
    label: Life Stage
    field_type: enum
    enum_values: [adult, juvenile]
    required: false
allowed_relationships: [grazes_in, kept_at]
"""

SHELTER_ARCHETYPE_YAML = """
archetype_id: animal_shelter
kind: instance_only
display_name: Animal Shelter
description: Timber shelter for livestock
geometry:
  allowed_geometry_types: [Point]
  geometry_required: true
instance_fields:
  - name: material
    label: Material
    field_type: string
    required: false
allowed_relationships: [adjacent_to]
"""


class FakeLLMProvider:
    def __init__(self, response: dict[str, Any] | None = None, *, configured: bool = True) -> None:
        self._response = response or {}
        self._configured = configured
        self.last_user_prompt: str | None = None

    def status(self) -> AssistantStatus:
        return AssistantStatus(
            configured=self._configured,
            provider="openai_compatible",
            model="fake-model" if self._configured else None,
            message="Fake provider ready" if self._configured else "Not configured",
        )

    def complete_json(
        self, *, system_prompt: str, user_prompt: str, model: str | None = None
    ) -> dict[str, Any]:
        if not self._configured:
            raise AssistantUnavailableError("Not configured")
        self.last_user_prompt = user_prompt
        return self._response


def _seed_pastoral_world(client: TestClient) -> str:
    w = client.post("/api/worlds", json={"name": "Meadowbrook", "chunk_size_m": 256.0}).json()
    wid = str(w["world_id"])
    client.post(f"/api/worlds/{wid}/chunks/activate", json={"chunks": [[0, 0]]})
    for yml in (PASTURE_ARCHETYPE_YAML, LIVESTOCK_ARCHETYPE_YAML, SHELTER_ARCHETYPE_YAML):
        r = client.post(f"/api/worlds/{wid}/archetypes", json={"yaml_content": yml})
        assert r.status_code == 201, r.text
    return wid


def test_assistant_unconfigured_returns_503_gracefully(tmp_path: Path) -> None:
    provider = FakeLLMProvider(configured=False)
    app = create_app(tmp_path / "ws.sqlite3", llm_provider=provider)
    client = TestClient(app)
    wid = _seed_pastoral_world(client)

    st = client.get("/api/assistant/status")
    assert st.status_code == 200
    assert st.json()["configured"] is False

    resp = client.post(
        f"/api/worlds/{wid}/assistant/interpret",
        json={"description": "Cows graze in the lower meadow."},
    )
    assert resp.status_code == 503


def test_ecology_interpret_apply_and_single_click_undo(tmp_path: Path) -> None:
    fake_llm_output = {
        "summary": "Add a fenced lower-meadow cattle pasture with two cows and a timber shelter.",
        "changes": [
            {
                "ref": "cow_def",
                "summary": "Create Cow livestock definition",
                "command_type": "CreateDefinition",
                "payload": {
                    "archetype_id": "livestock_animal",
                    "name": "Meadow Cow",
                    "properties": {"species": "cow"},
                },
            },
            {
                "ref": "lower_pasture",
                "summary": "Establish Lower Meadow Pasture",
                "command_type": "CreateInstance",
                "payload": {
                    "archetype_id": "pasture_parcel",
                    "name": "Lower Meadow Pasture",
                    "properties": {
                        "enclosure_style": {
                            "value": "wooden_fence",
                            "epistemic_state": "authored",
                            "constraint_note": "AI-inferred: default pastoral timber fencing",
                        }
                    },
                    "geometry": {
                        "geometry_type": "Polygon",
                        "coordinates": [[[20, 20], [60, 20], [60, 50], [20, 50], [20, 20]]],
                    },
                },
            },
            {
                "ref": "cow_1",
                "summary": "Add cow Daisy to Lower Meadow Pasture",
                "command_type": "CreateInstance",
                "payload": {
                    "definition_id": "$ref:cow_def",
                    "name": "Daisy",
                    "properties": {"life_stage": "adult"},
                    "geometry": {"geometry_type": "Point", "coordinates": [35, 35]},
                },
            },
            {
                "ref": "shelter_1",
                "summary": "Add timber animal shelter beside Lower Meadow Pasture",
                "command_type": "CreateInstance",
                "payload": {
                    "archetype_id": "animal_shelter",
                    "name": "Lower Meadow Shelter",
                    "properties": {"material": "timber"},
                    "geometry": {"geometry_type": "Point", "coordinates": [24, 46]},
                },
            },
            {
                "ref": None,
                "summary": "Link Daisy to Lower Meadow Pasture",
                "command_type": "CreateRelationship",
                "payload": {
                    "rel_type": "grazes_in",
                    "source_kind": "instance",
                    "source_id": "$ref:cow_1",
                    "target_kind": "instance",
                    "target_id": "$ref:lower_pasture",
                },
            },
        ],
        "assumptions": [
            "Used wooden fencing for the lower meadow pasture.",
            "Placed the timber shelter near the northern edge of the pasture.",
        ],
        "questions": [
            {
                "id": "q1",
                "question": "Should the livestock belong to individual households or be shared by the village?",
                "why_it_matters": "Affects settlement organization and future relationships.",
                "suggested_default": "Shared by the village",
            }
        ],
        "limitations": [
            "Dynamic livestock grazing simulation rules are not yet implemented; animals appear visually in 3D."
        ],
        "canonical_updates": [
            {
                "section": "ecology",
                "summary_md": "A wooden-fenced Lower Meadow Pasture beside the river holds one adult cow (Daisy) with a timber shelter nearby.",
            }
        ],
    }

    provider = FakeLLMProvider(fake_llm_output)
    app = create_app(tmp_path / "ws.sqlite3", llm_provider=provider)
    client = TestClient(app)
    wid = _seed_pastoral_world(client)

    # 1. Interpret
    interp_resp = client.post(
        f"/api/worlds/{wid}/assistant/interpret",
        json={"description": "Cows graze in the lower meadow beside the river with a wooden shelter."},
    )
    assert interp_resp.status_code == 200, interp_resp.text
    proposal = interp_resp.json()
    assert proposal["validation_issues"] == []
    assert len(proposal["changes"]) == 5
    assert proposal["changes"][1]["preview_kind"] == "pasture"
    assert proposal["changes"][1]["spatial_preview"]["geometry_type"] == "Polygon"
    assert len(proposal["questions"]) == 1
    assert len(proposal["limitations"]) == 1

    # Interpret must be strictly read-only
    assert client.get(f"/api/worlds/{wid}/instances").json() == []

    # 2. Apply atomically
    apply_resp = client.post(
        f"/api/worlds/{wid}/assistant/apply",
        json={
            "description": "Cows graze in the lower meadow beside the river with a wooden shelter.",
            "label": "Lower meadow cattle",
            "summary": proposal["summary"],
            "assumptions": proposal["assumptions"],
            "canonical_updates": proposal["canonical_updates"],
            "changes": proposal["changes"],
        },
    )
    assert apply_resp.status_code == 200, apply_resp.text

    instances = client.get(f"/api/worlds/{wid}/instances").json()
    assert len(instances) == 3
    pasture = next(i for i in instances if i["name"] == "Lower Meadow Pasture")
    assert pasture["properties"]["enclosure_style"]["constraint_note"].startswith("AI-inferred:")
    rels = client.get(f"/api/worlds/{wid}/relationships").json()
    assert len(rels) == 1
    assert rels[0]["rel_type"] == "grazes_in"
    notes = client.get(f"/api/worlds/{wid}/notes").json()
    assert any("kind:author-instruction" in n["tags"] for n in notes)
    assert any("kind:canonical-summary" in n["tags"] for n in notes)
    assert any("ai-assumptions" in n["tags"] for n in notes)

    # 3. Single-click Undo reverts ALL created definitions, instances, relationships, and notes
    undo_resp = client.post(f"/api/worlds/{wid}/history/undo")
    assert undo_resp.status_code == 200, undo_resp.text
    assert client.get(f"/api/worlds/{wid}/instances").json() == []
    assert client.get(f"/api/worlds/{wid}/relationships").json() == []
    assert client.get(f"/api/worlds/{wid}/notes").json() == []

    # 4. Single-click Redo restores everything cleanly
    redo_resp = client.post(f"/api/worlds/{wid}/history/redo")
    assert redo_resp.status_code == 200, redo_resp.text
    assert len(client.get(f"/api/worlds/{wid}/instances").json()) == 3
    assert len(client.get(f"/api/worlds/{wid}/relationships").json()) == 1


def test_apply_revalidates_against_latest_world_state(tmp_path: Path) -> None:
    provider = FakeLLMProvider({})
    app = create_app(tmp_path / "ws.sqlite3", llm_provider=provider)
    client = TestClient(app)
    wid = _seed_pastoral_world(client)

    # Create an instance, then delete it before applying a stale proposal referencing it
    created = client.post(
        f"/api/worlds/{wid}/instances",
        json={
            "archetype_id": "animal_shelter",
            "name": "Old Shed",
            "properties": {"material": "wood"},
            "geometry": {"geometry_type": "Point", "coordinates": [10, 10]},
        },
    ).json()
    inst_id = created["instance_id"]
    client.delete(f"/api/worlds/{wid}/instances/{inst_id}")

    stale_apply = client.post(
        f"/api/worlds/{wid}/assistant/apply",
        json={
            "label": "Stale update",
            "changes": [
                {
                    "summary": "Update Old Shed",
                    "command_type": "UpdateInstance",
                    "payload": {
                        "instance_id": inst_id,
                        "name": "Renovated Shed",
                    },
                }
            ],
        },
    )
    assert stale_apply.status_code == 422
    assert "revalidation" in stale_apply.json()["detail"].lower()


def test_ecology_proposal_can_register_missing_archetype_and_create_instances(
    tmp_path: Path,
) -> None:
    fake_llm_output = {
        "summary": "Register livestock and pasture schemas, then add a pasture and cow.",
        "changes": [
            {
                "ref": None,
                "summary": "Register Pasture Parcel schema",
                "command_type": "RegisterArchetype",
                "payload": {"yaml_content": PASTURE_ARCHETYPE_YAML},
            },
            {
                "ref": None,
                "summary": "Register Livestock schema",
                "command_type": "RegisterArchetype",
                "payload": {"yaml_content": LIVESTOCK_ARCHETYPE_YAML},
            },
            {
                "ref": "cow_def",
                "summary": "Create Cow definition",
                "command_type": "CreateDefinition",
                "payload": {
                    "archetype_id": "livestock_animal",
                    "name": "Meadow Cow",
                    "properties": {"species": "cow"},
                },
            },
            {
                "ref": "pasture_1",
                "summary": "Establish Lower Meadow Pasture",
                "command_type": "CreateInstance",
                "payload": {
                    "archetype_id": "pasture_parcel",
                    "name": "Lower Meadow Pasture",
                    "properties": {"enclosure_style": "wooden_fence"},
                    "geometry": {
                        "geometry_type": "Polygon",
                        "coordinates": [[[10, 10], [40, 10], [40, 40], [10, 40], [10, 10]]],
                    },
                },
            },
            {
                "ref": "cow_1",
                "summary": "Add cow Buttercup",
                "command_type": "CreateInstance",
                "payload": {
                    "definition_id": "$ref:cow_def",
                    "name": "Buttercup",
                    "properties": {"life_stage": "adult"},
                    "geometry": {"geometry_type": "Point", "coordinates": [25, 25]},
                },
            },
            {
                "ref": None,
                "summary": "Link Buttercup to Lower Meadow Pasture",
                "command_type": "CreateRelationship",
                "payload": {
                    "rel_type": "grazes_in",
                    "source_kind": "instance",
                    "source_id": "$ref:cow_1",
                    "target_kind": "instance",
                    "target_id": "$ref:pasture_1",
                },
            },
        ],
        "assumptions": ["Created standard pasture and livestock schemas."],
        "questions": [],
        "limitations": [],
    }

    provider = FakeLLMProvider(fake_llm_output)
    app = create_app(tmp_path / "ws.sqlite3", llm_provider=provider)
    client = TestClient(app)
    w = client.post("/api/worlds", json={"name": "Fresh Village", "chunk_size_m": 256.0}).json()
    wid = str(w["world_id"])
    client.post(f"/api/worlds/{wid}/chunks/activate", json={"chunks": [[0, 0]]})

    interp = client.post(
        f"/api/worlds/{wid}/assistant/interpret",
        json={"description": "Add a cow grazing in a wooden-fenced pasture."},
    )
    assert interp.status_code == 200, interp.text
    prop = interp.json()
    assert prop["validation_issues"] == []

    applied = client.post(
        f"/api/worlds/{wid}/assistant/apply",
        json={"label": "Pasture + Cow", "changes": prop["changes"]},
    )
    assert applied.status_code == 200, applied.text
    assert len(client.get(f"/api/worlds/{wid}/instances").json()) == 2
    assert len(client.get(f"/api/worlds/{wid}/relationships").json()) == 1

    # Undo reverts created instances and relationships in one click
    undo = client.post(f"/api/worlds/{wid}/history/undo")
    assert undo.status_code == 200, undo.text
    assert client.get(f"/api/worlds/{wid}/instances").json() == []
    assert client.get(f"/api/worlds/{wid}/relationships").json() == []


def test_geography_activate_chunks_and_paint_terrain_with_undo(tmp_path: Path) -> None:
    fake_llm_output = {
        "summary": "Expand west across the river into chunk (-1, 0) with gentle rising hills.",
        "changes": [
            {
                "ref": None,
                "summary": "Activate western valley chunk (-1, 0)",
                "command_type": "ActivateChunks",
                "payload": {"chunks": [[-1, 0]]},
            },
            {
                "ref": None,
                "summary": "Sculpt gentle west-bank riverside terrain rising westward",
                "command_type": "PaintTerrainRegion",
                "payload": {
                    "layer_id": "elevation",
                    "chunks": [[-1, 0]],
                    "base_elevation_m": 14.0,
                    "reference_x_m": 0.0,
                    "reference_y_m": 128.0,
                    "slope_x_m_per_100m": -12.0,
                    "hill_amplitude_m": 3.0,
                    "only_unknown": True,
                },
            },
        ],
        "assumptions": ["Matched riverside elevation (~14 m) along x=0 and rose gently westward."],
        "questions": [],
        "limitations": [],
    }

    provider = FakeLLMProvider(fake_llm_output)
    app = create_app(tmp_path / "ws.sqlite3", llm_provider=provider)
    client = TestClient(app)
    wid = _seed_pastoral_world(client)
    # Create elevation layer
    r = client.post(
        f"/api/worlds/{wid}/spatial/layers",
        json={"layer_id": "elevation", "name": "Elevation", "cell_size_m": 16.0, "si_unit": "m"},
    )
    assert r.status_code == 201, r.text

    interp = client.post(
        f"/api/worlds/{wid}/assistant/interpret",
        json={
            "domain": "geography",
            "description": "Expand the valley west of the river with gentle rolling hills.",
        },
    )
    assert interp.status_code == 200, interp.text
    prop = interp.json()
    assert prop["validation_issues"] == []
    assert prop["changes"][1]["preview_kind"] == "terrain"
    assert prop["changes"][1]["spatial_preview"]["geometry_type"] == "Polygon"

    applied = client.post(
        f"/api/worlds/{wid}/assistant/apply",
        json={
            "domain": "geography",
            "description": "Expand the valley west of the river with gentle rolling hills.",
            "label": "Expand west valley",
            "summary": prop["summary"],
            "assumptions": prop["assumptions"],
            "changes": prop["changes"],
        },
    )
    assert applied.status_code == 200, applied.text

    chunks = client.get(f"/api/worlds/{wid}/spatial/chunks").json()["active_chunks"]
    assert [-1, 0] in chunks
    elev_chunks = client.get(f"/api/worlds/{wid}/spatial/layers/elevation/chunks").json()["chunks"]
    assert any(c["cx"] == -1 and c["cy"] == 0 for c in elev_chunks)
    notes = client.get(f"/api/worlds/{wid}/notes").json()
    assert any("domain:geography" in n["tags"] for n in notes)

    # Single-click Undo reverts both the terrain patch and chunk activation
    undo = client.post(f"/api/worlds/{wid}/history/undo")
    assert undo.status_code == 200, undo.text
    elev_after_undo = client.get(
        f"/api/worlds/{wid}/spatial/layers/elevation/chunks"
    ).json()["chunks"]
    assert not any(c["cx"] == -1 and c["cy"] == 0 for c in elev_after_undo)
