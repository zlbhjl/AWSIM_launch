"""Stopping rules with an explicit evaluation schedule and declared guarantee.

The legacy statistical modes re-evaluate whenever the orchestrator asks, with
the same confidence each time; whether their result carries a guarantee
depends on how often that happens. The rules here fix the schedule themselves:

- ``*_fixed_strict``: evaluate exactly once, on the first ``n`` samples. The
  usual fixed-sample guarantee holds.
- ``*_sequential_anytime``: evaluate after every new sample, spending the error
  budget with a summable allocation. For binomial intervals, delta_n is tied
  to the first n issued samples, including any terminally missing outcomes.
- ``dkw_sequential_stagewise``: evaluate once per stage, on the first
  ``base * s^2`` samples at stage s, with budget delta / 2^s. Since
  sum_s delta / 2^s < delta, the result is valid at whatever stage the rule
  stops. This is the schedule of the legacy ``--mode dkw``.
- ``dkw_sequential_stagewise_missing``: use the same schedule on issued
  samples, retaining terminally missing values in the DKW band and stopping rule.
- ``sprt_wald`` and ``ebstop_anytime`` wrap the existing SPRT and EBStop
  services, which are sequential by design.

Rules use observations in sample order. Missing-aware rules also retain the
positions of terminally missing outcomes.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from scipy.stats import beta as beta_distribution

from contracts.experiment import Guarantee, SampleKind, StopDecision, StoppingRuleSpec
from contracts.statistics import StatisticalReport, StatisticalRequest
from evaluation.statistical_sample import ordered_binary_sample

IID_KINDS = frozenset({SampleKind.IID_UNIFORM, SampleKind.FIXED_POINT_IID})
DKW_STAGEWISE_MISSING_RULE = "dkw_sequential_stagewise_missing"


def anytime_delta(delta: float, look: int) -> float:
    """Error budget of the ``look``-th evaluation (1-based); the budgets sum to at most ``delta``."""
    return 6.0 * delta / (math.pi**2 * look**2)


def clopper_pearson(successes: int, trials: int, delta: float) -> tuple[float, float]:
    lower = 0.0 if successes == 0 else float(beta_distribution.ppf(delta / 2, successes, trials - successes + 1))
    upper = 1.0 if successes == trials else float(beta_distribution.ppf(1 - delta / 2, successes + 1, trials - successes))
    return lower, upper


def dkw_quantile_interval(
    values: np.ndarray,
    q: float,
    delta: float,
    *,
    missing: int = 0,
    lower_support: float = -math.inf,
    upper_support: float = math.inf,
) -> tuple[float, float]:
    """Confidence interval for the q-quantile from the DKW band.

    With epsilon = sqrt(ln(2/delta) / (2n)), the band F_n - epsilon <= F <= F_n + epsilon
    holds with probability at least 1 - delta, so the q-quantile lies between the
    order statistics of ranks ceil(n(q - epsilon)) and ceil(n(q + epsilon)).
    For the lower endpoint, each missing value can precede the observed values,
    so subtract the missing count from the lower rank. For the upper endpoint,
    each can follow the observed values, so keep the upper rank. Here n includes
    missing values. Use the support when an endpoint requires an unobserved rank.
    """
    ordered = np.sort(np.asarray(values, dtype=float))
    n = len(ordered) + missing
    epsilon = math.sqrt(math.log(2.0 / delta) / (2.0 * n))
    lower_rank = math.ceil(n * (q - epsilon)) - missing
    upper_rank = math.ceil(n * (q + epsilon))
    lower = float(ordered[lower_rank - 1]) if lower_rank >= 1 else lower_support
    upper = float(ordered[upper_rank - 1]) if upper_rank <= len(ordered) else upper_support
    return lower, upper


def empirical_quantile(values: np.ndarray, q: float) -> float:
    """The q-quantile of the empirical distribution: the order statistic of rank ceil(nq)."""
    ordered = np.sort(np.asarray(values, dtype=float))
    rank = min(max(math.ceil(len(ordered) * q - 1e-12), 1), len(ordered))
    return float(ordered[rank - 1])


@dataclass(frozen=True)
class StagewiseSchedule:
    """Stage s is evaluated once, on the first ``base_samples * s^2`` samples, with budget delta / 2^s.

    Since sum_s delta / 2^s < delta, a result is valid at whatever stage the
    run stops. Shared by ``DKWSequentialStagewise`` and the AWSIM/PRISM
    ``DKWModeRunner``.
    """

    base_samples: int
    max_samples: int
    delta: float

    def size(self, stage: int) -> int:
        return min(self.base_samples * stage**2, self.max_samples)

    def delta_at(self, stage: int) -> float:
        return stage_delta(self.delta, stage)

    def is_last(self, stage: int) -> bool:
        return self.size(stage) >= self.max_samples


def _metric_values(data: pd.DataFrame | None, metric: str, *, keep_missing: bool = False) -> np.ndarray:
    if data is None or data.empty:
        return np.asarray([], dtype=float)
    frame = data
    if "sample_index" in frame.columns:
        frame = frame.sort_values("sample_index", key=lambda column: pd.to_numeric(column, errors="coerce"))
    values = pd.to_numeric(frame[metric], errors="coerce") if metric in frame else pd.Series(np.nan, index=frame.index)
    if "status" in frame.columns:
        values = values.where(frame["status"].fillna("").astype(str).str.lower().eq("success"))
    if not keep_missing:
        values = values.dropna()
    return values.to_numpy(dtype=float, na_value=np.nan)


def _report(
    spec: StoppingRuleSpec,
    metric: str,
    *,
    sample_count: int,
    estimate: float | None,
    interval: tuple[float, float] | None,
    sufficient: bool,
    next_action: str,
    diagnostics: Mapping[str, object],
) -> StatisticalReport:
    return StatisticalReport(
        method=spec.method,
        metric=metric,
        sample_count=sample_count,
        estimate=estimate,
        interval=interval,
        sufficient=sufficient,
        next_action=next_action,
        diagnostics={"status": "success", "stopping_rule": spec.name, "guarantee": spec.guarantee.value, **diagnostics},
    )


@dataclass
class _SequentialLooks:
    """Counts evaluations on new data, so repeated calls without new samples do not spend budget."""

    last_count: int = 0
    looks: int = 0

    def next_look(self, count: int) -> int | None:
        if count <= self.last_count:
            return None
        self.last_count = count
        self.looks += 1
        return self.looks


@dataclass
class BinomialFixedStrict:
    metric: str
    sample_size: int
    confidence: float = 0.95
    spec: StoppingRuleSpec = field(
        default_factory=lambda: StoppingRuleSpec(
            "binomial_ci_fixed_strict", "binomial_ci", Guarantee.FIXED_SAMPLE, IID_KINDS
        )
    )

    def decide(self, data: pd.DataFrame | None, *, issued: int) -> StopDecision:
        values = _metric_values(data, self.metric)
        valid = values[np.isin(values, (0.0, 1.0))]
        if len(valid) < self.sample_size:
            return StopDecision(False)
        sample = valid[: self.sample_size]
        successes = int(sample.sum())
        interval = clopper_pearson(successes, self.sample_size, 1.0 - self.confidence)
        report = _report(
            self.spec, self.metric, sample_count=self.sample_size, estimate=successes / self.sample_size,
            interval=interval, sufficient=True, next_action="stop",
            diagnostics={"confidence": self.confidence, "method": "clopper-pearson", "successes": successes},
        )
        return StopDecision(True, f"{self.spec.name}: evaluated once at n={self.sample_size}", report)


@dataclass
class BinomialSequentialAnytime:
    metric: str
    target_width: float
    max_samples: int
    confidence: float = 0.95
    spec: StoppingRuleSpec = field(
        default_factory=lambda: StoppingRuleSpec(
            "binomial_ci_sequential_anytime", "binomial_ci", Guarantee.ANYTIME, IID_KINDS
        )
    )
    _last: StatisticalReport | None = None

    def decide(self, data: pd.DataFrame | None, *, issued: int) -> StopDecision:
        if self._last is not None and self._last.sufficient:
            return StopDecision(True, f"{self.spec.name}: {self._last.next_action} at n={self._last.sample_count}", self._last)
        if data is None or data.empty:
            return StopDecision(False, report=self._last)
        _, values = ordered_binary_sample(data, self.metric)
        values = values[: self.max_samples]
        event_counts = np.cumsum(values == 1)
        missing_counts = np.cumsum(np.isnan(values))
        previous = 0 if self._last is None else self._last.sample_count
        for n in range(previous + 1, len(values) + 1):
            delta = anytime_delta(1.0 - self.confidence, n)
            successes = int(event_counts[n - 1])
            missing = int(missing_counts[n - 1])
            lower, upper = clopper_pearson(successes, n, delta)
            if missing:
                _, upper = clopper_pearson(successes + missing, n, delta)
            interval = (lower, upper)
            width = interval[1] - interval[0]
            done = width <= self.target_width or n >= self.max_samples
            self._last = _report(
                self.spec, self.metric, sample_count=n, estimate=None if missing else successes / n,
                interval=interval, sufficient=done,
                next_action="stop" if width <= self.target_width else ("stop_max_samples" if done else "collect_more_samples"),
                diagnostics={
                    "confidence": self.confidence, "look": n, "look_delta": delta, "interval_width": width,
                    "missing_samples": missing, "successes": successes,
                },
            )
            if done:
                return StopDecision(True, f"{self.spec.name}: {self._last.next_action} at n={n}", self._last)
        return StopDecision(False, report=self._last)


@dataclass
class DKWFixedStrict:
    metric: str
    sample_size: int
    q: float = 0.05
    confidence: float = 0.95
    lower_support: float = -math.inf
    spec: StoppingRuleSpec = field(
        default_factory=lambda: StoppingRuleSpec("dkw_fixed_strict", "dkw", Guarantee.FIXED_SAMPLE, IID_KINDS)
    )

    def decide(self, data: pd.DataFrame | None, *, issued: int) -> StopDecision:
        values = _metric_values(data, self.metric)
        if len(values) < self.sample_size:
            return StopDecision(False)
        sample = values[: self.sample_size]
        delta = 1.0 - self.confidence
        interval = dkw_quantile_interval(sample, self.q, delta, lower_support=self.lower_support)
        report = _report(
            self.spec, self.metric, sample_count=self.sample_size, estimate=empirical_quantile(sample, self.q),
            interval=interval, sufficient=True, next_action="stop",
            diagnostics={"confidence": self.confidence, "q": self.q, "delta": delta},
        )
        return StopDecision(True, f"{self.spec.name}: evaluated once at n={self.sample_size}", report)


@dataclass
class DKWSequentialAnytime:
    metric: str
    target_width: float
    max_samples: int
    q: float = 0.05
    confidence: float = 0.95
    lower_support: float = -math.inf
    spec: StoppingRuleSpec = field(
        default_factory=lambda: StoppingRuleSpec("dkw_sequential_anytime", "dkw", Guarantee.ANYTIME, IID_KINDS)
    )
    _looks: _SequentialLooks = field(default_factory=_SequentialLooks)
    _last: StatisticalReport | None = None

    def decide(self, data: pd.DataFrame | None, *, issued: int) -> StopDecision:
        values = _metric_values(data, self.metric)
        n = len(values)
        look = self._looks.next_look(n) if n else None
        if look is not None:
            delta = anytime_delta(1.0 - self.confidence, look)
            interval = dkw_quantile_interval(values, self.q, delta, lower_support=self.lower_support)
            width = interval[1] - interval[0]
            done = width <= self.target_width or n >= self.max_samples
            self._last = _report(
                self.spec, self.metric, sample_count=n, estimate=empirical_quantile(values, self.q), interval=interval,
                sufficient=done,
                next_action="stop" if width <= self.target_width else ("stop_max_samples" if done else "collect_more_samples"),
                diagnostics={"confidence": self.confidence, "q": self.q, "look": look, "look_delta": delta,
                             "interval_width": width},
            )
        if self._last is not None and self._last.next_action in {"stop", "stop_max_samples"}:
            return StopDecision(True, f"{self.spec.name}: {self._last.next_action} at n={self._last.sample_count}", self._last)
        return StopDecision(False, report=self._last)


def stage_delta(delta: float, stage: int) -> float:
    """Error budget of stage ``stage`` (1-based) of the stagewise schedule; the budgets sum to less than ``delta``."""
    return delta / 2**stage


@dataclass
class DKWSequentialStagewise:
    metric: str
    target_width: float
    max_samples: int
    base_samples: int = 50
    q: float = 0.05
    confidence: float = 0.95
    lower_support: float = -math.inf
    spec: StoppingRuleSpec = field(
        default_factory=lambda: StoppingRuleSpec("dkw_sequential_stagewise", "dkw", Guarantee.ANYTIME, IID_KINDS)
    )
    keep_missing: bool = False
    _stage: int = 1
    _last: StatisticalReport | None = None

    def __post_init__(self) -> None:
        if self.keep_missing:
            self.spec = StoppingRuleSpec(DKW_STAGEWISE_MISSING_RULE, "dkw", Guarantee.ANYTIME, IID_KINDS)

    @property
    def schedule(self) -> StagewiseSchedule:
        return StagewiseSchedule(self.base_samples, self.max_samples, 1.0 - self.confidence)

    def decide(self, data: pd.DataFrame | None, *, issued: int) -> StopDecision:
        values = _metric_values(data, self.metric, keep_missing=self.keep_missing)
        schedule = self.schedule
        # Several stages can complete between two calls when results arrive in
        # batches; each one is still evaluated exactly once, in order.
        while self._last is None or self._last.next_action == "collect_more_samples":
            n = schedule.size(self._stage)
            if len(values) < n:
                break
            sample = values[:n]
            observed = sample[~np.isnan(sample)]
            missing = n - len(observed)
            delta = schedule.delta_at(self._stage)
            interval = dkw_quantile_interval(observed, self.q, delta, missing=missing, lower_support=self.lower_support)
            lower, upper = interval
            width = upper - lower if math.isfinite(lower) and math.isfinite(upper) else math.inf
            done = width <= self.target_width or n >= self.max_samples
            diagnostics = {
                "confidence": self.confidence, "q": self.q, "stage": self._stage, "stage_delta": delta,
                "interval_width": width,
            }
            if self.keep_missing:
                diagnostics["missing_samples"] = missing
            self._last = _report(
                self.spec, self.metric, sample_count=n,
                estimate=None if missing else empirical_quantile(observed, self.q), interval=interval,
                sufficient=done,
                next_action="stop" if width <= self.target_width else ("stop_max_samples" if done else "collect_more_samples"),
                diagnostics=diagnostics,
            )
            self._stage += 1
        if self._last is not None and self._last.next_action in {"stop", "stop_max_samples"}:
            return StopDecision(True, f"{self.spec.name}: {self._last.next_action} at n={self._last.sample_count}", self._last)
        return StopDecision(False, report=self._last)


@dataclass
class _ServiceRule:
    """Wraps an existing statistical service whose result is valid when checked repeatedly."""

    service: object
    request: StatisticalRequest
    spec: StoppingRuleSpec

    def decide(self, data: pd.DataFrame | None, *, issued: int) -> StopDecision:
        report = self.service.evaluate_request(data, self.request)
        report.diagnostics.update({"stopping_rule": self.spec.name, "guarantee": self.spec.guarantee.value})
        if report.next_action in {"stop", "stop_max_samples", "error"}:
            return StopDecision(True, f"{self.spec.name}: {report.next_action} at n={report.sample_count}", report)
        return StopDecision(False, report=report)


def sprt_wald(service: object, request: StatisticalRequest) -> _ServiceRule:
    return _ServiceRule(service, request, StoppingRuleSpec("sprt_wald", "sprt", Guarantee.ANYTIME, IID_KINDS))


def ebstop_anytime(service: object, request: StatisticalRequest) -> _ServiceRule:
    return _ServiceRule(service, request, StoppingRuleSpec("ebstop_anytime", "ebstop", Guarantee.ANYTIME, IID_KINDS))


STOPPING_RULE_NAMES = (
    "binomial_ci_fixed_strict",
    "binomial_ci_sequential_anytime",
    "dkw_fixed_strict",
    "dkw_sequential_anytime",
    "dkw_sequential_stagewise",
    DKW_STAGEWISE_MISSING_RULE,
    "sprt_wald",
    "ebstop_anytime",
)

__all__ = [
    "BinomialFixedStrict",
    "BinomialSequentialAnytime",
    "DKWFixedStrict",
    "DKWSequentialAnytime",
    "DKWSequentialStagewise",
    "DKW_STAGEWISE_MISSING_RULE",
    "STOPPING_RULE_NAMES",
    "StagewiseSchedule",
    "anytime_delta",
    "clopper_pearson",
    "dkw_quantile_interval",
    "ebstop_anytime",
    "empirical_quantile",
    "sprt_wald",
    "stage_delta",
]
