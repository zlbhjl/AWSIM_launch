"""U-turn as it ran on Autoware v0.41.2 (autoware0412) in July 2026 (E3c).

Rebuilds the inputs of the July 0.41.2 runs (for example
verification_runs/20260820/t05_boundary_gap/uturn_dataset_base.csv, written 2026-07-20)
so that host and container can repeat the same points:

- run_scenario.py (unchanged 2026-04-27 .. 08-25) took the lanes from configs/uturn.py
  and chose the ego start offset on lane 514 by the ego speed: < 32.5 km/h -> 38,
  < 37.5 km/h -> 17, otherwise 4 (the config's ego_init_offset 30 was not used).
- configs/uturn.py: goal 516 / 20, NPC 521 / 32, U-turn next lane 514, acceleration 7.0.
- AWSIMScriptPy scenarios/uturn/base.py before 2026-08-28 started the NPC when the ego
  speed reached (target - 0.2) m/s; npc_start_speed_margin_mps = 0.2 gives the same
  trigger through the current npc_start_speed_ratio argument.
- There is no NPC-speed profile: one profile covers every NPC speed.

Rules, events and strategy settings are the shared U-turn ones (checker as of now).
"""
from __future__ import annotations

from targets.awsim.case_kinds.autoware171.uturn import *  # noqa: F401,F403
from targets.awsim.case_kinds.autoware171.uturn import RULE_SPEC, STRATEGY_SETTINGS
from targets.awsim.case_kinds._uturn_common import build_case_definition

NPC_START_SPEED_MARGIN_MPS = 0.2

FIXED_PARAMS = {
    "ego_init_lane": "514",
    "ego_init_offset": 30,  # value in configs/uturn.py; the run used the speed bands below
    "ego_goal_lane": "516",
    "ego_goal_offset": 20,
    "npc_init_lane": "521",
    "npc_init_offset": 32,
    "uturn_next_lane": "514",
    "acceleration": 7.0,
}


def _band(max_ego_speed: float, ego_init_offset: float) -> dict[str, object]:
    return {
        "max_ego_speed": max_ego_speed,
        "ego_init_lane": "514",
        "ego_init_offset": ego_init_offset,
        "ego_goal_lane": "516",
        "ego_goal_offset": 20.0,
        "npc_start_speed_margin_mps": NPC_START_SPEED_MARGIN_MPS,
    }


SCENARIO_PROFILES = [
    {
        "profile_id": "july_0412",
        "npc_speed": 17.5,  # only one profile, so it is chosen for every NPC speed
        "npc_init_lane": "521",
        "npc_init_offset": 32.0,
        "uturn_next_lane": "514",
        "acceleration": 7.0,
        "ego_speed_bands": [
            _band(32.5, 38.0),
            _band(37.5, 17.0),
            _band(float("inf"), 4.0),
        ],
    },
]

CASE_DEFINITION = build_case_definition(
    fixed_params=FIXED_PARAMS,
    scenario_profiles=SCENARIO_PROFILES,
)


def get_case_definition() -> dict[str, object]:
    return {
        "scenario_type": CASE_DEFINITION["scenario_type"],
        "repeat_count": CASE_DEFINITION["repeat_count"],
        "timeout_sec": CASE_DEFINITION["timeout_sec"],
        "target_npcs": list(CASE_DEFINITION["target_npcs"]),
        "param_ranges": dict(CASE_DEFINITION["param_ranges"]),
        "fixed_params": dict(CASE_DEFINITION["fixed_params"]),
        "scenario_profiles": [
            {
                **{key: value for key, value in profile.items() if key != "ego_speed_bands"},
                "ego_speed_bands": [dict(band) for band in profile["ego_speed_bands"]],
            }
            for profile in CASE_DEFINITION["scenario_profiles"]
        ],
    }
