"""Run every pending chapter-6 validation in one go (or a short pilot to estimate the cost).

    python3 -m tools.validation.ch6_pending.run --pilot 3 --workers 30 --output-dir artifacts/ch6_pilot
    python3 -m tools.validation.ch6_pending.run --workers 30 --output-dir artifacts/ch6_pending_20261118

Every finished repetition is appended to ``runs.jsonl`` at once; running the
same command again skips the repetitions already there (resume). At the end the
independent calculations, per-item summaries and the P1 tables are written.
"""

from __future__ import annotations

import os

for _variable in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_variable, "1")

import argparse
import json
import math
import subprocess
import sys
import time
from collections import defaultdict
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import pandas as pd

from tools.validation.ch6_pending import dkw_checks, ft4d_checks, gp_checks, importance_checks, p1_aggregate
from tools.validation.coverage_experiment import SCENARIOS as COVERAGE_SCENARIOS
from tools.validation.coverage_experiment import clopper_pearson, run_cdf_band_once

CDF_SCENARIOS = {s.name: s for s in COVERAGE_SCENARIOS if s.engine == "cdf_band"}

# item -> (conditions, repetitions, seed base). Seeds: base + 100_000 * condition index + repetition.
ITEMS: dict[str, tuple[list[str], int, int]] = {
    "FT-2": (list(ft4d_checks.FT2_CONDITIONS), 2000, 30_000_000),
    "IS-2-SNIS": (["snis_n1000"], 2000, 31_000_000),
    "IS-4": ([f"is4_p{p}" for p in importance_checks.IS4_P], 2000, 32_000_000),
    "IS-4-WIDTH": (["is4w_p0.01_q0.1_w0.01"], 2000, 33_000_000),
    "GP-1": ([f"gp1_{k}_B{b}" for k in ("halfplane", "circle") for b in (100, 200)], 100, 34_000_000),
    "MC-2-CDF-BAND": (list(CDF_SCENARIOS), 2000, 35_000_000),
    "DKW-QUANTILES": (list(dkw_checks.CONDITIONS), 2000, 36_000_000),
}


def _run(task: tuple[str, str, int]) -> dict[str, object]:
    item, condition, seed = task
    start = time.perf_counter()
    if item == "FT-2":
        row = ft4d_checks.run_ft2_once(condition, seed)
    elif item == "IS-2-SNIS":
        row = importance_checks.run_snis_once(condition, seed)
    elif item == "IS-4":
        row = importance_checks.run_is4_once(condition, seed)
    elif item == "IS-4-WIDTH":
        row = importance_checks.run_is4w_once(condition, seed)
    elif item == "GP-1":
        row = gp_checks.run_gp1_once(condition, seed)
    elif item == "MC-2-CDF-BAND":
        row = {"condition": condition, "seed": seed, **run_cdf_band_once(CDF_SCENARIOS[condition], seed, Path("."))}
    elif item == "DKW-QUANTILES":
        row = dkw_checks.run_dkw_quantile_once(condition, seed)
    else:
        raise ValueError(item)
    return {"item": item, **row, "condition": condition, "seed": seed, "seconds": time.perf_counter() - start}


def tasks_for(items: list[str], reps_override: int | None) -> list[tuple[str, str, int]]:
    tasks = []
    for item in items:
        conditions, reps, base = ITEMS[item]
        for index, condition in enumerate(conditions):
            for rep in range(reps_override or reps):
                tasks.append((item, condition, base + 100_000 * index + rep))
    return tasks


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True,
                          cwd=Path(__file__).resolve().parents[3]).stdout.strip()


def _ci(successes: int, trials: int) -> list[float]:
    return list(clopper_pearson(successes, trials)) if trials else [math.nan, math.nan]


def _rate(series: pd.Series) -> dict[str, object]:
    values = series.dropna().astype(bool)
    return {"rate": float(values.mean()) if len(values) else None, "ci95": _ci(int(values.sum()), len(values)),
            "n": int(len(values))}


def _q(series: pd.Series) -> dict[str, float] | None:
    values = pd.to_numeric(series, errors="coerce").dropna()
    if values.empty:
        return None
    return {"mean": float(values.mean()), "median": float(values.median()), "q05": float(values.quantile(0.05)),
            "q95": float(values.quantile(0.95)), "max": float(values.max())}


def summarize(frame: pd.DataFrame, references: dict[str, object]) -> dict[str, object]:
    out: dict[str, object] = {}
    for (item, condition), rows in frame.groupby(["item", "condition"], sort=False):
        entry: dict[str, object] = {"reps": int(len(rows)), "seconds_per_rep": _q(rows["seconds"])}
        if item == "FT-2":
            rates = ft4d_checks.FT2_CONDITIONS[condition]
            exact = references["FT-2"]["exact_pass_probability"]
            for index, rate in enumerate(rates):
                entry[f"event{index + 1}_pass"] = {**_rate(rows[f"event{index + 1}_passed"]),
                                                   "exact": exact.get(f"{rate}")}
            entry["any_false_pass"] = _rate(rows["any_false_pass"])
            entry["all_passed"] = _rate(rows["all_passed"])
            if "top_confidence" in rows:
                entry["top_confidence"] = _q(rows["top_confidence"])
        elif item == "IS-2-SNIS":
            exact = references["IS-2-SNIS"]["by_n"]["1000"]
            errors = pd.to_numeric(rows["estimate"]) - importance_checks.SNIS["p"]
            entry.update({"coverage_all": _rate(rows["covered"]), "exact_coverage_all": exact["exact_coverage_all"],
                          "coverage_given_interval": _rate(rows.loc[rows["has_interval"].astype(bool), "covered"]),
                          "exact_coverage_given_interval": exact["exact_coverage_given_interval"],
                          "no_interval_rate": float(1.0 - rows["has_interval"].astype(bool).mean()),
                          "bias": float(errors.mean()), "exact_bias": exact["exact_bias"],
                          "rmse": float(np.sqrt((errors**2).mean())), "exact_rmse": exact["exact_rmse"]})
        elif item == "IS-4":
            p = float(condition.split("_p", 1)[1])
            entry.update({"outcomes": rows["outcome"].value_counts().to_dict(),
                          "sample_count": _q(rows["sample_count"]),
                          "covered_at_stop": _rate(rows["covered_at_stop"]),
                          "any_look_noncovered": _rate(rows["any_look_noncovered"]),
                          "exact": references["IS-4"][str(p)]})
        elif item == "IS-4-WIDTH":
            stopped = rows[rows["stopped_by_rule"].astype(bool)]
            entry.update({"coverage_at_stop": _rate(rows["covered"]), "sample_count": _q(rows["sample_count"]),
                          "stopped_by_rule_rate": float(rows["stopped_by_rule"].astype(bool).mean()),
                          "width_reached_rate": float((pd.to_numeric(stopped["width"]) <= 0.01 + 1e-12).mean())
                          if len(stopped) else None,
                          "no_interval_at_end_rate": float(rows["lower"].isna().mean()),
                          "computation_match_rate": float(rows["computation_match"].astype(bool).mean()),
                          "bias": float((pd.to_numeric(rows["estimate"]) - importance_checks.IS4W["p"]).mean())})
        elif item == "GP-1":
            entry.update({"used_samples": _q(rows["used_samples"]),
                          "stopped_before_budget_rate": float(rows["stopped_before_budget"].astype(bool).mean())})
            for design in ("gp", "uniform"):
                discovered = rows[f"{design}_discovered"].astype(bool)
                entry[design] = {
                    "discovery_rate": _rate(discovered),
                    "first_discovery": _q(rows.loc[discovered, f"{design}_first_discovery"]),
                    "undiscovered_runs": int((~discovered).sum()),
                    "model_missing_rate": float(rows[f"{design}_g201_model_missing"].astype(bool).mean()),
                    **{f"g{size}_{metric}": _q(rows.get(f"{design}_g{size}_{metric}", pd.Series(dtype=float)))
                       for size in gp_checks.GRIDS for metric in ("miss_rate", "iou", "mean_boundary_distance")},
                    "boundary_missing_rate": float(rows.get(f"{design}_g201_boundary_missing",
                                                            pd.Series(dtype=float)).fillna(True).astype(bool).mean()),
                }
        elif item == "MC-2-CDF-BAND":
            entry.update({"band_contains_true_cdf": _rate(rows["band_inside"]),
                          "computation_match_rate": float(rows["computation_match"].astype(bool).mean()),
                          "epsilon": float(rows["epsilon"].iloc[0]), "epsilon_expected": float(rows["epsilon_expected"].iloc[0]),
                          "ks_statistic": _q(rows["ks_statistic"])})
        elif item == "DKW-QUANTILES":
            entry.update({"coverage": _rate(rows["covered"]), "finite_interval_rate": float(rows["finite_interval"].astype(bool).mean()),
                          "width": _q(rows["width"]), "sample_count": _q(rows["sample_count"]),
                          "reached_cap_rate": float(rows["reached_cap"].astype(bool).mean()),
                          "bias": float((pd.to_numeric(rows["estimate"]) - rows["truth"].astype(float)).mean())})
        out.setdefault(item, {})[condition] = entry
    return out


def references_for(items: list[str]) -> dict[str, object]:
    refs: dict[str, object] = {"FT-1": ft4d_checks.run_ft1()}
    if "FT-2" in items:
        refs["FT-2"] = ft4d_checks.ft2_reference()
    if "IS-2-SNIS" in items:
        refs["IS-2-SNIS"] = importance_checks.snis_reference()
    if "IS-4" in items:
        refs["IS-4"] = {str(p): importance_checks.is4_reference(p) for p in importance_checks.IS4_P}
    return refs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--items", nargs="*", default=list(ITEMS), choices=list(ITEMS))
    parser.add_argument("--pilot", type=int, default=None, help="Repetitions per condition for a cost estimate")
    parser.add_argument("--workers", type=int, default=os.cpu_count())
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    out = args.output_dir
    out.mkdir(parents=True, exist_ok=True)
    manifest = {"commit": _git("rev-parse", "HEAD"), "worktree_status": _git("status", "--short"),
                "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "argv": sys.argv, "pilot": args.pilot,
                "workers": args.workers, "items": {k: {"conditions": v[0], "reps": v[1], "seed_base": v[2]}
                                                   for k, v in ITEMS.items() if k in args.items}}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    raw = out / "runs.jsonl"
    done = set()
    if raw.exists():
        for line in raw.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            done.add((row["item"], row["condition"], int(row["seed"])))
    tasks = [task for task in tasks_for(args.items, args.pilot) if task not in done]
    # Long tasks first, so that the pool is not left waiting for them at the end.
    order = {"IS-4": 0, "GP-1": 1, "IS-2-SNIS": 2, "DKW-QUANTILES": 3, "MC-2-CDF-BAND": 4, "IS-4-WIDTH": 5, "FT-2": 6}
    tasks.sort(key=lambda task: order[task[0]])
    print(f"{len(done)} repetitions already done; {len(tasks)} to run on {args.workers} workers", flush=True)
    started = time.time()
    with Pool(processes=args.workers) as pool, raw.open("a", encoding="utf-8") as sink:
        for count, row in enumerate(pool.imap_unordered(_run, tasks, chunksize=1), start=1):
            sink.write(json.dumps(row, default=str) + "\n")
            sink.flush()
            if count % 200 == 0 or count == len(tasks):
                print(f"  {count}/{len(tasks)} done, {time.time() - started:.0f} s", flush=True)
    frame = pd.DataFrame([json.loads(line) for line in raw.read_text(encoding="utf-8").splitlines()])
    if args.pilot:
        estimate = {}
        total_cpu = 0.0
        for (item, condition), rows in frame.groupby(["item", "condition"], sort=False):
            reps = ITEMS[item][1]
            per = float(rows["seconds"].mean())
            estimate[f"{item} {condition}"] = {"pilot_reps": int(len(rows)), "mean_seconds": per,
                                              "max_seconds": float(rows["seconds"].max()), "full_reps": reps,
                                              "full_cpu_hours": per * reps / 3600}
            total_cpu += per * reps
        result = {"total_cpu_hours": total_cpu / 3600, "per_condition": estimate}
        for workers in (8, 16, 30, 60, 120):
            result[f"wall_hours_with_{workers}_workers"] = total_cpu / 3600 / workers
        (out / "cost_estimate.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(result, indent=2))
        return 0
    references = references_for(args.items)
    (out / "independent_checks.json").write_text(json.dumps(references, indent=2, default=str) + "\n", encoding="utf-8")
    (out / "summary.json").write_text(json.dumps(summarize(frame, references), indent=2, default=str) + "\n",
                                      encoding="utf-8")
    (out / "p1_tables.json").write_text(json.dumps(p1_aggregate.p1_tables(), indent=2, default=str) + "\n",
                                        encoding="utf-8")
    for item, rows in frame.groupby("item"):
        rows.dropna(axis=1, how="all").to_csv(out / f"runs_{item}.csv", index=False)
    manifest["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"written to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
