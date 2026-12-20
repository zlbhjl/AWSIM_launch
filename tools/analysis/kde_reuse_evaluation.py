"""KDE-weighted reuse and the independent-sample DKW, side by side, for any target's datasets.

See docs/targets/dynamics.md. The question is the
distribution (a quantile) of an observed value when the inputs are drawn
uniformly from ``--bounds`` under one set of fixed conditions. From the same
rows two results are reported, kept apart:

- ``kde_approximate``: every row of these conditions inside the range
  (exploration trials, independent draws and rows whose acquisition was not
  recorded), weighted by the inverse of their KDE input density. The weights
  are estimated and clipped and the exploration trials are not independent, so
  the interval is an approximation without the DKW guarantee.
- ``independent_dkw``: only the rows recorded as independent uniform draws from
  exactly this law under these conditions. One evaluation at the sample size
  given, so the DKW interval holds at ``--confidence``.

Both go through the same evaluation (evaluation/dkw.py ``DKWService``). The
rows are chosen by their recorded acquisition (contracts/acquisition.py),
never by their reason text.

Example (dynamics OU: GP exploration plus independent uniform samples)::

    python3 -m tools.analysis.kde_reuse_evaluation \\
      --dataset gp/ds.csv --dataset iid/ds.csv \\
      --features x0 --metric x_terminal --bounds '{"x0": [-2, 2]}' --q 0.05 --output kde.json
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

import pandas as pd

from contracts.acquisition import (
    CONDITION_SIGNATURE,
    acquisition_counts,
    select_for_evaluation,
    uniform_law,
)
from contracts.statistics import StatisticalRequest
from evaluation.dkw import DKWService, classify_dkw_guarantee


def _read(paths: Sequence[str]) -> pd.DataFrame:
    frames = []
    for path in paths:
        frame = pd.read_csv(Path(path).expanduser())
        frames.append(frame.assign(source_dataset=str(path)))
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def resolve_signature(frame: pd.DataFrame, given: str | None) -> str | None:
    """The fixed conditions to evaluate: the given ones, else the only ones recorded."""
    if given:
        return given
    if CONDITION_SIGNATURE not in frame.columns:
        return None
    recorded = sorted({str(value) for value in frame[CONDITION_SIGNATURE].dropna() if str(value)})
    if len(recorded) > 1:
        raise ValueError(
            f"the datasets hold rows of {len(recorded)} different fixed conditions {recorded}; "
            "choose one with --condition-signature"
        )
    return recorded[0] if recorded else None


def _summary(report, *, use_kde_weighting: bool, sequential: bool = False) -> dict[str, object]:
    diagnostics = dict(report.diagnostics)
    used = diagnostics.pop("filtered_df", None)
    guarantee = (
        classify_dkw_guarantee(sequential=sequential, use_kde_weighting=use_kde_weighting, mixed_samples=False)
        if diagnostics.get("status") == "success" else None
    )
    out: dict[str, object] = {
        "status": diagnostics.get("status"),
        "message": diagnostics.get("message"),
        "guarantee": guarantee,
        "approximate": use_kde_weighting,
        "estimate": None if report.estimate is None else float(report.estimate),
        "interval": None if report.interval is None else [float(report.interval[0]), float(report.interval[1])],
        "interval_width": diagnostics.get("interval_width"),
        "confidence": diagnostics.get("confidence"),
        # Actual rows used, and (with weights) the effective sample size apart from it.
        "used_rows": diagnostics.get("raw_sample_count", 0),
        "effective_sample_size": diagnostics.get("effective_sample_size"),
        "used_by_acquisition": acquisition_counts(used if isinstance(used, pd.DataFrame) else None),
    }
    for key in ("kde_status", "kde_message", "kde_rows", "kde_dropped_rows", "kde_max_weight"):
        if key in diagnostics:
            out[key] = diagnostics[key]
    return out


def evaluate(
    frame: pd.DataFrame,
    *,
    features: Sequence[str],
    metric: str,
    bounds: dict[str, tuple[float, float]],
    q: float,
    confidence: float,
    signature: str | None,
    minimum_value: float | None = None,
) -> dict[str, object]:
    law = uniform_law(bounds)
    service = DKWService(feature_names=list(features))
    result: dict[str, object] = {
        "question": {
            "metric": metric, "quantile": q, "confidence": confidence,
            "input_law": json.loads(law), "condition_signature": signature, "features": list(features),
        },
    }
    for name, independent_only, use_kde in (("kde_approximate", False, True), ("independent_dkw", True, False)):
        rows, selection = select_for_evaluation(frame, law=law, signature=signature,
                                                independent_only=independent_only)
        failed = int((~rows["status"].astype(str).str.lower().eq("success")).sum()) if "status" in rows else 0
        report = service.evaluate_request(rows, StatisticalRequest(
            method="dkw", metric=metric, bounds=dict(bounds), confidence=confidence,
            options={"q": q, "region": "custom", "use_kde_weighting": use_kde, "minimum_value": minimum_value},
        ))
        summary = _summary(report, use_kde_weighting=use_kde)
        if independent_only and rows.empty:
            summary["message"] = (
                "no row is recorded as an independent draw from this input law under these conditions "
                "(rows whose acquisition was not recorded are not used for the DKW guarantee)"
            )
        result[name] = {**summary, "selection": selection, "selected_rows_not_successful": failed}
    return result


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dataset", action="append", required=True, help="dataset CSV (repeatable)")
    parser.add_argument("--features", nargs="+", required=True, help="input columns of the law")
    parser.add_argument("--metric", required=True, help="observed value whose quantile is evaluated")
    parser.add_argument("--bounds", required=True, help='JSON ranges of the uniform law, e.g. {"x0": [-2, 2]}')
    parser.add_argument("--q", type=float, default=0.05)
    parser.add_argument("--confidence", type=float, default=0.95)
    parser.add_argument("--condition-signature", default=None,
                        help="fixed conditions to evaluate (default: the only ones recorded in the datasets)")
    parser.add_argument("--minimum-value", type=float, default=None,
                        help="lower support of the metric (values below it are left out)")
    parser.add_argument("--output", default=None, help="write the result JSON here")
    args = parser.parse_args(argv)

    bounds = {str(name): (float(low), float(high)) for name, (low, high) in json.loads(args.bounds).items()}
    if sorted(bounds) != sorted(args.features):
        parser.error("--bounds must give a range for every --features column, and only those")
    frame = _read(args.dataset)
    try:
        signature = resolve_signature(frame, args.condition_signature)
    except ValueError as exc:
        parser.error(str(exc))
    result = evaluate(frame, features=args.features, metric=args.metric, bounds=bounds, q=args.q,
                      confidence=args.confidence, signature=signature, minimum_value=args.minimum_value)
    result["datasets"] = list(args.dataset)
    text = json.dumps(result, indent=2, ensure_ascii=False, default=str)
    if args.output:
        Path(args.output).expanduser().write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
