"""The thin encoder on real positions from the engine (2.2c, 2.2e at the observation level).

Positions come from `node engine/tools/sample_positions.js --seed S --games N` (random-vs-random games with
Phase 1's team source): one JSON line per decision {g, side, rq, kind, obs, opts, actions, chosen, forced,
opp} where opp is the opponent's decision in the same round ({obs?, opts, actions, request, chosen}) or null.

Contract (vespasian/model/encoder.py):
  Encoder() -> enc ; enc.encode(obs, opts, opp=None) -> one position ; enc.collate(positions) -> EncodedBatch
      (vespasian/model/batch.py); options keep their order, so option i of the batch is actions[i]
  shuffle_position(obs, opts, opp, seed) -> (obs, opts, opp) with each side's Pokémon order and each
      Pokémon's move order shuffled and the options rewritten to match (same options, same order)
"""
from __future__ import annotations

import json
import subprocess

import pytest
import torch


@pytest.fixture(scope="module")
def positions():
    from pathlib import Path

    here = Path(__file__).resolve().parents[2]
    out = subprocess.run(["node", "engine/tools/sample_positions.js", "--seed", "3", "--games", "3"],
                         cwd=here, capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    rows = [json.loads(line) for line in out.stdout.splitlines() if line.strip()]
    return [r for r in rows if not r["forced"]]


def test_positions_encode_with_one_row_per_option(positions):
    from vespasian.model.encoder import Encoder

    enc = Encoder()
    assert len(positions) > 30
    kinds = {p["kind"] for p in positions}
    assert {"preview", "move"} <= kinds
    batch = enc.collate([enc.encode(p["obs"], p["opts"], p["opp"]) for p in positions])
    assert len(batch) == len(positions)
    for i, p in enumerate(positions):
        assert int(batch.opt_mask[i].sum()) == len(p["actions"]) == len(p["opts"])
        assert bool(batch.preview[i]) == (p["kind"] == "preview")
        if p["kind"] == "preview":
            assert len(p["actions"]) == 90
        if p["opp"] is not None:
            assert int(batch.oopt_mask[i].sum()) == len(p["opp"]["actions"])
        else:
            assert int(batch.oopt_mask[i].sum()) == 0


def test_encoding_is_deterministic(positions):
    from vespasian.model.encoder import Encoder

    enc = Encoder()
    a = enc.collate([enc.encode(p["obs"], p["opts"], p["opp"]) for p in positions[:20]])
    b = enc.collate([enc.encode(p["obs"], p["opts"], p["opp"]) for p in positions[:20]])
    assert torch.equal(a.tok_cat, b.tok_cat) and torch.equal(a.opt, b.opt)


def test_shuffled_team_and_move_order_give_the_same_probabilities(positions):
    """Check 2.2e at the observation level (the formal run uses 1,000 positions)."""
    from vespasian.model.encoder import Encoder, shuffle_position
    from vespasian.model.net import ThinNet
    from vespasian.model.sampling import full_probs

    torch.manual_seed(0)
    model = ThinNet(width=64).eval()
    enc = Encoder()
    rows = [p for p in positions if p["opp"] is not None][:40]
    a = enc.collate([enc.encode(p["obs"], p["opts"], p["opp"]) for p in rows])
    sh = [shuffle_position(p["obs"], p["opts"], p["opp"], seed=i) for i, p in enumerate(rows)]
    b = enc.collate([enc.encode(o, x, y) for o, x, y in sh])
    assert not torch.equal(a.tok_cat, b.tok_cat)
    with torch.no_grad():
        oa, ob = model(a), model(b)
    assert (full_probs(oa.logits) - full_probs(ob.logits)).abs().max() <= 1e-5
    assert (full_probs(oa.pred_logits) - full_probs(ob.pred_logits)).abs().max() <= 1e-5
    assert (oa.value - ob.value).abs().max() <= 1e-5


def test_opp_part_equals_the_opponent_arrays_of_encode(positions):
    """Added (U6): the actor encodes with opp=None when it acts and adds the opponent-prediction arrays later
    with Encoder.opp_part; together they must be exactly encode(obs, opts, opp)."""
    import numpy as np

    from vespasian.model.encoder import Encoder

    enc = Encoder()
    rows = [p for p in positions if p["opp"] is not None]
    assert rows and any(p["kind"] == "preview" for p in rows) and any(p["kind"] != "preview" for p in rows)
    for p in rows:
        full = enc.encode(p["obs"], p["opts"], p["opp"])
        bare = enc.encode(p["obs"], p["opts"], None)
        osopt, oix, opv = enc.opp_part(p["obs"], p["opts"], p["opp"])
        assert np.array_equal(full.osopt, osopt) and np.array_equal(full.oopt_ix, oix) and np.array_equal(full.opv, opv)
        for name in ("tok_cat", "tok_num", "mv_cat", "mv_num", "mv_mask", "sopt", "opt_ix", "pv"):
            assert np.array_equal(getattr(full, name), getattr(bare, name)), name
        assert bare.oopt_ix.shape[0] == 0
