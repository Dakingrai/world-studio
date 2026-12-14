"""FastAPI application exposing World Studio's Single Command Layer and ReadRepositories."""

from __future__ import annotations

import base64
import os
from pathlib import Path
from typing import Any, Literal

import numpy as np
from fastapi import FastAPI, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from world_studio.assistant import (
    ApplyEcologyProposalRequest,
    EcologyInterpreter,
    InterpretEcologyRequest,
    LLMProvider,
    OpenAICompatibleProvider,
    synthesize_terrain_patch_payload,
    validate_ecology_changes,
)
from world_studio.core.commands.bus import CommandBus
from world_studio.core.commands.models import (
    ActivateChunksCommand,
    BatchStepInput,
    BranchWorldFromSnapshotCommand,
    ConfigureClockCommand,
    CreateDefinitionCommand,
    CreateInstanceCommand,
    CreateRasterLayerCommand,
    CreateRelationshipCommand,
    CreateSnapshotCommand,
    CreateWorldCommand,
    DeleteInstanceCommand,
    DeleteNoteCommand,
    DeleteRelationshipCommand,
    ExecuteCommandBatchCommand,
    MigrateInstanceDefinitionCommand,
    PinInstancePropertyCommand,
    RasterChunkInput,
    RasterPatchCommand,
    RedoCommand,
    RegisterArchetypeCommand,
    RestoreSnapshotCommand,
    SetDefinitionArchivalCommand,
    StepClockCommand,
    UndoCommand,
    UnpinInstancePropertyCommand,
    UpdateDefinitionCommand,
    UpdateInstanceCommand,
    UpdateRuleConfigCommand,
    UpsertNoteCommand,
    UpsertSingletonInstanceCommand,
)
from world_studio.core.errors import (
    AssistantUnavailableError,
    ConflictError,
    DuplicateArchetypeVersionError,
    NotFoundError,
    ValidationError,
    WorldStudioError,
)
from world_studio.core.types import PlanarGeometry
from world_studio.persistence.canonical_hash import (
    compute_canonical_world_hash,
    compute_current_state_hash,
)
from world_studio.persistence.db import Database
from world_studio.persistence.queries import ReadRepository
from world_studio.persistence.schema import initialize_database
from world_studio.schemas_entities.models import NoteAttachment
from world_studio.simulation.plugin import ExplainTarget
from world_studio.simulation.rules import build_default_rule_registry
from world_studio.simulation.runner import SimulationRunner
from world_studio.spatial.brush import compute_brush_stroke_patch
from world_studio.spatial.coords import BBox, world_to_chunk_cell
from world_studio.spatial.raster import RasterTile, encode_wsr1


# --- HTTP Request Bodies ---
class CreateWorldRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    world_id: str | None = None
    name: str = Field(min_length=1)
    description: str = ""
    chunk_size_m: float = 256.0
    prng_seed: int = 1
    seconds_per_tick: float = Field(default=86400.0, gt=0.0)


class StepClockRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ticks: int = Field(default=1, ge=1)


class ConfigureClockRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    seconds_per_tick: float | None = Field(default=None, gt=0.0)
    is_paused: bool | None = None
    auto_snapshot_interval_ticks: int | None = Field(default=None, ge=1)
    clear_auto_snapshot_interval: bool = False
    auto_snapshot_keep_recent: int | None = Field(default=None, ge=1)
    auto_snapshot_keep_one_per_season: bool | None = None


class AdvanceClockRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ticks: int | None = Field(default=None, ge=1)
    until: Literal["next_day", "next_season"] | None = None


class RegisterArchetypeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    yaml_content: str = Field(min_length=1)
    source_filename: str | None = None


class CreateDefinitionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    definition_id: str | None = None
    archetype_id: str
    archetype_version: int | None = None
    name: str = Field(min_length=1)
    slug: str | None = None
    properties: dict[str, Any] = Field(default_factory=dict)


class UpdateDefinitionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    archetype_version: int | None = None
    name: str | None = None
    slug: str | None = None
    properties: dict[str, Any] = Field(default_factory=dict)


class SetDefinitionArchivalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    is_archived: bool


class CreateInstanceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instance_id: str | None = None
    archetype_id: str | None = None
    archetype_version: int | None = None
    definition_id: str | None = None
    definition_version: int | None = None
    name: str = Field(min_length=1)
    properties: dict[str, Any] = Field(default_factory=dict)
    geometry: PlanarGeometry | None = None


class UpdateInstanceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = None
    properties: dict[str, Any] | None = None
    geometry: PlanarGeometry | None = None
    clear_geometry: bool = False


class MigrateInstanceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target_definition_version: int = Field(ge=1)


class PinPropertyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    field_name: str = Field(min_length=1)
    pinned_value: Any
    input_unit: str | None = None


class UnpinPropertyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    field_name: str = Field(min_length=1)


class UpsertSingletonRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    archetype_version: int | None = None
    name: str | None = None
    properties: dict[str, Any] = Field(default_factory=dict)


class CreateRelationshipRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    relationship_id: str | None = None
    rel_type: str = Field(min_length=1)
    source_kind: Literal["world", "definition", "instance", "rule"]
    source_id: str
    target_kind: Literal["world", "definition", "instance", "rule"]
    target_id: str
    properties: dict[str, Any] = Field(default_factory=dict)


class UpsertNoteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note_id: str | None = None
    title: str = Field(min_length=1)
    body_md: str = ""
    tags: list[str] = Field(default_factory=list)
    attachments: list[NoteAttachment] = Field(default_factory=list)


class UpdateRuleConfigRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rule_version: str = "1.0.0"
    enabled: bool = True
    parameters: dict[str, Any] = Field(default_factory=dict)


class RecalculateRulesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    only_dirty: bool = True
    rule_ids: list[str] | None = None


class PinRasterCellRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    x_m: float
    y_m: float
    pinned_value: float | None = None


class CreateSnapshotRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    snapshot_id: str | None = None
    label: str = Field(min_length=1)
    description: str = ""


class BranchWorldRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    new_world_id: str | None = None
    new_world_name: str = Field(min_length=1)
    description: str = ""
    prng_seed: int | None = None


class ActivateChunksRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    chunks: list[tuple[int, int]] = Field(min_length=1)


class CreateRasterLayerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    layer_id: str = Field(pattern=r"^[a-z][a-z0-9_:-]*$")
    name: str = Field(min_length=1)
    kind: Literal["authored", "derived"] = "authored"
    cell_size_m: float = 8.0
    si_unit: str = "m"
    value_min: float | None = None
    value_max: float | None = None


class RasterChunkB64Input(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cx: int
    cy: int
    wsr1_b64: str | None = None


class RasterPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plane: Literal["authored", "pin_override"] = "authored"
    brush_meta: dict[str, Any] = Field(default_factory=dict)
    chunks: list[RasterChunkB64Input] = Field(min_length=1)


class RasterStrokeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plane: Literal["authored", "pin_override"] = "authored"
    points: list[tuple[float, float]] = Field(min_length=1)
    radius_m: float = Field(gt=0.0)
    mode: Literal["paint", "erase_unknown"] = "paint"
    paint_value: float | None = None


DEFAULT_STUDIO_CORS_ORIGINS: tuple[str, ...] = (
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:8000",
    "http://127.0.0.1:8000",
)


def _resolve_cors_origins(cors_origins: list[str] | None) -> list[str]:
    if cors_origins is not None:
        origins = [o.strip() for o in cors_origins if o.strip()]
    else:
        env_raw = os.environ.get("WORLD_STUDIO_CORS_ORIGINS", "").strip()
        origins = (
            [o.strip() for o in env_raw.split(",") if o.strip()]
            if env_raw
            else list(DEFAULT_STUDIO_CORS_ORIGINS)
        )
    if "*" in origins:
        raise ValidationError(
            "Wildcard '*' CORS origin is forbidden on local World Studio API; specify explicit studio origins"
        )
    return origins


def create_app(
    db_path: Path | str | None = None,
    *,
    cors_origins: list[str] | None = None,
    llm_provider: LLMProvider | None = None,
) -> FastAPI:
    """Create the World Studio FastAPI application backed by an empty-initialized SQLite store."""
    resolved_origins = _resolve_cors_origins(cors_origins)
    resolved_path = Path(
        db_path or os.environ.get("WORLD_STUDIO_DB_PATH", "data/workspace.sqlite3")
    )
    db = Database(resolved_path)
    initialize_database(db)
    bus = CommandBus(db)
    repo = ReadRepository(db)
    registry = build_default_rule_registry()
    runner = SimulationRunner(bus=bus, repo=repo, registry=registry)
    interpreter = EcologyInterpreter(llm_provider or OpenAICompatibleProvider())

    app = FastAPI(title="World Studio API", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_origins,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Accept"],
    )

    @app.exception_handler(WorldStudioError)
    async def _domain_error_handler(_req: Request, exc: WorldStudioError) -> JSONResponse:
        if isinstance(exc, NotFoundError):
            status = 404
        elif isinstance(exc, ConflictError):
            status = 409
        elif isinstance(exc, ValidationError):
            status = 422
        elif isinstance(exc, AssistantUnavailableError):
            status = 503
        else:
            status = 400
        return JSONResponse(
            status_code=status,
            content={"error": exc.__class__.__name__, "detail": str(exc)},
        )

    @app.get("/api/health")
    def get_health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/auth/me")
    def get_auth_me() -> dict[str, Any]:
        return {
            "auth_enabled": False,
            "authenticated": True,
            "email": None,
            "login_url": None,
            "logout_url": None,
        }

    # --- Worlds & Clock ---
    @app.get("/api/worlds")
    def list_worlds() -> list[dict[str, Any]]:
        return [w.model_dump(mode="json") for w in repo.list_worlds()]

    @app.post("/api/worlds", status_code=201)
    def create_world(body: CreateWorldRequest) -> dict[str, Any]:
        res = bus.execute(
            CreateWorldCommand(
                world_id=body.world_id,
                name=body.name,
                description=body.description,
                chunk_size_m=body.chunk_size_m,
                prng_seed=body.prng_seed,
                seconds_per_tick=body.seconds_per_tick,
            )
        )
        return repo.get_world(res.world_id).model_dump(mode="json")

    @app.get("/api/worlds/{world_id}")
    def get_world(world_id: str) -> dict[str, Any]:
        w = repo.get_world(world_id)
        clock = repo.get_world_clock(world_id)
        cal = repo.get_calendar_readout(world_id)
        undo = repo.get_undo_state(world_id)
        return {
            "world": w.model_dump(mode="json"),
            "clock": clock.model_dump(mode="json"),
            "calendar": cal.model_dump(mode="json"),
            "undo_state": undo.model_dump(mode="json"),
        }

    @app.get("/api/worlds/{world_id}/hash")
    def get_world_hashes(world_id: str) -> dict[str, Any]:
        digest = compute_canonical_world_hash(repo, world_id)
        current_sha = compute_current_state_hash(repo, world_id)
        return {
            "world_id": world_id,
            "current_state_sha256": current_sha,
            "canonical_root_sha256": digest.canonical_root_sha256,
            "section_hashes": digest.section_hashes,
        }

    @app.post("/api/worlds/{world_id}/clock/step")
    def step_world_clock(world_id: str, body: StepClockRequest) -> dict[str, Any]:
        bus.execute(StepClockCommand(world_id=world_id, ticks=body.ticks))
        return {
            "clock": repo.get_world_clock(world_id).model_dump(mode="json"),
            "calendar": repo.get_calendar_readout(world_id).model_dump(mode="json"),
        }

    @app.patch("/api/worlds/{world_id}/clock")
    def configure_world_clock(world_id: str, body: ConfigureClockRequest) -> dict[str, Any]:
        bus.execute(
            ConfigureClockCommand(
                world_id=world_id,
                seconds_per_tick=body.seconds_per_tick,
                is_paused=body.is_paused,
                auto_snapshot_interval_ticks=body.auto_snapshot_interval_ticks,
                clear_auto_snapshot_interval=body.clear_auto_snapshot_interval,
                auto_snapshot_keep_recent=body.auto_snapshot_keep_recent,
                auto_snapshot_keep_one_per_season=body.auto_snapshot_keep_one_per_season,
            )
        )
        return {
            "clock": repo.get_world_clock(world_id).model_dump(mode="json"),
            "calendar": repo.get_calendar_readout(world_id).model_dump(mode="json"),
        }

    @app.post("/api/worlds/{world_id}/clock/advance")
    def advance_world_clock(world_id: str, body: AdvanceClockRequest) -> dict[str, Any]:
        adv = runner.advance_ticks(world_id, ticks=body.ticks, until=body.until)
        return {
            "advance": adv,
            "clock": repo.get_world_clock(world_id).model_dump(mode="json"),
            "calendar": repo.get_calendar_readout(world_id).model_dump(mode="json"),
            "undo_state": repo.get_undo_state(world_id).model_dump(mode="json"),
        }

    # --- Archetypes & Definitions (Catalog) ---
    @app.get("/api/worlds/{world_id}/archetypes")
    def list_archetypes(world_id: str) -> list[dict[str, Any]]:
        repo.get_world(world_id)
        return [a.model_dump(mode="json") for a in repo.list_archetypes(world_id)]

    @app.post("/api/worlds/{world_id}/archetypes", status_code=201)
    def register_archetype(world_id: str, body: RegisterArchetypeRequest) -> dict[str, Any]:
        res = bus.execute(
            RegisterArchetypeCommand(
                world_id=world_id,
                yaml_content=body.yaml_content,
                source_filename=body.source_filename,
            )
        )
        return repo.get_archetype(
            world_id, str(res.data["archetype_id"]), int(res.data["archetype_version"])
        ).model_dump(mode="json")

    def _enrich_definition(world_id: str, d_dict: dict[str, Any]) -> dict[str, Any]:
        def_id = str(d_dict["definition_id"])
        def_ver = int(d_dict["definition_version"])
        try:
            st = repo.get_definition_status(world_id, def_id, def_ver)
            is_archived = st.is_archived
        except NotFoundError:
            is_archived = False
        bound_count = len(
            repo.list_instances(world_id, definition_id=def_id, definition_version=def_ver)
        )
        return {**d_dict, "is_archived": is_archived, "bound_instance_count": bound_count}

    @app.get("/api/worlds/{world_id}/definitions")
    def list_definitions(world_id: str, include_archived: bool = False) -> list[dict[str, Any]]:
        repo.get_world(world_id)
        defs = repo.list_definitions(world_id, include_archived=include_archived)
        return [_enrich_definition(world_id, d.model_dump(mode="json")) for d in defs]

    @app.post("/api/worlds/{world_id}/definitions", status_code=201)
    def create_definition(world_id: str, body: CreateDefinitionRequest) -> dict[str, Any]:
        res = bus.execute(
            CreateDefinitionCommand(
                world_id=world_id,
                definition_id=body.definition_id,
                archetype_id=body.archetype_id,
                archetype_version=body.archetype_version,
                name=body.name,
                slug=body.slug,
                properties=body.properties,
            )
        )
        d = repo.get_definition(
            world_id, str(res.data["definition_id"]), int(res.data["definition_version"])
        )
        return _enrich_definition(world_id, d.model_dump(mode="json"))

    @app.post("/api/worlds/{world_id}/definitions/{definition_id}/versions", status_code=201)
    def update_definition_new_version(
        world_id: str, definition_id: str, body: UpdateDefinitionRequest
    ) -> dict[str, Any]:
        res = bus.execute(
            UpdateDefinitionCommand(
                world_id=world_id,
                definition_id=definition_id,
                archetype_version=body.archetype_version,
                name=body.name,
                slug=body.slug,
                properties=body.properties,
            )
        )
        d = repo.get_definition(world_id, definition_id, int(res.data["definition_version"]))
        return _enrich_definition(world_id, d.model_dump(mode="json"))

    @app.patch("/api/worlds/{world_id}/definitions/{definition_id}/versions/{version}/archival")
    def set_definition_archival(
        world_id: str,
        definition_id: str,
        version: int,
        body: SetDefinitionArchivalRequest,
    ) -> dict[str, Any]:
        bus.execute(
            SetDefinitionArchivalCommand(
                world_id=world_id,
                definition_id=definition_id,
                definition_version=version,
                is_archived=body.is_archived,
            )
        )
        d = repo.get_definition(world_id, definition_id, version)
        return _enrich_definition(world_id, d.model_dump(mode="json"))

    # --- Instances, Singletons, Migration & Pinning ---
    @app.get("/api/worlds/{world_id}/singletons")
    def list_singletons(world_id: str) -> list[dict[str, Any]]:
        repo.get_world(world_id)
        return [
            i.model_dump(mode="json") for i in repo.list_instances(world_id, only_singletons=True)
        ]

    @app.put("/api/worlds/{world_id}/singletons/{archetype_id}")
    def upsert_singleton(
        world_id: str, archetype_id: str, body: UpsertSingletonRequest
    ) -> dict[str, Any]:
        res = bus.execute(
            UpsertSingletonInstanceCommand(
                world_id=world_id,
                archetype_id=archetype_id,
                archetype_version=body.archetype_version,
                name=body.name,
                properties=body.properties,
            )
        )
        return repo.get_instance(world_id, str(res.data["instance_id"])).model_dump(mode="json")

    @app.get("/api/worlds/{world_id}/instances")
    def list_instances(
        world_id: str,
        archetype_id: str | None = None,
        definition_id: str | None = None,
        definition_version: int | None = None,
        min_x: float | None = None,
        min_y: float | None = None,
        max_x: float | None = None,
        max_y: float | None = None,
    ) -> list[dict[str, Any]]:
        repo.get_world(world_id)
        if None not in (min_x, min_y, max_x, max_y):
            assert (
                min_x is not None and min_y is not None and max_x is not None and max_y is not None
            )
            items = repo.query_instances_in_bbox(
                world_id, BBox(min_x, min_y, max_x, max_y), archetype_id=archetype_id
            )
        else:
            items = repo.list_instances(
                world_id,
                archetype_id=archetype_id,
                definition_id=definition_id,
                definition_version=definition_version,
            )
        return [i.model_dump(mode="json") for i in items]

    @app.get("/api/worlds/{world_id}/instances/{instance_id}")
    def get_instance(world_id: str, instance_id: str) -> dict[str, Any]:
        return repo.get_instance(world_id, instance_id).model_dump(mode="json")

    @app.post("/api/worlds/{world_id}/instances", status_code=201)
    def create_instance(world_id: str, body: CreateInstanceRequest) -> dict[str, Any]:
        res = bus.execute(
            CreateInstanceCommand(
                world_id=world_id,
                instance_id=body.instance_id,
                archetype_id=body.archetype_id,
                archetype_version=body.archetype_version,
                definition_id=body.definition_id,
                definition_version=body.definition_version,
                name=body.name,
                properties=body.properties,
                geometry=body.geometry,
            )
        )
        return repo.get_instance(world_id, str(res.data["instance_id"])).model_dump(mode="json")

    @app.patch("/api/worlds/{world_id}/instances/{instance_id}")
    def update_instance(
        world_id: str, instance_id: str, body: UpdateInstanceRequest
    ) -> dict[str, Any]:
        bus.execute(
            UpdateInstanceCommand(
                world_id=world_id,
                instance_id=instance_id,
                name=body.name,
                properties=body.properties,
                geometry=body.geometry,
                clear_geometry=body.clear_geometry,
            )
        )
        return repo.get_instance(world_id, instance_id).model_dump(mode="json")

    @app.delete("/api/worlds/{world_id}/instances/{instance_id}")
    def delete_instance(world_id: str, instance_id: str) -> dict[str, Any]:
        res = bus.execute(DeleteInstanceCommand(world_id=world_id, instance_id=instance_id))
        return res.model_dump(mode="json")

    @app.post("/api/worlds/{world_id}/instances/{instance_id}/migrate")
    def migrate_instance(
        world_id: str, instance_id: str, body: MigrateInstanceRequest
    ) -> dict[str, Any]:
        bus.execute(
            MigrateInstanceDefinitionCommand(
                world_id=world_id,
                instance_id=instance_id,
                target_definition_version=body.target_definition_version,
            )
        )
        return repo.get_instance(world_id, instance_id).model_dump(mode="json")

    @app.post("/api/worlds/{world_id}/instances/{instance_id}/pin")
    def pin_instance_property(
        world_id: str, instance_id: str, body: PinPropertyRequest
    ) -> dict[str, Any]:
        bus.execute(
            PinInstancePropertyCommand(
                world_id=world_id,
                instance_id=instance_id,
                field_name=body.field_name,
                pinned_value=body.pinned_value,
                input_unit=body.input_unit,
            )
        )
        return repo.get_instance(world_id, instance_id).model_dump(mode="json")

    @app.post("/api/worlds/{world_id}/instances/{instance_id}/unpin")
    def unpin_instance_property(
        world_id: str, instance_id: str, body: UnpinPropertyRequest
    ) -> dict[str, Any]:
        bus.execute(
            UnpinInstancePropertyCommand(
                world_id=world_id,
                instance_id=instance_id,
                field_name=body.field_name,
            )
        )
        return repo.get_instance(world_id, instance_id).model_dump(mode="json")

    # --- Navigable Relationships ---
    @app.get("/api/worlds/{world_id}/relationships")
    def list_relationships(world_id: str) -> list[dict[str, Any]]:
        repo.get_world(world_id)
        return [r.model_dump(mode="json") for r in repo.list_relationships(world_id)]

    @app.post("/api/worlds/{world_id}/relationships", status_code=201)
    def create_relationship(world_id: str, body: CreateRelationshipRequest) -> dict[str, Any]:
        res = bus.execute(
            CreateRelationshipCommand(
                world_id=world_id,
                relationship_id=body.relationship_id,
                rel_type=body.rel_type,
                source_kind=body.source_kind,
                source_id=body.source_id,
                target_kind=body.target_kind,
                target_id=body.target_id,
                properties=body.properties,
            )
        )
        return repo.get_relationship(world_id, str(res.data["relationship_id"])).model_dump(
            mode="json"
        )

    @app.delete("/api/worlds/{world_id}/relationships/{relationship_id}")
    def delete_relationship(world_id: str, relationship_id: str) -> dict[str, Any]:
        res = bus.execute(
            DeleteRelationshipCommand(world_id=world_id, relationship_id=relationship_id)
        )
        return res.model_dump(mode="json")

    # --- Markdown Notes & References ---
    @app.get("/api/worlds/{world_id}/notes")
    def list_notes(
        world_id: str,
        tag: str | None = None,
        target_kind: str | None = None,
        target_id: str | None = None,
    ) -> list[dict[str, Any]]:
        repo.get_world(world_id)
        return [
            n.model_dump(mode="json")
            for n in repo.list_notes(
                world_id, tag=tag, target_kind=target_kind, target_id=target_id
            )
        ]

    @app.post("/api/worlds/{world_id}/notes", status_code=201)
    def create_or_update_note(world_id: str, body: UpsertNoteRequest) -> dict[str, Any]:
        res = bus.execute(
            UpsertNoteCommand(
                world_id=world_id,
                note_id=body.note_id,
                title=body.title,
                body_md=body.body_md,
                tags=body.tags,
                attachments=body.attachments,
            )
        )
        return repo.get_note(world_id, str(res.data["note_id"])).model_dump(mode="json")

    @app.delete("/api/worlds/{world_id}/notes/{note_id}")
    def delete_note(world_id: str, note_id: str) -> dict[str, Any]:
        res = bus.execute(DeleteNoteCommand(world_id=world_id, note_id=note_id))
        return res.model_dump(mode="json")

    # --- Rules, Halo DAG, Recalculation & Explainability ---
    @app.get("/api/worlds/{world_id}/rules")
    def list_rules_and_configs(world_id: str) -> dict[str, Any]:
        statuses = runner.inspect_rule_states(world_id)
        registered_plugins: list[dict[str, Any]] = []
        dirty_rule_count = 0
        for st in statuses:
            plugin = registry.get(st.rule_id)
            meta = plugin.metadata.model_dump(mode="json")
            is_dirty = (
                bool(st.dirty_chunks) or st.needs_layer_sync or st.needs_entity_evaluation
            )
            if is_dirty and st.enabled:
                dirty_rule_count += 1
            registered_plugins.append(
                {
                    **meta,
                    "enabled": st.enabled,
                    "effective_halo_meters": st.halo_meters,
                    "resolved_parameters": st.parameters,
                    "input_bindings": [b.model_dump(mode="json") for b in st.input_bindings],
                    "has_unbound_inputs": st.has_unbound_inputs,
                    "dirty_chunks": [[cx, cy] for cx, cy in st.dirty_chunks],
                    "dirty_chunk_count": len(st.dirty_chunks),
                    "needs_layer_sync": st.needs_layer_sync,
                    "needs_entity_evaluation": st.needs_entity_evaluation,
                    "is_dirty": is_dirty,
                    "direct_upstream": st.direct_upstream,
                    "direct_downstream": st.direct_downstream,
                    "last_computed_event_seq": st.last_computed_event_seq,
                }
            )
        return {
            "registered_plugins": registered_plugins,
            "dag": {
                "topological_order": runner.dag.topological_order(),
                "edges": [[u, v] for u, v in runner.dag.edges()],
                "total_dirty_rules": dirty_rule_count,
            },
            "rule_configs": [rc.model_dump(mode="json") for rc in repo.list_rule_configs(world_id)],
            "warnings": repo.list_consistency_warnings(world_id),
        }

    @app.put("/api/worlds/{world_id}/rules/{rule_id}/config")
    def update_rule_config(
        world_id: str, rule_id: str, body: UpdateRuleConfigRequest
    ) -> dict[str, Any]:
        plugin = registry.find(rule_id)
        bus.execute(
            UpdateRuleConfigCommand(
                world_id=world_id,
                rule_id=rule_id,
                rule_version=plugin.metadata.version if plugin is not None else body.rule_version,
                enabled=body.enabled,
                parameters=body.parameters,
                parameter_specs=plugin.metadata.parameters if plugin is not None else None,
            )
        )
        configs = {rc.rule_id: rc for rc in repo.list_rule_configs(world_id)}
        return configs[rule_id].model_dump(mode="json")

    @app.post("/api/worlds/{world_id}/rules/recalculate")
    def recalculate_rules(world_id: str, body: RecalculateRulesRequest) -> dict[str, Any]:
        executed = runner.recalculate(
            world_id, only_dirty=body.only_dirty, rule_ids=body.rule_ids
        )
        return {
            "executed": executed,
            "warnings": repo.list_consistency_warnings(world_id),
        }

    @app.post("/api/worlds/{world_id}/rules/gc-cache")
    def gc_derived_cache(world_id: str) -> dict[str, Any]:
        repo.get_world(world_id)
        deleted = bus.garbage_collect_derived_cache(world_id=world_id)
        return {"deleted_cache_rows": deleted}

    @app.get("/api/worlds/{world_id}/explain")
    def explain_target(
        world_id: str,
        target_kind: Literal["raster_point", "instance_property", "singleton_field"] = Query(...),
        layer_id: str | None = Query(default=None),
        x_m: float | None = Query(default=None),
        y_m: float | None = Query(default=None),
        instance_id: str | None = Query(default=None),
        field_name: str | None = Query(default=None),
    ) -> dict[str, Any]:
        trace = runner.explain(
            world_id,
            ExplainTarget(
                target_kind=target_kind,
                layer_id=layer_id,
                x_m=x_m,
                y_m=y_m,
                instance_id=instance_id,
                field_name=field_name,
            ),
        )
        return trace.model_dump(mode="json")

    # --- Spatial: Chunks, Layers, Brush Patches & Point Inspection ---
    @app.get("/api/worlds/{world_id}/spatial/chunks")
    def get_active_chunks(world_id: str) -> dict[str, Any]:
        w = repo.get_world(world_id)
        return {
            "chunk_size_m": w.chunk_size_m,
            "active_chunks": [[cx, cy] for cx, cy in repo.list_active_chunks(world_id)],
        }

    @app.post("/api/worlds/{world_id}/spatial/chunks/activate")
    def activate_chunks(world_id: str, body: ActivateChunksRequest) -> dict[str, Any]:
        res = bus.execute(ActivateChunksCommand(world_id=world_id, chunks=body.chunks))
        return {
            "event_seq": res.event_seq,
            "active_chunks": [[cx, cy] for cx, cy in repo.list_active_chunks(world_id)],
        }

    @app.get("/api/worlds/{world_id}/spatial/layers")
    def list_layers(world_id: str) -> list[dict[str, Any]]:
        repo.get_world(world_id)
        return [ly.model_dump(mode="json") for ly in repo.list_raster_layers(world_id)]

    @app.post("/api/worlds/{world_id}/spatial/layers", status_code=201)
    def create_layer(world_id: str, body: CreateRasterLayerRequest) -> dict[str, Any]:
        bus.execute(
            CreateRasterLayerCommand(
                world_id=world_id,
                layer_id=body.layer_id,
                name=body.name,
                kind=body.kind,
                cell_size_m=body.cell_size_m,
                si_unit=body.si_unit,
                value_min=body.value_min,
                value_max=body.value_max,
            )
        )
        return repo.get_raster_layer(world_id, body.layer_id).model_dump(mode="json")

    @app.get("/api/worlds/{world_id}/spatial/layers/{layer_id}/chunks")
    def get_layer_chunks(
        world_id: str,
        layer_id: str,
        cx_min: int | None = None,
        cx_max: int | None = None,
        cy_min: int | None = None,
        cy_max: int | None = None,
    ) -> dict[str, Any]:
        chunks = repo.list_effective_layer_wsr_chunks(
            world_id,
            layer_id,
            cx_min=cx_min,
            cx_max=cx_max,
            cy_min=cy_min,
            cy_max=cy_max,
        )
        return {
            "layer_id": layer_id,
            "chunks": [
                {
                    "cx": int(c["cx"]),
                    "cy": int(c["cy"]),
                    "wsr1_b64": base64.b64encode(c["wsr1_bytes"]).decode("ascii"),
                }
                for c in chunks
            ],
        }

    @app.post("/api/worlds/{world_id}/spatial/layers/{layer_id}/patch")
    def patch_layer_chunks(
        world_id: str, layer_id: str, body: RasterPatchRequest
    ) -> dict[str, Any]:
        decoded_chunks = [
            RasterChunkInput(
                cx=ch.cx,
                cy=ch.cy,
                wsr1_bytes=base64.b64decode(ch.wsr1_b64) if ch.wsr1_b64 is not None else None,
            )
            for ch in body.chunks
        ]
        res = bus.execute(
            RasterPatchCommand(
                world_id=world_id,
                layer_id=layer_id,
                plane=body.plane,
                brush_meta=body.brush_meta,
                chunks=decoded_chunks,
            )
        )
        return res.model_dump(mode="json")

    @app.post("/api/worlds/{world_id}/spatial/layers/{layer_id}/stroke")
    def apply_layer_brush_stroke(
        world_id: str, layer_id: str, body: RasterStrokeRequest
    ) -> dict[str, Any]:
        world = repo.get_world(world_id)
        layer = repo.get_raster_layer(world_id, layer_id)
        active = set(repo.list_active_chunks(world_id))
        deltas = compute_brush_stroke_patch(
            existing_tile_fetcher=lambda cx, cy: repo.get_raster_chunk_tile(
                world_id, layer_id, body.plane, cx, cy
            ),
            active_chunks=active,
            chunk_size_m=world.chunk_size_m,
            cell_size_m=layer.cell_size_m,
            points=body.points,
            radius_m=body.radius_m,
            mode=body.mode,
            paint_value=body.paint_value,
        )
        if not deltas:
            return {"patched_chunks": 0, "skipped": True}
        res = bus.execute(
            RasterPatchCommand(
                world_id=world_id,
                layer_id=layer_id,
                plane=body.plane,
                brush_meta={
                    "mode": body.mode,
                    "radius_m": body.radius_m,
                    "paint_value": body.paint_value,
                    "point_count": len(body.points),
                },
                chunks=[
                    RasterChunkInput(cx=cx, cy=cy, wsr1_bytes=wsr_bytes)
                    for cx, cy, wsr_bytes in deltas
                ],
            )
        )
        return res.model_dump(mode="json")

    @app.post("/api/worlds/{world_id}/spatial/layers/{layer_id}/pin-cell")
    def pin_or_unpin_derived_raster_cell(
        world_id: str, layer_id: str, body: PinRasterCellRequest
    ) -> dict[str, Any]:
        world = repo.get_world(world_id)
        layer = repo.get_raster_layer(world_id, layer_id)
        if layer.kind != "derived":
            raise ValidationError(
                f"Layer '{layer_id}' is kind='{layer.kind}'; cell pinning is only valid on derived layers"
            )
        cx, cy, col, row = world_to_chunk_cell(
            body.x_m, body.y_m, world.chunk_size_m, layer.cell_size_m
        )
        n = int(round(world.chunk_size_m / layer.cell_size_m))
        existing_pin = repo.get_raster_chunk_tile(world_id, layer_id, "pin_override", cx, cy)
        if existing_pin is not None:
            vals = existing_pin.values.copy()
            valid = existing_pin.valid.copy()
        else:
            vals = np.zeros((n, n), dtype=np.float32)
            valid = np.zeros((n, n), dtype=np.bool_)

        if body.pinned_value is None:
            vals[row, col] = np.float32(0.0)
            valid[row, col] = False
        else:
            if layer.value_min is not None and body.pinned_value < layer.value_min:
                raise ValidationError(
                    f"Pinned value {body.pinned_value} is below layer min {layer.value_min}"
                )
            if layer.value_max is not None and body.pinned_value > layer.value_max:
                raise ValidationError(
                    f"Pinned value {body.pinned_value} exceeds layer max {layer.value_max}"
                )
            vals[row, col] = np.float32(body.pinned_value)
            valid[row, col] = True

        wsr_bytes = encode_wsr1(RasterTile(vals, valid)) if bool(np.any(valid)) else None
        res = bus.execute(
            RasterPatchCommand(
                world_id=world_id,
                layer_id=layer_id,
                plane="pin_override",
                brush_meta={
                    "mode": "pin_cell" if body.pinned_value is not None else "unpin_cell",
                    "x_m": body.x_m,
                    "y_m": body.y_m,
                    "pinned_value": body.pinned_value,
                },
                chunks=[RasterChunkInput(cx=cx, cy=cy, wsr1_bytes=wsr_bytes)],
            )
        )
        return res.model_dump(mode="json")

    @app.get("/api/worlds/{world_id}/spatial/inspect")
    def inspect_spatial_point(
        world_id: str,
        x_m: float = Query(...),
        y_m: float = Query(...),
        hit_radius_m: float = Query(default=8.0, ge=0.0),
    ) -> dict[str, Any]:
        return repo.inspect_point(world_id, x_m, y_m, hit_radius_m=hit_radius_m)

    # --- History, Non-Destructive Undo/Redo, Snapshots & Branching ---
    @app.get("/api/worlds/{world_id}/history")
    def get_history(
        world_id: str,
        actor_kind: Literal["author", "simulation", "system"] | None = None,
    ) -> dict[str, Any]:
        repo.get_world(world_id)
        events = repo.list_events(world_id)
        if actor_kind is not None:
            events = [e for e in events if e.actor_kind == actor_kind]
        return {
            "undo_state": repo.get_undo_state(world_id).model_dump(mode="json"),
            "current_state_sha256": compute_current_state_hash(repo, world_id),
            "events": [e.model_dump(mode="json") for e in events],
        }

    @app.post("/api/worlds/{world_id}/history/undo")
    def undo_last(world_id: str) -> dict[str, Any]:
        res = bus.execute(UndoCommand(world_id=world_id))
        return res.model_dump(mode="json")

    @app.post("/api/worlds/{world_id}/history/redo")
    def redo_last(world_id: str) -> dict[str, Any]:
        res = bus.execute(RedoCommand(world_id=world_id))
        return res.model_dump(mode="json")

    @app.get("/api/worlds/{world_id}/snapshots")
    def list_snapshots(world_id: str) -> list[dict[str, Any]]:
        repo.get_world(world_id)
        return [
            {
                "snapshot_id": s.snapshot_id,
                "label": s.label,
                "description": s.description,
                "event_seq": s.event_seq,
                "world_tick": s.world_tick,
                "is_auto": s.is_auto,
                "season_key": s.season_key,
                "canonical_root_sha256": s.canonical_root_sha256,
                "created_at": s.created_at,
            }
            for s in repo.list_snapshots(world_id)
        ]

    @app.post("/api/worlds/{world_id}/snapshots", status_code=201)
    def create_snapshot(world_id: str, body: CreateSnapshotRequest) -> dict[str, Any]:
        res = bus.execute(
            CreateSnapshotCommand(
                world_id=world_id,
                snapshot_id=body.snapshot_id,
                label=body.label,
                description=body.description,
            )
        )
        s = repo.get_snapshot(world_id, str(res.data["snapshot_id"]))
        return {
            "snapshot_id": s.snapshot_id,
            "label": s.label,
            "description": s.description,
            "event_seq": s.event_seq,
            "world_tick": s.world_tick,
            "is_auto": s.is_auto,
            "season_key": s.season_key,
            "canonical_root_sha256": s.canonical_root_sha256,
            "created_at": s.created_at,
        }

    @app.get("/api/worlds/{world_id}/snapshots/{snapshot_id}/state")
    def get_snapshot_readonly_state(world_id: str, snapshot_id: str) -> dict[str, Any]:
        raw = runner.get_readonly_snapshot_state(world_id, snapshot_id)
        encoded_layers = [
            {
                "layer": entry["layer"],
                "chunks": [
                    {
                        "cx": int(ch["cx"]),
                        "cy": int(ch["cy"]),
                        "wsr1_b64": base64.b64encode(ch["wsr1_bytes"]).decode("ascii"),
                    }
                    for ch in entry["chunks"]
                ],
            }
            for entry in raw["layers"]
        ]
        return {**raw, "layers": encoded_layers}

    @app.post("/api/worlds/{world_id}/snapshots/{snapshot_id}/restore")
    def restore_snapshot(world_id: str, snapshot_id: str) -> dict[str, Any]:
        res = bus.execute(RestoreSnapshotCommand(world_id=world_id, snapshot_id=snapshot_id))
        return res.model_dump(mode="json")

    @app.post("/api/worlds/{world_id}/snapshots/{snapshot_id}/branch", status_code=201)
    def branch_world_from_snapshot(
        world_id: str, snapshot_id: str, body: BranchWorldRequest
    ) -> dict[str, Any]:
        res = bus.execute(
            BranchWorldFromSnapshotCommand(
                source_world_id=world_id,
                snapshot_id=snapshot_id,
                new_world_id=body.new_world_id,
                new_world_name=body.new_world_name,
                description=body.description,
                prng_seed=body.prng_seed,
            )
        )
        return repo.get_world(res.world_id).model_dump(mode="json")

    # --- AI Authoring Assistant (Ecology Vertical Slice) ---
    @app.get("/api/assistant/status")
    def get_assistant_status() -> dict[str, Any]:
        return interpreter.provider.status().model_dump(mode="json")

    @app.post("/api/worlds/{world_id}/assistant/interpret")
    def interpret_ecology(world_id: str, body: InterpretEcologyRequest) -> dict[str, Any]:
        proposal = interpreter.interpret(repo, world_id, body)
        return proposal.model_dump(mode="json")

    @app.post("/api/worlds/{world_id}/assistant/apply")
    def apply_ecology_proposal(
        world_id: str, body: ApplyEcologyProposalRequest
    ) -> dict[str, Any]:
        # Revalidate the entire proposal against the latest authoritative world state
        issues = validate_ecology_changes(repo, world_id, body.changes)
        if issues:
            joined = "; ".join(
                f"Step {i.step_index + 1}: {i.message}" if i.step_index is not None else i.message
                for i in issues
            )
            raise ValidationError(
                f"Proposal failed revalidation against current world state: {joined}"
            )

        # Register any newly proposed archetypes first (immutable schema records)
        registered_archetypes: list[dict[str, Any]] = []
        steps: list[BatchStepInput] = []
        extra_active_chunks: set[tuple[int, int]] = set()
        touched_terrain = False

        for ch in body.changes:
            if ch.command_type == "RegisterArchetype":
                try:
                    reg_res = bus.execute(
                        RegisterArchetypeCommand(
                            world_id=world_id,
                            yaml_content=str(ch.payload.get("yaml_content") or ""),
                            source_filename="assistant_proposal.yaml",
                        )
                    )
                    registered_archetypes.append(reg_res.data)
                except DuplicateArchetypeVersionError:
                    # Identical schema already registered — safe to continue
                    pass
            elif ch.command_type == "ActivateChunks":
                touched_terrain = True
                raw_chunks = ch.payload.get("chunks") or []
                for c in raw_chunks:
                    extra_active_chunks.add((int(c[0]), int(c[1])))
                steps.append(
                    BatchStepInput(
                        ref=None,
                        command_type="ActivateChunks",
                        payload=dict(ch.payload),
                    )
                )
            elif ch.command_type == "PaintTerrainRegion":
                touched_terrain = True
                patch_payload = synthesize_terrain_patch_payload(
                    repo, world_id, ch.payload, extra_active_chunks=extra_active_chunks
                )
                steps.append(
                    BatchStepInput(
                        ref=None,
                        command_type="RasterPatch",
                        payload=patch_payload,
                    )
                )
            elif ch.command_type == "UpsertSingletonInstance":
                touched_terrain = True
                steps.append(
                    BatchStepInput(
                        ref=None,
                        command_type="UpsertSingletonInstance",
                        payload=dict(ch.payload),
                    )
                )
            else:
                steps.append(
                    BatchStepInput(
                        ref=ch.ref,
                        command_type=ch.command_type,
                        payload=dict(ch.payload),
                    )
                )

        existing_notes = repo.list_notes(world_id, include_deleted=False)

        # Update canonical encyclopedia summaries for affected sections atomically (never overwrites manual author notes!)
        for cu in body.canonical_updates:
            sec_tag = f"domain:{cu.section}"
            existing_canon = next(
                (
                    n
                    for n in existing_notes
                    if sec_tag in n.tags and "kind:canonical-summary" in n.tags
                ),
                None,
            )
            steps.append(
                BatchStepInput(
                    ref=None,
                    command_type="UpsertNote",
                    payload={
                        "note_id": existing_canon.note_id if existing_canon else None,
                        "title": f"{cu.section.capitalize()} — Canonical Summary",
                        "body_md": cu.summary_md,
                        "tags": [sec_tag, "kind:canonical-summary"],
                        "attachments": [{"target_kind": "world", "target_id": world_id}],
                    },
                )
            )

        domain_tag = f"domain:{body.domain}"
        domain_title = "Shape World" if body.domain == "world" else body.domain.capitalize()

        # Persist the author instruction (for Shape World) or domain description note atomically
        if body.description is not None and body.description.strip():
            if body.domain == "world":
                steps.append(
                    BatchStepInput(
                        ref=None,
                        command_type="UpsertNote",
                        payload={
                            "title": f"Author Instruction — {body.label}",
                            "body_md": body.description,
                            "tags": ["kind:author-instruction", "shape-world"],
                            "attachments": [{"target_kind": "world", "target_id": world_id}],
                        },
                    )
                )
            else:
                steps.append(
                    BatchStepInput(
                        ref=None,
                        command_type="UpsertNote",
                        payload={
                            "note_id": body.description_note_id,
                            "title": f"{domain_title} Description",
                            "body_md": body.description,
                            "tags": [domain_tag, "world-description"],
                            "attachments": [{"target_kind": "world", "target_id": world_id}],
                        },
                    )
                )

        # Record AI assumptions and provenance using existing Notes mechanism
        if body.assumptions:
            assumption_lines = "\n".join(f"- {a}" for a in body.assumptions)
            summary_block = f"{body.summary}\n\n" if body.summary.strip() else ""
            steps.append(
                BatchStepInput(
                    ref=None,
                    command_type="UpsertNote",
                    payload={
                        "title": f"{domain_title} Assumptions — {body.label}",
                        "body_md": f"{summary_block}### AI Assumptions\n{assumption_lines}",
                        "tags": [domain_tag, "ai-assumptions"],
                        "attachments": [{"target_kind": "world", "target_id": world_id}],
                    },
                )
            )

        if not steps:
            return {
                "world_id": world_id,
                "event_seq": repo.get_undo_state(world_id).last_event_seq,
                "command_type": "RegisterArchetype",
                "data": {"registered_archetypes": registered_archetypes},
            }

        res = bus.execute(
            ExecuteCommandBatchCommand(
                world_id=world_id,
                label=body.label or f"Apply {domain_title} interpretation",
                steps=steps,
            )
        )
        if touched_terrain:
            runner.recalculate(world_id, only_dirty=True)
        out = res.model_dump(mode="json")
        if registered_archetypes:
            out["data"]["registered_archetypes"] = registered_archetypes
        return out

    dist_dir = Path(__file__).resolve().parents[3] / "studio-web" / "dist"
    if dist_dir.is_dir():
        app.mount("/", StaticFiles(directory=str(dist_dir), html=True), name="studio-web")

    return app
