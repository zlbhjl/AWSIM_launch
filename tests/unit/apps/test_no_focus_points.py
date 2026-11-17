"""--no-focus-points: explore the whole input ranges instead of the case kind's FOCUS_POINTS (paper plan E2)."""

from __future__ import annotations

import contextlib
import io

import pytest

from apps.cli import orchestrator_main
from orchestration.orchestrator import Orchestrator, _apply_metric_specs


def _config(tmp_path, *extra: str):
    argv = ["--target", "awsim", "--case-kind", "uturn", "--container-profile", "autoware171",
            "--scenario-profile", "autoware171", "--output", str(tmp_path / "records.jsonl"),
            "--dataset-csv", str(tmp_path / "uturn_dataset.csv"), "--max-samples", "200", "--seed", "7", *extra]
    parsed = orchestrator_main.normalize_args(orchestrator_main.build_parser().parse_args(argv), argv=argv)
    return orchestrator_main.build_orchestrator_config(parsed)


def _strategy(config):
    with contextlib.redirect_stdout(io.StringIO()):
        return Orchestrator()._build_strategy(_apply_metric_specs(config))


def test_explore_starts_from_the_case_kind_focus_points_by_default(tmp_path) -> None:
    config = _config(tmp_path, "--mode", "explore")
    strategy = _strategy(config)

    assert config.focus_points is None
    assert len(strategy.FOCUS_POINTS) == 6
    assert strategy.decide_next_target()["reason"].startswith("[FOCUS] Exact Point 1/6")


def test_no_focus_points_explores_the_whole_ranges(tmp_path) -> None:
    config = _config(tmp_path, "--mode", "explore", "--no-focus-points")
    strategy = _strategy(config)

    assert config.focus_points == []
    assert strategy.FOCUS_POINTS == []
    first = [strategy.decide_next_target() for _ in range(60)]
    assert all(case["reason"].startswith("STEP1: Global Search") for case in first)
    dx0 = [case["dx0"] for case in first]
    # Uniform over 10-25 m, not around the focus points at 10-15 m.
    assert max(dx0) > 20.0
    candidates = strategy.generate_candidate_points(num=2000)
    assert candidates[:, strategy.param_names.index("dx0")].max() > 24.0


def test_no_focus_points_also_empties_focus_mode(tmp_path) -> None:
    assert _config(tmp_path, "--mode", "focus", "--no-focus-points").focus_points == []
    assert len(_config(tmp_path, "--mode", "focus").focus_points) == 6


def test_no_focus_points_cannot_be_combined_with_explicit_points(tmp_path) -> None:
    with pytest.raises(ValueError, match="cannot be used together"):
        _config(tmp_path, "--mode", "explore", "--no-focus-points",
                "--focus_points", '[{"dx0": 12.0, "ego_speed": 35.0, "npc_speed": 15.0}]')
