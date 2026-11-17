"""Exploration settings of the known_region target (both case kinds share the input space)."""

SCENARIO_TYPE = "known_region"
PARAM_RANGES = {"x1": (-1.0, 1.0), "x2": (-1.0, 1.0)}
FIXED_PARAMS = {}
TARGET_PRIORITIES = ["c_event"]
# Stage 1 of the GP exploration: at least 10 uniform points, and until the first event.
INITIAL_EXPLORATION_LIMIT = 10
BINOMIAL_CI_TARGET = "c_event"
