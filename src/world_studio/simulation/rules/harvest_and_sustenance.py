"""RulePlugins act.harvest and act.eat: actor-driven resource transfers over direct or 1-hop group links."""

from __future__ import annotations

from collections.abc import Sequence

from world_studio.core.errors import NotFoundError
from world_studio.core.types import EpistemicState
from world_studio.schemas_entities.models import (
    FieldSpec,
    InstanceRecord,
    RelationshipRecord,
    RuleParameterSpec,
    RuleParameterType,
)
from world_studio.schemas_entities.semantics import (
    ArchetypeRole,
    FieldSemantic,
    RelationshipSemantic,
)
from world_studio.simulation.plugin import (
    ExplainInputTerm,
    ExplainIntermediateTerm,
    ExplainPinComparison,
    ExplainTarget,
    ExplainTrace,
    InputRef,
    OutputRef,
    RuleEvaluationResult,
    RuleMetadata,
    RulePlugin,
    RuleReadContext,
    TickEvaluationResult,
    UpdateMode,
)
from world_studio.simulation.proposals import (
    AdjustQuantityProposal,
    EmitWarningProposal,
    SetPropertyProposal,
    TransferQuantityProposal,
)
from world_studio.simulation.rules.plant_growth import (
    CultivatedStandBinding,
    evaluate_local_habitat_conditions,
    representative_point,
    resolve_cultivated_stand,
)


def _resolve_relationship_semantic(
    ctx: RuleReadContext,
    all_instances: dict[str, InstanceRecord],
    rel: RelationshipRecord,
) -> RelationshipSemantic | None:
    """Resolve declared RelationshipSemantic from source instance's archetype (zero string name-guessing)."""
    if rel.is_deleted or rel.source_kind != "instance":
        return None
    src_inst = all_instances.get(rel.source_id)
    if src_inst is None:
        return None
    try:
        src_arch = ctx.get_archetype(src_inst.archetype_id, src_inst.archetype_version)
    except NotFoundError:
        return None
    return src_arch.spec.relationship_semantic_for(rel.rel_type)


def _build_actor_target_index(
    ctx: RuleReadContext,
    all_instances: dict[str, InstanceRecord],
    rels: Sequence[RelationshipRecord],
    target_semantic: RelationshipSemantic,
) -> dict[str, list[str]]:
    """Resolve deterministic sorted target instance IDs for each actor directly or via 1-hop MEMBER_OF groups."""
    groups_by_member: dict[str, set[str]] = {}
    targets_by_source: dict[str, set[str]] = {}

    for r in rels:
        if r.is_deleted or r.source_kind != "instance" or r.target_kind != "instance":
            continue
        rsem = _resolve_relationship_semantic(ctx, all_instances, r)
        if rsem == RelationshipSemantic.MEMBER_OF:
            groups_by_member.setdefault(r.source_id, set()).add(r.target_id)
        elif rsem == target_semantic:
            targets_by_source.setdefault(r.source_id, set()).add(r.target_id)

    all_actors = set(groups_by_member) | set(targets_by_source)
    resolved: dict[str, list[str]] = {}
    for actor_id in sorted(all_actors):
        acc = set(targets_by_source.get(actor_id, ()))
        for grp_id in groups_by_member.get(actor_id, ()):
            acc.update(targets_by_source.get(grp_id, ()))
        if acc:
            resolved[actor_id] = sorted(acc)
    return resolved


def _resolve_actor_tool_capability(
    ctx: RuleReadContext,
    all_instances: dict[str, InstanceRecord],
    rels: Sequence[RelationshipRecord],
    actor_id: str,
) -> tuple[str | None, str | None]:
    """Resolve optional (using_definition_id, using_power_source) from direct or 1-hop USES_TOOL links."""
    groups = {
        r.target_id
        for r in rels
        if not r.is_deleted
        and r.source_kind == "instance"
        and r.target_kind == "instance"
        and r.source_id == actor_id
        and _resolve_relationship_semantic(ctx, all_instances, r)
        == RelationshipSemantic.MEMBER_OF
    }
    holders = {actor_id} | groups
    tool_rels = sorted(
        (
            r
            for r in rels
            if not r.is_deleted
            and r.source_kind == "instance"
            and r.source_id in holders
            and _resolve_relationship_semantic(ctx, all_instances, r)
            == RelationshipSemantic.USES_TOOL
        ),
        key=lambda r: (r.target_kind, r.target_id, r.relationship_id),
    )
    if not tool_rels:
        return None, None

    first = tool_rels[0]
    if first.target_kind == "definition":
        return first.target_id, None
    if first.target_kind == "instance":
        try:
            t_inst = ctx.get_instance(first.target_id)
            t_arch = ctx.get_archetype(t_inst.archetype_id, t_inst.archetype_version)
        except NotFoundError:
            return None, None
        for inf in t_arch.spec.instance_fields:
            if inf.semantics == FieldSemantic.POWER_SOURCE:
                pv = t_inst.properties.get(inf.name)
                if (
                    pv is not None
                    and pv.epistemic_state != EpistemicState.UNKNOWN
                    and isinstance(pv.value, str)
                ):
                    return t_inst.definition_id, pv.value
        if t_inst.definition_id is not None:
            return t_inst.definition_id, None
    return None, None


def _is_tool_permitted(
    ctx: RuleReadContext,
    tool_def_id: str | None,
    tool_power: str | None,
) -> bool:
    perm_bind = ctx.get_singleton_semantic(FieldSemantic.PERMITTED_POWER_SOURCES)
    if not perm_bind.is_known or not isinstance(perm_bind.provenance.value, list):
        return True
    allowed = {str(x) for x in perm_bind.provenance.value}
    if tool_power is not None and tool_power not in allowed:
        return False
    if tool_def_id is not None:
        try:
            defn = ctx.get_definition(tool_def_id)
            arch = ctx.get_archetype(defn.archetype_id, defn.archetype_version)
            for df in arch.spec.definition_fields:
                if df.semantics == FieldSemantic.POWER_SOURCE:
                    pv = defn.properties.get(df.name)
                    if (
                        pv is not None
                        and pv.epistemic_state != EpistemicState.UNKNOWN
                        and isinstance(pv.value, str)
                        and pv.value not in allowed
                    ):
                        return False
        except NotFoundError:
            return False
    return True


def _resolve_storage_binding(
    ctx: RuleReadContext, inst: InstanceRecord
) -> tuple[FieldSpec, float, float | None] | None:
    """Return (stock_field, current_stock_kg, capacity_kg_or_None) for a storage instance."""
    if inst.is_deleted or inst.is_singleton:
        return None
    try:
        arch = ctx.get_archetype(inst.archetype_id, inst.archetype_version)
    except NotFoundError:
        return None
    if ArchetypeRole.STORAGE not in arch.spec.roles:
        return None

    stock_f = next(
        (f for f in arch.spec.instance_fields if f.semantics == FieldSemantic.FOOD_STOCK_MASS),
        None,
    )
    if stock_f is None:
        return None
    stock_pv = inst.properties.get(stock_f.name)
    if (
        stock_pv is None
        or stock_pv.epistemic_state == EpistemicState.UNKNOWN
        or not isinstance(stock_pv.value, (int, float))
    ):
        return None

    cap_kg: float | None = None
    for inf in arch.spec.instance_fields:
        if inf.semantics == FieldSemantic.STORAGE_CAPACITY_MASS:
            pv = inst.properties.get(inf.name)
            if (
                pv is not None
                and pv.epistemic_state != EpistemicState.UNKNOWN
                and isinstance(pv.value, (int, float))
            ):
                cap_kg = float(pv.value)
                break
    if (
        cap_kg is None
        and inst.definition_id is not None
        and inst.definition_version is not None
    ):
        try:
            defn = ctx.get_definition(inst.definition_id, inst.definition_version)
            for df in arch.spec.definition_fields:
                if df.semantics == FieldSemantic.STORAGE_CAPACITY_MASS:
                    pv = defn.properties.get(df.name)
                    if (
                        pv is not None
                        and pv.epistemic_state != EpistemicState.UNKNOWN
                        and isinstance(pv.value, (int, float))
                    ):
                        cap_kg = float(pv.value)
                        break
        except NotFoundError:
            pass

    return stock_f, float(stock_pv.value), cap_kg


def _resolve_daily_food_need(ctx: RuleReadContext, inst: InstanceRecord) -> float | None:
    """Resolve daily_food_need (kg/day) from inhabitant instance property or bound definition."""
    try:
        arch = ctx.get_archetype(inst.archetype_id, inst.archetype_version)
    except NotFoundError:
        return None
    if ArchetypeRole.INHABITANT not in arch.spec.roles:
        return None

    for inf in arch.spec.instance_fields:
        if inf.semantics == FieldSemantic.DAILY_FOOD_NEED:
            pv = inst.properties.get(inf.name)
            if (
                pv is not None
                and pv.epistemic_state != EpistemicState.UNKNOWN
                and isinstance(pv.value, (int, float))
            ):
                return float(pv.value)
    if inst.definition_id is not None and inst.definition_version is not None:
        try:
            defn = ctx.repo.get_definition(
                ctx.world_id, inst.definition_id, inst.definition_version
            )
        except NotFoundError:
            return None
        for df in arch.spec.definition_fields:
            if df.semantics == FieldSemantic.DAILY_FOOD_NEED:
                pv = defn.properties.get(df.name)
                if (
                    pv is not None
                    and pv.epistemic_state != EpistemicState.UNKNOWN
                    and isinstance(pv.value, (int, float))
                ):
                    return float(pv.value)
    return None


class HarvestRule(RulePlugin):
    """Actor-driven harvest transferring ripe yield into storage and replanting when conditions permit."""

    _META = RuleMetadata(
        rule_id="act.harvest",
        version="1.0.0",
        display_name="Actor Harvest & Seasonal Replanting",
        description=(
            "Inhabitants transfer harvestable_yield_mass from cultivated habitat_species stands "
            "into linked storage containers (directly or via member_of groups) and replant when "
            "local hydrothermal conditions lie within species habitat bounds."
        ),
        update_mode=UpdateMode.STATEFUL_TICK,
        halo_meters=0.0,
        cadence_mode="per_world_day",
        depends_on_rules=["bio.plant_growth"],
        inputs=[
            InputRef(kind="world_clock", key="current_tick"),
            InputRef(kind="instance_role", key="inhabitant"),
            InputRef(kind="instance_role", key="habitat_species"),
            InputRef(kind="instance_role", key="storage"),
            InputRef(kind="relationship_semantic", key="cultivates"),
            InputRef(kind="relationship_semantic", key="uses_storage"),
            InputRef(kind="relationship_semantic", key="member_of", optional=True),
            InputRef(kind="relationship_semantic", key="uses_tool", optional=True),
            InputRef(kind="raster_layer", key="soil_moisture", optional=True),
        ],
        outputs=[
            OutputRef(
                kind="instance_property_semantic",
                key="harvestable_yield_mass",
                si_unit="kg",
                value_min=0.0,
                description="Remaining Harvestable Yield Mass (kg)",
            ),
            OutputRef(
                kind="instance_property_semantic",
                key="food_stock_mass",
                si_unit="kg",
                value_min=0.0,
                description="Stored Food Mass after Harvest (kg)",
            ),
            OutputRef(
                kind="instance_property_semantic",
                key="crop_growth_progress",
                si_unit="1",
                value_min=0.0,
                value_max=1.0,
                description="Replanted Crop Growth Progress [0, 1]",
            ),
        ],
        parameters=[
            RuleParameterSpec(
                name="daily_harvest_per_worker_kg",
                label="Daily Harvest Capacity per Worker",
                param_type=RuleParameterType.FLOAT,
                default=40.0,
                si_unit="kg/day",
                min_value=0.0,
                max_value=10000.0,
                description="Maximum harvest mass a single cultivating inhabitant can transfer into storage per world day.",
            )
        ],
    )

    @property
    def metadata(self) -> RuleMetadata:
        return self._META

    def evaluate(
        self,
        ctx: RuleReadContext,
        target_chunks: Sequence[tuple[int, int]] | None = None,
    ) -> RuleEvaluationResult:
        return RuleEvaluationResult()

    def evaluate_tick(self, ctx: RuleReadContext) -> TickEvaluationResult:
        dt_days = ctx.dt_world_days()
        worker_cap = float(ctx.parameters["daily_harvest_per_worker_kg"]) * dt_days
        rels = ctx.list_relationships()
        all_instances = {i.instance_id: i for i in ctx.list_non_singleton_instances()}
        cultivates_idx = _build_actor_target_index(
            ctx, all_instances, rels, RelationshipSemantic.CULTIVATES
        )
        storage_idx = _build_actor_target_index(
            ctx, all_instances, rels, RelationshipSemantic.USES_STORAGE
        )
        stands: dict[str, CultivatedStandBinding] = {}
        rem_yield: dict[str, float] = {}
        for iid, inst in all_instances.items():
            sb = resolve_cultivated_stand(ctx, inst)
            if sb is not None:
                stands[iid] = sb
                ypv = inst.properties.get(sb.yield_field.name)
                rem_yield[iid] = (
                    float(ypv.value)
                    if (
                        ypv is not None
                        and ypv.epistemic_state != EpistemicState.UNKNOWN
                        and isinstance(ypv.value, (int, float))
                    )
                    else 0.0
                )

        stores: dict[str, tuple[FieldSpec, float, float | None]] = {}
        rem_headroom: dict[str, float] = {}
        for iid, inst in all_instances.items():
            stb = _resolve_storage_binding(ctx, inst)
            if stb is not None:
                stores[iid] = stb
                _sf, cur_s, cap_s = stb
                rem_headroom[iid] = (
                    max(0.0, cap_s - cur_s) if cap_s is not None else float("inf")
                )

        proposals: list[TransferQuantityProposal | SetPropertyProposal] = []
        cultivated_stand_ids: set[str] = set()

        for iid in sorted(all_instances):
            inst = all_instances[iid]
            try:
                arch = ctx.get_archetype(inst.archetype_id, inst.archetype_version)
            except NotFoundError:
                continue
            if ArchetypeRole.INHABITANT not in arch.spec.roles:
                continue

            actor_stands = [s for s in cultivates_idx.get(iid, ()) if s in stands]
            actor_stores = [s for s in storage_idx.get(iid, ()) if s in stores]
            if not actor_stands or not actor_stores:
                continue

            cultivated_stand_ids.update(actor_stands)
            if worker_cap <= 0.0:
                continue

            tool_def_id, tool_power = _resolve_actor_tool_capability(
                ctx, all_instances, rels, iid
            )
            tool_ok = _is_tool_permitted(ctx, tool_def_id, tool_power)
            budget = worker_cap

            for stand_id in actor_stands:
                if budget <= 1e-6:
                    break
                avail = rem_yield.get(stand_id, 0.0)
                if avail <= 1e-6:
                    continue
                sb = stands[stand_id]

                for store_id in actor_stores:
                    if budget <= 1e-6 or avail <= 1e-6:
                        break
                    head = rem_headroom.get(store_id, 0.0)
                    if head <= 1e-6:
                        continue
                    stock_f, _, _ = stores[store_id]
                    amt = round(min(budget, avail, head), 6)
                    if amt <= 1e-6:
                        continue

                    proposals.append(
                        TransferQuantityProposal(
                            proposer_rule_id=self._META.rule_id,
                            proposer_rule_version=self._META.version,
                            source_instance_id=stand_id,
                            source_field=sb.yield_field.name,
                            target_instance_id=store_id,
                            target_field=stock_f.name,
                            amount=amt,
                            using_definition_id=tool_def_id,
                            using_power_source=tool_power,
                            reason=f"harvest by {iid}",
                        )
                    )
                    # Only deduct local staging budget when capability is permitted (otherwise validator rejects)
                    budget -= amt
                    if tool_ok:
                        avail -= amt
                        rem_yield[stand_id] = max(0.0, avail)
                        if rem_headroom[store_id] != float("inf"):
                            rem_headroom[store_id] = max(0.0, head - amt)

        # Seasonal replanting: cultivated stands that finished harvest (progress >= 1 and yield == 0)
        # replant when local hydrothermal conditions satisfy the plant's habitat_* bounds.
        for stand_id in sorted(cultivated_stand_ids):
            sb = stands[stand_id]
            s_inst = sb.instance
            if s_inst.geometry is None:
                continue
            ppv = s_inst.properties.get(sb.progress_field.name)
            if (
                ppv is None
                or ppv.epistemic_state == EpistemicState.UNKNOWN
                or not isinstance(ppv.value, (int, float))
            ):
                continue
            if float(ppv.value) < 1.0 - 1e-4 or rem_yield.get(stand_id, 0.0) > 1e-4:
                continue

            x_m, y_m = representative_point(s_inst.geometry)
            cond = evaluate_local_habitat_conditions(ctx, sb.habitat_spec, x_m, y_m)
            if cond.ready and cond.in_tolerance:
                proposals.append(
                    SetPropertyProposal(
                        proposer_rule_id=self._META.rule_id,
                        proposer_rule_version=self._META.version,
                        instance_id=stand_id,
                        field_name=sb.progress_field.name,
                        new_value=0.0,
                        reason="replanted for new growing cycle",
                    )
                )
                if sb.health_field is not None:
                    proposals.append(
                        SetPropertyProposal(
                            proposer_rule_id=self._META.rule_id,
                            proposer_rule_version=self._META.version,
                            instance_id=stand_id,
                            field_name=sb.health_field.name,
                            new_value=1.0,
                            reason="fresh crop stand health reset",
                        )
                    )

        return TickEvaluationResult(proposals=proposals, replace_warnings_for_rule=False)

    def explain(self, ctx: RuleReadContext, target: ExplainTarget) -> ExplainTrace:
        if not target.instance_id or not target.field_name:
            raise NotFoundError("instance_id and field_name are required")
        inst = ctx.get_instance(target.instance_id)
        arch = ctx.get_archetype(inst.archetype_id, inst.archetype_version)
        fspec = next((f for f in arch.spec.instance_fields if f.name == target.field_name), None)
        if fspec is None:
            raise NotFoundError(f"Field '{target.field_name}' not found on '{inst.instance_id}'")
        pv = inst.properties.get(target.field_name)
        eff_state = pv.epistemic_state if pv is not None else EpistemicState.UNKNOWN
        eff_val = pv.value if pv is not None else None
        is_pinned = eff_state == EpistemicState.PINNED
        sim_val = pv.simulated_value if (pv is not None and is_pinned) else eff_val
        sim_state = (
            EpistemicState.SIMULATED if sim_val is not None else EpistemicState.UNKNOWN
        )

        return ExplainTrace(
            target=target,
            producing_rule_id=self._META.rule_id,
            producing_rule_version=self._META.version,
            producing_rule_name=self._META.display_name,
            halo_meters=0.0,
            epistemic_state=eff_state,
            effective_value=eff_val,
            si_unit=fspec.si_unit,
            summary=(
                f"Property '{target.field_name}' updated by actor harvest transfer act.harvest"
                + (" (pinned author override active)." if is_pinned else ".")
            ),
            inputs=[
                ExplainInputTerm(
                    name="current_tick",
                    source="world_clock",
                    epistemic_state=EpistemicState.AUTHORED,
                    value=ctx.clock.current_tick,
                )
            ],
            parameters=self.parameter_terms(ctx),
            intermediate_terms=[],
            pin_comparison=ExplainPinComparison(
                is_pinned=is_pinned,
                effective_state=eff_state,
                effective_value=eff_val,
                simulated_state=sim_state,
                simulated_value=sim_val,
                pinned_value=eff_val if is_pinned else None,
                si_unit=fspec.si_unit,
            ),
        )


class EatRule(RulePlugin):
    """Actor-driven daily food withdrawal from linked storage, emitting soft FOOD_SHORTAGE warnings."""

    _META = RuleMetadata(
        rule_id="act.eat",
        version="1.0.0",
        display_name="Actor Daily Food Consumption",
        description=(
            "Inhabitants withdraw daily_food_need from linked storage containers (directly or via "
            "member_of groups); shortfalls record soft FOOD_SHORTAGE events without crashing the tick."
        ),
        update_mode=UpdateMode.STATEFUL_TICK,
        halo_meters=0.0,
        cadence_mode="per_world_day",
        depends_on_rules=["act.harvest", "bio.aging_and_spoilage"],
        inputs=[
            InputRef(kind="world_clock", key="current_tick"),
            InputRef(kind="instance_role", key="inhabitant"),
            InputRef(kind="instance_role", key="storage"),
            InputRef(kind="relationship_semantic", key="uses_storage"),
            InputRef(kind="relationship_semantic", key="member_of", optional=True),
        ],
        outputs=[
            OutputRef(
                kind="instance_property_semantic",
                key="food_stock_mass",
                si_unit="kg",
                value_min=0.0,
                description="Stored Food Mass after Daily Consumption (kg)",
            ),
            OutputRef(
                kind="consistency_warning",
                key="food_shortage",
                description="Non-blocking FOOD_SHORTAGE warning when storage cannot meet daily_food_need",
            ),
        ],
    )

    @property
    def metadata(self) -> RuleMetadata:
        return self._META

    def evaluate(
        self,
        ctx: RuleReadContext,
        target_chunks: Sequence[tuple[int, int]] | None = None,
    ) -> RuleEvaluationResult:
        return RuleEvaluationResult()

    def evaluate_tick(self, ctx: RuleReadContext) -> TickEvaluationResult:
        dt_days = ctx.dt_world_days()
        rels = ctx.list_relationships()
        all_instances = {i.instance_id: i for i in ctx.list_non_singleton_instances()}
        storage_idx = _build_actor_target_index(
            ctx, all_instances, rels, RelationshipSemantic.USES_STORAGE
        )
        stores: dict[str, FieldSpec] = {}
        rem_stock: dict[str, float] = {}
        for iid, inst in all_instances.items():
            stb = _resolve_storage_binding(ctx, inst)
            if stb is not None:
                stock_f, cur_s, _ = stb
                stores[iid] = stock_f
                rem_stock[iid] = max(0.0, cur_s)

        proposals: list[AdjustQuantityProposal | EmitWarningProposal] = []
        for iid in sorted(all_instances):
            inst = all_instances[iid]
            daily_need = _resolve_daily_food_need(ctx, inst)
            if daily_need is None or daily_need <= 0.0:
                continue

            need_kg = round(daily_need * dt_days, 6)
            remaining_need = need_kg
            actor_stores = [s for s in storage_idx.get(iid, ()) if s in stores]

            for store_id in actor_stores:
                if remaining_need <= 1e-6:
                    break
                avail = rem_stock.get(store_id, 0.0)
                if avail <= 1e-6:
                    continue
                take = round(min(remaining_need, avail), 6)
                if take <= 1e-6:
                    continue
                proposals.append(
                    AdjustQuantityProposal(
                        proposer_rule_id=self._META.rule_id,
                        proposer_rule_version=self._META.version,
                        instance_id=store_id,
                        field_name=stores[store_id].name,
                        delta=-take,
                        min_floor=0.0,
                        reason=f"daily consumption by {iid}",
                    )
                )
                rem_stock[store_id] = max(0.0, avail - take)
                remaining_need = max(0.0, remaining_need - take)

            if remaining_need > 1e-4:
                pt = representative_point(inst.geometry) if inst.geometry is not None else None
                proposals.append(
                    EmitWarningProposal(
                        proposer_rule_id=self._META.rule_id,
                        warning_id=f"food_shortage:{iid}",
                        severity="warning",
                        target_kind="instance",
                        target_id=iid,
                        x_m=pt[0] if pt is not None else None,
                        y_m=pt[1] if pt is not None else None,
                        code="FOOD_SHORTAGE",
                        message=(
                            f"Inhabitant '{inst.name}' ({iid}) experienced a food shortfall of "
                            f"{remaining_need:.3f} kg on tick {ctx.clock.current_tick}."
                        ),
                        details={
                            "instance_id": iid,
                            "daily_need_kg": need_kg,
                            "shortfall_kg": round(remaining_need, 6),
                            "tick": ctx.clock.current_tick,
                        },
                    )
                )

        return TickEvaluationResult(proposals=proposals, replace_warnings_for_rule=True)

    def explain(self, ctx: RuleReadContext, target: ExplainTarget) -> ExplainTrace:
        if not target.instance_id or not target.field_name:
            raise NotFoundError("instance_id and field_name are required")
        inst = ctx.get_instance(target.instance_id)
        arch = ctx.get_archetype(inst.archetype_id, inst.archetype_version)
        fspec = next((f for f in arch.spec.instance_fields if f.name == target.field_name), None)
        if fspec is None:
            raise NotFoundError(f"Field '{target.field_name}' not found on '{inst.instance_id}'")
        pv = inst.properties.get(target.field_name)
        eff_state = pv.epistemic_state if pv is not None else EpistemicState.UNKNOWN
        eff_val = pv.value if pv is not None else None
        is_pinned = eff_state == EpistemicState.PINNED
        sim_val = pv.simulated_value if (pv is not None and is_pinned) else eff_val
        sim_state = (
            EpistemicState.SIMULATED if sim_val is not None else EpistemicState.UNKNOWN
        )

        return ExplainTrace(
            target=target,
            producing_rule_id=self._META.rule_id,
            producing_rule_version=self._META.version,
            producing_rule_name=self._META.display_name,
            halo_meters=0.0,
            epistemic_state=eff_state,
            effective_value=eff_val,
            si_unit=fspec.si_unit,
            summary=(
                f"Property '{target.field_name}' updated by daily consumption mechanism act.eat"
                + (" (pinned author override active)." if is_pinned else ".")
            ),
            inputs=[
                ExplainInputTerm(
                    name="current_tick",
                    source="world_clock",
                    epistemic_state=EpistemicState.AUTHORED,
                    value=ctx.clock.current_tick,
                )
            ],
            parameters=self.parameter_terms(ctx),
            intermediate_terms=[
                ExplainIntermediateTerm(
                    name="dt_world_days",
                    label="Step Duration (days)",
                    value=ctx.dt_world_days(),
                    si_unit="day",
                )
            ],
            pin_comparison=ExplainPinComparison(
                is_pinned=is_pinned,
                effective_state=eff_state,
                effective_value=eff_val,
                simulated_state=sim_state,
                simulated_value=sim_val,
                pinned_value=eff_val if is_pinned else None,
                si_unit=fspec.si_unit,
            ),
        )
