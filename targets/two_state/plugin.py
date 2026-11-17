"""Finite two-state target: Y ~ Bernoulli(p) under P, drawn from Bernoulli(q) under the proposal Q.

The probability p of the event Y = 1 is known exactly, so the shared importance
sampling (ordinary and self-normalized estimators, weighted sequential decisions,
width stopping) can be compared with the truth. The target reports only the
densities of its internal draw (capability ``internal_density``); the shared
runner chooses the component, composes the weight and evaluates.

Plan (``target: two_state``)::

    target_measure: {id: two_state_p, definition: {p: 0.01}}
    proposal: {id: two_state_q, mode: manual_proposal, definition: {q: 0.1}}

The a priori weight bound max(p/q, (1-p)/(1-q)) is declared as the component
bound, so fixed-Q guarantee intervals can be formed.
"""

from __future__ import annotations

import random
from math import log

from contracts.capabilities import INTERNAL_DENSITY
from contracts.evaluation import EvaluationRecord, ensure_evaluation_meta
from contracts.execution import RawRunResult, RunStatus, TestCase
from contracts.importance_sampling_plugin import InternalProposal, PreparedTarget
from contracts.sampling import TARGET_COMPONENT
from contracts.target_plugin import TargetComponents

METRIC = "c_event"


def _probability(definition: object, key: str) -> float:
    if not isinstance(definition, dict) or key not in definition:
        raise ValueError(f"two_state plan needs definition.{key}")
    value = float(definition[key])
    if not 0.0 < value < 1.0:
        raise ValueError(f"two_state {key} must be in (0, 1), got {value}")
    return value


def _log_bernoulli(y: int, probability: float) -> float:
    return log(probability) if y else log(1.0 - probability)


class TwoStateBackend:
    """Draw Y with one uniform number of the case's own seed."""

    def run(self, case: TestCase) -> RawRunResult:
        p = float(case.input["p"])
        q = case.input.get("q")
        component = case.input.get("component")
        draw_probability = p if q is None or component in (None, TARGET_COMPONENT) else float(q)
        y = int(random.Random(case.input["seed"]).random() < draw_probability)
        sampling = dict(case.meta.get("sampling") or {})
        if q is not None:
            sampling["internal"] = {"log_p": _log_bernoulli(y, p), "log_q": [_log_bernoulli(y, float(q))],
                                    "sampled_component": component, "support": "positive"}
        return RawRunResult(case.case_id, "two_state", "two_state", RunStatus.SUCCESS,
                            meta={"y": y, "sampling": sampling})


class TwoStateInterpreter:
    def interpret_raw_run_result(self, raw: RawRunResult) -> EvaluationRecord:
        meta = ensure_evaluation_meta({"sampling": raw.meta["sampling"]}, source_module="targets.two_state.plugin")
        return EvaluationRecord(raw.case_id, "two_state", "two_state", raw.status,
                                output={METRIC: int(raw.meta["y"])}, meta=meta)


class TwoStateImportanceSampling:
    random_streams = ("draw",)

    def build_components(self, args: object) -> TargetComponents:
        del args
        return TargetComponents(backend=TwoStateBackend(), result_interpreter=TwoStateInterpreter())

    def prepare(self, plan: object, config: object) -> PreparedTarget:
        del config
        p = _probability(plan.target_measure_definition, "p")
        q = _probability(plan.proposal_definition, "q")
        internal = InternalProposal(
            components=(f"bernoulli_{q}",), weights=(1.0,), definition={"q": q},
            fingerprint_source={"q": q}, defensive_weight=plan.proposal_definition.get("defensive_weight"),
            component_bound=max(p / q, (1.0 - p) / (1.0 - q)),
        )
        return PreparedTarget(default_metric=METRIC, internal_proposal=internal, random_streams=self.random_streams,
                              target_definition={"p": p}, proposal_definition={"q": q}, state={"p": p})

    def build_case(self, request) -> TestCase:
        importance = request.run_kind == "importance"
        return TestCase(
            case_id=f"two_state-{request.run_kind}-{request.sample_index}", target="two_state",
            case_kind="two_state",
            input={"seed": request.seeds["draw"], "p": request.prepared.state["p"],
                   "q": request.prepared.internal_proposal.definition["q"] if importance else None,
                   "component": request.component},
            meta={"sampling": dict(request.sampling or {})},
        )

    def exact_probability(self, plan: object) -> float:
        return _probability(plan.target_measure_definition, "p")


class TwoStatePlugin:
    name = "two_state"
    default_case_kind = "two_state"
    capabilities = frozenset({INTERNAL_DENSITY})

    def build_components(self, args: object) -> TargetComponents:
        del args
        return TargetComponents(backend=TwoStateBackend(), result_interpreter=TwoStateInterpreter())

    @property
    def importance_sampling(self) -> TwoStateImportanceSampling:
        return TwoStateImportanceSampling()


PLUGIN = TwoStatePlugin()
