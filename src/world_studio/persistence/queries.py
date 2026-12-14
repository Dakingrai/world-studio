"""Read-only SQLite query repositories (safe for API, Simulation, Export, and CommandBus)."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from world_studio.core.clock import CalendarReadout, WorldClockState, resolve_calendar_readout
from world_studio.core.errors import NotFoundError
from world_studio.core.types import GeometryType, PlanarGeometry, ProvenanceValue
from world_studio.persistence.db import Database
from world_studio.schemas_entities.models import (
    ArchetypeSpec,
    DefinitionRecord,
    DefinitionStatusRecord,
    EventRecord,
    InstanceRecord,
    NoteAttachment,
    NoteRecord,
    RasterLayerRecord,
    RegisteredArchetype,
    RelationshipRecord,
    RuleConfigRecord,
    RuleExecutionSnapshot,
    SnapshotRecord,
    UndoStateRecord,
    WorldRecord,
)
from world_studio.schemas_entities.semantics import FieldSemantic
from world_studio.spatial.coords import BBox, world_to_chunk, world_to_chunk_cell
from world_studio.spatial.geometry import distance_point_to_geometry
from world_studio.spatial.raster import RasterTile, decode_wsr1, decompress_wsr1, encode_wsr1


def _parse_provenance_map(raw_json: str) -> dict[str, ProvenanceValue]:
    data = json.loads(raw_json)
    return {k: ProvenanceValue.model_validate(v) for k, v in data.items()}


def _row_to_world(row: sqlite3.Row) -> WorldRecord:
    return WorldRecord(
        world_id=row["world_id"],
        name=row["name"],
        description=row["description"],
        schema_format_version=row["schema_format_version"],
        chunk_size_m=row["chunk_size_m"],
        prng_seed=row["prng_seed"],
        parent_world_id=row["parent_world_id"],
        branched_from_event_seq=row["branched_from_event_seq"],
        branched_from_snapshot_id=row["branched_from_snapshot_id"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _row_to_clock(row: sqlite3.Row) -> WorldClockState:
    prng = json.loads(row["prng_state_json"])
    sched = json.loads(row["scheduled_events_json"])
    return WorldClockState(
        world_id=row["world_id"],
        current_tick=row["current_tick"],
        seconds_per_tick=row["seconds_per_tick"],
        is_paused=bool(row["is_paused"]),
        prng_seed=int(prng["prng_seed"]),
        prng_step_counter=int(prng.get("prng_step_counter", 0)),
        scheduled_events=sched,
        auto_snapshot_interval_ticks=prng.get("auto_snapshot_interval_ticks"),
        auto_snapshot_keep_recent=int(prng.get("auto_snapshot_keep_recent", 10)),
        auto_snapshot_keep_one_per_season=bool(
            prng.get("auto_snapshot_keep_one_per_season", True)
        ),
    )


def _row_to_archetype(row: sqlite3.Row) -> RegisteredArchetype:
    return RegisteredArchetype(
        world_id=row["world_id"],
        archetype_id=row["archetype_id"],
        archetype_version=row["archetype_version"],
        spec=ArchetypeSpec.model_validate(json.loads(row["spec_json"])),
        spec_sha256=row["spec_sha256"],
        source_filename=row["source_filename"],
        registered_event_seq=row["registered_event_seq"],
        registered_at=row["registered_at"],
    )


def _row_to_definition(row: sqlite3.Row) -> DefinitionRecord:
    return DefinitionRecord(
        world_id=row["world_id"],
        definition_id=row["definition_id"],
        definition_version=row["definition_version"],
        archetype_id=row["archetype_id"],
        archetype_version=row["archetype_version"],
        name=row["name"],
        slug=row["slug"],
        properties=_parse_provenance_map(row["properties_json"]),
        created_event_seq=row["created_event_seq"],
        created_at=row["created_at"],
    )


def _row_to_definition_status(row: sqlite3.Row) -> DefinitionStatusRecord:
    return DefinitionStatusRecord(
        world_id=row["world_id"],
        definition_id=row["definition_id"],
        definition_version=row["definition_version"],
        is_archived=bool(row["is_archived"]),
        is_retracted=bool(row["is_retracted"]),
        updated_event_seq=row["updated_event_seq"],
        updated_at=row["updated_at"],
    )


def _row_to_instance(row: sqlite3.Row, geom_row: sqlite3.Row | None) -> InstanceRecord:
    geom: PlanarGeometry | None = None
    if geom_row is not None:
        geom = PlanarGeometry(
            geometry_type=GeometryType(geom_row["geometry_type"]),
            coordinates=json.loads(geom_row["geometry_json"]),
            min_x=geom_row["min_x"],
            min_y=geom_row["min_y"],
            max_x=geom_row["max_x"],
            max_y=geom_row["max_y"],
        )
    return InstanceRecord(
        world_id=row["world_id"],
        instance_id=row["instance_id"],
        archetype_id=row["archetype_id"],
        archetype_version=row["archetype_version"],
        definition_id=row["definition_id"],
        definition_version=row["definition_version"],
        is_singleton=bool(row["is_singleton"]),
        name=row["name"],
        properties=_parse_provenance_map(row["properties_json"]),
        geometry=geom,
        is_deleted=bool(row["is_deleted"]),
        created_event_seq=row["created_event_seq"],
        updated_event_seq=row["updated_event_seq"],
    )


def _row_to_event(row: sqlite3.Row) -> EventRecord:
    rule_snap = (
        RuleExecutionSnapshot.model_validate(json.loads(row["rule_snapshot_json"]))
        if row["rule_snapshot_json"] is not None
        else None
    )
    return EventRecord(
        world_id=row["world_id"],
        seq=row["seq"],
        event_id=row["event_id"],
        command_type=row["command_type"],
        actor_kind=row["actor_kind"],
        simulation_mode=row["simulation_mode"],
        world_tick=row["world_tick"],
        created_at=row["created_at"],
        undoable=bool(row["undoable"]),
        reverts_seq=row["reverts_seq"],
        reapplies_seq=row["reapplies_seq"],
        affected_targets=json.loads(row["affected_targets_json"]),
        forward_payload=json.loads(row["forward_payload_json"]),
        inverse_payload=(
            json.loads(row["inverse_payload_json"])
            if row["inverse_payload_json"] is not None
            else None
        ),
        rule_snapshot=rule_snap,
        event_sha256=row["event_sha256"],
    )


class ReadRepository:
    """Read-only query interface over SQLite (query_only=ON unless wrapping an active tx conn)."""

    def __init__(self, db: Database, *, _bound_conn: sqlite3.Connection | None = None) -> None:
        self._db = db
        self._bound_conn = _bound_conn

    @classmethod
    def on_connection(cls, db: Database, conn: sqlite3.Connection) -> ReadRepository:
        return cls(db, _bound_conn=conn)

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        if self._bound_conn is not None:
            yield self._bound_conn
        else:
            with self._db.read_connection() as conn:
                yield conn

    @contextmanager
    def snapshot_session(self) -> Iterator[ReadRepository]:
        """Bind multiple read queries to a single consistent point-in-time read connection."""
        if self._bound_conn is not None:
            yield self
            return
        with self._db.read_connection() as conn:
            conn.execute("BEGIN DEFERRED")
            try:
                yield ReadRepository.on_connection(self._db, conn)
            finally:
                conn.execute("ROLLBACK")

    # --- Worlds & Clock ---
    def list_worlds(self) -> list[WorldRecord]:
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM worlds ORDER BY created_at, world_id").fetchall()
            return [_row_to_world(r) for r in rows]

    def get_world(self, world_id: str) -> WorldRecord:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM worlds WHERE world_id = ?", (world_id,)).fetchone()
            if row is None:
                raise NotFoundError(f"World '{world_id}' not found")
            return _row_to_world(row)

    def get_world_clock(self, world_id: str) -> WorldClockState:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM world_clock WHERE world_id = ?", (world_id,)
            ).fetchone()
            if row is None:
                raise NotFoundError(f"World clock for '{world_id}' not found")
            return _row_to_clock(row)

    def get_calendar_readout(
        self, world_id: str, *, calendar_archetype_id: str | None = None
    ) -> CalendarReadout:
        clock = self.get_world_clock(world_id)
        singletons = (
            [s for s in [self.find_singleton_instance(world_id, calendar_archetype_id)] if s]
            if calendar_archetype_id is not None
            else self.list_instances(world_id, only_singletons=True)
        )
        day_len_pv: ProvenanceValue | None = None
        days_per_year_pv: ProvenanceValue | None = None
        seasons_pv: ProvenanceValue | None = None

        for inst in sorted(singletons, key=lambda s: s.archetype_id):
            try:
                arch = self.get_archetype(world_id, inst.archetype_id, inst.archetype_version)
            except NotFoundError:
                continue
            for f in arch.spec.instance_fields:
                if f.semantics == FieldSemantic.DAY_LENGTH and day_len_pv is None:
                    day_len_pv = inst.properties.get(f.name)
                elif f.semantics == FieldSemantic.DAYS_PER_YEAR and days_per_year_pv is None:
                    days_per_year_pv = inst.properties.get(f.name)
                elif f.semantics == FieldSemantic.SEASONS and seasons_pv is None:
                    seasons_pv = inst.properties.get(f.name)

        return resolve_calendar_readout(
            clock,
            day_length_pv=day_len_pv,
            days_per_year_pv=days_per_year_pv,
            seasons_pv=seasons_pv,
        )

    def get_calendar_semantic_pvs(
        self, world_id: str
    ) -> tuple[ProvenanceValue | None, ProvenanceValue | None, ProvenanceValue | None]:
        """Resolve (day_length_pv, days_per_year_pv, seasons_pv) across registered singletons."""
        day_len_pv: ProvenanceValue | None = None
        days_per_year_pv: ProvenanceValue | None = None
        seasons_pv: ProvenanceValue | None = None
        for inst in sorted(
            self.list_instances(world_id, only_singletons=True), key=lambda s: s.archetype_id
        ):
            try:
                arch = self.get_archetype(world_id, inst.archetype_id, inst.archetype_version)
            except NotFoundError:
                continue
            for f in arch.spec.instance_fields:
                if f.semantics == FieldSemantic.DAY_LENGTH and day_len_pv is None:
                    day_len_pv = inst.properties.get(f.name)
                elif f.semantics == FieldSemantic.DAYS_PER_YEAR and days_per_year_pv is None:
                    days_per_year_pv = inst.properties.get(f.name)
                elif f.semantics == FieldSemantic.SEASONS and seasons_pv is None:
                    seasons_pv = inst.properties.get(f.name)
        return day_len_pv, days_per_year_pv, seasons_pv

    def list_archetypes(self, world_id: str) -> list[RegisteredArchetype]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT * FROM registered_archetypes
                WHERE world_id = ?
                ORDER BY archetype_id, archetype_version
                """,
                (world_id,),
            ).fetchall()
            return [_row_to_archetype(r) for r in rows]

    def list_archetype_versions(
        self, world_id: str, archetype_id: str
    ) -> list[RegisteredArchetype]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT * FROM registered_archetypes
                WHERE world_id = ? AND archetype_id = ?
                ORDER BY archetype_version
                """,
                (world_id, archetype_id),
            ).fetchall()
            return [_row_to_archetype(r) for r in rows]

    def get_archetype(
        self, world_id: str, archetype_id: str, archetype_version: int | None = None
    ) -> RegisteredArchetype:
        with self._conn() as conn:
            if archetype_version is None:
                row = conn.execute(
                    """
                    SELECT * FROM registered_archetypes
                    WHERE world_id = ? AND archetype_id = ?
                    ORDER BY archetype_version DESC LIMIT 1
                    """,
                    (world_id, archetype_id),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT * FROM registered_archetypes
                    WHERE world_id = ? AND archetype_id = ? AND archetype_version = ?
                    """,
                    (world_id, archetype_id, archetype_version),
                ).fetchone()
            if row is None:
                ver_label = f"@v{archetype_version}" if archetype_version is not None else ""
                raise NotFoundError(
                    f"Archetype '{archetype_id}{ver_label}' not found in world '{world_id}'"
                )
            return _row_to_archetype(row)

    # --- Definitions & Status ---
    def list_definitions(
        self,
        world_id: str,
        *,
        include_archived: bool = False,
        include_retracted: bool = False,
    ) -> list[DefinitionRecord]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT d.*,
                       COALESCE(s.is_archived, 0) AS is_archived,
                       COALESCE(s.is_retracted, 0) AS is_retracted
                FROM definitions d
                LEFT JOIN definition_status s
                  ON d.world_id = s.world_id
                 AND d.definition_id = s.definition_id
                 AND d.definition_version = s.definition_version
                WHERE d.world_id = ?
                ORDER BY d.definition_id, d.definition_version
                """,
                (world_id,),
            ).fetchall()
            result: list[DefinitionRecord] = []
            for r in rows:
                if not include_retracted and bool(r["is_retracted"]):
                    continue
                if not include_archived and bool(r["is_archived"]):
                    continue
                result.append(_row_to_definition(r))
            return result

    def list_all_definition_statuses(self, world_id: str) -> list[DefinitionStatusRecord]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT * FROM definition_status
                WHERE world_id = ?
                ORDER BY definition_id, definition_version
                """,
                (world_id,),
            ).fetchall()
            return [_row_to_definition_status(r) for r in rows]

    def get_definition(
        self,
        world_id: str,
        definition_id: str,
        definition_version: int | None = None,
        *,
        include_retracted: bool = False,
    ) -> DefinitionRecord:
        with self._conn() as conn:
            if definition_version is None:
                rows = conn.execute(
                    """
                    SELECT d.*, s.is_retracted
                    FROM definitions d
                    JOIN definition_status s
                      ON d.world_id = s.world_id
                     AND d.definition_id = s.definition_id
                     AND d.definition_version = s.definition_version
                    WHERE d.world_id = ? AND d.definition_id = ?
                    ORDER BY d.definition_version DESC
                    """,
                    (world_id, definition_id),
                ).fetchall()
                row = next(
                    (r for r in rows if include_retracted or not bool(r["is_retracted"])),
                    None,
                )
            else:
                row = conn.execute(
                    """
                    SELECT d.*, s.is_retracted
                    FROM definitions d
                    JOIN definition_status s
                      ON d.world_id = s.world_id
                     AND d.definition_id = s.definition_id
                     AND d.definition_version = s.definition_version
                    WHERE d.world_id = ? AND d.definition_id = ? AND d.definition_version = ?
                    """,
                    (world_id, definition_id, definition_version),
                ).fetchone()
                if row is not None and not include_retracted and bool(row["is_retracted"]):
                    row = None
            if row is None:
                ver = f"@v{definition_version}" if definition_version is not None else ""
                raise NotFoundError(f"Definition '{definition_id}{ver}' not found")
            return _row_to_definition(row)

    def get_definition_status(
        self, world_id: str, definition_id: str, definition_version: int
    ) -> DefinitionStatusRecord:
        with self._conn() as conn:
            row = conn.execute(
                """
                SELECT * FROM definition_status
                WHERE world_id = ? AND definition_id = ? AND definition_version = ?
                """,
                (world_id, definition_id, definition_version),
            ).fetchone()
            if row is None:
                raise NotFoundError(
                    f"Definition status for '{definition_id}@v{definition_version}' not found"
                )
            return _row_to_definition_status(row)

    def max_definition_version(self, world_id: str, definition_id: str) -> int:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT MAX(definition_version) AS m FROM definitions WHERE world_id = ? AND definition_id = ?",
                (world_id, definition_id),
            ).fetchone()
            return int(row["m"]) if row is not None and row["m"] is not None else 0

    # --- Instances & Geometries ---
    def get_instance(
        self, world_id: str, instance_id: str, *, include_deleted: bool = False
    ) -> InstanceRecord:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM instances WHERE world_id = ? AND instance_id = ?",
                (world_id, instance_id),
            ).fetchone()
            if row is None or (not include_deleted and bool(row["is_deleted"])):
                raise NotFoundError(f"Instance '{instance_id}' not found in world '{world_id}'")
            geom_row = conn.execute(
                "SELECT * FROM instance_geometries WHERE world_id = ? AND instance_id = ?",
                (world_id, instance_id),
            ).fetchone()
            return _row_to_instance(row, geom_row)

    def find_singleton_instance(self, world_id: str, archetype_id: str) -> InstanceRecord | None:
        with self._conn() as conn:
            row = conn.execute(
                """
                SELECT * FROM instances
                WHERE world_id = ? AND archetype_id = ? AND is_singleton = 1 AND is_deleted = 0
                """,
                (world_id, archetype_id),
            ).fetchone()
            if row is None:
                return None
            return _row_to_instance(row, None)

    def list_instances(
        self,
        world_id: str,
        *,
        archetype_id: str | None = None,
        definition_id: str | None = None,
        definition_version: int | None = None,
        only_singletons: bool = False,
        include_deleted: bool = False,
    ) -> list[InstanceRecord]:
        with self._conn() as conn:
            clauses = ["world_id = ?"]
            params: list[Any] = [world_id]
            if not include_deleted:
                clauses.append("is_deleted = 0")
            if archetype_id is not None:
                clauses.append("archetype_id = ?")
                params.append(archetype_id)
            if definition_id is not None:
                clauses.append("definition_id = ?")
                params.append(definition_id)
            if definition_version is not None:
                clauses.append("definition_version = ?")
                params.append(definition_version)
            if only_singletons:
                clauses.append("is_singleton = 1")
            sql = f"SELECT * FROM instances WHERE {' AND '.join(clauses)} ORDER BY instance_id"
            rows = conn.execute(sql, tuple(params)).fetchall()
            geom_rows = {
                r["instance_id"]: r
                for r in conn.execute(
                    "SELECT * FROM instance_geometries WHERE world_id = ?", (world_id,)
                ).fetchall()
            }
            return [_row_to_instance(r, geom_rows.get(r["instance_id"])) for r in rows]

    def query_instances_in_bbox(
        self,
        world_id: str,
        bbox: BBox,
        *,
        archetype_id: str | None = None,
    ) -> list[InstanceRecord]:
        """Fast spatial bounding-box query using idx_instance_geometries_bbox."""
        with self._conn() as conn:
            sql = """
                SELECT i.*
                FROM instance_geometries g
                JOIN instances i
                  ON g.world_id = i.world_id AND g.instance_id = i.instance_id
                WHERE g.world_id = ?
                  AND i.is_deleted = 0
                  AND g.max_x >= ? AND g.min_x <= ?
                  AND g.max_y >= ? AND g.min_y <= ?
            """
            params: list[Any] = [world_id, bbox.min_x, bbox.max_x, bbox.min_y, bbox.max_y]
            if archetype_id is not None:
                sql += " AND i.archetype_id = ?"
                params.append(archetype_id)
            sql += " ORDER BY i.instance_id"
            rows = conn.execute(sql, tuple(params)).fetchall()
            geom_rows = {
                r["instance_id"]: r
                for r in conn.execute(
                    "SELECT * FROM instance_geometries WHERE world_id = ?", (world_id,)
                ).fetchall()
            }
            return [_row_to_instance(r, geom_rows.get(r["instance_id"])) for r in rows]

    # --- Relationships & Notes ---
    def list_relationships(
        self, world_id: str, *, include_deleted: bool = False
    ) -> list[RelationshipRecord]:
        with self._conn() as conn:
            sql = "SELECT * FROM relationships WHERE world_id = ?"
            if not include_deleted:
                sql += " AND is_deleted = 0"
            sql += " ORDER BY relationship_id"
            rows = conn.execute(sql, (world_id,)).fetchall()
            return [
                RelationshipRecord(
                    world_id=r["world_id"],
                    relationship_id=r["relationship_id"],
                    rel_type=r["rel_type"],
                    source_kind=r["source_kind"],
                    source_id=r["source_id"],
                    target_kind=r["target_kind"],
                    target_id=r["target_id"],
                    properties=json.loads(r["properties_json"]),
                    is_deleted=bool(r["is_deleted"]),
                    created_event_seq=r["created_event_seq"],
                    updated_event_seq=r["updated_event_seq"],
                )
                for r in rows
            ]

    def get_relationship(
        self, world_id: str, relationship_id: str, *, include_deleted: bool = False
    ) -> RelationshipRecord:
        with self._conn() as conn:
            r = conn.execute(
                "SELECT * FROM relationships WHERE world_id = ? AND relationship_id = ?",
                (world_id, relationship_id),
            ).fetchone()
            if r is None or (not include_deleted and bool(r["is_deleted"])):
                raise NotFoundError(f"Relationship '{relationship_id}' not found")
            return RelationshipRecord(
                world_id=r["world_id"],
                relationship_id=r["relationship_id"],
                rel_type=r["rel_type"],
                source_kind=r["source_kind"],
                source_id=r["source_id"],
                target_kind=r["target_kind"],
                target_id=r["target_id"],
                properties=json.loads(r["properties_json"]),
                is_deleted=bool(r["is_deleted"]),
                created_event_seq=r["created_event_seq"],
                updated_event_seq=r["updated_event_seq"],
            )

    def list_notes(
        self,
        world_id: str,
        *,
        tag: str | None = None,
        target_kind: str | None = None,
        target_id: str | None = None,
        include_deleted: bool = False,
    ) -> list[NoteRecord]:
        with self._conn() as conn:
            sql = "SELECT * FROM notes WHERE world_id = ?"
            if not include_deleted:
                sql += " AND is_deleted = 0"
            sql += " ORDER BY note_id"
            rows = conn.execute(sql, (world_id,)).fetchall()
            notes = [
                NoteRecord(
                    world_id=r["world_id"],
                    note_id=r["note_id"],
                    title=r["title"],
                    body_md=r["body_md"],
                    tags=json.loads(r["tags_json"]),
                    attachments=[
                        NoteAttachment.model_validate(a) for a in json.loads(r["attachments_json"])
                    ],
                    is_deleted=bool(r["is_deleted"]),
                    created_event_seq=r["created_event_seq"],
                    updated_event_seq=r["updated_event_seq"],
                )
                for r in rows
            ]
            if tag is not None:
                notes = [n for n in notes if tag in n.tags]
            if target_kind is not None or target_id is not None:
                notes = [
                    n
                    for n in notes
                    if any(
                        (target_kind is None or a.target_kind == target_kind)
                        and (target_id is None or a.target_id == target_id)
                        for a in n.attachments
                    )
                ]
            return notes

    def get_note(self, world_id: str, note_id: str, *, include_deleted: bool = False) -> NoteRecord:
        with self._conn() as conn:
            r = conn.execute(
                "SELECT * FROM notes WHERE world_id = ? AND note_id = ?",
                (world_id, note_id),
            ).fetchone()
            if r is None or (not include_deleted and bool(r["is_deleted"])):
                raise NotFoundError(f"Note '{note_id}' not found")
            return NoteRecord(
                world_id=r["world_id"],
                note_id=r["note_id"],
                title=r["title"],
                body_md=r["body_md"],
                tags=json.loads(r["tags_json"]),
                attachments=[
                    NoteAttachment.model_validate(a) for a in json.loads(r["attachments_json"])
                ],
                is_deleted=bool(r["is_deleted"]),
                created_event_seq=r["created_event_seq"],
                updated_event_seq=r["updated_event_seq"],
            )

    # --- Spatial & Rules ---
    def list_active_chunks(self, world_id: str) -> list[tuple[int, int]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT cx, cy FROM active_chunks WHERE world_id = ? AND is_active = 1 ORDER BY cx, cy",
                (world_id,),
            ).fetchall()
            return [(int(r["cx"]), int(r["cy"])) for r in rows]

    def list_all_chunk_records(self, world_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT cx, cy, is_active, activated_event_seq FROM active_chunks WHERE world_id = ? ORDER BY cx, cy",
                (world_id,),
            ).fetchall()
            return [
                {
                    "cx": int(r["cx"]),
                    "cy": int(r["cy"]),
                    "is_active": bool(r["is_active"]),
                    "activated_event_seq": int(r["activated_event_seq"]),
                }
                for r in rows
            ]

    def list_raster_layers(self, world_id: str) -> list[RasterLayerRecord]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM raster_layers WHERE world_id = ? ORDER BY layer_id", (world_id,)
            ).fetchall()
            return [
                RasterLayerRecord(
                    world_id=r["world_id"],
                    layer_id=r["layer_id"],
                    name=r["name"],
                    kind=r["kind"],
                    cell_size_m=r["cell_size_m"],
                    si_unit=r["si_unit"],
                    value_min=r["value_min"],
                    value_max=r["value_max"],
                    producing_rule_id=r["producing_rule_id"],
                    producing_rule_version=r["producing_rule_version"],
                    target_definition_id=r["target_definition_id"],
                    target_definition_version=r["target_definition_version"],
                    created_event_seq=r["created_event_seq"],
                )
                for r in rows
            ]

    def list_raster_chunk_refs(self, world_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT layer_id, plane, cx, cy, blob_sha256, updated_event_seq
                FROM raster_chunk_refs
                WHERE world_id = ?
                ORDER BY layer_id, plane, cx, cy
                """,
                (world_id,),
            ).fetchall()
            return [
                {
                    "layer_id": r["layer_id"],
                    "plane": r["plane"],
                    "cx": int(r["cx"]),
                    "cy": int(r["cy"]),
                    "blob_sha256": r["blob_sha256"],
                    "updated_event_seq": int(r["updated_event_seq"]),
                }
                for r in rows
            ]

    def list_world_raster_blob_shas(self, world_id: str) -> list[str]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT blob_sha256 FROM world_raster_blobs WHERE world_id = ? ORDER BY blob_sha256",
                (world_id,),
            ).fetchall()
            return [str(r["blob_sha256"]) for r in rows]

    def get_raster_blob(self, blob_sha256: str) -> dict[str, Any]:
        with self._conn() as conn:
            r = conn.execute(
                "SELECT * FROM raster_blobs WHERE blob_sha256 = ?", (blob_sha256,)
            ).fetchone()
            if r is None:
                raise NotFoundError(f"Raster blob '{blob_sha256}' not found")
            return {
                "blob_sha256": r["blob_sha256"],
                "encoding": r["encoding"],
                "cells_per_side": int(r["cells_per_side"]),
                "raw_byte_len": int(r["raw_byte_len"]),
                "data": bytes(r["data"]),
            }

    def get_raster_layer(self, world_id: str, layer_id: str) -> RasterLayerRecord:
        for ly in self.list_raster_layers(world_id):
            if ly.layer_id == layer_id:
                return ly
        raise NotFoundError(f"Raster layer '{layer_id}' not found in world '{world_id}'")

    def get_raster_chunk_tile(
        self, world_id: str, layer_id: str, plane: str, cx: int, cy: int
    ) -> RasterTile | None:
        with self._conn() as conn:
            r = conn.execute(
                """
                SELECT b.data
                FROM raster_chunk_refs ref
                JOIN raster_blobs b ON ref.blob_sha256 = b.blob_sha256
                WHERE ref.world_id = ? AND ref.layer_id = ? AND ref.plane = ?
                  AND ref.cx = ? AND ref.cy = ?
                """,
                (world_id, layer_id, plane, cx, cy),
            ).fetchone()
            if r is None:
                return None
            return decode_wsr1(decompress_wsr1(bytes(r["data"])))

    def get_derived_cache_tile(
        self, world_id: str, layer_id: str, cx: int, cy: int
    ) -> RasterTile | None:
        with self._conn() as conn:
            r = conn.execute(
                """
                SELECT data, is_dirty FROM derived_raster_cache
                WHERE world_id = ? AND layer_id = ? AND cx = ? AND cy = ?
                """,
                (world_id, layer_id, cx, cy),
            ).fetchone()
            if r is None or r["data"] is None:
                return None
            return decode_wsr1(decompress_wsr1(bytes(r["data"])))

    def list_derived_cache_metadata(self, world_id: str) -> list[dict[str, Any]]:
        """List lightweight derived_raster_cache metadata without reading or decompressing blobs."""
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT layer_id, cx, cy, cells_per_side, blob_sha256, is_dirty,
                       rule_id, rule_version, params_hash, computed_at_event_seq
                FROM derived_raster_cache
                WHERE world_id = ?
                ORDER BY layer_id, cx, cy
                """,
                (world_id,),
            ).fetchall()
            return [
                {
                    "layer_id": str(r["layer_id"]),
                    "cx": int(r["cx"]),
                    "cy": int(r["cy"]),
                    "cells_per_side": int(r["cells_per_side"]),
                    "blob_sha256": r["blob_sha256"],
                    "is_dirty": bool(r["is_dirty"]),
                    "rule_id": r["rule_id"],
                    "rule_version": r["rule_version"],
                    "params_hash": r["params_hash"],
                    "computed_at_event_seq": (
                        int(r["computed_at_event_seq"])
                        if r["computed_at_event_seq"] is not None
                        else None
                    ),
                }
                for r in rows
            ]

    def list_effective_layer_wsr_chunks(
        self,
        world_id: str,
        layer_id: str,
        *,
        cx_min: int | None = None,
        cx_max: int | None = None,
        cy_min: int | None = None,
        cy_max: int | None = None,
    ) -> list[dict[str, Any]]:
        """Return effective WSR1 bytes per populated active chunk for map rendering."""
        import numpy as np

        layer = self.get_raster_layer(world_id, layer_id)
        active = self.list_active_chunks(world_id)
        out: list[dict[str, Any]] = []
        for cx, cy in active:
            if cx_min is not None and cx < cx_min:
                continue
            if cx_max is not None and cx > cx_max:
                continue
            if cy_min is not None and cy < cy_min:
                continue
            if cy_max is not None and cy > cy_max:
                continue
            if layer.kind == "authored":
                tile = self.get_raster_chunk_tile(world_id, layer_id, "authored", cx, cy)
                if tile is not None and bool(np.any(tile.valid)):
                    out.append({"cx": cx, "cy": cy, "wsr1_bytes": encode_wsr1(tile)})
            else:
                derived_tile = self.get_derived_cache_tile(world_id, layer_id, cx, cy)
                pin_tile = self.get_raster_chunk_tile(world_id, layer_id, "pin_override", cx, cy)
                if derived_tile is None and pin_tile is None:
                    continue
                base = derived_tile if derived_tile is not None else pin_tile
                assert base is not None
                vals = base.values.copy()
                valid = base.valid.copy()
                if derived_tile is not None and pin_tile is not None:
                    vals = np.where(pin_tile.valid, pin_tile.values, derived_tile.values).astype(
                        np.float32
                    )
                    valid = derived_tile.valid | pin_tile.valid
                if bool(np.any(valid)):
                    out.append(
                        {"cx": cx, "cy": cy, "wsr1_bytes": encode_wsr1(RasterTile(vals, valid))}
                    )
        return out

    def inspect_point(
        self,
        world_id: str,
        x_m: float,
        y_m: float,
        *,
        hit_radius_m: float = 8.0,
    ) -> dict[str, Any]:
        """Inspect chunk status, all raster values/provenance, and nearby spatial instances at (x_m, y_m)."""
        world = self.get_world(world_id)
        cx, cy = world_to_chunk(x_m, y_m, world.chunk_size_m)
        is_active = (cx, cy) in set(self.list_active_chunks(world_id))

        rasters_out: dict[str, Any] = {}
        for ly in self.list_raster_layers(world_id):
            _, _, col, row = world_to_chunk_cell(x_m, y_m, world.chunk_size_m, ly.cell_size_m)
            if not is_active:
                rasters_out[ly.layer_id] = {
                    "layer_id": ly.layer_id,
                    "name": ly.name,
                    "si_unit": ly.si_unit,
                    "epistemic_state": "unknown",
                    "value": None,
                    "simulated_value": None,
                    "cell": [col, row],
                }
                continue
            if ly.kind == "authored":
                tile = self.get_raster_chunk_tile(world_id, ly.layer_id, "authored", cx, cy)
                if tile is not None and bool(tile.valid[row, col]):
                    val = float(tile.values[row, col])
                    rasters_out[ly.layer_id] = {
                        "layer_id": ly.layer_id,
                        "name": ly.name,
                        "si_unit": ly.si_unit,
                        "epistemic_state": "authored",
                        "value": 0.0 if val == 0.0 else val,
                        "simulated_value": None,
                        "cell": [col, row],
                    }
                else:
                    rasters_out[ly.layer_id] = {
                        "layer_id": ly.layer_id,
                        "name": ly.name,
                        "si_unit": ly.si_unit,
                        "epistemic_state": "unknown",
                        "value": None,
                        "simulated_value": None,
                        "cell": [col, row],
                    }
            else:
                pin_tile = self.get_raster_chunk_tile(world_id, ly.layer_id, "pin_override", cx, cy)
                der_tile = self.get_derived_cache_tile(world_id, ly.layer_id, cx, cy)
                sim_val = (
                    float(der_tile.values[row, col])
                    if der_tile is not None and bool(der_tile.valid[row, col])
                    else None
                )
                if pin_tile is not None and bool(pin_tile.valid[row, col]):
                    pval = float(pin_tile.values[row, col])
                    rasters_out[ly.layer_id] = {
                        "layer_id": ly.layer_id,
                        "name": ly.name,
                        "si_unit": ly.si_unit,
                        "epistemic_state": "pinned",
                        "value": 0.0 if pval == 0.0 else pval,
                        "simulated_value": (0.0 if sim_val == 0.0 else sim_val)
                        if sim_val is not None
                        else None,
                        "producing_rule_id": ly.producing_rule_id,
                        "cell": [col, row],
                    }
                elif sim_val is not None:
                    rasters_out[ly.layer_id] = {
                        "layer_id": ly.layer_id,
                        "name": ly.name,
                        "si_unit": ly.si_unit,
                        "epistemic_state": "derived",
                        "value": 0.0 if sim_val == 0.0 else sim_val,
                        "simulated_value": None,
                        "producing_rule_id": ly.producing_rule_id,
                        "cell": [col, row],
                    }
                else:
                    rasters_out[ly.layer_id] = {
                        "layer_id": ly.layer_id,
                        "name": ly.name,
                        "si_unit": ly.si_unit,
                        "epistemic_state": "unknown",
                        "value": None,
                        "simulated_value": None,
                        "producing_rule_id": ly.producing_rule_id,
                        "cell": [col, row],
                    }

        radius = max(0.0, hit_radius_m)
        candidates = self.query_instances_in_bbox(
            world_id, BBox(x_m - radius, y_m - radius, x_m + radius, y_m + radius)
        )
        hit_instances: list[dict[str, Any]] = []
        for inst in candidates:
            if inst.geometry is None:
                continue
            dist = distance_point_to_geometry(x_m, y_m, inst.geometry)
            if dist <= radius:
                item = inst.model_dump(mode="json")
                item["distance_m"] = round(dist, 4)
                hit_instances.append(item)
        hit_instances.sort(key=lambda it: (float(it["distance_m"]), str(it["instance_id"])))

        return {
            "x_m": x_m,
            "y_m": y_m,
            "chunk": [cx, cy],
            "is_chunk_active": is_active,
            "rasters": rasters_out,
            "instances": hit_instances,
        }

    def list_rule_configs(self, world_id: str) -> list[RuleConfigRecord]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM rule_configs WHERE world_id = ? ORDER BY rule_id", (world_id,)
            ).fetchall()
            return [
                RuleConfigRecord(
                    world_id=r["world_id"],
                    rule_id=r["rule_id"],
                    rule_version=r["rule_version"],
                    enabled=bool(r["enabled"]),
                    parameters=json.loads(r["parameters_json"]),
                    updated_event_seq=r["updated_event_seq"],
                )
                for r in rows
            ]

    def list_consistency_warnings(self, world_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM consistency_warnings WHERE world_id = ? ORDER BY warning_id",
                (world_id,),
            ).fetchall()
            return [
                {
                    "world_id": r["world_id"],
                    "warning_id": r["warning_id"],
                    "rule_id": r["rule_id"],
                    "severity": r["severity"],
                    "target_kind": r["target_kind"],
                    "target_id": r["target_id"],
                    "x_m": r["x_m"],
                    "y_m": r["y_m"],
                    "code": r["code"],
                    "message": r["message"],
                    "details": json.loads(r["details_json"]),
                    "computed_at_event_seq": int(r["computed_at_event_seq"]),
                }
                for r in rows
            ]

    # --- Events, Undo & Snapshots ---
    def list_events(self, world_id: str) -> list[EventRecord]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM events WHERE world_id = ? ORDER BY seq", (world_id,)
            ).fetchall()
            return [_row_to_event(r) for r in rows]

    def list_events_after(self, world_id: str, after_seq: int) -> list[EventRecord]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM events WHERE world_id = ? AND seq > ? ORDER BY seq",
                (world_id, after_seq),
            ).fetchall()
            return [_row_to_event(r) for r in rows]

    def list_stateful_simulation_events_after(
        self, world_id: str, after_seq: int
    ) -> list[EventRecord]:
        """Query only stateful simulation events with seq > after_seq using idx_events_stateful_sim."""
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT * FROM events
                WHERE world_id = ?
                  AND seq > ?
                  AND actor_kind = 'simulation'
                  AND simulation_mode = 'stateful_tick'
                ORDER BY seq
                """,
                (world_id, after_seq),
            ).fetchall()
            return [_row_to_event(r) for r in rows]

    def get_event(self, world_id: str, seq: int) -> EventRecord:
        with self._conn() as conn:
            r = conn.execute(
                "SELECT * FROM events WHERE world_id = ? AND seq = ?", (world_id, seq)
            ).fetchone()
            if r is None:
                raise NotFoundError(f"Event seq={seq} not found in world '{world_id}'")
            return _row_to_event(r)

    def get_undo_state(self, world_id: str) -> UndoStateRecord:
        with self._conn() as conn:
            r = conn.execute("SELECT * FROM undo_state WHERE world_id = ?", (world_id,)).fetchone()
            if r is None:
                return UndoStateRecord(world_id=world_id)
            return UndoStateRecord(
                world_id=world_id,
                undo_stack=json.loads(r["undo_stack_json"]),
                redo_stack=json.loads(r["redo_stack_json"]),
                last_event_seq=int(r["last_event_seq"]),
                event_chain_sha256=str(r["event_chain_sha256"]),
            )

    def list_snapshots(self, world_id: str) -> list[SnapshotRecord]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM snapshots WHERE world_id = ? ORDER BY event_seq, snapshot_id",
                (world_id,),
            ).fetchall()
            return [
                SnapshotRecord(
                    world_id=r["world_id"],
                    snapshot_id=r["snapshot_id"],
                    label=r["label"],
                    description=r["description"],
                    event_seq=int(r["event_seq"]),
                    world_tick=int(r["world_tick"]),
                    is_auto=bool(r["is_auto"]),
                    season_key=r["season_key"],
                    canonical_root_sha256=r["canonical_root_sha256"],
                    state_bundle=json.loads(r["state_bundle_json"]),
                    created_at=r["created_at"],
                )
                for r in rows
            ]

    def get_snapshot(self, world_id: str, snapshot_id: str) -> SnapshotRecord:
        with self._conn() as conn:
            r = conn.execute(
                "SELECT * FROM snapshots WHERE world_id = ? AND snapshot_id = ?",
                (world_id, snapshot_id),
            ).fetchone()
            if r is None:
                raise NotFoundError(f"Snapshot '{snapshot_id}' not found in world '{world_id}'")
            return SnapshotRecord(
                world_id=r["world_id"],
                snapshot_id=r["snapshot_id"],
                label=r["label"],
                description=r["description"],
                event_seq=int(r["event_seq"]),
                world_tick=int(r["world_tick"]),
                is_auto=bool(r["is_auto"]),
                season_key=r["season_key"],
                canonical_root_sha256=r["canonical_root_sha256"],
                state_bundle=json.loads(r["state_bundle_json"]),
                created_at=r["created_at"],
            )
