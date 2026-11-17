"""SSD and CPU recording during an AWSIM case (runtime/container/system_recorder.py, plan P7)."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

from runtime.container import system_recorder as recorder

DISKSTATS = (
    " 259       0 nvme0n1 1000 10 2048 300 2000 20 4096 500 2 900 800 0 0 0 0 0 0\n"
    " 259       1 nvme0n1p1 10 0 20 1 0 0 0 0 0 1 1 0 0 0 0 0 0\n"
)


def test_the_counters_of_the_whole_disk_are_read() -> None:
    counters = recorder.disk_counters("nvme0n1", DISKSTATS)

    assert counters == {"reads": 1000, "read_sectors": 2048, "read_ms": 300, "writes": 2000,
                        "write_sectors": 4096, "write_ms": 500, "inflight": 2, "io_ms": 900}
    assert recorder.disk_counters("sda", DISKSTATS) is None


def test_rates_come_from_the_difference_of_two_readings() -> None:
    before = recorder.disk_counters("nvme0n1", DISKSTATS)
    after = {**before, "reads": 1010, "read_sectors": 2048 + 2000, "read_ms": 320, "writes": 2030,
             "write_sectors": 4096 + 10000, "write_ms": 560, "inflight": 3, "io_ms": 900 + 250}

    rates = recorder.disk_rates(before, after, 0.5)

    assert float(rates["disk_read_mb_s"]) == pytest.approx(2000 * 512 / 1e6 / 0.5, abs=0.01)
    assert float(rates["disk_write_mb_s"]) == pytest.approx(10000 * 512 / 1e6 / 0.5, abs=0.01)
    assert rates["disk_util_pct"] == "50.0"          # 250 ms busy in 500 ms
    assert rates["disk_await_ms"] == "2.00"          # 80 ms waited over 40 requests
    assert rates["disk_inflight"] == "3"


def test_a_missing_disk_leaves_the_values_empty() -> None:
    assert recorder.disk_rates(None, None, 0.5)["disk_util_pct"] == ""


def test_the_recorder_writes_one_line_per_interval(tmp_path: Path) -> None:
    output = tmp_path / "uturn_eval_sim1_sys.csv"

    recorder.record(output, tmp_path, 0.05, samples=3)

    with output.open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 3 and list(rows[0]) == recorder.COLUMNS
    assert all(row["timestamp"] and row["free_gb"] for row in rows)
