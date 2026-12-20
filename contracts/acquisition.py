"""How a trial was acquired, recorded when it is issued (docs/targets/dynamics.md).

Three input columns travel with every trial the GP exploration, the region
sampling and the IID sampling issue, through the queue, the worker, the
dataset CSV and the records:

- ``acquisition``: ``exploration`` (a point an exploration chose from earlier
  results) or ``independent`` (a draw from a stated input law, independent of
  results). A row without the column, or with an empty value, is ``unknown``;
  it is never inferred from the reason text or the observed values.
- ``acquisition_law``: for independent draws, the input law as canonical JSON
  (``{"distribution": "uniform", "bounds": {...}, "region": ...}``).
- ``condition_signature``: a digest of the fixed conditions of the run
  (target, case kind, fixed inputs: model, step, horizon, event, ...). It does
  not depend on how the trial was acquired or on its seeds, so exploration and
  evaluation trials can be checked for the same conditions.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Iterable, Mapping

import pandas as pd

ACQUISITION = "acquisition"
ACQUISITION_LAW = "acquisition_law"
CONDITION_SIGNATURE = "condition_signature"
ACQUISITION_COLUMNS = (ACQUISITION, ACQUISITION_LAW, CONDITION_SIGNATURE)

EXPLORATION = "exploration"
INDEPENDENT = "independent"
UNKNOWN = "unknown"

# Inputs that differ per trial or only label it; they are not fixed conditions.
PER_TRIAL_KEYS = frozenset({
    "sde_seed", "sde_mixture_seed", "experiment_id", "sample_index", "sampling_draw_index",
    "sampling_seed", "sampling_signature", "sampled_parameters", "sampling_distribution",
    "execution_kind", "record_kind", "reason", *ACQUISITION_COLUMNS,
})


def _canonical(value: object) -> object:
    if isinstance(value, Mapping):
        return {str(key): _canonical(item) for key, item in sorted(value.items(), key=lambda kv: str(kv[0]))}
    if isinstance(value, (list, tuple)):
        return [_canonical(item) for item in value]
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, (int, float)):
        number = float(value)
        if math.isfinite(number) and number == int(number) and abs(number) < 2**53:
            return float(int(number))
        return number
    return str(value)


def canonical_json(value: object) -> str:
    return json.dumps(_canonical(value), sort_keys=True, separators=(",", ":"))


def uniform_law(bounds: Mapping[str, Iterable[float]], *, region: str = "custom") -> str:
    """The canonical JSON of a uniform input law over ``bounds`` (restricted to a named region)."""
    return canonical_json({
        "distribution": "uniform",
        "bounds": {str(name): [float(low), float(high)] for name, (low, high) in
                   ((name, tuple(value)) for name, value in bounds.items())},
        "region": str(region),
    })


def condition_signature(*, target: str, case_kind: str, fixed_inputs: Mapping[str, object],
                        varied: Iterable[str] = ()) -> str:
    """Digest of the fixed conditions: everything but the varied inputs and the per-trial keys."""
    skip = PER_TRIAL_KEYS | {str(name) for name in varied}
    fixed = {str(key): value for key, value in fixed_inputs.items() if str(key) not in skip}
    payload = canonical_json({"target": str(target), "case_kind": str(case_kind), "fixed": fixed})
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def acquisition_fields(kind: str, *, signature: str, law: str | None = None) -> dict[str, str]:
    if kind not in {EXPLORATION, INDEPENDENT}:
        raise ValueError(f"acquisition must be {EXPLORATION!r} or {INDEPENDENT!r}, got {kind!r}")
    if kind == INDEPENDENT and not law:
        raise ValueError("an independent draw needs its input law")
    fields = {ACQUISITION: kind, CONDITION_SIGNATURE: str(signature)}
    if law:
        fields[ACQUISITION_LAW] = str(law)
    return fields


def _column(frame: pd.DataFrame, name: str) -> pd.Series:
    if name not in frame.columns:
        return pd.Series("", index=frame.index, dtype=object)
    return frame[name].map(lambda value: "" if value is None or (isinstance(value, float) and math.isnan(value))
                           else str(value))


def acquisition_of(frame: pd.DataFrame) -> pd.Series:
    """The acquisition of each row; missing or unrecognised values are ``unknown``."""
    values = _column(frame, ACQUISITION)
    return values.where(values.isin([EXPLORATION, INDEPENDENT]), UNKNOWN)


def independent_mask(frame: pd.DataFrame, *, law: str, signature: str | None = None) -> pd.Series:
    """Rows drawn independently from ``law`` (under the fixed conditions ``signature``, when given)."""
    mask = acquisition_of(frame).eq(INDEPENDENT) & _column(frame, ACQUISITION_LAW).eq(str(law))
    if signature is not None:
        mask &= _column(frame, CONDITION_SIGNATURE).eq(str(signature))
    return mask


def same_conditions_mask(frame: pd.DataFrame, signature: str) -> pd.Series:
    return _column(frame, CONDITION_SIGNATURE).eq(str(signature))


def drop_redelivered(frame: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """One row per logical trial (experiment_id, sample_index); a redelivered trial counts once.

    Keeps the first successful row of a trial, else its first row. Rows without
    both identifiers are kept as they are (each is its own trial).
    """
    if frame.empty or not {"experiment_id", "sample_index"} <= set(frame.columns):
        return frame, 0
    sample = pd.to_numeric(frame["sample_index"], errors="coerce")
    keyed = (frame["experiment_id"].notna() & sample.notna()).to_numpy()
    if not keyed.any():
        return frame, 0
    keyed_positions = keyed.nonzero()[0]
    failed = (
        frame["status"].iloc[keyed_positions].astype(str).str.lower().ne("success").to_numpy()
        if "status" in frame.columns else False
    )
    order = pd.DataFrame({
        "experiment_id": frame["experiment_id"].iloc[keyed_positions].astype(str).to_numpy(),
        "sample_index": sample.iloc[keyed_positions].to_numpy(),
        "failed": failed,
        "position": keyed_positions,
    })
    ordered = order.sort_values(["failed", "position"], kind="stable")
    first = set(ordered.drop_duplicates(["experiment_id", "sample_index"])["position"])
    keep = [not keyed[i] or i in first for i in range(len(frame))]
    return frame[keep], int(len(frame) - sum(keep))


def select_for_evaluation(frame: pd.DataFrame, *, law: str, signature: str | None,
                          independent_only: bool) -> tuple[pd.DataFrame, dict[str, object]]:
    """The rows an evaluation of ``law`` under the conditions ``signature`` may use, and how they were chosen.

    - ``independent_only`` (the DKW guarantee): the independent draws from this
      law under these conditions.
    - otherwise (KDE-weighted reuse, an approximation): the rows of these
      conditions, plus rows whose conditions were not recorded (``unknown``,
      earlier data), which are counted separately. Rows recorded under other
      conditions are left out.

    A redelivered trial counts once (:func:`drop_redelivered`).
    """
    if independent_only:
        selected = frame[independent_mask(frame, law=law, signature=signature)]
    elif signature is None:
        selected = frame
    else:
        recorded = _column(frame, CONDITION_SIGNATURE)
        selected = frame[recorded.eq(str(signature)) | recorded.eq("")]
    other_conditions = 0 if signature is None else int(
        (_column(frame, CONDITION_SIGNATURE).ne("") & _column(frame, CONDITION_SIGNATURE).ne(str(signature))).sum()
    )
    selected, duplicates = drop_redelivered(selected)
    return selected, {
        "rows_in_dataset": int(len(frame)),
        "rows_selected": int(len(selected)),
        "rows_other_conditions": other_conditions,
        "redelivered_duplicates_dropped": duplicates,
        "dataset_by_acquisition": acquisition_counts(frame),
        "selected_by_acquisition": acquisition_counts(selected),
        "independent_only": bool(independent_only),
        "evaluation_law": law,
        "condition_signature": signature,
    }


def acquisition_counts(frame: pd.DataFrame | None) -> dict[str, int]:
    if frame is None or frame.empty:
        return {EXPLORATION: 0, INDEPENDENT: 0, UNKNOWN: 0}
    counts = acquisition_of(frame).value_counts()
    return {kind: int(counts.get(kind, 0)) for kind in (EXPLORATION, INDEPENDENT, UNKNOWN)}


__all__ = [
    "ACQUISITION", "ACQUISITION_COLUMNS", "ACQUISITION_LAW", "CONDITION_SIGNATURE", "EXPLORATION",
    "INDEPENDENT", "PER_TRIAL_KEYS", "UNKNOWN", "acquisition_counts", "acquisition_fields", "acquisition_of",
    "canonical_json", "condition_signature", "drop_redelivered", "independent_mask", "same_conditions_mask",
    "select_for_evaluation", "uniform_law",
]
