"""Selection of the E3 repeat points (tools/analysis/select_e3_points.py, plan E3)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from tools.analysis.select_e3_points import INPUT_COLUMNS, main, replay_frame, select


def _uniform_run(count: int = 600) -> pd.DataFrame:
    rng = np.random.default_rng(3)
    dx0, ego, npc = rng.uniform(10, 25, count), rng.uniform(30, 40, count), rng.uniform(10, 25, count)
    collided = (dx0 - 0.6 * ego + 0.3 * npc < -3.0).astype(int)
    ttc = np.where(collided == 1, 0.0, np.where(dx0 < 18, 0.3, 3.0))
    lucky = rng.random(count) < 0.05  # a few risky runs far inside the safe side
    ttc = np.where(lucky & (collided == 0), 0.2, ttc)
    frame = pd.DataFrame({"sample_index": np.arange(1, count + 1), "loop_num": np.arange(1, count + 1),
                          "status": "success", "c_collision": collided, "min_ttc": ttc,
                          "worker_id": "worker_21", "dx0": dx0, "ego_speed": ego, "npc_speed": npc})
    for column in INPUT_COLUMNS[:8]:
        frame[column] = 1
    frame.loc[frame.index % 31 == 5, "status"] = "timeout"
    return frame


def _select(frame: pd.DataFrame, **overrides):
    options = dict(sizes={"a": 3, "b": 3, "c": 2}, seed=1, ttc=1.5, neighbours=10, isolated_below=0.3,
                   inside_from=0.9, test_after=200)
    options.update(overrides)
    return select(frame, **options)


def test_groups_have_the_requested_sizes_and_no_point_twice() -> None:
    points, info = _select(_uniform_run())

    assert points["e3_group"].value_counts().to_dict() == {"a": 3, "b": 3, "c": 2}
    assert points["sample_index"].is_unique
    assert list(points["loop_num"]) == list(range(1, 9))
    assert info["candidates"]["a"] >= 3


def test_each_group_meets_its_rule() -> None:
    points, _ = _select(_uniform_run())
    risky = (points["c_collision"] == 1) | (points["min_ttc"] < 1.5)

    a = points[points["e3_group"] == "a"]
    assert risky[a.index].all() and (a["e3_neighbour_risk"] < 0.3).all()
    b = points[points["e3_group"] == "b"]
    assert (b["sample_index"] > 200).all() and b["e3_boundary_mean"].between(0.1, 0.9).all()
    c = points[points["e3_group"] == "c"]
    assert (c["c_collision"] == 0).all() and (c["min_ttc"] < 1.5).all() and (c["e3_neighbour_risk"] >= 0.9).all()


def test_the_same_seed_gives_the_same_points() -> None:
    first, _ = _select(_uniform_run())
    second, _ = _select(_uniform_run())
    assert list(first["sample_index"]) == list(second["sample_index"])


def test_too_few_candidates_is_an_error() -> None:
    with pytest.raises(ValueError, match="group a"):
        _select(_uniform_run(), sizes={"a": 10_000, "b": 1, "c": 1})


def test_replay_frame_keeps_the_inputs_and_the_source() -> None:
    frame = _uniform_run()
    points, _ = _select(frame)
    replay = replay_frame(points, "e1")

    assert set(replay["status"]) == {"success"}
    assert set(replay["c_collision"]) <= {0, 1}
    source = frame.set_index("sample_index").loc[replay["source_sample_index"]]
    assert np.allclose(replay["dx0"].to_numpy(), source["dx0"].to_numpy())
    assert replay["reason"].str.startswith("E3 group=").all()


def test_an_existing_selection_is_not_overwritten(tmp_path) -> None:
    csv = tmp_path / "u.csv"
    _uniform_run().to_csv(csv, index=False)
    args = ["--uniform-csv", str(csv), "--output-dir", str(tmp_path / "e3"), "--test-after", "200",
            "--isolated", "2", "--boundary", "2", "--inside", "1", "--neighbours", "10"]
    assert main(args) == 0
    with pytest.raises(SystemExit):
        main(args)


def test_unrounded_inputs_come_from_the_records(tmp_path) -> None:
    import json

    frame = _uniform_run()
    exact = frame.copy()
    exact["dx0"] = exact["dx0"] + 1e-5  # what really ran; the CSV is rounded
    frame["dx0"] = frame["dx0"].round(4)
    csv, records = tmp_path / "u.csv", tmp_path / "r.jsonl"
    frame.to_csv(csv, index=False)
    with records.open("w") as handle:
        for _, row in exact.iterrows():
            handle.write(json.dumps({"input": {"sample_index": int(row["sample_index"]), "dx0": row["dx0"],
                                               "ego_speed": row["ego_speed"], "npc_speed": row["npc_speed"]}}) + "\n")
    assert main(["--uniform-csv", str(csv), "--uniform-records", str(records), "--output-dir", str(tmp_path / "e3"),
                 "--test-after", "200", "--isolated", "2", "--boundary", "2", "--inside", "1",
                 "--neighbours", "10"]) == 0
    replay = pd.read_csv(tmp_path / "e3" / "e3_points.csv")
    truth = exact.set_index("sample_index").loc[replay["source_sample_index"], "dx0"].to_numpy()
    assert np.allclose(replay["dx0"].to_numpy(), truth, atol=1e-12, rtol=0)


# --design isolated (the regrouping of 2026-11-11 and the second round)

from tools.analysis.select_e3_points import excluded_keys, select_isolated, successful_samples  # noqa: E402


def _write_run(directory, frame) -> None:
    import json

    directory.mkdir(parents=True, exist_ok=True)
    frame.to_csv(directory / "uturn_dataset.csv", index=False)
    with (directory / "uturn_records.jsonl").open("w") as handle:
        for _, row in frame.iterrows():
            handle.write(json.dumps({"input": {"sample_index": int(row["sample_index"]), "dx0": row["dx0"],
                                               "ego_speed": row["ego_speed"], "npc_speed": row["npc_speed"]}}) + "\n")


def _isolated(frame, **overrides):
    options = dict(seed=1, ttc=1.5, close_ttc=0.3, neighbours=10, isolated_below=0.3, collision_below=0.3, exclude=set())
    options.update(overrides)
    return select_isolated(successful_samples(frame).assign(source_experiment="e1"), **options)


def test_isolated_design_takes_every_candidate_and_meets_its_rules() -> None:
    frame = _uniform_run()
    frame.loc[frame.index % 53 == 7, "c_collision"] = 1  # a few collisions scattered over the safe side
    frame.loc[frame.index % 53 == 7, "min_ttc"] = 0.0
    points, info = _isolated(frame)

    assert info["new_points"] == {group: info["candidates"][group] for group in ("collision", "close")}
    assert info["candidates"]["collision"] > 0 and info["candidates"]["close"] > 0
    collision = points[points["e3_group"] == "collision"]
    assert (collision[TARGET_COLUMN] == 1).all() and (collision["e3_neighbour_collision"] < 0.3).all()
    close = points[points["e3_group"] == "close"]
    assert (close[TARGET_COLUMN] == 0).all() and (close["min_ttc"] <= 0.3).all() and (close["e3_neighbour_risk"] < 0.3).all()
    assert list(points["loop_num"]) == list(range(1, len(points) + 1))


def test_excluded_points_are_not_selected_again_but_are_listed() -> None:
    frame = _uniform_run()
    first, _ = _isolated(frame)
    taken = {("e1", int(i)) for i in first["sample_index"].head(2)}
    second, info = _isolated(frame, exclude=taken)

    assert not ({("e1", int(i)) for i in second["sample_index"]} & taken)
    assert len(second) == len(first) - 2
    listed = {item for items in info["already_repeated"].values() for item in items}
    assert listed == {f"e1:{i}" for _, i in taken}


def test_isolated_cli_pools_runs_and_keeps_each_points_source(tmp_path) -> None:
    run_a = _uniform_run()
    run_b = _uniform_run().assign(dx0=lambda f: f["dx0"] + 1e-3)  # a second uniform run, other numbers
    _write_run(tmp_path / "a", run_a)
    _write_run(tmp_path / "b", run_b)
    first = tmp_path / "first.csv"
    pd.DataFrame({"source_experiment": ["a"], "source_sample_index": [1]}).to_csv(first, index=False)

    assert main(["--design", "isolated", "--source", f"a={tmp_path / 'a'}", "--source", f"b={tmp_path / 'b'}",
                 "--exclude-points", str(first), "--neighbours", "10", "--output-dir", str(tmp_path / "out")]) == 0
    replay = pd.read_csv(tmp_path / "out" / "e3_points.csv")
    assert set(replay["source_experiment"]) <= {"a", "b"}
    assert replay["reason"].str.startswith("E3 group=").all()
    assert not ((replay["source_experiment"] == "a") & (replay["source_sample_index"] == 1)).any()
    for name, run in (("a", run_a), ("b", run_b)):
        part = replay[replay["source_experiment"] == name]
        truth = run.set_index("sample_index").loc[part["source_sample_index"], "dx0"].to_numpy()
        assert np.allclose(part["dx0"].to_numpy(), truth, atol=1e-12, rtol=0)
    assert excluded_keys([tmp_path / "out" / "e3_points.csv"])  # the output can be excluded in the next round
    with pytest.raises(SystemExit):  # fixed before the run: no overwrite
        main(["--design", "isolated", "--source", f"a={tmp_path / 'a'}", "--output-dir", str(tmp_path / "out")])


TARGET_COLUMN = "c_collision"
