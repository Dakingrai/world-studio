"""Pydantic v2 command models and execution result envelope for the Single Command Layer."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from world_studio.core.types import PlanarGeometry, ProvenanceValue
from world_studio.schemas_entities.models import (
    NoteAttachment,
    RuleExecutionSnapshot,
    RuleParameterSpec,
)


class BaseCommand(BaseModel):
    """Base envelope for all atomic World Studio commands."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    command_type: str
    actor_kind: Literal["author", "simulation", "system"] = "author"


class CommandResult(BaseModel):
    """Returned after an atomic command + event transaction commits."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    world_id: str
    event_seq: int
    event_id: str
    command_type: str
    data: dict[str, Any] = Field(default_factory=dict)


# ============================================================================
# WORLD & CLOCK COMMANDS
# ============================================================================
class CreateWorldCommand(BaseCommand):
    command_type: str = "CreateWorld"
    world_id: str | None = None
    name: str = Field(min_length=1)
    description: str = ""
    chunk_size_m: float = 256.0
    prng_seed: int = 1
    seconds_per_tick: float = Field(default=86400.0, gt=0.0)


class StepClockCommand(BaseCommand):
    command_type: str = "StepClock"
    world_id: str
    ticks: int = Field(default=1, ge=1)


class ConfigureClockCommand(BaseCommand):
    command_type: str = "ConfigureClock"
    world_id: str
    seconds_per_tick: float | None = Field(default=None, gt=0.0)
    is_paused: bool | None = None
    auto_snapshot_interval_ticks: int | None = Field(default=None, ge=1)
    clear_auto_snapshot_interval: bool = False
    auto_snapshot_keep_recent: int | None = Field(default=None, ge=1)
    auto_snapshot_keep_one_per_season: bool | None = None


# ============================================================================
# ARCHETYPE & DEFINITION COMMANDS
# ============================================================================
class RegisterArchetypeCommand(BaseCommand):
    command_type: str = "RegisterArchetype"
    world_id: str
    yaml_content: str | None = None
    yaml_path: str | None = None
    source_filename: str | None = None


class CreateDefinitionCommand(BaseCommand):
    command_type: str = "CreateDefinition"
    world_id: str
    definition_id: str | None = None
    archetype_id: str
    archetype_version: int | None = None
    name: str = Field(min_length=1)
    slug: str | None = None
    properties: dict[str, ProvenanceValue | Any] = Field(default_factory=dict)


class UpdateDefinitionCommand(BaseCommand):
    """Creates immutable definition_version + 1 without mutating existing instances."""

    command_type: str = "UpdateDefinition"
    world_id: str
    definition_id: str
    archetype_version: int | None = None
    name: str | None = None
    slug: str | None = None
    properties: dict[str, ProvenanceValue | Any] = Field(default_factory=dict)


class SetDefinitionArchivalCommand(BaseCommand):
    """Mutates definition_status.is_archived without touching immutable definitions."""

    command_type: str = "SetDefinitionArchival"
    world_id: str
    definition_id: str
    definition_version: int = Field(ge=1)
    is_archived: bool


# ============================================================================
# INSTANCE, SINGLETON FUNDAMENTALS, MIGRATION, PINNING & GEOMETRY COMMANDS
# ============================================================================
class UpsertSingletonInstanceCommand(BaseCommand):
    """Create or update a world-scoped singleton instance (e.g. calendar or climate fundamentals)."""

    command_type: str = "UpsertSingletonInstance"
    world_id: str
    archetype_id: str
    archetype_version: int | None = None
    name: str | None = None
    properties: dict[str, ProvenanceValue | Any] = Field(default_factory=dict)


class CreateInstanceCommand(BaseCommand):
    command_type: str = "CreateInstance"
    world_id: str
    instance_id: str | None = None
    archetype_id: str | None = None
    archetype_version: int | None = None
    definition_id: str | None = None
    definition_version: int | None = None
    name: str = Field(min_length=1)
    properties: dict[str, ProvenanceValue | Any] = Field(default_factory=dict)
    geometry: PlanarGeometry | None = None


class UpdateInstanceCommand(BaseCommand):
    command_type: str = "UpdateInstance"
    world_id: str
    instance_id: str
    name: str | None = None
    properties: dict[str, ProvenanceValue | Any] | None = None
    geometry: PlanarGeometry | None = None
    clear_geometry: bool = False


class DeleteInstanceCommand(BaseCommand):
    command_type: str = "DeleteInstance"
    world_id: str
    instance_id: str


class MigrateInstanceDefinitionCommand(BaseCommand):
    """Scoped M1a migration: upgrades an instance between versions of the SAME definition & archetype schema."""

    command_type: str = "MigrateInstanceDefinition"
    world_id: str
    instance_id: str
    target_definition_version: int = Field(ge=1)


class PinInstancePropertyCommand(BaseCommand):
    command_type: str = "PinInstanceProperty"
    world_id: str
    instance_id: str
    field_name: str
    pinned_value: Any
    input_unit: str | None = None


class UnpinInstancePropertyCommand(BaseCommand):
    command_type: str = "UnpinInstanceProperty"
    world_id: str
    instance_id: str
    field_name: str


class SetDerivedInstancePropertyCommand(BaseCommand):
    """Updates a derived property on an instance or singleton (preserving any active author pin!)."""

    command_type: str = "SetDerivedInstanceProperty"
    actor_kind: Literal["author", "simulation", "system"] = "simulation"
    world_id: str
    instance_id: str
    field_name: str
    derived_value: Any
    producing_rule_id: str
    producing_rule_version: str


# ============================================================================
# RELATIONSHIPS & NOTES COMMANDS
# ============================================================================
class CreateRelationshipCommand(BaseCommand):
    command_type: str = "CreateRelationship"
    world_id: str
    relationship_id: str | None = None
    rel_type: str = Field(min_length=1)
    source_kind: Literal["world", "definition", "instance", "rule"]
    source_id: str
    target_kind: Literal["world", "definition", "instance", "rule"]
    target_id: str
    properties: dict[str, Any] = Field(default_factory=dict)


class DeleteRelationshipCommand(BaseCommand):
    command_type: str = "DeleteRelationship"
    world_id: str
    relationship_id: str


class UpsertNoteCommand(BaseCommand):
    command_type: str = "UpsertNote"
    world_id: str
    note_id: str | None = None
    title: str = Field(min_length=1)
    body_md: str = ""
    tags: list[str] = Field(default_factory=list)
    attachments: list[NoteAttachment] = Field(default_factory=list)


class DeleteNoteCommand(BaseCommand):
    command_type: str = "DeleteNote"
    world_id: str
    note_id: str


# ============================================================================
# SPATIAL RASTER COMMANDS
# ============================================================================
class ActivateChunksCommand(BaseCommand):
    command_type: str = "ActivateChunks"
    world_id: str
    chunks: list[tuple[int, int]] = Field(min_length=1)


class CreateRasterLayerCommand(BaseCommand):
    command_type: str = "CreateRasterLayer"
    world_id: str
    layer_id: str = Field(pattern=r"^[a-z][a-z0-9_:-]*$")
    name: str = Field(min_length=1)
    kind: Literal["authored", "derived"]
    cell_size_m: float = 16.0
    si_unit: str
    value_min: float | None = None
    value_max: float | None = None
    producing_rule_id: str | None = None
    producing_rule_version: str | None = None
    target_definition_id: str | None = None
    target_definition_version: int | None = None


class RasterChunkInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    cx: int
    cy: int
    wsr1_bytes: bytes | None = None  # None = erase chunk back to 100% unknown


class RasterPatchCommand(BaseCommand):
    """Stroke-level atomic raster patch referencing immutable content-addressed WSR1 blobs."""

    command_type: str = "RasterPatch"
    world_id: str
    layer_id: str
    plane: Literal["authored", "pin_override"] = "authored"
    brush_meta: dict[str, Any] = Field(default_factory=dict)
    chunks: list[RasterChunkInput] = Field(min_length=1)


# ============================================================================
# SIMULATION METADATA & RULE CONFIG COMMANDS
# ============================================================================
class UpdateRuleConfigCommand(BaseCommand):
    command_type: str = "UpdateRuleConfig"
    world_id: str
    rule_id: str
    rule_version: str
    enabled: bool = True
    parameters: dict[str, Any] = Field(default_factory=dict)
    parameter_specs: list[RuleParameterSpec] | None = None


class RecordSimulationEventCommand(BaseCommand):
    """Records stateless recalculation metadata or stateful tick transitions."""

    command_type: str = "RecordSimulationEvent"
    actor_kind: Literal["author", "simulation", "system"] = "simulation"
    world_id: str
    simulation_mode: Literal["stateless_derived", "stateful_tick"] = "stateless_derived"
    rule_snapshot: RuleExecutionSnapshot
    touched_chunks: list[tuple[int, int]] = Field(default_factory=list)
    affected_targets: list[str] = Field(default_factory=list)
    output_sha256: str


class DerivedLayerUpsertInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    layer_id: str = Field(pattern=r"^[a-z][a-z0-9_:-]*$")
    name: str
    cell_size_m: float = 8.0
    si_unit: str = "1"
    value_min: float | None = None
    value_max: float | None = None
    target_definition_id: str | None = None
    target_definition_version: int | None = None


class DerivedChunkCacheInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    layer_id: str
    cx: int
    cy: int
    cells_per_side: int
    blob_sha256: str
    compressed_wsr1: bytes


class ConsistencyWarningInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    warning_id: str
    severity: Literal["info", "warning", "error"] = "warning"
    target_kind: str
    target_id: str
    x_m: float | None = None
    y_m: float | None = None
    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


class DerivedInstancePropertyInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    instance_id: str
    field_name: str
    derived_value: Any  # None means simulated state is UNKNOWN


class ApplyDerivedSimulationCommand(BaseCommand):
    """Writes derived rasters/warnings into mutable caches and logs metadata-only simulation event."""

    command_type: str = "ApplyDerivedSimulation"
    actor_kind: Literal["author", "simulation", "system"] = "simulation"
    world_id: str
    rule_snapshot: RuleExecutionSnapshot
    derived_layers: list[DerivedLayerUpsertInput] = Field(default_factory=list)
    prune_layer_ids: list[str] = Field(default_factory=list)
    chunk_outputs: list[DerivedChunkCacheInput] = Field(default_factory=list)
    instance_property_updates: list[DerivedInstancePropertyInput] = Field(default_factory=list)
    replace_warnings: bool = False
    warnings: list[ConsistencyWarningInput] = Field(default_factory=list)
    output_sha256: str


class StatefulInstanceMutationInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    instance_id: str
    properties: dict[str, ProvenanceValue]


class StatefulRuleWarningBatch(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    rule_id: str
    replace_for_rule: bool = True
    warnings: list[ConsistencyWarningInput] = Field(default_factory=list)


class ApplyStatefulTickCommand(BaseCommand):
    """Atomically commits one validated stateful world-clock tick via CommandBus (ADR-004 / ADR-005)."""

    command_type: str = "ApplyStatefulTick"
    actor_kind: Literal["author", "simulation", "system"] = "simulation"
    world_id: str
    next_tick: int = Field(ge=1)
    next_prng_step_counter: int = Field(ge=1)
    derived_layers: list[DerivedLayerUpsertInput] = Field(default_factory=list)
    derived_chunk_outputs: list[DerivedChunkCacheInput] = Field(default_factory=list)
    derived_rule_id: str | None = None
    derived_rule_version: str | None = None
    derived_params_sha256: str | None = None
    instance_mutations: list[StatefulInstanceMutationInput] = Field(default_factory=list)
    warning_batches: list[StatefulRuleWarningBatch] = Field(default_factory=list)
    proposal_outcomes: list[dict[str, Any]] = Field(default_factory=list)
    rule_snapshots: list[RuleExecutionSnapshot] = Field(default_factory=list)


# ============================================================================
# UNDO, REDO, SNAPSHOTS & BRANCHING COMMANDS (ADR-001)
# ============================================================================
class UndoCommand(BaseCommand):
    command_type: str = "Undo"
    world_id: str


class RedoCommand(BaseCommand):
    command_type: str = "Redo"
    world_id: str


class CreateSnapshotCommand(BaseCommand):
    command_type: str = "CreateSnapshot"
    world_id: str
    snapshot_id: str | None = None
    label: str = Field(min_length=1)
    description: str = ""
    is_auto: bool = False
    season_key: str | None = None


class RestoreSnapshotCommand(BaseCommand):
    command_type: str = "RestoreSnapshot"
    world_id: str
    snapshot_id: str


class BranchWorldFromSnapshotCommand(BaseCommand):
    command_type: str = "BranchWorldFromSnapshot"
    source_world_id: str
    snapshot_id: str
    new_world_id: str | None = None
    new_world_name: str = Field(min_length=1)
    description: str = ""
    prng_seed: int | None = None


# ============================================================================
# ATOMIC BATCH COMMAND (Single-Click Undo for Multi-Entity Author Proposals)
# ============================================================================
class BatchStepInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    ref: str | None = None
    command_type: Literal[
        "CreateDefinition",
        "UpdateDefinition",
        "CreateInstance",
        "UpdateInstance",
        "UpsertSingletonInstance",
        "CreateRelationship",
        "UpsertNote",
        "ActivateChunks",
        "RasterPatch",
    ]
    payload: dict[str, Any] = Field(default_factory=dict)


class ExecuteCommandBatchCommand(BaseCommand):
    """Execute a validated sequence of author commands atomically with single-step undo/redo."""

    command_type: str = "ExecuteCommandBatch"
    world_id: str
    label: str = ""
    steps: list[BatchStepInput] = Field(min_length=1)
