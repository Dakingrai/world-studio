"""Modular RulePlugin contract, two-tier explainability models, and read-only RuleReadContext."""

from __future__ import annotations

import hashlib
import random
from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from enum import StrEnum
from typing import Any, Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from world_studio.core.clock import WorldClockState, derive_substream_seed
from world_studio.core.errors import NotFoundError, ValidationError
from world_studio.core.types import EpistemicState, ProvenanceValue, canonical_json_bytes
from world_studio.persistence.queries import ReadRepository
from world_studio.schemas_entities.models import (
    DefinitionRecord,
    InstanceRecord,
    RasterLayerRecord,
    RuleParameterSpec,
    RuleParameterValue,
    WorldRecord,
)
from world_studio.schemas_entities.validator import validate_rule_parameters
from world_studio.spatial.coords import BBox, world_to_chunk, world_to_chunk_cell
from world_studio.spatial.halo import assemble_halo_padded_tile
from world_studio.spatial.raster import RasterTile


class UpdateMode(StrEnum):
    STATELESS_DERIVED = "stateless_derived"
    STATEFUL_TICK = "stateful_tick"


class InputRef(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal[
        "singleton_field",
        "raster_layer",
        "raster_layer_prefix",
        "instance_archetype",
        "definition_archetype",
    ]
    key: str
    description: str = ""


class OutputRef(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal[
        "raster_layer",
        "raster_layer_prefix",
        "singleton_field",
        "instance_property",
        "consistency_warning",
    ]
    key: str
    cell_size_m: float | None = None
    si_unit: str | None = None
    value_min: float | None = None
    value_max: float | None = None
    description: str = ""


class RuleMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    rule_id: str = Field(pattern=r"^[a-z][a-z0-9_.-]*$")
    version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    display_name: str
    description: str
    update_mode: UpdateMode
    halo_meters: float = Field(ge=0.0)
    halo_param_name: str | None = None
    inputs: list[InputRef]
    outputs: list[OutputRef]
    depends_on_rules: list[str] = Field(default_factory=list)
    parameters: list[RuleParameterSpec] = Field(default_factory=list)


# ============================================================================
# TWO-TIER EXPLAINABILITY MODELS (rule.explain(target))
# ============================================================================
class ExplainTarget(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    target_kind: Literal["raster_point", "instance_property", "singleton_field"]
    layer_id: str | None = None
    x_m: float | None = None
    y_m: float | None = None
    instance_id: str | None = None
    field_name: str | None = None


class ExplainInputTerm(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    source: str
    epistemic_state: EpistemicState
    value: Any = None
    si_unit: str | None = None
    note: str = ""


class ExplainParameterTerm(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    label: str
    value: bool | int | float | str
    si_unit: str | None = None
    display_unit: str | None = None


class ExplainIntermediateTerm(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    label: str
    value: Any
    si_unit: str | None = None
    formula: str = ""


class ExplainPinComparison(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    is_pinned: bool
    effective_state: EpistemicState
    effective_value: Any = None
    simulated_state: EpistemicState
    simulated_value: Any = None
    pinned_value: Any = None
    si_unit: str | None = None


class ExplainTrace(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    target: ExplainTarget
    producing_rule_id: str
    producing_rule_version: str
    producing_rule_name: str
    halo_meters: float
    epistemic_state: EpistemicState
    effective_value: Any = None
    si_unit: str | None = None
    summary: str
    inputs: list[ExplainInputTerm]
    parameters: list[ExplainParameterTerm]
    intermediate_terms: list[ExplainIntermediateTerm]
    pin_comparison: ExplainPinComparison
    downstream_dependents: list[str] = Field(default_factory=list)


# ============================================================================
# EVALUATION OUTPUT STRUCTURES
# ============================================================================
class DerivedLayerSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    layer_id: str
    name: str
    cell_size_m: float = 8.0
    si_unit: str = "1"
    value_min: float | None = None
    value_max: float | None = None
    target_definition_id: str | None = None
    target_definition_version: int | None = None


class DerivedChunkResult:
    """In-memory derived RasterTile produced for a single active chunk (cx, cy)."""

    __slots__ = ("layer_id", "cx", "cy", "tile")

    def __init__(self, layer_id: str, cx: int, cy: int, tile: RasterTile) -> None:
        self.layer_id = layer_id
        self.cx = int(cx)
        self.cy = int(cy)
        self.tile = tile


class ConsistencyWarningDraft(BaseModel):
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


class RuleEvaluationResult:
    """Pure return bundle from RulePlugin.evaluate()."""

    def __init__(
        self,
        *,
        derived_layers: list[DerivedLayerSpec] | None = None,
        prune_layer_ids: list[str] | None = None,
        chunk_results: list[DerivedChunkResult] | None = None,
        instance_property_updates: list[tuple[str, str, Any]] | None = None,
        warnings: list[ConsistencyWarningDraft] | None = None,
        replace_warnings_for_rule: bool = False,
    ) -> None:
        self.derived_layers = derived_layers or []
        self.prune_layer_ids = prune_layer_ids or []
        self.chunk_results = chunk_results or []
        self.instance_property_updates = instance_property_updates or []
        self.warnings = warnings or []
        self.replace_warnings_for_rule = replace_warnings_for_rule


# ============================================================================
# READ-ONLY EXECUTION CONTEXT FOR RULE PLUGINS
# ============================================================================
class RuleReadContext:
    """Read-only facade exposing fundamentals, rasters, halo tiles, entities, and PRNG."""

    def __init__(
        self,
        *,
        repo: ReadRepository,
        world: WorldRecord,
        clock: WorldClockState,
        rule_id: str,
        rule_version: str,
        parameters: dict[str, RuleParameterValue],
        effective_halo_meters: float,
    ) -> None:
        self.repo = repo
        self.world = world
        self.clock = clock
        self.rule_id = rule_id
        self.rule_version = rule_version
        self.parameters = parameters
        self.effective_halo_meters = float(effective_halo_meters)
        self._layers_by_id: dict[str, RasterLayerRecord] | None = None
        self._active_chunk_set: set[tuple[int, int]] | None = None

    @property
    def world_id(self) -> str:
        return self.world.world_id

    @property
    def chunk_size_m(self) -> float:
        return self.world.chunk_size_m

    def params_sha256(self) -> str:
        return hashlib.sha256(canonical_json_bytes(self.parameters)).hexdigest()

    def active_chunks(self) -> list[tuple[int, int]]:
        return self.repo.list_active_chunks(self.world_id)

    def is_chunk_active(self, cx: int, cy: int) -> bool:
        if self._active_chunk_set is None:
            self._active_chunk_set = set(self.repo.list_active_chunks(self.world_id))
        return (cx, cy) in self._active_chunk_set

    def _layer_map(self) -> dict[str, RasterLayerRecord]:
        if self._layers_by_id is None:
            self._layers_by_id = {
                ly.layer_id: ly for ly in self.repo.list_raster_layers(self.world_id)
            }
        return self._layers_by_id

    def find_raster_layer(self, layer_id: str) -> RasterLayerRecord | None:
        return self._layer_map().get(layer_id)

    def get_singleton_field(
        self,
        field_name: str,
        *,
        preferred_archetype_id: str | None = None,
    ) -> tuple[str | None, ProvenanceValue]:
        """Resolve a fundamental field from registered singleton instances without hardcoded classes."""
        singletons = sorted(
            self.repo.list_instances(self.world_id, only_singletons=True),
            key=lambda s: s.archetype_id,
        )
        if preferred_archetype_id is not None:
            for inst in singletons:
                if inst.archetype_id == preferred_archetype_id and field_name in inst.properties:
                    return inst.archetype_id, inst.properties[field_name]

        # Otherwise scan active singletons whose registered schema or properties carry field_name
        for inst in singletons:
            if field_name in inst.properties:
                return inst.archetype_id, inst.properties[field_name]
            try:
                arch = self.repo.get_archetype(
                    self.world_id, inst.archetype_id, inst.archetype_version
                )
            except NotFoundError:
                continue
            if any(f.name == field_name for f in arch.spec.instance_fields):
                return inst.archetype_id, inst.properties.get(field_name, ProvenanceValue.unknown())

        # Also check registered singleton archetypes that have not yet had an instance upserted
        for arch in self.repo.list_archetypes(self.world_id):
            if arch.spec.kind.value == "singleton" and any(
                f.name == field_name for f in arch.spec.instance_fields
            ):
                return arch.archetype_id, ProvenanceValue.unknown()

        return None, ProvenanceValue.unknown()

    def get_effective_raster_chunk(
        self, layer_id: str, cx: int, cy: int
    ) -> RasterTile | None:
        """Read effective raster chunk (authored, or pin_override overlaid onto derived_raster_cache)."""
        if not self.is_chunk_active(cx, cy):
            return None
        layer = self.find_raster_layer(layer_id)
        if layer is None:
            return None
        if layer.kind == "authored":
            return self.repo.get_raster_chunk_tile(self.world_id, layer_id, "authored", cx, cy)

        der = self.repo.get_derived_cache_tile(self.world_id, layer_id, cx, cy)
        pin = self.repo.get_raster_chunk_tile(self.world_id, layer_id, "pin_override", cx, cy)
        if der is None and pin is None:
            return None
        if der is not None and pin is None:
            return der
        if pin is not None and der is None:
            return pin
        assert der is not None and pin is not None
        vals = np.where(pin.valid, pin.values, der.values).astype(np.float32)
        valid = der.valid | pin.valid
        return RasterTile(values=vals, valid=valid)

    def get_halo_padded_raster(
        self,
        layer_id: str,
        *,
        cx: int,
        cy: int,
        target_cell_size_m: float,
        halo_meters: float | None = None,
    ) -> tuple[RasterTile, int]:
        """Assemble an (N + 2*h, N + 2*h) halo-padded tile resampled to target_cell_size_m."""
        cells_per_side = int(round(self.chunk_size_m / target_cell_size_m))
        eff_halo = self.effective_halo_meters if halo_meters is None else float(halo_meters)
        return assemble_halo_padded_tile(
            lambda ncx, ncy: self.get_effective_raster_chunk(layer_id, ncx, ncy),
            cx=cx,
            cy=cy,
            cells_per_side=cells_per_side,
            cell_size_m=target_cell_size_m,
            halo_meters=eff_halo,
        )

    def sample_effective_raster_point(
        self, layer_id: str, x_m: float, y_m: float
    ) -> tuple[EpistemicState, float | None, float | None]:
        """Sample (epistemic_state, effective_value, simulated_value) at planar (x_m, y_m)."""
        layer = self.find_raster_layer(layer_id)
        if layer is None:
            return EpistemicState.UNKNOWN, None, None
        cx, cy, col, row = world_to_chunk_cell(
            x_m, y_m, self.chunk_size_m, layer.cell_size_m
        )
        if not self.is_chunk_active(cx, cy):
            return EpistemicState.UNKNOWN, None, None

        if layer.kind == "authored":
            tile = self.repo.get_raster_chunk_tile(self.world_id, layer_id, "authored", cx, cy)
            if tile is not None and bool(tile.valid[row, col]):
                val = float(tile.values[row, col])
                norm = 0.0 if val == 0.0 else val
                return EpistemicState.AUTHORED, norm, None
            return EpistemicState.UNKNOWN, None, None

        der = self.repo.get_derived_cache_tile(self.world_id, layer_id, cx, cy)
        pin = self.repo.get_raster_chunk_tile(self.world_id, layer_id, "pin_override", cx, cy)
        sim_val: float | None = None
        if der is not None and bool(der.valid[row, col]):
            raw_s = float(der.values[row, col])
            sim_val = 0.0 if raw_s == 0.0 else raw_s

        if pin is not None and bool(pin.valid[row, col]):
            raw_p = float(pin.values[row, col])
            pin_val = 0.0 if raw_p == 0.0 else raw_p
            return EpistemicState.PINNED, pin_val, sim_val

        if sim_val is not None:
            return EpistemicState.DERIVED, sim_val, sim_val

        return EpistemicState.UNKNOWN, None, None

    def query_spatial_instances(self, bbox: BBox) -> list[InstanceRecord]:
        return self.repo.query_instances_in_bbox(self.world_id, bbox)

    def list_non_singleton_instances(self) -> list[InstanceRecord]:
        return [
            inst
            for inst in self.repo.list_instances(self.world_id, only_singletons=False)
            if not inst.is_singleton
        ]

    def list_active_definitions(self, *, include_archived: bool = False) -> list[DefinitionRecord]:
        return self.repo.list_definitions(self.world_id, include_archived=include_archived)

    def point_chunk(self, x_m: float, y_m: float) -> tuple[int, int]:
        return world_to_chunk(x_m, y_m, self.chunk_size_m)

    def rng(
        self,
        scope: str = "",
        *,
        coords: tuple[int, int] | None = None,
    ) -> random.Random:
        seed = derive_substream_seed(
            self.world.prng_seed,
            f"{self.rule_id}@{self.rule_version}:{scope}",
            tick=self.clock.current_tick,
            coords=coords,
        )
        return random.Random(seed)

    def np_rng(
        self,
        scope: str = "",
        *,
        coords: tuple[int, int] | None = None,
    ) -> np.random.Generator:
        seed = derive_substream_seed(
            self.world.prng_seed,
            f"{self.rule_id}@{self.rule_version}:{scope}",
            tick=self.clock.current_tick,
            coords=coords,
        )
        return np.random.default_rng(seed)


# ============================================================================
# ABSTRACT RULE PLUGIN
# ============================================================================
class RulePlugin(ABC):
    """Modular pure-evaluation rule plugin with halo declaration and explain() hook."""

    @property
    @abstractmethod
    def metadata(self) -> RuleMetadata:
        """Static metadata describing inputs, outputs, parameters, and default halo_meters."""

    def resolve_parameters(
        self, configured: Mapping[str, Any] | None
    ) -> dict[str, RuleParameterValue]:
        """Merge persisted world rule_configs with defaults and validate against RuleParameterSpec."""
        specs = self.metadata.parameters
        if not specs:
            if configured:
                raise ValidationError(
                    f"Rule '{self.metadata.rule_id}' accepts no adjustable parameters"
                )
            return {}
        return validate_rule_parameters(specs, dict(configured) if configured else {})

    def effective_halo_meters(self, configured: Mapping[str, Any] | None = None) -> float:
        """Return effective spatial influence radius (respecting halo_param_name if set)."""
        meta = self.metadata
        if meta.halo_param_name is None:
            return float(meta.halo_meters)
        resolved = self.resolve_parameters(configured)
        val = resolved.get(meta.halo_param_name, meta.halo_meters)
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            return float(meta.halo_meters)
        return max(0.0, float(val))

    def parameter_terms(self, ctx: RuleReadContext) -> list[ExplainParameterTerm]:
        """Format resolved parameters as ExplainParameterTerm items for rule.explain()."""
        out: list[ExplainParameterTerm] = []
        for spec in self.metadata.parameters:
            out.append(
                ExplainParameterTerm(
                    name=spec.name,
                    label=spec.label,
                    value=ctx.parameters[spec.name],
                    si_unit=spec.si_unit,
                    display_unit=spec.display_unit,
                )
            )
        return out

    def target_layer_specs(self, ctx: RuleReadContext) -> list[DerivedLayerSpec]:
        """Return static or dynamic derived raster layers produced by this rule in ctx.world."""
        specs: list[DerivedLayerSpec] = []
        for out_ref in self.metadata.outputs:
            if out_ref.kind == "raster_layer":
                specs.append(
                    DerivedLayerSpec(
                        layer_id=out_ref.key,
                        name=out_ref.description or self.metadata.display_name,
                        cell_size_m=out_ref.cell_size_m or 8.0,
                        si_unit=out_ref.si_unit or "1",
                        value_min=out_ref.value_min,
                        value_max=out_ref.value_max,
                    )
                )
        return specs

    @abstractmethod
    def evaluate(
        self,
        ctx: RuleReadContext,
        target_chunks: Sequence[tuple[int, int]] | None = None,
    ) -> RuleEvaluationResult:
        """Evaluate target_chunks (or all active chunks if None) without mutating SQLite."""

    @abstractmethod
    def explain(self, ctx: RuleReadContext, target: ExplainTarget) -> ExplainTrace:
        """Produce an on-demand causal trace for a single coordinate or entity property."""
