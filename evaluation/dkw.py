from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy.stats import gaussian_kde, qmc
from sklearn.preprocessing import StandardScaler

from contracts.evaluation import EvaluationRecord
from contracts.statistics import StatisticalReport, StatisticalRequest
from evaluation.stopping_rules import dkw_quantile_interval, empirical_quantile
from evaluation.region_filter import RegionVocabulary, filter_rows


def records_to_data_frame(
    records: Sequence[EvaluationRecord] | None,
) -> pd.DataFrame | None:
    if not records:
        return None

    rows: list[dict[str, object]] = []
    for record in records:
        row: dict[str, object] = {}
        row.update(dict(record.input))
        row.update(dict(record.output))
        row["case_id"] = record.case_id
        row["target"] = record.target
        row["case_kind"] = record.case_kind
        row["status"] = record.status.value

        task_reason = record.meta.get("task_reason")
        if task_reason is not None:
            row["reason"] = task_reason

        for loop_key in ("global_loop_num", "loop_num", "history_loop_num"):
            loop_value = record.meta.get(loop_key)
            if loop_value is not None:
                row["loop_num"] = loop_value
                break

        rows.append(row)

    if not rows:
        return None
    return pd.DataFrame(rows)


def _ensure_data_frame(
    data: pd.DataFrame | Sequence[EvaluationRecord] | None,
) -> pd.DataFrame | None:
    if data is None:
        return None
    if isinstance(data, pd.DataFrame):
        return data
    return records_to_data_frame(data)


def resolve_kde_reference_bounds(
    feature_names: Sequence[str] | None,
    request_bounds: Mapping[str, tuple[float, float]] | None,
    default: Mapping[str, tuple[float, float]] | None,
) -> dict[str, tuple[float, float]] | None:
    """The box whose uniform law the KDE weights target: the evaluated bounds when
    they cover every input, otherwise ``default`` (the target's input ranges)."""
    names = list(feature_names or [])
    if request_bounds and names and all(name in request_bounds for name in names):
        return {name: tuple(request_bounds[name]) for name in names}
    return dict(default) if default else None


def _resolve_target_width(request: StatisticalRequest, epsilon: float | None) -> float | None:
    if request.target_width is not None:
        return request.target_width
    if epsilon is not None:
        return float(epsilon)
    return None


@dataclass(slots=True)
class DKWService:
    feature_names: list[str] | None = None
    # Input ranges of the law the KDE weights reweight toward (uniform on this box).
    # A request's own bounds, when they cover every input, take precedence.
    kde_reference_bounds: dict[str, tuple[float, float]] | None = None

    def _kde_reference(self, request_bounds: Mapping[str, tuple[float, float]] | None):
        return resolve_kde_reference_bounds(self.feature_names, request_bounds, self.kde_reference_bounds)

    def evaluate_request(
        self,
        data: pd.DataFrame | Sequence[EvaluationRecord] | None,
        request: StatisticalRequest,
    ) -> StatisticalReport:
        q = float(request.options.get("q", 0.05))
        use_kde_weighting = bool(request.options.get("use_kde_weighting", False))
        region = str(request.options.get("region", "custom"))
        vocabulary = request.options.get("region_vocabulary")
        stage_target_samples = request.options.get("stage_target_samples")
        resolved_stage_target_samples = (
            int(stage_target_samples) if stage_target_samples is not None else None
        )
        epsilon = (
            float(request.options["epsilon"])
            if "epsilon" in request.options
            else None
        )
        minimum_value = request.options.get("minimum_value")
        resolved_minimum_value = (
            float(minimum_value) if minimum_value is not None else None
        )
        df = _ensure_data_frame(data)
        has_any_rows = df is not None and not df.empty
        has_target_column = bool(has_any_rows and request.metric in df.columns)
        kde_diagnostics: dict[str, object] = {}
        result = calculate_quantile_with_dkw(
            df,
            target_column=request.metric,
            q=q,
            delta=1.0 - request.confidence,
            bounds=request.bounds,
            region=region,
            vocabulary=vocabulary,
            use_kde_weighting=use_kde_weighting,
            feature_names=self.feature_names,
            minimum_value=resolved_minimum_value,
            diagnostics=kde_diagnostics,
            kde_reference_bounds=self._kde_reference(request.bounds) if use_kde_weighting else None,
        )
        target_width = _resolve_target_width(request, epsilon)
        if not result:
            if not has_any_rows or has_target_column:
                return StatisticalReport(
                    method=request.method,
                    metric=request.metric,
                    sample_count=0,
                    estimate=None,
                    interval=None,
                    sufficient=False,
                    next_action="collect_more_samples",
                    diagnostics={
                        "status": "pending",
                        # A KDE that cannot be estimated yet (too few rows for the inputs'
                        # dimension, a constant input) also waits; its cause is reported.
                        "message": (
                            f"KDE weights could not be computed yet: {kde_diagnostics['kde_message']}"
                            if kde_diagnostics.get("kde_message")
                            else "Fewer than 2 DKW samples are available yet."
                        ),
                        "q": q,
                        "confidence": request.confidence,
                        "region": region,
                        "use_kde_weighting": use_kde_weighting,
                        "target_width": target_width,
                        **kde_diagnostics,
                    },
                )
            return StatisticalReport(
                method=request.method,
                metric=request.metric,
                sample_count=0,
                estimate=None,
                interval=None,
                sufficient=False,
                next_action="error",
                diagnostics={
                    "status": "error",
                    "message": "DKW evaluation could not be computed.",
                    "q": q,
                    "confidence": request.confidence,
                    "region": region,
                    "use_kde_weighting": use_kde_weighting,
                    "target_width": target_width,
                    **kde_diagnostics,
                },
            )

        interval = (result["lower_bound"], result["upper_bound"])
        interval_width = float(result["upper_bound"] - result["lower_bound"])
        sufficient = target_width is not None and interval_width <= target_width
        if sufficient:
            next_action = "stop"
        elif (
            resolved_stage_target_samples is not None
            and int(result["sample_size"]) >= resolved_stage_target_samples
        ):
            next_action = "advance_stage"
        else:
            next_action = "collect_more_samples"
        return StatisticalReport(
            method=request.method,
            metric=request.metric,
            sample_count=int(result["sample_size"]),
            estimate=result["estimate"],
            interval=interval,
            sufficient=sufficient,
            next_action=next_action,
            diagnostics={
                "status": "success",
                "q": q,
                "confidence": request.confidence,
                "delta": 1.0 - request.confidence,
                "target_width": target_width,
                "interval_width": interval_width,
                "region": region,
                "use_kde_weighting": use_kde_weighting,
                # sample_count は互換性のため従来どおり (KDE 時は有効標本数を整数化した値)。
                "raw_sample_count": int(result["raw_sample_count"]),
                "effective_sample_size": float(result["sample_size"]),
                "stage_target_samples": resolved_stage_target_samples,
                "minimum_value": resolved_minimum_value,
                "filtered_df": result["filtered_df"],
                **kde_diagnostics,
            },
        )

    def evaluate_request_multiple(
        self,
        data: pd.DataFrame | Sequence[EvaluationRecord] | None,
        *,
        metrics: Sequence[str],
        request: StatisticalRequest,
    ) -> dict[str, StatisticalReport]:
        if not metrics:
            return {}

        total_delta = 1.0 - request.confidence
        per_metric_confidence = 1.0 - (total_delta / len(metrics))
        reports: dict[str, StatisticalReport] = {}
        for metric in metrics:
            metric_request = StatisticalRequest(
                method=request.method,
                metric=metric,
                bounds=request.bounds,
                confidence=per_metric_confidence,
                target_width=request.target_width,
                options=request.options,
            )
            reports[metric] = self.evaluate_request(data, metric_request)
        return reports

    def evaluate_request_multiple_summary(
        self,
        data: pd.DataFrame | Sequence[EvaluationRecord] | None,
        *,
        metrics: Sequence[str],
        request: StatisticalRequest,
    ) -> dict[str, object]:
        reports = self.evaluate_request_multiple(
            data,
            metrics=metrics,
            request=request,
        )
        if not reports:
            return {
                "status": "error",
                "next_action": "error",
                "reports": {},
                "sample_count": 0,
            }

        if any(report.next_action == "error" for report in reports.values()):
            next_action = "error"
        elif all(report.next_action == "stop" for report in reports.values()):
            next_action = "stop"
        elif all(
            report.next_action in {"stop", "advance_stage"}
            for report in reports.values()
        ) and any(
            report.next_action == "advance_stage" for report in reports.values()
        ):
            next_action = "advance_stage"
        else:
            next_action = "collect_more_samples"

        sample_count = min(report.sample_count for report in reports.values())
        return {
            "status": "success",
            "next_action": next_action,
            "reports": reports,
            "sample_count": sample_count,
        }


DKW_GUARANTEE_DKW = "dkw"
DKW_GUARANTEE_APPROXIMATE_SEQUENTIAL = "approximate_sequential"
DKW_GUARANTEE_APPROXIMATE_SEQUENTIAL_KDE = "approximate_sequential_kde"
DKW_GUARANTEE_APPROXIMATE_KDE = "approximate_kde"
DKW_GUARANTEE_NONE_MIXED_SAMPLES = "none_mixed_samples"


def classify_dkw_guarantee(
    *,
    sequential: bool,
    use_kde_weighting: bool,
    mixed_samples: bool,
) -> str:
    """Classify whether the DKW inequality's guarantee applies to an evaluation.

    The guarantee holds for samples drawn uniformly and independently from the
    target region (``dkw``), evaluated either once or once per stage with the
    error budget split across stages (``--mode dkw``). ``sequential`` marks
    evaluations repeated without splitting the budget, which are not covered. KDE weights are estimated and clipped, so they are an empirical
    correction. Unweighted samples that were not drawn uniformly (for example,
    exploration data) give no guarantee.
    """
    if use_kde_weighting:
        return (
            DKW_GUARANTEE_APPROXIMATE_SEQUENTIAL_KDE
            if sequential
            else DKW_GUARANTEE_APPROXIMATE_KDE
        )
    if mixed_samples:
        return DKW_GUARANTEE_NONE_MIXED_SAMPLES
    if sequential:
        return DKW_GUARANTEE_APPROXIMATE_SEQUENTIAL
    return DKW_GUARANTEE_DKW


KDE_OK = "ok"
KDE_MISSING_INPUTS = "missing_inputs"
KDE_TOO_FEW_ROWS = "too_few_rows"
KDE_SINGULAR = "singular_covariance"
KDE_FAILED = "failed"


KDE_MISSING_REFERENCE = "missing_reference_bounds"
KDE_REFERENCE_POINTS_LOG2 = 14  # 16,384 quasi-random points of the reference law


@dataclass(frozen=True)
class KDEWeights:
    """Normalised density-ratio weights of the rows in ``index`` (``None`` when they could not be computed)."""

    weights: np.ndarray | None
    index: pd.Index
    status: str
    message: str = ""
    dropped_rows: int = 0
    reference: str = "none"

    def describe(self) -> dict[str, object]:
        out: dict[str, object] = {"kde_status": self.status, "kde_rows": int(len(self.index)),
                                  "kde_dropped_rows": int(self.dropped_rows), "kde_reference": self.reference}
        if self.message:
            out["kde_message"] = self.message
        if self.weights is not None:
            out["kde_max_weight"] = float(np.max(self.weights))
            out["kde_effective_sample_size"] = float(1.0 / np.sum(self.weights**2))
        return out


def _gaussian_kernel_mean(points: np.ndarray, centres: np.ndarray, covariance: np.ndarray) -> np.ndarray:
    """Mean over ``centres`` (d x m) of the Gaussian kernel with ``covariance`` at ``points`` (d x n)."""
    chol = np.linalg.cholesky(covariance)
    y = np.linalg.solve(chol, points)
    z = np.linalg.solve(chol, centres)
    y_sq = np.sum(y**2, axis=0)[:, None]
    total = np.zeros(points.shape[1])
    for start in range(0, z.shape[1], 1024):
        block = z[:, start:start + 1024]
        sq = np.maximum(y_sq + np.sum(block**2, axis=0)[None, :] - 2.0 * (y.T @ block), 0.0)
        total += np.exp(-0.5 * sq).sum(axis=1)
    norm = (2.0 * np.pi) ** (points.shape[0] / 2.0) * np.prod(np.diag(chol))
    return total / (z.shape[1] * norm)


def kde_inverse_density_weights(
    frame: pd.DataFrame,
    feature_names: Sequence[str],
    *,
    reference_bounds: Mapping[str, tuple[float, float]] | None = None,
    reference_seed: int = 0,
) -> KDEWeights:
    """Weights that reweight rows toward a uniform input law (an approximation).

    The inputs are standardised and their density ``q`` is estimated with a
    Gaussian KDE. The weight of a row is the density ratio ``p / q`` of the
    target law ``p`` to the law the rows were drawn from, clipped at the 99th
    percentile and normalised to sum to one.

    With ``reference_bounds`` the target law is uniform on that box, and ``p``
    is smoothed with the same kernel as ``q`` (its density is the mean kernel
    over quasi-random points of the box). The KDE of ``q`` loses the kernel
    mass that falls outside the input range, so rows near an edge would get too
    much weight; smoothing ``p`` in the same way loses the same mass, which
    cancels in the ratio.

    Without ``reference_bounds`` the target is uniform over the rows' span and
    ``p`` is taken as constant (``1 / q``), which over-weights rows near the
    edges of the input range. This is kept to reproduce earlier results.

    Rows with a missing or non-numeric input are left out (``dropped_rows``).
    The status says why no weights could be computed.
    """
    names = list(feature_names)
    missing = [name for name in names if name not in frame.columns]
    if missing:
        return KDEWeights(None, pd.Index([]), KDE_MISSING_INPUTS, f"input columns missing: {missing}",
                          dropped_rows=len(frame))
    inputs = frame[names].apply(pd.to_numeric, errors="coerce")
    complete = inputs.dropna()
    dropped = int(len(inputs) - len(complete))
    if complete.empty:
        return KDEWeights(None, complete.index, KDE_MISSING_INPUTS, "no row has every input", dropped)
    if len(complete) < 2:
        return KDEWeights(None, complete.index, KDE_TOO_FEW_ROWS, "a KDE needs at least 2 rows", dropped)
    box: np.ndarray | None = None
    if reference_bounds is not None:
        absent = [name for name in names if name not in reference_bounds]
        if absent:
            return KDEWeights(None, complete.index, KDE_MISSING_REFERENCE,
                              f"reference bounds missing for: {absent}", dropped)
        box = np.array([[float(reference_bounds[name][0]), float(reference_bounds[name][1])] for name in names])
        if not np.all(np.isfinite(box)) or np.any(box[:, 1] <= box[:, 0]):
            return KDEWeights(None, complete.index, KDE_MISSING_REFERENCE,
                              f"reference bounds must be finite with low < high: {dict(reference_bounds)}", dropped)
    try:
        scaler = StandardScaler().fit(complete.values)
        x_scaled = scaler.transform(complete.values).T
        kde = gaussian_kde(x_scaled)
        if box is None:
            density = np.clip(kde.evaluate(x_scaled), 1e-10, None)
            weights = 1.0 / density
            reference = "none"
        else:
            unit = qmc.Sobol(d=len(names), scramble=True, seed=reference_seed).random_base2(KDE_REFERENCE_POINTS_LOG2)
            points = box[:, 0] + unit * (box[:, 1] - box[:, 0])
            reference_scaled = scaler.transform(points).T
            covariance = np.asarray(kde.covariance, dtype=float)
            density = np.clip(_gaussian_kernel_mean(x_scaled, x_scaled, covariance), 1e-10, None)
            weights = _gaussian_kernel_mean(x_scaled, reference_scaled, covariance) / density
            reference = "uniform_box"
    except np.linalg.LinAlgError as exc:
        return KDEWeights(None, complete.index, KDE_SINGULAR,
                          f"the inputs' covariance is singular (an input is constant or inputs are collinear): {exc}",
                          dropped)
    except Exception as exc:  # noqa: BLE001 - reported, not raised (the caller reports no interval)
        return KDEWeights(None, complete.index, KDE_FAILED, f"{type(exc).__name__}: {exc}", dropped)
    clip_value = np.percentile(weights, 99)
    weights = np.clip(weights, 0.0, clip_value)
    total = float(np.sum(weights))
    if not total > 0.0:
        return KDEWeights(None, complete.index, KDE_FAILED, "every row lies outside the reference bounds", dropped)
    weights = weights / total
    return KDEWeights(weights, complete.index, KDE_OK, dropped_rows=dropped, reference=reference)


def calculate_dkw_bounds(
    df: pd.DataFrame | None,
    *,
    target_column: str,
    delta: float = 0.05,
    bounds: dict[str, tuple[float, float]] | None = None,
    region: str = "custom",
    vocabulary: RegionVocabulary | None = None,
    use_kde_weighting: bool = False,
    feature_names: Sequence[str] | None = None,
    minimum_value: float | None = None,
    diagnostics: dict[str, object] | None = None,
    kde_reference_bounds: Mapping[str, tuple[float, float]] | None = None,
) -> dict[str, object] | None:
    """The (weighted) empirical CDF of ``target_column`` and its DKW band.

    With ``use_kde_weighting`` the rows are weighted by the inverse of their
    input density estimated by KDE (:func:`kde_inverse_density_weights`), toward
    the uniform law on ``kde_reference_bounds`` when given; the weights are
    estimated and clipped, so the band is an approximation. A
    ``diagnostics`` dict, when given, receives the KDE status (why the weights
    could not be computed, if they could not).
    """
    if df is None or df.empty or target_column not in df.columns:
        return None

    try:
        filtered_df = filter_rows(
            df.copy(),
            region=region,
            vocabulary=vocabulary,
            bounds=bounds,
        )
    except Exception:
        return None

    if "status" in filtered_df.columns:
        status_series = filtered_df["status"].fillna("").astype(str).str.lower()
        filtered_df = filtered_df[status_series.eq("success")]

    data = pd.to_numeric(filtered_df[target_column], errors="coerce").dropna()
    if minimum_value is not None:
        data = data[data >= float(minimum_value)]
    data = data.replace([np.inf, -np.inf], [5.0, -5.0])
    filtered_df = filtered_df.loc[data.index].copy()

    sample_size = len(data)
    # n=1 is a degenerate case for the searchsorted-based quantile lookup
    # below (evaluate_and_summarize_dkw and calculate_quantile_with_dkw both
    # build a single-element array to search in, so lower_index/upper_index
    # always resolve to the same element regardless of the true DKW margin -
    # it looks like a tight, "converged" interval width of 0 when in fact a
    # single sample says nothing about the quantile's true uncertainty).
    # Treating n<2 as "no result yet" (same as EBStop's own n<2 guard) lets
    # the caller report "collect_more_samples" instead of a spurious stop.
    if sample_size < 2:
        return None

    y_values = data.values
    valid_indices = data.index

    if use_kde_weighting and sample_size > 1:
        if not feature_names:
            raise ValueError("feature_names is required when use_kde_weighting=True")
        kde = kde_inverse_density_weights(
            filtered_df.loc[valid_indices], feature_names, reference_bounds=kde_reference_bounds
        )
        if diagnostics is not None:
            diagnostics.update(kde.describe())
        if kde.weights is None:
            return None
        try:
            data = data.loc[kde.index]
            y_values = data.values
            weights = kde.weights

            sort_idx = np.argsort(y_values)
            x_sorted = y_values[sort_idx]
            weights_sorted = weights[sort_idx]
            ecdf = np.cumsum(weights_sorted)
            effective_sample_size = float(1.0 / np.sum(weights**2))
        except Exception:
            return None
    else:
        x_sorted = np.sort(y_values)
        ecdf = np.arange(1, sample_size + 1) / sample_size
        effective_sample_size = float(sample_size)

    delta_margin = float(np.sqrt(np.log(2.0 / delta) / (2 * effective_sample_size)))
    lower_bound = np.maximum(ecdf - delta_margin, 0.0)
    upper_bound = np.minimum(ecdf + delta_margin, 1.0)

    return {
        "x": x_sorted,
        "ecdf": ecdf,
        "lower_bound": lower_bound,
        "upper_bound": upper_bound,
        "delta": delta,
        "delta_margin": delta_margin,
        "sample_size": effective_sample_size,
        "raw_sample_count": int(sample_size),
        "filtered_df": filtered_df,
    }


def calculate_quantile_with_dkw(
    df: pd.DataFrame | None,
    *,
    target_column: str,
    q: float = 0.05,
    delta: float = 0.05,
    bounds: dict[str, tuple[float, float]] | None = None,
    region: str = "custom",
    vocabulary: RegionVocabulary | None = None,
    use_kde_weighting: bool = False,
    feature_names: Sequence[str] | None = None,
    minimum_value: float | None = None,
    diagnostics: dict[str, object] | None = None,
    kde_reference_bounds: Mapping[str, tuple[float, float]] | None = None,
) -> dict[str, object] | None:
    dkw_bounds = calculate_dkw_bounds(
        df,
        target_column=target_column,
        delta=delta,
        bounds=bounds,
        region=region,
        vocabulary=vocabulary,
        use_kde_weighting=use_kde_weighting,
        feature_names=feature_names,
        minimum_value=minimum_value,
        diagnostics=diagnostics,
        kde_reference_bounds=kde_reference_bounds,
    )
    if dkw_bounds is None:
        return None

    x = dkw_bounds["x"]
    ecdf = dkw_bounds["ecdf"]
    upper = dkw_bounds["upper_bound"]
    lower = dkw_bounds["lower_bound"]

    estimate_index = np.searchsorted(ecdf, q)
    lower_index = np.searchsorted(upper, q)
    upper_index = np.searchsorted(lower, q)

    # The band F_n +/- epsilon also constrains F outside the samples: below
    # the smallest sample the upper band is epsilon, so when epsilon >= q the
    # quantile may lie anywhere down to the lower support; when the lower band
    # never reaches q, it may lie anywhere above the largest sample
    # (Howard & Ramdas 2022, eq. 14).
    lower_support = -np.inf if minimum_value is None else float(minimum_value)
    if use_kde_weighting:
        lower_bound = lower_support if dkw_bounds["delta_margin"] >= q else x[lower_index]
        upper_bound = x[upper_index] if upper_index < len(x) else np.inf
        estimate = x[estimate_index] if estimate_index < len(x) else x[-1]
    else:
        # Unweighted samples use the same interval and estimate as the stopping rules.
        lower_bound, upper_bound = dkw_quantile_interval(x, q, delta, lower_support=lower_support)
        estimate = empirical_quantile(x, q)

    return {
        "q": q,
        "confidence_level": 1 - delta,
        "estimate": estimate,
        "lower_bound": lower_bound,
        "upper_bound": upper_bound,
        "sample_size": dkw_bounds["sample_size"],
        "raw_sample_count": dkw_bounds["raw_sample_count"],
        "filtered_df": dkw_bounds["filtered_df"],
    }


def evaluate_and_summarize_dkw(
    df: pd.DataFrame | None,
    *,
    target_column: str,
    q: float = 0.05,
    delta: float = 0.05,
    epsilon: float = 0.15,
) -> dict[str, object]:
    if df is None or df.empty or len(df) < 2:
        return {"status": "error", "message": "評価対象のデータが不足しています(2件以上必要)。"}

    bounds_result = calculate_quantile_with_dkw(
        df,
        target_column=target_column,
        q=q,
        delta=delta,
    )
    if not bounds_result:
        return {"status": "error", "message": "DKW評価を実行できませんでした。"}

    return {
        "status": "success",
        "q": q,
        "delta": delta,
        "epsilon": epsilon,
        "estimate": bounds_result["estimate"],
        "lower_bound": bounds_result["lower_bound"],
        "upper_bound": bounds_result["upper_bound"],
        "interval_width": bounds_result["upper_bound"] - bounds_result["lower_bound"],
        "sample_size": bounds_result["sample_size"],
    }


def evaluate_and_summarize_dkw_multiple(
    df: pd.DataFrame | None,
    *,
    target_columns: Sequence[str],
    q: float = 0.05,
    delta_total: float = 0.05,
    epsilon: float = 0.15,
    use_kde_weighting: bool = False,
    region: str = "custom",
    vocabulary: RegionVocabulary | None = None,
    bounds: dict[str, tuple[float, float]] | None = None,
    feature_names: Sequence[str] | None = None,
    kde_reference_bounds: Mapping[str, tuple[float, float]] | None = None,
) -> dict[str, object]:
    if df is None or df.empty or len(df) < 2:
        return {"status": "error", "message": "評価対象のデータが不足しています(2件以上必要)。"}
    if len(target_columns) == 0:
        return {"status": "error", "message": "評価対象の指標が指定されていません。"}

    delta_i = delta_total / len(target_columns)
    results = {"status": "success", "metrics": {}, "epsilon": epsilon, "delta_total": delta_total}
    for target in target_columns:
        bounds_result = calculate_quantile_with_dkw(
            df,
            target_column=target,
            q=q,
            delta=delta_i,
            use_kde_weighting=use_kde_weighting,
            region=region,
            vocabulary=vocabulary,
            bounds=bounds,
            feature_names=feature_names,
            kde_reference_bounds=kde_reference_bounds,
        )
        if not bounds_result:
            return {
                "status": "error",
                "message": f"指標 '{target}' のDKW評価に失敗しました。有効なサンプルが不足しています。",
            }
        results["metrics"][target] = {
            "estimate": bounds_result["estimate"],
            "lower_bound": bounds_result["lower_bound"],
            "upper_bound": bounds_result["upper_bound"],
            "interval_width": bounds_result["upper_bound"] - bounds_result["lower_bound"],
            "sample_size": bounds_result["sample_size"],
            "filtered_df": bounds_result["filtered_df"],
        }
    return results


def evaluate_statistical_request(
    data: pd.DataFrame | Sequence[EvaluationRecord] | None,
    request: StatisticalRequest,
    *,
    feature_names: Sequence[str] | None = None,
) -> StatisticalReport:
    return DKWService(
        feature_names=list(feature_names) if feature_names is not None else None
    ).evaluate_request(data, request)


def evaluate_statistical_request_multiple(
    data: pd.DataFrame | Sequence[EvaluationRecord] | None,
    *,
    metrics: Sequence[str],
    request: StatisticalRequest,
    feature_names: Sequence[str] | None = None,
) -> dict[str, StatisticalReport]:
    return DKWService(
        feature_names=list(feature_names) if feature_names is not None else None
    ).evaluate_request_multiple(
        data,
        metrics=metrics,
        request=request,
    )


def evaluate_statistical_request_multiple_summary(
    data: pd.DataFrame | Sequence[EvaluationRecord] | None,
    *,
    metrics: Sequence[str],
    request: StatisticalRequest,
    feature_names: Sequence[str] | None = None,
) -> dict[str, object]:
    return DKWService(
        feature_names=list(feature_names) if feature_names is not None else None
    ).evaluate_request_multiple_summary(
        data,
        metrics=metrics,
        request=request,
    )


__all__ = [
    "KDEWeights",
    "KDE_MISSING_REFERENCE",
    "resolve_kde_reference_bounds",
    "kde_inverse_density_weights",
    "DKW_GUARANTEE_APPROXIMATE_KDE",
    "DKW_GUARANTEE_APPROXIMATE_SEQUENTIAL",
    "DKW_GUARANTEE_APPROXIMATE_SEQUENTIAL_KDE",
    "DKW_GUARANTEE_DKW",
    "DKW_GUARANTEE_NONE_MIXED_SAMPLES",
    "DKWService",
    "classify_dkw_guarantee",
    "calculate_dkw_bounds",
    "calculate_quantile_with_dkw",
    "evaluate_and_summarize_dkw",
    "evaluate_and_summarize_dkw_multiple",
    "evaluate_statistical_request",
    "evaluate_statistical_request_multiple",
    "evaluate_statistical_request_multiple_summary",
    "records_to_data_frame",
]
