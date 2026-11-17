"""Learning curve, boundary stability and sample placement of exploration and uniform runs (paper plan E2).

Extends ``compare_boundary_estimates`` (one budget) to a range of budgets, with every
model judged on one fixed test set: the valid uniform samples after ``--test-after``
(E1 samples 1,001 .. by default). For each run and each budget ``n`` the boundary is
fitted on the first ``n`` issued trials, with the same function and training rules the
exploration uses, and the tool writes:

- ``learning_curve.csv``: accuracy on the whole test set, on its near-boundary part and
  on the rest; the flip rate against the fit ``--budget-step`` trials earlier (share of
  fixed uniform reference points whose state changed between "no collision" (mean < 0.4)
  and "collision" (mean > 0.6), the hysteresis the exploration's own stability check
  uses); and the share of reference points in between
- ``sample_placement.csv``: where the first ``--placement-budget`` trials of each run
  landed (near the boundary, collision share, near misses, the dx0 > 20 m share, the
  ego >= 37.5 km/h share, the jama_safe share)
- ``near_boundary_mcnemar.json``: at ``--placement-budget``, accuracy on the near-boundary
  test points with its Clopper-Pearson interval, and exact McNemar tests of each run
  against the uniform run on all test points and on the near-boundary ones

"Near the boundary" is decided by a reference model fitted on the test set itself
(mean between 0.1 and 0.9). It uses the test labels, so the near-boundary figures are
descriptive and carry no guarantee.

    python3 -m tools.analysis.analyze_exploration_learning_curve \\
        --uniform-csv /home/passd/simulation_traces_paper171/e1/uturn_dataset.csv \\
        --exploration-csv e2g_1=/home/passd/simulation_traces_paper171/e2g_seed1/uturn_dataset.csv \\
        --exploration-csv e2g_2=/home/passd/simulation_traces_paper171/e2g_seed2/uturn_dataset.csv \\
        --exploration-csv e2g_3=/home/passd/simulation_traces_paper171/e2g_seed3/uturn_dataset.csv \\
        --output-dir /home/passd/simulation_traces_paper171/e2g_compare/analysis
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Mapping, Sequence

import numpy as np
import pandas as pd

from scenario_specs.uturn import PARAM_RANGES
from tools.analysis.compare_boundary_estimates import (
    FEATURES,
    TARGET,
    _valid,
    clopper_pearson,
    exploration_budget,
    fit,
    mcnemar,
)

UNIFORM = "uniform"
STABILITY_HYSTERESIS = (0.4, 0.6)
NEAR_BOUNDARY_BAND = (0.1, 0.9)
NEAR_MISS_TTC = 1.5


def _mean(model, points: np.ndarray) -> np.ndarray:
    mean, _std = model.predict_uncertainty(points)
    return np.asarray(mean, dtype=float)


def _states(mean: np.ndarray) -> np.ndarray:
    states = np.full(mean.shape, -1)
    states[mean < STABILITY_HYSTERESIS[0]] = 0
    states[mean > STABILITY_HYSTERESIS[1]] = 1
    return states


def first_trials(name: str, frame: pd.DataFrame, budget: int) -> pd.DataFrame:
    """The first ``budget`` issued trials: by ``sample_index`` for the uniform run, by ``loop_num`` otherwise."""
    if name == UNIFORM:
        return frame[pd.to_numeric(frame["sample_index"], errors="coerce") <= budget]
    return exploration_budget(frame, budget)


def holdout_set(uniform: pd.DataFrame, after: int) -> pd.DataFrame:
    index = pd.to_numeric(uniform["sample_index"], errors="coerce")
    test = _valid(uniform[index > after]).drop_duplicates(subset="sample_index", keep="last")
    if test.empty:
        raise ValueError(f"no valid uniform samples after sample {after} (the test set is empty)")
    return test


def reference_points(ranges: Mapping[str, tuple[float, float]], count: int, seed: int) -> np.ndarray:
    low = np.array([ranges[name][0] for name in FEATURES], dtype=float)
    high = np.array([ranges[name][1] for name in FEATURES], dtype=float)
    return low + np.random.default_rng(seed).random((count, len(FEATURES))) * (high - low)


def learning_curve(runs: Mapping[str, pd.DataFrame], test: pd.DataFrame, near: np.ndarray,
                   reference: np.ndarray, budgets: Sequence[int]) -> tuple[pd.DataFrame, dict[str, np.ndarray]]:
    """One row per run and budget; also each run's per-test-point correctness at the last budget."""
    x_test = test[list(FEATURES)].to_numpy(dtype=float)
    truth = pd.to_numeric(test[TARGET]).to_numpy(dtype=int)
    rows: list[dict[str, object]] = []
    final_correct: dict[str, np.ndarray] = {}
    for name, frame in runs.items():
        previous: np.ndarray | None = None
        for budget in budgets:
            trials = first_trials(name, frame, budget)
            row: dict[str, object] = {"run": name, "budget": budget, "issued_trials": int(len(trials)),
                                      "valid_training_rows": int(len(_valid(trials)))}
            model = fit(trials)
            if model is None:
                rows.append({**row, "fitted": False})
                previous = None
                continue
            correct = (_mean(model, x_test) > 0.5).astype(int) == truth
            states = _states(_mean(model, reference))
            flip = None if previous is None else float(np.mean(
                ((previous == 0) & (states == 1)) | ((previous == 1) & (states == 0))))
            previous = states
            rows.append({**row, "fitted": True,
                         "accuracy": float(correct.mean()),
                         "accuracy_near_boundary": float(correct[near].mean()) if near.any() else float("nan"),
                         "accuracy_elsewhere": float(correct[~near].mean()) if (~near).any() else float("nan"),
                         "flip_rate_vs_previous_budget": flip,
                         "undecided_share": float(np.mean(states == -1))})
            if budget == budgets[-1]:
                final_correct[name] = correct
    return pd.DataFrame(rows), final_correct


def sample_placement(runs: Mapping[str, pd.DataFrame], reference_model, budget: int) -> pd.DataFrame:
    rows = []
    for name, frame in runs.items():
        trials = _valid(first_trials(name, frame, budget))
        points = trials[list(FEATURES)].to_numpy(dtype=float)
        mean = _mean(reference_model, points)
        collision = pd.to_numeric(trials[TARGET])
        ttc = pd.to_numeric(trials.get("min_ttc", pd.Series(np.nan, index=trials.index)), errors="coerce")
        margin = pd.to_numeric(trials.get("theory_margin_a_human", pd.Series(np.nan, index=trials.index)),
                               errors="coerce")
        rows.append({
            "run": name,
            "valid_trials": int(len(trials)),
            "collision_share": float(collision.mean()),
            "near_boundary_share": float(np.mean((mean > NEAR_BOUNDARY_BAND[0]) & (mean < NEAR_BOUNDARY_BAND[1]))),
            f"near_misses_ttc_lt_{NEAR_MISS_TTC}": int(((collision == 0) & (ttc < NEAR_MISS_TTC)).sum()),
            "dx0_gt_20_share": float(np.mean(points[:, 0] > 20.0)),
            "ego_ge_37_5_share": float(np.mean(points[:, 1] >= 37.5)),
            "jama_safe_share": float(np.mean(margin >= 0)),
        })
    return pd.DataFrame(rows)


def near_boundary_tests(final_correct: Mapping[str, np.ndarray], near: np.ndarray) -> dict[str, object]:
    if UNIFORM not in final_correct:
        raise ValueError("the uniform run could not be fitted at the last budget")
    uniform = final_correct[UNIFORM]
    result: dict[str, object] = {
        UNIFORM: {"near_boundary_points": int(near.sum()),
                  "accuracy_near_boundary": float(uniform[near].mean()),
                  "accuracy_near_boundary_interval_95": list(clopper_pearson(int(uniform[near].sum()),
                                                                             int(near.sum())))}}
    for name, correct in final_correct.items():
        if name == UNIFORM:
            continue
        result[name] = {
            "accuracy_near_boundary": float(correct[near].mean()),
            "accuracy_near_boundary_interval_95": list(clopper_pearson(int(correct[near].sum()), int(near.sum()))),
            "mcnemar_vs_uniform_all": mcnemar(correct, uniform),
            "mcnemar_vs_uniform_near_boundary": mcnemar(correct[near], uniform[near]),
        }
    return result


def parse_budgets(text: str) -> list[int]:
    """``start:stop:step`` (stop included) -> budgets."""
    start, stop, step = (int(part) for part in text.split(":"))
    if start <= 0 or step <= 0 or stop < start:
        raise ValueError(f"bad budgets {text!r}: need 0 < start <= stop and step > 0")
    return list(range(start, stop + 1, step))


def parse_named_csv(text: str, position: int) -> tuple[str, str]:
    name, separator, path = text.partition("=")
    if not separator:
        return f"exploration_{position}", text
    if not name or name == UNIFORM:
        raise ValueError(f"bad run name in {text!r}")
    return name, path


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--uniform-csv", required=True, help="dataset CSV of the uniform i.i.d. run (E1)")
    parser.add_argument("--exploration-csv", action="append", default=[],
                        help="[NAME=]dataset CSV of an exploration run; repeatable")
    parser.add_argument("--test-after", type=int, default=1000,
                        help="the test set is the valid uniform samples after this sample index")
    parser.add_argument("--budgets", default="100:1000:50", help="start:stop:step of the budgets (stop included)")
    parser.add_argument("--placement-budget", type=int, default=None,
                        help="budget for the placement summary and the tests (default: the last budget)")
    parser.add_argument("--reference-points", type=int, default=2000)
    parser.add_argument("--reference-seed", type=int, default=0)
    parser.add_argument("--output-dir", required=True)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    budgets = parse_budgets(args.budgets)
    if args.test_after < budgets[-1]:
        raise SystemExit(f"--test-after {args.test_after} is below the largest budget {budgets[-1]}: "
                         "the uniform training samples would overlap the test set")
    placement_budget = args.placement_budget or budgets[-1]
    if placement_budget not in budgets:
        budgets = sorted({*budgets, placement_budget})

    uniform = pd.read_csv(args.uniform_csv, low_memory=False)
    runs: dict[str, pd.DataFrame] = {UNIFORM: uniform}
    sources = {UNIFORM: str(Path(args.uniform_csv).resolve())}
    for position, text in enumerate(args.exploration_csv, start=1):
        name, path = parse_named_csv(text, position)
        if name in runs:
            raise SystemExit(f"run name {name!r} given twice")
        runs[name] = pd.read_csv(path, low_memory=False)
        sources[name] = str(Path(path).resolve())

    test = holdout_set(uniform, args.test_after)
    reference_model = fit(test)
    if reference_model is None:
        raise SystemExit("the reference model could not be fitted on the test set")
    near_mean = _mean(reference_model, test[list(FEATURES)].to_numpy(dtype=float))
    near = (near_mean > NEAR_BOUNDARY_BAND[0]) & (near_mean < NEAR_BOUNDARY_BAND[1])
    reference = reference_points(PARAM_RANGES, args.reference_points, args.reference_seed)

    curve_budgets = [budget for budget in budgets if budget <= placement_budget]
    curve, final_correct = learning_curve(runs, test, near, reference, curve_budgets)
    placement = sample_placement(runs, reference_model, placement_budget)
    tests = near_boundary_tests(final_correct, near)

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    curve.to_csv(output_dir / "learning_curve.csv", index=False)
    placement.to_csv(output_dir / "sample_placement.csv", index=False)
    meta = {"inputs": sources, "test_after": args.test_after, "test_points": int(len(test)),
            "near_boundary_points": int(near.sum()), "budgets": curve_budgets,
            "placement_budget": placement_budget, "reference_points": args.reference_points,
            "reference_seed": args.reference_seed, "param_ranges": {k: list(v) for k, v in PARAM_RANGES.items()}}
    (output_dir / "near_boundary_mcnemar.json").write_text(
        json.dumps({"meta": meta, "results": tests}, indent=2), encoding="utf-8")
    print(placement.to_string(index=False))
    print(json.dumps(tests, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
