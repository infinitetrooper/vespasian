"""5.8b: prediction accuracy is logged at every evaluation that had training since the one before it.

A confirmation starts straight after the periodic evaluation that met both marks, with no update in between, so it has
no window to measure. 5.5 attempt 3 met every mark and was recorded as not passed for that reason alone."""
from __future__ import annotations

from vespasian.selfplay.run5 import prediction_logged


def ev(kind, updates, acc, labels=1000):
    return {"kind": kind, "updates": updates, "pred_acc": acc, "pred_labels": labels if acc is not None else 0}


def test_a_confirmation_with_no_update_since_the_last_evaluation_needs_no_accuracy():
    # attempt 3's shape: periodic at update 221, then the confirmation and the information-only runs, also at 221
    assert prediction_logged([ev("periodic", 181, 0.49), ev("periodic", 221, 0.487), ev("confirm", 221, None),
                              ev("top_choice", 221, None), ev("heldout", 221, None)])


def test_a_missing_accuracy_after_training_still_fails():
    assert not prediction_logged([ev("periodic", 27, None)])
    assert not prediction_logged([ev("periodic", 27, 0.1), ev("periodic", 54, None)])
    assert not prediction_logged([ev("periodic", 27, 0.1), ev("final", 54, None)])
    assert not prediction_logged([ev("periodic", 27, 0.1), ev("confirm", 28, None)])


def test_an_unmeasured_window_is_not_hidden_by_a_later_evaluation_of_the_same_weights():
    assert not prediction_logged([ev("periodic", 27, 0.1), ev("periodic", 54, None), ev("confirm", 54, None)])


def test_no_evaluations_or_no_update_count_fails():
    assert not prediction_logged([])
    assert not prediction_logged([ev("confirm", 0, None)])
    assert not prediction_logged([ev("periodic", 27, 0.1), ev("confirm", None, None)])
    assert not prediction_logged([ev("periodic", 27, float("nan"))])


def test_all_measured_passes():
    assert prediction_logged([ev("periodic", 27, 0.1), ev("periodic", 54, 0.2), ev("final", 60, 0.2)])
