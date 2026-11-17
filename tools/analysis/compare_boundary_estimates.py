"""Compare the collision boundary learned from exploration and from uniform samples (paper plan E2, P3).

Both boundaries are fitted with the function the GP exploration itself uses
(``evaluation.gp_boundary.fit_gp_boundary_model`` with AWSIM's training rules), on
the same budget of issued trials:

- uniform: the first ``--budget`` samples of the uniform i.i.d. run (E1), by ``sample_index``
- exploration: the first ``--budget`` trials of each exploration run (E2), by ``loop_num``

and judged on the same test set: the uniform samples after the first ``--budget``
(E1 samples ``budget + 1`` ..). The test set takes no part in either fit, and its
points are i.i.d. uniform, so the accuracy of a fixed model on it is a binomial
proportion (Clopper-Pearson interval), and two models are compared on the same
points with the exact McNemar test. A point is predicted to collide when the GP
mean exceeds 0.5. The test labels are single AWSIM runs, which vary between runs
of the same input, so no model reaches 100%.

    python3 -m tools.analysis.compare_boundary_estimates \\
        --uniform-csv /home/passd/simulation_traces_paper171/e1/uturn_dataset.csv \\
        --exploration-csv /home/passd/simulation_traces_paper171/e2_seed1/uturn_dataset.csv \\
        --budget 1000 --output-dir artifacts/paper171_e2_boundary
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Mapping, Sequence

import numpy as np
import pandas as pd
from scipy.stats import beta, binomtest

FEATURES = ("dx0", "ego_speed", "npc_speed")
TARGET = "c_collision"


def _valid(frame: pd.DataFrame) -> pd.DataFrame:
    labels = pd.to_numeric(frame[TARGET], errors="coerce")
    return frame[(frame.get("status", "success") == "success") & labels.isin([0, 1])]


def uniform_split(frame: pd.DataFrame, budget: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Training rows (the first ``budget`` issued samples) and test rows (valid samples after them)."""
    index = pd.to_numeric(frame["sample_index"], errors="coerce")
    train = frame[index <= budget]
    test = _valid(frame[index > budget])
    # A sample run more than once (a failed trial run again) counts once in the test set.
    test = test.drop_duplicates(subset="sample_index", keep="last")
    return train, test


def exploration_budget(frame: pd.DataFrame, budget: int) -> pd.DataFrame:
    order = pd.to_numeric(frame["loop_num"], errors="coerce")
    return frame.loc[order.sort_values(kind="stable").index[:budget]]


def fit(train: pd.DataFrame):
    from evaluation.gp_boundary import fit_gp_boundary_model
    from targets.awsim.exploration import AWSIM_TRAINING_RULES

    return fit_gp_boundary_model(train, target_column=TARGET, feature_names=list(FEATURES),
                                 training_rules=AWSIM_TRAINING_RULES)


def clopper_pearson(successes: int, trials: int, confidence: float = 0.95) -> tuple[float, float]:
    alpha = 1.0 - confidence
    low = 0.0 if successes == 0 else float(beta.ppf(alpha / 2, successes, trials - successes + 1))
    high = 1.0 if successes == trials else float(beta.ppf(1 - alpha / 2, successes + 1, trials - successes))
    return low, high


def evaluate(model, test: pd.DataFrame) -> tuple[dict[str, object], np.ndarray]:
    mean, _std = model.predict_uncertainty(test[list(FEATURES)].to_numpy(dtype=float))
    predicted = (np.asarray(mean) > 0.5).astype(int)
    truth = pd.to_numeric(test[TARGET]).to_numpy(dtype=int)
    correct = predicted == truth
    positives, negatives = truth == 1, truth == 0
    sensitivity = float(correct[positives].mean()) if positives.any() else float("nan")
    specificity = float(correct[negatives].mean()) if negatives.any() else float("nan")
    hits = int(correct.sum())
    return {
        "test_points": int(len(truth)),
        "accuracy": hits / len(truth),
        "accuracy_interval_95": list(clopper_pearson(hits, len(truth))),
        "balanced_accuracy": (sensitivity + specificity) / 2,
        "sensitivity": sensitivity,
        "specificity": specificity,
        "predicted_collision_rate": float(predicted.mean()),
    }, correct


def mcnemar(correct_a: np.ndarray, correct_b: np.ndarray) -> dict[str, object]:
    """Exact McNemar test on the same test points: does one model get more points right than the other?"""
    only_a = int((correct_a & ~correct_b).sum())
    only_b = int((~correct_a & correct_b).sum())
    discordant = only_a + only_b
    p_value = 1.0 if discordant == 0 else float(binomtest(only_a, discordant, 0.5).pvalue)
    return {"only_first_right": only_a, "only_second_right": only_b, "p_value_two_sided": p_value}


def compare(uniform: pd.DataFrame, explorations: Mapping[str, pd.DataFrame], budget: int) -> dict[str, object]:
    train, test = uniform_split(uniform, budget)
    if test.empty:
        raise ValueError(f"no valid uniform samples after the first {budget} (the test set is empty)")
    training_sets = {"uniform": train,
                     **{name: exploration_budget(frame, budget) for name, frame in explorations.items()}}
    results: dict[str, dict[str, object]] = {}
    correct: dict[str, np.ndarray] = {}
    for name, rows in training_sets.items():
        model = fit(rows)
        entry: dict[str, object] = {"issued_trials": int(len(rows)), "valid_training_rows": int(len(_valid(rows)))}
        if model is None:
            entry["error"] = "the GP could not be fitted (needs both outcomes among the valid rows)"
        else:
            metrics, correct[name] = evaluate(model, test)
            entry.update(metrics)
        results[name] = entry
    comparisons = {f"{name}_vs_uniform": mcnemar(correct[name], correct["uniform"])
                   for name in explorations if name in correct and "uniform" in correct}
    return {"budget": budget, "test_points": int(len(test)), "models": results, "mcnemar": comparisons}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--uniform-csv", required=True, help="dataset CSV of the uniform i.i.d. run (E1)")
    parser.add_argument("--exploration-csv", action="append", default=[],
                        help="dataset CSV of an exploration run (E2); repeatable")
    parser.add_argument("--budget", type=int, default=1000, help="issued trials each boundary is fitted on")
    parser.add_argument("--output-dir", required=True)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    uniform = pd.read_csv(args.uniform_csv)
    explorations = {f"exploration_{index + 1}": pd.read_csv(path) for index, path in enumerate(args.exploration_csv)}
    result = compare(uniform, explorations, args.budget)
    result["inputs"] = {"uniform_csv": str(Path(args.uniform_csv).resolve()),
                        "exploration_csv": [str(Path(path).resolve()) for path in args.exploration_csv]}
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "boundary_comparison.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    rows = [{"model": name, **{key: value for key, value in entry.items() if not isinstance(value, list)}}
            for name, entry in result["models"].items()]
    pd.DataFrame(rows).to_csv(output_dir / "boundary_comparison.csv", index=False)
    for row in rows:
        print(row)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
