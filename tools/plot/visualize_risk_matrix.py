from __future__ import annotations

import argparse

import matplotlib.pyplot as plt
import pandas as pd

from tools.plot.common import (
    add_presentation_arguments,
    apply_slice_filters,
    create_3d_panels,
    draw_theory_boundaries,
    format_slice_suffix,
    load_dataset,
    parse_slice_filters,
    parse_views,
    place_legend,
    resolve_dataset_path,
    resolve_output_path,
    set_axis_labels,
    use_japanese_font,
)

COLOR_MAP = {1: "#2ecc71", 2: "#f1c40f", 3: "#e67e22", 4: "#e74c3c"}
LABEL_MAPS = {
    "en": {
        1: "Level 1: Safe (dist >= 0.5m & ttc >= 0.5s)",
        2: "Level 2: Kinematic Near Miss (ttc < 0.5s)",
        3: "Level 3: Physical Near Miss (dist < 0.5m)",
        4: "Level 4: Collision (c_collision = 1)",
    },
    "ja": {
        1: "安全（最小の距離 0.5 m 以上、最小の衝突余裕時間 0.5 秒以上）",
        2: "接近（最小の衝突余裕時間 0.5 秒未満）",
        3: "ほぼ接触（最小の距離 0.5 m 未満）",
        4: "衝突（衝突フラグ = 1）",
    },
}
# --levels collision: only the collision flag (1: no collision, 4: collision).
COLLISION_LABEL_MAPS = {
    "en": {1: "No collision (c_collision = 0)", 4: "Collision (c_collision = 1)"},
    "ja": {1: "衝突しなかった", 4: "衝突した（衝突フラグ = 1）"},
}
COLLISION_COLOR_MAP = {1: "#95a5a6", 4: "#e74c3c"}
TITLES = {
    "risk": {"en": "Risk Matrix: Distance & TTC based Safety Evaluation", "ja": "入力の空間での危険の段階"},
    "collision": {"en": "Collision flag in the input space", "ja": "入力の空間での衝突"},
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Plot distance/TTC based risk matrix in 3D."
    )
    parser.add_argument("target", nargs="?", default="~/simulation_traces")
    parser.add_argument("--type", default="uturn")
    parser.add_argument("--output", default="risk_matrix_3d.png")
    parser.add_argument(
        "--slice",
        action="append",
        default=[],
        help="Optional slice filter in key=value form for extra scenario axes.",
    )
    parser.add_argument("--levels", choices=("risk", "collision"), default="risk",
                        help="risk: 4 levels from the collision flag, distance and TTC; collision: the collision flag only")
    add_presentation_arguments(parser)
    return parser


def run_plot(
    target: str,
    scenario_type: str,
    output: str,
    *,
    slice_filters: dict[str, float] | None = None,
    levels: str = "risk",
    lang: str = "en",
    views: list[tuple[float, float] | None] | None = None,
    human_boundary_only: bool = False,
    title: str | None = None,
    point_scale: float = 1.0,
    font_size: float = 12.0,
    legend: str = "auto",
    legend_columns: int | None = None,
) -> dict[str, object]:
    if lang == "ja":
        use_japanese_font()
    csv_file, target_dir = resolve_dataset_path(target, scenario_type)
    print(f"[{csv_file}] を読み込み中...")
    valid_df = load_dataset(csv_file).copy()
    valid_df, applied_filters = apply_slice_filters(valid_df, slice_filters)

    plot_cols = ["dx0", "npc_speed", "ego_speed", "min_ttc", "min_distance", "c_collision"]
    missing_cols = [col for col in plot_cols if col not in valid_df.columns]
    if missing_cols:
        raise ValueError(f"データセットに必要な列が見つかりません: {missing_cols}")

    for col in plot_cols:
        valid_df[col] = pd.to_numeric(valid_df[col], errors="coerce")

    valid_df = valid_df.dropna(subset=plot_cols)
    valid_df = valid_df[valid_df["min_ttc"] >= 0]
    valid_df = valid_df[valid_df["c_collision"].isin([0, 1])]

    def get_risk_level(row):
        dist_threshold = 0.5
        ttc_threshold = 0.5
        if row["c_collision"] == 1:
            return 4
        if levels == "collision":
            return 1
        if row["min_distance"] < dist_threshold:
            return 3
        if row["min_ttc"] < ttc_threshold:
            return 2
        return 1

    valid_df["risk_level"] = valid_df.apply(get_risk_level, axis=1)
    color_map = COLLISION_COLOR_MAP if levels == "collision" else COLOR_MAP
    label_map = (COLLISION_LABEL_MAPS if levels == "collision" else LABEL_MAPS)[lang]

    fig, axes = create_3d_panels(views or [None])
    for panel, ax in enumerate(axes):
        for risk_level in sorted(valid_df["risk_level"].unique()):
            subset = valid_df[valid_df["risk_level"] == risk_level]
            ax.scatter(
                subset["dx0"],
                subset["npc_speed"],
                subset["ego_speed"],
                c=color_map[risk_level],
                label=label_map[risk_level] if panel == 0 else None,
                alpha=0.9 if risk_level > 1 else 0.15,
                s=(60 if risk_level > 1 else 15) * point_scale,
            )
        if scenario_type == "uturn":
            draw_theory_boundaries(ax, valid_df, lang=lang, human_only=human_boundary_only, with_labels=panel == 0)
        set_axis_labels(ax, lang, font_size)

    heading = TITLES[levels][lang] if title is None else title
    if heading:
        fig.suptitle(heading + format_slice_suffix(applied_filters), fontsize=font_size * 1.33, fontweight="bold")
    legend_bottom = place_legend(fig, axes, position=legend, font_size=font_size, ncol=legend_columns or min(4, len(label_map) + 2))

    output_image = resolve_output_path(target_dir, output)
    plt.tight_layout(rect=(0, legend_bottom, 1, 1))
    plt.savefig(output_image, dpi=300, bbox_inches="tight")
    plt.close(fig)
    print(f"\n[Success] グラフを {output_image} に保存しました！")

    counts = valid_df["risk_level"].value_counts().sort_index().rename(index=label_map)
    print("\n=== リスク評価マトリックス データ分布サマリー ===")
    print(counts)
    print(f"\n有効データ合計: {counts.sum()} 件")
    return {
        "output_image": output_image,
        "valid_rows": int(len(valid_df)),
        "applied_slices": applied_filters,
    }


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    run_plot(
        args.target,
        args.type,
        args.output,
        slice_filters=parse_slice_filters(args.slice),
        levels=args.levels,
        lang=args.lang,
        views=parse_views(args.view),
        human_boundary_only=args.human_boundary_only,
        title=args.title,
        point_scale=args.point_scale,
        font_size=args.font_size,
        legend=args.legend,
        legend_columns=args.legend_columns,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
