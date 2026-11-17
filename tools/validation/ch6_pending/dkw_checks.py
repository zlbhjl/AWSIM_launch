"""DKW quantile intervals at u = 0.5 and 0.95 (MC-2 / SEQ-1-DKW), with the production stopping-rule classes.

Only the quantile level q of the classes in evaluation/stopping_rules.py is
changed; samples are time_to_failure ~ Exponential(1) of the bernoulli target.
"""

from __future__ import annotations

import math
import random

import pandas as pd

from evaluation.stopping_rules import DKWFixedStrict, DKWSequentialAnytime, DKWSequentialStagewise
from orchestration.seeding import INPUT_STREAM, derive_seed
from targets.bernoulli.model import INPUT_NAMES
from tools.validation.coverage_experiment import _evaluate_case

METRIC = "time_to_failure"
CONDITIONS = {
    "dkw_fixed_n1000_u0.5": ("fixed", 0.5, {"sample_size": 1000}),
    "dkw_fixed_n1000_u0.95": ("fixed", 0.95, {"sample_size": 1000}),
    "dkw_fixed_n500_u0.95": ("fixed", 0.95, {"sample_size": 500}),
    "dkw_seq_anytime_u0.5_w0.3": ("anytime", 0.5, {"target_width": 0.3, "max_samples": 20000}),
    "dkw_seq_stagewise_u0.5_w0.3": ("stagewise", 0.5, {"target_width": 0.3, "max_samples": 20000}),
}


def _rule(kind: str, q: float, options: dict):
    if kind == "fixed":
        return DKWFixedStrict(METRIC, q=q, lower_support=0.0, **options)
    if kind == "anytime":
        return DKWSequentialAnytime(METRIC, q=q, lower_support=0.0, **options)
    return DKWSequentialStagewise(METRIC, q=q, lower_support=0.0, **options)


def run_dkw_quantile_once(condition: str, seed: int) -> dict[str, object]:
    kind, q, options = CONDITIONS[condition]
    rule = _rule(kind, q, dict(options))
    cap = int(options.get("max_samples", options.get("sample_size")))
    values: list[float] = []
    decision = None
    for index in range(cap):
        rng = random.Random(derive_seed(int(seed), index, INPUT_STREAM))
        inputs = {name: rng.random() for name in INPUT_NAMES}
        values.append(float(_evaluate_case(inputs, {"rate": 1.0})[METRIC]))
        if kind == "fixed" and len(values) < cap:
            continue
        decision = rule.decide(pd.DataFrame({METRIC: values, "status": "success"}), issued=len(values))
        if decision.stop:
            break
    truth = -math.log1p(-q)
    report = decision.report if decision is not None else None
    interval = None if report is None or report.interval is None else list(report.interval)
    finite = interval is not None and all(math.isfinite(v) for v in interval)
    return {
        "condition": condition, "seed": seed, "q": q, "truth": truth, "sample_count": len(values),
        "stopped": bool(decision and decision.stop), "reached_cap": len(values) >= cap and not (decision and decision.stop),
        "estimate": None if report is None else report.estimate,
        "lower": None if interval is None else interval[0], "upper": None if interval is None else interval[1],
        "finite_interval": finite, "width": (interval[1] - interval[0]) if finite else None,
        "covered": interval is not None and interval[0] <= truth <= interval[1],
    }
