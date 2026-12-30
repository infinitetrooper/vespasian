"""The bot's look-ahead (docs/think-ahead-plan.md, LA5): the setting, the brain's side and whole games on the local server.
The client's side is look_ahead.test.js; the 20 games are livetest/look_ahead_check.py (docs/verification/look-ahead/LA5.md)."""
from __future__ import annotations

import json
import socket
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SEED_GAMES = 51001


def _settings(text, block=None):
    from showdown_live import look_ahead

    return look_ahead.settings(text, block)


# ------------------------------------------------------------------------------------------------- the setting
def test_the_default_is_the_models_own_block_and_the_flag_changes_it():
    block = {"play": {"depth": 2, "worlds": 2}, "train": {"depth": 1}}
    assert _settings(None) is None and _settings(None, {"play": {"depth": 0}}) is None
    own = _settings(None, block)
    assert (own["depth"], own["worlds"], own["my_width"], own["budget_ms"]) == (2, 2, 6, 5000)
    assert _settings("off", block) is None and _settings("0", block) is None and _settings("depth=0", block) is None
    assert _settings("3", block)["depth"] == 3 and _settings("3", block)["worlds"] == 2
    mine = _settings("depth=1, temperature=0.05,rule=best_reply,budget_ms=800")
    assert (mine["depth"], mine["temperature"], mine["rule"], mine["budget_ms"]) == (1, 0.05, "best_reply", 800)
    assert _settings("worlds=1", block)["depth"] == 2


@pytest.mark.parametrize("text,says", [("4", "depth"), ("worlds=2", "depth"), ("depth=1,depth=2", "once"), ("fast", "depth"), ("", "depth"),
                                       ("depth=1,speed=3", "speed"), ("depth=1,budget_ms=40000", "budget_ms"), ("depth=1,rule=x", "rule")])
def test_a_wrong_setting_is_refused_by_name(text, says):
    from showdown_live import Refused

    with pytest.raises(Refused, match=says):
        _settings(text)


def test_start_takes_the_flag_and_the_models_block(golden_file, tmp_path, monkeypatch):
    from showdown_live import cli, run
    from vespasian.league import golden

    assert cli.parser().parse_args(["start"]).look_ahead is None
    for argv, which, look in ((["MD-V1", "I8", "--look-ahead"], ["MD-V1", "I8"], "1"), (["--look-ahead", "MD-V1", "V8"], ["MD-V1", "V8"], "1"),
                              (["MD-V1", "--look-ahead", "--i8"], ["MD-V1", "i8"], "1"), (["--look-ahead", "--top"], [], "1"),
                              (["MD-V1", "--look-ahead", "2", "I8"], ["MD-V1", "I8"], "2"), (["--look-ahead=2"], [], "2"), (["MD-V1", "--look-ahead"], ["MD-V1"], "1"),
                              (["MD-V1", "--latest", "--look-ahead"], ["MD-V1", "latest"], "1"),
                              (["--look-ahead", "off"], [], "off"), (["--look-ahead", "depth=1,worlds=2"], [], "depth=1,worlds=2")):
        a = cli.parse(["start", *argv])
        assert (a.which, a.look_ahead) == (which, look), argv
    model, *_ = run.load_model("latest", golden_file, tmp_path, 0)
    assert model.look_ahead is None
    assert run._model_block({"source": "file", "file": "x", "look_ahead": {"play": {"depth": 1}}}) == {"play": {"depth": 1}}
    folder = tmp_path / "run"                                   # a run folder: settings.json beside versions/
    (folder / "versions").mkdir(parents=True)
    from vespasian import models

    settings = models.load(ROOT / "models" / "md-v2.json")     # (V1's settings have no place for the block)
    v1 = models.load(ROOT / "models" / "md-v1.json")
    settings.update(inputs={**settings["inputs"], "schema_version": 1}, odds=v1["odds"], look_ahead={"play": {"depth": 2}},
                    sheets={**settings["sheets"], "closed_facts": "neutral"})
    (folder / "settings.json").write_text(json.dumps(settings))
    stored = folder / "versions" / "V1.pt"
    stored.write_bytes(Path(golden.GOLDEN).read_bytes())
    assert run._model_block({"source": "league", "file": str(stored)}) == {"play": {"depth": 2}}
    # and it goes with the model into an exported file
    from vespasian.league import export, sources

    export.export_version(stored, tmp_path / "m.safetensors")
    assert run._model_block(sources.from_file(tmp_path / "m.safetensors")[1]) == {"play": {"depth": 2}}


def test_depth_0_loads_no_look_ahead(tmp_path):
    code = (f"import sys; sys.path[:0] = [{str(ROOT)!r}, {str(ROOT / 'showdown-live')!r}]\n"
            "import showdown_live.cli, showdown_live.run, livetest.session, showdown_live.brain as b, vespasian.league.sources as s\n"
            f"b.serve(b.Brain(s.v0(1)[0], games_dir={str(tmp_path)!r})).close()\n"
            "print([m for m in sys.modules if 'look_ahead' in m or 'lookahead' in m])")
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True)
    assert r.stdout.strip() == "[]", r.stderr


# ---------------------------------------------------------------------------------------------------- the brain
class Link:
    def __init__(self, server):
        from vespasian.bridge import protocol

        self.p, self.dec, self.got = protocol, protocol.FrameDecoder(), []
        self.s = socket.create_connection((server.host, server.port), timeout=20)

    def send(self, *frames):
        self.s.sendall(b"".join(self.p.encode_with_block(*f) if isinstance(f, tuple) else self.p.encode(f) for f in frames))

    def read(self, n=1):
        while len(self.got) < n:
            self.got += self.dec.feed(self.s.recv(1 << 16))
        out, self.got = self.got[:n], self.got[n:]
        return out


def _turns(rows):
    return [r for r in rows if r["n"] > 6 and not r["obs4"].get("preview")]


def _decide(g, q, r, **more):
    return {"t": "decide", "g": g, "q": q, "n": r["n"], "kind": "turn", "turn": q, **more}, r["block"]


@pytest.fixture()
def brains(tiny_model, tmp_path):
    from showdown_live.brain import Brain, serve

    made = []

    def make(name, look="depth=1"):
        b = Brain(tiny_model, games_dir=tmp_path / name, seed=7, look_ahead=_settings(look) if look else None)
        srv = serve(b)
        made.append(srv)
        return b, Link(srv)
    yield make
    for s in made:
        s.close()


def _odds(b, g):
    return [json.loads(x) for x in (b.games_dir / g / "odds.jsonl").read_text().splitlines()]


def _table(cand, best):
    return {"opp": ["move 1"], "sigma": [1.0], "table": [[0.99 if c == best else 0.01] for c in cand]}


def test_a_look_ahead_over_the_link(brains, bot_rows):
    from vespasian.model5.onepass import one_pass_report

    r = _turns(bot_rows)[0]
    plain, off = brains("off", None)
    b, link = brains("on")
    off.send({"t": "profile"}), link.send({"t": "profile"})
    assert "look_ahead" not in off.read()[0]
    assert link.read()[0]["look_ahead"] == {"depth": 1, "opp_width": 3, "worlds": 1, "opp_model": "seat", "max_leaves": 150, "budget_ms": 5000,
                                           "preview": 0, "preview_worlds": 0, "replies": "top", "switches": "random"}
    off.send(_decide("g1", 1, r)), link.send(_decide("g1", 1, r, look=True))
    raw, la = off.read()[0], link.read()[0]
    assert la["t"] == "la" and len(la["cand"]) == 6
    assert (la["i"], la["value"], la["chat"]) == (raw["i"], raw["value"], raw["chat"]), "the raw answer is that of depth 0"
    before = b.counter.calls
    ev = {"t": "la_eval", "g": "g1", "q": 1, "n": r["n"], "m": 3}
    link.send(({**ev, "id": 1, "want": "policy"}, r["block"]), ({**ev, "id": 2, "want": "value", "m": 0}, r["block"]))
    a = {x["id"]: x for x in link.read(2)}
    assert abs(a[2]["v"] - raw["value"]) < 1e-6 and a[2]["top"] is None and len(a[1]["top"]) == 3 and a[1]["v"] is None
    assert b.counter.calls - before <= 2
    best = la["cand"][3]
    link.send({"t": "la_done", "g": "g1", "q": 1, "worlds": [_table(la["cand"], best)], "rows": 2, "steps": 6, "cut": None, "ms": 3, "skipped": None})
    act = link.read()[0]
    assert act["t"] == "act" and act["value"] == raw["value"]
    link.send({"t": "la_played", "g": "g1", "q": 1, "i": act["i"]}, {"t": "la_end", "g": "g1"}, {"t": "ping"})
    assert link.read()[0]["t"] == "pong"
    line, = _odds(b, "g1")
    mine, = _odds(plain, "g1")
    assert line["i"] == act["i"] and line["look_ahead"]["raw"] == raw["i"] and line["look_ahead"]["reason"] is None
    assert line["look_ahead"]["worlds"][0]["table"][3] == [0.99] and max(zip(line["look_ahead"]["probs"], line["look_ahead"]["kept"]))[1] == best
    assert {k: v for k, v in line.items() if k not in ("i", "look_ahead")} == {k: v for k, v in mine.items() if k != "i"}
    assert one_pass_report(b.counter, b.played)["passed"]


def test_every_way_out_plays_and_writes_the_raw_move(brains, bot_rows):
    from vespasian.model5.onepass import one_pass_report

    r = _turns(bot_rows)[0]
    b, link = brains("on")
    done = {"t": "la_done", "g": "g", "worlds": [], "cut": None}
    raws = []
    for q, frame in [(1, {"skipped": "unsupported:slot:wish"}), (2, {"skipped": None, "cut": "budget"}), (3, None), (4, {"skipped": "error:x"})]:
        link.send(_decide("g", q, r, look=True))
        la = link.read()[0]
        raws.append(la["i"])
        if frame is not None:
            link.send({**done, "q": q, **frame})
            assert link.read()[0]["i"] == la["i"]
        link.send({"t": "la_played", "g": "g", "q": q, "i": la["i"]})
    link.send(_decide("g", 5, r, look="budget"))                # no time was left for one
    raws.append(link.read()[0]["i"])
    # the table's move came too late: the client played the raw one and says so
    q = 6
    while True:
        link.send(_decide("g", q, r, look=True))
        la = link.read()[0]
        other = next(c for c in la["cand"] if c != la["i"])
        link.send({**done, "q": q, "skipped": None, "worlds": [_table(la["cand"], other)]})
        act = link.read()[0]
        link.send({"t": "la_played", "g": "g", "q": q, "i": la["i"]})
        if act["i"] != la["i"]:
            break
        q += 1
    link.send(_decide("g", q + 1, r, look=True))                # the game ends in the middle of one
    last = link.read()[0]
    link.send({"t": "la_end", "g": "g"}, {"t": "ping"})
    link.read()
    lines = {x["q"]: x for x in _odds(b, "g")}
    assert [lines[k]["i"] for k in range(1, 6)] == raws
    assert [lines[k]["look_ahead"]["reason"] for k in range(1, 6)] == ["unsupported:slot:wish", "incomplete:budget", "lost", "error", "budget"]
    assert (lines[q]["i"], lines[q]["look_ahead"]["reason"]) == (la["i"], "late")
    assert (lines[q + 1]["i"], lines[q + 1]["look_ahead"]["reason"]) == (last["i"], "lost")
    assert not b.looks.open and not b.looks.driver.pending and not b.looks.driver.games
    assert one_pass_report(b.counter, b.played)["passed"]


def test_rows_of_many_cells_share_passes_and_a_decision_goes_first(brains, bot_rows):
    r = _turns(bot_rows)[0]
    b, link = brains("on")
    link.send(_decide("g", 1, r, look=True))
    link.read()
    calls = b.counter.calls
    rows = [({"t": "la_eval", "g": "g", "q": 1, "id": k, "want": "value", "n": r["n"], "m": 0}, r["block"]) for k in range(100)]
    link.send(*rows, _decide("h", 1, r))
    got = link.read(101)
    assert [x["t"] for x in got].index("act") <= 64, "one or two passes at most before the other game's decision"
    assert sorted(x["id"] for x in got if x["t"] == "la_val") == list(range(100))
    assert b.counter.calls - calls <= 12
    link.send({"t": "la_eval", "g": "gone", "q": 1, "id": 1, "want": "value", "n": 1, "m": 0}, {"t": "ping"})
    assert link.read()[0]["t"] == "pong", "a row of a decision that is over is not answered"


# ------------------------------------------------------------------------------------------ games on the local server
@pytest.mark.parametrize("look,games,closed,looked", [("depth=1,my_width=3,opp_width=2", 2, False, True), ("depth=1,budget_ms=1", 1, False, False),
                                                     ("depth=1", 1, True, False),
                                                     ("depth=1,my_width=3,opp_width=2,preview=2,preview_worlds=2", 1, False, True)])
def test_games(golden_file, tmp_path, look, games, closed, looked):
    from livetest import look_ahead_check
    from livetest.session import LocalSession, TEAMS

    s = LocalSession(tmp_path, model_file=golden_file, seed=SEED_GAMES, look_ahead=look, calc_mode="verify")
    s.start(timeout=120)
    try:
        p = subprocess.run(["node", "showdown-live/livetest/bot_standin.js", "--port", str(s.info["server_port"]), "--bot", "Vespasian", "--games",
                            str(games), "--seed", str(SEED_GAMES), "--teams", str(TEAMS / "legal.json"), *(["--deny-sheets"] if closed else [])],
                           cwd=ROOT, capture_output=True, text=True, timeout=600)
    finally:
        assert s.stop()["left"] == []
    assert p.returncode == 0, p.stderr[-2000:]
    done = json.loads(p.stdout.splitlines()[-1])
    r = look_ahead_check.report(tmp_path, s.brain, 5000)
    assert (done["errors"], done["invalid"], done["timeouts"], r["late"], r["records_differ"], r["one_pass"]) == (0, 0, 0, 0, [], True)
    assert r["games"] == games and r["turns"] > 0
    if looked:
        assert r["looked_ahead"] > 0 and all(x.startswith("unsupported:") for x in r["reasons"]), r["reasons"]
    else:
        assert r["looked_ahead"] == 0 and set(r["reasons"]) == {"unsupported:closed-sheets:no-beliefs" if closed else "budget"}
