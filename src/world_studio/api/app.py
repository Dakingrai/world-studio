"""FastAPI application exposing World Studio's Single Command Layer and ReadRepositories."""

from __future__ import annotations

import base64
import os
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from world_studio.core.commands.bus import CommandBus
from world_studio.core.commands.models import (
    ActivateChunksCommand,
    CreateDefinitionCommand,
    CreateInstanceCommand,
    CreateRasterLayerCommand,
    CreateWorldCommand,
    DeleteInstanceCommand,
    RasterChunkInput,
    RasterPatchCommand,
    RedoCommand,
    RegisterArchetypeCommand,
    UndoCommand,
    UpdateInstanceCommand,
    UpsertSingletonInstanceCommand,
)
from world_studio.core.errors import (
    ConflictError,
    NotFoundError,
    ValidationError,
    WorldStudioError,
)
from world_studio.core.types import PlanarGeometry
from world_studio.persistence.db import Database
from world_studio.persistence.queries import ReadRepository
from world_studio.persistence.schema import initialize_database
from world_studio.spatial.brush import compute_brush_stroke_patch
from world_studio.spatial.coords import BBox


# --- HTTP Request Bodies ---
class CreateWorldRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    world_id: str | None = None
    name: str = Field(min_length=1)
    description: str = ""
    chunk_size_m: float = 256.0
    prng_seed: int = 1
    seconds_per_tick: float = Field(default=3600.0, gt=0.0)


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


class UpsertSingletonRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    archetype_version: int | None = None
    name: str | None = None
    properties: dict[str, Any] = Field(default_factory=dict)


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
        else:
            status = 400
        return JSONResponse(
            status_code=status,
            content={"error": exc.__class__.__name__, "detail": str(exc)},
        )

    @app.get("/api/health")
    def get_health() -> dict[str, str]:
        return {"status": "ok"}

    # --- Worlds ---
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

    # --- Archetypes & Definitions ---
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

    @app.get("/api/worlds/{world_id}/definitions")
    def list_definitions(world_id: str, include_archived: bool = False) -> list[dict[str, Any]]:
        repo.get_world(world_id)
        return [
            d.model_dump(mode="json")
            for d in repo.list_definitions(world_id, include_archived=include_archived)
        ]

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
        return repo.get_definition(
            world_id, str(res.data["definition_id"]), int(res.data["definition_version"])
        ).model_dump(mode="json")

    # --- Instances & Singleton Fundamentals ---
    @app.get("/api/worlds/{world_id}/instances")
    def list_instances(
        world_id: str,
        archetype_id: str | None = None,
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
            items = repo.list_instances(world_id, archetype_id=archetype_id)
        return [i.model_dump(mode="json") for i in items]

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

    @app.get("/api/worlds/{world_id}/spatial/inspect")
    def inspect_spatial_point(
        world_id: str,
        x_m: float = Query(...),
        y_m: float = Query(...),
        hit_radius_m: float = Query(default=8.0, ge=0.0),
    ) -> dict[str, Any]:
        return repo.inspect_point(world_id, x_m, y_m, hit_radius_m=hit_radius_m)

    # --- History & Non-Destructive Undo/Redo ---
    @app.get("/api/worlds/{world_id}/history")
    def get_history(world_id: str) -> dict[str, Any]:
        repo.get_world(world_id)
        return {
            "undo_state": repo.get_undo_state(world_id).model_dump(mode="json"),
            "events": [e.model_dump(mode="json") for e in repo.list_events(world_id)],
        }

    @app.post("/api/worlds/{world_id}/history/undo")
    def undo_last(world_id: str) -> dict[str, Any]:
        res = bus.execute(UndoCommand(world_id=world_id))
        return res.model_dump(mode="json")

    @app.post("/api/worlds/{world_id}/history/redo")
    def redo_last(world_id: str) -> dict[str, Any]:
        res = bus.execute(RedoCommand(world_id=world_id))
        return res.model_dump(mode="json")

    dist_dir = Path(__file__).resolve().parents[3] / "studio-web" / "dist"
    if dist_dir.is_dir():
        app.mount("/", StaticFiles(directory=str(dist_dir), html=True), name="studio-web")

    return app
