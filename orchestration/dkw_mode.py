from __future__ import annotations

import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

import pandas as pd

from contracts.acquisition import acquisition_counts, independent_mask, select_for_evaluation
from contracts.statistics import BoundsMap, StatisticalReport, StatisticalRequest
from evaluation.dkw import (
    DKW_GUARANTEE_APPROXIMATE_KDE,
    DKW_GUARANTEE_DKW,
    DKW_GUARANTEE_NONE_MIXED_SAMPLES,
    DKWService,
    classify_dkw_guarantee,
)
from evaluation.stopping_rules import StagewiseSchedule
from contracts.statistical_region import (
    PassthroughStatisticalRegionPolicy,
    StatisticalRegionPolicy,
)
from runtime.repository.statistical_samples import StatisticalSamplesRepository

from evaluation.region_filter import filter_rows

# DKWModeRunner が発行する一様標本の reason に必ず含まれる印 (_select_dataset と同じ基準)。
SMC_REASON_MARKER = "SMC"

_GUARANTEE_NOTICES = {
    DKW_GUARANTEE_APPROXIMATE_KDE: (
        "[DKW] Without --dkw-pure-smc, exploration data is reused with weights estimated by KDE; "
        "the interval is an approximation. For the DKW guarantee, use --dkw-pure-smc."
    ),
    DKW_GUARANTEE_NONE_MIXED_SAMPLES: (
        "[DKW] The evaluated samples include rows that were not drawn uniformly by this mode "
        "(for example, exploration data from --resume-from), used without weighting; the DKW "
        "guarantee does not hold. Use --dkw-pure-smc to evaluate uniform samples only."
    ),
}


@dataclass(slots=True)
class DKWModeConfig:
    param_names: list[str]
    target_metric: str
    target_metrics: list[str]
    total_delta: float = 0.05
    target_epsilon: float = 0.15
    base_samples: int = 50
    region: str = "custom"
    pure_smc: bool = False
    simultaneous: bool = False
    max_samples: int = 2000
    case_kind: str = "uturn"
    config_module_name: str | None = None
    minimum_value: float | None = None
    # The input law this run draws from and its fixed conditions (contracts/acquisition.py).
    # When set, the uniform samples are the rows recorded as independent draws from this
    # law under these conditions; otherwise (fixed-parameter DKW) the reason marker "SMC".
    evaluation_law: str | None = None
    condition_signature: str | None = None


# Stop reason suffix when the interval came from KDE-weighted reuse (approximate, no DKW guarantee).
KDE_APPROXIMATE_STOP = " (approximate: KDE-weighted interval reached the target width; no DKW guarantee)"


@dataclass(slots=True)
class DKWModeState:
    bounds: BoundsMap | None = None
    stage: int = 1
    random_index: int = 0
    # Seed index of the first draw (stable numbering); None: after the highest loop_num seen.
    draw_base: int | None = None
    dispatched_task_count: int = 0
    # The stop payload once the run has decided to stop; later calls return it unchanged.
    final: dict[str, object] | None = None


WAIT_COMMAND = "wait"


class DKWModeRunner:
    def __init__(
        self,
        *,
        config: DKWModeConfig,
        dkw_service: DKWService,
        statistical_history_repository: object | None = None,
        statistical_samples_repository: StatisticalSamplesRepository | None = None,
        region_policy: StatisticalRegionPolicy | None = None,
    ) -> None:
        self.config = config
        self.dkw_service = dkw_service
        self.statistical_history_repository = statistical_history_repository
        self.statistical_samples_repository = statistical_samples_repository
        self.region_policy = region_policy or PassthroughStatisticalRegionPolicy()
        self._guarantee_notice_shown = False
        # How the last evaluation's rows were selected (with an evaluation law only).
        self._selection: dict[str, object] = {}

    @classmethod
    def from_runtime_config(
        cls,
        *,
        param_names: Sequence[str],
        target_metric: str,
        target_metrics: Sequence[str],
        total_delta: float,
        target_epsilon: float,
        base_samples: int,
        region: str,
        pure_smc: bool,
        simultaneous: bool,
        max_samples: int,
        dkw_service: DKWService,
        statistical_history_repository: object | None = None,
        statistical_samples_repository: StatisticalSamplesRepository | None = None,
        config: object | None = None,
        case_kind: str = "uturn",
        config_module_name: str | None = None,
        region_policy: StatisticalRegionPolicy | None = None,
        minimum_value: float | None = None,
    ) -> "DKWModeRunner":
        return cls(
            config=DKWModeConfig(
                param_names=list(param_names),
                target_metric=str(target_metric),
                target_metrics=[str(metric) for metric in target_metrics],
                total_delta=float(total_delta),
                target_epsilon=float(target_epsilon),
                base_samples=int(base_samples),
                region=str(region),
                pure_smc=bool(pure_smc),
                simultaneous=bool(simultaneous),
                max_samples=int(max_samples),
                case_kind=str(case_kind),
                config_module_name=(
                    str(config_module_name)
                    if config_module_name is not None
                    else getattr(config, "__name__", None)
                ),
                minimum_value=(
                    float(minimum_value) if minimum_value is not None else None
                ),
            ),
            dkw_service=dkw_service,
            statistical_history_repository=statistical_history_repository,
            statistical_samples_repository=statistical_samples_repository,
            region_policy=region_policy,
        )

    def set_evaluation_law(self, law: str, signature: str | None) -> None:
        """Select the uniform samples by their recorded acquisition (law and conditions)."""
        self.config.evaluation_law = str(law)
        self.config.condition_signature = None if signature is None else str(signature)

    def initialize_bounds(
        self,
        df_dataset: pd.DataFrame | None,
        current_bounds: BoundsMap | None,
    ) -> BoundsMap | None:
        if self.config.region == "custom" or current_bounds:
            return current_bounds
        if df_dataset is None or df_dataset.empty:
            return current_bounds
        try:
            filtered = filter_rows(
                df_dataset,
                region=self.config.region,
                vocabulary=self._region_vocabulary(),
            )
        except Exception:
            return current_bounds
        if filtered is None or filtered.empty:
            return current_bounds

        computed_bounds: BoundsMap = {}
        for name in self.config.param_names:
            if name not in filtered.columns:
                continue
            values = pd.to_numeric(filtered[name], errors="coerce").dropna()
            if values.empty:
                continue
            computed_bounds[name] = (float(values.min()), float(values.max()))
        return computed_bounds or current_bounds

    def max_loop_num(self, df_dataset: pd.DataFrame | None) -> int:
        if df_dataset is None or "loop_num" not in df_dataset.columns:
            return 0
        max_loop_val = pd.to_numeric(df_dataset["loop_num"], errors="coerce").max()
        if pd.isna(max_loop_val):
            return 0
        return int(max_loop_val)

    def issue_region_aware_random_task(
        self,
        *,
        reason: str,
        get_random_point: Callable[[int], dict[str, object]],
        random_index: int,
        base_index: int,
        dispatched_task_count: int,
    ) -> tuple[dict[str, object], int, int]:
        next_random_index = int(random_index)
        next_dispatched_task_count = int(dispatched_task_count)
        while True:
            point = get_random_point(base_index + next_random_index)
            next_random_index += 1
            if not self._point_satisfies_region(point):
                continue
            point["reason"] = reason
            next_dispatched_task_count += 1
            return point, next_random_index, next_dispatched_task_count

    @property
    def schedule(self) -> StagewiseSchedule:
        return StagewiseSchedule(self.config.base_samples, self.config.max_samples, self.config.total_delta)

    def handle_sequential(
        self,
        df_dataset: pd.DataFrame | None,
        *,
        state: DKWModeState,
        get_random_point: Callable[[int], dict[str, object]],
        pending: int = 0,
    ) -> dict[str, object]:
        """The next sample, a wait, or the stop decision (sequential stages).

        ``pending`` is the number of issued samples whose result has not come
        back yet. Once every sample is issued, the last evaluation waits for
        them, so the final stage sees all of them; it is made once, and the
        decision is kept (verification of 2026-11-03: re-evaluating on each call
        advanced the stage until its confidence rounded to 1.0).
        """
        return self._decide_once(
            state, pending,
            lambda: self._handle_sequential(df_dataset, state=state, get_random_point=get_random_point),
        )

    def handle_fixed(
        self,
        df_dataset: pd.DataFrame | None,
        *,
        state: DKWModeState,
        get_random_point: Callable[[int], dict[str, object]],
        pending: int = 0,
    ) -> dict[str, object]:
        """The next sample, a wait, or the stop decision (one evaluation after all samples)."""
        return self._decide_once(
            state, pending,
            lambda: self._handle_fixed(df_dataset, state=state, get_random_point=get_random_point),
        )

    def _decide_once(self, state: DKWModeState, pending: int, decide) -> dict[str, object]:
        if state.final is not None:
            return dict(state.final)
        if state.dispatched_task_count >= self.config.max_samples and int(pending) > 0:
            return {"system_command": WAIT_COMMAND, "reason": f"DKW: waiting for {int(pending)} sample(s)"}
        payload = decide()
        if payload.get("system_command") == "stop":
            state.final = dict(payload)
        return payload

    def _handle_sequential(
        self,
        df_dataset: pd.DataFrame | None,
        *,
        state: DKWModeState,
        get_random_point: Callable[[int], dict[str, object]],
    ) -> dict[str, object]:
        # Each stage s is evaluated exactly once, on the first base * s^2 uniform
        # samples, at confidence 1 - delta / 2^s. Since sum_s delta / 2^s < delta,
        # the interval holds at whatever stage the run stops. Tasks keep being
        # issued while a stage waits for its results; the extra samples go to the
        # next stage. Several stages can complete between two calls.
        while True:
            stage_dataset, ready = self._stage_dataset(df_dataset, state)
            if not ready:
                break
            was_last = self.schedule.is_last(state.stage)
            outcome = self._evaluate_stage(stage_dataset, state)
            state.stage += 1
            if outcome is not None:
                return outcome
            if was_last:
                break
            if state.dispatched_task_count >= self.config.max_samples:
                break

        evaluated_all = state.stage > 1 and self.schedule.is_last(state.stage - 1)
        if state.dispatched_task_count >= self.config.max_samples or evaluated_all:
            return {
                "system_command": "stop",
                "reason": (
                    "DKW sequential sampling reached max_samples="
                    f"{self.config.max_samples} without converging"
                ),
            }

        dkw_dataset = self._select_dataset(df_dataset)
        base_index = (
            state.draw_base
            if state.draw_base is not None
            else len(dkw_dataset)
            if self.config.pure_smc and dkw_dataset is not None
            else self.max_loop_num(df_dataset)
        )
        payload, state.random_index, state.dispatched_task_count = (
            self.issue_region_aware_random_task(
                reason=f"SMC: Sequential-DKW Sampling (Stage {state.stage})",
                get_random_point=get_random_point,
                random_index=state.random_index,
                base_index=base_index,
                dispatched_task_count=state.dispatched_task_count,
            )
        )
        return payload

    def _evaluate_stage(
        self, dkw_dataset: pd.DataFrame | None, state: DKWModeState
    ) -> dict[str, object] | None:
        request_confidence = 1.0 - self.schedule.delta_at(state.stage)
        use_kde_weighting = not self.config.pure_smc
        if self.config.simultaneous:
            summary = self.dkw_service.evaluate_request_multiple_summary(
                dkw_dataset,
                metrics=self.config.target_metrics,
                request=self._build_request(
                    metric=(
                        self.config.target_metrics[0]
                        if self.config.target_metrics
                        else self.config.target_metric
                    ),
                    confidence=request_confidence,
                    use_kde_weighting=use_kde_weighting,
                    bounds=state.bounds,
                ),
            )
            self._annotate_guarantee_from_summary(
                summary, sequential=False, use_kde_weighting=use_kde_weighting
            )
            self._append_history_from_summary(summary, state)
            if summary.get("next_action") == "stop":
                self._save_samples_from_summary(summary)
                return {
                    "system_command": "stop",
                    "reason": "SMC Simultaneous Verification Complete"
                    + (KDE_APPROXIMATE_STOP if use_kde_weighting else ""),
                }
            if summary.get("next_action") == "error":
                return {
                    "system_command": "stop",
                    "reason": "DKW simultaneous evaluation error",
                }
            return None
        report = self.dkw_service.evaluate_request(
            dkw_dataset,
            self._build_request(
                metric=self.config.target_metric,
                confidence=request_confidence,
                use_kde_weighting=use_kde_weighting,
                bounds=state.bounds,
            ),
        )
        self._annotate_guarantee(
            report, sequential=False, use_kde_weighting=use_kde_weighting
        )
        self._append_history(report, state)
        if report.next_action == "stop":
            self._save_samples_from_report(report)
            return {
                "system_command": "stop",
                "reason": "SMC Verification Complete" + (KDE_APPROXIMATE_STOP if use_kde_weighting else ""),
            }
        if report.next_action == "error":
            return {
                "system_command": "stop",
                "reason": str(report.diagnostics.get("message", "DKW evaluation error")),
            }
        return None

    def _stage_dataset(
        self, df_dataset: pd.DataFrame | None, state: DKWModeState
    ) -> tuple[pd.DataFrame | None, bool]:
        """Rows for the current stage, and whether the stage can be evaluated now.

        The stage uses the first ``schedule.size(stage)`` uniform (SMC) samples that have a
        usable value, in issue order; rows that are not SMC samples (exploration
        data, only kept without --dkw-pure-smc) are always included. When no more
        tasks can be issued, the last stage uses whatever samples are there.
        The schedule is ``evaluation.stopping_rules.StagewiseSchedule``, the same
        one ``DKWSequentialStagewise`` uses on the IID path.
        """
        dkw_dataset = self._select_dataset(df_dataset)
        if dkw_dataset is None or dkw_dataset.empty:
            return dkw_dataset, False
        is_smc = self._independent_mask(dkw_dataset)
        usable = is_smc & self._usable_mask(dkw_dataset)
        smc_rows = dkw_dataset[usable]
        # Issue order: the sample number when every sample has one (stable numbering),
        # else the loop number.
        order_column = (
            "sample_index"
            if "sample_index" in smc_rows.columns and smc_rows["sample_index"].notna().all() and not smc_rows.empty
            else "loop_num"
        )
        if order_column in smc_rows.columns:
            order = pd.to_numeric(smc_rows[order_column], errors="coerce")
            smc_rows = smc_rows.assign(_order=order).sort_values("_order", kind="stable").drop(columns="_order")
        size = self.schedule.size(state.stage)
        exhausted = state.dispatched_task_count >= self.config.max_samples
        if len(smc_rows) < size and not exhausted:
            return dkw_dataset, False
        selected = smc_rows.head(size)
        stage_dataset = pd.concat([dkw_dataset[~is_smc], selected]) if (~is_smc).any() else selected
        return stage_dataset, True

    def _usable_mask(self, df: pd.DataFrame) -> pd.Series:
        mask = pd.Series(True, index=df.index)
        if "status" in df.columns:
            mask &= df["status"].fillna("").astype(str).str.lower().eq("success")
        metrics = self.config.target_metrics if self.config.simultaneous else [self.config.target_metric]
        for metric in metrics:
            if metric not in df.columns:
                return pd.Series(False, index=df.index)
            values = pd.to_numeric(df[metric], errors="coerce")
            mask &= values.notna()
            if self.config.minimum_value is not None:
                mask &= values >= float(self.config.minimum_value)
        return mask

    def _handle_fixed(
        self,
        df_dataset: pd.DataFrame | None,
        *,
        state: DKWModeState,
        get_random_point: Callable[[int], dict[str, object]],
    ) -> dict[str, object]:
        if state.dispatched_task_count < self.config.max_samples:
            payload, state.random_index, state.dispatched_task_count = (
                self.issue_region_aware_random_task(
                    reason=(
                        f"SMC: Fixed Sampling "
                        f"({state.dispatched_task_count + 1}/{self.config.max_samples})"
                    ),
                    get_random_point=get_random_point,
                    random_index=state.random_index,
                    base_index=state.draw_base if state.draw_base is not None else self.max_loop_num(df_dataset),
                    dispatched_task_count=state.dispatched_task_count,
                )
            )
            return payload

        dkw_dataset = self._select_dataset(df_dataset)
        if self.config.simultaneous:
            summary = self.dkw_service.evaluate_request_multiple_summary(
                dkw_dataset,
                metrics=self.config.target_metrics,
                request=self._build_request(
                    metric=(
                        self.config.target_metrics[0]
                        if self.config.target_metrics
                        else self.config.target_metric
                    ),
                    confidence=1.0 - self.config.total_delta,
                    use_kde_weighting=False,
                    bounds=state.bounds,
                ),
            )
            self._annotate_guarantee_from_summary(
                summary, sequential=False, use_kde_weighting=False
            )
            self._append_history_from_summary(summary, state)
            if summary.get("next_action") == "stop":
                self._save_samples_from_summary(summary)
                return {
                    "system_command": "stop",
                    "reason": (
                        "Fixed Sampling + DKW Complete "
                        f"({len(summary.get('reports', {}))} metrics)"
                    ),
                }
        else:
            report = self.dkw_service.evaluate_request(
                dkw_dataset,
                self._build_request(
                    metric=self.config.target_metric,
                    confidence=1.0 - self.config.total_delta,
                    use_kde_weighting=False,
                    bounds=state.bounds,
                ),
            )
            self._annotate_guarantee(report, sequential=False, use_kde_weighting=False)
            self._append_history(report, state)
            if report.next_action == "stop":
                self._save_samples_from_report(report)
                return {
                    "system_command": "stop",
                    "reason": "Fixed Sampling + DKW Complete",
                }
        return {"system_command": "stop", "reason": "DKW evaluation failed"}

    def _build_request(
        self,
        *,
        metric: str,
        confidence: float,
        use_kde_weighting: bool,
        bounds: BoundsMap | None,
        stage_target_samples: int | None = None,
    ) -> StatisticalRequest:
        return StatisticalRequest(
            method="dkw",
            metric=metric,
            bounds=bounds,
            confidence=confidence,
            target_width=self.config.target_epsilon,
            options={
                "q": 0.05,
                "region": self.config.region,
                "region_vocabulary": self._region_vocabulary(),
                "use_kde_weighting": use_kde_weighting,
                "epsilon": self.config.target_epsilon,
                "stage_target_samples": stage_target_samples,
                "minimum_value": self.config.minimum_value,
            },
        )

    def _select_dataset(self, df_dataset: pd.DataFrame | None) -> pd.DataFrame | None:
        """The rows the evaluation may use.

        With an evaluation law: under --dkw-pure-smc only the independent draws from
        this law under the same conditions (a redelivered trial once); without it, the
        rows of the same conditions plus rows whose conditions were not recorded
        (``unknown``, earlier data), which the KDE reuse weights. Rows recorded under
        other conditions are left out. Without a law, the legacy reason marker.
        """
        if df_dataset is None:
            return None
        if self.config.evaluation_law is None:
            if not self.config.pure_smc:
                return df_dataset
            if "reason" not in df_dataset.columns:
                return pd.DataFrame()
            reason_series = df_dataset["reason"].fillna("").astype(str)
            return df_dataset[reason_series.str.contains("SMC", na=False)]
        selected, self._selection = select_for_evaluation(
            df_dataset, law=self.config.evaluation_law, signature=self.config.condition_signature,
            independent_only=self.config.pure_smc,
        )
        return selected

    def _independent_mask(self, df: pd.DataFrame) -> pd.Series:
        """Rows that are this run's kind of uniform sample (see DKWModeConfig.evaluation_law)."""
        if self.config.evaluation_law is None:
            return _smc_mask(df)
        return independent_mask(df, law=self.config.evaluation_law, signature=self.config.condition_signature)

    def _has_other_samples(self, filtered_df: object) -> bool:
        """Whether the evaluated rows include rows that are not this run's independent draws."""
        if self.config.evaluation_law is None:
            return _has_non_smc_samples(filtered_df)
        if not isinstance(filtered_df, pd.DataFrame) or filtered_df.empty:
            return False
        return not bool(self._independent_mask(filtered_df).all())

    def _region_vocabulary(self):
        """The region names the target declares (its region policy's ``vocabulary``)."""
        return getattr(self.region_policy, "vocabulary", None)

    def _build_region_filter_frame(self, point: Mapping[str, object]) -> pd.DataFrame:
        return self.region_policy.build_filter_frame(point)

    def _point_satisfies_region(self, point: Mapping[str, object]) -> bool:
        if self.config.region == "custom":
            return True
        try:
            filtered = filter_rows(
                self._build_region_filter_frame(point),
                region=self.config.region,
                vocabulary=self._region_vocabulary(),
            )
        except Exception:
            return False
        return filtered is not None and not filtered.empty

    def _annotate_guarantee(
        self,
        report: object,
        *,
        sequential: bool,
        use_kde_weighting: bool,
    ) -> None:
        """Record in the report whether the DKW guarantee applies, and say so once."""
        if not isinstance(report, StatisticalReport):
            return
        if report.diagnostics.get("status") != "success":
            return
        guarantee = classify_dkw_guarantee(
            sequential=sequential,
            use_kde_weighting=use_kde_weighting,
            mixed_samples=self._has_other_samples(report.diagnostics.get("filtered_df")),
        )
        report.diagnostics["guarantee"] = guarantee
        filtered_df = report.diagnostics.get("filtered_df")
        if self.config.evaluation_law is not None and isinstance(filtered_df, pd.DataFrame):
            # What the interval rests on: the rows used, by how they were acquired.
            report.diagnostics["acquisition"] = {
                **self._selection,
                "used_by_acquisition": acquisition_counts(filtered_df),
                "used_rows": int(report.diagnostics.get("raw_sample_count", len(filtered_df))),
            }
        if guarantee != DKW_GUARANTEE_DKW and not self._guarantee_notice_shown:
            self._guarantee_notice_shown = True
            print(_GUARANTEE_NOTICES.get(guarantee, f"[DKW] guarantee={guarantee}"), file=sys.stderr)

    def _annotate_guarantee_from_summary(
        self,
        summary: Mapping[str, object],
        *,
        sequential: bool,
        use_kde_weighting: bool,
    ) -> None:
        reports = summary.get("reports")
        if not isinstance(reports, Mapping):
            return
        for report in reports.values():
            self._annotate_guarantee(
                report, sequential=sequential, use_kde_weighting=use_kde_weighting
            )

    def _append_history(self, report: object, state: DKWModeState) -> None:
        if not isinstance(report, StatisticalReport):
            return
        if report.diagnostics.get("status") != "success":
            return
        if report.interval is None:
            return
        repository = self.statistical_history_repository
        if repository is None or not hasattr(repository, "append_dkw_record"):
            return
        repository.append_dkw_record(
            {
                "stage": state.stage,
                "task_count": state.dispatched_task_count,
                "metric": report.metric,
                "ess": report.sample_count,
                "estimate": report.estimate,
                "lower_bound": report.interval[0],
                "upper_bound": report.interval[1],
                "interval_width": report.interval_width,
                "target_epsilon": self.config.target_epsilon,
            }
        )

    def _append_history_from_summary(
        self,
        summary: Mapping[str, object],
        state: DKWModeState,
    ) -> None:
        reports = summary.get("reports")
        if not isinstance(reports, Mapping):
            return
        repository = self.statistical_history_repository
        if repository is None or not hasattr(repository, "append_dkw_records"):
            return
        history_records: list[dict[str, object]] = []
        for report in reports.values():
            if not isinstance(report, StatisticalReport):
                continue
            if report.diagnostics.get("status") != "success" or report.interval is None:
                continue
            history_records.append(
                {
                    "stage": state.stage,
                    "task_count": state.dispatched_task_count,
                    "metric": report.metric,
                    "ess": report.sample_count,
                    "estimate": report.estimate,
                    "lower_bound": report.interval[0],
                    "upper_bound": report.interval[1],
                    "interval_width": report.interval_width,
                    "target_epsilon": self.config.target_epsilon,
                }
            )
        if history_records:
            repository.append_dkw_records(history_records)

    def _save_samples_from_report(self, report: StatisticalReport) -> None:
        repository = self.statistical_samples_repository
        if repository is None:
            return
        filtered_df = report.diagnostics.get("filtered_df")
        if isinstance(filtered_df, pd.DataFrame):
            repository.save_dkw_samples(filtered_df)

    def _save_samples_from_summary(self, summary: Mapping[str, object]) -> None:
        reports = summary.get("reports")
        if not isinstance(reports, Mapping):
            return
        for report in reports.values():
            if not isinstance(report, StatisticalReport):
                continue
            filtered_df = report.diagnostics.get("filtered_df")
            if isinstance(filtered_df, pd.DataFrame) and not filtered_df.empty:
                repository = self.statistical_samples_repository
                if repository is not None:
                    repository.save_dkw_samples(filtered_df)
                return


def _smc_mask(df: pd.DataFrame) -> pd.Series:
    if "reason" not in df.columns:
        return pd.Series(False, index=df.index)
    return df["reason"].fillna("").astype(str).str.contains(SMC_REASON_MARKER, na=False)


def _has_non_smc_samples(filtered_df: object) -> bool:
    """Return True when evaluated rows include samples this mode did not draw uniformly.

    Rows are recognized as uniform samples by the same ``reason`` marker that
    ``--dkw-pure-smc`` filters on. Without a ``reason`` column the origin is
    unknown, so the rows are treated as mixed.
    """
    if not isinstance(filtered_df, pd.DataFrame) or filtered_df.empty:
        return False
    if "reason" not in filtered_df.columns:
        return True
    reasons = filtered_df["reason"].fillna("").astype(str)
    return not bool(reasons.str.contains(SMC_REASON_MARKER, regex=False).all())


__all__ = [
    "WAIT_COMMAND",
    "DKWModeConfig",
    "DKWModeRunner",
    "DKWModeState",
]
