"""What the PRISM target tells the shared GP exploration (orchestration/exploration/spec.py)."""

from __future__ import annotations

from collections.abc import Mapping

import pandas as pd

from evaluation.gp_boundary import TrainingRules
from orchestration.exploration.spec import ExplorationSpec
from orchestration.seeding import SDE_NOISE_STREAM, derive_seed

# Case kinds with a GP-exploration settings module.
EXPLORATION_SETTINGS = {
    "simple_reliability_dtmc": "targets.prism.exploration.simple_reliability_dtmc",
}

# The path of a trial is the target's own randomness. It uses the stream of the
# SDE noise (the target-internal stream), so it is independent of the candidate
# draws on the input stream.
PATH_STREAM = SDE_NOISE_STREAM


def path_trial_inputs(task_input: Mapping[str, object], trial_index: int, base_seed: int) -> dict[str, object]:
    """The path seed of a trial, from the experiment seed and the trial number."""
    if str(task_input.get("sampling_engine", "")) != "target_adapter":
        return {}
    return {"sampling_seed": derive_seed(int(base_seed), int(trial_index), PATH_STREAM)}


def successful_rows(frame: pd.DataFrame) -> pd.DataFrame:
    """Train only on successful runs: a failed or unjudged run is not a valid 0."""
    if "status" not in frame.columns:
        return frame
    return frame[frame["status"].astype(str) == "success"]


# The 0/1 outcome is random at a fixed input (SDE noise, sampled path), with the
# largest variance p(1 - p) = 0.25 on the boundary. The GP's observation-noise
# variance is set to that value so that it does not follow each outcome there.
GP_NOISE_VARIANCE = 0.25


PRISM_EXPLORATION_SPEC = ExplorationSpec(
    training_rules=TrainingRules(clean=successful_rows),
    trial_inputs=path_trial_inputs,
    gp_noise_variance=GP_NOISE_VARIANCE,
)

__all__ = [
    "EXPLORATION_SETTINGS",
    "GP_NOISE_VARIANCE",
    "PATH_STREAM",
    "PRISM_EXPLORATION_SPEC",
    "path_trial_inputs",
    "successful_rows",
]
