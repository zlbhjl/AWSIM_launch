"""IS-2-SNIS, IS-4 and IS-4-WIDTH on the finite two-state target (targets/two_state)."""

from __future__ import annotations

import math
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path

import numpy as np
import yaml
from scipy.signal import fftconvolve
from scipy.stats import binom, norm

from contracts.evaluation import EvaluationRecord, ensure_evaluation_meta
from contracts.execution import RunStatus, TestCase
from contracts.statistics import StatisticalRequest
from evaluation.importance_sampling import calculate_importance_sampling_interval
from evaluation.weighted_sequential import evaluate_weighted_sequential_request
from orchestration.importance.executors import LocalExecutor, RecordSink
from orchestration.importance.runner import ImportanceRunConfig, ImportanceSamplingRunner, hooks_for_target
from runtime.repository.importance_sampling_results import ImportanceSamplingResultsRepository
from tools.validation.importance_runs import run_plan_fixed

METRIC = "c_event"
CONFIDENCE = 0.95
Z = float(norm.ppf(0.975))


def write_plan(path: Path, p: float, q: float) -> Path:
    path.write_text(yaml.safe_dump({
        "schema_version": 1, "experiment_id": f"two_state_p{p}_q{q}", "target": "two_state",
        "target_measure": {"id": "two_state_p", "definition": {"p": p}},
        "proposal": {"id": "two_state_q", "mode": "manual_proposal", "definition": {"q": q}},
    }), encoding="utf-8")
    return path


# --- IS-2-SNIS ---------------------------------------------------------------

SNIS = {"p": 0.01, "q": 0.1}


def _snis_reference(k: int, n: int, w1: float, w0: float) -> tuple[float, float | None, float | None]:
    """Self-normalized estimate and its normal interval for k events among n, written independently.

    Normalized weights a1 = w1/S, a0 = w0/S with S = k w1 + (n - k) w0; estimate h = k a1;
    variance k a1^2 (1 - h)^2 + (n - k) a0^2 h^2; interval h +/- z sd clipped to [0, 1];
    no interval when h = 0 or the variance is 0 (k = n), as specified for the shared estimator.
    """
    total = k * w1 + (n - k) * w0
    a1, a0 = w1 / total, w0 / total
    h = k * a1
    if h == 0.0 or n < 2:
        return h, None, None
    if k == n:
        return h, None, None
    sd = math.sqrt(k * a1**2 * (1.0 - h) ** 2 + (n - k) * a0**2 * h**2)
    low, high = max(0.0, h - Z * sd), min(1.0, h + Z * sd)
    return (h, None, None) if low > high else (h, low, high)


def _records(k: int, n: int, log_w1: float, log_w0: float) -> list[EvaluationRecord]:
    meta = lambda log_w: ensure_evaluation_meta(  # noqa: E731
        {"sampling": {"importance_weight_status": "available", "log_importance_weight": log_w}},
        source_module="tools.validation.ch6_pending")
    one, zero = meta(log_w1), meta(log_w0)
    return ([EvaluationRecord(f"s{i}", "two_state", "two_state", RunStatus.SUCCESS, output={METRIC: 1}, meta=one)
             for i in range(k)]
            + [EvaluationRecord(f"s{k + i}", "two_state", "two_state", RunStatus.SUCCESS, output={METRIC: 0}, meta=zero)
               for i in range(n - k)])


def snis_reference() -> dict[str, object]:
    """Every k for N = 100 and 1000: shared SNIS output vs the independent formula, and exact finite-N sums."""
    p, q = SNIS["p"], SNIS["q"]
    w1, w0 = p / q, (1.0 - p) / (1.0 - q)
    out: dict[str, object] = {"p": p, "q": q, "w1": w1, "w0": w0, "by_n": {}}
    all_match = True
    for n in (100, 1000):
        max_diff, mismatches, mismatch_probability = 0.0, [], 0.0
        mean = mse = covered = has_interval = 0.0
        for k in range(n + 1):
            h, low, high = _snis_reference(k, n, w1, w0)
            got = calculate_importance_sampling_interval(_records(k, n, math.log(w1), math.log(w0)), metric=METRIC,
                                                         confidence=CONFIDENCE)
            same_presence = (got["lower_bound"] is None) == (low is None)
            diffs = [abs(got["estimate"] - h)] + ([abs(got["lower_bound"] - low), abs(got["upper_bound"] - high)]
                                                  if same_presence and low is not None else [])
            max_diff = max(max_diff, *diffs)
            weight = float(binom.pmf(k, n, q))
            if not same_presence or max(diffs) > 1e-12:
                mismatches.append({"k": k, "probability": weight, "shared_estimate": got["estimate"],
                                   "shared_information": got.get("information"), "reference_estimate": h,
                                   "reference_interval": None if low is None else [low, high]})
                mismatch_probability += weight
            mean += weight * h
            mse += weight * (h - p) ** 2
            if low is not None:
                has_interval += weight
                covered += weight * float(low <= p <= high)
        all_match &= not mismatches
        out["by_n"][str(n)] = {
            "max_abs_difference": max_diff, "mismatches": mismatches, "mismatch_probability": mismatch_probability,
            "exact_bias": mean - p, "exact_rmse": math.sqrt(mse), "exact_coverage_all": covered,
            "exact_no_interval_rate": 1.0 - has_interval,
            "exact_coverage_given_interval": covered / has_interval if has_interval else None,
        }
    # Q = P: weights 1, the estimate is k / n.
    q_equals_p = calculate_importance_sampling_interval(_records(3, 100, 0.0, 0.0), metric=METRIC)
    # Scale invariance: multiplying every weight by c = 10 changes nothing.
    base = calculate_importance_sampling_interval(_records(7, 100, math.log(w1), math.log(w0)), metric=METRIC)
    scaled = calculate_importance_sampling_interval(
        _records(7, 100, math.log(w1) + math.log(10.0), math.log(w0) + math.log(10.0)), metric=METRIC)
    out["q_equals_p_estimate"] = q_equals_p["estimate"]
    out["q_equals_p_match"] = math.isclose(q_equals_p["estimate"], 0.03, abs_tol=1e-12)
    out["scale_invariant"] = all(math.isclose(base[key], scaled[key], abs_tol=1e-12)
                                 for key in ("estimate", "lower_bound", "upper_bound"))
    out["all_match"] = all_match and out["q_equals_p_match"] and out["scale_invariant"]
    return out


def run_snis_once(condition: str, seed: int) -> dict[str, object]:
    """Generate N = 1000 importance samples from Q with the shared runner, then evaluate with the shared SNIS."""
    p, q, n = SNIS["p"], SNIS["q"], int(condition.rsplit("n", 1)[1])
    with tempfile.TemporaryDirectory(prefix="ch6-snis-") as tmp:
        plan = write_plan(Path(tmp) / "plan.yaml", p, q)
        run_plan_fixed(plan, workdir=Path(tmp) / "w", max_samples=n, root_entropy=seed)
        records = ImportanceSamplingResultsRepository(Path(tmp) / "w" / "run").load_records("importance")
    result = calculate_importance_sampling_interval(records, metric=METRIC, confidence=CONFIDENCE)
    k = sum(int(record.output[METRIC]) for record in records)
    low, high = result["lower_bound"], result["upper_bound"]
    return {"condition": condition, "seed": seed, "n": len(records), "k": k, "estimate": result["estimate"],
            "lower": low, "upper": high, "has_interval": low is not None,
            "covered": low is not None and low <= p <= high, "ess": result.get("effective_sample_size")}


# --- IS-4: weighted sequential decision at pre-fixed looks --------------------

IS4 = {"q": 0.5, "W": 2.0, "null_upper": 0.1, "alternative_lower": 0.3, "delta": 0.05, "n_max": 20000}
IS4_P = (0.05, 0.1, 0.2, 0.3, 0.5)


def look_schedule(n_max: int) -> list[int]:
    """Every n up to 100, then about 1% steps (fixed before the run; thesis decision of 2026-11-17)."""
    looks = list(range(1, min(100, n_max) + 1))
    while looks[-1] < n_max:
        looks.append(min(n_max, max(looks[-1] + 1, math.ceil(looks[-1] * 1.01))))
    return looks


class LookExecutor(LocalExecutor):
    """The local executor, but the stop rule is consulted only at the given looks.

    It also evaluates the shared weighted-sequential function on the records at
    every look, to record whether that look's interval contained the truth.
    """

    def __init__(self, *, looks: Sequence[int], on_look: Callable[[list[EvaluationRecord]], None] | None = None,
                 **kwargs):
        super().__init__(**kwargs)
        self.looks = set(int(n) for n in looks)
        self.on_look = on_look

    def run_sequential(self, *, build_case: Callable[[int], TestCase], sink: RecordSink, first_index: int,
                       max_index: int, should_stop: Callable[[], bool]) -> None:
        records: list[EvaluationRecord] = []

        def keep(record: EvaluationRecord) -> object:
            records.append(record)
            return sink(record)

        loop = self._loop(keep)
        for index in range(first_index, max_index + 1):
            loop.run_once(build_case(index))
            if index in self.looks:
                if self.on_look is not None:
                    self.on_look(records)
                if should_stop():
                    return


def _is4_options() -> dict[str, float]:
    return {"null_upper": IS4["null_upper"], "alternative_lower": IS4["alternative_lower"],
            "max_importance_weight": IS4["W"]}


def run_is4_once(condition: str, seed: int, n_max: int | None = None) -> dict[str, object]:
    p = float(condition.split("_p", 1)[1])
    n_max = int(n_max or IS4["n_max"])
    looks = look_schedule(n_max)
    noncovered = {"any": False, "looks": 0}
    request = StatisticalRequest(method="weighted_sequential", metric=METRIC, confidence=1.0 - IS4["delta"],
                                 options=_is4_options())

    def on_look(records: list[EvaluationRecord]) -> None:
        report = evaluate_weighted_sequential_request(records, request)
        noncovered["looks"] += 1
        if report.interval is not None and not report.interval[0] <= p <= report.interval[1]:
            noncovered["any"] = True

    with tempfile.TemporaryDirectory(prefix="ch6-is4-") as tmp:
        plan = write_plan(Path(tmp) / "plan.yaml", p, IS4["q"])
        hooks = hooks_for_target("two_state")
        components = hooks.build_components(None)
        executor = LookExecutor(looks=looks, on_look=on_look, backend=components.backend,
                                result_interpreter=components.result_interpreter)
        runner = ImportanceSamplingRunner(backend=components.backend, result_interpreter=components.result_interpreter,
                                          hooks=hooks, executor=executor)
        result = runner.run_until_stop(ImportanceRunConfig(
            sampling_plan_path=plan, output_root=Path(tmp) / "run", max_samples=n_max, confidence=1.0 - IS4["delta"],
            root_entropy=seed, stop_mode="weighted_sequential", sequential_options=_is4_options()))
    report = result["statistical_report"]
    decision = (report.get("diagnostics") or {}).get("decision") or report.get("decision")
    interval = report.get("interval")
    expected = "accept_null" if p <= IS4["null_upper"] else "accept_alternative" if p >= IS4["alternative_lower"] else None
    decided = bool(result["stopped_by_rule"])
    # Outcome: correct / wrong / undecided; with p strictly between the hypotheses there is no correct one.
    outcome = "undecided" if not decided else ("no_correct_hypothesis" if expected is None
                                               else "correct" if decision == expected else "wrong")
    return {
        "condition": condition, "seed": seed, "true_p": p, "sample_count": result["sample_count"],
        "stopped_by_rule": decided, "decision": decision, "outcome": outcome, "estimate": report.get("estimate"),
        "lower": None if interval is None else interval[0], "upper": None if interval is None else interval[1],
        "covered_at_stop": interval is not None and interval[0] <= p <= interval[1],
        "any_look_noncovered": noncovered["any"], "looks_evaluated": noncovered["looks"],
    }


def is4_reference(p: float, n_max: int | None = None) -> dict[str, object]:
    """Exact stopping probabilities at the same looks, by propagating the law of K_n (independent of the code).

    With q = 0.5 and W = 2 the normalized contribution of an event is p, so the
    interval at look n depends only on K_n: mean m = p K / n, radius
    sqrt(ln(2/alpha_n)/(2n)) with alpha_n = delta/(n(n+1)); interval W(m -/+ r) clipped to [0, 1].
    """
    n_max = int(n_max or IS4["n_max"])
    looks = look_schedule(n_max)
    q, w, delta = IS4["q"], IS4["W"], IS4["delta"]
    alive_clean = np.array([1.0])   # P(not stopped, every look so far covered, K = k)
    alive_dirty = np.array([0.0])   # P(not stopped, some look did not cover, K = k)
    previous = 0
    stop_null = stop_alt = 0.0
    any_noncovered_stopped = 0.0
    expected_n = 0.0
    stop_by_look: list[tuple[int, float]] = []
    for n in looks:
        step = binom.pmf(np.arange(n - previous + 1), n - previous, q)
        alive_clean = np.clip(fftconvolve(alive_clean, step), 0.0, None)
        alive_dirty = np.clip(fftconvolve(alive_dirty, step), 0.0, None)
        previous = n
        k = np.arange(n + 1)
        mean = p * k / n
        radius = math.sqrt(math.log(2.0 / (delta / (n * (n + 1)))) / (2.0 * n))
        lower = np.maximum(0.0, w * (mean - radius))
        upper = np.minimum(1.0, w * (mean + radius))
        covered = (lower <= p) & (p <= upper)
        newly_dirty = alive_clean * ~covered
        alive_dirty = alive_dirty + newly_dirty
        alive_clean = alive_clean * covered
        null = upper <= IS4["null_upper"]
        alt = (lower >= IS4["alternative_lower"]) & ~null
        stopping = null | alt
        mass_null = float((alive_clean * null).sum() + (alive_dirty * null).sum())
        mass_alt = float((alive_clean * alt).sum() + (alive_dirty * alt).sum())
        any_noncovered_stopped += float((alive_dirty * stopping).sum())
        stop_null += mass_null
        stop_alt += mass_alt
        expected_n += n * (mass_null + mass_alt)
        stop_by_look.append((n, mass_null + mass_alt))
        alive_clean = alive_clean * ~stopping
        alive_dirty = alive_dirty * ~stopping
    undecided = float(alive_clean.sum() + alive_dirty.sum())
    expected_n += n_max * undecided
    cumulative, median_n = 0.0, n_max
    for n, mass in stop_by_look:
        cumulative += mass
        if cumulative >= 0.5:
            median_n = n
            break
    return {"p": p, "looks": len(looks), "accept_null": stop_null, "accept_alternative": stop_alt,
            "undecided_at_n_max": undecided, "expected_sample_count": expected_n, "median_sample_count": median_n,
            "any_look_noncovered": any_noncovered_stopped + float(alive_dirty.sum())}


# --- IS-4-WIDTH: stop when the normal-approximation width reaches the target --

IS4W = {"p": 0.01, "q": 0.1, "target_width": 0.01, "n_max": 20000}


def run_is4w_once(condition: str, seed: int) -> dict[str, object]:
    p, q = IS4W["p"], IS4W["q"]
    with tempfile.TemporaryDirectory(prefix="ch6-is4w-") as tmp:
        plan = write_plan(Path(tmp) / "plan.yaml", p, q)
        hooks = hooks_for_target("two_state")
        components = hooks.build_components(None)
        runner = ImportanceSamplingRunner(backend=components.backend, result_interpreter=components.result_interpreter,
                                          hooks=hooks)
        result = runner.run_until_stop(ImportanceRunConfig(
            sampling_plan_path=plan, output_root=Path(tmp) / "run", max_samples=IS4W["n_max"], confidence=CONFIDENCE,
            root_entropy=seed, stop_mode="importance_width", target_width=IS4W["target_width"]))
        records = ImportanceSamplingResultsRepository(Path(tmp) / "run").load_records("importance")
    report = result["statistical_report"]
    interval = report.get("interval")
    n = len(records)
    k = sum(int(record.output[METRIC]) for record in records)
    # Independent recomputation of the ordinary-IS normal interval from (n, k).
    w1 = p / q
    m = w1 * k / n
    var = (k * (w1 - m) ** 2 + (n - k) * m**2) / (n - 1) if n > 1 else float("nan")
    se = math.sqrt(var / n) if n > 1 else float("nan")
    # No interval without an event or with zero sample variance (every sample an event).
    ref = (max(0.0, m - Z * se), min(1.0, m + Z * se)) if 0 < k < n else None
    match = (interval is None and ref is None) or (
        interval is not None and ref is not None and all(math.isclose(a, b, abs_tol=1e-12) for a, b in zip(interval, ref)))
    return {"condition": condition, "seed": seed, "sample_count": n, "k": k,
            "stopped_by_rule": result["stopped_by_rule"], "estimate": report.get("estimate"),
            "lower": None if interval is None else interval[0], "upper": None if interval is None else interval[1],
            "width": None if interval is None else interval[1] - interval[0],
            "covered": interval is not None and interval[0] <= p <= interval[1], "computation_match": match}
