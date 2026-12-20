"""Spurious 0.5 crossings of the shared GP (tools/analysis/diagnose_gp_boundary_crossings.py)."""

from __future__ import annotations

import pandas as pd
import pytest

from tools.analysis.diagnose_gp_boundary_crossings import _same_label_around, diagnose


def _rows(points):
    return pd.DataFrame({"x0": [p for p, _ in points], "c_event": [label for _, label in points]})


def test_a_crossing_is_spurious_only_between_rows_of_the_same_label() -> None:
    rows = _rows([(-1.0, 0), (-0.1, 0), (0.1, 1), (1.0, 1), (1.8, 1)])
    assert _same_label_around(rows, "x0", "c_event", 0.0) is False  # between a 0 and a 1: the data's boundary
    assert _same_label_around(rows, "x0", "c_event", 1.4) is True   # between two 1s
    assert _same_label_around(rows, "x0", "c_event", 1.9) is True   # outside the outermost 1 (prior mean 0)
    assert _same_label_around(rows, "x0", "c_event", -1.5) is False  # outside the outermost 0


@pytest.mark.filterwarnings("ignore")
def test_sparse_events_give_crossings_between_them() -> None:
    # A sharp step at 0 sampled densely, and sparse events far on the event side.
    points = [(x / 100.0, int(x > 0)) for x in range(-30, 31, 3)] + [(-1.5, 0), (-1.0, 0), (1.0, 1), (1.8, 1)]
    frame = _rows(points)
    frame["loop_num"] = range(1, len(frame) + 1)
    frame["reason"] = "STEP1: Global Search"
    frame = pd.concat([frame, pd.DataFrame([{"loop_num": len(frame) + 1, "x0": 1.4, "c_event": 1,
                                             "reason": "STEP2: Boundary 0.5"}])], ignore_index=True)
    [decision] = diagnose(frame, feature="x0", metric="c_event", true_boundary=0.0, bounds=(-2.0, 2.0),
                          tolerance=0.02)
    assert decision["training_rows"] == len(points)
    assert decision["mean_far_outside_data"] == pytest.approx(0.0, abs=1e-6)
    assert all(_same_label_around(frame.iloc[:-1], "x0", "c_event", x) for x in decision["spurious_crossings"])
    assert any(abs(x) < 0.05 for x in decision["crossings"])  # the true boundary is among the crossings
