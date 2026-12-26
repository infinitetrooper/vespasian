"""LA6: advice mode without a simulator: which decisions, the target's way through the ring to the rollout, the settings."""
from __future__ import annotations

import json
import pickle

import numpy as np
import pytest
import torch

from tests.phase5.conftest import decoded, real_arrays, real_rows  # noqa: F401 (fixtures)
from tests.phase5.test_pack5 import _traj
from vespasian.lookahead import settings
from vespasian.lookahead.advice import Advice, picked
from vespasian.model5.pack import PackError, pack5, unpack5, unpack5_raw
from vespasian.selfplay import learner

CFG = settings.train({"train": {"depth": 1, "share": 0.3, "my_width": 3}})
POLICY = torch.tensor([0.05, 0.4, 0.3, 0.05, 0.2], dtype=torch.float64)


# ------------------------------------------------------------------------------------------------ which decisions
def test_the_share_of_decisions():
    for share in (0.05, 0.25):
        got = np.mean([picked(11, g, s, r, share) for g in range(5000) for s in ("p1", "p2") for r in range(6)])
        assert got == pytest.approx(share, abs=0.004)
    assert not any(picked(11, g, "p1", 1, 0) for g in range(100)) and all(picked(11, g, "p1", 1, 1) for g in range(100))
    # a larger share keeps the smaller share's decisions; each part of the name counts
    small = {(g, r) for g in range(500) for r in range(6) if picked(11, g, "p1", r, 0.05)}
    assert small <= {(g, r) for g in range(500) for r in range(6) if picked(11, g, "p1", r, 0.25)}
    assert small != {(g, r) for g in range(500) for r in range(6) if picked(12, g, "p1", r, 0.05)}
    assert small != {(g, r) for g in range(500) for r in range(6) if picked(11, g, "p2", r, 0.05)}


def _game(ad, g="g1", seed=7):
    ad.driver.open({"g": g, "seed": seed}, {"p1": ad.cfg, "p2": ad.cfg}, mode="advice")


def _msg(q, g="g1", rq=None, kind="move"):
    return {"t": "decide", "w": 0, "g": g, "s": "p1", "q": q, "kind": kind, "rq": q if rq is None else rq, "n": 5}


def _done(q, g="g1", **kw):
    return {"t": "la_done", "w": 0, "g": g, "s": "p1", "q": q, "skipped": None, "cut": None, "rows": 7, "steps": 6, "ms": 5.0,
            "worlds": [{"opp": ["a"], "sigma": [1.0], "table": [[0.5], [0.56], [0.5]]}], **kw}


def test_targets_wait_for_the_games_end_and_are_counted():
    ad = Advice({**CFG, "share": 1.0}, run_seed=3)
    _game(ad)
    for q, more in ((1, {}), (2, {"skipped": "unsupported:illusion", "worlds": []}), (3, {})):
        f, a = ad.driver.decide(_msg(q), POLICY, 0.5, "train", raw=4)
        assert a == 4 and f["mode"] == "advice"
        assert ad.driver.frame(_done(q, **more), "learner", 0) == ()
    ad.driver.decide(_msg(9, kind="switch"), POLICY, 0.5, "train", raw=4)
    ad.driver.close("g1")
    got = ad.take("g1")
    assert sorted(got) == [1, 3] and got[1][0].tolist() == [1, 2, 4] and ad.take("g1") == {}
    s = ad.summary()
    prior = np.array([0.4, 0.3, 0.2]) / 0.9
    p = prior * np.exp(np.array([0.5, 0.56, 0.5]) / CFG["temperature"])
    p /= p.sum()
    assert np.allclose(got[1][1], p, atol=1e-6)
    assert (s["turns"], s["picked"], s["looked"], s["skipped"]) == (3, 3, 2, {"unsupported:illusion": 1})
    assert s["differs"] == 1.0 and s["gain"] == pytest.approx(float((p - prior) @ [0.5, 0.56, 0.5]), rel=1e-4)
    assert s["ms_mean"] == 5.0


def test_a_game_that_dies_leaves_nothing_behind():
    ad = Advice({**CFG, "share": 1.0}, run_seed=3)
    _game(ad)
    ad.driver.decide(_msg(1), POLICY, 0.5, "train", raw=4)
    ad.driver.frame(_done(1), "learner", 0)
    ad.driver.decide(_msg(2), POLICY, 0.5, "train", raw=4)               # on its way when the worker dies
    ad.driver.close("g1")
    assert ad.driver.frame(_done(2), "learner", 0) == ()                  # late
    ad.take("g1")
    assert not ad.targets and not ad.driver.pending and ad.summary()["lost"] == 1


def test_the_choice_is_by_the_battle_and_the_round():
    def chosen(g, first_q):
        ad = Advice(CFG, run_seed=3)
        _game(ad, g, seed=99)
        return [isinstance(ad.driver.decide(_msg(first_q + r, g, rq=r), POLICY, 0.5, "train", raw=4), tuple) for r in range(200)]
    a = chosen("lt0", 1)
    assert a == chosen("lt77", 4000) and 30 < sum(a) < 90


def test_the_log(tmp_path):
    now = [0.0]
    ad = Advice({**CFG, "share": 1.0}, run_seed=3, log=tmp_path / "la.jsonl", clock=lambda: now[0])
    for k in range(3):
        _game(ad, f"g{k}")
        ad.driver.decide(_msg(1, f"g{k}"), POLICY, 0.5, "train", raw=4)
        ad.driver.frame(_done(1, f"g{k}"), "learner", 0)
        now[0] += 40
        ad.take(f"g{k}")
    ad.flush()
    rows = [json.loads(x) for x in (tmp_path / "la.jsonl").read_text().splitlines()]
    assert [r["looked"] for r in rows] == [2, 3] and rows[0]["depth"] == 1


# ------------------------------------------------------------------------------------------------ the ring
def _advised(ns):
    """Targets for every third step with two options or more."""
    return [(np.array([1, 0], np.int16), np.array([0.25, 0.75], np.float32)) if n >= 2 and i % 3 == 0 else None
            for i, n in enumerate(ns)]


def test_ring_records_with_and_without_targets(real_rows, real_arrays):  # noqa: F811
    blocks, ns, opp, nums = _traj(real_rows, real_arrays)
    plain = pack5(blocks, ns, opp, **nums)
    assert pack5(blocks, ns, opp, **nums, la=None) == plain == pack5(blocks, ns, opp, **nums, la=[None] * len(ns))
    assert len(pickle.loads(plain)) == 3 and "la" not in pickle.loads(plain)[2]
    la = _advised(ns)
    rec = pack5(blocks, ns, opp, **nums, la=la)
    old, new = unpack5(plain), unpack5(rec)
    assert all(len(x) == 9 for x in old) and all(len(x) == 10 for x in new)
    for x, y, t in zip(old, new, la):
        assert x[2:] == y[2:9]
        assert (y[9] is None) == (t is None)
        if t is not None:
            assert np.array_equal(y[9][0], t[0]) and np.array_equal(y[9][1], t[1])
    assert unpack5_raw(rec)[:2] == unpack5_raw(plain)[:2]


@pytest.mark.parametrize("bad", [([0, 99999], [0.5, 0.5]), ([0, 0], [0.5, 0.5]), ([0, 1], [0.5, 0.6]), ([0, 1], [1.5, -0.5]),
                                 ([0, 1], [float("nan"), 1.0]), ([0], [1.0]), ([0, 1], [1.0]), ([-1, 1], [0.5, 0.5])])
def test_a_bad_target_is_refused(real_rows, real_arrays, bad):  # noqa: F811
    blocks, ns, opp, nums = _traj(real_rows, real_arrays)
    i = next(i for i, n in enumerate(ns) if n >= 2)
    la = [None] * len(ns)
    la[i] = (np.array(bad[0], np.int32), np.array(bad[1], np.float32))
    with pytest.raises(PackError, match="target"):
        pack5(blocks, ns, opp, **nums, la=la)
    with pytest.raises(PackError):
        pack5(blocks, ns, opp, **nums, la=la[:-1])


@pytest.mark.parametrize("fast", [True, False])
def test_the_rollout(real_rows, real_arrays, fast, monkeypatch):  # noqa: F811
    monkeypatch.setattr(learner, "FAST_COLLATE", fast)
    blocks, ns, opp, nums = _traj(real_rows, real_arrays)
    la = _advised(ns)
    plain, rec = pack5(blocks, ns, opp, **nums), pack5(blocks, ns, opp, **nums, la=la)
    ro, ent = learner.make_rollout5([plain, rec, plain])                 # mixed: an update may straddle both
    was, ent0 = learner.make_rollout5([plain, plain, plain])
    assert was.la is None and ent == ent0
    m = len(ns)
    idx, p = ro.la
    assert idx.shape == p.shape == (3 * m, learner.LA_WIDTH) and (idx[:m] == -1).all() and (idx[2 * m:] == -1).all()
    for i, t in enumerate(la):
        want = [] if t is None else t[0].tolist()
        assert idx[m + i][:len(want)].tolist() == want and (idx[m + i][len(want):] == -1).all()
        assert p[m + i].sum() == (0 if t is None else 1)
    assert all(torch.equal(ro.batch[k], was.batch[k]) for k in was.batch) and torch.equal(ro.old_logp, was.old_logp)
    assert learner.make_rollout5([pack5(blocks, ns, opp, **nums, la=[None] * m)])[0].la is None


# ------------------------------------------------------------------------------------------------ from the settings file
def test_from_the_settings_file_to_the_trainer():
    from vespasian import models
    from vespasian.ops import run

    base = json.loads((models.ROOT / "models" / "md-v2.json").read_text()) if hasattr(models, "ROOT") else models.load("models/md-v2.json")
    render = lambda s: models.render(s, run_seed=5, k_updates=2, dev=True)                              # noqa: E731
    assert "look_ahead" not in run.trainer_options(render(base))
    off = {**base, "look_ahead": {"train": {"depth": 0}, "play": {"depth": 2}}}
    assert "look_ahead" not in run.trainer_options(render(off))
    for depth in (1, 2, 3):
        on = {**base, "look_ahead": {"train": {"depth": depth, "share": 0.1}}}
        got = run.trainer_options(render(on))["look_ahead"]
        assert got == settings.train(on["look_ahead"]) and got["depth"] == depth and got["share"] == 0.1
