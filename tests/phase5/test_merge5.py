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


def test_verify_legal_index_check_passes_real_frames_and_catches_planted_errors(real_rows, tmp_path):
    """verify's 5.1i counts the used option rows (not the names of the option table) and compares the rows with the
    answer key, so a wrong legal count or two swapped option rows fail it."""
    import copy

    from vespasian.verify.phase5 import Phase5

    def run(rows):
        p = Phase5(tmp_path, 1, formal=False)
        p.n["legal_decisions"] = len(rows)
        p._cache["legal_rows"] = rows
        return p.c_5_1i()

    r = run(real_rows)
    assert r["ok"] and r["measured"]["mismatches"] == 0, r["measured"]["first"]
    assert set(r["measured"]["kinds"]) == {"turn", "preview"}
    # a legal count one too many
    wrong_n = copy.deepcopy(real_rows)
    k = next(i for i, x in enumerate(wrong_n) if x["n"] > 1)
    wrong_n[k]["n"] += 1
    assert not run(wrong_n)["ok"]
    # two legal choices swapped in the answer key's input: row i no longer names choice i
    swapped = copy.deepcopy(real_rows)
    k = next(i for i, x in enumerate(swapped) if x["n"] > 2 and not x["obs4"].get("preview"))
    o = swapped[k]["opts"]
    o[0], o[1] = o[1], o[0]
    assert not run(swapped)["ok"]


def test_development_k_window_exercises_the_arithmetic_but_is_never_recorded(tmp_path):
    """A development full-pool run (minutes long) computes K's arithmetic over its last minute; the result says its
    window, and record_k refuses it (only the final hour of a formal 5.10 run gives K)."""
    import json

    from vespasian.selfplay.kfix import KError, k_from_log, record_k
    from vespasian.selfplay.run5 import PROFILES5

    assert PROFILES5["formal"]["k_window_s"] == 3600
    p = tmp_path / "metrics.jsonl"
    p.write_text("".join(json.dumps({"update": i + 1, "training_s": 5.0 * i}) + "\n" for i in range(31)))  # 150 s
    with pytest.raises(KError):
        k_from_log(p, time_key="training_s")                     # the formal window needs an hour of log
    r = k_from_log(p, time_key="training_s", window_s=PROFILES5["dev"]["k_window_s"])
    assert r["window_s"] == 60.0 and r["updates_last_hour"] == 12 and r["k"] == 24   # (90, 150]: 12 updates
    with pytest.raises(KError):
        record_k(r, tmp_path / "k.json")
    assert not (tmp_path / "k.json").exists()
