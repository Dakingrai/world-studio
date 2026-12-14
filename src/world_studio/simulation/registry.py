"""Registry of modular Python RulePlugin implementations with role & semantic contract checking."""

from __future__ import annotations

from world_studio.core.errors import NotFoundError, ValidationError
from world_studio.schemas_entities.semantics import (
    FIELD_SEMANTIC_CONTRACTS,
    ROLE_CONTRACTS,
    ArchetypeRole,
    FieldSemantic,
    RelationshipSemantic,
)
from world_studio.schemas_entities.units import is_canonical_si_unit
from world_studio.simulation.plugin import RulePlugin


def _validate_plugin_contracts(plugin: RulePlugin) -> None:
    meta = plugin.metadata
    rid = meta.rule_id

    for in_ref in meta.inputs:
        if in_ref.kind == "singleton_semantic":
            try:
                sem = FieldSemantic(in_ref.key)
            except ValueError as exc:
                raise ValidationError(
                    f"Rule '{rid}' declares unknown singleton_semantic '{in_ref.key}'"
                ) from exc
            sc = FIELD_SEMANTIC_CONTRACTS[sem]
            if "singleton" not in sc.allowed_kinds:
                raise ValidationError(
                    f"Rule '{rid}' input singleton_semantic '{in_ref.key}' is not a singleton semantic"
                )
        elif in_ref.kind == "instance_role":
            try:
                role = ArchetypeRole(in_ref.key)
            except ValueError as exc:
                raise ValidationError(
                    f"Rule '{rid}' declares unknown instance_role '{in_ref.key}'"
                ) from exc
            rc = ROLE_CONTRACTS[role]
            if not (rc.allowed_kinds & {"instance_only", "entity_pair"}):
                raise ValidationError(
                    f"Rule '{rid}' instance_role '{in_ref.key}' cannot produce instances"
                )
        elif in_ref.kind == "definition_role":
            try:
                role = ArchetypeRole(in_ref.key)
            except ValueError as exc:
                raise ValidationError(
                    f"Rule '{rid}' declares unknown definition_role '{in_ref.key}'"
                ) from exc
            rc = ROLE_CONTRACTS[role]
            if not (rc.allowed_kinds & {"entity_pair", "standalone_definition"}):
                raise ValidationError(
                    f"Rule '{rid}' definition_role '{in_ref.key}' does not support definitions"
                )
        elif in_ref.kind == "relationship_semantic":
            try:
                RelationshipSemantic(in_ref.key)
            except ValueError as exc:
                raise ValidationError(
                    f"Rule '{rid}' declares unknown relationship_semantic '{in_ref.key}'"
                ) from exc

    for out_ref in meta.outputs:
        if out_ref.kind in ("raster_layer", "raster_layer_prefix"):
            if out_ref.si_unit is None or not is_canonical_si_unit(out_ref.si_unit):
                raise ValidationError(
                    f"Rule '{rid}' raster output '{out_ref.key}' requires canonical si_unit, got {out_ref.si_unit!r}"
                )
        elif out_ref.kind == "singleton_semantic":
            try:
                sem = FieldSemantic(out_ref.key)
            except ValueError as exc:
                raise ValidationError(
                    f"Rule '{rid}' output declares unknown singleton_semantic '{out_ref.key}'"
                ) from exc
            sc = FIELD_SEMANTIC_CONTRACTS[sem]
            if "singleton" not in sc.allowed_kinds or out_ref.si_unit != sc.expected_si_unit:
                raise ValidationError(
                    f"Rule '{rid}' output singleton_semantic '{out_ref.key}' expects si_unit={sc.expected_si_unit!r}, "
                    f"got {out_ref.si_unit!r}"
                )
        elif out_ref.kind == "instance_property_semantic":
            try:
                sem = FieldSemantic(out_ref.key)
            except ValueError as exc:
                raise ValidationError(
                    f"Rule '{rid}' output declares unknown instance_property_semantic '{out_ref.key}'"
                ) from exc
            sc = FIELD_SEMANTIC_CONTRACTS[sem]
            if (
                "instance_fields" not in sc.allowed_placements
                or out_ref.si_unit != sc.expected_si_unit
            ):
                raise ValidationError(
                    f"Rule '{rid}' output instance_property_semantic '{out_ref.key}' expects "
                    f"instance_fields placement and si_unit={sc.expected_si_unit!r}, got {out_ref.si_unit!r}"
                )


class RuleRegistry:
    """Deterministic registry mapping rule_id and produced outputs to RulePlugin instances."""

    def __init__(self) -> None:
        self._rules: dict[str, RulePlugin] = {}

    def register(self, plugin: RulePlugin) -> None:
        rid = plugin.metadata.rule_id
        if rid in self._rules:
            raise ValidationError(f"RulePlugin '{rid}' is already registered")
        _validate_plugin_contracts(plugin)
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

    def find_producer_for_instance_semantic(self, semantic: FieldSemantic) -> RulePlugin | None:
        for plugin in self.list_rules():
            for out in plugin.metadata.outputs:
                if out.kind == "instance_property_semantic" and out.key == semantic.value:
                    return plugin
        return None

    def find_producer_for_singleton_semantic(self, semantic: FieldSemantic) -> RulePlugin | None:
        for plugin in self.list_rules():
            for out in plugin.metadata.outputs:
                if out.kind == "singleton_semantic" and out.key == semantic.value:
                    return plugin
        return None
