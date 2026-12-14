"""Unit tests for EpistemicState, ProvenanceValue, and canonical value invariants."""

from __future__ import annotations

import math

import pytest
from pydantic import ValidationError as PydanticValidationError

from world_studio.core.types import EpistemicState, ProvenanceValue, normalize_utc_iso


def test_unknown_provenance_requires_none_value() -> None:
    pv = ProvenanceValue.unknown(si_unit="m")
    assert pv.epistemic_state == EpistemicState.UNKNOWN
    assert pv.value is None
    assert pv.si_unit == "m"

    with pytest.raises(PydanticValidationError):
        ProvenanceValue(value=0.0, si_unit="m", epistemic_state=EpistemicState.UNKNOWN)


def test_non_unknown_provenance_requires_value() -> None:
    for state in (
        EpistemicState.AUTHORED,
        EpistemicState.SIMULATED,
        EpistemicState.DERIVED,
        EpistemicState.CONSTRAINED,
        EpistemicState.PINNED,
    ):
        with pytest.raises(PydanticValidationError):
            ProvenanceValue(value=None, epistemic_state=state)


def test_rejects_nan_and_infinity_recursively() -> None:
    for bad in (math.nan, math.inf, -math.inf):
        with pytest.raises(PydanticValidationError):
            ProvenanceValue.authored(bad, si_unit="K")
        with pytest.raises(PydanticValidationError):
            ProvenanceValue.authored({"min": 0.0, "max": bad}, si_unit="m")
        with pytest.raises(PydanticValidationError):
            ProvenanceValue.pinned(10.0, simulated_value=[1.0, bad], si_unit="m")


def test_normalizes_negative_zero_recursively() -> None:
    pv = ProvenanceValue.authored(-0.0, si_unit="m")
    assert pv.value == 0.0
    assert math.copysign(1.0, float(pv.value)) == 1.0  # strictly +0.0

    nested = ProvenanceValue.authored({"min": -0.0, "offsets": [-0.0, 2.5]}, si_unit="m")
    assert math.copysign(1.0, nested.value["min"]) == 1.0
    assert math.copysign(1.0, nested.value["offsets"][0]) == 1.0


def test_pin_and_unpin_preserve_simulated_value() -> None:
    derived = ProvenanceValue.derived(
        0.42,
        producing_rule_id="env.soil_moisture",
        producing_rule_version="1.0.0",
        si_unit="1",
    )
    pinned = derived.pin(0.75)
    assert pinned.epistemic_state == EpistemicState.PINNED
    assert pinned.value == 0.75
    assert pinned.simulated_value == 0.42
    assert pinned.producing_rule_id == "env.soil_moisture"

    # Re-pinning preserves original simulated_value
    repinned = pinned.pin(0.80)
    assert repinned.value == 0.80
    assert repinned.simulated_value == 0.42

    # Unpinning restores DERIVED state and simulated value
    unpinned = repinned.unpin()
    assert unpinned.epistemic_state == EpistemicState.DERIVED
    assert unpinned.value == 0.42
    assert unpinned.simulated_value is None

    # Unpinning a pin that had no underlying simulation reverts to UNKNOWN
    manual_pin = ProvenanceValue.unknown(si_unit="1").pin(0.5)
    assert manual_pin.epistemic_state == EpistemicState.PINNED
    assert manual_pin.simulated_value is None
    reverted = manual_pin.unpin()
    assert reverted.epistemic_state == EpistemicState.UNKNOWN
    assert reverted.value is None

    # Pinning and unpinning a stateful SIMULATED property preserves and restores SIMULATED
    sim = ProvenanceValue.simulated(
        16.5,
        producing_rule_id="bio.aging_and_spoilage",
        producing_rule_version="1.0.0",
        si_unit="yr",
    )
    assert sim.epistemic_state == EpistemicState.SIMULATED
    sim_pinned = sim.pin(18.0)
    assert sim_pinned.epistemic_state == EpistemicState.PINNED
    assert sim_pinned.value == 18.0
    assert sim_pinned.simulated_value == 16.5
    sim_unpinned = sim_pinned.unpin(restore_state=EpistemicState.SIMULATED)
    assert sim_unpinned.epistemic_state == EpistemicState.SIMULATED
    assert sim_unpinned.value == 16.5
    assert sim_unpinned.producing_rule_id == "bio.aging_and_spoilage"


def test_normalize_utc_iso_formats_to_z_microseconds() -> None:
    assert normalize_utc_iso("2026-12-13T18:20:00Z") == "2026-12-13T18:20:00.000000Z"
    assert normalize_utc_iso("2026-12-13T13:20:00-05:00") == "2026-12-13T18:20:00.000000Z"
