"""The analytic danger regions of the known_region target.

Case kinds:

- ``halfplane``: x1 + x2 >= 0 (area fraction 1/2 of [-1, 1]^2)
- ``circle``: (x1 - 0.2)^2 + (x2 + 0.2)^2 <= 0.2^2 (area fraction pi / 100)

The target only returns whether a point is in the region; the evaluation side
uses these functions (or a grid) as the reference and never gives them to the
exploration.
"""

from __future__ import annotations

import math

import numpy as np

CIRCLE_CENTER = (0.2, -0.2)
CIRCLE_RADIUS = 0.2
CASE_KINDS = ("halfplane", "circle")
AREA_FRACTION = {"halfplane": 0.5, "circle": math.pi * CIRCLE_RADIUS**2 / 4.0}


def inside(case_kind: str, x1, x2):
    """True where (x1, x2) lies in the danger region (works on scalars and numpy arrays)."""
    if case_kind == "halfplane":
        return np.asarray(x1) + np.asarray(x2) >= 0.0
    if case_kind == "circle":
        return (np.asarray(x1) - CIRCLE_CENTER[0]) ** 2 + (np.asarray(x2) - CIRCLE_CENTER[1]) ** 2 <= CIRCLE_RADIUS**2
    raise ValueError(f"unknown known_region case kind {case_kind!r}")


def boundary_distance(case_kind: str, x1, x2):
    """Euclidean distance from (x1, x2) to the region's boundary."""
    if case_kind == "halfplane":
        return np.abs(np.asarray(x1) + np.asarray(x2)) / math.sqrt(2.0)
    if case_kind == "circle":
        radius = np.hypot(np.asarray(x1) - CIRCLE_CENTER[0], np.asarray(x2) - CIRCLE_CENTER[1])
        return np.abs(radius - CIRCLE_RADIUS)
    raise ValueError(f"unknown known_region case kind {case_kind!r}")


def boundary_points(case_kind: str, count: int = 2000) -> np.ndarray:
    """Points on the true boundary inside [-1, 1]^2, evenly spaced along it."""
    if case_kind == "halfplane":
        t = np.linspace(-1.0, 1.0, count)
        return np.column_stack([t, -t])
    if case_kind == "circle":
        angle = np.linspace(0.0, 2.0 * math.pi, count, endpoint=False)
        return np.column_stack([CIRCLE_CENTER[0] + CIRCLE_RADIUS * np.cos(angle),
                                CIRCLE_CENTER[1] + CIRCLE_RADIUS * np.sin(angle)])
    raise ValueError(f"unknown known_region case kind {case_kind!r}")
