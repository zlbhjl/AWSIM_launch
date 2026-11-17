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

COLOR_MAP = {0: "#2ecc71", 1: "#3498db", 2: "#9b59b6", 3: "#f39c12", 4: "#e67e22", 5: "#e74c3c"}
LABEL_MAPS = {
    "en": {
        0: "Level 0: Safe (TTC > 1.1s)",
        1: "Level 1: Warning (TTC <= 1.1s)",
        2: "Level 2: Danger (TTC <= 0.9s)",
        3: "Level 3: Extreme Near Miss (TTC <= 0.5s)",
        4: "Level 4: Fatal Near Miss (TTC <= 0.3s)",
        5: "Level 5: Collision",
    },
    "ja": {
        0: "最小の衝突余裕時間 1.1 秒より長い",
        1: "1.1 秒以下",
        2: "0.9 秒以下",
        3: "0.5 秒以下",
        4: "0.3 秒以下",
        5: "衝突（または 0.01 秒以下）",
    },
}
TITLES = {"en": "Safety Boundaries: Continuous MIN_TTC vs Collision", "ja": "入力の空間での最小の衝突余裕時間"}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Plot continuous min_ttc based severity in 3D."
    )
    parser.add_argument("target", nargs="?", default="~/simulation_traces")
    parser.add_argument("--type", default="uturn")
    parser.add_argument("--output", default="min_ttc_boundaries_3d.png")
    parser.add_argument(
        "--slice",
        action="append",
        default=[],
        help="Optional slice filter in key=value form for extra scenario axes.",
    )
    add_presentation_arguments(parser)
    return parser


def run_plot(
    target: str,
    scenario_type: str,
    output: str,
    *,
    slice_filters: dict[str, float] | None = None,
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
    df = load_dataset(csv_file)
    valid_df = df.copy()
    valid_df, applied_filters = apply_slice_filters(valid_df, slice_filters)

    plot_cols = ["dx0", "npc_speed", "ego_speed", "min_ttc", "c_collision"]
    for col in plot_cols:
        if col in valid_df.columns:
            valid_df[col] = pd.to_numeric(valid_df[col], errors="coerce")

    valid_df = valid_df.dropna(subset=plot_cols)
    valid_df = valid_df[valid_df["min_ttc"] >= 0]
    valid_df = valid_df[valid_df["c_collision"].isin([0, 1])]

    def get_severity_by_min_ttc(row):
        col = row["c_collision"]
        ttc = row["min_ttc"]
        if col == 1 or ttc <= 0.01:
            return 5
        if ttc <= 0.3:
            return 4
        if ttc <= 0.5:
            return 3
        if ttc <= 0.9:
            return 2
        if ttc <= 1.1:
            return 1
        return 0

    valid_df["severity"] = valid_df.apply(get_severity_by_min_ttc, axis=1)

    label_map = LABEL_MAPS[lang]
    fig, axes = create_3d_panels(views or [None])
    for panel, ax in enumerate(axes):
        for severity in sorted(valid_df["severity"].unique()):
            subset = valid_df[valid_df["severity"] == severity]
            ax.scatter(
                subset["dx0"], subset["npc_speed"], subset["ego_speed"],
                c=COLOR_MAP[severity], label=label_map[severity] if panel == 0 else None,
                alpha=0.9 if severity > 0 else 0.15, s=(60 if severity > 0 else 15) * point_scale
            )
        if scenario_type == "uturn":
            draw_theory_boundaries(ax, valid_df, lang=lang, human_only=human_boundary_only, with_labels=panel == 0)
        set_axis_labels(ax, lang, font_size)

    heading = TITLES[lang] if title is None else title
    if heading:
        fig.suptitle(heading + format_slice_suffix(applied_filters), fontsize=font_size * 1.33, fontweight="bold")
    legend_bottom = place_legend(fig, axes, position=legend, font_size=font_size, ncol=legend_columns or 4)

    output_image = resolve_output_path(target_dir, output)
    plt.tight_layout(rect=(0, legend_bottom, 1, 1))
    plt.savefig(output_image, dpi=300, bbox_inches="tight")
    plt.close(fig)
    print(f"\n[Success] グラフを {output_image} に保存しました！")

    counts = valid_df["severity"].value_counts().sort_index().rename(index=label_map)
    print("\n=== MIN_TTCベース データ分布サマリー ===")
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
