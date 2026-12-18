"""The counted checks of the Rust-frame path at small counts (5.13 with 5.1i; 5.8a), one worker each. The formal counts
run in `verify phase-5` (part C calls vespasian.model5.rustcheck). Added with part B.

    opp_check: every round's opponent arrays from Rust frames equal the answer key (Encoder4 on the echoed observation),
        every head's tk equals token_keys(obs4), every n equals the option-row count; and the check is not blind: a
        planted error in the product path's key matching is found.
    label_check5 (after the merge: needs part A's collate5): learner-vs-learner games through the actor and
        TrainProgram with Frames5; every stored label is the opponent's accepted choice (replayed with Showdown), and
        the ring records hold exactly those labels.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

SEED_OPPCHECK = 51305
SEED_LABEL5 = 51306


def test_opponent_arrays_equal_the_answer_key_on_a_real_worker():
    from vespasian.model5.rustcheck import opp_check

    r = opp_check(120, SEED_OPPCHECK, workers=1, games_per_worker=4, n_teams=12, timeout_s=1800)
    assert r["passed"], {k: v for k, v in r.items() if k != "first_diffs"} | {"first": r["first_diffs"][:3]}
    assert r["open"] > 0 and r["closed"] > 0 and r["paired_rounds"] > 0


def test_the_opponent_check_finds_a_planted_mismatch(monkeypatch):
    """Negative control: the product path matching tokens by the wrong key (own and opp not swapped) is caught."""
    from vespasian.model5 import opp as oppmod
    from vespasian.model5 import rustcheck

    real = oppmod.opp_arrays
    calls = {"n": 0}

    def planted(op, op_tk, me_tk, op_n):
        calls["n"] += 1
        if isinstance(op, dict) and type(op).__name__ == "Arrays":   # only the product side (decoded Rust block)
            out = real(op, op_tk, me_tk, op_n)
            out["o_sopt_cat"] = out["o_sopt_cat"].copy()
            out["o_sopt_cat"][0, 0, 1] += 1   # one token reference off by one
            return out
        return real(op, op_tk, me_tk, op_n)

    monkeypatch.setattr(oppmod, "opp_arrays", planted)
    r = rustcheck.opp_check(40, SEED_OPPCHECK + 1, workers=1, games_per_worker=2, n_teams=6, timeout_s=1800)
    assert calls["n"] > 0 and r["differing"] > 0 and not r["passed"]


def test_stored_labels_are_the_opponents_actual_choices():
    """5.8a at a small count, after the merge (part A's collate5): any model that scores the legal options will do."""
    import torch

    from vespasian.model5.rustcheck import label_check5

    class M(torch.nn.Module):
        def __init__(self):
            super().__init__()
            self.w = torch.nn.Linear(1, 1)

        def forward(self, b, predict=False):
            B, N = b["opt_mask"].shape
            x = b["field_num"].float().reshape(B, -1).sum(-1, keepdim=True)
            logits = (self.w(x) * torch.arange(N, dtype=torch.float32)[None, :] * 1e-3)
            return SimpleNamespace(logits=logits.masked_fill(~b["opt_mask"], float("-inf")),
                                   value=torch.sigmoid(self.w(x)).squeeze(-1), pred_logits=None)

    r = label_check5(40, SEED_LABEL5, M(), workers=1, games_per_worker=2, n_teams=12, timeout_s=1800)
    assert r["passed"], {k: v for k, v in r.items() if k != "problems"} | {"problems": r["problems"][:3]}
    assert r["labelled"] >= 40 and r["ring_records"] > 0 and r["ring_label_mismatches"] == 0
