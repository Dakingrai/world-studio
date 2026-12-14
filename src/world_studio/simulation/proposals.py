"""StateTransitionProposal models and ProposalValidator enforcing the 4-kind constraint taxonomy (ADR-004 / ADR-005)."""

from __future__ import annotations

import math
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from world_studio.core.commands.models import (
    ConsistencyWarningInput,
    StatefulInstanceMutationInput,
)
from world_studio.core.errors import NotFoundError, ValidationError
from world_studio.core.types import EpistemicState, ProvenanceValue
from world_studio.persistence.queries import ReadRepository
from world_studio.schemas_entities.models import (
    DefinitionRecord,
    FieldSpec,
    InstanceRecord,
    RegisteredArchetype,
)
from world_studio.schemas_entities.semantics import FieldSemantic
from world_studio.schemas_entities.validator import coerce_single_field_value


class SetPropertyProposal(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["set_property"] = "set_property"
    proposer_rule_id: str
    proposer_rule_version: str = "1.0.0"
    instance_id: str
    field_name: str
    new_value: Any
    using_power_source: str | None = None
    using_definition_id: str | None = None
    reason: str = ""


class AdjustQuantityProposal(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["adjust_quantity"] = "adjust_quantity"
    proposer_rule_id: str
    proposer_rule_version: str = "1.0.0"
    instance_id: str
    field_name: str
    delta: float
    min_floor: float | None = 0.0
    max_ceiling: float | None = None
    max_ceiling_field: str | None = None
    using_power_source: str | None = None
    using_definition_id: str | None = None
    reason: str = ""


class TransferQuantityProposal(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["transfer_quantity"] = "transfer_quantity"
    proposer_rule_id: str
    proposer_rule_version: str = "1.0.0"
    source_instance_id: str
    source_field: str
    target_instance_id: str
    target_field: str
    target_capacity_field: str | None = None
    amount: float = Field(gt=0.0)
    allow_partial: bool = True
    using_power_source: str | None = None
    using_definition_id: str | None = None
    reason: str = ""


class EmitWarningProposal(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["emit_warning"] = "emit_warning"
    proposer_rule_id: str
    warning_id: str
    severity: Literal["info", "warning"] = "warning"
    target_kind: str = "instance"
    target_id: str
    x_m: float | None = None
    y_m: float | None = None
    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


StateTransitionProposal = Annotated[
    SetPropertyProposal
    | AdjustQuantityProposal
    | TransferQuantityProposal
    | EmitWarningProposal,
    Field(discriminator="kind"),
]


class ProposalOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    accepted: bool
    status: Literal[
        "applied",
        "clamped",
        "pinned_preserved",
        "warning_recorded",
        "rejected_structural",
        "rejected_physical",
        "rejected_capability",
        "rejected_pinned_transfer",
    ]
    proposer_rule_id: str
    proposal_kind: str
    applied_amount: float | None = None
    message: str = ""


class ProposalValidator:
    """Validates stateful proposals over an in-tick staging snapshot under ADR-005 constraint tiers."""

    def __init__(self, *, repo: ReadRepository, world_id: str) -> None:
        self._repo = repo
        self._world_id = world_id
        self._staged: dict[str, InstanceRecord] = {
            inst.instance_id: inst
            for inst in repo.list_instances(world_id, only_singletons=False)
            if not inst.is_singleton and not inst.is_deleted
        }
        self._mutated_ids: set[str] = set()
        self._archs: dict[tuple[str, int], RegisteredArchetype] = {
            (a.archetype_id, a.archetype_version): a for a in repo.list_archetypes(world_id)
        }
        self._defs: dict[tuple[str, int], DefinitionRecord] = {
            (d.definition_id, d.definition_version): d
            for d in repo.list_definitions(world_id, include_archived=True, include_retracted=False)
        }
        self._latest_defs: dict[str, DefinitionRecord] = {}
        for d in self._defs.values():
            cur = self._latest_defs.get(d.definition_id)
            if cur is None or d.definition_version > cur.definition_version:
                self._latest_defs[d.definition_id] = d
        self._permitted_powers = self._resolve_permitted_power_sources()
        self._warnings_by_rule: dict[str, list[ConsistencyWarningInput]] = {}

    @property
    def staged_instances(self) -> dict[str, InstanceRecord]:
        return self._staged

    def get_staged_instance(self, instance_id: str) -> InstanceRecord:
        inst = self._staged.get(instance_id)
        if inst is None:
            raise NotFoundError(f"Staged instance '{instance_id}' not found")
        return inst

    def mutated_instance_inputs(self) -> list[StatefulInstanceMutationInput]:
        return [
            StatefulInstanceMutationInput(
                instance_id=iid,
                properties=self._staged[iid].properties,
            )
            for iid in sorted(self._mutated_ids)
        ]

    def warnings_for_rule(self, rule_id: str) -> list[ConsistencyWarningInput]:
        return list(self._warnings_by_rule.get(rule_id, ()))

    def _resolve_permitted_power_sources(self) -> set[str] | None:
        for sing in sorted(
            self._repo.list_instances(self._world_id, only_singletons=True),
            key=lambda s: s.archetype_id,
        ):
            arch = self._archs.get((sing.archetype_id, sing.archetype_version))
            if arch is None:
                continue
            for f in arch.spec.instance_fields:
                if f.semantics == FieldSemantic.PERMITTED_POWER_SOURCES:
                    pv = sing.properties.get(f.name)
                    if (
                        pv is not None
                        and pv.epistemic_state != EpistemicState.UNKNOWN
                        and isinstance(pv.value, list)
                    ):
                        return {str(x) for x in pv.value}
        return None

    def _check_capability(
        self,
        *,
        proposer_rule_id: str,
        proposal_kind: str,
        using_power_source: str | None,
        using_definition_id: str | None,
        target_instances: list[InstanceRecord],
        setting_field: FieldSpec | None = None,
        setting_value: Any = None,
    ) -> ProposalOutcome | None:
        if self._permitted_powers is None:
            return None

        def _reject(power_val: str, src: str) -> ProposalOutcome:
            return ProposalOutcome(
                accepted=False,
                status="rejected_capability",
                proposer_rule_id=proposer_rule_id,
                proposal_kind=proposal_kind,
                message=(
                    f"Capability violation: power_source {power_val!r} ({src}) is outside world "
                    f"permitted_power_sources {sorted(self._permitted_powers or ())}"
                ),
            )

        if using_power_source is not None and using_power_source not in self._permitted_powers:
            return _reject(using_power_source, "using_power_source")

        if using_definition_id is not None:
            defn = self._latest_defs.get(using_definition_id)
            if defn is None:
                return ProposalOutcome(
                    accepted=False,
                    status="rejected_structural",
                    proposer_rule_id=proposer_rule_id,
                    proposal_kind=proposal_kind,
                    message=f"Referenced equipment definition '{using_definition_id}' does not exist",
                )
            d_arch = self._archs.get((defn.archetype_id, defn.archetype_version))
            if d_arch is not None:
                for df in d_arch.spec.definition_fields:
                    if df.semantics == FieldSemantic.POWER_SOURCE:
                        pv = defn.properties.get(df.name)
                        if (
                            pv is not None
                            and pv.epistemic_state != EpistemicState.UNKNOWN
                            and isinstance(pv.value, str)
                            and pv.value not in self._permitted_powers
                        ):
                            return _reject(pv.value, f"definition:{defn.definition_id}")

        if (
            setting_field is not None
            and setting_field.semantics == FieldSemantic.POWER_SOURCE
            and isinstance(setting_value, str)
            and setting_value not in self._permitted_powers
        ):
            return _reject(setting_value, f"field:{setting_field.name}")

        for inst in target_instances:
            arch = self._archs.get((inst.archetype_id, inst.archetype_version))
            if arch is None:
                continue
            for inf in arch.spec.instance_fields:
                if inf.semantics == FieldSemantic.POWER_SOURCE:
                    pv = inst.properties.get(inf.name)
                    if (
                        pv is not None
                        and pv.epistemic_state not in (EpistemicState.UNKNOWN, EpistemicState.PINNED)
                        and isinstance(pv.value, str)
                        and pv.value not in self._permitted_powers
                    ):
                        return _reject(pv.value, f"instance:{inst.instance_id}.{inf.name}")
            if inst.definition_id is not None and inst.definition_version is not None:
                b_defn = self._defs.get((inst.definition_id, inst.definition_version))
                if b_defn is not None:
                    for df in arch.spec.definition_fields:
                        if df.semantics == FieldSemantic.POWER_SOURCE:
                            pv = b_defn.properties.get(df.name)
                            if (
                                pv is not None
                                and pv.epistemic_state != EpistemicState.UNKNOWN
                                and isinstance(pv.value, str)
                                and pv.value not in self._permitted_powers
                            ):
                                return _reject(
                                    pv.value,
                                    f"definition:{b_defn.definition_id}@v{b_defn.definition_version}",
                                )
        return None

    def _resolve_field(
        self, inst: InstanceRecord, field_name: str
    ) -> tuple[RegisteredArchetype, FieldSpec] | None:
        arch = self._archs.get((inst.archetype_id, inst.archetype_version))
        if arch is None:
            return None
        for f in arch.spec.instance_fields:
            if f.name == field_name:
                return arch, f
        return None

    def _resolve_capacity_ceiling(
        self,
        inst: InstanceRecord,
        arch: RegisteredArchetype,
        target_field: FieldSpec,
        explicit_capacity_field: str | None,
    ) -> float | None:
        if explicit_capacity_field is not None:
            cap_pv = inst.properties.get(explicit_capacity_field)
            if (
                cap_pv is not None
                and cap_pv.epistemic_state != EpistemicState.UNKNOWN
                and isinstance(cap_pv.value, (int, float))
            ):
                return float(cap_pv.value)
            return None

        # Auto-detect STORAGE_CAPACITY_MASS ceiling when mutating FOOD_STOCK_MASS
        if target_field.semantics == FieldSemantic.FOOD_STOCK_MASS:
            for inf in arch.spec.instance_fields:
                if inf.semantics == FieldSemantic.STORAGE_CAPACITY_MASS:
                    pv = inst.properties.get(inf.name)
                    if (
                        pv is not None
                        and pv.epistemic_state != EpistemicState.UNKNOWN
                        and isinstance(pv.value, (int, float))
                    ):
                        return float(pv.value)
            if inst.definition_id is not None and inst.definition_version is not None:
                defn = self._defs.get((inst.definition_id, inst.definition_version))
                if defn is not None:
                    for df in arch.spec.definition_fields:
                        if df.semantics == FieldSemantic.STORAGE_CAPACITY_MASS:
                            pv = defn.properties.get(df.name)
                            if (
                                pv is not None
                                and pv.epistemic_state != EpistemicState.UNKNOWN
                                and isinstance(pv.value, (int, float))
                            ):
                                return float(pv.value)
        return None

    def _commit_staged_property(
        self,
        inst: InstanceRecord,
        field: FieldSpec,
        validated_val: Any,
        *,
        proposer_rule_id: str,
        proposer_rule_version: str,
    ) -> bool:
        """Write validated_val into staged instance, preserving PINNED overrides. Returns True if pin preserved."""
        cur_pv = inst.properties.get(field.name, ProvenanceValue.unknown(si_unit=field.si_unit))
        new_props = dict(inst.properties)
        if cur_pv.epistemic_state == EpistemicState.PINNED:
            new_props[field.name] = ProvenanceValue.pinned(
                cur_pv.value,
                simulated_value=validated_val,
                si_unit=field.si_unit,
                producing_rule_id=proposer_rule_id,
                producing_rule_version=proposer_rule_version,
            )
            self._staged[inst.instance_id] = inst.model_copy(update={"properties": new_props})
            self._mutated_ids.add(inst.instance_id)
            return True

        new_props[field.name] = ProvenanceValue.simulated(
            validated_val,
            producing_rule_id=proposer_rule_id,
            producing_rule_version=proposer_rule_version,
            si_unit=field.si_unit,
        )
        self._staged[inst.instance_id] = inst.model_copy(update={"properties": new_props})
        self._mutated_ids.add(inst.instance_id)
        return False

    def apply_proposal(self, proposal: StateTransitionProposal) -> ProposalOutcome:
        if isinstance(proposal, EmitWarningProposal):
            self._warnings_by_rule.setdefault(proposal.proposer_rule_id, []).append(
                ConsistencyWarningInput(
                    warning_id=proposal.warning_id,
                    severity=proposal.severity,
                    target_kind=proposal.target_kind,
                    target_id=proposal.target_id,
                    x_m=proposal.x_m,
                    y_m=proposal.y_m,
                    code=proposal.code,
                    message=proposal.message,
                    details=proposal.details,
                )
            )
            return ProposalOutcome(
                accepted=True,
                status="warning_recorded",
                proposer_rule_id=proposal.proposer_rule_id,
                proposal_kind=proposal.kind,
                message=proposal.code,
            )

        if isinstance(proposal, SetPropertyProposal):
            inst = self._staged.get(proposal.instance_id)
            if inst is None:
                return ProposalOutcome(
                    accepted=False,
                    status="rejected_structural",
                    proposer_rule_id=proposal.proposer_rule_id,
                    proposal_kind=proposal.kind,
                    message=f"Instance '{proposal.instance_id}' not found",
                )
            resolved = self._resolve_field(inst, proposal.field_name)
            if resolved is None:
                return ProposalOutcome(
                    accepted=False,
                    status="rejected_structural",
                    proposer_rule_id=proposal.proposer_rule_id,
                    proposal_kind=proposal.kind,
                    message=f"Field '{proposal.field_name}' not found on '{inst.archetype_id}'",
                )
            _, field = resolved
            if field.derived_by_rule is not None:
                return ProposalOutcome(
                    accepted=False,
                    status="rejected_structural",
                    proposer_rule_id=proposal.proposer_rule_id,
                    proposal_kind=proposal.kind,
                    message=f"Field '{field.name}' is stateless derived by '{field.derived_by_rule}'",
                )

            cap_err = self._check_capability(
                proposer_rule_id=proposal.proposer_rule_id,
                proposal_kind=proposal.kind,
                using_power_source=proposal.using_power_source,
                using_definition_id=proposal.using_definition_id,
                target_instances=[inst],
                setting_field=field,
                setting_value=proposal.new_value,
            )
            if cap_err is not None:
                return cap_err

            try:
                coerced = coerce_single_field_value(field, proposal.new_value)
            except ValidationError as exc:
                return ProposalOutcome(
                    accepted=False,
                    status="rejected_structural",
                    proposer_rule_id=proposal.proposer_rule_id,
                    proposal_kind=proposal.kind,
                    message=str(exc),
                )
            if coerced.epistemic_state == EpistemicState.UNKNOWN:
                return ProposalOutcome(
                    accepted=False,
                    status="rejected_structural",
                    proposer_rule_id=proposal.proposer_rule_id,
                    proposal_kind=proposal.kind,
                    message="SetPropertyProposal new_value cannot be None/UNKNOWN",
                )

            was_pinned = self._commit_staged_property(
                inst,
                field,
                coerced.value,
                proposer_rule_id=proposal.proposer_rule_id,
                proposer_rule_version=proposal.proposer_rule_version,
            )
            return ProposalOutcome(
                accepted=True,
                status="pinned_preserved" if was_pinned else "applied",
                proposer_rule_id=proposal.proposer_rule_id,
                proposal_kind=proposal.kind,
                message=proposal.reason,
            )

        if isinstance(proposal, AdjustQuantityProposal):
            if not math.isfinite(proposal.delta):
                return ProposalOutcome(
                    accepted=False,
                    status="rejected_structural",
                    proposer_rule_id=proposal.proposer_rule_id,
                    proposal_kind=proposal.kind,
                    message="Non-finite delta",
                )
            inst = self._staged.get(proposal.instance_id)
            if inst is None:
                return ProposalOutcome(
                    accepted=False,
                    status="rejected_structural",
                    proposer_rule_id=proposal.proposer_rule_id,
                    proposal_kind=proposal.kind,
                    message=f"Instance '{proposal.instance_id}' not found",
                )
            resolved = self._resolve_field(inst, proposal.field_name)
            if resolved is None:
                return ProposalOutcome(
                    accepted=False,
                    status="rejected_structural",
                    proposer_rule_id=proposal.proposer_rule_id,
                    proposal_kind=proposal.kind,
                    message=f"Field '{proposal.field_name}' not found on '{inst.archetype_id}'",
                )
            arch, field = resolved
            cap_err = self._check_capability(
                proposer_rule_id=proposal.proposer_rule_id,
                proposal_kind=proposal.kind,
                using_power_source=proposal.using_power_source,
                using_definition_id=proposal.using_definition_id,
                target_instances=[inst],
            )
            if cap_err is not None:
                return cap_err

            cur_pv = inst.properties.get(field.name)
            if (
                cur_pv is None
                or cur_pv.epistemic_state == EpistemicState.UNKNOWN
                or isinstance(cur_pv.value, bool)
                or not isinstance(cur_pv.value, (int, float))
            ):
                return ProposalOutcome(
                    accepted=False,
                    status="rejected_physical",
                    proposer_rule_id=proposal.proposer_rule_id,
                    proposal_kind=proposal.kind,
                    message=f"Cannot adjust unknown or non-numeric field '{field.name}'",
                )

            base_val = (
                float(cur_pv.simulated_value)
                if (
                    cur_pv.epistemic_state == EpistemicState.PINNED
                    and isinstance(cur_pv.simulated_value, (int, float))
                    and not isinstance(cur_pv.simulated_value, bool)
                )
                else float(cur_pv.value)
            )
            raw_target = base_val + float(proposal.delta)

            lo_bounds = [
                b
                for b in (proposal.min_floor, field.min_value)
                if b is not None
            ]
            cap_ceil = self._resolve_capacity_ceiling(
                inst, arch, field, proposal.max_ceiling_field
            )
            hi_bounds = [
                b
                for b in (proposal.max_ceiling, field.max_value, cap_ceil)
                if b is not None
            ]
            eff_lo = max(lo_bounds) if lo_bounds else -math.inf
            eff_hi = min(hi_bounds) if hi_bounds else math.inf
            if eff_lo > eff_hi:
                return ProposalOutcome(
                    accepted=False,
                    status="rejected_physical",
                    proposer_rule_id=proposal.proposer_rule_id,
                    proposal_kind=proposal.kind,
                    message=f"Inconsistent physical bounds [{eff_lo}, {eff_hi}] on '{field.name}'",
                )

            clamped_val = min(max(raw_target, eff_lo), eff_hi)
            was_clamped = abs(clamped_val - raw_target) > 1e-12
            final_val: int | float = (
                int(round(clamped_val)) if field.field_type.value == "int" else clamped_val
            )
            try:
                coerced = coerce_single_field_value(field, final_val)
            except ValidationError as exc:
                return ProposalOutcome(
                    accepted=False,
                    status="rejected_structural",
                    proposer_rule_id=proposal.proposer_rule_id,
                    proposal_kind=proposal.kind,
                    message=str(exc),
                )

            was_pinned = self._commit_staged_property(
                inst,
                field,
                coerced.value,
                proposer_rule_id=proposal.proposer_rule_id,
                proposer_rule_version=proposal.proposer_rule_version,
            )
            applied_delta = 0.0 if was_pinned else (float(coerced.value) - float(cur_pv.value))  # type: ignore[arg-type]
            return ProposalOutcome(
                accepted=True,
                status="pinned_preserved"
                if was_pinned
                else ("clamped" if was_clamped else "applied"),
                proposer_rule_id=proposal.proposer_rule_id,
                proposal_kind=proposal.kind,
                applied_amount=applied_delta,
                message=proposal.reason,
            )

        # TransferQuantityProposal
        if not math.isfinite(proposal.amount) or proposal.amount <= 0.0:
            return ProposalOutcome(
                accepted=False,
                status="rejected_structural",
                proposer_rule_id=proposal.proposer_rule_id,
                proposal_kind=proposal.kind,
                message="Transfer amount must be positive and finite",
            )
        if (
            proposal.source_instance_id == proposal.target_instance_id
            and proposal.source_field == proposal.target_field
        ):
            return ProposalOutcome(
                accepted=False,
                status="rejected_structural",
                proposer_rule_id=proposal.proposer_rule_id,
                proposal_kind=proposal.kind,
                message="Source and target of TransferQuantityProposal cannot be identical",
            )

        src_inst = self._staged.get(proposal.source_instance_id)
        tgt_inst = self._staged.get(proposal.target_instance_id)
        if src_inst is None or tgt_inst is None:
            return ProposalOutcome(
                accepted=False,
                status="rejected_structural",
                proposer_rule_id=proposal.proposer_rule_id,
                proposal_kind=proposal.kind,
                message="Transfer source or target instance not found",
            )

        src_res = self._resolve_field(src_inst, proposal.source_field)
        tgt_res = self._resolve_field(tgt_inst, proposal.target_field)
        if src_res is None or tgt_res is None:
            return ProposalOutcome(
                accepted=False,
                status="rejected_structural",
                proposer_rule_id=proposal.proposer_rule_id,
                proposal_kind=proposal.kind,
                message="Transfer source or target field not found on archetype",
            )
        _, src_field = src_res
        tgt_arch, tgt_field = tgt_res
        if src_field.si_unit != tgt_field.si_unit:
            return ProposalOutcome(
                accepted=False,
                status="rejected_structural",
                proposer_rule_id=proposal.proposer_rule_id,
                proposal_kind=proposal.kind,
                message=(
                    f"Unit mismatch in transfer: '{src_field.name}' ({src_field.si_unit}) -> "
                    f"'{tgt_field.name}' ({tgt_field.si_unit})"
                ),
            )

        cap_err = self._check_capability(
            proposer_rule_id=proposal.proposer_rule_id,
            proposal_kind=proposal.kind,
            using_power_source=proposal.using_power_source,
            using_definition_id=proposal.using_definition_id,
            target_instances=[src_inst, tgt_inst],
        )
        if cap_err is not None:
            return cap_err

        src_pv = src_inst.properties.get(src_field.name)
        tgt_pv = tgt_inst.properties.get(tgt_field.name)
        if (
            src_pv is None
            or tgt_pv is None
            or src_pv.epistemic_state == EpistemicState.UNKNOWN
            or tgt_pv.epistemic_state == EpistemicState.UNKNOWN
            or isinstance(src_pv.value, bool)
            or isinstance(tgt_pv.value, bool)
            or not isinstance(src_pv.value, (int, float))
            or not isinstance(tgt_pv.value, (int, float))
        ):
            return ProposalOutcome(
                accepted=False,
                status="rejected_physical",
                proposer_rule_id=proposal.proposer_rule_id,
                proposal_kind=proposal.kind,
                message="Cannot transfer across unknown or non-numeric stock fields",
            )

        if (
            src_pv.epistemic_state == EpistemicState.PINNED
            or tgt_pv.epistemic_state == EpistemicState.PINNED
        ):
            return ProposalOutcome(
                accepted=False,
                status="rejected_pinned_transfer",
                proposer_rule_id=proposal.proposer_rule_id,
                proposal_kind=proposal.kind,
                message="Conserved quantity transfer blocked because source or target stock is PINNED",
            )

        src_floor = max(0.0, src_field.min_value if src_field.min_value is not None else 0.0)
        available = max(0.0, float(src_pv.value) - src_floor)

        cap_ceil = self._resolve_capacity_ceiling(
            tgt_inst, tgt_arch, tgt_field, proposal.target_capacity_field
        )
        tgt_ceil_candidates = [b for b in (tgt_field.max_value, cap_ceil) if b is not None]
        headroom = (
            max(0.0, min(tgt_ceil_candidates) - float(tgt_pv.value))
            if tgt_ceil_candidates
            else math.inf
        )

        actual = min(float(proposal.amount), available, headroom)
        if actual <= 0.0 or (not proposal.allow_partial and actual + 1e-12 < proposal.amount):
            return ProposalOutcome(
                accepted=False,
                status="rejected_physical",
                proposer_rule_id=proposal.proposer_rule_id,
                proposal_kind=proposal.kind,
                applied_amount=0.0,
                message="Insufficient source quantity or zero target capacity headroom",
            )

        new_src_val = coerce_single_field_value(src_field, float(src_pv.value) - actual).value
        # Re-read target in case source_instance_id == target_instance_id (different fields)
        self._commit_staged_property(
            src_inst,
            src_field,
            new_src_val,
            proposer_rule_id=proposal.proposer_rule_id,
            proposer_rule_version=proposal.proposer_rule_version,
        )
        refreshed_tgt = self._staged[proposal.target_instance_id]
        new_tgt_val = coerce_single_field_value(tgt_field, float(tgt_pv.value) + actual).value
        self._commit_staged_property(
            refreshed_tgt,
            tgt_field,
            new_tgt_val,
            proposer_rule_id=proposal.proposer_rule_id,
            proposer_rule_version=proposal.proposer_rule_version,
        )
        was_clamped = abs(actual - float(proposal.amount)) > 1e-12
        return ProposalOutcome(
            accepted=True,
            status="clamped" if was_clamped else "applied",
            proposer_rule_id=proposal.proposer_rule_id,
            proposal_kind=proposal.kind,
            applied_amount=actual,
            message=proposal.reason,
        )
