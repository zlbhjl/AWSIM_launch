from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Tuple

import matplotlib

matplotlib.use("Agg")
import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.append(str(REPO_ROOT))


def resolve_dataset_path(target_path: str, scenario_type: str) -> Tuple[str, str]:
    target_path = os.path.expanduser(target_path)
    if target_path.endswith(".csv"):
        if not os.path.exists(target_path):
            raise FileNotFoundError(f"CSV not found: {target_path}")
        return target_path, os.path.dirname(target_path)

    csv_file_fixed = os.path.join(target_path, f"{scenario_type}_dataset_fixed.csv")
    csv_file_normal = os.path.join(target_path, f"{scenario_type}_dataset.csv")

    if os.path.exists(csv_file_fixed):
        return csv_file_fixed, target_path
    if os.path.exists(csv_file_normal):
        return csv_file_normal, target_path
    raise FileNotFoundError(
        f"Dataset not found: {csv_file_normal} (or _fixed.csv)"
    )


def load_dataset(csv_file: str) -> pd.DataFrame:
    return pd.read_csv(csv_file, engine="python", on_bad_lines="skip")


def resolve_output_path(target_dir: str, output: str) -> str:
    output = os.path.expanduser(output)
    if os.path.isabs(output):
        return output
    return os.path.join(target_dir, output)


def parse_slice_filters(slice_values: list[str] | None) -> dict[str, float]:
    filters: dict[str, float] = {}
    for raw in slice_values or []:
        if "=" not in raw:
            raise ValueError(f"Slice must be given as key=value: {raw}")
        key, raw_value = raw.split("=", 1)
        filters[key.strip()] = float(raw_value)
    return filters


def apply_slice_filters(
    df: pd.DataFrame,
    slice_filters: dict[str, float] | None = None,
) -> tuple[pd.DataFrame, dict[str, float]]:
    if df is None or df.empty or not slice_filters:
        return df, {}

    filtered_df = df.copy()
    applied_filters: dict[str, float] = {}
    for column, target in slice_filters.items():
        if column not in filtered_df.columns:
            raise ValueError(f"Slice column not found in dataset: {column}")

        numeric_values = pd.to_numeric(filtered_df[column], errors="coerce")
        valid_values = numeric_values.dropna()
        if valid_values.empty:
            raise ValueError(f"Slice column has no numeric values: {column}")

        nearest_index = (valid_values - target).abs().argmin()
        nearest = float(valid_values.loc[nearest_index])
        mask = np.isclose(numeric_values, nearest, atol=1e-6, rtol=0.0)
        filtered_df = filtered_df.loc[mask].copy()
        applied_filters[column] = nearest
        if filtered_df.empty:
            break

    return filtered_df, applied_filters


def format_slice_suffix(applied_filters: dict[str, float]) -> str:
    if not applied_filters:
        return ""
    formatted = ", ".join(f"{key}={value:g}" for key, value in applied_filters.items())
    return f" | slice: {formatted}"


# ---------------------------------------------------------------------------
# Options shared by the 3D input-space plots (visualize_risk_matrix, visualize_min_ttc_3d)
# ---------------------------------------------------------------------------

JAPANESE_FONTS = ("Yu Gothic", "Noto Sans CJK JP", "IPAexGothic", "IPAGothic", "Hiragino Sans", "Meiryo")

AXIS_LABELS = {
    "en": ("dx0 (Initial Distance [m])", "npc_speed (NPC Speed [km/h])", "ego_speed (Ego Speed [km/h])"),
    "ja": ("初めの距離（m）", "相手の速度（km/h）", "自車の速度（km/h）"),
}
BOUNDARY_LABELS = {
    "en": ("Theory Zone B (AI Safe, Human Danger)", "Theory Zone C (Both Danger)"),
    "ja": ("人間の停止距離（これより距離が長いと人間なら避けられる）", "自動緊急ブレーキの停止距離"),
}


def add_presentation_arguments(parser) -> None:
    """--lang, --view, --human-boundary-only and --title for the 3D input-space plots."""
    parser.add_argument("--lang", choices=("en", "ja"), default="en",
                        help="label language; ja writes every label in Japanese without abbreviations")
    parser.add_argument("--view", action="append", default=[], metavar="ELEV,AZIM",
                        help="camera angle in degrees (repeatable: one panel per view, side by side)")
    parser.add_argument("--human-boundary-only", action="store_true",
                        help="draw only the human stopping-distance surface (not the automatic braking one)")
    parser.add_argument("--title", default=None, help="title of the figure (empty string: no title)")
    parser.add_argument("--font-size", type=float, default=12.0,
                        help="size of the axis labels and the legend (ticks are 85%%); larger for a figure shown small on a slide")
    parser.add_argument("--legend", choices=("auto", "right", "bottom"), default="auto",
                        help="where the legend goes; auto: right of a single panel, below several panels")
    parser.add_argument("--legend-columns", type=int, default=None,
                        help="columns of a legend below the panels (fewer columns: a narrower figure)")
    parser.add_argument("--point-scale", type=float, default=1.0,
                        help="multiply the marker sizes (for example 0.3 for several thousand points)")


def parse_views(view_values: list[str] | None) -> list[tuple[float, float] | None]:
    """The camera angles; [None] (matplotlib's default angle) when none is given."""
    views: list[tuple[float, float] | None] = []
    for value in view_values or []:
        try:
            elev, azim = (float(part) for part in value.split(","))
        except ValueError as exc:
            raise ValueError(f"--view expects ELEV,AZIM (for example 20,-60), got {value!r}") from exc
        views.append((elev, azim))
    return views or [None]


def use_japanese_font() -> str | None:
    """Switch matplotlib to the first installed Japanese font; None if there is none."""
    from matplotlib import font_manager, rcParams

    installed = {font.name for font in font_manager.fontManager.ttflist}
    for name in JAPANESE_FONTS:
        if name in installed:
            rcParams["font.family"] = name
            rcParams["axes.unicode_minus"] = False
            return name
    return None


def create_3d_panels(views: list[tuple[float, float] | None]):
    """One 3D axes per view, side by side."""
    import matplotlib.pyplot as plt

    fig = plt.figure(figsize=(14 if len(views) == 1 else 9 * len(views), 11 if len(views) == 1 else 8.5))
    axes = []
    for index, view in enumerate(views, start=1):
        ax = fig.add_subplot(1, len(views), index, projection="3d")
        if view is not None:
            ax.view_init(elev=view[0], azim=view[1])
        axes.append(ax)
    return fig, axes


def draw_theory_boundaries(ax, data: pd.DataFrame, *, lang: str = "en", human_only: bool = False,
                           with_labels: bool = True) -> None:
    """The stopping-distance surfaces of the uturn theory (the other car taken as a wall), x = stopping distance."""
    try:
        from theoretical_calculator import TheoreticalSafetyCalculator
    except ImportError:
        return
    if data.empty:
        return
    calc = TheoreticalSafetyCalculator()
    ego_min, ego_max = data["ego_speed"].min(), data["ego_speed"].max()
    npc_min, npc_max = data["npc_speed"].min(), data["npc_speed"].max()
    if ego_min == ego_max:
        ego_max = ego_min + 10
    if npc_min == npc_max:
        npc_max = npc_min + 10
    y_npc, z_ego = np.meshgrid(np.linspace(npc_min, npc_max, 30), np.linspace(ego_min, ego_max, 30))
    x_human = np.zeros_like(z_ego)
    x_ai = np.zeros_like(z_ego)
    for i in range(z_ego.shape[0]):
        for j in range(z_ego.shape[1]):
            result = calc.evaluate(0.0, z_ego[i, j], y_npc[i, j])
            x_human[i, j] = result["theory_d_total_human"]
            x_ai[i, j] = result["theory_d_total_ai"]
    human_label, ai_label = BOUNDARY_LABELS[lang]
    if not human_only:
        ax.plot_surface(x_ai, y_npc, z_ego, color="#e74c3c", alpha=0.15, shade=False)
    ax.plot_surface(x_human, y_npc, z_ego, color="#f39c12", alpha=0.15 if not human_only else 0.25, shade=False)
    if with_labels:
        ax.plot([], [], [], color="#f39c12", alpha=0.3, linewidth=5, label=human_label)
        if not human_only:
            ax.plot([], [], [], color="#e74c3c", alpha=0.3, linewidth=5, label=ai_label)


def set_axis_labels(ax, lang: str = "en", font_size: float = 12.0) -> None:
    x_label, y_label, z_label = AXIS_LABELS[lang]
    if font_size > 12:
        # Large labels: about four ticks per axis so the numbers do not run into each other.
        from matplotlib.ticker import MaxNLocator

        for axis in (ax.xaxis, ax.yaxis, ax.zaxis):
            axis.set_major_locator(MaxNLocator(nbins=4))
    pad = font_size * (1.2 if abs(getattr(ax, "elev", 30.0)) >= 80 else 0.6)
    ax.set_xlabel(x_label, fontsize=font_size, labelpad=pad)
    ax.set_ylabel(y_label, fontsize=font_size, labelpad=pad)
    ax.tick_params(labelsize=font_size * 0.85)
    if abs(getattr(ax, "elev", 30.0)) >= 80:
        # Seen from straight above or below, the vertical axis collapses onto one corner: hide it.
        ax.set_zticklabels([])
        ax.set_zlabel("")
    else:
        ax.set_zlabel(z_label, fontsize=font_size, labelpad=font_size * 0.6)


def place_legend(fig, axes, *, position: str = "auto", font_size: float = 12.0, ncol: int = 4) -> float:
    """The legend right of a single panel, or below the panels; the share of the figure height it takes below."""
    if position == "auto":
        position = "right" if len(axes) == 1 else "bottom"
    if position == "right":
        axes[0].legend(loc="upper left", bbox_to_anchor=(1.05, 1), fontsize=font_size)
        return 0.0
    handles, labels = [], []
    for ax in axes:
        for handle, label in zip(*ax.get_legend_handles_labels()):
            if label not in labels:
                handles.append(handle)
                labels.append(label)
    rows = -(-len(labels) // max(ncol, 1))
    # Room below the panels for the legend rows, so the legend does not cover the axis labels.
    line = font_size * 1.6 / 72.0 / fig.get_figheight()
    bottom = min(0.45, rows * line + 0.03)
    fig.legend(handles, labels, loc="lower center", ncol=ncol, fontsize=font_size, frameon=False,
               bbox_to_anchor=(0.5, 0.0))
    return bottom
