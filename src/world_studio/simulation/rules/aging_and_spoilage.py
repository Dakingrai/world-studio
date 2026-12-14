"""RulePlugin bio.aging_and_spoilage: natural-process continuous inhabitant aging and passive storage spoilage."""

from __future__ import annotations

from collections.abc import Sequence

from world_studio.core.errors import NotFoundError
from world_studio.core.types import EpistemicState
from world_studio.schemas_entities.models import InstanceRecord
from world_studio.schemas_entities.semantics import ArchetypeRole, FieldSemantic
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
from world_studio.simulation.proposals import AdjustQuantityProposal


def _resolve_storage_spoilage_rate(
    ctx: RuleReadContext, inst: InstanceRecord
) -> float | None:
    """Resolve storage_spoilage_rate (1/day) from instance property or bound definition property."""
    try:
        arch = ctx.get_archetype(inst.archetype_id, inst.archetype_version)
    except NotFoundError:
        return None
    for inf in arch.spec.instance_fields:
        if inf.semantics == FieldSemantic.STORAGE_SPOILAGE_RATE:
            pv = inst.properties.get(inf.name)
            if (
                pv is not None
                and pv.epistemic_state != EpistemicState.UNKNOWN
                and isinstance(pv.value, (int, float))
            ):
                return float(pv.value)
    if inst.definition_id is not None and inst.definition_version is not None:
        try:
            defn = ctx.get_definition(inst.definition_id, inst.definition_version)
        except NotFoundError:
            return None
        for df in arch.spec.definition_fields:
            if df.semantics == FieldSemantic.STORAGE_SPOILAGE_RATE:
                pv = defn.properties.get(df.name)
                if (
                    pv is not None
                    and pv.epistemic_state != EpistemicState.UNKNOWN
                    and isinstance(pv.value, (int, float))
                ):
                    return float(pv.value)
    return None


class AgingAndSpoilageRule(RulePlugin):
    """Pure natural process advancing continuous inhabitant_age and passive storage food spoilage."""

    _META = RuleMetadata(
        rule_id="bio.aging_and_spoilage",
        version="1.0.0",
        display_name="Continuous Aging & Storage Spoilage",
        description=(
            "Natural process advancing inhabitant_age continuously from days_per_year (with zero fixed "
            "life-stage enums) and decaying food_stock_mass by storage_spoilage_rate."
        ),
        update_mode=UpdateMode.STATEFUL_TICK,
        halo_meters=0.0,
        cadence_mode="per_world_day",
        inputs=[
            InputRef(kind="world_clock", key="current_tick"),
            InputRef(kind="singleton_semantic", key="days_per_year", optional=True),
            InputRef(kind="instance_role", key="inhabitant", optional=True),
            InputRef(kind="instance_role", key="storage", optional=True),
        ],
        outputs=[
            OutputRef(
                kind="instance_property_semantic",
                key="inhabitant_age",
                si_unit="yr",
                value_min=0.0,
                description="Continuous Inhabitant Age (yr)",
            ),
            OutputRef(
                kind="instance_property_semantic",
                key="food_stock_mass",
                si_unit="kg",
                value_min=0.0,
                description="Stored Food Mass after Passive Spoilage (kg)",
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
        days_bind = ctx.get_singleton_semantic(FieldSemantic.DAYS_PER_YEAR)
        days_per_year = (
            float(days_bind.provenance.value)
            if (
                days_bind.is_known
                and isinstance(days_bind.provenance.value, (int, float))
                and float(days_bind.provenance.value) > 0.0
            )
            else None
        )

        proposals: list[AdjustQuantityProposal] = []
        for inst in ctx.list_non_singleton_instances():
            try:
                arch = ctx.get_archetype(inst.archetype_id, inst.archetype_version)
            except NotFoundError:
                continue

            if ArchetypeRole.INHABITANT in arch.spec.roles and days_per_year is not None:
                age_f = next(
                    (
                        f
                        for f in arch.spec.instance_fields
                        if f.semantics == FieldSemantic.INHABITANT_AGE
                    ),
                    None,
                )
                if age_f is not None:
                    age_pv = inst.properties.get(age_f.name)
                    if (
                        age_pv is not None
                        and age_pv.epistemic_state != EpistemicState.UNKNOWN
                        and isinstance(age_pv.value, (int, float))
                    ):
                        proposals.append(
                            AdjustQuantityProposal(
                                proposer_rule_id=self._META.rule_id,
                                proposer_rule_version=self._META.version,
                                instance_id=inst.instance_id,
                                field_name=age_f.name,
                                delta=dt_days / days_per_year,
                                min_floor=0.0,
                                reason="continuous orbital aging",
                            )
                        )

            if ArchetypeRole.STORAGE in arch.spec.roles:
                stock_f = next(
                    (
                        f
                        for f in arch.spec.instance_fields
                        if f.semantics == FieldSemantic.FOOD_STOCK_MASS
                    ),
                    None,
                )
                spoil_rate = _resolve_storage_spoilage_rate(ctx, inst)
                if stock_f is not None and spoil_rate is not None and spoil_rate > 0.0:
                    stock_pv = inst.properties.get(stock_f.name)
                    if (
                        stock_pv is not None
                        and stock_pv.epistemic_state != EpistemicState.UNKNOWN
                        and isinstance(stock_pv.value, (int, float))
                        and float(stock_pv.value) > 0.0
                    ):
                        cur_stock = float(stock_pv.value)
                        loss = round(cur_stock * min(1.0, spoil_rate * dt_days), 6)
                        if loss > 0.0:
                            proposals.append(
                                AdjustQuantityProposal(
                                    proposer_rule_id=self._META.rule_id,
                                    proposer_rule_version=self._META.version,
                                    instance_id=inst.instance_id,
                                    field_name=stock_f.name,
                                    delta=-loss,
                                    min_floor=0.0,
                                    reason="passive storage spoilage",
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

        days_bind = ctx.get_singleton_semantic(FieldSemantic.DAYS_PER_YEAR)
        inputs = [
            ExplainInputTerm(
                name="days_per_year",
                source=days_bind.source_label,
                epistemic_state=days_bind.provenance.epistemic_state,
                value=days_bind.provenance.value,
                si_unit="day",
            )
        ]
        inter = [
            ExplainIntermediateTerm(
                name="dt_world_days",
                label="Step Duration (days)",
                value=ctx.dt_world_days(),
                si_unit="day",
            )
        ]
        spoil_rate = _resolve_storage_spoilage_rate(ctx, inst)
        if spoil_rate is not None:
            inter.append(
                ExplainIntermediateTerm(
                    name="storage_spoilage_rate",
                    label="Storage Spoilage Rate",
                    value=spoil_rate,
                    si_unit="1/day",
                )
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
                f"Property '{target.field_name}' updated by natural aging/spoilage mechanism bio.aging_and_spoilage"
                + (" (pinned author override active)." if is_pinned else ".")
            ),
            inputs=inputs,
            parameters=self.parameter_terms(ctx),
            intermediate_terms=inter,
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
