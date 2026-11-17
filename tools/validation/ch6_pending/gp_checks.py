"""GP-1: the production GP exploration on known danger regions, compared with uniform sampling.

For each run the production exploration (``--mode explore`` of the known_region
target, unchanged three stages, capped at the budget B) chooses the points; a
uniform design of the same size is drawn independently. Both are fitted with the
same function and rules (evaluation.gp_boundary.fit_gp_boundary_model), and the
predicted region (GP mean > 0.5) is compared with the analytic region on a grid.
"""

from __future__ import annotations

import contextlib
import io
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

from evaluation.gp_boundary import fit_gp_boundary_model
from targets.known_region.regions import AREA_FRACTION, boundary_distance, boundary_points, inside

FEATURES = ["x1", "x2"]
METRIC = "c_event"
GRIDS = (201, 401)


def _grid(size: int) -> np.ndarray:
    axis = np.linspace(-1.0, 1.0, size)
    x1, x2 = np.meshgrid(axis, axis, indexing="ij")
    return np.column_stack([x1.ravel(), x2.ravel()])


def region_metrics(case_kind: str, model, size: int) -> dict[str, object]:
    """Miss rate, IoU and symmetric mean boundary distance of the predicted region on a size x size grid."""
    points = _grid(size)
    truth = np.asarray(inside(case_kind, points[:, 0], points[:, 1]), dtype=bool)
    if model is None:
        return {"model_missing": True}
    mean, _ = model.predict_uncertainty(points)
    predicted = np.asarray(mean) > 0.5
    true_count = truth.sum()
    union = (truth | predicted).sum()
    out: dict[str, object] = {
        "model_missing": False,
        "grid_area_fraction": float(true_count / truth.size),
        "predicted_area_fraction": float(predicted.mean()),
        "miss_rate": float((truth & ~predicted).sum() / true_count) if true_count else None,
        "false_alarm_fraction": float((predicted & ~truth).mean()),
        "iou": float((truth & predicted).sum() / union) if union else None,
    }
    grid = predicted.reshape(size, size)
    edge = np.zeros_like(grid)
    edge[:-1, :] |= grid[:-1, :] != grid[1:, :]
    edge[1:, :] |= grid[:-1, :] != grid[1:, :]
    edge[:, :-1] |= grid[:, :-1] != grid[:, 1:]
    edge[:, 1:] |= grid[:, :-1] != grid[:, 1:]
    edge_points = points[edge.ravel()]
    if len(edge_points) == 0:
        out.update({"boundary_missing": True, "mean_boundary_distance": None})
        return out
    to_true = boundary_distance(case_kind, edge_points[:, 0], edge_points[:, 1])
    true_points = boundary_points(case_kind)
    to_predicted, _ = cKDTree(edge_points).query(true_points)
    out.update({"boundary_missing": False,
                "mean_boundary_distance": float(0.5 * (np.mean(to_true) + np.mean(to_predicted)))})
    return out


def _fit(frame: pd.DataFrame):
    # The training data need a loop number (issue order), as in the exploration's own dataset.
    data = frame.assign(loop_num=np.arange(1, len(frame) + 1))
    return fit_gp_boundary_model(data, target_column=METRIC, feature_names=FEATURES)


def run_gp1_once(condition: str, seed: int) -> dict[str, object]:
    from apps.cli.orchestrator_main import run_orchestrator

    case_kind, budget = condition.split("_B")[0].removeprefix("gp1_"), int(condition.split("_B")[1])
    with tempfile.TemporaryDirectory(prefix="ch6-gp1-") as tmp:
        output, dataset = Path(tmp) / "records.jsonl", Path(tmp) / "dataset.csv"
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            exit_code = run_orchestrator([
                "--target", "known_region", "--case-kind", case_kind, "--mode", "explore", "--no-focus-points",
                "--max-samples", str(budget), "--seed", str(seed), "--output", str(output),
                "--dataset-csv", str(dataset)])
        frame = pd.read_csv(dataset)
    order = "loop_num" if "loop_num" in frame.columns else frame.columns[0]
    frame = frame.sort_values(order, kind="stable").reset_index(drop=True)
    explored = frame[FEATURES + [METRIC]].astype(float)
    used = len(explored)
    events = explored[METRIC].to_numpy() == 1
    first = int(np.argmax(events)) + 1 if events.any() else None
    rng = np.random.default_rng([seed, 7_777])
    uniform_points = rng.uniform(-1.0, 1.0, size=(used, 2))
    uniform = pd.DataFrame(uniform_points, columns=FEATURES)
    uniform[METRIC] = np.asarray(inside(case_kind, uniform_points[:, 0], uniform_points[:, 1]), dtype=float)
    uniform_events = uniform[METRIC].to_numpy() == 1
    row: dict[str, object] = {
        "condition": condition, "seed": seed, "case_kind": case_kind, "budget": budget, "exit_code": exit_code,
        "used_samples": used, "stopped_before_budget": used < budget,
        "gp_discovered": bool(events.any()), "gp_first_discovery": first, "gp_event_count": int(events.sum()),
        "uniform_discovered": bool(uniform_events.any()),
        "uniform_first_discovery": int(np.argmax(uniform_events)) + 1 if uniform_events.any() else None,
        "uniform_event_count": int(uniform_events.sum()), "true_area_fraction": AREA_FRACTION[case_kind],
    }
    for design, data in (("gp", explored), ("uniform", uniform)):
        model = _fit(data)
        for size in GRIDS:
            for key, value in region_metrics(case_kind, model, size).items():
                row[f"{design}_g{size}_{key}"] = value
    return row
