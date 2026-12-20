"""Add the acquisition record to a dataset collected before it existed, from the run's saved command.

See docs/targets/dynamics.md. Rows whose
acquisition was not recorded stay ``unknown`` unless the saved experiment
settings show it. This tool reads the saved orchestrator command of one run
(``command.sh``), parses it with the orchestrator's own argument parser, and
writes a copy of the run's dataset with the columns the current code records
at issue (contracts/acquisition.py): ``acquisition``, ``acquisition_law`` and
``condition_signature``, computed from the same settings module. A column
``acquisition_evidence`` names the command it came from.

What the command shows, and what is annotated:

- a statistical mode on region sampling (AWSIM ``binomial_ci``/``sprt``/
  ``ebstop``/``dkw``/``dkw_fixed``, also under ``--stopping-rule``): the rows of
  the run's one experiment id are ``independent`` draws, uniform over the
  settings ranges (or ``--dkw-bounds``);
- a statistical mode of an IID target (dynamics): ``independent``, uniform over
  ``--dynamics-input-distribution``;
- a GP exploration mode (``explore``, ``margin``, ``focus`` and the extraction
  modes): every row is an ``exploration`` trial.

Nothing is annotated (the rows stay ``unknown``, and the reason is reported)
when the command does not settle it: ``replay`` and single cases (the inputs
come from elsewhere), ``--resume-from`` (rows of earlier datasets are mixed in),
a named ``--dkw-region`` without ``--dkw-bounds`` (the ranges came from earlier
results at run time), several experiment ids in a statistical run, or drawn
inputs outside the law's ranges. Rows that already carry an acquisition are
kept as they are. The reason text and the observed values are never used.

The input dataset is never modified; the output and a manifest JSON (settings
read, hashes, counts) are written next to each other::

    python3 -m tools.maintenance.annotate_acquisition \\
      --command results/paper171/e1/command.sh --dataset results/paper171/e1/uturn_dataset.csv \\
      --output migrated/e1_uturn_dataset.csv
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import shlex
import sys
from collections.abc import Sequence
from pathlib import Path

import pandas as pd

from contracts.acquisition import (
    ACQUISITION,
    EXPLORATION,
    INDEPENDENT,
    acquisition_fields,
    acquisition_of,
    condition_signature,
    uniform_law,
)

EVIDENCE = "acquisition_evidence"
REGION_SAMPLING_MODES = frozenset({"binomial_ci", "sprt", "ebstop", "dkw", "dkw_fixed"})
EXPLORATION_MODES = frozenset({
    "explore", "margin", "focus", "jama_edge", "ttc_edge", "worst_ttc", "boundary_gap", "verify_consistency",
})


class NotSettled(Exception):
    """The saved command does not settle how the rows were acquired."""


def orchestrator_argv(command_text: str) -> list[str]:
    """The arguments after ``run_orchestrator*.py`` in a saved shell command."""
    joined = command_text.replace("\\\n", " ")
    for line in joined.splitlines():
        if "run_orchestrator" not in line:
            continue
        words = shlex.split(line, comments=True)
        for index, word in enumerate(words):
            if Path(word).name.startswith("run_orchestrator") and word.endswith(".py"):
                return words[index + 1:]
    raise NotSettled("no run_orchestrator*.py command found")


def read_settings(argv: Sequence[str]):
    """The orchestrator config of the command, through the orchestrator's own parsing."""
    from apps.cli.orchestrator_main import build_orchestrator_config, build_parser, normalize_args, validate_args

    try:
        args = build_parser().parse_args(list(argv))
        validate_args(args)
        args = normalize_args(args, argv=list(argv))
        return build_orchestrator_config(args)
    except (ValueError, SystemExit) as exc:
        raise NotSettled(f"the orchestrator does not accept the saved command: {exc}") from exc


def plan(config) -> dict[str, object]:
    """What the run's acquisition was, from its settings (raises NotSettled)."""
    from orchestration.exploration.settings import _load_case_definition_from_config
    from targets.statistical import supports_iid_sampling

    if config.resume_from:
        raise NotSettled(f"--resume-from {config.resume_from}: rows of earlier datasets are mixed in")
    if config.fixture is not None or config.params and config.run_mode not in REGION_SAMPLING_MODES:
        raise NotSettled("a single case (--fixture/--param): its inputs were given, not drawn or explored")
    mode = config.run_mode
    if supports_iid_sampling(config.target) and mode in REGION_SAMPLING_MODES:
        distribution = dict(config.dynamics_input_distribution or {})
        bounds = {name: (float(spec["min"]), float(spec["max"])) for name, spec in distribution.items()}
        return {
            "acquisition": INDEPENDENT, "strategy": "iid_sampling", "bounds": bounds,
            "law": uniform_law(bounds),
            "signature": condition_signature(target=config.target, case_kind=config.case_kind,
                                             fixed_inputs=dict(config.params), varied=distribution),
            "per_experiment": True,
        }
    settings = importlib.import_module(config.config_module)
    definition = _load_case_definition_from_config(settings, config.case_kind)
    ranges = {str(n): (float(lo), float(hi)) for n, (lo, hi) in dict(definition["param_ranges"]).items()}
    signature = condition_signature(target=config.target, case_kind=config.case_kind,
                                    fixed_inputs=dict(definition.get("fixed_params", {})), varied=list(ranges))
    if mode in REGION_SAMPLING_MODES:
        given = dict(config.dkw_bounds or {})
        region = str(config.dkw_region or "custom")
        if region != "custom" and not given:
            raise NotSettled(f"--dkw-region {region} without --dkw-bounds: the ranges came from earlier results")
        bounds = {name: tuple(map(float, given.get(name, ranges[name]))) for name in ranges}
        return {"acquisition": INDEPENDENT, "strategy": "region_sampling", "bounds": bounds,
                "law": uniform_law(bounds, region=region), "signature": signature, "per_experiment": True}
    if mode in EXPLORATION_MODES:
        return {"acquisition": EXPLORATION, "strategy": "gp_exploration", "bounds": ranges, "law": None,
                "signature": signature, "per_experiment": False}
    raise NotSettled(f"--mode {mode}: the inputs come from another source (replay) or the mode is not a sampler")


def annotate(frame: pd.DataFrame, run: dict[str, object], *, evidence: str,
             experiment_id: str | None = None) -> tuple[pd.DataFrame, dict[str, object]]:
    """A copy of ``frame`` with the run's acquisition on its rows (raises NotSettled)."""
    out = frame.copy()
    recorded = acquisition_of(out).ne("unknown")
    target_rows = ~recorded
    if run["per_experiment"]:
        if "experiment_id" not in out.columns:
            raise NotSettled("a statistical run's rows carry an experiment id, and this dataset has none")
        ids = sorted({str(value) for value in out.loc[target_rows, "experiment_id"].dropna()})
        if experiment_id is None:
            if len(ids) != 1:
                raise NotSettled(f"{len(ids)} experiment ids {ids}: name the run's one with --experiment-id")
            experiment_id = ids[0]
        elif experiment_id not in ids:
            raise NotSettled(f"experiment id {experiment_id} is not in the dataset ({ids})")
        target_rows &= out["experiment_id"].astype(str).eq(experiment_id)
    if run["law"] is not None:
        for name, (low, high) in run["bounds"].items():
            values = pd.to_numeric(out.loc[target_rows, name], errors="coerce")
            if values.isna().any() or ((values < low) | (values > high)).any():
                raise NotSettled(f"input {name} of some rows is missing or outside the law's range [{low}, {high}]")
    fields = acquisition_fields(str(run["acquisition"]), signature=str(run["signature"]),
                                law=None if run["law"] is None else str(run["law"]))
    for column, value in {**fields, EVIDENCE: evidence}.items():
        if column not in out.columns:
            out[column] = pd.Series(pd.NA, index=out.index, dtype=object)
        out[column] = out[column].astype(object)
        out.loc[target_rows, column] = value
    return out, {
        "rows": int(len(out)),
        "rows_annotated": int(target_rows.sum()),
        "rows_already_recorded": int(recorded.sum()),
        "rows_left_unknown": int((~recorded & ~target_rows).sum()),
        "experiment_id": experiment_id,
    }


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--command", required=True, help="the run's saved orchestrator command (command.sh)")
    parser.add_argument("--dataset", required=True, help="the run's dataset CSV (read only)")
    parser.add_argument("--output", required=True, help="annotated copy to write (a new file)")
    parser.add_argument("--experiment-id", default=None, help="the run's experiment id, if the dataset holds several")
    parser.add_argument("--manifest", default=None, help="manifest JSON (default: <output>.manifest.json)")
    args = parser.parse_args(argv)

    command, dataset, output = (Path(p).expanduser().resolve() for p in (args.command, args.dataset, args.output))
    if output == dataset:
        parser.error("--output must be a new file: the input dataset is never modified")
    if output.exists():
        parser.error(f"--output {output} exists; choose a new path")
    manifest_path = Path(args.manifest).expanduser() if args.manifest else output.with_name(output.name + ".manifest.json")
    manifest: dict[str, object] = {
        "command": str(command), "command_sha256": _sha256(command),
        "dataset": str(dataset), "dataset_sha256": _sha256(dataset),
    }
    try:
        run_argv = orchestrator_argv(command.read_text(encoding="utf-8"))
        config = read_settings(run_argv)
        manifest["settings"] = {"target": config.target, "case_kind": config.case_kind, "mode": config.run_mode,
                                "config_module": config.config_module, "seed": config.sampling_seed,
                                "dataset_csv_in_command": config.dataset_csv}
        if config.dataset_csv and Path(config.dataset_csv).name != dataset.name:
            raise NotSettled(f"the command wrote {config.dataset_csv}, not a file named {dataset.name}")
        run = plan(config)
        frame = pd.read_csv(dataset, low_memory=False)
        annotated, counts = annotate(frame, run, evidence=f"{command}#sha256={manifest['command_sha256'][:12]}",
                                     experiment_id=args.experiment_id)
    except NotSettled as exc:
        manifest.update(status="not_annotated", reason=str(exc))
        print(json.dumps(manifest, indent=2, ensure_ascii=False))
        return 2
    output.parent.mkdir(parents=True, exist_ok=True)
    annotated.to_csv(output, index=False)
    manifest.update(status="annotated", output=str(output), output_sha256=_sha256(output), counts=counts,
                    acquisition=run["acquisition"], strategy=run["strategy"],
                    input_law=None if run["law"] is None else json.loads(run["law"]),
                    condition_signature=run["signature"])
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(manifest, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
