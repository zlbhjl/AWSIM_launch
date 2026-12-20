from runtime.cluster.host_worker import HostWorkerConfig, HostWorkerManager


class FakeProcess:
    def __init__(self) -> None:
        self.pid = 123
        self._returncode = None
        self.terminated = False
        self.killed = False

    def poll(self):
        return self._returncode

    def terminate(self):
        self.terminated = True
        self._returncode = 0

    def kill(self):
        self.killed = True
        self._returncode = -9

    def wait(self, timeout=None):
        return self._returncode


def test_host_worker_manager_builds_v2_worker_command_without_dataset_when_shared_actor_is_used() -> None:
    command = HostWorkerManager._build_command(
        HostWorkerConfig(
            case_kind="uturn",
            run_mode="dkw",
            output_path="/tmp/records.jsonl",
            queue_actor_name="TaskQueueActor",
            queue_namespace="awsim_cluster",
            queue_address="ray://127.0.0.1:10001",
            dataset_csv="/tmp/uturn_dataset.csv",
            shared_store_actor_name="SharedStoreActor",
            shared_store_namespace="awsim_cluster",
            shared_store_address="ray://127.0.0.1:10001",
            dkw_region="intersect_safe",
        )
    )

    assert "run_worker_v2.py" in command
    assert "--queue-actor-name" in command
    assert "--restart-on-refresh" in command
    assert "--shared-store-actor-name" in command
    assert "--dataset-csv" not in command


def test_host_worker_manager_start_and_stop_manage_process_lifecycle(tmp_path) -> None:
    captured = {}

    def fake_popen(cmd, **kwargs):
        captured["cmd"] = list(cmd)
        captured["kwargs"] = dict(kwargs)
        return FakeProcess()

    manager = HostWorkerManager(popen_factory=fake_popen)
    manager.start(
        HostWorkerConfig(
            case_kind="uturn",
            run_mode="explore",
            output_path="/tmp/records.jsonl",
            queue_actor_name="TaskQueueActor",
            log_dir=str(tmp_path),
        )
    )

    assert manager.is_running is True
    assert captured["cmd"][0:3] == ["python3", "-u", "run_worker_v2.py"]
    assert "--restart-on-refresh" in captured["cmd"]

    manager.stop()

    assert manager.is_running is False


def test_host_worker_command_carries_fresh_infra_and_hardware_records() -> None:
    base = dict(case_kind="uturn", run_mode="replay", output_path="/tmp/r.jsonl", queue_actor_name="Q")
    plain = HostWorkerManager._build_command(HostWorkerConfig(**base))
    for flag in ("--fresh-infra-per-sample", "--record-gpu", "--record-system"):
        assert flag not in plain
    command = HostWorkerManager._build_command(
        HostWorkerConfig(**base, fresh_infra_per_sample=True, record_gpu=True, record_system=True)
    )
    for flag in ("--fresh-infra-per-sample", "--record-gpu", "--record-system"):
        assert flag in command


def test_orchestrator_passes_cli_flags_to_the_host_worker() -> None:
    from apps.cli.orchestrator_main import build_orchestrator_config, build_parser
    from orchestration.orchestrator import Orchestrator

    args = build_parser().parse_args([
        "--output", "/tmp/r.jsonl", "--case-kind", "uturn", "--mode", "replay",
        "--with-host-worker", "--headless-host",
        "--fresh-infra-per-sample", "--record-gpu", "--record-system",
    ])
    config = build_orchestrator_config(args)
    host = Orchestrator._build_host_worker_config(object.__new__(Orchestrator), config)
    assert host.fresh_infra_per_sample and host.record_gpu and host.record_system and host.headless


def test_host_worker_writes_traces_and_console_log_to_the_run_directory(tmp_path) -> None:
    captured = {}

    def fake_popen(cmd, **kwargs):
        captured["env"] = dict(kwargs["env"])
        return FakeProcess()

    run_dir = tmp_path / "simulation_traces_host_paper171_e3c_host"
    manager = HostWorkerManager(popen_factory=fake_popen)
    manager.start(HostWorkerConfig(case_kind="uturn", run_mode="replay", output_path="/tmp/r.jsonl",
                                   queue_actor_name="Q", log_dir=str(tmp_path / "default"),
                                   output_dir=str(run_dir)))
    assert captured["env"]["AW_OUTPUT_DIR"] == str(run_dir.resolve())
    assert manager.log_path == str((run_dir / "host_worker_console.log").resolve())
    assert not (tmp_path / "default").exists()
    manager.stop()


def test_host_worker_without_run_directory_keeps_the_default(tmp_path, monkeypatch) -> None:
    captured = {}
    monkeypatch.delenv("AW_OUTPUT_DIR", raising=False)

    def fake_popen(cmd, **kwargs):
        captured["env"] = dict(kwargs["env"])
        return FakeProcess()

    manager = HostWorkerManager(popen_factory=fake_popen)
    manager.start(HostWorkerConfig(case_kind="uturn", run_mode="replay", output_path="/tmp/r.jsonl",
                                   queue_actor_name="Q", log_dir=str(tmp_path)))
    assert "AW_OUTPUT_DIR" not in captured["env"]
    assert manager.log_path == str((tmp_path / "host_worker_console.log").resolve())
    manager.stop()


def test_host_output_dir_follows_the_run_id() -> None:
    from apps.cli.orchestrator_cluster_main import host_output_dir_for

    assert host_output_dir_for("paper171_e3c_host") == "~/simulation_traces_host_paper171_e3c_host"
    assert host_output_dir_for(None) is None
