"""Record the SSD and CPU state every interval while one AWSIM case runs (plan P7, with the GPU recording).

Started by the AWSIM backend next to ``nvidia-smi`` when ``--record-gpu`` is
given, and stopped with it at the end of the case. Reads only files a
container without privileges can read (``/proc``, ``/sys``), so it needs no
root and no extra tool. One CSV line per interval:

- the SSD that holds the trace directory: temperature, read and write MB/s,
  busy share of the interval (util), mean time per request (await) and the
  requests in flight, from ``/proc/diskstats`` differences;
- free space of the trace directory;
- CPU temperature (k10temp or coretemp), CPU busy share, load and free memory.

A value that cannot be read is left empty; the recorder never stops the case.
"""

from __future__ import annotations

import argparse
import csv
import os
import shutil
import signal
import sys
import time
from datetime import datetime
from pathlib import Path

COLUMNS = [
    "timestamp", "disk", "nvme_temp_c", "disk_read_mb_s", "disk_write_mb_s", "disk_util_pct", "disk_await_ms",
    "disk_inflight", "free_gb", "cpu_temp_c", "cpu_busy_pct", "load1", "mem_avail_mb",
]
SECTOR_BYTES = 512


def _read(path: Path | str, default: str = "") -> str:
    try:
        return Path(path).read_text().strip()
    except OSError:
        return default


def disk_of(path: Path) -> str | None:
    """The whole disk (for example nvme0n1) holding ``path``, from its device number."""
    try:
        device = os.stat(path).st_dev
    except OSError:
        return None
    block = Path(f"/sys/dev/block/{os.major(device)}:{os.minor(device)}")
    try:
        resolved = block.resolve(strict=True)
    except OSError:
        return None
    # A partition's sysfs directory sits inside its disk's directory.
    return resolved.parent.name if (resolved / "partition").exists() else resolved.name


def disk_temperature_file(disk: str | None) -> Path | None:
    candidates = []
    if disk:
        candidates += sorted(Path(f"/sys/block/{disk}/device").glob("hwmon*/temp1_input"))
        candidates += sorted(Path(f"/sys/block/{disk}/device/device").glob("hwmon/hwmon*/temp1_input"))
    for hwmon in sorted(Path("/sys/class/hwmon").glob("hwmon*")):
        if _read(hwmon / "name") == "nvme":
            candidates.append(hwmon / "temp1_input")
    return next((path for path in candidates if path.exists()), None)


def cpu_temperature_file() -> Path | None:
    for hwmon in sorted(Path("/sys/class/hwmon").glob("hwmon*")):
        if _read(hwmon / "name") in {"k10temp", "coretemp", "zenpower"}:
            path = hwmon / "temp1_input"
            if path.exists():
                return path
    return None


def disk_counters(disk: str | None, diskstats: str) -> dict[str, int] | None:
    """Counters of one disk from the text of /proc/diskstats (kernel Documentation/admin-guide/iostats)."""
    if not disk:
        return None
    for line in diskstats.splitlines():
        fields = line.split()
        if len(fields) >= 14 and fields[2] == disk:
            values = list(map(int, fields[3:14]))
            return {"reads": values[0], "read_sectors": values[2], "read_ms": values[3], "writes": values[4],
                    "write_sectors": values[6], "write_ms": values[7], "inflight": values[8],
                    "io_ms": values[9]}
    return None


def disk_rates(previous: dict[str, int] | None, current: dict[str, int] | None, seconds: float) -> dict[str, str]:
    if previous is None or current is None or seconds <= 0:
        return {"disk_read_mb_s": "", "disk_write_mb_s": "", "disk_util_pct": "", "disk_await_ms": "",
                "disk_inflight": "" if current is None else str(current["inflight"])}
    delta = {key: current[key] - previous[key] for key in current}
    requests = delta["reads"] + delta["writes"]
    waited = delta["read_ms"] + delta["write_ms"]
    return {
        "disk_read_mb_s": f"{delta['read_sectors'] * SECTOR_BYTES / 1e6 / seconds:.2f}",
        "disk_write_mb_s": f"{delta['write_sectors'] * SECTOR_BYTES / 1e6 / seconds:.2f}",
        "disk_util_pct": f"{min(100.0, 100.0 * delta['io_ms'] / (seconds * 1000.0)):.1f}",
        "disk_await_ms": f"{waited / requests:.2f}" if requests else "0.00",
        "disk_inflight": str(current["inflight"]),
    }


def cpu_times() -> tuple[int, int] | None:
    fields = _read("/proc/stat").splitlines()[:1]
    if not fields:
        return None
    values = list(map(int, fields[0].split()[1:]))
    return sum(values), values[3] + (values[4] if len(values) > 4 else 0)


def _temperature(path: Path | None) -> str:
    raw = _read(path) if path is not None else ""
    return f"{int(raw) / 1000:.1f}" if raw.lstrip("-").isdigit() else ""


def _mem_available_mb() -> str:
    for line in _read("/proc/meminfo").splitlines():
        if line.startswith("MemAvailable:"):
            return str(int(line.split()[1]) // 1024)
    return ""


def record(output: Path, watched: Path, interval_sec: float, *, samples: int | None = None) -> None:
    disk = disk_of(watched)
    disk_temp, cpu_temp = disk_temperature_file(disk), cpu_temperature_file()
    previous_disk = disk_counters(disk, _read("/proc/diskstats"))
    previous_cpu, previous_time = cpu_times(), time.monotonic()
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        writer.writeheader()
        handle.flush()
        written = 0
        while samples is None or written < samples:
            time.sleep(interval_sec)
            now = time.monotonic()
            seconds = now - previous_time
            current_disk = disk_counters(disk, _read("/proc/diskstats"))
            current_cpu = cpu_times()
            busy = ""
            if previous_cpu and current_cpu and current_cpu[0] > previous_cpu[0]:
                busy = f"{100.0 * (1 - (current_cpu[1] - previous_cpu[1]) / (current_cpu[0] - previous_cpu[0])):.1f}"
            try:
                free_gb = f"{shutil.disk_usage(watched).free / 1e9:.1f}"
            except OSError:
                free_gb = ""
            load = _read("/proc/loadavg").split()
            writer.writerow({
                "timestamp": datetime.now().isoformat(timespec="milliseconds"), "disk": disk or "",
                "nvme_temp_c": _temperature(disk_temp), **disk_rates(previous_disk, current_disk, seconds),
                "free_gb": free_gb, "cpu_temp_c": _temperature(cpu_temp), "cpu_busy_pct": busy,
                "load1": load[0] if load else "", "mem_avail_mb": _mem_available_mb(),
            })
            handle.flush()
            previous_disk, previous_cpu, previous_time = current_disk, current_cpu, now
            written += 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", required=True, type=Path, help="CSV to write (<trace>_sys.csv)")
    parser.add_argument("--watch", required=True, type=Path, help="directory whose disk is recorded (the traces)")
    parser.add_argument("--interval-ms", type=int, default=500)
    args = parser.parse_args(argv)
    # Stopped with SIGTERM/SIGINT at the end of the case: leave quietly, every line is already flushed.
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: sys.exit(0))
    record(args.output, args.watch, max(args.interval_ms, 50) / 1000.0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
