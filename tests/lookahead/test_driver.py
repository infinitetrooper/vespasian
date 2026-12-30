"""LA4: vespasian/lookahead/driver.py without an engine: which decisions are looked ahead, the frames, the choice, the fallbacks."""
from __future__ import annotations

import numpy as np
import pytest
import torch

from vespasian.lookahead import settings
from vespasian.lookahead.driver import Driver, looked, pooled

CFG = settings.play({"play": {"depth": 1, "my_width": 3}})
POLICY = torch.tensor([0.05, 0.4, 0.3, 0.05, 0.2], dtype=torch.float64)


def driver(cfg=CFG, mode="play", **kw):
    d = Driver(**kw)
    spec = {"g": "g1", "seed": 7}
    d.open(spec, {"p1": cfg, "p2": None}, mode=mode)
    return d, spec


def msg(q=1, s="p1", kind="move", n=5):
    return {"t": "decide", "w": 0, "g": "g1", "s": s, "q": q, "kind": kind, "rq": 3, "n": n}


def done(q=1, table=((0.2, 0.2), (0.9, 0.8), (0.1, 0.1)), sigma=(0.5, 0.5), **kw):
    return {"t": "la_done", "w": 0, "g": "g1", "s": "p1", "q": q, "skipped": None, "cut": None, "rows": 7, "steps": 6, "ms": 5.0,
            "worlds": [{"opp": ["a", "b"], "sigma": list(sigma), "table": [list(r) for r in table]}], **kw}


def test_the_game_frame_names_each_seats_block():
    _, spec = driver()
    assert spec["la"]["p2"] is None and spec["la"]["p1"]["depth"] == 1 and spec["la"]["p1"]["opp_width"] == 3


def test_only_turn_decisions_of_a_seat_that_looks_ahead():
    d, _ = driver()
    assert d.wants(("g1", "p1", 1), CFG, "move", POLICY)
    for kind in ("preview", "switch"):
        assert not d.wants(("g1", "p1", 1), CFG, kind, POLICY)
        assert d.decide(msg(kind=kind), POLICY, 0.5, "trimmed", raw=4) == 4
    assert not d.wants(("g1", "p2", 1), None, "move", POLICY)
    assert d.decide(msg(s="p2"), POLICY, 0.5, "trimmed", raw=2) == 2
    assert d.c["started"] == 0


def test_team_preview_is_looked_ahead_only_when_the_block_says_so():
    cfg = settings.play({"play": {"depth": 1, "my_width": 3, "preview": 2, "preview_worlds": 4}})
    d, spec = driver(cfg)
    assert (spec["la"]["p1"]["preview"], spec["la"]["p1"]["preview_worlds"]) == (2, 4)
    assert d.wants(("g1", "p1", 1), cfg, "preview", POLICY) and not d.wants(("g1", "p1", 1), cfg, "switch", POLICY)
    frame = d.decide(msg(kind="preview"), POLICY, 0.5, "trimmed", raw=4)
    assert frame["t"] == "la" and frame["cand"] == [1, 2, 4]
    assert d.frame(done(), "A", 0) in (1, 2, 4) and d.summary()["looked"] == 1
    assert d.decide(msg(q=2, kind="switch"), POLICY, 0.5, "trimmed", raw=4) == 4
    advice = settings.train({"train": {"depth": 1, "share": 1.0}})                 # advice has no team preview
    a, _ = driver(advice, mode="advice")
    assert a.decide(msg(kind="preview"), POLICY, 0.5, "train", raw=4) == 4 and a.c["turns"] == 0


def test_skip_top_prob():
    cfg = {**CFG, "skip_top_prob": 0.8}
    d, _ = driver(cfg)
    assert d.wants(("g1", "p1", 1), cfg, "move", torch.tensor([0.79, 0.21]))
    assert not d.wants(("g1", "p1", 1), cfg, "move", torch.tensor([0.8, 0.2]))
    assert d.wants(("g1", "p1", 1), CFG, "move", torch.tensor([1.0, 0.0]))      # 1.0 = never skip
    assert d.decide(msg(), torch.tensor([0.9, 0.1, 0, 0, 0]), 0.5, "trimmed", raw=0) == 0
    assert d.skipped == {"top_prob": 1}


def test_play_mode_sends_la_and_answers_from_the_table():
    got = []
    keep = []
    d, _ = driver(keep=keep)
    f = d.decide(msg(), POLICY, 0.55, "trimmed", raw=0, then=got.append)
    assert f == {"t": "la", "w": 0, "g": "g1", "s": "p1", "q": 1, "cand": [1, 2, 4], "value": 0.55, "seed": f["seed"], "mode": "play"}
    assert got == []
    assert d.frame(done(), "A", 0) == 2                                  # the second candidate is far ahead
    assert got == [2] and d.c == {**d.c, "started": 1, "looked": 1, "raw": 0, "lost": 0}
    r = keep[0]
    assert r["action"] == 2 and r["cand"] == [1, 2, 4]
    at, p = looked(r["prior"], range(3), r["worlds"], CFG)               # the record replays to the same policy
    assert np.array_equal(p, r["probs"]) and [r["cand"][a] for a in at] == r["kept"]


def test_the_move_does_not_depend_on_the_running_number_or_the_game_id():
    def play(g, q, bump=0.0):
        d = Driver()
        d.open({"g": g, "seed": 7}, {"p1": CFG})
        out = []
        for k in range(40):
            f = d.decide({**msg(q + k), "g": g}, POLICY + bump, 0.5, "trimmed", raw=0)
            out.append((f["seed"], d.frame({**done(q + k, table=((0.5, 0.5 + bump), (0.51, 0.5), (0.52, 0.5))), "g": g}, "A", 0)))
        return out
    a = play("g1", 1)
    assert a == play("lg99", 5000) and len({x for _, x in a}) > 1 and len({s for s, _ in a}) == 40
    assert a == play("g1", 1, bump=5e-8)                                 # a change of the last float32 digit


@pytest.mark.parametrize("over, reason", [
    ({"skipped": "unsupported:illusion", "worlds": []}, "unsupported:illusion"),
    ({"skipped": "budget"}, "budget"),
    ({"skipped": "error:the model's answer has 3 rows"}, "error"),
    ({"worlds": [{"opp": ["a", "b"], "sigma": [0.5, 0.5], "table": [[0.1, 0.2], [None, 0.1], [None, None]]}], "cut": "max_leaves"},
     "incomplete:max_leaves"),
    ({"worlds": [{"opp": ["a"], "sigma": [1.0], "table": [[7.0], [0.1], [0.1]]}]}, "error"),
])
def test_a_look_ahead_without_a_table_plays_the_raw_choice(over, reason):
    got = []
    d, _ = driver()
    d.decide(msg(), POLICY, 0.5, "trimmed", raw=3, then=got.append)
    assert d.frame({**done(), **over}, "A", 0) == 3 and got == [3]
    assert d.skipped == {reason: 1} and d.c["raw"] == 1 and not d.pending


def test_incomplete_rows_are_left_out():
    w = {"opp": ["a", "b"], "sigma": [0.5, 0.5], "table": [[0.5, 0.5], [None, 1.0], [0.9, 0.9]]}
    cand, p = looked([0.05, 0.4, 0.3, 0.05, 0.2], [1, 2, 4], [w], CFG)
    assert list(cand) == [1, 4] and p.shape == (2,) and p[1] > 0.99


def test_worlds():
    full = {"opp": ["a"], "sigma": [1.0], "table": [[0.5], [0.6], [0.4]]}
    other = {"opp": ["b"], "sigma": [1.0], "table": [[0.7], [0.4], [0.4]]}
    cut = {"opp": ["b"], "sigma": [1.0], "table": [[0.0], [None], [None]]}
    pol, c = [0.05, 0.4, 0.3, 0.05, 0.2], [1, 2, 4]
    both = looked(pol, c, [full, other], {**CFG, "rule": "best_reply"})[1]
    assert list(both) == [1, 0, 0]                                       # 0.6, 0.5, 0.4 on average
    # a world cut short does not count beside a complete one, and does not take candidates away
    assert np.array_equal(looked(pol, c, [full, cut], CFG)[1], looked(pol, c, [full], CFG)[1])
    # equilibrium and anchored: one table, the opponent's options matched by name, the mean of the worlds that have one
    rps = [{"opp": list("abc"), "sigma": [1, 0, 0], "table": [[.5, 0, 1], [1, .5, 0], [0, 1, .5]]},
           {"opp": list("abc"), "sigma": [1, 0, 0], "table": [[1, 1, 1], [0, 0, 0], [0, 0, 0]]}]
    assert looked(pol, c, rps, {**CFG, "rule": "equilibrium"})[1][0] > 0.99
    assert np.allclose(looked(pol, c, rps[:1], {**CFG, "rule": "equilibrium"})[1], 1 / 3, atol=0.02)
    named = [{**rps[0], "names": ["x", "y", "z"]}, {**rps[1], "opp": list("ab"), "names": ["z", "w"], "sigma": [.5, .5],
                                                    "table": [[1, 1], [0, 0], [0, 0]]}]
    sigma, table = pooled([w["names"] for w in named], [w["sigma"] for w in named], [np.array(w["table"], float) for w in named])
    assert np.allclose(sigma, [.5, 0, .25, .25]) and np.allclose(table, [[.5, 0, 1, 1], [1, .5, 0, 0], [0, 1, .25, 0]])


def test_cover_sends_every_choice_and_takes_the_workers_candidates():
    for replies in ("top", "cover"):
        d = Driver()
        spec = {"g": "g1", "seed": 5}
        d.open(spec, {"p1": settings.play({"play": {"depth": 1, "my_width": 2, "replies": replies}}), "p2": None})
        entry = {}
        frame = d.decide(msg(), POLICY, 0.5, "trimmed", raw=0, entry=entry)
        assert ("prior" in frame) == (replies == "cover")
    assert [i for i, _ in frame["prior"]] == np.argsort(-np.asarray(POLICY), kind="stable").tolist()
    cand = [i for i, _ in frame["prior"]][:3]
    best = cand[2]
    d.frame({"t": "la_done", "w": 0, "g": "g1", "s": "p1", "q": 1, "cand": cand, "skipped": None, "cut": None,
             "worlds": [{"opp": ["a"], "sigma": [1.0], "table": [[0.0], [0.0], [1.0]]}]}, "A", 0)
    assert entry["action"] == best and entry["look"]["cand"] == cand


def test_evaluation_rows_are_answered_with_value_and_top():
    d, _ = driver()
    d.decide(msg(), POLICY, 0.5, "trimmed", raw=0)
    d._decode = lambda m: type("P", (dict,), {"n": m["n"]})()
    rows = [{"t": "la_eval", "w": 0, "g": "g1", "s": "p1", "q": 1, "id": 10 + i, "want": w, "n": 3, "m": 2, "enc": b""}
            for i, w in enumerate(("policy", "value", "both"))]
    answers = [d.frame(m, "A", i) for i, m in enumerate(rows)]
    assert answers == [(), (), ()] and d.groups() == ["A"]
    more = d.rows("A")
    assert [e.key for e in more] == [("g1", "p1", 1, "la", 10 + i) for i in range(3)] and d.groups() == []
    logits = torch.tensor([[0.0, 0, 0, 9], [1.0, 3, 2, float("-inf")], [0, 0, 0, 0], [float("nan"), 0, 0, 0]])
    d.answer(more, logits, torch.tensor([0.1, 0.2, 0.3, float("inf")]), 1, answers)
    top = answers[0]["top"]
    assert [k for k, _ in top] == [1, 2] and top[0][1] == pytest.approx(float(torch.log_softmax(torch.tensor([1.0, 3, 2]), 0)[1]))
    assert answers[0]["t"] == "la_val" and answers[0]["id"] == 10 and answers[0]["v"] is None
    assert answers[1]["v"] == pytest.approx(0.3) and answers[1]["top"] is None
    assert answers[2]["v"] is None and answers[2]["top"] is None         # not finite: the worker refuses it


def test_a_game_that_ends_takes_its_look_aheads_with_it():
    d, _ = driver()
    got = []
    d.decide(msg(), POLICY, 0.5, "trimmed", raw=0, then=got.append)
    d._decode = lambda m: {}
    d.frame({"t": "la_eval", "w": 0, "g": "g1", "s": "p1", "q": 1, "id": 1, "want": "value", "n": 3, "m": 0, "enc": b""}, "A", 0)
    d.close("g1")
    assert not d.pending and d.groups() == [] and d.c["lost"] == 1 and got == []
    assert d.frame(done(), "A", 0) == ()                                  # a late frame is not an answer


def test_advice_mode_answers_at_once_and_hands_over_a_target():
    got, targets = [], []
    cfg = settings.train({"train": {"depth": 1, "my_width": 3}})
    d, _ = driver(cfg, mode="advice")
    d.on_target = lambda key, idx, p, info: targets.append((key, idx, p, info))
    f, a = d.decide(msg(), POLICY, 0.5, "train", raw=3, then=got.append)
    assert f["t"] == "la" and f["mode"] == "advice" and a == 3 and got == [3]
    assert d.frame(done(), "A", 0) == () and got == [3]
    (key, idx, p, _), = targets
    assert key == ("g1", "p1", 1) and idx.dtype == np.int16 and p.dtype == np.float32 and p.sum() == pytest.approx(1)
    d.decide(msg(2), POLICY, 0.5, "train", raw=1)
    assert d.frame({**done(2), "skipped": "unsupported:x"}, "A", 0) == () and len(targets) == 1
    d.picked = lambda battle, side, rnd: False
    assert d.decide(msg(3), POLICY, 0.5, "train", raw=1) == 1


def test_done_as_the_plan_names_it():
    d, _ = driver()
    f = d.start(("g1", "p1", 1), CFG, POLICY, 0.5, "play", seed="x", sampling="top", w=0)
    assert f["cand"] == [1, 2, 4]
    kind, a, info = d.done(done())
    assert (kind, a) == ("act", 2) and info["rows"] == 7
    d.start(("g1", "p1", 1), CFG, POLICY, 0.5, "play", seed="x")
    assert d.done(done(skipped="budget"))[:2] == ("fallback", "budget")
