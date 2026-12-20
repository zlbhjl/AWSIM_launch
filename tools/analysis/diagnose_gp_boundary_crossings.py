"""Where the shared GP's 0.5 contour lies at each GP decision of a 1-input exploration, and which crossings are spurious.

docs/validation/gp_spurious_boundary_ou.md. For every batch of "Boundary 0.5"
points of a GP exploration, the GP is refitted on the rows issued before the
batch (the same fit as the exploration: evaluation/gp_boundary.py), and the
report gives the fitted length scale (in input units), every point where the
predicted mean crosses 0.5 on a fine grid, and which crossings are spurious: the
nearest training rows on its left and right have the same label (or there is no
row on one side and the nearest one has label 1), so the data give no reason for
a boundary there. A crossing between rows of different labels is where the
data put the boundary, even if far from the truth. It also gives each
crossing's distance to the true boundary, the predicted mean at the middle of
the widest gap between event rows, and whether the chosen points lie at a
spurious crossing (within ``--tolerance``).

Only for one input with a known boundary (for example the noise-free OU,
``targets.dynamics.exploration.ou_scalar_noise_free``, boundary ``x0 = 0``)::

    python3 -m tools.analysis.diagnose_gp_boundary_crossings --dataset gp/ds.csv \\
      --feature x0 --metric c_event --true-boundary 0 --output diag.json
"""

from __future__ import annotations

import argparse
import json
import sys
import warnings
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import pandas as pd

from evaluation.gp_boundary import fit_gp_boundary_model

BOUNDARY_REASON = "Boundary 0.5"


def _widest_gap(values: np.ndarray) -> dict[str, float] | None:
    values = np.sort(values)
    if len(values) < 2:
        return None
    index = int(np.argmax(np.diff(values)))
    return {"low": float(values[index]), "high": float(values[index + 1]),
            "middle": float((values[index] + values[index + 1]) / 2.0)}


def _same_label_around(rows: pd.DataFrame, feature: str, metric: str, x: float) -> bool:
    """True when the nearest rows left and right of ``x`` share a label (no data reason for a boundary at ``x``).

    Beyond the outermost row the GP returns to its prior mean 0, so a crossing
    there is spurious when the outermost row has label 1.
    """
    valid = rows[rows[metric].isin([0, 1])]
    values = valid[feature].astype(float)
    left, right = valid[values <= x], valid[values > x]
    if left.empty or right.empty:
        side = right if left.empty else left
        nearest = side.loc[(side[feature].astype(float) - x).abs().idxmin(), metric]
        return int(nearest) == 1
    left_label = left.loc[left[feature].astype(float).idxmax(), metric]
    right_label = right.loc[right[feature].astype(float).idxmin(), metric]
    return int(left_label) == int(right_label)


def diagnose(frame: pd.DataFrame, *, feature: str, metric: str, true_boundary: float,
             bounds: tuple[float, float], tolerance: float, grid_size: int = 4001) -> list[dict[str, object]]:
    frame = frame.sort_values("loop_num", kind="stable").reset_index(drop=True)
    is_boundary = frame["reason"].fillna("").astype(str).str.contains(BOUNDARY_REASON, regex=False)
    # A batch: consecutive Boundary-0.5 rows chosen from one fit.
    starts = frame.index[is_boundary & ~is_boundary.shift(1, fill_value=False)]
    grid = np.linspace(bounds[0], bounds[1], grid_size)
    decisions = []
    for start in starts:
        end = start
        while end + 1 < len(frame) and is_boundary.iloc[end + 1]:
            end += 1
        before = frame.iloc[:start]
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            model = fit_gp_boundary_model(before, target_column=metric, feature_names=[feature])
        if model is None:
            continue
        mean, _std = model.predict_uncertainty(grid.reshape(-1, 1))
        crossings = grid[np.where(np.diff(np.sign(mean - 0.5)) != 0)[0]]
        spurious = [float(x) for x in crossings if _same_label_around(before, feature, metric, float(x))]
        chosen = frame.iloc[start:end + 1][feature].astype(float).tolist()
        ones = before.loc[before[metric] == 1, feature].astype(float).to_numpy()
        gap = _widest_gap(ones)
        gap_mean = None
        if gap is not None:
            gap_mean = float(model.predict_uncertainty(np.array([[gap["middle"]]]))[0][0])
        scale = float(model.model.kernel_.k2.length_scale) * float(model.scaler.scale_[0])
        decisions.append({
            "first_loop_num": int(frame.loc[start, "loop_num"]),
            "training_rows": int(len(before)),
            "kernel": str(model.model.kernel_),
            "length_scale_input_units": scale,
            "crossings": [float(x) for x in crossings],
            "crossing_distance_to_truth": [float(abs(x - true_boundary)) for x in crossings],
            "spurious_crossings": spurious,
            "chosen": chosen,
            "chosen_at_spurious_crossing": [any(abs(c - s) <= tolerance for s in spurious) for c in chosen],
            "widest_gap_between_events": gap,
            "mean_at_widest_gap_middle": gap_mean,
            "mean_far_outside_data": float(model.predict_uncertainty(np.array([[bounds[1] + 100.0]]))[0][0]),
        })
    return decisions


# Counterfactual fits: the exploration's GP with one setting changed (prior mean, length-scale lower bound).
VARIANTS = {
    "current": (0.0, 1e-2),
    "prior_mean_0.5": (0.5, 1e-2),
    "length_scale_min_0.5": (0.0, 0.5),
    "prior_mean_0.5_and_length_scale_min_0.5": (0.5, 0.5),
}


def compare_variants(frame: pd.DataFrame, *, feature: str, metric: str, true_boundary: float,
                     bounds: tuple[float, float], grid_size: int = 4001) -> dict[str, dict[str, object]]:
    """Spurious crossings per side under each variant, refitted at every GP decision.

    The fit is the exploration's (evaluation/gp_boundary.py: standardised input,
    ConstantKernel * RBF, alpha 0.01, 5 restarts, seed 42), except the prior mean
    (labels shifted by it) and the length-scale lower bound (standardised units).
    """
    from sklearn.gaussian_process import GaussianProcessRegressor
    from sklearn.gaussian_process.kernels import RBF
    from sklearn.gaussian_process.kernels import ConstantKernel as C
    from sklearn.preprocessing import StandardScaler

    from evaluation.gp_boundary import prepare_training_data_frame

    frame = frame.sort_values("loop_num", kind="stable").reset_index(drop=True)
    grid = np.linspace(bounds[0], bounds[1], grid_size)
    firsts = [d["first_loop_num"] for d in diagnose(frame, feature=feature, metric=metric,
                                                     true_boundary=true_boundary, bounds=bounds, tolerance=0.0)]
    totals = {name: {"fits": 0, "spurious_event_side": 0, "spurious_no_event_side": 0, "legit_error": []}
              for name in VARIANTS}
    for first in firsts:
        before = frame[frame["loop_num"] < first]
        training = prepare_training_data_frame(before, target_column=metric, feature_names=[feature])
        scaler = StandardScaler().fit(training[[feature]].values)
        x, y = scaler.transform(training[[feature]].values), training[metric].to_numpy(dtype=float)
        for name, (offset, lower) in VARIANTS.items():
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                model = GaussianProcessRegressor(kernel=C(1.0, (1e-3, 1e3)) * RBF(1.0, (lower, 1e2)), alpha=0.01,
                                                 n_restarts_optimizer=5, random_state=42).fit(x, y - offset)
            mean = model.predict(scaler.transform(grid.reshape(-1, 1))) + offset
            crossings = grid[np.where(np.diff(np.sign(mean - 0.5)) != 0)[0]]
            spurious = [c for c in crossings if _same_label_around(before, feature, metric, float(c))]
            legit = [c for c in crossings if c not in spurious]
            entry = totals[name]
            entry["fits"] += 1
            # Event side: the side of the true boundary where the label is 1 (x above it for the OU).
            entry["spurious_event_side"] += int(sum(c > true_boundary for c in spurious))
            entry["spurious_no_event_side"] += int(sum(c <= true_boundary for c in spurious))
            if legit:
                entry["legit_error"].append(float(min(abs(c - true_boundary) for c in legit)))
    for entry in totals.values():
        errors = entry.pop("legit_error")
        entry["median_legit_crossing_error"] = float(np.median(errors)) if errors else None
    return totals


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dataset", required=True)
    parser.add_argument("--feature", required=True)
    parser.add_argument("--metric", default="c_event")
    parser.add_argument("--true-boundary", type=float, required=True)
    parser.add_argument("--bounds", type=float, nargs=2, default=None, help="input range (default: settings range -2 2)")
    parser.add_argument("--tolerance", type=float, default=0.02,
                        help="a chosen point within this of a spurious crossing counts as chosen there")
    parser.add_argument("--compare-variants", action="store_true",
                        help="also refit with the prior mean 0.5 and/or a length-scale lower bound 0.5")
    parser.add_argument("--output", default=None)
    args = parser.parse_args(argv)
    frame = pd.read_csv(Path(args.dataset).expanduser())
    bounds = tuple(args.bounds) if args.bounds else (-2.0, 2.0)
    decisions = diagnose(frame, feature=args.feature, metric=args.metric, true_boundary=args.true_boundary,
                         bounds=bounds, tolerance=args.tolerance)
    result = {"dataset": args.dataset, "feature": args.feature, "true_boundary": args.true_boundary,
              "tolerance": args.tolerance, "decisions": decisions,
              "batches_with_spurious_choice": sum(any(d["chosen_at_spurious_crossing"]) for d in decisions)}
    if args.compare_variants:
        result["variants"] = compare_variants(frame, feature=args.feature, metric=args.metric,
                                              true_boundary=args.true_boundary, bounds=bounds)
    text = json.dumps(result, indent=2, ensure_ascii=False)
    if args.output:
        Path(args.output).expanduser().write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
