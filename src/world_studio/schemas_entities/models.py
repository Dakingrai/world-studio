"""Pydantic v2 domain models for Worlds, Registered Archetypes, Definitions, Instances, Notes, and Snapshots."""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    model_validator,
)

from world_studio.core.types import GeometryType, PlanarGeometry, ProvenanceValue
from world_studio.schemas_entities.semantics import (
    FIELD_SEMANTIC_CONTRACTS,
    ROLE_CONTRACTS,
    ArchetypeRole,
    FieldSemantic,
    RelationshipSemantic,
)
from world_studio.schemas_entities.units import is_canonical_si_unit, is_compatible_unit


class ArchetypeKind(StrEnum):
    ENTITY_PAIR = "entity_pair"
    STANDALONE_DEFINITION = "standalone_definition"
    INSTANCE_ONLY = "instance_only"
    SINGLETON = "singleton"


class FieldType(StrEnum):
    FLOAT = "float"
    INT = "int"
    STRING = "string"
    BOOL = "bool"
    ENUM = "enum"
    RANGE_FLOAT = "range_float"
    SEASON_LIST = "season_list"
    JSON = "json"


class FieldSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    label: str
    field_type: FieldType
    si_unit: str | None = None
    display_unit: str | None = None
    min_value: float | None = None
    max_value: float | None = None
    enum_values: list[str] | None = None
    semantics: FieldSemantic | None = None
    derived_by_rule: str | None = None
    required: bool = False
    description: str = ""

    @model_validator(mode="after")
    def _validate_field_spec(self) -> FieldSpec:
        if self.si_unit is not None and not is_canonical_si_unit(self.si_unit):
            raise ValueError(
                f"Field '{self.name}' si_unit '{self.si_unit}' is not a canonical SI unit"
            )
        if self.display_unit is not None:
            if self.si_unit is None:
                raise ValueError(f"Field '{self.name}' specifies display_unit without si_unit")
            if not is_compatible_unit(self.display_unit, self.si_unit):
                raise ValueError(
                    f"Field '{self.name}' display_unit '{self.display_unit}' is incompatible with '{self.si_unit}'"
                )
        if (
            self.min_value is not None
            and self.max_value is not None
            and self.min_value > self.max_value
        ):
            raise ValueError(
                f"Field '{self.name}' min_value ({self.min_value}) > max_value ({self.max_value})"
            )
        if self.field_type == FieldType.ENUM and not self.enum_values:
            raise ValueError(f"Enum field '{self.name}' must provide non-empty enum_values")
        if self.semantics is not None:
            contract = FIELD_SEMANTIC_CONTRACTS[self.semantics]
            if self.field_type.value not in contract.expected_field_types:
                allowed_ft = sorted(contract.expected_field_types)
                raise ValueError(
                    f"Field '{self.name}' with semantics='{self.semantics.value}' must have "
                    f"field_type in {allowed_ft}, got '{self.field_type.value}'"
                )
            if self.si_unit != contract.expected_si_unit:
                raise ValueError(
                    f"Field '{self.name}' with semantics='{self.semantics.value}' must have "
                    f"si_unit={contract.expected_si_unit!r}, got {self.si_unit!r}"
                )
            if contract.requires_derived and not self.derived_by_rule:
                raise ValueError(
                    f"Field '{self.name}' with semantics='{self.semantics.value}' must declare derived_by_rule"
                )
        return self


class SpatialGeometrySpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    allowed_geometry_types: list[GeometryType] = Field(default_factory=list)
    geometry_required: bool = False

    @model_validator(mode="after")
    def _validate_geom_spec(self) -> SpatialGeometrySpec:
        if self.geometry_required and not self.allowed_geometry_types:
            raise ValueError("geometry_required=True requires at least one allowed_geometry_type")
        return self


class RelationshipSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(pattern=r"^[a-z][a-z0-9_:-]*$")
    semantics: RelationshipSemantic | None = None
    description: str = ""


class ArchetypeSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    archetype_id: str = Field(pattern=r"^[a-z][a-z0-9_-]*$")
    kind: ArchetypeKind
    display_name: str
    description: str = ""
    roles: list[ArchetypeRole] = Field(default_factory=list)
    definition_fields: list[FieldSpec] = Field(default_factory=list)
    instance_fields: list[FieldSpec] = Field(default_factory=list)
    relationships: list[RelationshipSpec] = Field(default_factory=list)
    allowed_relationships: list[str] = Field(default_factory=list)
    geometry: SpatialGeometrySpec = Field(default_factory=SpatialGeometrySpec)

    def declared_outgoing_relationship_names(self) -> set[str] | None:
        """Return explicit outgoing relationship allowlist if declared, or None when open."""
        if not self.relationships and not self.allowed_relationships:
            return None
        return {r.name for r in self.relationships} | set(self.allowed_relationships)

    def relationship_semantic_for(self, rel_type: str) -> RelationshipSemantic | None:
        """Resolve declared RelationshipSemantic for rel_type with zero string name-guessing."""
        for r in self.relationships:
            if r.name == rel_type:
                return r.semantics
        return None

    @model_validator(mode="after")
    def _validate_kind_constraints(self) -> ArchetypeSpec:
        def_names = [f.name for f in self.definition_fields]
        inst_names = [f.name for f in self.instance_fields]
        if len(def_names) != len(set(def_names)):
            raise ValueError(f"Duplicate definition_fields in archetype '{self.archetype_id}'")
        if len(inst_names) != len(set(inst_names)):
            raise ValueError(f"Duplicate instance_fields in archetype '{self.archetype_id}'")

        if (
            self.kind in (ArchetypeKind.INSTANCE_ONLY, ArchetypeKind.SINGLETON)
            and self.definition_fields
        ):
            raise ValueError(
                f"Archetype '{self.archetype_id}' of kind '{self.kind}' cannot have definition_fields"
            )
        if self.kind == ArchetypeKind.STANDALONE_DEFINITION and (
            self.instance_fields or self.geometry.allowed_geometry_types
        ):
            raise ValueError(
                f"Archetype '{self.archetype_id}' of kind 'standalone_definition' cannot have instance_fields or geometry"
            )
        if self.kind == ArchetypeKind.SINGLETON and self.geometry.allowed_geometry_types:
            raise ValueError(
                f"Singleton archetype '{self.archetype_id}' cannot declare spatial geometry"
            )

        if len(self.roles) != len(set(self.roles)):
            raise ValueError(f"Duplicate roles in archetype '{self.archetype_id}'")

        rel_names = [r.name for r in self.relationships]
        if len(rel_names) != len(set(rel_names)):
            raise ValueError(f"Duplicate relationships in archetype '{self.archetype_id}'")

        def_sems = [f.semantics for f in self.definition_fields if f.semantics is not None]
        inst_sems = [f.semantics for f in self.instance_fields if f.semantics is not None]
        if len(def_sems) != len(set(def_sems)):
            raise ValueError(
                f"Duplicate field semantics in definition_fields of '{self.archetype_id}'"
            )
        if len(inst_sems) != len(set(inst_sems)):
            raise ValueError(
                f"Duplicate field semantics in instance_fields of '{self.archetype_id}'"
            )
        overlap_sems = set(def_sems) & set(inst_sems)
        if overlap_sems:
            raise ValueError(
                f"Archetype '{self.archetype_id}' cannot declare the same semantic in both "
                f"definition_fields and instance_fields: {sorted(s.value for s in overlap_sems)}"
            )
        if (
            FieldSemantic.HABITAT_GROWING_DAYS_RANGE in def_sems
            and FieldSemantic.HABITAT_GROWING_DAYS_MIN in def_sems
        ):
            raise ValueError(
                f"Archetype '{self.archetype_id}' cannot declare both habitat_growing_days_range and habitat_growing_days_min"
            )

        role_set = set(self.roles)
        for role in self.roles:
            rc = ROLE_CONTRACTS[role]
            if self.kind.value not in rc.allowed_kinds:
                raise ValueError(
                    f"Role '{role.value}' is not allowed on archetype kind '{self.kind.value}'"
                )
            if rc.requires_geometry and not self.geometry.allowed_geometry_types:
                raise ValueError(
                    f"Archetype '{self.archetype_id}' with role '{role.value}' must allow planar geometry"
                )
            if rc.required_any_definition_semantics and not (
                set(def_sems) & rc.required_any_definition_semantics
            ):
                req_names = sorted(s.value for s in rc.required_any_definition_semantics)
                raise ValueError(
                    f"Archetype '{self.archetype_id}' with role '{role.value}' must declare at least "
                    f"one definition_fields semantic in {req_names}"
                )

        for placement_name, field_list in (
            ("definition_fields", self.definition_fields),
            ("instance_fields", self.instance_fields),
        ):
            for f in field_list:
                if f.semantics is not None:
                    sc = FIELD_SEMANTIC_CONTRACTS[f.semantics]
                    if placement_name not in sc.allowed_placements:
                        allowed_pl = sorted(sc.allowed_placements)
                        raise ValueError(
                            f"Field '{f.name}' semantics='{f.semantics.value}' must be placed in "
                            f"{allowed_pl}, not '{placement_name}'"
                        )
                    if self.kind.value not in sc.allowed_kinds:
                        raise ValueError(
                            f"Field '{f.name}' semantics='{f.semantics.value}' is not valid on "
                            f"archetype kind '{self.kind.value}'"
                        )
                    if sc.required_roles and not (role_set & sc.required_roles):
                        req_r = sorted(r.value for r in sc.required_roles)
                        raise ValueError(
                            f"Field '{f.name}' semantics='{f.semantics.value}' requires archetype "
                            f"role in {req_r}"
                        )
                if f.derived_by_rule == "astro.seasonal_cycle":
                    if (
                        self.kind != ArchetypeKind.SINGLETON
                        or f.semantics != FieldSemantic.SEASONS
                    ):
                        raise ValueError(
                            f"Field '{f.name}' derived_by_rule='astro.seasonal_cycle' must be on a "
                            f"singleton archetype with semantics='seasons'"
                        )
                    required_astro = {
                        FieldSemantic.DAYS_PER_YEAR,
                        FieldSemantic.AXIAL_TILT,
                        FieldSemantic.REFERENCE_LATITUDE,
                    }
                    missing_astro = sorted(s.value for s in (required_astro - set(inst_sems)))
                    if missing_astro:
                        raise ValueError(
                            f"Singleton '{self.archetype_id}' deriving seasons via astro.seasonal_cycle "
                            f"must also declare semantics: {missing_astro}"
                        )
        return self


class RegisteredArchetype(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    world_id: str
    archetype_id: str
    archetype_version: int = Field(ge=1)
    spec: ArchetypeSpec
    spec_sha256: str
    source_filename: str | None = None
    registered_event_seq: int
    registered_at: str


class WorldRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    world_id: str
    name: str
    description: str = ""
    schema_format_version: int = 1
    chunk_size_m: float = 256.0
    prng_seed: int
    parent_world_id: str | None = None
    branched_from_event_seq: int | None = None
    branched_from_snapshot_id: str | None = None
    created_at: str
    updated_at: str


class DefinitionRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    world_id: str
    definition_id: str
    definition_version: int = Field(ge=1)
    archetype_id: str
    archetype_version: int = Field(ge=1)
    name: str
    slug: str
    properties: dict[str, ProvenanceValue]
    created_event_seq: int
    created_at: str


class DefinitionStatusRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    world_id: str
    definition_id: str
    definition_version: int = Field(ge=1)
    is_archived: bool = False
    is_retracted: bool = False
    updated_event_seq: int
    updated_at: str


class InstanceRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    world_id: str
    instance_id: str
    archetype_id: str
    archetype_version: int = Field(ge=1)
    definition_id: str | None = None
    definition_version: int | None = None
    is_singleton: bool = False
    name: str
    properties: dict[str, ProvenanceValue]
    geometry: PlanarGeometry | None = None
    is_deleted: bool = False
    created_event_seq: int
    updated_event_seq: int


class RelationshipRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    world_id: str
    relationship_id: str
    rel_type: str
    source_kind: Literal["world", "definition", "instance", "rule"]
    source_id: str
    target_kind: Literal["world", "definition", "instance", "rule"]
    target_id: str
    properties: dict[str, Any] = Field(default_factory=dict)
    is_deleted: bool = False
    created_event_seq: int
    updated_event_seq: int


class NoteAttachment(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    target_kind: Literal["world", "definition", "instance", "rule", "archetype"]
    target_id: str


class NoteRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    world_id: str
    note_id: str
    title: str
    body_md: str = ""
    tags: list[str] = Field(default_factory=list)
    attachments: list[NoteAttachment] = Field(default_factory=list)
    is_deleted: bool = False
    created_event_seq: int
    updated_event_seq: int


class RasterLayerRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    world_id: str
    layer_id: str
    name: str
    kind: Literal["authored", "derived"]
    cell_size_m: float
    si_unit: str
    value_min: float | None = None
    value_max: float | None = None
    producing_rule_id: str | None = None
    producing_rule_version: str | None = None
    target_definition_id: str | None = None
    target_definition_version: int | None = None
    created_event_seq: int


RuleParameterValue = StrictBool | StrictInt | StrictFloat | StrictStr


class RuleParameterType(StrEnum):
    FLOAT = "float"
    INT = "int"
    BOOL = "bool"
    ENUM = "enum"


class RuleParameterSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    label: str
    param_type: RuleParameterType = RuleParameterType.FLOAT
    default: bool | int | float | str
    si_unit: str | None = None
    display_unit: str | None = None
    min_value: float | None = None
    max_value: float | None = None
    enum_values: list[str] | None = None
    description: str = ""

    @model_validator(mode="after")
    def _validate_param_spec(self) -> RuleParameterSpec:
        if self.si_unit is not None:
            if self.param_type in (RuleParameterType.BOOL, RuleParameterType.ENUM):
                raise ValueError(
                    f"Rule parameter '{self.name}' of type '{self.param_type}' cannot declare si_unit"
                )
            if not is_canonical_si_unit(self.si_unit):
                raise ValueError(
                    f"Rule parameter '{self.name}' si_unit '{self.si_unit}' is not a canonical SI unit"
                )
        if self.display_unit is not None and (
            self.si_unit is None or not is_compatible_unit(self.display_unit, self.si_unit)
        ):
            raise ValueError(
                f"Rule parameter '{self.name}' display_unit '{self.display_unit}' is incompatible with '{self.si_unit}'"
            )
        if (
            self.min_value is not None
            and self.max_value is not None
            and self.min_value > self.max_value
        ):
            raise ValueError(f"Rule parameter '{self.name}' min_value > max_value")

        if self.param_type == RuleParameterType.BOOL:
            if not isinstance(self.default, bool):
                raise ValueError(f"Bool parameter '{self.name}' default must be bool")
        elif self.param_type == RuleParameterType.INT:
            if isinstance(self.default, bool) or not isinstance(self.default, int):
                raise ValueError(f"Int parameter '{self.name}' default must be int")
            if self.min_value is not None and self.default < self.min_value:
                raise ValueError(f"Parameter '{self.name}' default below min_value")
            if self.max_value is not None and self.default > self.max_value:
                raise ValueError(f"Parameter '{self.name}' default above max_value")
        elif self.param_type == RuleParameterType.FLOAT:
            if isinstance(self.default, bool) or not isinstance(self.default, (int, float)):
                raise ValueError(f"Float parameter '{self.name}' default must be numeric")
            fdef = float(self.default)
            if self.min_value is not None and fdef < self.min_value:
                raise ValueError(f"Parameter '{self.name}' default below min_value")
            if self.max_value is not None and fdef > self.max_value:
                raise ValueError(f"Parameter '{self.name}' default above max_value")
        elif self.param_type == RuleParameterType.ENUM:
            if not self.enum_values:
                raise ValueError(f"Enum parameter '{self.name}' requires non-empty enum_values")
            if not isinstance(self.default, str) or self.default not in self.enum_values:
                raise ValueError(
                    f"Enum parameter '{self.name}' default {self.default!r} not in {self.enum_values}"
                )
        return self


class RuleConfigRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    world_id: str
    rule_id: str
    rule_version: str
    enabled: bool = True
    parameters: dict[str, RuleParameterValue] = Field(default_factory=dict)
    updated_event_seq: int


EMPTY_EVENT_CHAIN_SHA256 = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"


class UndoStateRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    world_id: str
    undo_stack: list[int] = Field(default_factory=list)
    redo_stack: list[int] = Field(default_factory=list)
    last_event_seq: int = 0
    event_chain_sha256: str = EMPTY_EVENT_CHAIN_SHA256


class SnapshotRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    world_id: str
    snapshot_id: str
    label: str
    description: str = ""
    event_seq: int
    world_tick: int
    is_auto: bool = False
    season_key: str | None = None
    canonical_root_sha256: str
    state_bundle: dict[str, Any]
    created_at: str


class RuleExecutionSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    rule_id: str
    rule_version: str
    params_sha256: str
    prng_seed: int
    external_inputs: list[dict[str, Any]] = Field(default_factory=list)


class EventRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    world_id: str
    seq: int = Field(ge=1)
    event_id: str
    command_type: str
    actor_kind: Literal["author", "simulation", "system"]
    simulation_mode: Literal["stateless_derived", "stateful_tick"] | None = None
    world_tick: int = Field(ge=0)
    created_at: str
    undoable: bool
    reverts_seq: int | None = None
    reapplies_seq: int | None = None
    affected_targets: list[str] = Field(default_factory=list)
    forward_payload: dict[str, Any]
    inverse_payload: dict[str, Any] | None = None
    rule_snapshot: RuleExecutionSnapshot | None = None
    event_sha256: str
