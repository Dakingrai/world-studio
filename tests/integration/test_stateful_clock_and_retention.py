"""Milestone 3 Step 5 integration tests: Active WorldClock, ProposalValidator (4-kind constraint taxonomy),
bit-exact tick determinism, ADR-001 undo vs stateful simulation guard, and tiered auto-snapshot retention.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest

from world_studio.core.commands.bus import CommandBus
from world_studio.core.commands.models import (
    ConfigureClockCommand,
    CreateDefinitionCommand,
    CreateInstanceCommand,
    CreateSnapshotCommand,
    CreateWorldCommand,
    PinInstancePropertyCommand,
    RegisterArchetypeCommand,
    RestoreSnapshotCommand,
    UndoCommand,
    UpdateInstanceCommand,
    UpsertNoteCommand,
    UpsertSingletonInstanceCommand,
)
from world_studio.core.errors import UndoBlockedBySimulationError
from world_studio.core.types import EpistemicState, PlanarGeometry
from world_studio.persistence.canonical_hash import compute_current_state_hash
from world_studio.persistence.db import Database
from world_studio.persistence.export_import import export_world, import_world
from world_studio.persistence.queries import ReadRepository
from world_studio.persistence.schema import initialize_database
from world_studio.schemas_entities.models import RuleParameterSpec, RuleParameterType
from world_studio.simulation.plugin import (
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
    ProposalValidator,
    SetPropertyProposal,
    TransferQuantityProposal,
)
from world_studio.simulation.registry import RuleRegistry
from world_studio.simulation.runner import SimulationRunner

CALENDAR_AND_TECH_YAML = """
archetype_id: synthetic_world_core
kind: singleton
display_name: World Calendar & Tech
instance_fields:
  - name: day_len_s
    label: Day Length
    field_type: float
    si_unit: s
    semantics: day_length
  - name: year_days
    label: Days Per Year
    field_type: float
    si_unit: day
    semantics: days_per_year
  - name: seasons
    label: Seasons
    field_type: season_list
    semantics: seasons
  - name: allowed_power
    label: Permitted Power Sources
    field_type: json
    semantics: permitted_power_sources
"""

STORAGE_ARCH_YAML = """
archetype_id: synthetic_store
kind: instance_only
display_name: Store
roles: [storage]
geometry:
  allowed_geometry_types: [Point]
  geometry_required: false
instance_fields:
  - name: cap_kg
    label: Capacity
    field_type: float
    si_unit: kg
    semantics: storage_capacity_mass
    min_value: 0.0
    required: true
  - name: stock_kg
    label: Food Stock
    field_type: float
    si_unit: kg
    semantics: food_stock_mass
    min_value: 0.0
    required: true
  - name: note_score
    label: Inspection Score
    field_type: float
    si_unit: "1"
    min_value: 0.0
    max_value: 1.0
"""

EQUIPMENT_ARCH_YAML = """
archetype_id: synthetic_gear
kind: entity_pair
display_name: Gear
geometry:
  allowed_geometry_types: [Point]
  geometry_required: false
definition_fields:
  - name: power_mode
    label: Power Source
    field_type: enum
    enum_values: [manual, animal_draft, mechanical, internal_combustion, electric]
    semantics: power_source
    required: true
instance_fields:
  - name: wear_score
    label: Wear Score
    field_type: float
    si_unit: "1"
    min_value: 0.0
    max_value: 1.0
"""


class _StochasticStockRule(RulePlugin):
    """Test STATEFUL_TICK plugin exercising ctx.rng(), mass transfers, and per_world_day cadence."""

    def __init__(self, *, per_day: bool = False) -> None:
        self._meta = RuleMetadata(
            rule_id="test.stochastic_stock",
            version="1.0.0",
            display_name="Test Stochastic Stock Transfer",
            description="Deterministic PRNG-driven stock drift and transfer rule for clock verification.",
            update_mode=UpdateMode.STATEFUL_TICK,
            halo_meters=0.0,
            cadence_mode="per_world_day" if per_day else "every_n_ticks",
            cadence_ticks=1,
            inputs=[
                InputRef(kind="world_clock", key="current_tick"),
                InputRef(kind="instance_role", key="storage"),
            ],
            outputs=[
                OutputRef(kind="instance_property_semantic", key="food_stock_mass", si_unit="kg"),
            ],
            parameters=[
                RuleParameterSpec(
                    name="max_daily_gain_kg",
                    label="Max Daily Gain",
                    param_type=RuleParameterType.FLOAT,
                    default=5.0,
                    si_unit="kg",
                    min_value=0.0,
                    max_value=50.0,
                )
            ],
        )

    @property
    def metadata(self) -> RuleMetadata:
        return self._meta

    def evaluate(
        self,
        ctx: RuleReadContext,
        target_chunks: Sequence[tuple[int, int]] | None = None,
    ) -> RuleEvaluationResult:
        return RuleEvaluationResult()

    def evaluate_tick(self, ctx: RuleReadContext) -> TickEvaluationResult:
        stores = [
            inst
            for inst in ctx.list_non_singleton_instances()
            if inst.archetype_id == "synthetic_store"
        ]
        if not stores:
            return TickEvaluationResult()

        dt_days = ctx.dt_world_days()
        max_gain = float(ctx.parameters["max_daily_gain_kg"]) * dt_days
        proposals: list[object] = []

        for st in stores:
            rng = ctx.rng(scope=st.instance_id)
            gain = round(rng.uniform(0.5 * dt_days, max(0.5 * dt_days, max_gain)), 6)
            proposals.append(
                AdjustQuantityProposal(
                    proposer_rule_id=self._meta.rule_id,
                    proposer_rule_version=self._meta.version,
                    instance_id=st.instance_id,
                    field_name="stock_kg",
                    delta=gain,
                    min_floor=0.0,
                    reason="stochastic daily replenishment",
                )
            )

        if len(stores) >= 2:
            rng_x = ctx.rng(scope="transfer")
            xfer = round(rng_x.uniform(1.0 * dt_days, 3.0 * dt_days), 6)
            proposals.append(
                TransferQuantityProposal(
                    proposer_rule_id=self._meta.rule_id,
                    proposer_rule_version=self._meta.version,
                    source_instance_id=stores[0].instance_id,
                    source_field="stock_kg",
                    target_instance_id=stores[1].instance_id,
                    target_field="stock_kg",
                    amount=xfer,
                    reason="rebalance stores",
                )
            )

        return TickEvaluationResult(proposals=proposals)

    def explain(self, ctx: RuleReadContext, target: ExplainTarget) -> ExplainTrace:
        return ExplainTrace(
            target=target,
            producing_rule_id=self._meta.rule_id,
            producing_rule_version=self._meta.version,
            producing_rule_name=self._meta.display_name,
            halo_meters=0.0,
            epistemic_state=EpistemicState.SIMULATED,
            effective_value=None,
            summary="Test trace",
            inputs=[],
            parameters=[],
            intermediate_terms=[],
            pin_comparison=ExplainPinComparison(
                is_pinned=False,
                effective_state=EpistemicState.SIMULATED,
                simulated_state=EpistemicState.SIMULATED,
            ),
        )


def _setup_test_env(
    tmp_path: Path,
    name: str,
    *,
    world_id: str | None = None,
    seed: int = 12345,
    per_day_rule: bool = False,
) -> tuple[Database, ReadRepository, CommandBus, SimulationRunner, str]:
    db = Database(tmp_path / f"{name}.sqlite")
    initialize_database(db)
    repo = ReadRepository(db)
    bus = CommandBus(db)

    reg = RuleRegistry()
    reg.register(_StochasticStockRule(per_day=per_day_rule))
    runner = SimulationRunner(bus=bus, repo=repo, registry=reg)

    wid = world_id or f"w_{name}"
    bus.execute(CreateWorldCommand(world_id=wid, name=f"World {name}", prng_seed=seed))
    for yml in (CALENDAR_AND_TECH_YAML, STORAGE_ARCH_YAML, EQUIPMENT_ARCH_YAML):
        bus.execute(RegisterArchetypeCommand(world_id=wid, yaml_content=yml))

    bus.execute(
        UpsertSingletonInstanceCommand(
            world_id=wid,
            archetype_id="synthetic_world_core",
            properties={
                "day_len_s": 86400.0,
                "year_days": 80.0,
                "seasons": [
                    {"season_id": "s1_wet", "name": "Early Wet", "start_day_of_year": 0.0, "duration_days": 20.0},
                    {"season_id": "s2_peak", "name": "Peak Wet", "start_day_of_year": 20.0, "duration_days": 20.0},
                    {"season_id": "s3_dry", "name": "Dry", "start_day_of_year": 40.0, "duration_days": 20.0},
                    {"season_id": "s4_late", "name": "Late Dry", "start_day_of_year": 60.0, "duration_days": 20.0},
                ],
                "allowed_power": ["manual", "animal_draft", "mechanical"],
            },
        )
    )
    return db, repo, bus, runner, wid


def test_proposal_validator_enforces_bounds_conservation_capability_and_pin_immunity(
    tmp_path: Path,
) -> None:
    """Verify the 4-kind constraint taxonomy in ProposalValidator: structural rejection, physical clamping
    and mass conservation, capability rejection on non-permitted power sources, soft warning recording,
    and PINNED override immunity.
    """
    db, repo, bus, _, wid = _setup_test_env(tmp_path, "validator")

    # Author creates both a permitted manual cart and an anachronistic diesel relic:
    # per ADR-005, author edits succeed with a non-blocking CAPABILITY_POWER_SOURCE_MISMATCH warning!
    bus.execute(
        CreateDefinitionCommand(
            world_id=wid,
            definition_id="hand_cart",
            archetype_id="synthetic_gear",
            name="Wooden Hand Cart",
            properties={"power_mode": "manual"},
        )
    )
    bus.execute(
        CreateDefinitionCommand(
            world_id=wid,
            definition_id="diesel_relic",
            archetype_id="synthetic_gear",
            name="Ancient Diesel Engine",
            properties={"power_mode": "internal_combustion"},
        )
    )
    cap_warns = [
        w for w in repo.list_consistency_warnings(wid) if w["code"] == "CAPABILITY_POWER_SOURCE_MISMATCH"
    ]
    assert len(cap_warns) == 1
    assert cap_warns[0]["target_id"] == "diesel_relic@v1"

    bus.execute(
        CreateInstanceCommand(
            world_id=wid,
            instance_id="store_a",
            archetype_id="synthetic_store",
            name="Granary A",
            geometry=PlanarGeometry.point(10.0, 10.0),
            properties={"cap_kg": 100.0, "stock_kg": 80.0, "note_score": 0.9},
        )
    )
    bus.execute(
        CreateInstanceCommand(
            world_id=wid,
            instance_id="store_b",
            archetype_id="synthetic_store",
            name="Granary B",
            geometry=PlanarGeometry.point(20.0, 10.0),
            properties={"cap_kg": 50.0, "stock_kg": 40.0, "note_score": 0.8},
        )
    )
    bus.execute(
        PinInstancePropertyCommand(
            world_id=wid,
            instance_id="store_a",
            field_name="note_score",
            pinned_value=0.95,
        )
    )

    validator = ProposalValidator(repo=repo, world_id=wid)

    # 1. PINNED property preserves author pin while recording simulated_value
    out_pin = validator.apply_proposal(
        SetPropertyProposal(
            proposer_rule_id="test.rule",
            proposer_rule_version="1.2.0",
            instance_id="store_a",
            field_name="note_score",
            new_value=0.4,
        )
    )
    assert out_pin.accepted is True
    assert out_pin.status == "pinned_preserved"
    pv_pinned = validator.get_staged_instance("store_a").properties["note_score"]
    assert pv_pinned.epistemic_state == EpistemicState.PINNED
    assert pv_pinned.value == pytest.approx(0.95)
    assert pv_pinned.simulated_value == pytest.approx(0.4)
    assert pv_pinned.producing_rule_id == "test.rule"

    # 2. Unpinned property transition writes EpistemicState.SIMULATED
    out_sim = validator.apply_proposal(
        SetPropertyProposal(
            proposer_rule_id="test.rule",
            proposer_rule_version="1.2.0",
            instance_id="store_b",
            field_name="note_score",
            new_value=0.65,
        )
    )
    assert out_sim.accepted is True
    assert out_sim.status == "applied"
    pv_sim = validator.get_staged_instance("store_b").properties["note_score"]
    assert pv_sim.epistemic_state == EpistemicState.SIMULATED
    assert pv_sim.value == pytest.approx(0.65)

    # 3. Structural validation blocks out-of-range values ([0.0, 1.0])
    out_struct = validator.apply_proposal(
        SetPropertyProposal(
            proposer_rule_id="test.rule",
            instance_id="store_b",
            field_name="note_score",
            new_value=2.5,
        )
    )
    assert out_struct.accepted is False
    assert out_struct.status == "rejected_structural"

    # 4. Physical law: conserved mass transfer clamps to target storage_capacity_mass (50 - 40 = 10 kg headroom)
    out_xfer = validator.apply_proposal(
        TransferQuantityProposal(
            proposer_rule_id="test.rule",
            source_instance_id="store_a",
            source_field="stock_kg",
            target_instance_id="store_b",
            target_field="stock_kg",
            amount=25.0,
            using_definition_id="hand_cart",
        )
    )
    assert out_xfer.accepted is True
    assert out_xfer.status == "clamped"
    assert out_xfer.applied_amount == pytest.approx(10.0)
    assert validator.get_staged_instance("store_a").properties["stock_kg"].value == pytest.approx(70.0)
    assert validator.get_staged_instance("store_b").properties["stock_kg"].value == pytest.approx(50.0)

    # 5. Capability enforcement: simulation proposal using electric power or diesel_relic is rejected!
    out_cap_direct = validator.apply_proposal(
        AdjustQuantityProposal(
            proposer_rule_id="test.rule",
            instance_id="store_a",
            field_name="stock_kg",
            delta=-5.0,
            using_power_source="electric",
        )
    )
    assert out_cap_direct.accepted is False
    assert out_cap_direct.status == "rejected_capability"

    out_cap_def = validator.apply_proposal(
        AdjustQuantityProposal(
            proposer_rule_id="test.rule",
            instance_id="store_a",
            field_name="stock_kg",
            delta=-5.0,
            using_definition_id="diesel_relic",
        )
    )
    assert out_cap_def.accepted is False
    assert out_cap_def.status == "rejected_capability"
    assert validator.get_staged_instance("store_a").properties["stock_kg"].value == pytest.approx(70.0)

    # 6. Cultural / domain soft warning recorded without rejecting tick
    out_warn = validator.apply_proposal(
        EmitWarningProposal(
            proposer_rule_id="test.rule",
            warning_id="shortage:store_a",
            target_id="store_a",
            code="FOOD_SHORTAGE",
            message="Low food reserves",
        )
    )
    assert out_warn.accepted is True
    assert out_warn.status == "warning_recorded"
    assert len(validator.warnings_for_rule("test.rule")) == 1

    db.close()


def test_clock_determinism_identical_start_seed_and_ticks_yield_identical_state_hash(
    tmp_path: Path,
) -> None:
    """Advancing identical seeded worlds by 50 ticks in one batch vs mixed single-tick, next_day,
    next_season, and mid-run canonical export/import produces bit-identical current_state_hash.
    """
    db_a, repo_a, bus_a, runner_a, wid_a = _setup_test_env(
        tmp_path, "det_a", world_id="w_det", seed=987654
    )
    bus_a.execute(
        CreateInstanceCommand(
            world_id=wid_a,
            instance_id="store_1",
            archetype_id="synthetic_store",
            name="Primary Store",
            properties={"cap_kg": 500.0, "stock_kg": 100.0},
        )
    )
    bus_a.execute(
        CreateInstanceCommand(
            world_id=wid_a,
            instance_id="store_2",
            archetype_id="synthetic_store",
            name="Secondary Store",
            properties={"cap_kg": 500.0, "stock_kg": 50.0},
        )
    )

    init_bundle = tmp_path / "init_bundle"
    export_world(db_a, wid_a, init_bundle)

    db_b = Database(tmp_path / "det_b.sqlite")
    initialize_database(db_b)
    repo_b = ReadRepository(db_b)
    bus_b = CommandBus(db_b)
    reg_b = RuleRegistry()
    reg_b.register(_StochasticStockRule())
    runner_b = SimulationRunner(bus=bus_b, repo=repo_b, registry=reg_b)
    wid_b = import_world(init_bundle, db_b)

    assert repo_a.get_world_clock(wid_a).seconds_per_tick == pytest.approx(86400.0)
    assert compute_current_state_hash(repo_a, wid_a) == compute_current_state_hash(repo_b, wid_b)

    # World A: single 50-tick batch
    res_a = runner_a.advance_ticks(wid_a, ticks=50)
    assert res_a["end_tick"] == 50

    # World B: mixed 1-tick, next_day, next_season, plus mid-run canonical export/import into World C
    runner_b.advance_ticks(wid_b, ticks=1)
    runner_b.advance_ticks(wid_b, until="next_day")
    runner_b.advance_ticks(wid_b, until="next_season")  # reaches tick 20 (start of s2_peak)
    assert repo_b.get_world_clock(wid_b).current_tick == 20

    export_dir = tmp_path / "mid_run_bundle"
    export_world(db_b, wid_b, export_dir)

    db_c = Database(tmp_path / "det_c.sqlite")
    initialize_database(db_c)
    repo_c = ReadRepository(db_c)
    bus_c = CommandBus(db_c)
    reg_c = RuleRegistry()
    reg_c.register(_StochasticStockRule())
    runner_c = SimulationRunner(bus=bus_c, repo=repo_c, registry=reg_c)
    wid_c = import_world(export_dir, db_c)

    runner_b.advance_ticks(wid_b, ticks=30)
    runner_c.advance_ticks(wid_c, until="next_season")  # 20 -> 40
    runner_c.advance_ticks(wid_c, ticks=10)  # 40 -> 50

    hash_a = compute_current_state_hash(repo_a, wid_a)
    hash_b = compute_current_state_hash(repo_b, wid_b)
    hash_c = compute_current_state_hash(repo_c, wid_c)
    assert hash_a == hash_b == hash_c

    # Also verify configurable sub-daily resolution (1-hour tick) runs per_world_day rules every 24 ticks
    db_hr, repo_hr, bus_hr, runner_hr, wid_hr = _setup_test_env(
        tmp_path, "hourly", seed=42, per_day_rule=True
    )
    bus_hr.execute(ConfigureClockCommand(world_id=wid_hr, seconds_per_tick=3600.0))
    bus_hr.execute(
        CreateInstanceCommand(
            world_id=wid_hr,
            instance_id="store_hr",
            archetype_id="synthetic_store",
            name="Hourly Store",
            properties={"cap_kg": 200.0, "stock_kg": 50.0},
        )
    )
    res_23 = runner_hr.advance_ticks(wid_hr, ticks=23)
    assert res_23["proposal_count"] == 0
    res_24 = runner_hr.advance_ticks(wid_hr, ticks=1)
    assert res_24["proposal_count"] == 1
    assert repo_hr.get_instance(wid_hr, "store_hr").properties["stock_kg"].value > 50.0

    db_a.close()
    db_b.close()
    db_c.close()
    db_hr.close()


def test_auto_snapshot_retention_policy_and_bounded_storage_growth(tmp_path: Path) -> None:
    """Verify tiered auto-snapshot retention preserves all manual snapshots, keeps last K recent
    auto-snapshots plus 1 anchor per season across multi-year runs, and round-trips via export/import.
    """
    db, repo, bus, runner, wid = _setup_test_env(tmp_path, "retention")
    bus.execute(
        CreateInstanceCommand(
            world_id=wid,
            instance_id="store_main",
            archetype_id="synthetic_store",
            name="Main Granary",
            properties={"cap_kg": 5000.0, "stock_kg": 100.0},
        )
    )
    bus.execute(
        ConfigureClockCommand(
            world_id=wid,
            auto_snapshot_interval_ticks=1,
            auto_snapshot_keep_recent=8,
            auto_snapshot_keep_one_per_season=True,
        )
    )

    bus.execute(CreateSnapshotCommand(world_id=wid, label="Manual Baseline"))
    runner.advance_ticks(wid, ticks=120)
    bus.execute(CreateSnapshotCommand(world_id=wid, label="Manual Midpoint"))
    runner.advance_ticks(wid, ticks=280)  # Total = 400 ticks = 5 years * 4 seasons = 20 seasons

    snaps = repo.list_snapshots(wid)
    manual_snaps = [s for s in snaps if not s.is_auto]
    auto_snaps = [s for s in snaps if s.is_auto]

    assert [s.label for s in manual_snaps] == ["Manual Baseline", "Manual Midpoint"]
    # Ticks 1..399 span 20 seasons (y0:s1_wet..y4:s4_late) and tick 400 enters y5:s1_wet (21st season)
    assert len(auto_snaps) <= 29
    season_keys = {s.season_key for s in auto_snaps if s.season_key is not None}
    assert len(season_keys) == 21

    # Export / import round-trips auto_snapshot_* config and is_auto / season_key metadata
    bundle_dir = tmp_path / "ret_bundle"
    export_world(db, wid, bundle_dir)
    db_imp = Database(tmp_path / "ret_imp.sqlite")
    wid_imported = import_world(bundle_dir, db_imp)
    repo_imp = ReadRepository(db_imp)
    imp_clock = repo_imp.get_world_clock(wid_imported)
    assert imp_clock.auto_snapshot_interval_ticks == 1
    assert imp_clock.auto_snapshot_keep_recent == 8
    assert imp_clock.auto_snapshot_keep_one_per_season is True
    imp_snaps = repo_imp.list_snapshots(wid_imported)
    assert len([s for s in imp_snaps if s.is_auto]) == len(auto_snaps)
    db_imp.close()

    # Restore an early seasonal anchor (y1:s2_peak = year 1 * 80 + day 20 = tick 100)
    anchor = next(s for s in auto_snaps if s.season_key == "y1:s2_peak")
    bus.execute(RestoreSnapshotCommand(world_id=wid, snapshot_id=anchor.snapshot_id))
    assert repo.get_world_clock(wid).current_tick == 100

    db.close()


def test_adr001_undo_refused_on_stateful_tick_mutated_target_and_allowed_on_untouched_note(
    tmp_path: Path,
) -> None:
    """Verify ADR-001 selective undo guard blocks undoing an author edit whose target instance
    was subsequently mutated by ApplyStatefulTick, while permitting undo on an untouched note.
    """
    db, repo, bus, runner, wid = _setup_test_env(tmp_path, "undo_guard")
    bus.execute(
        CreateInstanceCommand(
            world_id=wid,
            instance_id="store_1",
            archetype_id="synthetic_store",
            name="Granary",
            properties={"cap_kg": 300.0, "stock_kg": 40.0},
        )
    )

    bus.execute(
        UpdateInstanceCommand(
            world_id=wid,
            instance_id="store_1",
            properties={"stock_kg": 60.0},
        )
    )
    bus.execute(
        UpsertNoteCommand(
            world_id=wid,
            note_id="village_chronicle",
            title="Village Chronicle",
            body_md="Year 1 begins peacefully.",
        )
    )

    runner.advance_ticks(wid, ticks=1)

    # Top of undo stack is the untouched note -> Undo succeeds
    bus.execute(UndoCommand(world_id=wid))

    # Next on undo stack is UpdateInstance(store_1), mutated by ApplyStatefulTick -> Undo blocked
    with pytest.raises(UndoBlockedBySimulationError):
        bus.execute(UndoCommand(world_id=wid))

    db.close()
