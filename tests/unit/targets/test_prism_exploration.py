"""The PRISM target on the shared GP exploration (targets/prism/exploration/)."""

from __future__ import annotations

from types import SimpleNamespace

import pandas as pd

from evaluation.gp_boundary import prepare_training_data_frame
from orchestration.seeding import derive_seed
from targets.prism.exploration.spec import PATH_STREAM, PRISM_EXPLORATION_SPEC, path_trial_inputs, successful_rows
from targets.prism.plugin import PLUGIN


def _config(**overrides):
    base = {"run_mode": "explore", "params": {}, "case_kind": "simple_reliability_dtmc"}
    return SimpleNamespace(**{**base, **overrides})


def test_gp_exploration_is_chosen_only_when_asked_for() -> None:
    assert PLUGIN.select_strategy(_config()) == "gp_exploration"
    # A single case from --param, the statistical modes and models without settings keep their strategies.
    assert PLUGIN.select_strategy(_config(params={"p_degraded_failure": 0.1})) is None
    assert PLUGIN.select_strategy(_config(run_mode="dkw_fixed")) is None
    assert PLUGIN.select_strategy(_config(case_kind="uturn")) is None


def test_path_seed_comes_from_the_experiment_seed_and_the_trial_number() -> None:
    seed = path_trial_inputs({"sampling_engine": "target_adapter"}, 7, 42)["sampling_seed"]
    assert seed == derive_seed(42, 7, PATH_STREAM)
    assert path_trial_inputs({"sampling_engine": "target_adapter"}, 8, 42)["sampling_seed"] != seed
    assert path_trial_inputs({}, 7, 42) == {}


def test_failed_runs_are_not_trained_on_as_zeros() -> None:
    frame = pd.DataFrame({
        "loop_num": [1, 2, 3, 4],
        "p_degraded_failure": [0.0, 0.3, 0.1, 0.2],
        "status": ["success", "success", "execution_error", "success"],
        "c_failure": [0, 1, 0, 0],
    })
    training = prepare_training_data_frame(frame, target_column="c_failure", feature_names=["p_degraded_failure"],
                                           training_rules=PRISM_EXPLORATION_SPEC.training_rules)
    assert list(training["loop_num"]) == [1, 2, 4]
    assert len(successful_rows(frame)) == 3
