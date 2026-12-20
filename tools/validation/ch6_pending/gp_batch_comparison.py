"""Compare the production GP update schedules with a deterministic worker clock."""

from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
from contextlib import redirect_stdout
import gzip
from hashlib import sha256
import heapq
from importlib.metadata import version
import io
import json
from pathlib import Path
import platform
import tempfile

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from orchestration.exploration.batch import BatchExplorationStrategy
from orchestration.orchestrator import Orchestrator, OrchestratorConfig
from runtime.cluster.ray_queue import TaskQueue
from targets.known_region.regions import inside
from tools.validation.ch6_pending.gp_checks import FEATURES, METRIC, _fit, region_metrics


INITIAL = 10
BUDGET = 100
WORKERS = 4
DURATIONS = ("equal", "independent", "danger_slow")
MODES = ("available", "batch")
REGIONS = ("circle", "halfplane")
FIELDS = ("case_id", "loop_num", *FEATURES, METRIC)


class SimulatedWorkers:
    def __init__(self, case_kind, duration, delays, initial_rows):
        self.case_kind = case_kind
        self.duration = duration
        self.delays = delays
        self.rows = list(initial_rows)
        self.now = 0
        self.queue = TaskQueue(time_func=lambda: self.now)
        self.active = []
        self.trials = []
        self.fits = []
        self.finished_at = 0
        self.wait_before_last_start = 0
        self.idle_since_start = 0

    def load_dataset(self):
        return pd.DataFrame.from_records(self.rows, columns=FIELDS)

    def advance(self, interval):
        assert interval == 1, "Clock and coordinator must use the same unit"
        if not self.queue.stop_signal:
            self._start_available_tasks()
        if len(self.trials) < BUDGET - INITIAL:
            self.wait_before_last_start += WORKERS - len(self.active)
        self.idle_since_start += WORKERS - len(self.active)
        self.now += 1
        while self.active and self.active[0][0] <= self.now:
            end, index, row = heapq.heappop(self.active)
            self.rows.append(row)
            assert self.queue.report_completion(index, "success")
            self.finished_at = end

    def _start_available_tasks(self):
        while len(self.active) < WORKERS:
            task = self.queue.get_next_task()
            if task is None:
                return
            index = task["global_loop_num"]
            point = [task[name] for name in FEATURES]
            label = int(inside(self.case_kind, *point))
            service = 1
            if self.duration == "independent":
                service = self.delays[index - 1]
            elif self.duration == "danger_slow" and label:
                service = 4
            end = self.now + service
            case_meta = task.get("case_meta", {})
            record = {
                "trial": index, "point": point, "label": label, "reason": task["reason"],
                "start": self.now, "end": end, "batch": case_meta.get("gp_batch"),
            }
            self.trials.append(record)
            row = (task["case_id"], index, *point, label)
            heapq.heappush(self.active, (end, index, row))


class ObservedOrchestrator(Orchestrator):
    def __init__(self, workers):
        super().__init__(queue=workers.queue, sleeper=workers.advance, time_func=lambda: workers.now)
        self.workers = workers

    def _build_dataset_repository(self, config):
        return self.workers

    def _build_strategy(self, config):
        strategy = super()._build_strategy(config)
        gp = strategy.strategist if isinstance(strategy, BatchExplorationStrategy) else strategy
        gp.MARGIN_MAX_UNCERTAINTY = 0.0
        train = gp._train_boundary_model

        def record_fit(dataset, target):
            active = sorted((index, row[-1]) for _, index, row in self.workers.active)
            trained = train(dataset, target)
            self.workers.fits.append({
                "time": self.workers.now, "first_trial": gp.dispatched_task_count + 1,
                "training_trials": dataset["loop_num"].tolist(), "active_trials": active,
                "trained": trained,
            })
            return trained

        gp._train_boundary_model = record_fit
        return strategy


def initial_dataset(case_kind, seed):
    # Compute the actual initial-design points once and give the same history to both modes.
    from orchestration.exploration.active_learning import INPUT_STREAM, derive_seed

    rows = []
    for index in range(INITIAL):
        generator = np.random.default_rng(derive_seed(seed, index, INPUT_STREAM))
        point = generator.uniform(-1.0, 1.0, size=2).tolist()
        rows.append((f"{case_kind}_strategy_{index + 1}", index + 1, *point, int(inside(case_kind, *point))))
    return rows


def simulate(case_kind, duration, seed, mode, rows, delays):
    workers = SimulatedWorkers(case_kind, duration, delays, rows)
    with tempfile.TemporaryDirectory(prefix="gp-parallel-ch6-") as temp:
        directory = Path(temp)
        dataset = directory / "dataset.csv"
        workers.load_dataset().to_csv(dataset, index=False)
        config = OrchestratorConfig(
            target="known_region", case_kind=case_kind, config_module="targets.known_region.settings",
            run_inline_worker=False, gp_batch_update=mode == "batch", sampling_seed=seed,
            cache_size=WORKERS, worker_count=WORKERS, max_samples=BUDGET - INITIAL,
            max_strategy_cases=BUDGET - INITIAL, queue_low_water=0, queue_high_water=WORKERS,
            poll_interval_sec=1, output=str(directory / "records.jsonl"), dataset_csv=str(dataset),
        )
        with redirect_stdout(io.StringIO()):
            state = ObservedOrchestrator(workers).run(config)
    trials = workers.trials
    assert state["last_loop_num"] == INITIAL and state["enqueued"] == BUDGET - INITIAL
    assert state["completed_count"] == BUDGET and not state["abandoned_cases"] and not workers.active
    assert [trial["trial"] for trial in trials] == list(range(INITIAL + 1, BUDGET + 1))
    assert workers.idle_since_start == WORKERS * workers.finished_at - sum(t["end"] - t["start"] for t in trials)
    if mode == "batch":
        assert all(not fit["active_trials"] for fit in workers.fits)
        batch_ends = {}
        for trial in trials:
            previous_end = batch_ends.get(trial["batch"] - 1, 0)
            assert trial["start"] >= previous_end
            batch_ends[trial["batch"]] = max(batch_ends.get(trial["batch"], 0), trial["end"])
    frame = workers.load_dataset().sort_values("loop_num")
    known = {row[1]: row[-1] for row in workers.rows}
    record = {
        "case_kind": case_kind, "duration": duration, "seed": seed, "mode": mode,
        "used_samples": len(frame), "stop_reason": state["stop_reason"],
        "discovered": bool(frame[METRIC].any()), "danger_samples": int(frame[METRIC].sum()),
        "makespan": workers.finished_at, "idle_worker_time": workers.idle_since_start,
        "wait_before_last_start": workers.wait_before_last_start, "fit_count": len(workers.fits),
        "fits_with_pending": sum(bool(fit["active_trials"]) for fit in workers.fits),
        "fits_with_pending_danger": sum(any(label for _, label in fit["active_trials"]) for fit in workers.fits),
    }
    trace = {**record, "initial": rows, "trials": trials, "fits": workers.fits}
    metrics = {"boundary_missing": True, "iou": None, "mean_boundary_distance": None}
    metrics.update(region_metrics(case_kind, _fit(frame), 201))
    record.update(metrics)
    for fit in workers.fits:
        assert set(fit["training_trials"]).isdisjoint(index for index, _ in fit["active_trials"])
        assert len(fit["training_trials"]) >= INITIAL
        fit["training_labels"] = [known[index] for index in fit["training_trials"]]
    return record, trace


def compare(pair):
    case_kind, duration, seed = pair
    rows = initial_dataset(case_kind, seed)
    generator = np.random.default_rng([20261204, seed])
    delays = generator.choice([1, 4], size=BUDGET).tolist()
    with threadpool_limits(limits=1):
        available, available_trace = simulate(case_kind, duration, seed, "available", rows, delays)
        batch, batch_trace = simulate(case_kind, duration, seed, "batch", rows, delays)
    available_points = np.asarray([trial["point"] for trial in available_trace["trials"]])
    batch_points = np.asarray([trial["point"] for trial in batch_trace["trials"]])
    differs = np.flatnonzero(np.any(np.abs(available_points - batch_points) > 1e-12, axis=1))
    result = {
        "case_kind": case_kind, "duration": duration, "seed": seed,
        "different_slots": int(differs.size),
        "first_different_trial": int(differs[0]) + INITIAL + 1 if differs.size else None,
    }
    return result, (available, batch), (available_trace, batch_trace)


def summarize(records, matches):
    rows = []
    for keys, group in matches.groupby(["case_kind", "duration"], sort=False):
        region, duration = keys
        base = {"case_kind": region, "duration": duration, "pairs": len(group)}
        base["pairs_with_changed_points"] = int(group["different_slots"].gt(0).sum())
        base["mean_different_slots"] = float(group["different_slots"].mean())
        base["median_first_different_trial"] = float(group["first_different_trial"].dropna().median())
        pair = records[(records["case_kind"] == region) & (records["duration"] == duration)]
        for mode, cases in pair.groupby("mode", sort=False):
            base[f"{mode}_discoveries"] = int(cases["discovered"].sum())
            base[f"{mode}_models"] = int((~cases["model_missing"]).sum())
            base[f"{mode}_boundaries"] = int(cases["boundary_missing"].eq(False).sum())
            for metric in ("makespan", "idle_worker_time", "wait_before_last_start", "iou", "mean_boundary_distance",
                           "fits_with_pending", "fits_with_pending_danger", "danger_samples"):
                base[f"{mode}_{metric}"] = float(cases[metric].mean())
        for metric in ("iou", "mean_boundary_distance", "makespan", "wait_before_last_start", "idle_worker_time"):
            wide = pair.pivot(index="seed", columns="mode", values=metric).dropna(subset=list(MODES))
            diff = wide["batch"] - wide["available"]
            base[f"{metric}_paired_n"] = len(diff)
            base[f"{metric}_paired_mean_change"] = float(diff.mean())
            base[f"{metric}_paired_positive"] = int(diff.gt(1e-12).sum())
            base[f"{metric}_paired_negative"] = int(diff.lt(-1e-12).sum())
        rows.append(base)
    return pd.DataFrame(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--replications", type=int, default=100)
    parser.add_argument("--seed-start", type=int, default=42000)
    parser.add_argument("--jobs", type=int, default=8)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    jobs = [(region, duration, seed) for region in REGIONS for duration in DURATIONS
            for seed in range(args.seed_start, args.seed_start + args.replications)]
    root = Path(__file__).resolve().parents[3]
    sources = [
        "orchestration/orchestrator.py", "orchestration/exploration/batch.py",
        "orchestration/exploration/active_learning.py", "orchestration/exploration/builder.py",
        "runtime/cluster/ray_queue.py", "evaluation/gp_boundary.py",
        "targets/known_region/settings.py", "targets/known_region/regions.py",
        "tools/validation/ch6_pending/gp_checks.py", str(Path(__file__).resolve().relative_to(root).as_posix()),
    ]
    (args.output / "manifest.json").write_text(json.dumps({
        "python": platform.python_version(), "numpy": np.__version__, "pandas": pd.__version__,
        "scipy": version("scipy"), "scikit_learn": version("scikit-learn"),
        "jobs": args.jobs, "replications": args.replications, "seed_start": args.seed_start,
        "initial": INITIAL, "budget": BUDGET, "workers": WORKERS, "grid_size": 201,
        "duration_conditions": list(DURATIONS), "regions": list(REGIONS),
        "water_marks": [0, WORKERS], "clock_step": 1, "early_stop_uncertainty": 0,
        "duration_seed_namespace": 20261204, "selection_equality_tolerance": 1e-12,
        "source_hashes_sha256": {name: sha256((root / name).read_bytes()).hexdigest() for name in sources},
    }, indent=2) + "\n", encoding="utf-8")
    match_rows, run_rows = [], []
    with gzip.open(args.output / "trace.jsonl.gz", "wt", encoding="utf-8") as output:
        with ProcessPoolExecutor(max_workers=args.jobs) as pool:
            for index, (match, runs, traces) in enumerate(pool.map(compare, jobs), start=1):
                match_rows.append(match)
                run_rows.extend(runs)
                for trace in traces:
                    output.write(json.dumps(trace, allow_nan=False, separators=(",", ":")) + "\n")
                if index % min(args.replications, 20) == 0 or index == len(jobs):
                    print(f"{index}/{len(jobs)} completed pairs", flush=True)
    matches, records = pd.DataFrame(match_rows), pd.DataFrame(run_rows)
    matches.to_csv(args.output / "paired_runs.csv", index=False)
    records.to_csv(args.output / "runs.csv", index=False)
    summarize(records, matches).to_csv(args.output / "summary.csv", index=False)


if __name__ == "__main__":
    main()
