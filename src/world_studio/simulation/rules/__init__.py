"""Built-in Milestone 2 & Milestone 3 rule plugins (stateless derived + stateful mechanisms)."""

from __future__ import annotations

from world_studio.simulation.registry import RuleRegistry
from world_studio.simulation.rules.aging_and_spoilage import AgingAndSpoilageRule
from world_studio.simulation.rules.growing_season import GrowingSeasonRule
from world_studio.simulation.rules.harvest_and_sustenance import EatRule, HarvestRule
from world_studio.simulation.rules.plant_growth import PlantGrowthRule
from world_studio.simulation.rules.plant_instance_check import PlantInstanceCheckRule
from world_studio.simulation.rules.soil_moisture import SoilMoistureRule
from world_studio.simulation.rules.species_suitability import SpeciesSuitabilityRule


def build_default_rule_registry() -> RuleRegistry:
    """Create a RuleRegistry populated with the built-in environmental, natural-process, and actor rules."""
    reg = RuleRegistry()
    # Stateless derived environmental & ecological rules
    reg.register(SoilMoistureRule())
    reg.register(GrowingSeasonRule())
    reg.register(SpeciesSuitabilityRule())
    reg.register(PlantInstanceCheckRule())
    # Stateful natural processes (no actor)
    reg.register(PlantGrowthRule())
    reg.register(AgingAndSpoilageRule())
    # Stateful actor-driven resource transfers
    reg.register(HarvestRule())
    reg.register(EatRule())
    return reg


__all__ = [
    "AgingAndSpoilageRule",
    "EatRule",
    "GrowingSeasonRule",
    "HarvestRule",
    "PlantGrowthRule",
    "PlantInstanceCheckRule",
    "SoilMoistureRule",
    "SpeciesSuitabilityRule",
    "build_default_rule_registry",
]
