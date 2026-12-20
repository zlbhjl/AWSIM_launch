"""What the dynamics target tells the shared GP exploration (orchestration/exploration/spec.py)."""

from __future__ import annotations

from collections.abc import Mapping

import pandas as pd

from evaluation.gp_boundary import TrainingRules
from orchestration.exploration.spec import ExplorationSpec
from orchestration.seeding import SDE_NOISE_STREAM, derive_seed

# Case kinds with a GP-exploration settings module.
EXPLORATION_SETTINGS = {
    "ou_scalar": "targets.dynamics.exploration.ou_scalar",
}


def sde_trial_inputs(task_input: Mapping[str, object], trial_index: int, base_seed: int) -> dict[str, object]:
    """The SDE noise seed of a trial, from the experiment seed and the trial number.

    The same derivation as the IID sampling (orchestration/random_parameter_sampling.py),
    on the noise stream, so it is independent of the candidate draws (input stream).
    """
    if str(task_input.get("solver_kind", "ode")) != "sde":
        return {}
    return {"sde_seed": derive_seed(int(base_seed), int(trial_index), SDE_NOISE_STREAM)}


def successful_rows(frame: pd.DataFrame) -> pd.DataFrame:
    """Train only on successful runs: a failed or unjudged run is not a valid 0."""
    if "status" not in frame.columns:
        return frame
    return frame[frame["status"].astype(str) == "success"]


# The 0/1 outcome is random at a fixed input (SDE noise, sampled path), with the
# largest variance p(1 - p) = 0.25 on the boundary. The GP's observation-noise
# variance is set to that value so that it does not follow each outcome there.
GP_NOISE_VARIANCE = 0.25


DYNAMICS_EXPLORATION_SPEC = ExplorationSpec(
    training_rules=TrainingRules(clean=successful_rows),
    trial_inputs=sde_trial_inputs,
    gp_noise_variance=GP_NOISE_VARIANCE,
)

__all__ = [
    "DYNAMICS_EXPLORATION_SPEC",
    "EXPLORATION_SETTINGS",
    "GP_NOISE_VARIANCE",
    "sde_trial_inputs",
    "successful_rows",
]
