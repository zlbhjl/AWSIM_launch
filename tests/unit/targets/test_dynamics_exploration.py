"""The dynamics target on the shared GP exploration (docs/targets/dynamics.md)."""

from __future__ import annotations

import contextlib
import io
from types import SimpleNamespace

import pandas as pd
import pytest

from contracts.acquisition import EXPLORATION, INDEPENDENT
from evaluation.gp_boundary import prepare_training_data_frame
from orchestration.seeding import SDE_NOISE_STREAM, derive_seed
from targets.dynamics.exploration.spec import sde_trial_inputs, successful_rows
from targets.dynamics.plugin import PLUGIN

NOISE_FREE = "targets.dynamics.exploration.ou_scalar_noise_free"
OU_FIXED = [
    "--param", "model_id=ou_scalar", "--param", "solver_kind=sde",
    "--param", 'model_params={"theta":1.0,"sigma":0.0}', "--param", "sde_dt_sec=0.02", "--param", "horizon_sec=1.0",
    "--param", 'event={"kind":"terminal_exceedance","threshold":0.0,"side":"upper","state":"x"}',
]


def _config(**overrides):
    base = {"run_mode": "explore", "params": {}, "case_kind": "ou_scalar"}
    return SimpleNamespace(**{**base, **overrides})


def test_gp_exploration_is_chosen_only_when_asked_for() -> None:
    assert PLUGIN.select_strategy(_config()) == "gp_exploration"
    # A single case from --param, the statistical modes and models without settings keep their strategies.
    assert PLUGIN.select_strategy(_config(params={"x0": 1.0})) is None
    assert PLUGIN.select_strategy(_config(run_mode="dkw_fixed")) is None
    assert PLUGIN.select_strategy(_config(case_kind="uturn")) is None


def test_sde_seed_comes_from_the_experiment_seed_and_the_trial_number() -> None:
    seed = sde_trial_inputs({"solver_kind": "sde"}, 7, 42)["sde_seed"]
    assert seed == derive_seed(42, 7, SDE_NOISE_STREAM)
    assert sde_trial_inputs({"solver_kind": "sde"}, 8, 42)["sde_seed"] != seed  # a new trial, a new seed
    assert sde_trial_inputs({"solver_kind": "ode"}, 7, 42) == {}


def test_failed_runs_are_not_trained_on_as_zeros() -> None:
    frame = pd.DataFrame({
        "loop_num": [1, 2, 3, 4],
        "x0": [-1.0, 1.0, 0.5, -0.5],
        "status": ["success", "success", "execution_error", "success"],
        "c_event": [0, 1, 0, 0],
    })
    from targets.dynamics.exploration.spec import DYNAMICS_EXPLORATION_SPEC

    training = prepare_training_data_frame(frame, target_column="c_event", feature_names=["x0"],
                                           training_rules=DYNAMICS_EXPLORATION_SPEC.training_rules)
    assert list(training["loop_num"]) == [1, 2, 4]
    assert len(successful_rows(frame)) == 3


def _run(argv):
    from apps.cli.orchestrator_main import run_orchestrator

    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return run_orchestrator(argv)


@pytest.mark.filterwarnings("ignore")
def test_gp_chooses_the_next_x0_and_the_dynamics_runs_it(tmp_path) -> None:
    dataset = tmp_path / "ds.csv"
    exit_code = _run([
        "--target", "dynamics", "--case-kind", "ou_scalar", "--config-module", NOISE_FREE, "--mode", "explore",
        "--no-focus-points", "--max-samples", "20", "--seed", "5", "--output", str(tmp_path / "rec.jsonl"),
        "--dataset-csv", str(dataset), "--dynamics-output-root", str(tmp_path / "dyn"),
    ])
    assert exit_code == 0
    frame = pd.read_csv(dataset).sort_values("loop_num")
    # Initial uniform draws, then points the GP chose from the dynamics' 0/1 results.
    assert frame["reason"].str.startswith("STEP1").any()
    gp_rows = frame[frame["reason"].str.startswith("STEP2")]
    assert not gp_rows.empty
    # Input and judgement belong to the same trial: noise-free OU, threshold 0, so c_event = [x0 > 0].
    assert (frame["c_event"] == (frame["x0"] > 0).astype(int)).all()
    assert frame["case_id"].is_unique and frame["sample_index"].is_unique
    for _, row in frame.iterrows():
        assert row["case_id"] == f"ou_scalar_strategy_{int(row['sample_index'])}"
        assert int(row["sde_seed"]) == derive_seed(5, int(row["sample_index"]), SDE_NOISE_STREAM)
    assert set(frame["acquisition"]) == {EXPLORATION}
    assert frame["condition_signature"].nunique() == 1


@pytest.mark.filterwarnings("ignore")
def test_exploration_and_independent_samples_share_the_fixed_conditions(tmp_path) -> None:
    gp, iid = tmp_path / "gp.csv", tmp_path / "iid.csv"
    assert _run([
        "--target", "dynamics", "--case-kind", "ou_scalar", "--config-module", NOISE_FREE, "--mode", "explore",
        "--no-focus-points", "--max-samples", "12", "--seed", "1", "--output", str(tmp_path / "gp.jsonl"),
        "--dataset-csv", str(gp), "--dynamics-output-root", str(tmp_path / "dyn_gp"),
    ]) == 0
    assert _run([
        "--target", "dynamics", "--case-kind", "ou_scalar", "--mode", "dkw_fixed", "--max-samples", "20",
        "--seed", "2", *OU_FIXED, "--dynamics-input-distribution", '{"x0":{"min":-2,"max":2}}',
        "--output", str(tmp_path / "iid.jsonl"), "--dataset-csv", str(iid),
        "--dynamics-output-root", str(tmp_path / "dyn_iid"),
    ]) == 0
    explored, drawn = pd.read_csv(gp), pd.read_csv(iid)
    assert set(drawn["acquisition"]) == {INDEPENDENT}
    assert set(drawn["acquisition_law"]) == {
        '{"bounds":{"x0":[-2.0,2.0]},"distribution":"uniform","region":"custom"}'
    }
    assert set(explored["condition_signature"]) == set(drawn["condition_signature"])

    from tools.analysis.kde_reuse_evaluation import evaluate, resolve_signature

    frame = pd.concat([explored, drawn], ignore_index=True)
    result = evaluate(frame, features=["x0"], metric="x_terminal", bounds={"x0": (-2.0, 2.0)}, q=0.5,
                      confidence=0.95, signature=resolve_signature(frame, None))
    kde, dkw = result["kde_approximate"], result["independent_dkw"]
    assert kde["guarantee"] == "approximate_kde" and kde["used_by_acquisition"][EXPLORATION] == len(explored)
    assert dkw["guarantee"] == "dkw"
    assert dkw["used_rows"] == len(drawn) and dkw["used_by_acquisition"][EXPLORATION] == 0
