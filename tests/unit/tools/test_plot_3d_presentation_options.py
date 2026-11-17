"""The presentation options of the 3D input-space plots (--lang, --view, --levels, legends, sizes)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from tools.plot import visualize_min_ttc_3d, visualize_risk_matrix
from tools.plot.common import AXIS_LABELS, parse_views


def _dataset(tmp_path):
    rng = np.random.default_rng(0)
    n = 60
    frame = pd.DataFrame({
        "dx0": rng.uniform(10, 25, n), "npc_speed": rng.uniform(10, 25, n), "ego_speed": rng.uniform(30, 40, n),
    })
    frame["c_collision"] = (frame["dx0"] < 15).astype(int)
    frame["min_ttc"] = np.where(frame["c_collision"] == 1, 0.0, rng.uniform(0.1, 3.0, n))
    frame["min_distance"] = np.where(frame["c_collision"] == 1, 0.0, rng.uniform(0.1, 3.0, n))
    path = tmp_path / "uturn_dataset.csv"
    frame.to_csv(path, index=False)
    return path


def test_parse_views() -> None:
    assert parse_views([]) == [None]
    assert parse_views(["20,-60", "90,-90"]) == [(20.0, -60.0), (90.0, -90.0)]
    with pytest.raises(ValueError):
        parse_views(["20"])


def _capture_figure(monkeypatch):
    import matplotlib.pyplot as plt

    seen = {}
    original = plt.savefig

    def spy(*args, **kwargs):
        seen["figure"] = plt.gcf()
        return original(*args, **kwargs)

    monkeypatch.setattr(plt, "savefig", spy)
    return seen


def test_risk_matrix_in_japanese_two_views_collision_levels(tmp_path, monkeypatch) -> None:
    seen = _capture_figure(monkeypatch)
    out = tmp_path / "a.png"
    visualize_risk_matrix.main([str(_dataset(tmp_path)), "--levels", "collision", "--lang", "ja", "--human-boundary-only",
                                "--view", "20,-60", "--view", "90,-90", "--title", "", "--point-scale", "0.3",
                                "--font-size", "18", "--output", str(out)])
    figure = seen["figure"]
    assert out.exists()
    axes = [ax for ax in figure.axes if ax.name == "3d"]
    assert len(axes) == 2
    assert axes[0].get_xlabel() == AXIS_LABELS["ja"][0]
    assert axes[1].get_zlabel() == ""  # seen from above, the vertical axis is hidden
    labels = [text.get_text() for legend in figure.legends for text in legend.get_texts()]
    assert labels == ["衝突しなかった", "衝突した（衝突フラグ = 1）", "人間の停止距離（これより距離が長いと人間なら避けられる）"]
    assert figure._suptitle is None


def test_min_ttc_3d_bottom_legend_in_two_columns(tmp_path, monkeypatch) -> None:
    seen = _capture_figure(monkeypatch)
    out = tmp_path / "b.png"
    visualize_min_ttc_3d.main([str(_dataset(tmp_path)), "--lang", "ja", "--legend", "bottom", "--legend-columns", "2",
                               "--output", str(out)])
    figure = seen["figure"]
    assert out.exists()
    assert len(figure.legends) == 1
    legend = figure.legends[0]
    assert getattr(legend, "_ncols", getattr(legend, "_ncol", None)) == 2
    texts = [text.get_text() for text in figure.legends[0].get_texts()]
    assert "衝突（または 0.01 秒以下）" in texts
    assert "自動緊急ブレーキの停止距離" in texts  # both surfaces without --human-boundary-only


def test_default_output_is_unchanged_in_english(tmp_path, monkeypatch) -> None:
    seen = _capture_figure(monkeypatch)
    visualize_risk_matrix.main([str(_dataset(tmp_path)), "--output", str(tmp_path / "c.png")])
    figure = seen["figure"]
    ax = figure.axes[0]
    assert ax.get_xlabel() == "dx0 (Initial Distance [m])"
    assert figure._suptitle.get_text() == "Risk Matrix: Distance & TTC based Safety Evaluation"
    assert [text.get_text() for text in ax.get_legend().get_texts()][-1] == "Theory Zone C (Both Danger)"
