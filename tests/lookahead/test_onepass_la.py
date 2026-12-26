"""LA4: check 5.12 with a look-ahead (docs/think-ahead-plan.md 4.7): 5.12d's one door, 5.12e's modules, 5.12f's rows."""
from __future__ import annotations

import subprocess
import sys

import pytest
import torch

from tests.phase5.test_onepass5 import _batch, _Toy
from vespasian.model5 import onepass
from vespasian.model5.onepass import PassCounter, one_pass_report

A, B = ("g1", "p1", 1), ("g1", "p2", 2)
LOOK = {"max_leaves": 3, "mode": "play", "cand": [0, 2], "status": "looked"}


def _counter(ids=(1, 2), parent=A):
    c = PassCounter(_Toy())
    keys = [A, B] + [(*parent, "la", i) for i in ids]
    c(_batch(keys, [4] * len(keys), 5))
    return c


def _entry(key, action, **look):
    e = {"key": key, "n": 4, "action": action, "mode": "top"}
    return {**e, "look": {**LOOK, **look}} if look else e


def test_rows_of_a_look_ahead_belong_to_the_decision_that_asked():
    c = _counter()
    best = int(c.policy_for(B).argmax())
    r = one_pass_report(c, [_entry(A, 2, status="looked"), _entry(B, best)])
    assert r["passed"] and r["multi_option"] == r["drawn_from_pass"] == 2 and r["unplayed_passes"] == 0
    assert r["look_ahead"] == {"asked": 1, "looked": 1, "raw": 0, "lost": 0, "rows": 2, "most_rows": 2}
    assert "look_ahead" not in one_pass_report(_counter(ids=()), [_entry(A, int(c.policy_for(A).argmax())), _entry(B, best)])


@pytest.mark.parametrize("ids, parent, entry, why", [
    ((1, 2), A, _entry(A, 2), "asked for none"),
    ((1, 2), ("g9", "p1", 1), _entry(A, 2, status="looked"), "asked for none"),
    ((1, 2, 3, 4), A, _entry(A, 2, status="looked"), "over 3"),
    ((1, 1), A, _entry(A, 2, status="looked"), "2 passes"),
    ((1,), A, _entry(A, 1, status="looked"), "cannot be drawn"),                # not a candidate
    ((1,), A, _entry(A, None, status="open"), "never ended"),
])
def test_what_5_12f_refuses(ids, parent, entry, why):
    c = _counter(ids, parent)
    if entry["action"] is None or (entry["action"] == 2 and "look" not in entry):
        entry = {**entry, "action": int(c.policy_for(A).argmax())}
    r = one_pass_report(c, [entry, _entry(B, int(c.policy_for(B).argmax()))])
    assert not r["passed"] and any(why in f.get("why", "") for f in r["failures"]), r["failures"]


def test_the_raw_move_after_a_failed_look_ahead_is_checked_against_its_pass():
    c = _counter()
    best, worst = int(c.policy_for(A).argmax()), int(c.policy_for(A).argmin())
    b = _entry(B, int(c.policy_for(B).argmax()))
    assert one_pass_report(c, [_entry(A, best, status="raw"), b])["passed"]
    assert not one_pass_report(c, [_entry(A, worst, status="raw"), b])["passed"]
    assert one_pass_report(c, [_entry(A, worst, status="lost"), b])["passed"]   # its game ended: nothing was played


def test_the_scan_names_the_look_ahead_and_its_one_door():
    r = onepass.scan_report()
    assert r["hits"] == []
    assert r["lookahead"]["door"] == ["engine/src/lookahead_seam.js"]
    assert {"engine/src/lookahead/index.js", "vespasian/lookahead/driver.py"} <= set(r["lookahead"]["files"])
    assert "engine/src/lookahead_seam.js" in r["decision_path"]
    assert not any(p.startswith("engine/src/lookahead/") for p in r["decision_path"])


def test_the_scan_finds_a_second_door(tmp_path, monkeypatch):
    src = tmp_path / "engine/src"
    (src / "lookahead").mkdir(parents=True)
    (src / "lookahead/index.js").write_text("exports.x = 1;\n")
    (src / "lookahead_seam.js").write_text("const la = () => require('./lookahead');\n")
    good = "function f(m) {\n\tif (m.la) { // x\n\t\tif (!LA) LA = require('./lookahead_seam').forWorker();\n\t}\n}\n"
    worker = src / "worker.js"
    monkeypatch.setattr(onepass, "ROOT", tmp_path)

    def hits(text, other=""):
        worker.write_text(text)
        (src / "game.js").write_text(other)
        return [(h["path"], h["pattern"]) for h in onepass.scan_report()["hits"]]
    assert hits(good) == []
    assert hits(good + "require('./game');\n", "require('./lookahead/index');\n") == [("engine/src/game.js", "lookahead_door")]
    assert hits(good + "require('./lookahead_seam');\n") == [("engine/src/worker.js", "lookahead_door")]
    assert hits("const LA = require('./lookahead_seam');\n") == [("engine/src/worker.js", "lookahead_door")]


def test_depth_0_loads_no_look_ahead_module():
    code = ("from vespasian.league import play, model_api\n"
            "from vespasian.selfplay import actor\n"
            "from vespasian.bridge import server\n"
            "from vespasian.model5.onepass import lookahead_loaded\n"
            "m = model_api.build(model_api.tiny_config(), 1)\n"
            "g = [{'team_seed': {'A': 2**31+1, 'B': 2**31+2}, 'seat_of': {'A': 'p1', 'B': 'p2'}, 'battle_seed': 2**31+3}]\n"
            "r = play.play_games(m, m, g, look_ahead={'A': {'depth': 0}, 'B': None})\n"
            "assert r['decisions'] > 0 and 'look_ahead' not in r and lookahead_loaded() == [], lookahead_loaded()\n"
            "import vespasian.lookahead.select\n"
            "assert lookahead_loaded()\n")
    subprocess.run([sys.executable, "-c", code], check=True, cwd=onepass.ROOT, timeout=300)
