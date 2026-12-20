"""The autoware0412_july profile rebuilds the inputs of the July 2026 v0.41.2 U-turn runs.

The expected values are the July code itself, copied here:
run_scenario.py (git 33943cd .. 3cf8983, unchanged 2026-04-27 .. 08-25) with
configs/uturn.py FIXED_PARAMS of that time, and the NPC start trigger of
AWSIMScriptPy scenarios/uturn/base.py before 2026-08-28 (``av_speed >= _ego_speed - 0.2``).
"""
from __future__ import annotations

import random

import pytest

from targets.awsim.case_kinds import load_case_definition
from targets.awsim.scenario_builders._uturn_common import npc_start_speed_ratio_for
from targets.awsim.scenario_runner import _load_internal_builder

JULY_FIXED = {
    "ego_init_lane": "514", "ego_init_offset": 30, "ego_goal_lane": "516", "ego_goal_offset": 20,
    "npc_init_lane": "521", "npc_init_offset": 32, "uturn_next_lane": "514", "acceleration": 7.0,
}


def july_run_scenario_kwargs(dx0: float, ego_speed: float, npc_speed: float) -> dict[str, object]:
    """What run_scenario.py passed to make_uturn_scenario in July (lane offsets as tuples)."""
    v_ego = ego_speed / 3.6
    v_npc = npc_speed / 3.6
    target_lane = JULY_FIXED["ego_init_lane"]
    if ego_speed < 32.5:
        ego_init = (target_lane, 38)
    elif ego_speed < 37.5:
        ego_init = (target_lane, 17)
    else:
        ego_init = (target_lane, 4)
    return {
        "ego_init_laneoffset": ego_init,
        "ego_goal_laneoffset": (JULY_FIXED["ego_goal_lane"], JULY_FIXED["ego_goal_offset"]),
        "npc_init_laneoffset": (JULY_FIXED["npc_init_lane"], JULY_FIXED["npc_init_offset"]),
        "uturn_next_lane": JULY_FIXED["uturn_next_lane"],
        "_ego_speed": v_ego,
        "_npc_speed": v_npc,
        "dx0": dx0,
        "acceleration": JULY_FIXED["acceleration"],
        # base.py before 2026-08-28: the NPC starts when av_speed >= _ego_speed - 0.2
        "npc_start_trigger_speed": v_ego - 0.2,
    }


def build_with_profile(dx0: float, ego_speed: float, npc_speed: float) -> dict[str, object]:
    definition = load_case_definition(case_kind="uturn", scenario_profile="autoware0412_july")
    builder = _load_internal_builder("uturn", scenario_profile="autoware0412_july")
    captured: dict[str, object] = {}

    def fake_scenario_builder(**kwargs):
        captured.update(kwargs)
        return kwargs

    builder(
        network="network",
        dynamic_params={"dx0": dx0, "ego_speed": ego_speed, "npc_speed": npc_speed},
        fixed_params=definition["fixed_params"],
        scenario_profiles=definition.get("scenario_profiles"),
        lane_offset_factory=lambda lane, offset: (lane, offset),
        scenario_builder=fake_scenario_builder,
    )
    captured.pop("network")
    # current base.py: npc_start_trigger_speed = clamp(ratio, 0, 1) * _ego_speed
    ratio = max(min(captured.pop("npc_start_speed_ratio"), 1.0), 0.0)
    captured["npc_start_trigger_speed"] = ratio * captured["_ego_speed"]
    return captured


def assert_same(actual: dict[str, object], expected: dict[str, object]) -> None:
    assert actual.keys() == expected.keys()
    for key, value in expected.items():
        if key == "npc_start_trigger_speed":
            assert actual[key] == pytest.approx(value, abs=1e-12)
        else:
            assert actual[key] == value, key


@pytest.mark.parametrize(
    "ego_speed, offset",
    [(30.0, 38), (32.4999, 38), (32.5, 17), (37.4999, 17), (37.5, 4), (40.0, 4)],
)
def test_ego_start_offset_follows_july_speed_bands(ego_speed: float, offset: int) -> None:
    built = build_with_profile(15.0, ego_speed, 12.0)
    assert built["ego_init_laneoffset"] == ("514", offset)
    assert built["uturn_next_lane"] == "514"


def test_random_inputs_match_july_code() -> None:
    rng = random.Random(20261117)
    for _ in range(2000):
        dx0, ego, npc = rng.uniform(10, 25), rng.uniform(30, 40), rng.uniform(10, 25)
        assert_same(build_with_profile(dx0, ego, npc), july_run_scenario_kwargs(dx0, ego, npc))


def test_july_dataset_grid_points_match_july_code() -> None:
    # grid values of verification_runs/20260820/t05_boundary_gap/uturn_dataset_base.csv
    for dx0 in (10.9375, 14.6875, 20.3125, 24.0625):
        for ego in (30.625, 31.875, 33.125, 35.625, 36.875, 38.125, 39.375):
            for npc in (10.9375, 14.6875, 18.4375):
                assert_same(build_with_profile(dx0, ego, npc), july_run_scenario_kwargs(dx0, ego, npc))


def test_margin_ratio_and_fixed_ratio_bands() -> None:
    assert npc_start_speed_ratio_for(ego_speed=36.0, band={"npc_start_speed_margin_mps": 0.2}) == pytest.approx(
        (10.0 - 0.2) / 10.0
    )
    assert npc_start_speed_ratio_for(ego_speed=36.0, band={"npc_start_speed_ratio": 0.9}) == 0.9
    assert npc_start_speed_ratio_for(ego_speed=36.0, band={}) == 1.0


def test_autoware171_profile_is_unchanged() -> None:
    definition = load_case_definition(case_kind="uturn", scenario_profile="autoware171")
    band = definition["scenario_profiles"][0]["ego_speed_bands"][0]
    assert "npc_start_speed_margin_mps" not in band
    assert definition["fixed_params"]["uturn_next_lane"] == "511"
