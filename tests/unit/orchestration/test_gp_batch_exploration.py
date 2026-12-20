import json
from collections import Counter

import pytest

from orchestration.orchestrator import Orchestrator, OrchestratorConfig, build_task_payload
from runtime.cluster.ray_queue import TaskQueue
from runtime.repository.dataset_csv import DatasetCsvRepository
from targets.known_region.regions import inside


def _config(directory, **overrides):
    settings = {
        "target": "known_region",
        "case_kind": "halfplane",
        "config_module": "targets.known_region.settings",
        "output": str(directory / "records.jsonl"),
        "dataset_csv": str(directory / "dataset.csv"),
        "gp_batch_update": True,
        "cache_size": 4,
        "max_samples": 20,
    }
    return OrchestratorConfig(**(settings | overrides))


def _save_result(repository, task, label):
    repository.append_row({
        "case_id": task["case_id"],
        "loop_num": task["global_loop_num"],
        "x1": task["x1"],
        "x2": task["x2"],
        "c_event": label,
    })


def test_parallel_gp_batches_are_independent_of_completion_order(tmp_path):
    def run_schedule(directory, reverse):
        config = _config(directory, run_inline_worker=False, max_strategy_cases=17)
        repository = DatasetCsvRepository(config.dataset_csv)
        queue = TaskQueue()
        active = []
        selected = []
        completed = []

        def return_next_result(_interval):
            if queue.stop_signal:
                return
            task = queue.get_next_task()
            while task is not None:
                meta = task["case_meta"]
                assert all(old["case_meta"]["gp_batch"] == meta["gp_batch"] for old in active)
                active.append(task)
                selected.append((meta["gp_batch"], task["x1"], task["x2"], task["reason"]))
                task = queue.get_next_task()
            assert active, "The exploration stalled with no unfinished trials"
            task = active.pop(-1 if reverse else 0)
            completed.append(task["case_id"])
            _save_result(repository, task, int(inside("halfplane", task["x1"], task["x2"])))
            assert queue.report_completion(task["global_loop_num"], "success")

        summary = Orchestrator(queue=queue, sleeper=return_next_result).run(config)
        assert summary["enqueued"] == summary["completed_count"] == 17
        assert summary["stop_reason"] == "GP exploration trial budget reached"
        return selected, completed

    forward, forward_order = run_schedule(tmp_path / "forward", False)
    reverse, reverse_order = run_schedule(tmp_path / "reverse", True)
    assert forward_order != reverse_order
    assert forward == reverse
    assert Counter(batch for batch, *_ in forward) == {1: 4, 2: 4, 3: 2, 4: 4, 5: 3}
    assert any(batch == 4 and reason.startswith("STEP2") for batch, _, _, reason in forward)


@pytest.mark.parametrize("retry_succeeds", [True, False])
def test_gp_batch_waits_for_retry_and_ignores_late_results(tmp_path, capsys, retry_succeeds):
    now = 0.0
    queue = TaskQueue(time_func=lambda: now)
    queue.configure_retries(max_attempts=2, case_timeout_sec=1)
    config = _config(tmp_path, cache_size=2, max_samples=3)
    repository = DatasetCsvRepository(config.dataset_csv)
    strategy = Orchestrator(queue=queue)._build_strategy(config)
    for _ in range(2):
        queue.add_task(build_task_payload(strategy.next_test_case()))
    original = queue.get_next_task()
    other = queue.get_next_task()
    _save_result(repository, other, 0)
    queue.report_completion(other["global_loop_num"], "success")
    strategy.set_batch_results(queue.get_snapshot()["gp_batch_results"])
    assert strategy.next_test_case() is None and strategy.waiting_for_result

    now = 2.0
    assert queue.requeue_stale_tasks() == [original["global_loop_num"]]
    retry = queue.get_next_task()
    assert retry["case_id"] == original["case_id"]
    assert retry["case_meta"] == original["case_meta"]
    _save_result(repository, original, 1)
    assert not queue.report_completion(original["global_loop_num"], "success")
    strategy.set_batch_results(queue.get_snapshot()["gp_batch_results"])
    assert strategy.next_test_case() is None and strategy.waiting_for_result

    if retry_succeeds:
        _save_result(repository, retry, 0)
    queue.report_completion(retry["global_loop_num"], "success" if retry_succeeds else "timeout")
    strategy.set_batch_results(queue.get_snapshot()["gp_batch_results"])
    assert strategy.next_test_case().meta["gp_batch"] == 2
    events = [json.loads(line.removeprefix("[GP batch] ")) for line in capsys.readouterr().out.splitlines()]
    assert [(event["batch"], event["event"]) for event in events] == [
        (1, "selected"), (1, "settled"), (2, "selected"),
    ]
    selection, completion, next_selection = [event["elapsed_seconds"] for event in events]
    assert 0 <= selection <= completion <= next_selection
    settled = next(event for event in events if event["event"] == "settled")
    if retry_succeeds:
        assert settled["observed_attempts"][retry["case_id"]] == retry["global_loop_num"]
        assert settled["missing_case_ids"] == []
    else:
        assert retry["case_id"] not in settled["observed_attempts"]
        assert settled["missing_case_ids"] == [retry["case_id"]]
