"""Registry of modular Python RulePlugin implementations."""

from __future__ import annotations

from world_studio.core.errors import NotFoundError, ValidationError
from world_studio.simulation.plugin import RulePlugin


class RuleRegistry:
    """Deterministic registry mapping rule_id and produced outputs to RulePlugin instances."""

    def __init__(self) -> None:
        self._rules: dict[str, RulePlugin] = {}

    def register(self, plugin: RulePlugin) -> None:
        rid = plugin.metadata.rule_id
        if rid in self._rules:
            raise ValidationError(f"RulePlugin '{rid}' is already registered")
        self._rules[rid] = plugin

    def get(self, rule_id: str) -> RulePlugin:
        plugin = self._rules.get(rule_id)
        if plugin is None:
            raise NotFoundError(f"RulePlugin '{rule_id}' is not registered")
        return plugin

    def find(self, rule_id: str) -> RulePlugin | None:
        return self._rules.get(rule_id)

    def list_rules(self) -> list[RulePlugin]:
        return [self._rules[k] for k in sorted(self._rules)]

    def rule_ids(self) -> list[str]:
        return sorted(self._rules)

    def find_producer_for_layer(self, layer_id: str) -> RulePlugin | None:
        for plugin in self.list_rules():
            for out in plugin.metadata.outputs:
                if out.kind == "raster_layer" and out.key == layer_id:
                    return plugin
                if out.kind == "raster_layer_prefix" and layer_id.startswith(out.key):
                    return plugin
        return None

    def find_producer_for_instance_property(self, field_name: str) -> RulePlugin | None:
        for plugin in self.list_rules():
            for out in plugin.metadata.outputs:
                if out.kind == "instance_property" and (
                    out.key == field_name
                    or out.key == "*"
                    or out.key.endswith(":*")
                    or out.key.endswith(f":{field_name}")
                ):
                    return plugin
        return None

    def find_producer_for_singleton_field(self, field_name: str) -> RulePlugin | None:
        for plugin in self.list_rules():
            for out in plugin.metadata.outputs:
                if out.kind == "singleton_field" and (
                    out.key == field_name or out.key.endswith(f".{field_name}")
                ):
                    return plugin
        return None
