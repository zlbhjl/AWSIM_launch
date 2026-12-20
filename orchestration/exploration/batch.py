"""Select each GP batch from a fixed set of settled observations."""

from __future__ import annotations

from collections import deque
import json
import time
from typing import Mapping

import pandas as pd

from contracts.execution import TestCase
from orchestration.exploration.active_learning import ActiveLearningStrategist
from orchestration.final_report import FinalReport


class BatchExplorationStrategy:
    def __init__(self, strategist: ActiveLearningStrategist, *, max_strategy_cases: int | None):
        self.strategist = strategist
        self.batch_size = strategist.CACHE_SIZE
        self.limit = strategist.max_samples
        if max_strategy_cases is not None:
            self.limit = min(self.limit, max_strategy_cases)
        self.waiting_for_result = False
        self.stop_reason = ""
        self._started_at = time.monotonic()
        self._issued = 0
        self._batch_number = 0
        self._ready: deque[TestCase] = deque()
        self._batch: dict[str, int] = {}
        self._results: Mapping[str, int | None] = {}
        self._dataset = strategist.dataset_repository.load_dataset()
        if self._dataset is None:
            self._dataset = pd.DataFrame()
        elif "loop_num" in self._dataset:
            self._dataset = self._dataset.sort_values(
                "loop_num", kind="stable", key=lambda column: pd.to_numeric(column, errors="coerce")
            )
            self.strategist._sync_dispatched_task_count(self._dataset)

    @property
    def latest_final_report(self) -> FinalReport | None:
        return self.strategist.latest_final_report

    def set_batch_results(self, results: Mapping[str, int | None]) -> None:
        self._results = results

    def next_test_case(self) -> TestCase | None:
        if self._ready:
            return self._ready.popleft()

        self.waiting_for_result = any(case_id not in self._results for case_id in self._batch)
        if self.waiting_for_result:
            return None
        if self._batch:
            self._settle_batch()
        if self.stop_reason or self._issued >= self.limit:
            self.stop_reason = self.stop_reason or "GP exploration trial budget reached"
            return None

        self._batch_number += 1
        batch_size = min(self.batch_size, self.limit - self._issued)
        initial_trials_left = self.strategist.INITIAL_EXPLORATION_LIMIT - self.strategist.dispatched_task_count
        if self.strategist.current_phase == "STEP1" and initial_trials_left > 0:
            batch_size = min(batch_size, initial_trials_left)
        for _ in range(batch_size):
            case = self.strategist.next_test_case(dataset=self._dataset)
            if case is None:
                report = self.latest_final_report
                self.stop_reason = report.reason if report else "GP exploration stopped"
                break
            trial = self.strategist.dispatched_task_count
            self._batch[case.case_id] = trial
            case.meta.update(gp_batch=self._batch_number, gp_trial=trial)
            self._ready.append(case)
        self._issued += len(self._ready)
        if not self._ready:
            return None
        self._log("selected", case_ids=list(self._batch), phase=self.strategist.current_phase)
        return self._ready.popleft()

    def _settle_batch(self) -> None:
        completed = {
            case_id: loop_num for case_id in self._batch
            if (loop_num := self._results[case_id]) is not None
        }
        observed: dict[str, int] = {}
        if completed:
            rows = self.strategist.dataset_repository.load_dataset()
            if rows is None or not {"case_id", "loop_num"}.issubset(rows.columns):
                raise RuntimeError("GP batch completions are missing from the dataset")
            rows = rows.loc[rows["case_id"].isin(completed)].copy()
            # A timed-out attempt may write a late row. Use only the attempt
            # whose completion the queue accepted for each issued case.
            rows = rows.loc[pd.to_numeric(rows["loop_num"], errors="coerce") == rows["case_id"].map(completed)]
            if rows["case_id"].duplicated().any() or set(rows["case_id"]) != completed.keys():
                raise RuntimeError("Expected one dataset row for each accepted GP completion")
            # Queue loop numbers include retries. Training order is defined by
            # the original trial numbers so retry timing cannot change it.
            rows["loop_num"] = rows["case_id"].map(self._batch)
            rows = rows.sort_values("loop_num", kind="stable")
            labels = rows.columns.intersection(self.strategist.target_priorities, sort=False)
            rows[labels] = rows[labels].apply(pd.to_numeric, errors="coerce")
            rows = rows.loc[rows[labels].isin([0, 1]).any(axis=1)]
            observed = {case_id: completed[case_id] for case_id in rows["case_id"]}
            if not rows.empty:
                self._dataset = pd.concat([self._dataset, rows], ignore_index=True)
        self._log(
            "settled",
            observed_attempts=observed,
            missing_case_ids=[case_id for case_id in self._batch if case_id not in observed],
            total_observations=len(self._dataset),
        )
        self._batch.clear()

    def _log(self, event: str, **details: object) -> None:
        record = {
            "batch": self._batch_number,
            "event": event,
            "timestamp": time.time(),
            "elapsed_seconds": time.monotonic() - self._started_at,
            **details,
        }
        print("[GP batch] " + json.dumps(record), flush=True)
