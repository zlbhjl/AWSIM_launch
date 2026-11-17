"""Tests of the pending chapter-6 validation suite (tools/validation/ch6_pending)."""

import math

import numpy as np
import pytest

from targets.known_region.regions import AREA_FRACTION, boundary_distance, boundary_points, inside
from tools.validation.ch6_pending import dkw_checks, ft4d_checks, gp_checks, importance_checks, p1_aggregate
from tools.validation.ch6_pending.run import tasks_for


def test_ft1_shared_calculator_matches_set_algebra_and_bounds() -> None:
    result = ft4d_checks.run_ft1()
    overlap = result["cases"]["overlap"]
    assert result["all_match"] is True
    assert overlap["dataset_path"]["AND_AB"]["sigma_pe"] == pytest.approx(0.04)
    assert overlap["dataset_path"]["OR_AB"]["sigma_pe"] == pytest.approx(0.16)
    assert overlap["rate_only"]["min"]["OR_AB"]["sigma_pe"] == pytest.approx(0.20)
    assert overlap["rate_only"]["product"]["AND_AB"]["sigma_pe"] == pytest.approx(0.0096)


def test_ft2_reference_matches_the_plan_values() -> None:
    reference = ft4d_checks.ft2_reference()
    assert (reference["n_req"], reference["k_req"]) == (3830, 3543)
    assert reference["n_and_threshold_match"] and reference["pass_rule_matches_every_k"]
    assert reference["false_pass_within_delta_b"]
    row = ft4d_checks.run_ft2_once("vector_0.95_0.95_0.95", 3)
    assert row["all_passed"] in (True, False) and "top_confidence" in row


def test_snis_shared_estimator_matches_the_independent_formula() -> None:
    reference = importance_checks.snis_reference()
    for n in ("100", "1000"):
        by_n = reference["by_n"][n]
        # Every k agrees, including k = n (before the fix of the estimate's rounding, k = n had no interval).
        assert by_n["mismatches"] == [] and by_n["mismatch_probability"] == 0.0
    assert reference["q_equals_p_match"] and reference["scale_invariant"] and reference["all_match"]
    row = importance_checks.run_snis_once("snis_n100", 2)
    assert row["n"] == 100


def test_is4_simulation_and_exact_propagation_agree_on_a_short_budget() -> None:
    reference = importance_checks.is4_reference(0.5, n_max=1500)
    rows = [importance_checks.run_is4_once("is4_p0.5", seed, n_max=1500) for seed in range(6)]
    assert reference["accept_alternative"] > 0.99
    assert all(row["outcome"] == "correct" for row in rows)
    assert all(row["sample_count"] in importance_checks.look_schedule(1500) for row in rows)
    looks = importance_checks.look_schedule(20000)
    assert looks[:100] == list(range(1, 101)) and looks[-1] == 20000


def test_is4w_interval_matches_the_independent_computation() -> None:
    rows = [importance_checks.run_is4w_once("is4w", seed) for seed in range(5)]
    assert all(row["computation_match"] for row in rows)


def test_gp1_runs_the_production_exploration_and_scores_the_region() -> None:
    row = gp_checks.run_gp1_once("gp1_halfplane_B100", 1)
    assert row["exit_code"] == 0 and row["used_samples"] <= 100
    assert 0.0 <= row["gp_g201_iou"] <= 1.0 and 0.0 <= row["uniform_g201_iou"] <= 1.0


def test_known_regions_are_consistent() -> None:
    assert bool(inside("halfplane", 0.3, -0.2)) and not bool(inside("circle", 0.0, 0.5))
    assert AREA_FRACTION["circle"] == pytest.approx(math.pi / 100)
    points = boundary_points("circle", 50)
    assert np.allclose(boundary_distance("circle", points[:, 0], points[:, 1]), 0.0)


def test_dkw_quantile_checks_use_the_requested_quantile() -> None:
    row = dkw_checks.run_dkw_quantile_once("dkw_fixed_n1000_u0.5", 1)
    assert row["truth"] == pytest.approx(math.log(2.0))
    assert row["sample_count"] == 1000 and row["finite_interval"]


def test_p1_plan_ids_and_task_seeds() -> None:
    assert p1_aggregate.plan_id("binomial_cp_fixed_n100_p0.05") == "MC-1"
    assert p1_aggregate.plan_id("rule_binomial_seq_anytime_w0.05_p0.05") == "SEQ-1-BIN"
    assert p1_aggregate.plan_id("dkw_runner_seq_kde_explore300") == "KDE-1"
    assert p1_aggregate.plan_id("rule_dkw_fixed_strict_n1000") == "MC-2"
    tasks = tasks_for(["IS-4"], 2)
    assert len(tasks) == 10 and len({seed for _, _, seed in tasks}) == 10
