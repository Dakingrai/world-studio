"""Built-in Milestone 2 First Causal Slice rule plugins."""

from __future__ import annotations

from world_studio.simulation.registry import RuleRegistry
from world_studio.simulation.rules.growing_season import GrowingSeasonRule
from world_studio.simulation.rules.plant_instance_check import PlantInstanceCheckRule
from world_studio.simulation.rules.soil_moisture import SoilMoistureRule
from world_studio.simulation.rules.species_suitability import SpeciesSuitabilityRule


def build_default_rule_registry() -> RuleRegistry:
    """Create a RuleRegistry populated with the Milestone 2 First Causal Slice rules."""
    reg = RuleRegistry()
    reg.register(SoilMoistureRule())
    reg.register(GrowingSeasonRule())
    reg.register(SpeciesSuitabilityRule())
    reg.register(PlantInstanceCheckRule())
    return reg


__all__ = [
    "GrowingSeasonRule",
    "PlantInstanceCheckRule",
    "SoilMoistureRule",
    "SpeciesSuitabilityRule",
    "build_default_rule_registry",
]
