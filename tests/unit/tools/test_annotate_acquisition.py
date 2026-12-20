"""Migration of the acquisition record from a run's saved command (tools/maintenance/annotate_acquisition.py)."""

from __future__ import annotations

import importlib
import json
from pathlib import Path

import pandas as pd
import pytest

from contracts.acquisition import EXPLORATION, INDEPENDENT
from tools.maintenance.annotate_acquisition import main

SETTINGS = "targets.awsim.case_kinds.autoware171.uturn"


class _EmptyRepository:
    def load_dataset(self):
        return pd.DataFrame()


def _command(path: Path, *options: str) -> Path:
    path.write_text(
        "cd /home/passd/AWSIM_launch\n"
        "python3 -u run_orchestrator_cluster_v2.py \\\n"
        "  --output /x/uturn_records.jsonl --dataset-csv /x/uturn_dataset.csv \\\n"
        f"  --case-kind uturn {' '.join(options)} \\\n"
        "  --container-profile autoware171 --scenario-profile autoware171 --headless\n",
        encoding="utf-8",
    )
    return path


def _dataset(path: Path, *, experiment_ids=("binomial_ci-abc",), dx0=(12.0, 20.0, 24.0)) -> Path:
    rows = []
    for index, value in enumerate(dx0, start=1):
        rows.append({"loop_num": index, "dx0": value, "ego_speed": 35.0, "npc_speed": 15.0, "status": "success",
                     "experiment_id": experiment_ids[(index - 1) % len(experiment_ids)], "sample_index": index,
                     "reason": "BINOMIAL_CI_FIXED_STRICT: sample", "c_collision": 0})
    pd.DataFrame(rows).to_csv(path, index=False)
    return path


def _run(tmp_path, command, dataset, *extra):
    output = tmp_path / "out" / "uturn_dataset.csv"
    code = main(["--command", str(command), "--dataset", str(dataset), "--output", str(output), *extra])
    return code, output


def test_statistical_run_gets_the_values_the_region_sampling_records_at_issue(tmp_path) -> None:
    command = _command(tmp_path / "command.sh", "--mode binomial_ci --binomial-target c_collision",
                       "--stopping-rule binomial_ci_fixed_strict --max-samples 3 --seed 1")
    dataset = _dataset(tmp_path / "uturn_dataset.csv")
    before = dataset.read_bytes()
    code, output = _run(tmp_path, command, dataset)
    assert code == 0
    assert dataset.read_bytes() == before  # the input is never modified
    annotated = pd.read_csv(output)
    issued = __import__("orchestration.region_sampling", fromlist=["x"]).RegionSamplingStrategy(
        scenario_name="uturn", config=importlib.import_module(SETTINGS), target="awsim", run_mode="binomial_ci",
        dataset_repository=_EmptyRepository(),
    ).next_test_case().input
    assert set(annotated["acquisition"]) == {INDEPENDENT}
    assert set(annotated["acquisition_law"]) == {issued["acquisition_law"]}
    assert set(annotated["condition_signature"]) == {issued["condition_signature"]}
    manifest = json.loads(Path(f"{output}.manifest.json").read_text(encoding="utf-8"))
    assert manifest["status"] == "annotated" and manifest["counts"]["rows_annotated"] == 3


def test_exploration_run_is_marked_exploration(tmp_path) -> None:
    command = _command(tmp_path / "command.sh", "--mode explore --no-focus-points --max-samples 3 --seed 1")
    code, output = _run(tmp_path, command, _dataset(tmp_path / "uturn_dataset.csv"))
    assert code == 0
    annotated = pd.read_csv(output)
    assert set(annotated["acquisition"]) == {EXPLORATION}
    assert "acquisition_law" not in annotated.columns or annotated["acquisition_law"].isna().all()


@pytest.mark.parametrize("options, dataset_kwargs, reason", [
    (("--mode replay --replay-csv /x/in.csv --replay-reason-pattern X --run-id r",), {}, "replay"),
    (("--mode replay",), {}, "does not accept"),
    (("--mode explore --resume-from /x/old",), {}, "--resume-from"),
    (("--mode binomial_ci --binomial-target c_collision --max-samples 3",),
     {"experiment_ids": ("a", "b")}, "experiment ids"),
    (("--mode binomial_ci --binomial-target c_collision --max-samples 3",), {"dx0": (12.0, 30.0)}, "outside"),
])
def test_rows_stay_unknown_when_the_command_does_not_settle_it(tmp_path, options, dataset_kwargs, reason,
                                                               capsys) -> None:
    command = _command(tmp_path / "command.sh", *options)
    code, output = _run(tmp_path, command, _dataset(tmp_path / "uturn_dataset.csv", **dataset_kwargs))
    assert code == 2
    assert not output.exists()
    assert reason in json.loads(capsys.readouterr().out)["reason"]


def test_output_must_be_a_new_file(tmp_path) -> None:
    command = _command(tmp_path / "command.sh", "--mode explore --max-samples 3")
    dataset = _dataset(tmp_path / "uturn_dataset.csv")
    with pytest.raises(SystemExit):
        main(["--command", str(command), "--dataset", str(dataset), "--output", str(dataset)])
