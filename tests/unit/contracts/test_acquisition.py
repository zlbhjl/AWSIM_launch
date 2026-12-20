"""Acquisition records and the rows an evaluation may use (contracts/acquisition.py)."""

from __future__ import annotations

import pandas as pd
import pytest

from contracts.acquisition import (
    EXPLORATION,
    INDEPENDENT,
    UNKNOWN,
    acquisition_fields,
    acquisition_of,
    condition_signature,
    drop_redelivered,
    select_for_evaluation,
    uniform_law,
)

LAW = uniform_law({"x0": (-2, 2)})
OTHER_LAW = uniform_law({"x0": (-1, 1)})
SIG = condition_signature(target="dynamics", case_kind="ou_scalar",
                          fixed_inputs={"model_params": {"theta": 1, "sigma": 0}}, varied=["x0"])
OTHER_SIG = condition_signature(target="dynamics", case_kind="ou_scalar",
                                fixed_inputs={"model_params": {"theta": 2, "sigma": 0}}, varied=["x0"])


def test_signature_ignores_key_order_number_type_seeds_and_varied_inputs() -> None:
    same = condition_signature(target="dynamics", case_kind="ou_scalar", varied=["x0"],
                               fixed_inputs={"x0": 1.5, "sde_seed": 9, "model_params": {"sigma": 0.0, "theta": 1.0}})
    assert same == SIG
    assert OTHER_SIG != SIG


def test_unrecorded_acquisition_is_unknown_and_not_inferred_from_the_reason() -> None:
    frame = pd.DataFrame({
        "acquisition": [EXPLORATION, INDEPENDENT, None, "", "something"],
        "reason": ["STEP2", "SMC: Fixed Sampling", "SMC: Fixed Sampling", "SMC", "SMC"],
    })
    assert acquisition_of(frame).tolist() == [EXPLORATION, INDEPENDENT, UNKNOWN, UNKNOWN, UNKNOWN]
    assert acquisition_of(pd.DataFrame({"reason": ["SMC"]})).tolist() == [UNKNOWN]


def test_independent_draw_needs_its_law() -> None:
    with pytest.raises(ValueError):
        acquisition_fields(INDEPENDENT, signature=SIG)
    assert acquisition_fields(EXPLORATION, signature=SIG) == {"acquisition": EXPLORATION, "condition_signature": SIG}


def test_a_redelivered_trial_counts_once_and_a_new_trial_separately() -> None:
    frame = pd.DataFrame({
        "experiment_id": ["a", "a", "a", "b"],
        "sample_index": [1, 1, 2, 1],
        "status": ["execution_error", "success", "success", "success"],
    })
    kept, dropped = drop_redelivered(frame)
    assert dropped == 1
    assert kept.index.tolist() == [1, 2, 3]  # the successful attempt of a#1 is kept


def test_redelivery_keeps_rows_with_missing_trial_identifiers() -> None:
    frame = pd.DataFrame({
        "experiment_id": ["iid", None, "iid", "iid", None],
        "sample_index": [1, None, None, 1, 1],
        "status": ["execution_error", "success", "success", "success", "success"],
    })

    kept, dropped = drop_redelivered(frame)

    assert dropped == 1
    assert kept.index.tolist() == [1, 2, 3, 4]


def _row(acquisition, *, law=LAW, signature=SIG, experiment="e", index, status="success"):
    row = {"experiment_id": experiment, "sample_index": index, "status": status, "x0": 0.0, "v": float(index)}
    if acquisition is not None:
        row.update(acquisition=acquisition, condition_signature=signature)
        if acquisition == INDEPENDENT:
            row["acquisition_law"] = law
    return row


def _mixed() -> pd.DataFrame:
    return pd.DataFrame([
        _row(EXPLORATION, experiment="gp", index=1),
        _row(EXPLORATION, experiment="gp", index=2),
        _row(INDEPENDENT, index=1),
        _row(INDEPENDENT, index=2, status="execution_error"),
        _row(INDEPENDENT, index=2),  # the redelivered trial e#2
        _row(INDEPENDENT, index=3),
        _row(INDEPENDENT, law=OTHER_LAW, experiment="narrow", index=1),  # another input law
        _row(INDEPENDENT, signature=OTHER_SIG, experiment="theta2", index=1),  # other fixed conditions
        _row(None, experiment="old", index=1),  # acquisition not recorded
    ])


def test_independent_evaluation_uses_only_draws_from_the_law_under_the_conditions() -> None:
    rows, summary = select_for_evaluation(_mixed(), law=LAW, signature=SIG, independent_only=True)
    assert rows["experiment_id"].tolist() == ["e", "e", "e"]
    assert rows["sample_index"].tolist() == [1, 2, 3]
    assert (rows["status"] == "success").all()
    assert summary["redelivered_duplicates_dropped"] == 1
    assert summary["rows_other_conditions"] == 1


def test_kde_reuse_takes_the_conditions_rows_and_counts_unknown_ones_apart() -> None:
    rows, summary = select_for_evaluation(_mixed(), law=LAW, signature=SIG, independent_only=False)
    assert "theta2" not in set(rows["experiment_id"])
    assert summary["selected_by_acquisition"] == {EXPLORATION: 2, INDEPENDENT: 4, UNKNOWN: 1}
    assert summary["rows_selected"] == 7
