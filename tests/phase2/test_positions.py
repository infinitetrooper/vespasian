"""Real positions for the formal checks (U5, added): the collection through the match-mode bridge, the 2.9a
label check against Showdown replays (rqchoices.js, an independent source), 2.9e on real games, and the
order-free position key that 2.1's "distinct examples" rests on. Small counts; verify phase-2 runs the
formal ones.

Contract (vespasian/selfplay/trajectory.py, vespasian/model/encoder.py):
  collect_positions(n, seed, labelled_only=False, distinct=False, encoder=None) -> n rows
      {g, side, q, rq, kind, obs, opts, actions, action, reward, opp, opp_label, opp_q}
  fit_examples(n, seed) -> (EncodedBatch, targets {action, value, opp_label}, rows)
  label_check(n_decisions, seed) -> {labelled, label_ok, match_fraction, unlabelled_ok_fraction,
      action_ok_fraction, steps_complete, problems, all_ok, ...}
  labels_off_check(n_games, seed) -> {games, same, differ, labels_with_labels_off, all_ok, ...}
  Position.key(): the same for a shuffled copy of a decision (shuffle_position), different for different inputs
"""
from __future__ import annotations


def test_label_check_matches_the_replays():
    """Check 2.9a at a small count: every label is the opponent's accepted choice in Showdown's replay."""
    from vespasian.selfplay.trajectory import label_check

    r = label_check(120, seed=4)
    assert r["labelled"] >= 120 and r["games"] >= 1
    assert r["label_ok"] == r["labelled"] and r["match_fraction"] == 1.0
    assert r["unlabelled_ok_fraction"] == 1.0 and r["action_ok_fraction"] == 1.0
    assert r["steps_complete"] and r["problems"] == []


def test_labels_off_gives_the_same_real_training_data():
    """Check 2.9e on real games: labels on or off, the same steps, actions and rewards."""
    from vespasian.selfplay.trajectory import labels_off_check

    r = labels_off_check(6, seed=5)
    assert r["all_ok"] and r["games"] >= 6 and r["differ"] == 0 and r["labels_with_labels_off"] == 0
    assert r["labelled_on"] > 0 and r["labelled_off"] == 0


def test_collected_positions_and_fit_examples():
    import torch

    from vespasian.model.encoder import Encoder
    from vespasian.selfplay.trajectory import collect_positions, fit_examples

    enc = Encoder()
    rows = collect_positions(80, seed=6)
    assert len(rows) == 80
    assert all(len(r["actions"]) == len(r["opts"]) >= 2 and 0 <= r["action"] < len(r["actions"]) for r in rows)
    assert all(r["reward"] in (0.0, 0.5, 1.0) for r in rows)
    for r in rows:
        if r["opp_label"] >= 0:
            assert r["opp"]["s"] != r["side"] and r["opp"]["rq"] == r["rq"]
            assert 0 <= r["opp_label"] < len(r["opp"]["actions"])
        else:
            assert r["opp"] is None
    batch, targets, ex = fit_examples(40, seed=7, encoder=enc)
    batch.validate()
    assert len(batch) == 40 and all(r["opp_label"] >= 0 for r in ex)
    assert len({enc.encode(r["obs"], r["opts"], None).key() for r in ex}) == 40
    assert torch.equal(targets["action"], torch.tensor([r["action"] for r in ex]))
    assert bool((targets["opp_label"] >= 0).all())
    assert bool((batch.opt_mask.sum(1) > targets["action"]).all())
    assert bool((batch.oopt_mask.sum(1) > targets["opp_label"]).all())


def test_position_key_ignores_order_only():
    import json
    import subprocess
    from pathlib import Path

    from vespasian.model.encoder import Encoder, shuffle_position

    root = Path(__file__).resolve().parents[2]
    out = subprocess.run(["node", "engine/tools/sample_positions.js", "--seed", "5", "--games", "2"],
                         cwd=root, capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    rows = [json.loads(x) for x in out.stdout.splitlines() if x.strip()]
    rows = [r for r in rows if not r["forced"]]
    enc = Encoder()
    keys = [enc.encode(r["obs"], r["opts"], r["opp"]).key() for r in rows]
    shuffled = [enc.encode(*shuffle_position(r["obs"], r["opts"], r["opp"], seed=i)).key()
                for i, r in enumerate(rows)]
    assert keys == shuffled
    assert len(set(keys)) == len(keys)
