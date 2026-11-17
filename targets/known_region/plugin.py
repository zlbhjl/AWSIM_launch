"""known_region target: returns only whether the input point lies in a known danger region.

Used with the shared GP exploration (``--mode explore``) and the statistical modes;
the regions are in ``targets/known_region/regions.py``.
"""

from __future__ import annotations

import argparse

from contracts.evaluation import EvaluationRecord, ensure_evaluation_meta
from contracts.execution import RawRunResult, RunStatus, TestCase
from contracts.target_plugin import TargetComponents
from targets.known_region.regions import CASE_KINDS, inside

METRIC = "c_event"


class KnownRegionBackend:
    def run(self, case: TestCase) -> RawRunResult:
        x1, x2 = float(case.input["x1"]), float(case.input["x2"])
        return RawRunResult(case.case_id, "known_region", case.case_kind, RunStatus.SUCCESS,
                            meta={"event": int(bool(inside(case.case_kind, x1, x2)))})


class KnownRegionInterpreter:
    def interpret_raw_run_result(self, raw: RawRunResult) -> EvaluationRecord:
        return EvaluationRecord(raw.case_id, "known_region", raw.case_kind, raw.status,
                                output={METRIC: int(raw.meta["event"])},
                                meta=ensure_evaluation_meta({}, source_module="targets.known_region.plugin"))


class KnownRegionPlugin:
    name = "known_region"
    default_case_kind = "halfplane"

    def default_config_module(self, case_kind: str) -> str:
        if case_kind not in CASE_KINDS:
            raise ValueError(f"known_region case kind must be one of {CASE_KINDS}, got {case_kind!r}")
        return "targets.known_region.settings"

    def build_components(self, args: argparse.Namespace) -> TargetComponents:
        del args
        return TargetComponents(backend=KnownRegionBackend(), result_interpreter=KnownRegionInterpreter())

    def select_strategy(self, config):
        return None if config.params else "gp_exploration"

    @property
    def strategies(self):
        from orchestration.exploration.builder import build_gp_exploration_strategy, gp_exploration_target_total
        from orchestration.exploration.spec import ExplorationSpec
        from orchestration.strategy_registry import StrategySpec

        return {"gp_exploration": StrategySpec(
            lambda orchestrator, config: build_gp_exploration_strategy(orchestrator, config, spec=ExplorationSpec()),
            target_total=gp_exploration_target_total,
        )}


PLUGIN = KnownRegionPlugin()
