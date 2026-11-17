"""The recorded-run replay of the statistical rules (tools/analysis/replay_statistical_rules.py, paper plan P2)."""

from __future__ import annotations

import contextlib
import io
from pathlib import Path

import pandas as pd
import pytest

from theoretical_calculator import TheoreticalSafetyCalculator
from tools.analysis.replay_statistical_rules import (
    IN_REGION,
    RecordedDataMismatch,
    RuleRun,
    build_strategy,
    load_recorded,
    replay_rule,
    resolve_max_samples,
)

SEED = 20261101
N = 60
FIXED_CP = ("--mode", "binomial_ci", "--binomial-target", "c_collision", "--binomial-method", "clopper-pearson",
            "--binomial-confidence", "0.95", "--stopping-rule", "binomial_ci_fixed_strict")


def _outcome(case_input: dict[str, object], draw: int) -> dict[str, object]:
    dx0, ego, npc = (float(case_input[name]) for name in ("dx0", "ego_speed", "npc_speed"))
    margin = dx0 - 0.35 * ego + 0.2 * npc
    if draw % 17 == 5:  # an occasional failed trial, as in a real run
        return {"status": "timeout", "c_collision": -1, "min_ttc": float("nan")}
    return {"status": "success", "c_collision": int(margin < 6.0), "min_ttc": max(0.0, 0.25 * margin)}


def _record_live_run(tmp_path: Path) -> tuple[Path, dict[str, object]]:
    """A stand-in for E1: the live strategy driven to its end, its rows written as the dataset CSV."""
    rows: list[dict[str, object]] = []

    class Dataset:
        def load_dataset(self) -> pd.DataFrame:
            return pd.DataFrame(rows)

    with contextlib.redirect_stdout(io.StringIO()):
        strategy = build_strategy(FIXED_CP, seed=SEED, max_samples=N, workdir=tmp_path / "live")
        strategy.dataset_repository = Dataset()
        while (case := strategy.next_test_case()) is not None:
            draw = int(case.input["sampling_draw_index"])
            row = {**case.input, **_outcome(case.input, draw), "reason": case.reason, "loop_num": len(rows) + 1}
            for name in ("dx0", "ego_speed", "npc_speed"):
                row[name] = round(float(row[name]), 4)  # the dataset CSV keeps 4 decimals
            rows.append(row)
        live_report = strategy.statistical_report_payload()
    path = tmp_path / "recorded.csv"
    pd.DataFrame(rows).to_csv(path, index=False)
    return path, live_report


def test_replaying_the_recorded_rule_gives_the_live_report(tmp_path) -> None:
    path, live_report = _record_live_run(tmp_path)
    recorded = load_recorded(path)

    result = replay_rule(RuleRun("fixed", FIXED_CP), recorded, seed=SEED, max_samples=N, workdir=tmp_path / "r")

    assert result["issued"] == N
    assert result["report"]["estimate"] == pytest.approx(live_report["estimate"])
    assert result["report"]["interval"] == pytest.approx(live_report["interval"])


def test_a_wrong_seed_is_detected(tmp_path) -> None:
    path, _ = _record_live_run(tmp_path)

    with pytest.raises(RecordedDataMismatch, match="check --seed"):
        replay_rule(RuleRun("fixed", FIXED_CP), load_recorded(path), seed=SEED + 1, max_samples=N,
                    workdir=tmp_path / "r")


def test_a_region_rule_runs_on_the_recorded_draws_inside_the_region(tmp_path) -> None:
    path, _ = _record_live_run(tmp_path)
    recorded = load_recorded(path)
    rule = RuleRun("jama", (*FIXED_CP, "--dkw-region", "jama_safe"), max_samples=IN_REGION)

    count = resolve_max_samples(rule, recorded, seed=SEED, recorded_max_samples=N, workdir=tmp_path / "c")
    result = replay_rule(rule, recorded, seed=SEED, max_samples=count, workdir=tmp_path / "r")

    assert 0 < count < N
    assert result["issued"] == count
    assert result["last_draw"] < N
    assert result["recorded_data_ended_at_draw"] is None


def test_the_region_count_does_not_depend_on_where_the_rule_stops(tmp_path) -> None:
    # A sequential test that decides after a few samples used to stop the counting pass early.
    path, _ = _record_live_run(tmp_path)
    recorded = load_recorded(path)
    fixed = RuleRun("jama", (*FIXED_CP, "--dkw-region", "jama_safe"), max_samples=IN_REGION)
    sprt = RuleRun("sprt", ("--mode", "sprt", "--sprt-target", "c_collision", "--sprt-p0", "0.99", "--sprt-p1", "0.98",
                            "--stopping-rule", "sprt_wald", "--dkw-region", "jama_safe"), max_samples=IN_REGION)

    fixed_count = resolve_max_samples(fixed, recorded, seed=SEED, recorded_max_samples=N, workdir=tmp_path / "f")
    sprt_count = resolve_max_samples(sprt, recorded, seed=SEED, recorded_max_samples=N, workdir=tmp_path / "s")
    human = TheoreticalSafetyCalculator()
    by_inputs = sum(1 for row in recorded.values()
                    if human.evaluate(float(row["dx0"]), float(row["ego_speed"]),
                                      float(row["npc_speed"]))["theory_margin_a_human"] >= 0.0)

    assert sprt_count == fixed_count == by_inputs


def test_a_lost_draw_is_answered_as_a_failure_instead_of_stopping_the_replay(tmp_path) -> None:
    path, _ = _record_live_run(tmp_path)
    recorded = load_recorded(path)
    lost = 3
    del recorded[lost]
    anytime = ("--mode", "binomial_ci", "--binomial-target", "c_collision", "--binomial-method", "clopper-pearson",
               "--binomial-target-width", "0.0001", "--stopping-rule", "binomial_ci_sequential_anytime")

    stopped = replay_rule(RuleRun("anytime", anytime), recorded, seed=SEED, max_samples=N, workdir=tmp_path / "a")
    finished = replay_rule(RuleRun("anytime", anytime), recorded, seed=SEED, max_samples=N, workdir=tmp_path / "b",
                           lost_draws=frozenset({lost}))

    assert stopped["recorded_data_ended_at_draw"] == lost
    assert finished["recorded_data_ended_at_draw"] is None
    assert finished["valid"] == sum(1 for row in recorded.values() if row.get("status") == "success")
    assert finished["valid"] < finished["issued"]  # the lost draw is issued (and retried) as a failure


def test_a_rule_that_does_not_fit_the_metric_is_refused(tmp_path) -> None:
    path, _ = _record_live_run(tmp_path)
    rule = RuleRun("ebstop", ("--mode", "ebstop", "--ebstop-target", "min_ttc", "--stopping-rule", "ebstop_anytime"))

    result = replay_rule(rule, load_recorded(path), seed=SEED, max_samples=N, workdir=tmp_path / "r")

    assert result["stop_reason"] == "refused"
    assert "ebstop cannot be used" in result["refused"]


def test_a_failed_draw_run_again_uses_its_successful_row(tmp_path) -> None:
    path = tmp_path / "recorded.csv"
    pd.DataFrame([
        {"sampling_draw_index": 0, "status": "timeout", "c_collision": -1},
        {"sampling_draw_index": 0, "status": "success", "c_collision": 1},
        {"sampling_draw_index": 1, "status": "success", "c_collision": 0},
        {"sampling_draw_index": 1, "status": "timeout", "c_collision": -1},
    ]).to_csv(path, index=False)

    recorded = load_recorded(path)

    assert recorded[0]["c_collision"] == 1
    assert recorded[1]["c_collision"] == 0


@pytest.mark.parametrize(("extra", "expected"), [((), "z_margin"), (("--dkw-target-metric", "min_ttc"), "min_ttc")])
def test_the_dkw_metric_of_awsim_can_be_chosen(tmp_path, extra, expected) -> None:
    with contextlib.redirect_stdout(io.StringIO()):
        strategy = build_strategy(("--mode", "dkw_fixed", "--stopping-rule", "dkw_fixed_strict", *extra),
                                  seed=SEED, max_samples=N, workdir=tmp_path)

    assert strategy.rule.metric == expected
    assert strategy.dkw_target_metric == expected
