"""Inputs and judgements stay paired when results come back out of order.

Results that come back out of order in parallel must never tie an input to another
trial's judgement. Two workers run the GP's trials in an order unlike the issue
order, and the shared store receives every input first and every result afterwards, each in
another shuffled order (the worst interleaving of the cluster's two remote calls per result).
The GP then trains on that dataset and chooses the next points, which go through the same.
"""

from __future__ import annotations

import importlib
import math
import random
from types import SimpleNamespace

import pandas as pd
import pytest

from orchestration.exploration.active_learning import ActiveLearningStrategist
from orchestration.seeding import SDE_NOISE_STREAM, derive_seed
from orchestration.worker_loop import WorkerLoop, WorkerLoopContext
from runtime.cluster.result_sink import SharedStoreResultSink
from runtime.repository.dataset_csv import DatasetCsvRepository
from runtime.repository.shared_store import SharedStore
from runtime.repository.strategy_dataset import StrategyDatasetRepository
from targets.dynamics.exploration.spec import DYNAMICS_EXPLORATION_SPEC
from targets.dynamics.plugin import PLUGIN

NOISE_FREE = "targets.dynamics.exploration.ou_scalar_noise_free"
SEED = 5
# Noise-free OU (theta 1, horizon 1): without noise the SDE runner hands the path to the ODE
# solver (targets/dynamics/runners/sde.py), so x_terminal = exp(-theta T) x0, not the
# Euler--Maruyama factor (1 - theta h)^K.
DECAY = math.exp(-1.0)


class DeferredStore(SharedStore):
    """Holds the workers' calls, then applies all inputs and all results, each in a shuffled order."""

    def __init__(self, repository: DatasetCsvRepository) -> None:
        super().__init__(repository)
        self.inputs: list[tuple] = []
        self.results: list[dict] = []

    def buffer_parameters(self, loop_num, input_row, reason="", timestamp=None):
        self.inputs.append((loop_num, dict(input_row), reason))

    def merge_result(self, result_row):
        self.results.append(dict(result_row))
        return None

    def deliver(self, rng: random.Random) -> None:
        rng.shuffle(self.inputs)
        rng.shuffle(self.results)
        for loop_num, input_row, reason in self.inputs:
            SharedStore.buffer_parameters(self, loop_num, input_row, reason=reason)
        for result_row in self.results:
            assert SharedStore.merge_result(self, result_row) is not None
        self.inputs, self.results = [], []


def _run_batch(strategist, workers, store, count, next_loop, rng, issued):
    cases = []
    for _ in range(count):
        case = strategist.next_test_case()
        case.meta["global_loop_num"] = next_loop  # the queue numbers cases at issue
        next_loop += 1
        issued[case.case_id] = (case.input["x0"], case.reason)
        cases.append(case)
    rng.shuffle(cases)  # finished in an order unlike the issue order
    for index, case in enumerate(cases):
        workers[index % len(workers)].run_once(case)
    store.deliver(rng)
    return next_loop


@pytest.mark.filterwarnings("ignore")
def test_out_of_order_results_keep_each_trials_input_and_judgement(tmp_path) -> None:
    dataset = tmp_path / "ou_scalar_dataset.csv"
    store = DeferredStore(DatasetCsvRepository(dataset))
    sink = SharedStoreResultSink(store)
    components = PLUGIN.build_components(SimpleNamespace(dynamics_output_root=str(tmp_path / "dyn")))
    workers = [
        WorkerLoop(backend=components.backend, result_interpreter=components.result_interpreter,
                   result_sink=sink, context=WorkerLoopContext(worker_id=f"worker_{name}"))
        for name in ("a", "b")
    ]
    strategist = ActiveLearningStrategist(
        "ou_scalar", importlib.import_module(NOISE_FREE), target="dynamics", run_mode="explore",
        dataset_repository=StrategyDatasetRepository("ou_scalar", traces_dir=tmp_path, dataset_csv=dataset,
                                                     base_csv=tmp_path / "ou_scalar_dataset_base.csv"),
        focus_points=[], random_seed=SEED, spec=DYNAMICS_EXPLORATION_SPEC, cache_size=4,
    )
    rng = random.Random(2026)
    issued: dict[str, tuple[float, str]] = {}

    next_loop = _run_batch(strategist, workers, store, 10, 1, rng, issued)  # initial uniform draws
    for _ in range(3):  # GP-chosen points, trained on the out-of-order dataset
        next_loop = _run_batch(strategist, workers, store, 4, next_loop, rng, issued)

    frame = pd.read_csv(dataset)
    assert len(frame) == len(issued) == 22
    assert frame["loop_num"].is_unique and frame["case_id"].is_unique
    assert set(frame["worker_id"]) == {"worker_a", "worker_b"}
    assert frame["reason"].str.startswith("STEP2").sum() >= 4
    for _, row in frame.iterrows():
        x0, reason = issued[row["case_id"]]
        # The row holds the input this trial was issued with, and that input's own result.
        assert row["x0"] == pytest.approx(x0, abs=5e-5)
        assert row["reason"] == reason
        assert int(row["c_event"]) == int(x0 > 0)
        assert row["x_terminal"] == pytest.approx(DECAY * x0, abs=2e-4)
        assert row["case_id"] == f"ou_scalar_strategy_{int(row['sample_index'])}"
        assert int(row["sde_seed"]) == derive_seed(SEED, int(row["sample_index"]), SDE_NOISE_STREAM)
