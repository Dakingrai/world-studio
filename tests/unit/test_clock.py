"""Unit tests for WorldClock, custom non-Earth calendars, season derivation, and PRNG seeding."""

from __future__ import annotations

import pytest

from world_studio.core.clock import (
    WorldClockState,
    derive_seasons_from_astronomy,
    derive_substream_seed,
    resolve_calendar_readout,
    validate_season_list,
)
from world_studio.core.errors import ValidationError
from world_studio.core.types import EpistemicState, ProvenanceValue


def test_default_world_clock_tick_is_one_standard_day() -> None:
    clock = WorldClockState(world_id="w_default_day", prng_seed=7)
    assert clock.seconds_per_tick == pytest.approx(86400.0)


def test_calendar_readout_is_unknown_when_fundamentals_unauthored() -> None:
    clock = WorldClockState(
        world_id="w_test",
        current_tick=50,
        seconds_per_tick=1800.0,
        is_paused=True,
        prng_seed=12345,
    )
    readout = resolve_calendar_readout(clock, calendar_properties={})
    assert readout.elapsed_seconds == 90000.0
    assert readout.epistemic_state == EpistemicState.UNKNOWN
    assert readout.year is None
    assert readout.day_of_year is None
    assert readout.active_season_id is None


def test_custom_non_earth_calendar_tick_mapping() -> None:
    # 20-hour day (72,000 s), 300-day year, 3 seasons of 100 days each
    seasons = [
        {"season_id": "thaw", "name": "Thaw", "start_day_of_year": 0.0, "duration_days": 100.0},
        {"season_id": "bloom", "name": "Bloom", "start_day_of_year": 100.0, "duration_days": 100.0},
        {"season_id": "frost", "name": "Frost", "start_day_of_year": 200.0, "duration_days": 100.0},
    ]
    props = {
        "day_length_seconds": ProvenanceValue.authored(72000.0, si_unit="s"),
        "days_per_year": ProvenanceValue.authored(300.0, si_unit="day"),
        "seasons": ProvenanceValue.authored(seasons),
    }
    # 1 year (300 days) + 125.5 days = 425.5 days = 425.5 * 72,000s = 30,636,000s
    # With 3600s/tick -> tick = 8510
    clock = WorldClockState(
        world_id="w_test",
        current_tick=8510,
        seconds_per_tick=3600.0,
        is_paused=True,
        prng_seed=99,
    )
    readout = resolve_calendar_readout(clock, calendar_properties=props)
    assert readout.epistemic_state == EpistemicState.DERIVED
    assert readout.year == 1
    assert readout.day_of_year == 125
    assert readout.time_of_day_s == pytest.approx(36000.0)
    assert readout.active_season_id == "bloom"


def test_derive_seasons_from_astronomy_northern_vs_southern_and_zero_tilt() -> None:
    north = derive_seasons_from_astronomy(
        days_per_year=400.0, axial_tilt_deg=24.0, reference_latitude_deg=45.0
    )
    assert len(north) == 4
    validate_season_list(north, days_per_year=400.0)
    north_by_id = {s["season_id"]: s for s in north}
    assert north_by_id["summer"]["temp_offset_factor"] > 0
    assert north_by_id["winter"]["temp_offset_factor"] < 0

    # Southern hemisphere flips warm/cold timing relative to orbital day 0
    south = derive_seasons_from_astronomy(
        days_per_year=400.0, axial_tilt_deg=24.0, reference_latitude_deg=-45.0
    )
    validate_season_list(south, days_per_year=400.0)
    assert south[0]["season_id"] != north[0]["season_id"]

    # Zero axial tilt produces a single uniform aseasonal year
    aseasonal = derive_seasons_from_astronomy(
        days_per_year=360.0, axial_tilt_deg=0.0, reference_latitude_deg=30.0
    )
    assert len(aseasonal) == 1
    assert aseasonal[0]["duration_days"] == 360.0


def test_validate_season_list_rejects_gaps_or_mismatched_total() -> None:
    bad_seasons = [
        {"season_id": "s1", "name": "S1", "start_day_of_year": 0.0, "duration_days": 100.0},
        {"season_id": "s2", "name": "S2", "start_day_of_year": 120.0, "duration_days": 180.0},
    ]
    with pytest.raises(ValidationError):
        validate_season_list(bad_seasons, days_per_year=300.0)


def test_deterministic_prng_substream_seeding() -> None:
    s1 = derive_substream_seed(42, "env.soil_moisture@1.0.0", tick=10, coords=(-1, 2))
    s2 = derive_substream_seed(42, "env.soil_moisture@1.0.0", tick=10, coords=(-1, 2))
    s3 = derive_substream_seed(42, "env.soil_moisture@1.0.0", tick=10, coords=(0, 2))
    assert s1 == s2
    assert s1 != s3
    assert 0 <= s1 < (1 << 63)
