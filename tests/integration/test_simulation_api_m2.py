"""FastAPI integration tests for Milestone 2: RuleRegistry/DAG, typed params, recalculation, cell pinning & explain()."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from tests.integration.test_causal_slice_m2 import (
    SYNTHETIC_CLIMATE_YAML,
    SYNTHETIC_PLANT_YAML,
    SYNTHETIC_SKY_YAML,
    SYNTHETIC_STREAM_YAML,
)

from world_studio.api.app import create_app


def test_m2_simulation_and_explain_api_endpoints(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "m2_api.sqlite3")
    client = TestClient(app)

    w = client.post(
        "/api/worlds", json={"name": "test_world_m2_api", "chunk_size_m": 256.0, "prng_seed": 42}
    ).json()
    world_id = w["world_id"]

    # 1. Inspect /rules before any chunks exist: 4 plugins + DAG edges
    rules_init = client.get(f"/api/worlds/{world_id}/rules").json()
    plugin_ids = [p["rule_id"] for p in rules_init["registered_plugins"]]
    assert set(plugin_ids) == {
        "env.soil_moisture",
        "env.growing_season",
        "eco.species_suitability",
        "eco.plant_instance_check",
        "bio.plant_growth",
        "bio.aging_and_spoilage",
        "act.harvest",
        "act.eat",
    }
    assert ["env.soil_moisture", "eco.species_suitability"] in rules_init["dag"]["edges"]
    assert ["env.growing_season", "eco.species_suitability"] in rules_init["dag"]["edges"]
    assert ["eco.species_suitability", "eco.plant_instance_check"] in rules_init["dag"]["edges"]

    # 2. Typed RuleParameterSpec validation & SI unit conversion on PUT /rules/{rule_id}/config
    bad_cfg = client.put(
        f"/api/worlds/{world_id}/rules/env.soil_moisture/config",
        json={"parameters": {"seepage_halo_m": -5.0}},
    )
    assert bad_cfg.status_code == 422

    good_cfg = client.put(
        f"/api/worlds/{world_id}/rules/env.soil_moisture/config",
        json={
            "parameters": {
                "seepage_halo_m": 300.0,
                "reference_rainfall_m": {"value": 1000.0, "unit": "mm"},
            }
        },
    )
    assert good_cfg.status_code == 200
    assert good_cfg.json()["parameters"]["seepage_halo_m"] == pytest.approx(300.0)
    assert good_cfg.json()["parameters"]["reference_rainfall_m"] == pytest.approx(1.0)

    # 3. Register archetypes, singletons, elevation, stream, and species
    for yml in (
        SYNTHETIC_SKY_YAML,
        SYNTHETIC_CLIMATE_YAML,
        SYNTHETIC_STREAM_YAML,
        SYNTHETIC_PLANT_YAML,
    ):
        assert (
            client.post(f"/api/worlds/{world_id}/archetypes", json={"yaml_content": yml}).status_code
            == 201
        )

    assert (
        client.put(
            f"/api/worlds/{world_id}/singletons/synthetic_sky_calendar",
            json={
                "properties": {
                    "day_length_seconds": 86400.0,
                    "days_per_year": 360.0,
                    "axial_tilt_deg": 23.5,
                    "reference_latitude_deg": 45.0,
                }
            },
        ).status_code
        == 200
    )
    assert (
        client.put(
            f"/api/worlds/{world_id}/singletons/synthetic_regional_climate",
            json={
                "properties": {
                    "mean_annual_rainfall_m": 0.55,
                    "mean_annual_temp_k": 286.15,
                    "seasonal_temp_amplitude_k": 11.0,
                    "lapse_rate_k_per_m": 0.0065,
                }
            },
        ).status_code
        == 200
    )

    assert (
        client.post(
            f"/api/worlds/{world_id}/spatial/chunks/activate",
            json={"chunks": [[-1, 0], [0, 0]]},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/worlds/{world_id}/spatial/layers",
            json={
                "layer_id": "elevation",
                "name": "Elevation",
                "kind": "authored",
                "cell_size_m": 8.0,
                "si_unit": "m",
            },
        ).status_code
        == 201
    )

    # Paint elevation near border (-40..+80, 20..80) at 120m; leave (200, 200) uncharted!
    assert (
        client.post(
            f"/api/worlds/{world_id}/spatial/layers/elevation/stroke",
            json={
                "plane": "authored",
                "points": [[-32.0, 48.0], [16.0, 48.0], [96.0, 48.0]],
                "radius_m": 40.0,
                "mode": "paint",
                "paint_value": 120.0,
            },
        ).status_code
        == 200
    )

    # Draw stream at x = -10m in chunk (-1, 0)
    assert (
        client.post(
            f"/api/worlds/{world_id}/instances",
            json={
                "archetype_id": "synthetic_watercourse",
                "name": "West Creek",
                "properties": {"channel_width_m": 2.0},
                "geometry": {
                    "geometry_type": "LineString",
                    "coordinates": [[-10.0, 10.0], [-10.0, 90.0]],
                },
            },
        ).status_code
        == 201
    )

    # Create species requiring wet soil [0.60, 0.98]
    sp_res = client.post(
        f"/api/worlds/{world_id}/definitions",
        json={
            "archetype_id": "synthetic_plant_species",
            "name": "Brook Fern",
            "properties": {
                "soil_moisture_range": {"min": 0.60, "max": 0.98},
                "min_growing_days": 160.0,
            },
        },
    )
    assert sp_res.status_code == 201
    fern_def_id = sp_res.json()["definition_id"]

    # Place one fern dry at (+104.0, 48.0) and one uncharted at (+200.0, 200.0)
    dry_fern = client.post(
        f"/api/worlds/{world_id}/instances",
        json={
            "definition_id": fern_def_id,
            "definition_version": 1,
            "name": "Dry Slope Fern",
            "geometry": {"geometry_type": "Point", "coordinates": [96.0, 48.0]},
        },
    ).json()
    uncharted_fern = client.post(
        f"/api/worlds/{world_id}/instances",
        json={
            "definition_id": fern_def_id,
            "definition_version": 1,
            "name": "Uncharted Fern",
            "geometry": {"geometry_type": "Point", "coordinates": [200.0, 200.0]},
        },
    ).json()

    # Confirm /rules reports dirty chunks before recalculation
    rules_before = client.get(f"/api/worlds/{world_id}/rules").json()
    assert rules_before["dag"]["total_dirty_rules"] == 4

    # 4. Trigger recalculation via POST /rules/recalculate
    recalc = client.post(
        f"/api/worlds/{world_id}/rules/recalculate", json={"only_dirty": True}
    )
    assert recalc.status_code == 200
    recalc_body = recalc.json()
    assert len(recalc_body["executed"]) == 4
    codes = {w["target_id"]: w["code"] for w in recalc_body["warnings"]}
    assert codes[dry_fern["instance_id"]] == "UNSUITABLE_HABITAT"
    assert codes[uncharted_fern["instance_id"]] == "UNCHARTED_LOCATION"

    # Confirm /rules now reports 0 dirty rules
    rules_after = client.get(f"/api/worlds/{world_id}/rules").json()
    assert rules_after["dag"]["total_dirty_rules"] == 0

    # 5. Pin single cell on soil_moisture at (96.0, 48.0) via POST /pin-cell
    pin_resp = client.post(
        f"/api/worlds/{world_id}/spatial/layers/soil_moisture/pin-cell",
        json={"x_m": 96.0, "y_m": 48.0, "pinned_value": 0.82},
    )
    assert pin_resp.status_code == 200

    # Explain soil_moisture at (96.0, 48.0) -> shows PINNED=0.82 vs simulated < 0.60!
    exp_sm = client.get(
        f"/api/worlds/{world_id}/explain",
        params={
            "target_kind": "raster_point",
            "layer_id": "soil_moisture",
            "x_m": 96.0,
            "y_m": 48.0,
        },
    )
    assert exp_sm.status_code == 200
    trace_sm = exp_sm.json()
    assert trace_sm["epistemic_state"] == "pinned"
    assert trace_sm["pin_comparison"]["is_pinned"] is True
    assert trace_sm["pin_comparison"]["pinned_value"] == pytest.approx(0.82)
    assert trace_sm["pin_comparison"]["simulated_value"] < 0.60
    assert len(trace_sm["downstream_dependents"]) >= 1

    # Recalculate dirty downstream rules -> Dry Slope Fern is now suitable!
    recalc_2 = client.post(
        f"/api/worlds/{world_id}/rules/recalculate", json={"only_dirty": True}
    ).json()
    assert dry_fern["instance_id"] not in {w["target_id"] for w in recalc_2["warnings"]}

    # Explain instance property habitat_suitability & singleton seasons
    exp_inst = client.get(
        f"/api/worlds/{world_id}/explain",
        params={
            "target_kind": "instance_property",
            "instance_id": dry_fern["instance_id"],
            "field_name": "habitat_suitability",
        },
    )
    assert exp_inst.status_code == 200
    assert exp_inst.json()["producing_rule_id"] == "eco.plant_instance_check"

    exp_seasons = client.get(
        f"/api/worlds/{world_id}/explain",
        params={"target_kind": "singleton_field", "field_name": "seasons"},
    )
    assert exp_seasons.status_code == 200
    assert exp_seasons.json()["producing_rule_id"] == "astro.seasonal_cycle"

    # Unpin cell back to simulated (pinned_value = None)
    unpin_resp = client.post(
        f"/api/worlds/{world_id}/spatial/layers/soil_moisture/pin-cell",
        json={"x_m": 96.0, "y_m": 48.0, "pinned_value": None},
    )
    assert unpin_resp.status_code == 200
    exp_unpinned = client.get(
        f"/api/worlds/{world_id}/explain",
        params={
            "target_kind": "raster_point",
            "layer_id": "soil_moisture",
            "x_m": 96.0,
            "y_m": 48.0,
        },
    ).json()
    assert exp_unpinned["epistemic_state"] == "derived"
    assert exp_unpinned["pin_comparison"]["is_pinned"] is False
