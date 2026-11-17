"""Boundary comparison of exploration and uniform samples (tools/analysis/compare_boundary_estimates.py, plan P3)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from tools.analysis.compare_boundary_estimates import compare, mcnemar, uniform_split


def _collides(dx0, ego, npc):
    return (dx0 - 0.6 * ego + 0.3 * npc < -3.0).astype(int)


def _uniform_run(count: int, seed: int = 1) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    dx0, ego, npc = rng.uniform(10, 25, count), rng.uniform(30, 40, count), rng.uniform(10, 25, count)
    frame = pd.DataFrame({"sample_index": np.arange(1, count + 1), "loop_num": np.arange(1, count + 1),
                          "dx0": dx0, "ego_speed": ego, "npc_speed": npc,
                          "c_collision": _collides(dx0, ego, npc), "status": "success"})
    frame.loc[frame.index % 23 == 7, ["status", "c_collision"]] = ["timeout", -1]
    return frame


def _exploration_run(count: int) -> pd.DataFrame:
    # Points concentrated near the boundary, as the exploration's later phases are.
    rng = np.random.default_rng(7)
    ego, npc = rng.uniform(30, 40, count), rng.uniform(10, 25, count)
    dx0 = np.clip(0.6 * ego - 0.3 * npc - 3.0 + rng.normal(0, 2.0, count), 10, 25)
    return pd.DataFrame({"loop_num": np.arange(1, count + 1), "dx0": dx0, "ego_speed": ego, "npc_speed": npc,
                         "c_collision": _collides(dx0, ego, npc), "status": "success"})


def test_the_test_set_is_the_valid_uniform_samples_after_the_budget() -> None:
    train, test = uniform_split(_uniform_run(300), budget=100)

    assert train["sample_index"].max() == 100
    assert test["sample_index"].min() > 100
    assert set(test["status"]) == {"success"}


def test_both_boundaries_are_judged_on_the_same_points() -> None:
    result = compare(_uniform_run(400), {"exploration_1": _exploration_run(120)}, budget=120)

    models = result["models"]
    assert models["uniform"]["test_points"] == models["exploration_1"]["test_points"] == result["test_points"]
    assert models["uniform"]["issued_trials"] == models["exploration_1"]["issued_trials"] == 120
    assert 0.5 < models["exploration_1"]["accuracy"] <= 1.0
    low, high = models["uniform"]["accuracy_interval_95"]
    assert low <= models["uniform"]["accuracy"] <= high
    assert "exploration_1_vs_uniform" in result["mcnemar"]


def test_mcnemar_counts_only_the_points_where_the_models_disagree() -> None:
    first = np.array([True, True, True, False, True])
    second = np.array([True, False, False, False, True])

    result = mcnemar(first, second)

    assert (result["only_first_right"], result["only_second_right"]) == (2, 0)
    assert result["p_value_two_sided"] == pytest.approx(0.5)
