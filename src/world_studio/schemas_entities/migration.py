"""Same-archetype-schema Definition version migration validation (Milestone 1a scope)."""

from __future__ import annotations

from world_studio.core.errors import SchemaMigrationUnsupportedError, ValidationError
from world_studio.schemas_entities.models import DefinitionRecord, InstanceRecord


def validate_same_schema_instance_migration(
    instance: InstanceRecord,
    source_def: DefinitionRecord,
    target_def: DefinitionRecord,
) -> None:
    """Verify M1a migration scope: same definition_id, different version, identical archetype_version."""
    if instance.definition_id is None or instance.definition_version is None:
        raise ValidationError(
            f"Instance '{instance.instance_id}' is not bound to a catalog Definition"
        )
    if source_def.definition_id != target_def.definition_id:
        raise ValidationError(
            f"Cannot migrate instance across distinct definitions "
            f"('{source_def.definition_id}' -> '{target_def.definition_id}')"
        )
    if source_def.definition_version == target_def.definition_version:
        raise ValidationError(
            f"Instance '{instance.instance_id}' is already on version v{target_def.definition_version}"
        )
    if (
        source_def.archetype_id != target_def.archetype_id
        or source_def.archetype_version != target_def.archetype_version
    ):
        raise SchemaMigrationUnsupportedError(
            f"Cross-archetype-version migration ({source_def.archetype_id}@v{source_def.archetype_version} "
            f"-> {target_def.archetype_id}@v{target_def.archetype_version}) is deferred past Milestone 1a"
        )
