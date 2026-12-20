"""The OU exploration with sigma = 0: deterministic runs, true boundary at x0 = 0 (regression check)."""

from targets.dynamics.exploration.ou_scalar import *  # noqa: F401,F403
from targets.dynamics.exploration.ou_scalar import FIXED_PARAMS as _BASE

FIXED_PARAMS = {**_BASE, "model_params": {"theta": 1.0, "sigma": 0.0}}
