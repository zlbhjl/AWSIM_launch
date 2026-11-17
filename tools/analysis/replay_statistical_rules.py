"""Apply the statistical modes to a recorded uniform i.i.d. run, in issue order (paper plan E1, P2).

Each rule is built exactly as the orchestrator builds it for a live run: the same
command-line parsing, the same seed and the same maximum number of samples. The
dataset storage is replaced with an in-memory table, and every case the strategy
issues is answered with the recorded result of the same draw of the recorded run.
The strategy therefore makes, on the recorded sample, the decisions it would make in
a live run that observed those results.

Draws are matched by ``sampling_draw_index``: with the same seed, draw ``k`` gives the
same inputs in every run, so a strategy restricted to a region (``--dkw-region``)
receives the recorded draws that fall inside the region, in the same order. The
inputs of every issued case are checked against the recorded row.

When a draw was recorded more than once (a failed trial run again), the successful
row is used; with no successful row, the last one (the strategy then handles the
failure as in the live run).

    python3 -m tools.analysis.replay_statistical_rules \\
        --recorded-csv /home/passd/simulation_traces_paper171/e1/uturn_dataset.csv \\
        --rules configs/paper171_e1_rules.yaml --seed 20261101 --max-samples 5985 \\
        --lost-draws 50 --output-dir artifacts/paper171_e1_rules
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import math
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Sequence

import pandas as pd
import yaml

INPUT_NAMES = ("dx0", "ego_speed", "npc_speed")
# The dataset CSV keeps the inputs rounded to 4 decimals; a wrong seed differs by far more.
INPUT_TOLERANCE = 1e-4
COMMON_ARGS = ("--target", "awsim", "--case-kind", "uturn",
               "--container-profile", "autoware171", "--scenario-profile", "autoware171")


class RecordedDataMismatch(RuntimeError):
    """The strategy issued a draw whose inputs differ from the recorded row (wrong seed or ranges)."""


IN_REGION = "in_region"


@dataclass(frozen=True)
class RuleRun:
    name: str
    args: tuple[str, ...]
    description: str = ""
    # None: the recorded run's --max-samples. "in_region": the number of draws of the recorded run inside the
    # rule's region (it depends on the inputs only, not on the outcomes, so the analysis conditions on it).
    max_samples: int | str | None = None


@dataclass
class _InMemoryDataset:
    rows: list[dict[str, object]] = field(default_factory=list)

    def load_dataset(self) -> pd.DataFrame:
        return pd.DataFrame(self.rows)


def load_recorded(path: str | Path) -> dict[int, dict[str, object]]:
    """Recorded rows by draw index (the successful row of a draw if it has one, else its last row)."""
    frame = pd.read_csv(path)
    if "sampling_draw_index" not in frame.columns:
        raise ValueError(f"{path} has no sampling_draw_index column (not a statistical sampling run)")
    recorded: dict[int, dict[str, object]] = {}
    for row in frame.to_dict("records"):
        draw = int(row["sampling_draw_index"])
        previous = recorded.get(draw)
        if previous is not None and previous.get("status") == "success" and row.get("status") != "success":
            continue
        recorded[draw] = row
    return recorded


def load_rules(path: str | Path) -> list[RuleRun]:
    payload = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    rules = []
    for item in payload["rules"]:
        max_samples = item.get("max_samples")
        if max_samples is not None and max_samples != IN_REGION:
            max_samples = int(max_samples)
        rules.append(RuleRun(name=str(item["name"]), args=tuple(str(arg) for arg in item["args"]),
                             description=str(item.get("description", "")), max_samples=max_samples))
    return rules


def build_strategy(args: Sequence[str], *, seed: int, max_samples: int, workdir: Path):
    from apps.cli import orchestrator_main
    from orchestration.orchestrator import Orchestrator, _apply_metric_specs

    argv = [*COMMON_ARGS, "--output", str(workdir / "records.jsonl"), "--dataset-csv", str(workdir / "dataset.csv"),
            "--seed", str(seed), "--max-samples", str(max_samples), *args]
    parsed = orchestrator_main.normalize_args(orchestrator_main.build_parser().parse_args(argv), argv=argv)
    # The same check Orchestrator.run makes before anything runs (a method must fit the declared metric).
    config = _apply_metric_specs(orchestrator_main.build_orchestrator_config(parsed))
    return Orchestrator()._build_strategy(config)


def _check_inputs(case_input: Mapping[str, object], row: Mapping[str, object], draw: int) -> None:
    for name in INPUT_NAMES:
        issued, recorded = float(case_input[name]), float(row[name])
        if not math.isclose(issued, recorded, rel_tol=0.0, abs_tol=INPUT_TOLERANCE):
            raise RecordedDataMismatch(
                f"draw {draw}: issued {name}={issued!r} but the recorded run has {recorded!r} "
                "(check --seed, the ranges and the region against the recorded run)")


def _jsonable(value: object) -> object:
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value


def lost_row(case_input: Mapping[str, object], draw: int) -> dict[str, object]:
    """A failed result for a draw the recorded run lost (issued, but no row was ever written)."""
    return {**{name: case_input[name] for name in INPUT_NAMES}, "sampling_draw_index": draw,
            "status": "execution_error", "c_collision": -1, "error_message": "lost in a machine stop (--lost-draws)"}


def replay_rule(rule: RuleRun, recorded: Mapping[int, Mapping[str, object]], *, seed: int, max_samples: int,
                workdir: Path, lost_draws: frozenset[int] = frozenset()) -> dict[str, object]:
    """Drive one rule over the recorded run; where it stopped and its final report.

    A draw in ``lost_draws`` has no row in the recorded run (its result was lost, for example when the
    machine running the orchestrator stopped); it is answered as a failed trial, as the live run treated it.
    """
    workdir.mkdir(parents=True, exist_ok=True)
    dataset = _InMemoryDataset()
    with contextlib.redirect_stdout(io.StringIO()):
        try:
            strategy = build_strategy(rule.args, seed=seed, max_samples=max_samples, workdir=workdir)
        except ValueError as error:
            # Refused before anything runs, as Orchestrator.run refuses it (e.g. a method that needs a
            # bounded metric on an unbounded one).
            return {"name": rule.name, "description": rule.description, "args": list(rule.args),
                    "max_samples": max_samples, "refused": str(error), "issued": 0, "valid": 0,
                    "last_draw": None, "recorded_data_ended_at_draw": None, "stop_reason": "refused",
                    "report": None}
        strategy.dataset_repository = dataset
        exhausted_at: int | None = None
        while True:
            case = strategy.next_test_case()
            if case is None:
                if getattr(strategy, "waiting_for_result", False):
                    # Every issued case is answered at once, so a wait means nothing can come.
                    break
                break
            draw = int(case.input["sampling_draw_index"])
            row = recorded.get(draw)
            if row is None and draw in lost_draws:
                row = lost_row(case.input, draw)
            if row is None:
                exhausted_at = draw
                break
            _check_inputs(case.input, row, draw)
            dataset.rows.append({**row, "experiment_id": case.input["experiment_id"],
                                 "sample_index": case.input["sample_index"], "reason": case.reason,
                                 "loop_num": len(dataset.rows) + 1})
        payload_method = getattr(strategy, "statistical_report_payload", None)
        report = payload_method() if callable(payload_method) else None
    used = [row for row in dataset.rows]
    valid = [row for row in used if row.get("status") == "success"]
    return _jsonable({
        "name": rule.name,
        "description": rule.description,
        "args": list(rule.args),
        "max_samples": max_samples,
        "issued": len(used),
        "valid": len(valid),
        "last_draw": int(used[-1]["sampling_draw_index"]) if used else None,
        "recorded_data_ended_at_draw": exhausted_at,
        "stop_reason": getattr(strategy, "stop_reason", ""),
        "report": report,
    })


def count_region_draws(rule: RuleRun, *, seed: int, recorded_max_samples: int, workdir: Path) -> int | None:
    """The draws 0 .. recorded_max_samples - 1 whose inputs fall in the rule's region; None if the rule is refused.

    Counted from the inputs alone, with the sampler the rule itself uses (same seed, ranges and region),
    so it does not depend on the outcomes nor on where the rule would stop.
    """
    workdir.mkdir(parents=True, exist_ok=True)
    with contextlib.redirect_stdout(io.StringIO()):
        try:
            strategy = build_strategy(rule.args, seed=seed, max_samples=recorded_max_samples, workdir=workdir)
        except ValueError:
            return None
    sampler = strategy.sampler
    return sum(1 for draw in range(recorded_max_samples) if sampler.inside(sampler.point(draw)))


def resolve_max_samples(rule: RuleRun, recorded: Mapping[int, Mapping[str, object]], *, seed: int,
                        recorded_max_samples: int, workdir: Path) -> int:
    """The N a rule runs with; for "in_region", the recorded run's draws inside its region."""
    if rule.max_samples is None:
        return recorded_max_samples
    if rule.max_samples != IN_REGION:
        return int(rule.max_samples)
    counted = count_region_draws(rule, seed=seed, recorded_max_samples=recorded_max_samples, workdir=workdir)
    return recorded_max_samples if counted is None else counted


def summary_row(result: Mapping[str, object]) -> dict[str, object]:
    report = result.get("report") or {}
    interval = report.get("interval") if isinstance(report, Mapping) else None
    diagnostics = report.get("diagnostics", {}) if isinstance(report, Mapping) else {}
    return {
        "rule": result["name"],
        "max_samples": result.get("max_samples"),
        "issued": result["issued"],
        "valid": result["valid"],
        "estimate": report.get("estimate") if isinstance(report, Mapping) else None,
        "interval_low": interval[0] if interval else None,
        "interval_high": interval[1] if interval else None,
        "verdict": diagnostics.get("verdict") if isinstance(diagnostics, Mapping) else None,
        "next_action": report.get("next_action") if isinstance(report, Mapping) else None,
        "recorded_data_ended_at_draw": result["recorded_data_ended_at_draw"],
        "stop_reason": result["stop_reason"],
        "refused": result.get("refused"),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--recorded-csv", required=True, help="dataset CSV of the recorded uniform i.i.d. run")
    parser.add_argument("--rules", required=True, help="YAML file with the rules to apply (name, args)")
    parser.add_argument("--seed", type=int, required=True, help="the --seed of the recorded run")
    parser.add_argument("--max-samples", type=int, required=True,
                        help="the --max-samples of the recorded run (its draws are 0 .. max-samples - 1)")
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--only", action="append", default=None, help="run only the named rule (repeatable)")
    parser.add_argument("--lost-draws", default="",
                        help="comma-separated draw numbers (sampling_draw_index) the recorded run lost without a row; "
                             "answered as failed trials (E1: 50, the sample 51 lost in the 2026-11-06 stop)")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    recorded = load_recorded(args.recorded_csv)
    lost_draws = frozenset(int(part) for part in args.lost_draws.split(",") if part.strip())
    already = sorted(draw for draw in lost_draws if draw in recorded)
    if already:
        raise SystemExit(f"--lost-draws {already}: the recorded run has rows for these draws")
    rules = [rule for rule in load_rules(args.rules) if not args.only or rule.name in args.only]
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    results = []
    with tempfile.TemporaryDirectory() as tmp:
        for rule in rules:
            max_samples = resolve_max_samples(rule, recorded, seed=args.seed, recorded_max_samples=args.max_samples,
                                              workdir=Path(tmp) / f"{rule.name}_count")
            result = replay_rule(rule, recorded, seed=args.seed, max_samples=max_samples,
                                 workdir=Path(tmp) / rule.name, lost_draws=lost_draws)
            results.append(result)
            row = summary_row(result)
            print(f"{rule.name}: issued={row['issued']} valid={row['valid']} estimate={row['estimate']} "
                  f"interval=[{row['interval_low']}, {row['interval_high']}] verdict={row['verdict']}")
    meta = {"recorded_csv": str(Path(args.recorded_csv).resolve()), "recorded_draws": len(recorded),
            "seed": args.seed, "max_samples": args.max_samples, "rules_file": str(Path(args.rules).resolve()),
            "lost_draws": sorted(lost_draws)}
    (output_dir / "results.json").write_text(
        json.dumps({"meta": meta, "results": results}, ensure_ascii=False, indent=2), encoding="utf-8")
    pd.DataFrame([summary_row(result) for result in results]).to_csv(output_dir / "summary.csv", index=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
