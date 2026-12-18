"""The joins between Phase 5's three build parts (merge step): the attempt menu's width/depth reach part A's model, part
C's team stream feeds part B's team-source hook, and the replay counter (engine/tools/steps5.js) counts with the
worker's own counter (engine/src/stepcount.js).
"""
from __future__ import annotations

import random
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def test_menu_depth_is_the_models_layers():
    from vespasian.model5.net import DEFAULT_ARCH, arch_param_count
    from vespasian.selfplay.run5 import RunConfigError, arch_of, check_model_size

    assert arch_of({"width": None, "depth": None}) is None
    a = arch_of({"width": DEFAULT_ARCH["width"], "depth": DEFAULT_ARCH["layers"]})
    assert a == {"width": DEFAULT_ARCH["width"], "layers": DEFAULT_ARCH["layers"]}
    assert check_model_size(a) == arch_param_count(None)
    # one layer more or less changes the count: the menu's depth really reaches the model
    deeper = arch_of({"depth": DEFAULT_ARCH["layers"] + 1})
    assert arch_param_count(deeper) > arch_param_count(None)
    with pytest.raises(RunConfigError):
        check_model_size(arch_of({"width": 64}))      # far below 4.5M
    with pytest.raises(RunConfigError):
        check_model_size(arch_of({"width": 100}))     # not a multiple of the head size: refused, not a crash


def test_stream_teams_feed_the_actors_team_source_hook():
    from vespasian.selfplay.actor import _pair_of_teams
    from vespasian.selfplay.run5 import StreamTeams

    class FakeStream:
        def __init__(self):
            self.k = 0

        def next(self):
            self.k += 1
            return {"packed": f"team{self.k}", "species": [f"mon{self.k}"]}

    st = StreamTeams(FakeStream())
    assert callable(st)
    rng = random.Random(1)
    state = rng.getstate()
    assert _pair_of_teams(st, rng) == ("team1", "team2")
    assert _pair_of_teams(st, rng) == ("team3", "team4")
    assert rng.getstate() == state          # the stream path draws no index from the game's generator
    assert st.counts()["teams"] == 4


def test_stream_teams_assert_the_holdout_as_issued():
    from vespasian.selfplay.run5 import StreamTeams

    class Leaky:
        def next(self):
            return {"packed": "t", "species": ["Pikachu", "Garchomp"]}

    with pytest.raises(Exception):
        StreamTeams(Leaky(), held_out=["Garchomp"])(2)


def test_replay_counter_is_the_workers_counter():
    code = ("const s=require('./engine/tools/steps5');const sc=require('./engine/src/stepcount');"
            "const c=s.installCounters();const {Battle}=require('pokemon-showdown/dist/sim/battle');"
            "const {Game}=require('./engine/src/game');const {TeamSource}=require('./engine/src/teams');"
            "const src=new TeamSource({seed:5});const b0=sc.snapshot();const c0={...c};"
            "const g=new Game({gameId:'m',seed:5,teams:{p1:src.next(),p2:src.next()}});"
            "Battle.fromJSON(g.battle.toJSON());"
            "const a=sc.since(b0);const d=s.countsBetween(c0,{...c});"
            "process.stdout.write(JSON.stringify({a,d}));")
    r = subprocess.run(["node", "-e", code], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    import json
    x = json.loads(r.stdout)
    assert x["a"]["steps"] == x["d"]["steps"]
    assert x["a"]["copies"] == x["d"]["copies"] == 3
    assert x["a"]["constructed"] == x["d"]["constructed"] == 2
