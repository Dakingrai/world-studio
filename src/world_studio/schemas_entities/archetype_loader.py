"""Declarative YAML/JSON Archetype loader, validator, and canonical SHA-256 hasher."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError as PydanticValidationError

from world_studio.core.errors import ValidationError
from world_studio.core.types import canonical_json_bytes
from world_studio.schemas_entities.models import ArchetypeSpec


def parse_archetype_yaml(yaml_content: str) -> tuple[ArchetypeSpec, dict[str, Any], str]:
    """Parse and validate an Archetype YAML/JSON string.

    Returns (validated_spec, canonical_spec_dict, spec_sha256).
    """
    if not yaml_content or not yaml_content.strip():
        raise ValidationError("Archetype YAML content cannot be empty")
    try:
        loaded = yaml.safe_load(yaml_content)
    except yaml.YAMLError as exc:
        raise ValidationError(f"Invalid YAML syntax in archetype specification: {exc}") from exc

    if not isinstance(loaded, dict):
        raise ValidationError("Archetype YAML root must be a mapping/object")

    try:
        spec = ArchetypeSpec.model_validate(loaded)
    except PydanticValidationError as exc:
        raise ValidationError(f"Archetype schema validation failed: {exc}") from exc

    spec_dict = spec.model_dump(mode="json")
    spec_sha256 = hashlib.sha256(canonical_json_bytes(spec_dict)).hexdigest()
    return spec, spec_dict, spec_sha256


def load_archetype_from_file(path: str | Path) -> tuple[ArchetypeSpec, dict[str, Any], str, str]:
    """Read an external YAML/JSON file once at registration time."""
    file_path = Path(path)
    if not file_path.is_file():
        raise ValidationError(f"Archetype YAML file not found: {file_path}")
    content = file_path.read_text(encoding="utf-8")
    spec, spec_dict, sha = parse_archetype_yaml(content)
    return spec, spec_dict, sha, file_path.name
