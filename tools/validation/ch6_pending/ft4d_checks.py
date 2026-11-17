"""FT-1 (sets and fault tree, deterministic) and FT-2 (recognition-rate decisions from a known r)."""

from __future__ import annotations

import math
from collections.abc import Mapping

import numpy as np
from scipy.stats import binom

from verification_core.ft4d.calculator import FT4DCalculator
from verification_core.ft4d.statistics import evaluate_recognition_test
from verification_core.ft4d.tree import FaultTree

# --- FT-1 ---------------------------------------------------------------------

UNIVERSE = [str(i) for i in range(1, 101)]


def _ids(start: int, stop: int) -> list[str]:
    return [str(i) for i in range(start, stop + 1)]


FT1_CASES: dict[str, dict[str, object]] = {
    # The plan's main example: overlapping D and E (thesis plan FT-1).
    "overlap": {"top": {"id": "TOP", "gate": "OR", "children": [{"id": "AND_AB", "gate": "AND", "children": ["A", "B"]},
                                                                   {"id": "OR_AB", "gate": "OR", "children": ["A", "B"]}]},
                "events": {"A": (_ids(1, 20), _ids(1, 8)), "B": (_ids(5, 34), _ids(5, 16))}},
    "disjoint": {"top": {"id": "TOP", "gate": "OR", "children": [{"id": "AND_AB", "gate": "AND", "children": ["A", "B"]},
                                                                    {"id": "OR_AB", "gate": "OR", "children": ["A", "B"]}]},
                 "events": {"A": (_ids(1, 20), _ids(1, 8)), "B": (_ids(51, 80), _ids(51, 62))}},
    "inclusion": {"top": {"id": "TOP", "gate": "OR", "children": [{"id": "AND_AB", "gate": "AND", "children": ["A", "B"]},
                                                                     {"id": "OR_AB", "gate": "OR", "children": ["A", "B"]}]},
                  "events": {"A": (_ids(1, 20), _ids(1, 8)), "B": (_ids(1, 30), _ids(1, 12))}},
    # A small composite tree: TOP = OR(AND(A, B), C).
    "composite": {"top": {"id": "TOP", "gate": "OR", "children": [{"id": "AND_AB", "gate": "AND", "children": ["A", "B"]},
                                                                     "C"]},
                  "events": {"A": (_ids(1, 20), _ids(1, 8)), "B": (_ids(5, 34), _ids(5, 16)),
                             "C": (_ids(86, 95), _ids(91, 95))}},
}


def _independent_sets(node: object, events: Mapping[str, tuple[list[str], list[str]]]) -> dict[str, tuple[set, set]]:
    """D and E of every node by plain set algebra (the reference)."""
    result: dict[str, tuple[set, set]] = {}

    def walk(item: object) -> tuple[set, set]:
        if isinstance(item, str):
            d, e = events[item]
            result[item] = (set(d), set(e))
            return result[item]
        children = [walk(child) for child in item["children"]]
        if item["gate"] == "OR":
            d = set().union(*(c[0] for c in children))
            e = set().union(*(c[1] for c in children))
        else:
            d = set.intersection(*(c[0] for c in children))
            e = set.intersection(*(c[1] for c in children))
        result[item["id"]] = (d, e)
        return d, e

    walk(node)
    return result


def _independent_rate_only(node: object, events, and_rule: str) -> dict[str, float]:
    """sigma_pe of every node when only the basic rates are known (sum for OR, min/product for AND)."""
    result: dict[str, float] = {}

    def walk(item: object) -> float:
        if isinstance(item, str):
            result[item] = len(events[item][1]) / len(UNIVERSE)
            return result[item]
        values = [walk(child) for child in item["children"]]
        value = sum(values) if item["gate"] == "OR" else (min(values) if and_rule == "min" else math.prod(values))
        result[item["id"]] = value
        return value

    walk(node)
    return result


def _flatten(node: Mapping[str, object]) -> dict[str, Mapping[str, object]]:
    out = {str(node["id"]): node}
    for child in node.get("children", []) or []:
        out.update(_flatten(child))
    return out


def run_ft1() -> dict[str, object]:
    cases = {}
    all_ok = True
    for name, case in FT1_CASES.items():
        events = case["events"]
        sets = _independent_sets(case["top"], events)
        # Dataset path: the shared calculator with U, D(n), E(n).
        params = {event: {"dataset_d": d, "dataset_e": e} for event, (d, e) in events.items()}
        tree = FaultTree.from_dict({"tree": {"top_event": case["top"]}, "params": params, "universal_dataset": UNIVERSE})
        computed = _flatten(_tree_dict(FT4DCalculator(tree, sigma_pf_source="dataset").calculate()))
        nodes = {}
        for node_id, (d, e) in sets.items():
            got = computed[node_id]
            expected_pf, expected_pe = len(d) / len(UNIVERSE), len(e) / len(UNIVERSE)
            ok = (math.isclose(got["sigma_pf"], expected_pf, abs_tol=1e-12)
                  and math.isclose(got["sigma_pe"], expected_pe, abs_tol=1e-12)
                  and set(got.get("dataset_e", [])) == e and set(got.get("dataset_d", [])) == d)
            all_ok &= ok
            nodes[node_id] = {"sigma_pf": got["sigma_pf"], "expected_sigma_pf": expected_pf,
                              "sigma_pe": got["sigma_pe"], "expected_sigma_pe": expected_pe, "match": ok}
        # Rate-only path: no sets, only sigma_pf and sigma_pb per basic event.
        rate_only = {}
        for and_rule in ("min", "product"):
            rate_params = {event: {"sigma_pf": len(d) / len(UNIVERSE), "sigma_pb": len(e) / len(d)}
                           for event, (d, e) in events.items()}
            rate_tree = FaultTree.from_dict({"tree": {"top_event": case["top"]}, "params": rate_params})
            got_rate = _flatten(_tree_dict(FT4DCalculator(rate_tree, sigma_pf_source="assumption",
                                                          and_rule=and_rule).calculate()))
            expected_rate = _independent_rate_only(case["top"], events, and_rule)
            per_node = {}
            for node_id, expected in expected_rate.items():
                true_rate = len(sets[node_id][1]) / len(UNIVERSE)
                match = math.isclose(got_rate[node_id]["sigma_pe"], expected, abs_tol=1e-12)
                # min-AND and the OR sum are upper bounds of the true rate; the product is an
                # independence assumption and is only reported (it is not compared as a bound).
                bound_holds = None if and_rule == "product" else got_rate[node_id]["sigma_pe"] >= true_rate - 1e-12
                if and_rule == "min":
                    all_ok &= match and bool(bound_holds)
                else:
                    all_ok &= match
                per_node[node_id] = {"sigma_pe": got_rate[node_id]["sigma_pe"], "expected": expected,
                                     "true_rate_from_sets": true_rate, "match": match, "upper_bound_holds": bound_holds}
            rate_only[and_rule] = per_node
        cases[name] = {"dataset_path": nodes, "rate_only": rate_only}
    return {"all_match": all_ok, "cases": cases}


def _tree_dict(calculated: Mapping[str, object]) -> Mapping[str, object]:
    return calculated["tree"] if "tree" in calculated and isinstance(calculated["tree"], Mapping) else calculated


# --- FT-2 ---------------------------------------------------------------------

FT2 = {"r0": 0.9, "epsilon": 0.025, "m": 3, "delta_total": 0.05}
FT2_CONDITIONS: dict[str, tuple[float, ...]] = {
    "single_r0.899": (0.899,), "single_r0.925": (0.925,), "single_r0.95": (0.95,),
    "vector_0.95_0.95_0.95": (0.95, 0.95, 0.95), "vector_0.899_0.95_0.95": (0.899, 0.95, 0.95),
}


def ft2_reference() -> dict[str, object]:
    """Required n, threshold and exact pass probabilities, computed without the code under test."""
    r0, eps, m, delta_total = FT2["r0"], FT2["epsilon"], FT2["m"], FT2["delta_total"]
    delta_b = delta_total / m
    n_req = math.ceil(math.log(2.0 / delta_b) / (2.0 * eps**2))
    k_req = math.ceil(n_req * (r0 + eps))
    code_n = evaluate_recognition_test(0, r0, eps, delta_b).required_sample_size
    code_k = evaluate_recognition_test(0, r0, eps, delta_b).required_correct_count
    # Every correct count: the code passes exactly when K >= k_req.
    pass_rule_ok = all(evaluate_recognition_test(k, r0, eps, delta_b).passed == (k >= k_req) for k in range(n_req + 1))
    below_n = evaluate_recognition_test(k_req, r0, eps, delta_b, n=n_req - 1)
    pass_probability = {f"{r}": float(binom.sf(k_req - 1, n_req, r)) for r in (0.85, 0.899, 0.9, 0.925, 0.95)}
    return {
        "delta_b": delta_b, "n_req": n_req, "k_req": k_req, "code_n_req": code_n, "code_k_req": code_k,
        "n_and_threshold_match": code_n == n_req and code_k == k_req,
        "pass_rule_matches_every_k": pass_rule_ok,
        "n_minus_1_flagged": not below_n.has_required_sample_size and not below_n.passed,
        "exact_pass_probability": pass_probability,
        # The false-pass probability is largest at r just below r0; it must not exceed delta_b.
        "max_false_pass_below_r0": float(binom.sf(k_req - 1, n_req, r0)),
        "false_pass_within_delta_b": float(binom.sf(k_req - 1, n_req, r0)) <= delta_b,
    }


def run_ft2_once(condition: str, seed: int) -> dict[str, object]:
    rates = FT2_CONDITIONS[condition]
    r0, eps, m, delta_total = FT2["r0"], FT2["epsilon"], FT2["m"], FT2["delta_total"]
    delta_b = delta_total / m
    rng = np.random.default_rng(seed)
    tests = []
    for rate in rates:
        n = evaluate_recognition_test(0, r0, eps, delta_b).required_sample_size
        correct = int((rng.random(n) < rate).sum())  # one correct/incorrect outcome per recognition sample
        tests.append(evaluate_recognition_test(correct, r0, eps, delta_b))
    row: dict[str, object] = {"condition": condition, "seed": seed}
    for index, (rate, test) in enumerate(zip(rates, tests)):
        row[f"event{index + 1}_r"] = rate
        row[f"event{index + 1}_correct"] = test.correct_count
        row[f"event{index + 1}_passed"] = test.passed
    row["any_false_pass"] = any(test.passed and rate < r0 for rate, test in zip(rates, tests))
    row["all_passed"] = all(test.passed for test in tests)
    if len(rates) > 1:
        events = [f"E{i + 1}" for i in range(len(rates))]
        tree = FaultTree.from_dict({"tree": {"top_event": {"id": "TOP", "gate": "OR", "children": events}},
                                    "params": {event: {"sigma_pf": 0.1, "sigma_pb": 0.1} for event in events}})
        calculator = FT4DCalculator(tree, sigma_pf_source="assumption")
        for event, test in zip(events, tests):
            calculator.set_basic_event_test(event, test)
        row["top_confidence"] = float(_tree_dict(calculator.calculate())["confidence"])
    return row
