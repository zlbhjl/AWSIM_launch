"""The GP's observation-noise variance is a setting of each exploration target."""

from __future__ import annotations

import inspect
from types import SimpleNamespace

import pandas as pd

import orchestration.exploration.active_learning as active_learning
from evaluation.gp_boundary import fit_gp_boundary_model
from orchestration.exploration.active_learning import ActiveLearningStrategist
from orchestration.exploration.spec import ExplorationSpec
from targets.dynamics.exploration.spec import DYNAMICS_EXPLORATION_SPEC
from targets.prism.exploration.spec import PRISM_EXPLORATION_SPEC


def _fit_alpha(spec: ExplorationSpec, monkeypatch) -> object:
    seen: dict[str, object] = {}

    def fake_fit(df_dataset, **kwargs):
        seen.update(kwargs)
        return None

    monkeypatch.setattr(active_learning, "fit_gp_boundary_model", fake_fit)
    learner = SimpleNamespace(boundary_model_service=None, param_names=["x0"], spec=spec, boundary_model=None)
    ActiveLearningStrategist._train_boundary_model(learner, pd.DataFrame({"x0": [0.0], "c": [1]}), "c")
    return seen.get("alpha", inspect.signature(fit_gp_boundary_model).parameters["alpha"].default)


def test_the_default_stays_at_the_former_value(monkeypatch) -> None:
    assert ExplorationSpec().gp_noise_variance is None
    assert _fit_alpha(ExplorationSpec(), monkeypatch) == 0.01


def test_targets_with_random_outcomes_use_their_own_value(monkeypatch) -> None:
    assert _fit_alpha(DYNAMICS_EXPLORATION_SPEC, monkeypatch) == 0.25
    assert _fit_alpha(PRISM_EXPLORATION_SPEC, monkeypatch) == 0.25
