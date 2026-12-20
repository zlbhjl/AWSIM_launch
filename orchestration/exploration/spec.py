"""What a target tells the shared GP exploration (docs/exploration_unification_plan.md §3.1)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

import pandas as pd

from evaluation.gp_boundary import TrainingRules


@dataclass(frozen=True)
class ExplorationSpec:
    # How result rows become GP training data (evaluation/gp_boundary.py).
    training_rules: TrainingRules | None = None
    # Mask of result rows that are failed runs to try again near the same point
    # (None: no recovery).
    failed_rows: Callable[[pd.DataFrame], pd.Series] | None = None
    # Target-specific point rules for the extraction modes (jama_edge, ttc_edge,
    # worst_ttc, verify_consistency, boundary_gap): an object with EXTRACTORS,
    # summarize_boundary_gap_progress, classify_consistency, save_dataframe_to_csv.
    point_rules: object | None = None
    # Region names usable in --dkw-region when the region policy declares none
    # (evaluation/region_filter.py).
    region_vocabulary: object | None = None
    # Target-specific inputs fixed when a trial is issued, from (the trial's
    # input, its trial number, the experiment's base seed); for example the
    # SDE noise seed of the dynamics target. They are not GP features. A new
    # trial number gives a new value; a redelivered TestCase keeps its input.
    trial_inputs: Callable[[Mapping[str, object], int, int], Mapping[str, object]] | None = None
    # Observation-noise variance of the GP (the alpha added to the kernel's
    # diagonal). None keeps the default of evaluation/gp_boundary.py (0.01).
    # Targets whose 0/1 outcome is random at a fixed input can set a larger
    # value so that the GP does not follow each outcome near the boundary.
    gp_noise_variance: float | None = None


__all__ = ["ExplorationSpec"]
