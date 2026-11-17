"""P1: re-aggregate the existing 2,000-repetition runs (no new random experiments).

Inputs are the per-repetition files ``runs.csv`` of tools/validation/coverage_experiment.py
kept under artifacts/ (gitignored). Indicators follow the thesis plan's columns;
the ones that need records that were not kept (interval history for "ever
non-covered", the full observation lists for CDF sup errors) are reported as
not recorded.
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

import numpy as np
import pandas as pd

from tools.validation.coverage_experiment import clopper_pearson

ROOT = Path(__file__).resolve().parents[3] / "artifacts"
SOURCES = {
    "legacy_modes": ROOT / "coverage_20261018_iid_v2" / "runs.csv",
    "stopping_rules": ROOT / "coverage_20261018_rules" / "runs.csv",
    "dkw_remeasure": ROOT / "coverage_20261117_dkw_remeasure" / "runs.csv",
}
IS_SOURCES = [ROOT / "coverage_final_n1000" / "runs.csv", *sorted((ROOT / "coverage_final_n10000").glob("*/runs.csv"))]
NOT_RECORDED = "not recorded (the per-look interval history was not kept)"


def plan_id(scenario: str) -> str:
    if scenario.startswith(("binomial_", "rule_binomial_fixed")) and ("fixed" in scenario):
        return "MC-1"
    if scenario.startswith(("binomial_", "rule_binomial_seq")):
        return "SEQ-1-BIN"
    if "sprt" in scenario:
        return "SEQ-2"
    if "ebstop" in scenario:
        return "SEQ-3"
    if "kde" in scenario or "mixed_explore" in scenario or "pure_explore" in scenario:
        return "KDE-1"
    if "dkw" in scenario and ("fixed" in scenario):
        return "MC-2"
    if "dkw" in scenario:
        return "SEQ-1-DKW"
    return "other"


def _interval(value: object) -> list[float] | None:
    if not isinstance(value, str) or not value.strip().startswith("["):
        return None
    return json.loads(re.sub(r"\binf\b", "Infinity", value))


def _quantiles(values: pd.Series) -> dict[str, float]:
    return {"median": float(values.median()), "q05": float(values.quantile(0.05)),
            "q95": float(values.quantile(0.95)), "max": float(values.max())}


def summarize_scenario(rows: pd.DataFrame, source: str) -> dict[str, object]:
    scenario = str(rows["scenario"].iloc[0])
    reps = len(rows)
    correct = int(rows["correct"].astype(str).str.lower().eq("true").sum())
    low, high = clopper_pearson(correct, reps)
    truth = float(rows["truth"].iloc[0])
    entry: dict[str, object] = {
        "plan_id": plan_id(scenario), "source": source, "scenario": scenario, "reps": reps, "truth": truth,
        "correct_rate": correct / reps, "correct_rate_ci95": [low, high],
        "sample_count": _quantiles(pd.to_numeric(rows["sample_count"])),
        "stopped_at_cap_rate": float(rows["stop_reason"].astype(str).str.contains("max", case=False).mean()),
    }
    estimates = pd.to_numeric(rows["estimate"], errors="coerce")
    if estimates.notna().any():
        errors = estimates.dropna() - truth
        entry.update({"estimate_missing_rate": float(estimates.isna().mean()), "bias": float(errors.mean()),
                      "rmse": float(math.sqrt((errors**2).mean()))})
    intervals = [_interval(value) for value in rows["interval"]]
    present = [iv for iv in intervals if iv is not None]
    if present:
        finite = [iv for iv in present if all(math.isfinite(v) for v in iv)]
        entry.update({
            "interval_missing_rate": 1.0 - len(present) / reps,
            "finite_interval_rate": len(finite) / reps,
            "mean_width_finite": float(np.mean([iv[1] - iv[0] for iv in finite])) if finite else None,
            "ever_noncovered": NOT_RECORDED if entry["plan_id"].startswith("SEQ-1") else None,
        })
    if entry["plan_id"] == "SEQ-2":
        verdicts = rows["verdict"].fillna("undecided").astype(str)
        entry["verdicts"] = verdicts.value_counts().to_dict()
        entry["undecided_rate"] = float(verdicts.isin(["continue", "undecided", "None"]).mean())
        entry["note"] = "correct = the wrong hypothesis was not accepted; with no undecided run it equals the correct-decision rate"
    if entry["plan_id"] == "MC-2":
        entry["cdf_sup_error"] = "not recorded (observation lists were not kept); see the CDF-band items of this suite"
    return entry


def p1_tables() -> dict[str, object]:
    out: dict[str, object] = {"sources": {name: str(path) for name, path in SOURCES.items()}, "scenarios": []}
    for name, path in SOURCES.items():
        if not path.exists():
            out["scenarios"].append({"source": name, "missing_file": str(path)})
            continue
        frame = pd.read_csv(path, low_memory=False)
        for _, rows in frame.groupby("scenario", sort=False):
            out["scenarios"].append(summarize_scenario(rows, name))
    out["is3"] = is3_checks()
    return out


def is3_checks() -> list[dict[str, object]]:
    """Numbers for the IS-3 reinterpretation: coverage with and without missing intervals, tails of the estimates."""
    results = []
    for path in IS_SOURCES:
        if not path.exists():
            continue
        frame = pd.read_csv(path, low_memory=False)
        for scenario, rows in frame.groupby("scenario", sort=False):
            truth = float(rows["truth"].iloc[0])
            entry: dict[str, object] = {"scenario": scenario, "reps": len(rows), "truth": truth, "intervals": {}}
            for name in ("mc_wilson", "is_normal", "is_hoeffding", "is_bernstein"):
                column = rows.get(f"correct_{name}")
                if column is None:
                    continue
                present = column.notna() & column.astype(str).ne("")
                if not present.any():
                    continue
                covered = column[present].astype(str).str.lower().eq("true")
                entry["intervals"][name] = {"coverage_all": float(covered.sum() / len(rows)),
                                            "missing_rate": float(1.0 - present.mean()),
                                            "coverage_given_interval": float(covered.mean())}
            for estimator in ("mc", "is"):
                values = pd.to_numeric(rows.get(f"estimate_{estimator}"), errors="coerce").dropna()
                if values.empty:
                    continue
                ordered = np.sort(values.to_numpy())[::-1]
                total = ordered.sum()
                top = max(1, int(math.ceil(0.01 * len(ordered))))
                entry[f"{estimator}_mean_over_truth"] = float(values.mean() / truth)
                entry[f"{estimator}_median_over_truth"] = float(values.median() / truth)
                entry[f"{estimator}_top1pct_share_of_sum"] = float(ordered[:top].sum() / total) if total > 0 else None
                entry[f"{estimator}_relative_rmse"] = float(math.sqrt(((values - truth) ** 2).mean()) / truth)
                entry[f"{estimator}_no_event_rate"] = float(
                    rows.get(f"no_event_{estimator}").astype(str).str.lower().eq("true").mean())
            results.append(entry)
    return results
