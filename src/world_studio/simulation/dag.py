"""Halo-aware dependency DAG, topological ordering, and cross-chunk dirty propagation."""

from __future__ import annotations

import fnmatch
import heapq
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

from world_studio.core.errors import ValidationError
from world_studio.simulation.plugin import InputRef, OutputRef, RulePlugin
from world_studio.simulation.registry import RuleRegistry
from world_studio.spatial.coords import BBox, chunk_bounds
from world_studio.spatial.halo import compute_invalidated_chunks

MutationKind = Literal[
    "raster_authored",
    "raster_pin_override",
    "instance_geometry",
    "instance_properties",
    "singleton_field",
    "definition",
    "rule_config",
    "chunk_activated",
]


@dataclass(frozen=True)
class MutationChange:
    """Describes an upstream world edit for halo-aware cross-chunk dirty propagation."""

    kind: MutationKind
    key: str
    bbox: BBox | None = None  # None = global invalidation across all active chunks


def _output_feeds_input(out_ref: OutputRef, in_ref: InputRef) -> bool:
    if out_ref.kind == "raster_layer":
        if in_ref.kind == "raster_layer":
            return out_ref.key == in_ref.key
        if in_ref.kind == "raster_layer_prefix":
            return out_ref.key.startswith(in_ref.key)
    elif out_ref.kind == "raster_layer_prefix":
        if in_ref.kind == "raster_layer":
            return in_ref.key.startswith(out_ref.key)
        if in_ref.kind == "raster_layer_prefix":
            return out_ref.key.startswith(in_ref.key) or in_ref.key.startswith(out_ref.key)
    elif out_ref.kind == "singleton_field" and in_ref.kind == "singleton_field":
        out_field = out_ref.key.split(".")[-1]
        in_field = in_ref.key.split(".")[-1]
        return out_field == in_field
    elif out_ref.kind == "instance_property" and in_ref.kind == "instance_archetype":
        out_scope = out_ref.key.split(":")[0] if ":" in out_ref.key else "*"
        in_scope = in_ref.key.split(":")[0] if ":" in in_ref.key else "*"
        return out_scope == "*" or in_scope == "*" or fnmatch.fnmatch(out_scope, in_scope)
    return False


def _change_matches_rule_input(change: MutationChange, plugin: RulePlugin) -> bool:
    meta = plugin.metadata
    if change.kind == "rule_config":
        return change.key == meta.rule_id
    if change.kind == "chunk_activated":
        return True

    for in_ref in meta.inputs:
        if change.kind in ("raster_authored", "raster_pin_override"):
            if in_ref.kind == "raster_layer" and in_ref.key == change.key:
                return True
            if in_ref.kind == "raster_layer_prefix" and change.key.startswith(in_ref.key):
                return True
        elif change.kind in ("instance_geometry", "instance_properties"):
            if in_ref.kind == "instance_archetype" and (
                in_ref.key == "*" or fnmatch.fnmatch(change.key, in_ref.key)
            ):
                return True
        elif change.kind == "singleton_field":
            if in_ref.kind == "singleton_field":
                in_field = in_ref.key.split(".")[-1]
                ch_field = change.key.split(".")[-1]
                if in_field == "*" or ch_field == "*" or in_field == ch_field:
                    return True
        elif (
            change.kind == "definition"
            and in_ref.kind == "definition_archetype"
            and (in_ref.key == "*" or fnmatch.fnmatch(change.key, in_ref.key))
        ):
            return True
    return False


class HaloDependencyDAG:
    """Maintains an explicit acyclic dependency graph across RulePlugins with halo invalidation."""

    def __init__(self, registry: RuleRegistry) -> None:
        self._registry = registry
        self._upstream: dict[str, set[str]] = {rid: set() for rid in registry.rule_ids()}
        self._downstream: dict[str, set[str]] = {rid: set() for rid in registry.rule_ids()}
        self._build_edges()
        self._topo_order: list[str] = self._compute_topological_order()

    def _build_edges(self) -> None:
        rules = self._registry.list_rules()
        known_ids = set(self._registry.rule_ids())

        # 1. Explicit rule dependencies
        for rule in rules:
            rid = rule.metadata.rule_id
            for dep in rule.metadata.depends_on_rules:
                if dep not in known_ids:
                    raise ValidationError(
                        f"Rule '{rid}' depends on unknown rule '{dep}'"
                    )
                if dep == rid:
                    raise ValidationError(f"Cycle detected: rule '{rid}' depends on itself")
                self._upstream[rid].add(dep)
                self._downstream[dep].add(rid)

        # 2. Implicit dataflow dependencies from OutputRef -> InputRef
        for producer in rules:
            p_id = producer.metadata.rule_id
            for consumer in rules:
                c_id = consumer.metadata.rule_id
                if p_id == c_id:
                    continue
                if any(
                    _output_feeds_input(out_ref, in_ref)
                    for out_ref in producer.metadata.outputs
                    for in_ref in consumer.metadata.inputs
                ):
                    self._upstream[c_id].add(p_id)
                    self._downstream[p_id].add(c_id)

    def _compute_topological_order(self) -> list[str]:
        in_degree = {rid: len(ups) for rid, ups in self._upstream.items()}
        heap = [rid for rid, deg in in_degree.items() if deg == 0]
        heapq.heapify(heap)
        order: list[str] = []

        while heap:
            cur = heapq.heappop(heap)
            order.append(cur)
            for nxt in sorted(self._downstream[cur]):
                in_degree[nxt] -= 1
                if in_degree[nxt] == 0:
                    heapq.heappush(heap, nxt)

        if len(order) != len(in_degree):
            cyclic = sorted(rid for rid, deg in in_degree.items() if deg > 0)
            raise ValidationError(
                f"Cycle detected in RulePlugin dependency DAG involving: {cyclic}"
            )
        return order

    def topological_order(self) -> list[str]:
        return list(self._topo_order)

    def edges(self) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        for u in self._topo_order:
            for v in sorted(self._downstream[u]):
                out.append((u, v))
        return out

    def direct_upstream(self, rule_id: str) -> list[str]:
        return [r for r in self._topo_order if r in self._upstream.get(rule_id, set())]

    def direct_downstream(self, rule_id: str) -> list[str]:
        return [r for r in self._topo_order if r in self._downstream.get(rule_id, set())]

    def downstream_rules(self, rule_id: str) -> list[str]:
        """Return all transitive downstream rules in topological order."""
        visited: set[str] = set()
        stack = list(self._downstream.get(rule_id, set()))
        while stack:
            cur = stack.pop()
            if cur not in visited:
                visited.add(cur)
                stack.extend(self._downstream.get(cur, set()))
        return [r for r in self._topo_order if r in visited]

    def downstream_dependents_summary(self, rule_id: str) -> list[str]:
        """Human-readable list of downstream rules & outputs for ExplainTrace."""
        labels: list[str] = []
        for down_id in self.downstream_rules(rule_id):
            plugin = self._registry.get(down_id)
            outs = ", ".join(f"{o.kind}:{o.key}" for o in plugin.metadata.outputs)
            labels.append(f"{down_id} ({outs})" if outs else down_id)
        return labels

    def compute_dirty_chunks(
        self,
        *,
        changes: list[MutationChange],
        chunk_size_m: float,
        active_chunks: set[tuple[int, int]],
        rule_parameters: Mapping[str, Mapping[str, Any]] | None = None,
    ) -> dict[str, list[tuple[int, int]]]:
        """Compute cross-chunk halo-expanded dirty chunk sets transitively down the DAG."""
        if not active_chunks or not changes:
            return {}

        dirty_by_rule: dict[str, set[tuple[int, int]]] = {}
        all_active = set(active_chunks)

        for rid in self._topo_order:
            plugin = self._registry.get(rid)
            params = rule_parameters.get(rid) if rule_parameters else None
            halo_m = plugin.effective_halo_meters(params)
            rule_dirty: set[tuple[int, int]] = set()

            # 1. Direct invalidation from world changes matching this rule's inputs
            for ch in changes:
                # Note: pinning a derived layer's pin_override does NOT invalidate its own producer's
                # simulated cache; it only invalidates downstream consumers of that layer!
                if ch.kind == "raster_pin_override":
                    produces_pinned_layer = any(
                        (o.kind == "raster_layer" and o.key == ch.key)
                        or (o.kind == "raster_layer_prefix" and ch.key.startswith(o.key))
                        for o in plugin.metadata.outputs
                    )
                    if produces_pinned_layer:
                        continue

                if _change_matches_rule_input(ch, plugin):
                    if ch.bbox is None:
                        rule_dirty.update(all_active)
                    else:
                        # For chunk_activated without neighbor sensitivity when halo=0, only that chunk;
                        # when halo > 0, expand by halo_m so neighbor reads stay consistent.
                        rule_dirty.update(
                            compute_invalidated_chunks(
                                modified_bbox=ch.bbox,
                                halo_meters=halo_m,
                                chunk_size_m=chunk_size_m,
                                active_chunks=all_active,
                            )
                        )

            # 2. Transitive invalidation from any upstream rule that dirtied chunks
            for up_id in self._upstream[rid]:
                up_dirty = dirty_by_rule.get(up_id)
                if not up_dirty:
                    continue
                if len(up_dirty) == len(all_active):
                    rule_dirty.update(all_active)
                elif halo_m == 0.0:
                    rule_dirty.update(up_dirty)
                else:
                    for ucx, ucy in up_dirty:
                        ubbox = chunk_bounds(ucx, ucy, chunk_size_m)
                        rule_dirty.update(
                            compute_invalidated_chunks(
                                modified_bbox=ubbox,
                                halo_meters=halo_m,
                                chunk_size_m=chunk_size_m,
                                active_chunks=all_active,
                            )
                        )

            if rule_dirty:
                dirty_by_rule[rid] = rule_dirty

        return {rid: sorted(chunks) for rid, chunks in dirty_by_rule.items() if chunks}
