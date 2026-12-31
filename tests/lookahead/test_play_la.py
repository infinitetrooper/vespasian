"""LA4: look-ahead in real games through the bridge, played by the league's player."""
from __future__ import annotations

import numpy as np
import pytest

from vespasian.league import model_api, play, schedule
from vespasian.lookahead import settings
from vespasian.lookahead.driver import looked

SEED = 70401


@pytest.fixture(scope="module")
def model():
    return model_api.build(model_api.tiny_config(), seed=9)


def games_of(r):
    """What was played. Each side's choices in order: which of two look-aheads of one turn reports first is a matter of
    timing, so the record may list a turn's two choices the other way round; the battle takes them together."""
    return [(g["battle_seed"], g["result"], g["turns"], g["replay"]["teams"],
             [[c for c in g["replay"]["choices"] if c["side"] == s] for s in ("p1", "p2")]) for g in r["games"]]


def check_records(keep, block):
    """The played option is a candidate, and the record gives the same looked-ahead policy again."""
    cfg = settings.play({"play": block})
    for r in keep:
        if r["reason"]:
            assert r["action"] == r["raw"]
            continue
        assert r["action"] in r["kept"] and set(r["kept"]) <= set(r["cand"]) and len(r["cand"]) <= cfg["my_width"]
        at, p = looked(r["prior"], range(len(r["cand"])), r["worlds"], cfg)
        assert [r["cand"][a] for a in at] == r["kept"] and np.array_equal(p, r["probs"])


@pytest.mark.all_workers
def test_20_pairs_at_depth_1_against_depth_0(model):
    keep, block = [], {"depth": 1}
    r = play.play_games(model, model, schedule.schedule(SEED, "final", 0, 20), max_in_flight=24, pool="top25", record=True,
                        look_ahead={"A": block, "B": None}, keep=keep)
    look = r["look_ahead"]
    assert len(r["scores"]) == 40 and r["replays"] == 0 and r["bridge"]["deaths"] == 0 and r["tainted"] == 0
    assert all(g["reason"] in ("win", "tie", "turncap") and g["teams_ok"] for g in r["games"])
    assert look["looked"] > 150 and look["looked"] + look["raw"] == look["decisions"] == len(keep) and look["lost"] == 0
    assert set(look["skipped"]) <= {"unsupported:illusion"} and not look["errors"], look
    check_records(keep, block)
    rep = r["onepass"]                                                    # 5.12f
    assert rep["passed"] and r["one_pass_share"] == 1.0
    assert r["depth"] == {"A": 1, "B": 0} and look["by_sheets"] == {"open": {"decisions": len(keep), "looked": look["looked"]}}
    assert rep["look_ahead"] == {"asked": len(keep), "looked": look["looked"], "raw": look["raw"], "lost": 0, "rows": look["rows"],
                                 "most_rows": rep["look_ahead"]["most_rows"]}
    assert rep["look_ahead"]["most_rows"] <= 6 * 3 + 1


def test_the_same_schedule_gives_the_same_games(model):
    sched = schedule.schedule(SEED + 1, "final", 0, 2)
    a, b = ([], [])
    kw = {"pool": "top25", "record": True, "look_ahead": {"A": {"depth": 1, "my_width": 4}, "B": {"depth": 2, "my_width": 2}}}
    ra = play.play_games(model, model, sched, max_in_flight=1, keep=a, **kw)
    rb = play.play_games(model, model, sched, max_in_flight=6, keep=b, **kw)
    assert games_of(ra) == games_of(rb) and ra["scores"] == rb["scores"]
    moves = lambda keep: sorted((r["seed"], r["cand"], r["action"]) for r in keep)  # noqa: E731
    assert moves(a) == moves(b) and len(a) > 20


@pytest.mark.parametrize("block", [
    {"depth": 1, "worlds": 2, "rule": "equilibrium", "opp_model": "predict"},
    {"depth": 3, "my_width": 2, "opp_width": 2, "rule": "best_reply", "max_leaves": 21},
])
def test_the_other_settings(model, block):
    keep = []
    r = play.play_games(model, "random", schedule.schedule(SEED + 2, "final", 0, 1), max_in_flight=2, pool="top25",
                        look_ahead={"A": block, "B": None}, keep=keep)
    assert r["onepass"]["passed"] and r["look_ahead"]["looked"] > 5 and not r["look_ahead"]["errors"]
    assert r["onepass"]["look_ahead"]["most_rows"] <= block.get("max_leaves", 150)
    check_records(keep, block)


def test_team_preview_is_looked_ahead_too(model):
    keep, block = [], {"depth": 1, "preview": 3, "preview_worlds": 2, "max_leaves": 400}
    sched = schedule.schedule(SEED + 5, "final", 0, 2)
    kw = {"pool": "top25", "record": True, "look_ahead": {"A": block, "B": None}}
    r = play.play_games(model, model, sched, max_in_flight=4, keep=keep, **kw)
    previews = [x for x in keep if x["worlds"] and x["worlds"][0]["opp"][0].startswith("team ")]
    assert len(previews) == 4 and all(x["reason"] is None and len(x["worlds"]) == 2 for x in previews)       # one a game of side A
    assert all(len(x["cand"]) == 6 and x["rows"] <= 2 * (1 + 6 * 3 * 5) for x in previews)
    assert r["onepass"]["passed"] and not r["look_ahead"]["errors"] and r["look_ahead"]["lost"] == 0
    check_records(keep, block)
    again = []
    rb = play.play_games(model, model, sched, max_in_flight=1, keep=again, **kw)
    assert games_of(rb) == games_of(r) and rb["scores"] == r["scores"]
    off = []
    play.play_games(model, model, sched, max_in_flight=4, keep=off, pool="top25", look_ahead={"A": {"depth": 1}, "B": None})
    assert not [x for x in off if x["worlds"] and x["worlds"][0]["opp"][0].startswith("team ")]


def test_too_small_a_max_leaves_leaves_the_raw_policy(model):
    r = play.play_games(model, "random", schedule.schedule(SEED + 2, "final", 0, 1), max_in_flight=2, pool="top25",
                        look_ahead={"A": {"depth": 3, "max_leaves": 12}, "B": None})     # 5 rows a cell: one candidate at most
    look = r["look_ahead"]
    assert look["looked"] == 0 and look["skipped"].get("incomplete:max_leaves", 0) + look["skipped"].get("budget", 0) == look["raw"] > 5
    assert r["onepass"]["passed"]


def test_a_look_ahead_out_of_time_plays_the_very_game_of_depth_0(model):
    sched = schedule.schedule(SEED + 3, "final", 0, 2)
    plain = play.play_games(model, model, sched, max_in_flight=4, pool="top25", record=True)
    r = play.play_games(model, model, sched, max_in_flight=4, pool="top25", record=True,
                        look_ahead={"A": {"depth": 1, "budget_ms": 1}, "B": None})
    assert r["look_ahead"]["looked"] == 0 and r["look_ahead"]["skipped"] == {"budget": r["look_ahead"]["decisions"]}
    assert games_of(r) == games_of(plain) and r["scores"] == plain["scores"] and r["onepass"]["passed"]


@pytest.mark.all_workers                                                 # one game a worker: one worker killed, one game replayed
def test_a_worker_killed_in_the_middle_of_a_look_ahead(model, monkeypatch):
    from vespasian.lookahead.driver import Driver

    sched = schedule.schedule(SEED + 4, "final", 0, 2)
    kw = {"max_in_flight": 4, "pool": "top25", "record": True, "look_ahead": {"A": {"depth": 1}, "B": None}}
    want = play.play_games(model, model, sched, **kw)
    from vespasian.bridge import server

    servers, killed = [], []
    start, frame = server.BridgeServer.start, Driver.frame
    monkeypatch.setattr(server.BridgeServer, "start", lambda self: (servers.append(self), start(self))[1])

    def kill(self, m, group, at):
        if m["t"] == "la_eval" and self.c["looked"] >= 5 and not killed:
            killed.append((m["g"], servers[0].kill_worker(m["w"])))
        return frame(self, m, group, at)
    monkeypatch.setattr(Driver, "frame", kill)
    r = play.play_games(model, model, sched, **kw)
    assert killed and r["bridge"]["deaths"] == 1 and r["replays"] == 1 and r["look_ahead"]["lost"] >= 1
    assert games_of(r) == games_of(want) and r["scores"] == want["scores"]
    assert r["onepass"]["passed"] and r["onepass"]["look_ahead"]["lost"] == r["look_ahead"]["lost"]


def test_what_cannot_look_ahead_is_refused(model):
    sched = schedule.schedule(SEED, "final", 0, 1)
    golden = model_api.build(model_api.golden_config(), seed=1)
    with pytest.raises(ValueError, match="only a model"):
        play.play_games(model, "random", sched, look_ahead={"B": {"depth": 1}})
    with pytest.raises(ValueError, match="prediction head"):
        play.play_games(golden, model, sched, look_ahead={"A": {"depth": 1, "opp_model": "predict"}})
    with pytest.raises(ValueError, match="depth"):
        play.play_games(model, model, sched, look_ahead={"A": {"depth": 4}})
