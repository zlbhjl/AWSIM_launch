import math

import numpy as np
import pandas as pd

from contracts.evaluation import EvaluationRecord
from contracts.execution import RunStatus
from contracts.statistics import StatisticalRequest
from evaluation.dkw import (
    DKWService,
    calculate_dkw_bounds,
    calculate_quantile_with_dkw,
    evaluate_and_summarize_dkw,
    evaluate_and_summarize_dkw_multiple,
    evaluate_statistical_request,
    evaluate_statistical_request_multiple,
    records_to_data_frame,
)


def _sample_df() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "loop_num": [1, 2, 3, 4],
            "dx0": [10.0, 11.0, 12.0, 13.0],
            "ego_speed": [30.0, 31.0, 32.0, 33.0],
            "c_collision": [0, 0, 0, 0],
            "min_ttc": [1.0, 2.0, 3.0, 4.0],
            "min_distance": [2.0, 3.0, 4.0, 5.0],
        }
    )


def test_calculate_dkw_bounds_returns_ecdf_payload() -> None:
    result = calculate_dkw_bounds(_sample_df(), target_column="min_ttc", delta=0.1)

    assert result is not None
    assert list(result["x"]) == [1.0, 2.0, 3.0, 4.0]
    assert len(result["ecdf"]) == 4
    assert result["sample_size"] == 4.0


def test_calculate_quantile_with_dkw_returns_quantile_interval() -> None:
    result = calculate_quantile_with_dkw(
        _sample_df(),
        target_column="min_ttc",
        q=0.5,
        delta=0.1,
    )

    assert result is not None
    assert result["estimate"] == 2.0
    assert result["lower_bound"] <= result["upper_bound"]


def test_evaluate_and_summarize_dkw_multiple_returns_metric_map() -> None:
    result = evaluate_and_summarize_dkw_multiple(
        _sample_df(),
        target_columns=["min_ttc", "min_distance"],
        q=0.5,
        delta_total=0.1,
    )

    assert result["status"] == "success"
    assert set(result["metrics"]) == {"min_ttc", "min_distance"}


def test_evaluate_and_summarize_dkw_rejects_small_dataset() -> None:
    result = evaluate_and_summarize_dkw(
        pd.DataFrame({"loop_num": [1], "min_ttc": [1.0]}),
        target_column="min_ttc",
    )

    assert result["status"] == "error"


def test_records_to_data_frame_flattens_evaluation_records() -> None:
    record = EvaluationRecord(
        case_id="case-1",
        target="awsim",
        case_kind="uturn",
        status=RunStatus.SUCCESS,
        input={"dx0": 10.0, "ego_speed": 30.0},
        output={"c_collision": 0, "min_ttc": 1.5},
        meta={"global_loop_num": 12, "task_reason": "STEP1"},
    )

    df = records_to_data_frame([record])

    assert df is not None
    assert df.iloc[0]["dx0"] == 10.0
    assert df.iloc[0]["min_ttc"] == 1.5
    assert df.iloc[0]["loop_num"] == 12
    assert df.iloc[0]["reason"] == "STEP1"


def test_evaluate_statistical_request_returns_statistical_report() -> None:
    request = StatisticalRequest(
        method="dkw",
        metric="min_ttc",
        confidence=0.9,
        target_width=3.5,
        options={"q": 0.5},
    )

    report = evaluate_statistical_request(_sample_df(), request)

    assert report.method == "dkw"
    assert report.metric == "min_ttc"
    assert report.sample_count == 4
    assert report.interval is not None
    assert report.diagnostics["status"] == "success"
    # n=4, delta=0.1: epsilon ~0.61 > q, so the lower bound is the support
    # (-inf) and four samples cannot meet any finite target width.
    assert report.interval[0] == float("-inf")
    assert report.next_action == "collect_more_samples"


def test_evaluate_statistical_request_multiple_splits_error_budget() -> None:
    request = StatisticalRequest(
        method="dkw",
        metric="min_ttc",
        confidence=0.9,
        options={"q": 0.5},
    )

    reports = evaluate_statistical_request_multiple(
        _sample_df(),
        metrics=["min_ttc", "min_distance"],
        request=request,
    )

    assert set(reports) == {"min_ttc", "min_distance"}
    assert reports["min_ttc"].diagnostics["confidence"] == 0.95
    assert reports["min_distance"].diagnostics["confidence"] == 0.95


def test_dkw_service_handles_evaluation_record_sequences() -> None:
    records = [
        EvaluationRecord(
            case_id=f"case-{index}",
            target="awsim",
            case_kind="uturn",
            status=RunStatus.SUCCESS,
            input={"dx0": 10.0 + index, "ego_speed": 30.0 + index},
            output={"c_collision": 0, "min_ttc": float(index + 1)},
            meta={"global_loop_num": index + 1},
        )
        for index in range(4)
    ]
    service = DKWService()
    request = StatisticalRequest(method="dkw", metric="min_ttc", options={"q": 0.5})

    report = service.evaluate_request(records, request)

    assert report.sample_count == 4
    assert report.estimate == 2.0


def test_calculate_dkw_bounds_returns_none_for_a_single_sample() -> None:
    # n=1 is a degenerate case for the searchsorted-based quantile lookup: the
    # single-element array always makes lower_index/upper_index resolve to
    # the same element, reporting a spurious width-0 "converged" interval
    # regardless of the true DKW margin. Treat it as "not enough data yet".
    frame = pd.DataFrame({"steps_to_failure_capped": [5.0], "status": ["success"]})

    result = calculate_dkw_bounds(frame, target_column="steps_to_failure_capped")

    assert result is None


def test_calculate_quantile_with_dkw_computes_a_genuine_interval_at_two_samples() -> None:
    frame = pd.DataFrame(
        {"steps_to_failure_capped": [1.0, 20.0], "status": ["success", "success"]}
    )

    result = calculate_quantile_with_dkw(frame, target_column="steps_to_failure_capped")

    assert result is not None
    assert result["sample_size"] == 2
    assert result["upper_bound"] - result["lower_bound"] > 0.0


def test_evaluate_request_reports_collect_more_samples_for_a_single_sample() -> None:
    frame = pd.DataFrame({"steps_to_failure_capped": [5.0], "status": ["success"]})
    request = StatisticalRequest(
        method="dkw",
        metric="steps_to_failure_capped",
        confidence=0.95,
        target_width=0.15,
        options={"epsilon": 0.15},
    )

    report = DKWService().evaluate_request(frame, request)

    assert report.next_action == "collect_more_samples"
    assert report.diagnostics["status"] == "pending"
    assert report.sample_count == 0


def test_dkw_minimum_value_is_request_policy_not_metric_name() -> None:
    frame = pd.DataFrame(
        {
            "steps_to_failure_capped": [-1, 3, 5, 7],
            "status": ["success", "success", "timeout", "success"],
        }
    )
    request = StatisticalRequest(
        method="dkw",
        metric="steps_to_failure_capped",
        options={"q": 0.5, "minimum_value": 0.0},
    )

    report = DKWService().evaluate_request(frame, request)

    # status=timeout (5) is dropped first, then minimum_value=0.0 drops -1,
    # leaving [3, 7] as the only valid samples.
    assert report.sample_count == 2
    assert report.estimate == 3
    assert report.diagnostics["minimum_value"] == 0.0


def test_classify_dkw_guarantee_holds_only_for_a_single_uniform_evaluation() -> None:
    from evaluation.dkw import classify_dkw_guarantee

    assert classify_dkw_guarantee(sequential=False, use_kde_weighting=False, mixed_samples=False) == "dkw"
    assert (
        classify_dkw_guarantee(sequential=True, use_kde_weighting=False, mixed_samples=False)
        == "approximate_sequential"
    )
    assert (
        classify_dkw_guarantee(sequential=True, use_kde_weighting=True, mixed_samples=True)
        == "approximate_sequential_kde"
    )
    assert (
        classify_dkw_guarantee(sequential=False, use_kde_weighting=True, mixed_samples=False)
        == "approximate_kde"
    )
    assert (
        classify_dkw_guarantee(sequential=False, use_kde_weighting=False, mixed_samples=True)
        == "none_mixed_samples"
    )


def test_evaluate_request_reports_raw_and_effective_sample_counts() -> None:
    request = StatisticalRequest(
        method="dkw",
        metric="min_ttc",
        confidence=0.9,
        target_width=3.5,
        options={"q": 0.5},
    )

    report = evaluate_statistical_request(_sample_df(), request)

    assert report.diagnostics["raw_sample_count"] == 4
    assert report.diagnostics["effective_sample_size"] == 4.0
    assert report.sample_count == 4


def test_evaluate_request_keeps_raw_count_when_kde_lowers_effective_size() -> None:
    df = pd.DataFrame(
        {
            "dx0": [10.0, 10.1, 10.2, 10.3, 10.4, 20.0],
            "ego_speed": [30.0, 30.1, 30.2, 30.3, 30.4, 39.0],
            "min_ttc": [1.0, 1.1, 1.2, 1.3, 1.4, 4.0],
        }
    )
    request = StatisticalRequest(
        method="dkw",
        metric="min_ttc",
        confidence=0.9,
        target_width=10.0,
        options={"q": 0.5, "use_kde_weighting": True},
    )

    report = DKWService(feature_names=["dx0", "ego_speed"]).evaluate_request(df, request)

    assert report.diagnostics["raw_sample_count"] == 6
    assert report.diagnostics["effective_sample_size"] < 6.0
    assert report.sample_count == int(report.diagnostics["effective_sample_size"])


def test_wide_band_extends_the_interval_to_the_support() -> None:
    # n=2: epsilon ~0.96. The quantile may lie below the smallest sample and
    # above the largest one, so the interval must not stop at 0.39 / 0.42.
    frame = pd.DataFrame({"t": [0.39, 0.42], "status": ["success"] * 2})

    with_support = calculate_quantile_with_dkw(frame, target_column="t", q=0.05, minimum_value=0.0)
    without_support = calculate_quantile_with_dkw(frame, target_column="t", q=0.05)

    assert with_support["lower_bound"] == 0.0
    assert with_support["upper_bound"] == math.inf
    assert without_support["lower_bound"] == -math.inf


def test_unweighted_interval_matches_the_order_statistic_formula() -> None:
    from evaluation.stopping_rules import dkw_quantile_interval

    rng = np.random.default_rng(0)
    for n in (2, 10, 100, 500, 800, 3000):
        values = rng.exponential(size=n)
        result = calculate_quantile_with_dkw(pd.DataFrame({"t": values}), target_column="t", q=0.05, delta=0.05)

        assert (result["lower_bound"], result["upper_bound"]) == dkw_quantile_interval(values, 0.05, 0.05)


def test_kde_weights_are_the_former_inverse_density_computation() -> None:
    """The shared KDE weights reproduce the computation calculate_dkw_bounds used inline (AWSIM uniform inputs)."""
    from scipy.stats import gaussian_kde
    from sklearn.preprocessing import StandardScaler

    from evaluation.dkw import KDE_OK, kde_inverse_density_weights

    rng = np.random.default_rng(3)
    features = ["dx0", "ego_speed", "npc_speed"]
    frame = pd.DataFrame({"dx0": rng.uniform(10, 25, 300), "ego_speed": rng.uniform(30, 40, 300),
                          "npc_speed": rng.uniform(10, 25, 300)})
    x_scaled = StandardScaler().fit_transform(frame[features].values).T
    density = np.clip(gaussian_kde(x_scaled).evaluate(x_scaled), 1e-10, None)
    expected = np.clip(1.0 / density, 0.0, np.percentile(1.0 / density, 99))
    expected /= expected.sum()

    result = kde_inverse_density_weights(frame, features)
    assert result.status == KDE_OK
    np.testing.assert_array_equal(result.weights, expected)


def test_kde_weights_say_why_they_cannot_be_computed() -> None:
    from evaluation.dkw import KDE_MISSING_INPUTS, KDE_SINGULAR, kde_inverse_density_weights

    constant = pd.DataFrame({"a": [1.0, 2.0, 3.0, 4.0], "b": [5.0, 5.0, 5.0, 5.0]})
    assert kde_inverse_density_weights(constant, ["a", "b"]).status == KDE_SINGULAR
    assert kde_inverse_density_weights(constant, ["a", "c"]).status == KDE_MISSING_INPUTS
    partial = pd.DataFrame({"a": [1.0, None, 3.0, 4.0]})
    assert kde_inverse_density_weights(partial, ["a"]).dropped_rows == 1

    report = DKWService(feature_names=["a", "b"]).evaluate_request(
        constant.assign(v=[1.0, 2.0, 3.0, 4.0]),
        StatisticalRequest(method="dkw", metric="v", confidence=0.95, options={"use_kde_weighting": True}),
    )
    assert report.next_action == "collect_more_samples"
    assert report.diagnostics["kde_status"] == KDE_SINGULAR
    assert "singular" in report.diagnostics["message"]


def _uniform_edge_case(rows: int = 5000, seed: int = 11) -> tuple[pd.DataFrame, float]:
    """Uniform inputs on [0, 1] whose 5% point of -log(1 - u) is set by rows at the edge u = 0."""
    rng = np.random.default_rng(seed)
    frame = pd.DataFrame({"u": rng.uniform(0.0, 1.0, rows)})
    frame["t"] = -np.log1p(-frame["u"])
    return frame, -math.log(0.95)


def _weighted_quantile(values: np.ndarray, weights: np.ndarray, q: float) -> float:
    order = np.argsort(values)
    return float(values[order][np.searchsorted(np.cumsum(weights[order]), q)])


def test_kde_reference_removes_the_edge_bias_of_the_inverse_density() -> None:
    """Without a reference the kernel mass lost outside [0, 1] over-weights the edge rows;
    smoothing the uniform target law with the same kernel cancels it."""
    from evaluation.dkw import KDE_OK, kde_inverse_density_weights

    frame, truth = _uniform_edge_case()
    edge = frame["u"].to_numpy() < 0.05
    plain = kde_inverse_density_weights(frame, ["u"])
    corrected = kde_inverse_density_weights(frame, ["u"], reference_bounds={"u": (0.0, 1.0)})
    assert plain.status == corrected.status == KDE_OK
    assert plain.reference == "none" and corrected.reference == "uniform_box"

    # Share of the weight on the rows with u < 0.05 (5% under the target law).
    assert plain.weights[edge].sum() > 0.065
    assert abs(corrected.weights[edge].sum() - 0.05) < 0.006
    t = frame["t"].to_numpy()
    assert _weighted_quantile(t, plain.weights, 0.05) < 0.04
    assert abs(_weighted_quantile(t, corrected.weights, 0.05) - truth) < 0.006
    # Away from the edges the correction changes nothing material (median of -log(1 - u) is log 2).
    assert abs(_weighted_quantile(t, corrected.weights, 0.5) - math.log(2.0)) < 0.05


def test_kde_reference_needs_valid_bounds_for_every_input() -> None:
    from evaluation.dkw import KDE_MISSING_REFERENCE, kde_inverse_density_weights

    frame, _ = _uniform_edge_case(rows=50)
    frame["v"] = np.linspace(0.0, 1.0, len(frame))
    assert kde_inverse_density_weights(frame, ["u", "v"], reference_bounds={"u": (0.0, 1.0)}).status == (
        KDE_MISSING_REFERENCE
    )
    assert kde_inverse_density_weights(frame, ["u"], reference_bounds={"u": (1.0, 1.0)}).status == (
        KDE_MISSING_REFERENCE
    )


def test_kde_reference_weights_are_reproducible() -> None:
    from evaluation.dkw import kde_inverse_density_weights

    frame, _ = _uniform_edge_case(rows=300)
    first = kde_inverse_density_weights(frame, ["u"], reference_bounds={"u": (0.0, 1.0)})
    second = kde_inverse_density_weights(frame, ["u"], reference_bounds={"u": (0.0, 1.0)})
    np.testing.assert_array_equal(first.weights, second.weights)


def test_service_targets_the_evaluated_bounds_or_its_input_ranges() -> None:
    from evaluation.dkw import resolve_kde_reference_bounds

    assert resolve_kde_reference_bounds(["u"], {"u": (0.0, 0.5)}, {"u": (0.0, 1.0)}) == {"u": (0.0, 0.5)}
    assert resolve_kde_reference_bounds(["u", "v"], {"u": (0.0, 0.5)}, {"u": (0.0, 1.0), "v": (0.0, 1.0)}) == {
        "u": (0.0, 1.0), "v": (0.0, 1.0)}
    assert resolve_kde_reference_bounds(["u"], None, None) is None

    frame, _ = _uniform_edge_case(rows=400)
    request = StatisticalRequest(method="dkw", metric="t", confidence=0.95, options={"use_kde_weighting": True})
    plain = DKWService(feature_names=["u"]).evaluate_request(frame, request)
    ranged = DKWService(feature_names=["u"], kde_reference_bounds={"u": (0.0, 1.0)}).evaluate_request(frame, request)
    assert plain.diagnostics["kde_reference"] == "none"
    assert ranged.diagnostics["kde_reference"] == "uniform_box"
