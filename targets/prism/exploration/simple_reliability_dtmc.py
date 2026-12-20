"""GP exploration of the three-state reliability DTMC (normal, degraded, failure).

The exploration varies one transition probability, ``p_degraded_failure``
(degraded -> failure), over [0, 0.3]. The other transitions keep the values of
the fixed-probability experiment (normal -> degraded 0.10, normal -> failure
0.01, degraded -> normal 0.30). Each trial generates one path of 20 steps from
the normal state with the PRISM target connection (``sampling_engine`` =
``target_adapter``); the label is ``c_failure`` (failure reached within 20
steps) and the same trial also records ``steps_to_failure_capped`` (21 when no
failure is reached).

The probability of failure within 20 steps increases with
``p_degraded_failure`` from about 14.5% at 0 to about 65.3% at 0.3; it is 50%
at about 0.1457, the true boundary.
"""

SCENARIO_TYPE = "simple_reliability_dtmc"
PARAM_RANGES = {"p_degraded_failure": (0.0, 0.3)}
FIXED_PARAMS = {
    "model": "simple_reliability_dtmc",
    "execution_kind": "sample_path",
    "sampling_engine": "target_adapter",
    "steps": 20,
    "p_normal_degrade": 0.10,
    "p_normal_failure": 0.01,
    "p_degraded_normal": 0.30,
}
TARGET_PRIORITIES = ["c_failure"]
# Stage 1 of the GP exploration: at least 10 uniform points, and until both judgements are seen.
INITIAL_EXPLORATION_LIMIT = 10
BINOMIAL_CI_TARGET = "c_failure"
DKW_TARGET_METRIC = "steps_to_failure_capped"
DKW_TARGET_METRICS = ["steps_to_failure_capped"]
