from __future__ import annotations

import math
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable

from contracts.execution import TestCase
from contracts.experiment import SampleKind
from contracts.statistics import StatisticalRequest
from evaluation.binomial_ci import BinomialCIService
from evaluation.sprt import SPRTService
from evaluation.ebstop import EBStopService
from evaluation.dkw import DKWService
from evaluation.stopping_rules import DKWFixedStrict, DKWSequentialStagewise
from orchestration.dkw_mode import DKWModeRunner
from orchestration.fixed_parameter_dkw import (
    FixedParameterDkwStrategy,
    _RecordingDKWService,
)
from runtime.cluster.host_worker import HostWorkerConfig, HostWorkerManager
from runtime.cluster.ray_queue import TaskQueue
from runtime.cluster.task_queue_gateway import CASE_META_KEY, TaskQueueGateway
from runtime.repository.strategy_dataset import StrategyDatasetRepository
from targets.registry import get_target_plugin
from targets.statistical import (
    check_metric_method,
    target_metric_spec,
    load_statistical_target_profile,
    supports_iid_sampling,
)
from orchestration.strategy_registry import (
    is_self_terminating,
    plugin_strategy_spec,
    check_strategy,
    select_strategy_name,
    strategy_builder,
)
from .resume import ResumeConfig, ResumeService
from .strategy import (
    FixedCaseStrategy,
    FixedCaseStrategyConfig,
    ParameterCaseStrategy,
    ParameterCaseStrategyConfig,
)
from .fixed_parameter_sampling import (
    FixedParameterSamplingStrategy,
    FixedParameterSamplingStrategyConfig,
)
from .random_parameter_sampling import (
    RandomParameterSamplingConfig,
    RandomParameterSamplingStrategy,
)


def _target_plugin(target: str) -> object | None:
    try:
        return get_target_plugin(target)
    except ValueError:
        return None


def _fixed_parameter_reason_prefix(target: str) -> str:
    return str(getattr(_target_plugin(target), "fixed_parameter_reason_prefix", f"{target.upper()}_FIXED_SAMPLING"))


def _runs_model_check_once(target: str) -> bool:
    return bool(getattr(_target_plugin(target), "run_model_check_once", False))


def _exact_model_check_settings(target: str) -> dict[str, object]:
    """The target's exact model check (plugin attributes), for fixed-parameter strategies."""
    plugin = _target_plugin(target)
    settings: dict[str, object] = {}
    for name in ("exact_probability_columns", "exact_probability_metric", "exact_model_check_failure_reason"):
        value = getattr(plugin, name, None)
        if value is not None:
            settings[name] = value
    return settings


def _fixed_parameter_minimum_dkw_value(target: str) -> float | None:
    """Lower support of the DKW metric from the target's profile, if it has one."""
    try:
        return load_statistical_target_profile(target).minimum_dkw_value
    except (ImportError, TypeError):
        return None


def _iid_statistical_metrics(config: "OrchestratorConfig") -> dict[str, object]:
    """Metrics for the IID statistical modes: the target's own hook, else its profile."""
    hook = getattr(_target_plugin(config.target), "iid_statistical_metrics", None)
    if callable(hook):
        return dict(hook(config))
    # Global CLI defaults (c_collision / min_ttc) fall back to the target's own metrics.
    profile = load_statistical_target_profile(config.target)
    return {
        "binary": profile.binary_metric if config.binomial_target == "c_collision" else config.binomial_target,
        "sprt": profile.binary_metric if config.sprt_target == "c_collision" else config.sprt_target,
        "dkw": profile.dkw_metric,
        "ebstop": profile.resolved_ebstop_metric if config.ebstop_target == "min_ttc" else config.ebstop_target,
        "minimum_dkw_value": profile.minimum_dkw_value,
    }


_MODE_METHODS = {"binomial_ci": "binomial_ci", "sprt": "sprt", "ebstop": "ebstop", "dkw": "dkw", "dkw_fixed": "dkw"}
_DEFAULT_EBSTOP_RANGE = (0.0, 10.0)


def _statistical_method_and_metric(config: "OrchestratorConfig") -> tuple[str, str] | None:
    rule = getattr(config, "stopping_rule", "legacy")
    if rule and rule != "legacy":
        method = next((name for name in ("binomial_ci", "sprt", "ebstop", "dkw") if rule.startswith(name)), None)
    else:
        method = _MODE_METHODS.get(config.run_mode)
    if method is None:
        return None
    if supports_iid_sampling(config.target):
        metrics = _iid_statistical_metrics(config)
        metric = metrics[{"binomial_ci": "binary"}.get(method, method)]
    else:
        try:
            profile = load_statistical_target_profile(config.target)
        except (ImportError, TypeError, ValueError):
            return None  # the target declares no statistics profile, so nothing to check
        metric = {
            "binomial_ci": config.binomial_target,
            "sprt": config.sprt_target,
            "ebstop": profile.resolved_ebstop_metric if config.ebstop_target == "min_ttc" else config.ebstop_target,
            "dkw": getattr(config, "dkw_target_metric", None) or profile.dkw_metric,
        }[method]
    return method, str(metric)


def _apply_metric_specs(config: "OrchestratorConfig") -> "OrchestratorConfig":
    """Refuse a method that does not fit the declared metric; take EBStop's range from the declaration.

    The command-line range may only narrow the declared one (widening it would
    break EBStop's guarantee); the default range counts as not given.
    """
    resolved = _statistical_method_and_metric(config)
    if resolved is None:
        return config
    method, metric = resolved
    check_metric_method(config.target, metric, method, config.params)
    spec = target_metric_spec(config.target, metric, config.params)
    if method != "ebstop" or spec is None or spec.value_range is None:
        return config
    lower, upper = spec.value_range
    given = tuple(float(value) for value in config.ebstop_value_range)
    if given == _DEFAULT_EBSTOP_RANGE:
        return replace(config, ebstop_value_range=(lower, upper))
    if given[0] < lower or given[1] > upper:
        raise ValueError(
            f"--ebstop-value-range {list(given)} is wider than {metric}'s declared range [{lower}, {upper}]; "
            "it may only narrow it"
        )
    return config


@dataclass(frozen=True)
class OrchestratorConfig:
    output: str
    fixture: str | None = None
    params: dict[str, object] = field(default_factory=dict)
    case_id: str | None = None
    case_kind: str = "uturn"
    run_mode: str = "explore"
    target: str = "awsim"
    dynamics_output_root: str | None = None
    dynamics_input_distribution: dict[str, dict[str, float | str]] | None = None
    dynamics_decision_mode: str = "judgment"
    sampling_seed: int = 42
    experiment_id: str | None = None
    worker_id: str = "worker_v2_local"
    reason: str = "manual_orchestrator_run"
    tags: list[str] = field(default_factory=list)
    config_module: str = "targets.awsim.case_kinds.uturn"
    container_profile: str | None = None
    scenario_profile: str | None = None
    focus_points: list[dict[str, object]] | None = None
    path_root: str | None = None
    dataset_csv: str | None = None
    replay_csv: str | None = None
    replay_reason_pattern: str = "BINOMIAL_CI:"
    replay_expected_count: int | None = None
    replay_repeats: int = 1
    history_path: str | None = None
    dkw_bounds: dict[str, object] | None = None
    dkw_region: str = "custom"
    dkw_pure_smc: bool = False
    dkw_simultaneous: bool = False
    resume_from: str | None = None
    resume_current_only: bool = False
    max_samples: int | None = None
    # DKW --stopping-rule on region sampling: issue cap when unresolved samples are replaced.
    max_issued_samples: int | None = None
    scenario_type: str | None = None
    simulation_output_dir: str | None = None
    expected_trace_path: str | None = None
    local_loop_num: int | None = None
    headless: bool = False
    ext_mode: str = "cvm"
    refresh_interval: int | None = 10
    max_strategy_cases: int | None = None
    binomial_target: str = "c_collision"
    binomial_method: str = "wilson"
    binomial_confidence: float = 0.95
    binomial_target_width: float = 0.02
    binomial_min_samples: int | None = None
    binomial_anytime_valid: bool = False
    # Stopping rule from evaluation.stopping_rules; "legacy" keeps the mode's own stopping logic.
    stopping_rule: str = "legacy"
    sprt_target: str = "c_collision"
    sprt_p0: float = 0.1
    sprt_p1: float = 0.01
    sprt_beta: float = 0.05
    sprt_confidence: float = 0.95
    sprt_min_samples: int | None = None
    ebstop_target: str = "min_ttc"
    ebstop_epsilon: float = 0.1
    ebstop_value_range: tuple[float, float] = (0.0, 10.0)
    ebstop_confidence: float = 0.95
    ebstop_max_samples: int = 2000
    # Region sampling (AWSIM): overrides the case kind's dkw_target_metric when given.
    dkw_target_metric: str | None = None
    prism_dkw_target_metric: str = "steps_to_failure_capped"
    prism_dkw_confidence: float = 0.95
    prism_dkw_target_epsilon: float = 0.15
    prism_dkw_base_samples: int = 20
    queue_actor_name: str = "local_task_queue"
    queue_namespace: str | None = None
    queue_address: str | None = None
    shared_store_actor_name: str | None = None
    shared_store_namespace: str | None = None
    shared_store_address: str | None = None
    worker_count: int | None = None
    # A case whose status is not success is queued again, up to this many
    # attempts in total (docs/statistical_modes_hardening_plan.md §3.3).
    max_attempts: int = 3
    # External workers: a case not back this many seconds after a worker took
    # it is treated as lost and queued again (None: the target's default).
    case_timeout_sec: float | None = None
    queue_high_water: int | None = None
    queue_low_water: int | None = None
    run_inline_worker: bool = True
    with_host_worker: bool = False
    headless_host: bool = False
    # Passed to the host-side worker, so a host run matches the container workers (target=awsim).
    fresh_infra_per_sample: bool = False
    record_gpu: bool = False
    record_system: bool = False
    # Trace directory of the host-side worker (AW_OUTPUT_DIR); None keeps ~/simulation_traces_host.
    host_output_dir: str | None = None
    poll_interval_sec: float = 2.0
    cache_size: int | None = None
    gp_batch_update: bool = False


def build_task_payload(test_case: TestCase) -> dict[str, object]:
    payload = {
        "case_id": test_case.case_id,
        "target": test_case.target,
        "case_kind": test_case.case_kind,
        **dict(test_case.input),
        "reason": test_case.reason,
        "tags": list(test_case.tags),
    }
    config_module = test_case.meta.get("config_module")
    if isinstance(config_module, str) and config_module:
        payload["config_module"] = config_module
    scenario_profile = test_case.meta.get("scenario_profile")
    if isinstance(scenario_profile, str) and scenario_profile:
        payload["scenario_profile"] = scenario_profile
    container_profile = test_case.meta.get("container_profile")
    if isinstance(container_profile, str) and container_profile:
        payload["container_profile"] = container_profile
    # Meta keys a target carries from its cases into the queue payload (plugin
    # task_payload_meta_keys, e.g. the AWSIM replay source of a case).
    try:
        carried = getattr(get_target_plugin(test_case.target), "task_payload_meta_keys", ())
    except ValueError:
        carried = ()
    for key in carried:
        if key in test_case.meta:
            payload[key] = test_case.meta[key]
    if "gp_batch" in test_case.meta:
        payload[CASE_META_KEY] = dict(test_case.meta)
    return payload


def build_worker_argv(config: OrchestratorConfig) -> list[str]:
    return [
        "--queue-actor-name",
        config.queue_actor_name,
        *(["--queue-namespace", config.queue_namespace] if config.queue_namespace else []),
        *(["--queue-address", config.queue_address] if config.queue_address else []),
        "--output",
        config.output,
        "--worker-id",
        config.worker_id,
        "--case-kind",
        config.case_kind,
        "--mode",
        config.run_mode,
        "--ext_mode",
        config.ext_mode,
        "--target",
        config.target,
        "--config-module",
        config.config_module,
        *(
            ["--dynamics-output-root", config.dynamics_output_root]
            if config.dynamics_output_root
            else []
        ),
        *sum([["--tag", tag] for tag in config.tags], []),
        *(["--path-root", config.path_root] if config.path_root else []),
        *(
            ["--dataset-csv", config.dataset_csv]
            if config.dataset_csv and not config.shared_store_actor_name
            else []
        ),
        *(
            ["--shared-store-actor-name", config.shared_store_actor_name]
            if config.shared_store_actor_name
            else []
        ),
        *(
            ["--shared-store-namespace", config.shared_store_namespace]
            if config.shared_store_actor_name and config.shared_store_namespace
            else []
        ),
        *(
            ["--shared-store-address", config.shared_store_address]
            if config.shared_store_actor_name and config.shared_store_address
            else []
        ),
        *(["--history-path", config.history_path] if config.history_path else []),
        *(
            ["--refresh-interval", str(config.refresh_interval)]
            if config.refresh_interval is not None
            else []
        ),
        *(["--headless"] if config.headless else []),
        *(
            ["--container-profile", config.container_profile]
            if config.container_profile
            else []
        ),
        *(
            ["--scenario-profile", config.scenario_profile]
            if config.scenario_profile
            else []
        ),
    ]


class Orchestrator:
    # Wall-clock seconds the pending queue must stay at the same non-zero
    # size, after a stop has been decided, before its leftover tasks are
    # treated as abandoned and force-cancelled. See `cancel_pending_tasks`
    # usage in `run()`. This intentionally matches the codebase's existing
    # `--stale-worker-timeout-sec` default (apps/cli/orchestrator_main.py) so
    # a task isn't declared abandoned any sooner than a worker would be
    # declared stale, and comfortably exceeds a single AWSIM scenario's
    # timeout (up to ~300s + 10s artifact grace) so a worker that is merely
    # busy running a simulation is not mistaken for a dead one.
    _STALLED_DRAIN_TIMEOUT_SEC = 600.0

    def __init__(
        self,
        *,
        queue: Any | None = None,
        queue_gateway: TaskQueueGateway | None = None,
        worker_runner: Callable[..., object] | None = None,
        resume_service: ResumeService | None = None,
        host_worker_manager: HostWorkerManager | None = None,
        sleeper: Callable[[float], None] | None = None,
        time_func: Callable[[], float] | None = None,
        progress_callback: Callable[[dict[str, object], OrchestratorConfig], None] | None = None,
        maintenance_callback: Callable[
            [dict[str, object], OrchestratorConfig],
            list[dict[str, object]],
        ]
        | None = None,
    ):
        queue_actor = queue or TaskQueue()
        self.queue_gateway = queue_gateway or TaskQueueGateway(actor=queue_actor)
        self.resume_service = resume_service or ResumeService()
        self.host_worker_manager = host_worker_manager or HostWorkerManager()
        self.sleeper = sleeper or time.sleep
        self.time_func = time_func or time.monotonic
        self.progress_callback = progress_callback
        self.maintenance_callback = maintenance_callback
        if worker_runner is None:
            from apps.cli.worker_main import run_worker_with_summary

            self.worker_runner = run_worker_with_summary
        else:
            self.worker_runner = worker_runner

    def run(self, config: OrchestratorConfig) -> dict[str, object]:
        config = _apply_metric_specs(config)
        resume_state = self.resume_service.prepare(self._build_resume_config(config))
        self.queue_gateway.set_start_counts(resume_state.last_loop_num)
        strategy = self._build_strategy(config)
        if config.gp_batch_update:
            if not callable(getattr(strategy, "set_batch_results", None)):
                raise ValueError("--gp-batch-update requires a GP exploration strategy")
            # The strategist applies this limit after settling the final batch.
            config = replace(config, max_strategy_cases=None)
        worker_summaries: list[dict[str, object]] = []
        worker_exit_code = 0
        enqueued = 0
        stop_reason = ""
        interrupted = False
        host_worker_started = False
        maintenance_events: list[dict[str, object]] = []
        target_total = self._resolve_target_total(config, resume_state.last_loop_num)
        self._configure_retries(config)
        stalled_drain_queue_size: int | None = None
        stalled_drain_started_at: float | None = None
        stalled_drain_last_logged_at: float | None = None

        try:
            if config.with_host_worker:
                self.host_worker_manager.start(self._build_host_worker_config(config))
                host_worker_started = True

            initial_snapshot = self.queue_gateway.get_snapshot()
            enqueued, stop_reason = self._refill_queue(
                strategy=strategy,
                config=config,
                snapshot=initial_snapshot,
                enqueued=enqueued,
            )

            while True:
                if not config.run_inline_worker:
                    self._requeue_stale_tasks()
                snapshot = self.queue_gateway.get_snapshot()
                self._emit_progress(snapshot, config)
                maintenance_events.extend(self._run_maintenance(snapshot, config))
                completed_count = int(snapshot["completed_count"])
                queue_size = int(snapshot["queue_size"])

                if target_total is not None and completed_count >= target_total and not snapshot["stop_signal"]:
                    stop_reason = stop_reason or "Target Reached"
                    self.queue_gateway.set_stop_signal(stop_reason)
                    snapshot = self.queue_gateway.get_snapshot()
                    queue_size = int(snapshot["queue_size"])

                # When the strategist stops before enqueuing any task, avoid calling it
                # again just to confirm the queue is still empty.
                if (
                    config.run_inline_worker
                    and queue_size <= 0
                    and (bool(snapshot["stop_signal"]) or bool(stop_reason))
                ):
                    if stop_reason and not snapshot["stop_signal"]:
                        self.queue_gateway.set_stop_signal(stop_reason)
                    break

                if not config.run_inline_worker:
                    # Once stopping, issue nothing more: the cancel below empties the
                    # queue, and refilling it would issue and cancel cases at every poll.
                    stopping = bool(stop_reason) or bool(snapshot["stop_signal"])
                    if not stopping and queue_size <= self._resolve_queue_low_water(config):
                        enqueued, refill_reason = self._refill_queue(
                            strategy=strategy,
                            config=config,
                            snapshot=snapshot,
                            enqueued=enqueued,
                        )
                        if refill_reason:
                            stop_reason = refill_reason
                    snapshot = self.queue_gateway.get_snapshot()
                    pending_after_stop = int(snapshot["queue_size"])
                    if stop_reason and pending_after_stop > 0 and snapshot["stop_signal"]:
                        # After the stop signal the queue hands workers only
                        # "stop", so queued tasks will never be taken: cancel
                        # them now instead of waiting for the stalled-drain timeout.
                        cancelled = self.queue_gateway.cancel_pending_tasks()
                        print(
                            "[Orchestrator] stop signal set: cancelling pending tasks "
                            f"no worker will take: cancelled={cancelled!r}",
                            flush=True,
                        )
                        snapshot = self.queue_gateway.get_snapshot()
                        pending_after_stop = int(snapshot["queue_size"])
                    if stop_reason and pending_after_stop > 0:
                        # The strategist has decided no more samples are
                        # needed, but tasks are still sitting unclaimed in
                        # the pending queue. A live worker will normally
                        # drain these within its next poll, so only treat
                        # the queue as abandoned (e.g. all workers already
                        # exited) once it has stopped shrinking for a
                        # sustained period -- otherwise this could cancel
                        # work a still-active worker, merely busy running a
                        # long simulation, was about to pick up.
                        if (
                            pending_after_stop != stalled_drain_queue_size
                            or stalled_drain_started_at is None
                        ):
                            print(
                                "[Orchestrator][stalled-drain] tracking started: "
                                f"pending={pending_after_stop} stop_reason={stop_reason!r} "
                                f"stop_signal={bool(snapshot['stop_signal'])} "
                                f"(previous pending was {stalled_drain_queue_size})",
                                flush=True,
                            )
                            stalled_drain_queue_size = pending_after_stop
                            stalled_drain_started_at = self.time_func()
                            stalled_drain_last_logged_at = stalled_drain_started_at
                        else:
                            elapsed = self.time_func() - stalled_drain_started_at
                            if (
                                stalled_drain_last_logged_at is None
                                or self.time_func() - stalled_drain_last_logged_at >= 60.0
                            ):
                                print(
                                    "[Orchestrator][stalled-drain] still waiting: "
                                    f"pending={pending_after_stop} elapsed={elapsed:.1f}s "
                                    f"threshold={self._STALLED_DRAIN_TIMEOUT_SEC:.1f}s",
                                    flush=True,
                                )
                                stalled_drain_last_logged_at = self.time_func()
                            if elapsed >= self._STALLED_DRAIN_TIMEOUT_SEC:
                                cancelled = self.queue_gateway.cancel_pending_tasks()
                                print(
                                    "[Orchestrator][stalled-drain] cancelling abandoned "
                                    f"pending tasks: cancelled={cancelled!r}",
                                    flush=True,
                                )
                                snapshot = self.queue_gateway.get_snapshot()
                                stalled_drain_queue_size = None
                                stalled_drain_started_at = None
                                stalled_drain_last_logged_at = None
                    else:
                        stalled_drain_queue_size = None
                        stalled_drain_started_at = None
                        stalled_drain_last_logged_at = None
                    if int(snapshot["queue_size"]) <= 0 and stop_reason and not snapshot["stop_signal"]:
                        self.queue_gateway.set_stop_signal(stop_reason)
                        snapshot = self.queue_gateway.get_snapshot()
                    if self._should_finish_external_loop(snapshot, stop_reason):
                        break
                    self.sleeper(max(float(config.poll_interval_sec), 0.0))
                    continue

                if queue_size <= 0:
                    enqueued, refill_reason = self._refill_queue(
                        strategy=strategy,
                        config=config,
                        snapshot=snapshot,
                        enqueued=enqueued,
                    )
                    if refill_reason:
                        stop_reason = refill_reason
                    snapshot = self.queue_gateway.get_snapshot()
                    queue_size = int(snapshot["queue_size"])

                if queue_size <= 0:
                    if snapshot["stop_signal"] or stop_reason:
                        break
                    if not self._can_request_more_cases(config, enqueued):
                        break
                    continue

                while True:
                    worker_result = self.worker_runner(
                        build_worker_argv(config),
                        task_source=self.queue_gateway,
                    )
                    normalized_summary = self._normalize_worker_result(worker_result)
                    worker_summaries.append(normalized_summary)
                    worker_exit_code = int(normalized_summary["exit_code"])
                    snapshot = self.queue_gateway.get_snapshot()
                    if worker_exit_code != 0:
                        break
                    if normalized_summary.get("terminal_status") != "refresh_requested":
                        break
                    if int(snapshot["queue_size"]) <= 0:
                        break

                if worker_exit_code != 0:
                    break
                if int(snapshot["queue_size"]) <= 0 and (snapshot["stop_signal"] or stop_reason):
                    if stop_reason and not snapshot["stop_signal"]:
                        self.queue_gateway.set_stop_signal(stop_reason)
                    break
                if int(snapshot["queue_size"]) > 0:
                    continue
                if not self._can_request_more_cases(config, enqueued):
                    break
        except KeyboardInterrupt:
            interrupted = True
            stop_reason = "KeyboardInterrupt"
            self.queue_gateway.set_stop_signal(stop_reason)
        finally:
            if host_worker_started:
                self.host_worker_manager.stop(timeout=5.0)

        snapshot = self.queue_gateway.get_snapshot()
        mode = "local_queue" if config.run_inline_worker else "cluster_queue"
        summary = {
            "mode": mode,
            "retried_cases": int(snapshot.get("retried_count", 0) or 0),
            "abandoned_cases": list(snapshot.get("abandoned_tasks", []) or []),
            "enqueued": enqueued,
            "worker_exit_code": worker_exit_code,
            "queue_size": int(snapshot["queue_size"]),
            "completed_count": int(snapshot["completed_count"]),
            "worker_statuses": dict(snapshot["worker_statuses"]),
            "worker_summaries": worker_summaries,
            "output_path": str(Path(config.output).expanduser().resolve()),
            "resume_from": config.resume_from,
            "restored_base_csv": str(resume_state.restored_base_csv) if resume_state.restored_base_csv else None,
            "last_loop_num": resume_state.last_loop_num,
            "next_loop_num": resume_state.next_loop_num,
            "stop_reason": stop_reason or str(snapshot.get("stop_reason", "")),
            "interrupted": interrupted,
            "maintenance_events": maintenance_events,
            "final_report": self._extract_final_report_payload(strategy),
            "statistical_report": self._extract_statistical_report_payload(strategy),
        }
        summary_payload = getattr(strategy, "summary_payload", None)
        if callable(summary_payload):
            summary.update(summary_payload(scheduled_count=enqueued))
        if enqueued == 0:
            summary["worker_exit_code"] = 0
        return summary

    def _build_strategy(
        self,
        config: OrchestratorConfig,
    ) -> object:
        if config.fixture is None:
            check_strategy(config)
        return strategy_builder(select_strategy_name(config), config.target)(self, config)

    def _build_fixture_strategy(self, config: OrchestratorConfig) -> FixedCaseStrategy:
        return FixedCaseStrategy(
            FixedCaseStrategyConfig(
                fixture=config.fixture,
                case_id=config.case_id,
                case_kind=config.case_kind,
                target=config.target,
                reason=config.reason,
                tags=list(config.tags),
            )
        )

    def _build_fixed_parameter_sampling_strategy(
        self, config: OrchestratorConfig
    ) -> FixedParameterSamplingStrategy:
        if config.run_mode == "binomial_ci":
            if config.max_samples is None:
                raise ValueError(f"{config.target.upper()} fixed sampling requires max_samples")
            dataset_repository = self._build_dataset_repository(config)
            min_samples = (
                int(config.binomial_min_samples)
                if config.binomial_min_samples is not None
                else min(10, int(config.max_samples))
            )
            return FixedParameterSamplingStrategy(
                FixedParameterSamplingStrategyConfig(
                    target=config.target,
                    case_kind=config.case_kind,
                    params=dict(config.params),
                    max_samples=int(config.max_samples),
                    experiment_id=config.experiment_id,
                    case_id_prefix=config.case_id,
                    reason_prefix=_fixed_parameter_reason_prefix(config.target),
                    tags=tuple(config.tags),
                    run_model_check_once=_runs_model_check_once(config.target),
                    **_exact_model_check_settings(config.target),
                ),
                dataset_repository=dataset_repository,
                statistical_service=BinomialCIService(),
                statistical_request=StatisticalRequest(
                    method="binomial_ci",
                    metric=config.binomial_target,
                    confidence=config.binomial_confidence,
                    target_width=config.binomial_target_width,
                    options={
                        "method": config.binomial_method,
                        "region": "custom",
                        "min_samples": min_samples,
                        "max_samples": int(config.max_samples),
                        "anytime_valid": config.binomial_anytime_valid,
                    },
                ),
            )
        if config.run_mode == "sprt":
            if config.max_samples is None:
                raise ValueError(f"{config.target.upper()} fixed sampling requires max_samples")
            dataset_repository = self._build_dataset_repository(config)
            min_samples = (
                int(config.sprt_min_samples)
                if config.sprt_min_samples is not None
                else 0
            )
            return FixedParameterSamplingStrategy(
                FixedParameterSamplingStrategyConfig(
                    target=config.target,
                    case_kind=config.case_kind,
                    params=dict(config.params),
                    max_samples=int(config.max_samples),
                    experiment_id=config.experiment_id,
                    case_id_prefix=config.case_id,
                    reason_prefix=_fixed_parameter_reason_prefix(config.target),
                    tags=tuple(config.tags),
                    run_model_check_once=_runs_model_check_once(config.target),
                    **_exact_model_check_settings(config.target),
                ),
                dataset_repository=dataset_repository,
                statistical_service=SPRTService(),
                statistical_request=StatisticalRequest(
                    method="sprt",
                    metric=config.sprt_target,
                    confidence=config.sprt_confidence,
                    options={
                        "p0": config.sprt_p0,
                        "p1": config.sprt_p1,
                        "beta": config.sprt_beta,
                        "region": "custom",
                        "min_samples": min_samples,
                        "max_samples": int(config.max_samples),
                    },
                ),
            )
        if config.run_mode == "ebstop":
            if config.max_samples is None:
                raise ValueError(f"{config.target.upper()} fixed sampling requires max_samples")
            dataset_repository = self._build_dataset_repository(config)
            return FixedParameterSamplingStrategy(
                FixedParameterSamplingStrategyConfig(
                    target=config.target,
                    case_kind=config.case_kind,
                    params=dict(config.params),
                    max_samples=int(config.max_samples),
                    experiment_id=config.experiment_id,
                    case_id_prefix=config.case_id,
                    reason_prefix=_fixed_parameter_reason_prefix(config.target),
                    tags=tuple(config.tags),
                    run_model_check_once=_runs_model_check_once(config.target),
                    **_exact_model_check_settings(config.target),
                ),
                dataset_repository=dataset_repository,
                statistical_service=EBStopService(),
                statistical_request=StatisticalRequest(
                    method="ebstop",
                    metric=config.ebstop_target,
                    confidence=config.ebstop_confidence,
                    options={
                        "epsilon": config.ebstop_epsilon,
                        "value_range": config.ebstop_value_range,
                        "region": "custom",
                        "max_samples": int(config.max_samples),
                    },
                ),
            )
        raise ValueError(f"fixed parameter sampling does not support --mode {config.run_mode!r}")

    def _build_fixed_parameter_dkw_strategy(self, config: OrchestratorConfig) -> FixedParameterDkwStrategy:
        if config.max_samples is None:
            raise ValueError(f"{config.target.upper()} fixed sampling requires max_samples")
        dataset_repository = self._build_dataset_repository(config)
        dkw_service = _RecordingDKWService(DKWService())
        dkw_mode_runner = DKWModeRunner.from_runtime_config(
            param_names=[],
            target_metric=config.prism_dkw_target_metric,
            target_metrics=[config.prism_dkw_target_metric],
            total_delta=1.0 - config.prism_dkw_confidence,
            target_epsilon=config.prism_dkw_target_epsilon,
            base_samples=config.prism_dkw_base_samples,
            region="custom",
            pure_smc=True,
            simultaneous=False,
            max_samples=int(config.max_samples),
            dkw_service=dkw_service,
            case_kind=config.case_kind,
            minimum_value=_fixed_parameter_minimum_dkw_value(config.target),
        )
        return FixedParameterDkwStrategy(
            FixedParameterSamplingStrategyConfig(
                target=config.target,
                case_kind=config.case_kind,
                params=dict(config.params),
                max_samples=int(config.max_samples),
                experiment_id=config.experiment_id,
                case_id_prefix=config.case_id,
                reason_prefix=_fixed_parameter_reason_prefix(config.target),
                tags=tuple(config.tags),
                run_model_check_once=_runs_model_check_once(config.target),
                **_exact_model_check_settings(config.target),
            ),
            dataset_repository=dataset_repository,
            dkw_mode_runner=dkw_mode_runner,
            sequential=(config.run_mode == "dkw"),
        )

    def _build_parameter_case_strategy(self, config: OrchestratorConfig) -> ParameterCaseStrategy:
        return ParameterCaseStrategy(
            ParameterCaseStrategyConfig(
                params=dict(config.params),
                case_id=config.case_id,
                case_kind=config.case_kind,
                target=config.target,
                reason=config.reason,
                tags=list(config.tags),
                scenario_type=config.scenario_type,
                simulation_output_dir=config.simulation_output_dir,
                expected_trace_path=config.expected_trace_path,
                local_loop_num=config.local_loop_num,
            )
        )

    def _build_dynamics_sampling_strategy(
        self, config: OrchestratorConfig
    ) -> RandomParameterSamplingStrategy:
        """Map metrics of an IID-sampling target to their statistically valid estimator family."""
        if config.max_samples is None:
            raise ValueError(f"{config.target} statistical sampling requires max_samples")
        max_samples = int(config.max_samples or 0)
        mode = config.run_mode
        metrics = _iid_statistical_metrics(config)
        binary_metric = metrics["binary"]
        sprt_metric = metrics["sprt"]
        dkw_metric = metrics["dkw"]
        ebstop_metric = metrics["ebstop"]
        minimum_dkw_value = metrics["minimum_dkw_value"]
        if mode == "binomial_ci":
            service = BinomialCIService()
            request = StatisticalRequest(
                method="binomial_ci", metric=binary_metric,
                confidence=config.binomial_confidence,
                target_width=config.binomial_target_width,
                options={"method": config.binomial_method, "region": "custom",
                         "min_samples": config.binomial_min_samples or min(10, max_samples),
                         "max_samples": max_samples, "anytime_valid": config.binomial_anytime_valid},
            )
        elif mode == "sprt":
            service = SPRTService()
            request = StatisticalRequest(
                method="sprt", metric=sprt_metric, confidence=config.sprt_confidence,
                options={"p0": config.sprt_p0, "p1": config.sprt_p1,
                         "beta": config.sprt_beta, "region": "custom",
                         "min_samples": config.sprt_min_samples or 0, "max_samples": max_samples},
            )
        elif mode in {"dkw", "dkw_fixed"}:
            # dkw evaluates once per stage with a split budget; dkw_fixed evaluates once at
            # max_samples. Either way the DKW guarantee holds at the time the run stops.
            from orchestration.composed_strategy import StoppingRuleService

            lower_support = -math.inf if minimum_dkw_value is None else float(minimum_dkw_value)
            if mode == "dkw":
                rule = DKWSequentialStagewise(
                    metric=dkw_metric, target_width=config.prism_dkw_target_epsilon, max_samples=max_samples,
                    base_samples=config.prism_dkw_base_samples, confidence=config.prism_dkw_confidence,
                    lower_support=lower_support,
                )
            else:
                rule = DKWFixedStrict(
                    metric=dkw_metric, sample_size=max_samples, confidence=config.prism_dkw_confidence,
                    lower_support=lower_support,
                )
            service = StoppingRuleService(rule, SampleKind.IID_UNIFORM)
            request = StatisticalRequest(
                method="dkw", metric=dkw_metric, confidence=config.prism_dkw_confidence,
                target_width=config.prism_dkw_target_epsilon, options={"stopping_rule": rule.spec.name},
            )
        else:
            service = EBStopService()
            request = StatisticalRequest(
                method="ebstop", metric=ebstop_metric, confidence=config.ebstop_confidence,
                options={"epsilon": config.ebstop_epsilon, "value_range": config.ebstop_value_range,
                         "region": "custom", "max_samples": max_samples},
            )
        return RandomParameterSamplingStrategy(
            RandomParameterSamplingConfig(
                target=config.target, case_kind=config.case_kind, params=dict(config.params),
                max_samples=max_samples, experiment_id=config.experiment_id,
                case_id_prefix=config.case_id, reason_prefix=f"{config.target.upper()}_IID_SAMPLING",
                tags=tuple(config.tags), input_distribution=config.dynamics_input_distribution,
                seed=config.sampling_seed,
            ),
            dataset_repository=self._build_dataset_repository(config),
            statistical_service=service,
            statistical_request=request,
        )

    def validate_replay_source(self, config: OrchestratorConfig) -> dict[str, object] | None:
        if config.replay_csv is None:
            return None
        strategy = self._build_strategy(config)
        describe_source = getattr(strategy, "describe_source", None)
        if not callable(describe_source):
            raise TypeError("replay configuration did not create a strategy that reads a source")
        return describe_source()

    def _build_resume_config(self, config: OrchestratorConfig) -> ResumeConfig:
        traces_dir = (
            str(Path(config.dataset_csv).expanduser().parent)
            if config.dataset_csv
            else str(Path(config.output).expanduser().resolve().parent)
        )
        base_dataset_csv = None
        if config.dataset_csv:
            dataset_path = Path(config.dataset_csv).expanduser()
            base_dataset_csv = str(dataset_path.with_name(f"{dataset_path.stem}_base{dataset_path.suffix}"))
        return ResumeConfig(
            scenario_name=config.case_kind,
            traces_dir=traces_dir,
            resume_from=config.resume_from,
            count_current_only=config.resume_current_only,
            current_dataset_csv=config.dataset_csv,
            base_dataset_csv=base_dataset_csv,
            run_mode=config.run_mode,
        )

    def _build_host_worker_config(self, config: OrchestratorConfig) -> HostWorkerConfig:
        return HostWorkerConfig(
            case_kind=config.case_kind,
            run_mode=config.run_mode,
            output_path=config.output,
            queue_actor_name=config.queue_actor_name,
            queue_namespace=config.queue_namespace or "awsim_cluster",
            queue_address=config.queue_address,
            config_module=config.config_module,
            container_profile=config.container_profile,
            scenario_profile=config.scenario_profile,
            dataset_csv=config.dataset_csv,
            path_root=config.path_root,
            history_path=config.history_path,
            refresh_interval=config.refresh_interval,
            focus_points=config.focus_points,
            dkw_bounds=config.dkw_bounds,
            dkw_region=config.dkw_region,
            dkw_pure_smc=config.dkw_pure_smc,
            dkw_simultaneous=config.dkw_simultaneous,
            ext_mode=config.ext_mode,
            headless=config.headless_host,
            fresh_infra_per_sample=config.fresh_infra_per_sample,
            record_gpu=config.record_gpu,
            record_system=config.record_system,
            output_dir=config.host_output_dir,
            shared_store_actor_name=config.shared_store_actor_name,
            shared_store_namespace=config.shared_store_namespace or "awsim_cluster",
            shared_store_address=config.shared_store_address,
            worker_id=f"{config.worker_id}_host",
        )

    def _resolve_worker_count(self, config: OrchestratorConfig) -> int:
        if config.worker_count is not None:
            return max(config.worker_count, 1)
        host_offset = 1 if config.with_host_worker else 0
        inline_offset = 1 if config.run_inline_worker else 0
        return max(host_offset + inline_offset, 1)

    def _resolve_queue_high_water(self, config: OrchestratorConfig) -> int:
        if config.queue_high_water is not None:
            return max(config.queue_high_water, 1)
        return self._resolve_worker_count(config) * 4

    def _resolve_queue_low_water(self, config: OrchestratorConfig) -> int:
        if config.queue_low_water is not None:
            return max(config.queue_low_water, 0)
        return self._resolve_worker_count(config) * 2

    def _can_request_more_cases(self, config: OrchestratorConfig, enqueued: int) -> bool:
        return config.max_strategy_cases is None or enqueued < config.max_strategy_cases

    @staticmethod
    def _extract_final_report_payload(strategy: object) -> dict[str, object] | None:
        report = getattr(strategy, "latest_final_report", None)
        if report is None or not hasattr(report, "to_payload"):
            return None
        return report.to_payload()

    @staticmethod
    def _extract_statistical_report_payload(
        strategy: object,
    ) -> dict[str, object] | None:
        payload_builder = getattr(strategy, "statistical_report_payload", None)
        if not callable(payload_builder):
            return None
        payload = payload_builder()
        return dict(payload) if payload is not None else None

    def _configure_retries(self, config: OrchestratorConfig) -> None:
        timeout = config.case_timeout_sec
        if timeout is None and not config.run_inline_worker:
            hook = getattr(_target_plugin(config.target), "default_case_timeout_sec", None)
            timeout = hook(config.case_kind) if callable(hook) else None
        # A fixture replays a recorded result, so another attempt gives the same.
        attempts = 1 if config.fixture is not None else int(config.max_attempts)
        configure = getattr(self.queue_gateway, "configure_retries", None)
        if callable(configure):
            configure(attempts, timeout)

    def _requeue_stale_tasks(self) -> None:
        requeue = getattr(self.queue_gateway, "requeue_stale_tasks", None)
        if callable(requeue):
            requeue()

    @staticmethod
    def _sync_strategy_retries(strategy: object, config: OrchestratorConfig, snapshot: dict[str, object]) -> None:
        """Tell a sampling strategy how many attempts a sample gets and which samples were lost."""
        if not hasattr(strategy, "abandoned_sample_indexes"):
            return
        strategy.max_attempts = int(config.max_attempts)
        experiment_id = getattr(strategy, "experiment_id", None)
        for task in snapshot.get("abandoned_tasks", []) or []:
            if experiment_id is not None and task.get("experiment_id") not in (None, experiment_id):
                continue
            if task.get("sample_index") is not None:
                strategy.abandoned_sample_indexes.add(int(task["sample_index"]))

    def _refill_queue(
        self,
        *,
        strategy: object,
        config: OrchestratorConfig,
        snapshot: dict[str, object],
        enqueued: int,
    ) -> tuple[int, str]:
        if not self._can_request_more_cases(config, enqueued):
            # The case limit is a stop reason too: without it a run with no
            # fixed total (replay, a self-terminating strategy) never finishes.
            return enqueued, self._case_limit_reason(config)

        queue_size = int(snapshot["queue_size"])
        high_water = self._resolve_queue_high_water(config)
        stop_reason = ""
        self._sync_strategy_retries(strategy, config, snapshot)
        if config.gp_batch_update:
            if "gp_batch_results" not in snapshot:
                raise RuntimeError("The task queue does not support GP batch completion tracking")
            strategy.set_batch_results(snapshot["gp_batch_results"])
        while queue_size < high_water and self._can_request_more_cases(config, enqueued):
            test_case = strategy.next_test_case()
            if test_case is None:
                if bool(getattr(strategy, "waiting_for_result", False)):
                    break
                stop_reason = str(
                    getattr(strategy, "stop_reason", "") or "Strategist Stop"
                )
                break
            payload = build_task_payload(test_case)
            payload.setdefault("config_module", config.config_module)
            if config.scenario_profile:
                payload.setdefault("scenario_profile", config.scenario_profile)
            if config.container_profile:
                payload.setdefault("container_profile", config.container_profile)
            self.queue_gateway.add_task(payload)
            enqueued += 1
            queue_size += 1

            if (
                config.fixture is not None
                or (
                    config.params
                    # Strategies that issue many cases for one parameter set
                    # (statistical sampling) keep filling the queue.
                    and not getattr(strategy, "issues_many_cases", False)
                )
            ):
                break
        if not stop_reason and not self._can_request_more_cases(config, enqueued):
            stop_reason = self._case_limit_reason(config)
        return enqueued, stop_reason

    @staticmethod
    def _case_limit_reason(config: OrchestratorConfig) -> str:
        return f"Reached max_strategy_cases={config.max_strategy_cases}"

    def _resolve_target_total(self, config: OrchestratorConfig, last_loop_num: int) -> int | None:
        try:
            name = select_strategy_name(config, include_fixture=False)
        except ValueError:
            # A fixture run needs no strategy of the target.
            if config.fixture is None:
                raise
            name = None
        if name is not None and is_self_terminating(name, config.target):
            return None
        if config.fixture is not None or config.params:
            return last_loop_num + 1
        spec = plugin_strategy_spec(name, config.target)
        if spec is not None and spec.target_total is not None:
            return spec.target_total(config, last_loop_num)
        if config.max_samples is not None:
            return last_loop_num + int(config.max_samples)
        return None

    def _should_finish_external_loop(
        self,
        snapshot: dict[str, object],
        stop_reason: str,
    ) -> bool:
        queue_size = int(snapshot["queue_size"])
        completed_count = int(snapshot["completed_count"])
        dispatched_count = int(snapshot["dispatched_count"])
        stop_signal = bool(snapshot["stop_signal"]) or bool(stop_reason)
        return stop_signal and queue_size == 0 and completed_count >= dispatched_count

    def _emit_progress(self, snapshot: dict[str, object], config: OrchestratorConfig) -> None:
        if self.progress_callback is None:
            return
        self.progress_callback(dict(snapshot), config)

    def _run_maintenance(
        self,
        snapshot: dict[str, object],
        config: OrchestratorConfig,
    ) -> list[dict[str, object]]:
        if self.maintenance_callback is None:
            return []
        return list(self.maintenance_callback(dict(snapshot), config) or [])

    @staticmethod
    def _normalize_worker_result(result: object) -> dict[str, object]:
        if isinstance(result, dict):
            normalized = dict(result)
            normalized.setdefault("exit_code", 0)
            normalized.setdefault("terminal_status", normalized.get("status"))
            return normalized
        if isinstance(result, int):
            return {
                "exit_code": result,
                "terminal_status": None,
            }
        raise TypeError("worker_runner must return int or summary dict")

    @staticmethod
    def _build_dataset_repository(config: OrchestratorConfig) -> StrategyDatasetRepository:
        traces_dir = (
            Path(config.dataset_csv).expanduser().resolve().parent
            if config.dataset_csv
            else Path(config.output).expanduser().resolve().parent
        )
        dataset_csv = None
        base_csv = None
        if config.dataset_csv:
            dataset_path = Path(config.dataset_csv).expanduser().resolve()
            dataset_csv = dataset_path
            base_csv = dataset_path.with_name(f"{dataset_path.stem}_base{dataset_path.suffix}")
        return StrategyDatasetRepository(
            config.case_kind,
            traces_dir=traces_dir,
            dataset_csv=dataset_csv,
            base_csv=base_csv,
        )
