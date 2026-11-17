"""Select the E3 repeat points from the uniform run (paper plan E3) and write the replay CSV.

Three groups, each drawn at random (``--seed``) from its candidates among the
successful uniform samples (first successful row per ``sample_index``):

- (a) isolated risk: risky runs (collision, or ``min_ttc`` < ``--ttc``) whose
  ``--neighbours`` nearest uniform samples are risky less than ``--isolated-below``
  of the time
- (b) collision boundary: test samples (after ``--test-after``) near the collision
  boundary, i.e. where a GP fitted on the test set itself has mean in (0.1, 0.9);
  the same "near boundary" set as ``analyze_exploration_learning_curve``
- (c) inside the risky region: near misses (no collision, ``min_ttc`` < ``--ttc``)
  whose neighbours are risky at least ``--inside-from`` of the time

Distances are taken after dividing each input by the width of its range. A point
is drawn into at most one group. The replay CSV carries the uniform row's inputs
unchanged (with ``--uniform-records``, the unrounded values from the run's JSONL
records, since the dataset CSV rounds the sampled inputs to 4 decimals), renumbers ``loop_num`` 1..k in a random order (so the groups interleave
in every round), and keeps where each point came from in extra columns.

    python3 -m tools.analysis.select_e3_points \\
        --uniform-csv /home/passd/simulation_traces_paper171/e1/uturn_dataset.csv \\
        --uniform-records /home/passd/simulation_traces_paper171/e1/uturn_records.jsonl \\
        --output-dir /home/passd/simulation_traces_paper171/e3

``--design isolated`` (the regrouping of 2026-11-11 and the second round) takes
**every** point of two groups instead of a random draw, from one or more uniform
runs pooled together (``--source NAME=DIR``, each DIR with ``uturn_dataset.csv``
and ``uturn_records.jsonl``; neighbours are counted in the pool):

- ``collision``: collided, while fewer than ``--collision-below`` of the
  neighbours collided
- ``close``: no collision, ``min_ttc`` <= ``--close-ttc``, while fewer than
  ``--isolated-below`` of the neighbours were risky

Points already repeated (``--exclude-points``, earlier ``e3_points.csv`` files)
are left out and listed in the selection JSON. Pool only runs drawn uniformly
over the whole input ranges (not a run restricted to a region).

    python3 -m tools.analysis.select_e3_points --design isolated \\
        --source e1=/home/passd/simulation_traces_paper171/e1 \\
        --exclude-points /home/passd/simulation_traces_paper171/e3/e3_points.csv \\
        --output-dir /home/passd/simulation_traces_paper171/e3_regroup --seed 20261302
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Sequence

import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

from scenario_specs.uturn import PARAM_RANGES
from tools.analysis.analyze_exploration_learning_curve import NEAR_BOUNDARY_BAND, _mean, holdout_set
from tools.analysis.compare_boundary_estimates import FEATURES, TARGET, fit

INPUT_COLUMNS = ("ego_init_lane", "ego_init_offset", "ego_goal_lane", "ego_goal_offset", "npc_init_lane",
                 "npc_init_offset", "uturn_next_lane", "acceleration", "dx0", "ego_speed", "npc_speed")
GROUPS = ("a", "b", "c")


def successful_samples(uniform: pd.DataFrame) -> pd.DataFrame:
    """First successful row per sample, with a valid collision label and ``min_ttc``."""
    rows = uniform[uniform["status"] == "success"].copy()
    rows["sample_index"] = pd.to_numeric(rows["sample_index"], errors="coerce")
    rows[TARGET] = pd.to_numeric(rows[TARGET], errors="coerce")
    rows["min_ttc"] = pd.to_numeric(rows["min_ttc"], errors="coerce")
    rows = rows[rows[TARGET].isin([0, 1]) & rows["min_ttc"].notna() & rows["sample_index"].notna()]
    return rows.sort_values("sample_index", kind="stable").drop_duplicates("sample_index", keep="first")


def neighbour_rates(samples: pd.DataFrame, risky: np.ndarray, count: int) -> tuple[np.ndarray, np.ndarray]:
    """Share of the ``count`` nearest other samples that were risky / collided."""
    widths = np.array([PARAM_RANGES[name][1] - PARAM_RANGES[name][0] for name in FEATURES], dtype=float)
    points = samples[list(FEATURES)].to_numpy(dtype=float) / widths
    _distance, index = cKDTree(points).query(points, k=count + 1)
    others = index[:, 1:]  # the nearest point is the sample itself
    collided = samples[TARGET].to_numpy(dtype=int)
    return risky[others].mean(axis=1), collided[others].mean(axis=1)


def select(uniform: pd.DataFrame, *, sizes: dict[str, int], seed: int, ttc: float, neighbours: int,
           isolated_below: float, inside_from: float, test_after: int) -> tuple[pd.DataFrame, dict[str, object]]:
    samples = successful_samples(uniform).reset_index(drop=True)
    collided = samples[TARGET].to_numpy(dtype=int) == 1
    risky = collided | (samples["min_ttc"].to_numpy(dtype=float) < ttc)
    near_miss = ~collided & risky
    risk_rate, collision_rate = neighbour_rates(samples, risky.astype(int), neighbours)
    samples["e3_neighbour_risk"] = risk_rate
    samples["e3_neighbour_collision"] = collision_rate

    test = holdout_set(uniform, test_after)
    reference = fit(test)
    if reference is None:
        raise ValueError("the boundary model could not be fitted on the test samples")
    mean = _mean(reference, samples[list(FEATURES)].to_numpy(dtype=float))
    samples["e3_boundary_mean"] = mean
    in_test = samples["sample_index"].to_numpy() > test_after
    near_boundary = in_test & (mean > NEAR_BOUNDARY_BAND[0]) & (mean < NEAR_BOUNDARY_BAND[1])

    candidates = {"a": risky & (risk_rate < isolated_below),
                  "b": near_boundary,
                  "c": near_miss & (risk_rate >= inside_from)}
    rng = np.random.default_rng(seed)
    taken = np.zeros(len(samples), dtype=bool)
    chosen: list[pd.DataFrame] = []
    for group in GROUPS:
        pool = np.flatnonzero(candidates[group] & ~taken)
        if len(pool) < sizes[group]:
            raise ValueError(f"group {group}: {len(pool)} candidates, {sizes[group]} wanted")
        pick = np.sort(rng.choice(pool, size=sizes[group], replace=False))
        taken[pick] = True
        chosen.append(samples.iloc[pick].assign(e3_group=group))
    points = pd.concat(chosen, ignore_index=True)
    points = points.iloc[rng.permutation(len(points))].reset_index(drop=True)
    points["loop_num"] = np.arange(1, len(points) + 1)

    info = {
        "seed": seed, "ttc": ttc, "neighbours": neighbours, "isolated_below": isolated_below,
        "inside_from": inside_from, "test_after": test_after, "near_boundary_band": list(NEAR_BOUNDARY_BAND),
        "successful_samples": int(len(samples)), "risky_share": float(risky.mean()),
        "near_misses": int(near_miss.sum()),
        "candidates": {group: int(mask.sum()) for group, mask in candidates.items()},
        "sizes": dict(sizes),
    }
    return points, info


def exact_inputs(records_path: Path, sample_indices: set[int]) -> dict[int, dict[str, float]]:
    """Unrounded sampled inputs of the given samples, from the run's JSONL records."""
    found: dict[int, dict[str, float]] = {}
    with records_path.open(encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            payload = json.loads(line).get("input") or {}
            try:
                index = int(payload.get("sample_index"))
            except (TypeError, ValueError):
                continue
            if index in sample_indices and index not in found:
                found[index] = {name: float(payload[name]) for name in FEATURES}
    missing = sorted(sample_indices - found.keys())
    if missing:
        raise ValueError(f"samples without a record: {missing}")
    return found


def apply_exact_inputs(points: pd.DataFrame, exact: dict[int, dict[str, float]], tolerance: float = 1e-3) -> pd.DataFrame:
    points = points.copy()
    for row, index in zip(points.index, points["sample_index"].astype(int)):
        for name in FEATURES:
            if abs(exact[index][name] - float(points.at[row, name])) > tolerance:
                raise ValueError(f"sample {index}: {name} differs between the CSV and the records")
            points.at[row, name] = exact[index][name]
    return points


def replay_frame(points: pd.DataFrame, source_experiment: str) -> pd.DataFrame:
    """The replay CSV; a ``source_experiment`` column of ``points`` (pooled runs) wins over the argument."""
    sources = (points["source_experiment"].astype(str) if "source_experiment" in points.columns
               else pd.Series(source_experiment, index=points.index))
    frame = pd.DataFrame({
        "loop_num": points["loop_num"],
        "status": "success",
        "reason": [f"E3 group={g} source={src}:{int(s)}"
                   for g, src, s in zip(points["e3_group"], sources, points["sample_index"])],
        "c_collision": points[TARGET].astype(int),
    })
    for column in INPUT_COLUMNS:
        frame[column] = points[column]
    frame["source_experiment"] = sources.to_numpy()
    frame["source_sample_index"] = points["sample_index"].astype(int)
    frame["source_worker_id"] = points.get("worker_id")
    frame["source_min_ttc"] = points["min_ttc"]
    for column in ("e3_group", "e3_neighbour_risk", "e3_neighbour_collision", "e3_boundary_mean"):
        if column in points.columns:
            frame[column] = points[column]
    return frame


ISOLATED_GROUPS = ("collision", "close")
DATASET_NAME, RECORDS_NAME = "uturn_dataset.csv", "uturn_records.jsonl"


def pooled_samples(sources: dict[str, Path]) -> pd.DataFrame:
    """Successful samples of every source run, with the run's name in ``source_experiment``."""
    frames = []
    for name, directory in sources.items():
        uniform = pd.read_csv(Path(directory) / DATASET_NAME, low_memory=False)
        frames.append(successful_samples(uniform).assign(source_experiment=name))
    return pd.concat(frames, ignore_index=True)


def excluded_keys(paths: Sequence[Path]) -> set[tuple[str, int]]:
    """(source run, sample index) of the points of earlier selections."""
    keys: set[tuple[str, int]] = set()
    for path in paths:
        frame = pd.read_csv(path)
        keys.update(zip(frame["source_experiment"].astype(str), frame["source_sample_index"].astype(int)))
    return keys


def select_isolated(samples: pd.DataFrame, *, seed: int, ttc: float, close_ttc: float, neighbours: int,
                    isolated_below: float, collision_below: float,
                    exclude: set[tuple[str, int]]) -> tuple[pd.DataFrame, dict[str, object]]:
    """Every isolated collision and every isolated close approach, minus the excluded points."""
    samples = samples.reset_index(drop=True)
    collided = samples[TARGET].to_numpy(dtype=int) == 1
    min_ttc = samples["min_ttc"].to_numpy(dtype=float)
    risky = collided | (min_ttc < ttc)
    risk_rate, collision_rate = neighbour_rates(samples, risky.astype(int), neighbours)
    samples["e3_neighbour_risk"] = risk_rate
    samples["e3_neighbour_collision"] = collision_rate
    candidates = {"collision": collided & (collision_rate < collision_below),
                  "close": ~collided & (min_ttc <= close_ttc + 1e-9) & (risk_rate < isolated_below)}
    keys = list(zip(samples["source_experiment"].astype(str), samples["sample_index"].astype(int)))
    already = np.array([key in exclude for key in keys], dtype=bool)
    chosen, reused = [], {}
    for group in ISOLATED_GROUPS:
        chosen.append(samples[candidates[group] & ~already].assign(e3_group=group))
        reused[group] = [f"{keys[i][0]}:{keys[i][1]}" for i in np.flatnonzero(candidates[group] & already)]
    points = pd.concat(chosen, ignore_index=True)
    rng = np.random.default_rng(seed)
    points = points.iloc[rng.permutation(len(points))].reset_index(drop=True)
    points["loop_num"] = np.arange(1, len(points) + 1)
    info = {
        "design": "isolated", "seed": seed, "ttc": ttc, "close_ttc": close_ttc, "neighbours": neighbours,
        "isolated_below": isolated_below, "collision_below": collision_below,
        "successful_samples": int(len(samples)),
        "successful_samples_by_source": {str(k): int(v) for k, v in samples["source_experiment"].value_counts().items()},
        "candidates": {group: int(mask.sum()) for group, mask in candidates.items()},
        "new_points": {group: int((points["e3_group"] == group).sum()) for group in ISOLATED_GROUPS},
        "already_repeated": reused,
    }
    return points, info


def parse_source(value: str) -> tuple[str, Path]:
    name, sep, directory = value.partition("=")
    if not sep or not name or not directory:
        raise argparse.ArgumentTypeError(f"expected NAME=DIR, got {value!r}")
    return name, Path(directory)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--design", choices=("first", "isolated"), default="first",
                        help="first: the three random groups of 2026-11-10; isolated: every isolated collision / close approach")
    parser.add_argument("--uniform-csv", default=None, help="dataset CSV of the uniform i.i.d. run (E1), --design first")
    parser.add_argument("--uniform-records", default=None,
                        help="JSONL records of the same run: take the unrounded inputs from here")
    parser.add_argument("--source-experiment", default="e1")
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--seed", type=int, default=20261301)
    parser.add_argument("--isolated", type=int, default=10, help="points in group (a)")
    parser.add_argument("--boundary", type=int, default=10, help="points in group (b)")
    parser.add_argument("--inside", type=int, default=5, help="points in group (c)")
    parser.add_argument("--ttc", type=float, default=1.5)
    parser.add_argument("--neighbours", type=int, default=20)
    parser.add_argument("--isolated-below", type=float, default=0.3)
    parser.add_argument("--inside-from", type=float, default=0.9)
    parser.add_argument("--test-after", type=int, default=1000)
    parser.add_argument("--source", action="append", type=parse_source, default=[],
                        help="--design isolated: NAME=DIR of a uniform run (repeat to pool runs)")
    parser.add_argument("--exclude-points", action="append", type=Path, default=[],
                        help="--design isolated: an earlier e3_points.csv whose points are not selected again")
    parser.add_argument("--close-ttc", type=float, default=0.3)
    parser.add_argument("--collision-below", type=float, default=0.3)
    return parser


def main_isolated(args: argparse.Namespace) -> int:
    if not args.source:
        raise SystemExit("--design isolated needs at least one --source NAME=DIR")
    sources = dict(args.source)
    if len(sources) != len(args.source):
        raise SystemExit("--source names must differ")
    output_dir = Path(args.output_dir)
    points_csv = output_dir / "e3_points.csv"
    if points_csv.exists():
        raise SystemExit(f"{points_csv} already exists: the selection is fixed before the run, remove it on purpose")
    points, info = select_isolated(pooled_samples(sources), seed=args.seed, ttc=args.ttc, close_ttc=args.close_ttc,
                                   neighbours=args.neighbours, isolated_below=args.isolated_below,
                                   collision_below=args.collision_below, exclude=excluded_keys(args.exclude_points))
    if points.empty:
        raise SystemExit("no new point: every candidate was already repeated")
    exact_points = []
    for name, part in points.groupby("source_experiment", sort=False):
        exact = exact_inputs(Path(sources[name]) / RECORDS_NAME, set(part["sample_index"].astype(int)))
        exact_points.append(apply_exact_inputs(part, exact))
    points = pd.concat(exact_points).sort_values("loop_num").reset_index(drop=True)
    output_dir.mkdir(parents=True, exist_ok=True)
    frame = replay_frame(points, "")
    frame.to_csv(points_csv, index=False)
    info["sources"] = {name: str(Path(directory).resolve()) for name, directory in sources.items()}
    info["exclude_points"] = [str(path.resolve()) for path in args.exclude_points]
    info["points"] = int(len(frame))
    (output_dir / "e3_selection.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
    print(json.dumps(info, indent=2))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.design == "isolated":
        return main_isolated(args)
    if not args.uniform_csv:
        raise SystemExit("--design first needs --uniform-csv")
    uniform = pd.read_csv(args.uniform_csv, low_memory=False)
    missing = [column for column in (*INPUT_COLUMNS, "sample_index", "status", TARGET, "min_ttc")
               if column not in uniform.columns]
    if missing:
        raise SystemExit(f"uniform CSV is missing columns: {', '.join(missing)}")
    sizes = {"a": args.isolated, "b": args.boundary, "c": args.inside}
    points, info = select(uniform, sizes=sizes, seed=args.seed, ttc=args.ttc, neighbours=args.neighbours,
                          isolated_below=args.isolated_below, inside_from=args.inside_from,
                          test_after=args.test_after)
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    points_csv = output_dir / "e3_points.csv"
    if points_csv.exists():
        raise SystemExit(f"{points_csv} already exists: the selection is fixed before the run, remove it on purpose")
    if args.uniform_records:
        exact = exact_inputs(Path(args.uniform_records), set(points["sample_index"].astype(int)))
        points = apply_exact_inputs(points, exact)
        info["uniform_records"] = str(Path(args.uniform_records).resolve())
    frame = replay_frame(points, args.source_experiment)
    frame.to_csv(points_csv, index=False)
    info["uniform_csv"] = str(Path(args.uniform_csv).resolve())
    info["points"] = int(len(frame))
    (output_dir / "e3_selection.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
    print(json.dumps(info, indent=2))
    print(frame.drop(columns=list(INPUT_COLUMNS[:8])).to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
