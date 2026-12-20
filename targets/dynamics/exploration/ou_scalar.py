"""GP exploration of the scalar OU model (docs/targets/dynamics.md).

The exploration varies the initial state ``x0`` only. Everything else is a
fixed condition of the run: model, solver, step, horizon, coefficients and the
event. The label is ``c_event`` of the one-sided terminal exceedance; the same
run also records ``x_terminal``.

With ``sigma = 0`` the run is deterministic: without noise the SDE runner hands
the path to the ODE solver (targets/dynamics/runners/sde.py), so the terminal
state is ``exp(-theta T) x0`` (not the Euler--Maruyama ``(1 - theta h)^K x0``),
and with threshold 0 the true boundary is ``x0 = 0`` (``ou_scalar_noise_free``). With noise the event at a given ``x0`` is random;
the GP then only chooses where to sample next.
"""

SCENARIO_TYPE = "ou_scalar"
PARAM_RANGES = {"x0": (-2.0, 2.0)}
FIXED_PARAMS = {
    "model_id": "ou_scalar",
    "solver_kind": "sde",
    "model_params": {"theta": 1.0, "sigma": 1.0},
    "sde_dt_sec": 0.02,
    "horizon_sec": 1.0,
    "event": {"kind": "terminal_exceedance", "threshold": 0.0, "side": "upper", "state": "x"},
}
TARGET_PRIORITIES = ["c_event"]
# Stage 1 of the GP exploration: at least 10 uniform points, and until the first event.
INITIAL_EXPLORATION_LIMIT = 10
BINOMIAL_CI_TARGET = "c_event"
DKW_TARGET_METRIC = "x_terminal"
DKW_TARGET_METRICS = ["x_terminal"]
