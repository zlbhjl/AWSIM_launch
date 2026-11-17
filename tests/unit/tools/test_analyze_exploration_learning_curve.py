"""Learning curve and placement of exploration and uniform runs (tools/analysis/analyze_exploration_learning_curve.py, plan E2)."""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from tools.analysis.analyze_exploration_learning_curve import (
    first_trials,
    main,
    parse_budgets,
    parse_named_csv,
    holdout_set,
)


def _collides(dx0, ego, npc):
    return (dx0 - 0.6 * ego + 0.3 * npc < -3.0).astype(int)


def _uniform_run(count: int) -> pd.DataFrame:
    rng = np.random.default_rng(1)
    dx0, ego, npc = rng.uniform(10, 25, count), rng.uniform(30, 40, count), rng.uniform(10, 25, count)
    frame = pd.DataFrame({"sample_index": np.arange(1, count + 1), "loop_num": np.arange(1, count + 1),
                          "dx0": dx0, "ego_speed": ego, "npc_speed": npc,
                          "c_collision": _collides(dx0, ego, npc), "status": "success",
                          "min_ttc": rng.uniform(0, 3, count), "theory_margin_a_human": dx0 - 15})
    frame.loc[frame.index % 23 == 7, ["status", "c_collision"]] = ["timeout", -1]
    return frame


def _exploration_run(count: int) -> pd.DataFrame:
    rng = np.random.default_rng(7)
    ego, npc = rng.uniform(30, 40, count), rng.uniform(10, 25, count)
    dx0 = np.clip(0.6 * ego - 0.3 * npc - 3.0 + rng.normal(0, 2.0, count), 10, 25)
    # loop_num deliberately out of row order: the budget follows loop_num
    return pd.DataFrame({"loop_num": np.arange(count, 0, -1), "dx0": dx0, "ego_speed": ego, "npc_speed": npc,
                         "c_collision": _collides(dx0, ego, npc), "status": "success",
                         "min_ttc": rng.uniform(0, 3, count), "theory_margin_a_human": dx0 - 15})


def test_budgets_include_the_stop_value() -> None:
    assert parse_budgets("100:300:100") == [100, 200, 300]
    with pytest.raises(ValueError):
        parse_budgets("0:100:50")


def test_run_names_default_to_their_position() -> None:
    assert parse_named_csv("e2g_1=/a.csv", 1) == ("e2g_1", "/a.csv")
    assert parse_named_csv("/b.csv", 2) == ("exploration_2", "/b.csv")
    with pytest.raises(ValueError):
        parse_named_csv("uniform=/c.csv", 1)


def test_the_uniform_budget_follows_sample_index_and_the_exploration_loop_num() -> None:
    assert first_trials("uniform", _uniform_run(50), 10)["sample_index"].max() == 10
    assert sorted(first_trials("e", _exploration_run(50), 10)["loop_num"]) == list(range(1, 11))


def test_the_test_set_holds_only_valid_samples_after_the_cut() -> None:
    test = holdout_set(_uniform_run(200), 100)
    assert test["sample_index"].min() > 100
    assert set(test["status"]) == {"success"}


def test_the_test_set_must_not_overlap_the_largest_uniform_budget(tmp_path) -> None:
    path = tmp_path / "u.csv"
    _uniform_run(200).to_csv(path, index=False)
    with pytest.raises(SystemExit):
        main(["--uniform-csv", str(path), "--test-after", "50", "--budgets", "50:100:50",
              "--output-dir", str(tmp_path / "out")])


def test_writes_the_curve_the_placement_and_the_tests(tmp_path) -> None:
    uniform, exploration = tmp_path / "u.csv", tmp_path / "e.csv"
    _uniform_run(500).to_csv(uniform, index=False)
    _exploration_run(150).to_csv(exploration, index=False)

    assert main(["--uniform-csv", str(uniform), "--exploration-csv", f"ex={exploration}",
                 "--test-after", "150", "--budgets", "50:150:50", "--reference-points", "200",
                 "--output-dir", str(tmp_path / "out")]) == 0

    curve = pd.read_csv(tmp_path / "out" / "learning_curve.csv")
    assert set(curve["run"]) == {"uniform", "ex"}
    assert sorted(set(curve["budget"])) == [50, 100, 150]
    first = curve[curve["budget"] == 50]
    assert first["flip_rate_vs_previous_budget"].isna().all()
    assert curve[curve["budget"] == 150]["accuracy"].between(0.5, 1.0).all()
    placement = pd.read_csv(tmp_path / "out" / "sample_placement.csv")
    assert set(placement["run"]) == {"uniform", "ex"}
    tests = json.loads((tmp_path / "out" / "near_boundary_mcnemar.json").read_text())
    assert "mcnemar_vs_uniform_near_boundary" in tests["results"]["ex"]
    assert tests["meta"]["placement_budget"] == 150
