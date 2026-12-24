"""MD V2 package W12b: an evaluation game that fails the same way on every try ends the run in a clear stop, with the game's
record and an alert, and is never skipped (vespasian/league/play.py, loop.py, vespasian/ops/run.py)."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import types
from pathlib import Path

import pytest

from vespasian.bridge import server
from vespasian.league import loop, model_api, play, schedule
from vespasian.league.scripted import ScriptedPlayer, ScriptedTrainer
from vespasian.ops import alerts, run, runcfg, status

ROOT = Path(__file__).resolve().parents[2]
SEED = 5150
GAMES = schedule.schedule(SEED, "gate", 1, 3)


def player(n=6, at_once=6):
    teams = {s: f"t{s}" for g in GAMES for s in g["team_seed"].values()}
    return play.LeaguePlayer({}, {"A": "trimmed", "B": "trimmed"}, None, GAMES[:n], teams, at_once,
                             types.SimpleNamespace(arrays=True), play.ForwardCounter(), record=True)


def test_the_fourth_discard_ends_the_match_with_what_is_known():
    p = player(1)
    for k in range(4):
        spec = p.next_game(2)
        end = {"g": spec["g"], "reason": "crash", "result": None, "record": {"gameId": spec["g"], "seed": "s", "choices": [k]}}
        if k < 3:
            p.on_end(end)
    with pytest.raises(play.UnplayableGame, match="4 times .crash.") as e:
        p.on_end(end)
    g = e.value.game
    assert g["battle_seed"] == GAMES[0]["battle_seed"] and g["schedule"] == GAMES[0] and g["record"]["choices"] == [3]
    assert g["spec"]["teams"] and g["discards"] == ["crash"] * 4 and g["in_the_same_process"] == []
    assert not p.done()


def test_games_lost_with_the_same_process_are_named():
    """The bridge reports every game of a dead process, one after the other."""
    p = player(4)
    for k in range(4):
        specs = [p.next_game(w) for w in (0, 0, 0, 1)[:4 if k == 0 else 3]]
        lost = sorted(g for g, G in p.games.items() if G.worker == 0)
        assert len(lost) == 3
        ends = [{"g": g, "reason": "crash", "result": None, "worker_died": True} for g in lost]
        if k < 3:
            for m in ends:
                p.on_end(m)
    with pytest.raises(play.UnplayableGame, match="2 other games were in the same process") as e:
        for m in ends:
            p.on_end(m)
    assert e.value.game["discards"] == ["its worker process died"] * 4 and e.value.game["record"] is None
    assert {s["g"] for s in e.value.game["in_the_same_process"]} == set(lost[1:]) and specs


# ------------------------------------------------------------------------------------------------- the real engine
@pytest.fixture
def verify_mode(monkeypatch):
    monkeypatch.setenv("VESPASIAN_CALC_VERIFY", "1")


@pytest.fixture(scope="module")
def model():
    return model_api.build(model_api.tiny_config(), 1)


class Bridge(server.BridgeServer):
    made: list = []

    def __init__(self, *a, **kw):
        super().__init__(*a, lost_ms=2500, **kw)                 # a decision without an answer is given up after 2.5 s
        self.made[:] = [self]


def test_a_real_game_that_breaks_every_time_is_saved_with_its_record(verify_mode, monkeypatch, model, tmp_path):
    """One game gets no answer after team preview, on every try, so the worker discards it each time."""
    real, bad = play.LeaguePlayer.__call__, GAMES[1]["battle_seed"]

    def no_answer(self, msgs):
        silent = [self.games[str(m["g"])].spec["seed"] == bad and m["kind"] != "preview" for m in msgs]
        out = iter(real(self, [m for m, s in zip(msgs, silent) if not s]))
        return [None if s else next(out) for s in silent]
    monkeypatch.setattr(play.LeaguePlayer, "__call__", no_answer)
    monkeypatch.setattr(server, "BridgeServer", Bridge)
    with pytest.raises(play.UnplayableGame, match=f"battle seed {bad}") as e:
        play.play_games(model, "random", GAMES[:2], record=True, log_dir=tmp_path, max_in_flight=2)
    assert e.value.path == tmp_path / "unplayable" / f"{bad}.json"
    doc = json.loads(e.value.path.read_text())
    assert len(doc["discards"]) == 4 and doc["record"]["choices"]
    p = subprocess.run(["node", "engine/src/replay.js", str(e.value.path.with_suffix(".jsonl")), doc["record"]["gameId"]],
                       cwd=ROOT, capture_output=True, text=True)
    assert p.returncode == 0 and "|start" in p.stdout, p.stderr


def test_a_worker_that_hangs_is_replaced_and_its_games_are_played_again(verify_mode, monkeypatch, model, tmp_path):
    frozen = []
    monkeypatch.setattr(server, "BridgeServer", Bridge)

    def freeze(done, total):
        for s in Bridge.made[0].slots:
            if s.issued and not frozen:
                os.kill(s.pid, signal.SIGSTOP)
                frozen.append(s.pid)
    r = play.play_games(model, "random", GAMES, record=True, log_dir=tmp_path, max_in_flight=2, progress=freeze,
                        progress_every_s=0.05, stall_s=6)
    assert frozen and r["replays"] >= 1 and len(r["scores"]) == 6 and all(g["teams_ok"] for g in r["games"])
    assert not (tmp_path / "unplayable").exists()


# ---------------------------------------------------------------------------------------------------------- the loop
class Broken(ScriptedPlayer):
    """Gate games against the best can't be played while `broken`."""
    broken = True

    def __call__(self, a, b, sched, **kw):
        if self.broken and sched[0]["kind"] == "gate":
            e = play.UnplayableGame("game 3 (battle seed 9) was discarded 4 times (crash)", {"battle_seed": 9, "record": None})
            e.path = play.save_unplayable(kw["log_dir"], e.game)
            raise e
        return super().__call__(a, b, sched, **kw)


def test_the_loop_stops_and_keeps_the_check_open(tmp_path):
    cfg = loop.LoopConfig(run_seed=SEED, k_updates=1, pairs=4, eval_pairs=1, rating_pairs=1, round_robin_pairs=0,
                          top_choice=False, model_config=model_api.tiny_config())
    tr = ScriptedTrainer(seed=1)
    lg = loop.League(tmp_path / "run", cfg, tr, player=Broken(tr))
    with pytest.raises(loop.UnplayableGame, match="could not be played: check 1, gate, C1 against V0, game 3") as e:
        lg.run(checks=1)
    assert Path(e.value.data["record"]).is_file() and isinstance(e.value, loop.PauseRun)
    tr2 = ScriptedTrainer(seed=1)
    p = Broken(tr2)
    p.broken = False                                                                # the cause was fixed
    lg = loop.League(tmp_path / "run", cfg, tr2, player=p)
    assert lg.in_progress["check"] == 1 and lg.checks == []
    lg.run(checks=1)
    assert lg.checks[0]["attempt"] == 2 and lg.checks[0]["vs_best"]["games"] == 8    # every game, from the first


@pytest.mark.parametrize("fails_in", ["gate", "yardstick"])
def test_the_run_command_stops_for_good_with_an_alert(tmp_path, monkeypatch, capsys, fails_in):
    """Exit code 3 is the one the supervisor never restarts. "yardstick": V0's own games, before anything is saved."""
    rd = tmp_path / "run"
    rd.mkdir()
    runcfg.write(rd / "run-config.json", run.dev_config(SEED, k_updates=2, trainer="scripted", player="scripted", max_checks=1))

    class Player(Broken):
        def __call__(self, a, b, sched, **kw):
            sched = [dict(g, kind="gate" if g["kind"] == fails_in else g["kind"]) for g in sched]
            return super().__call__(a, b, sched, **kw)
    monkeypatch.setattr(run.Run, "_build_player", lambda self: Player(self.trainer))
    for n in (1, 2):                                                               # started again: the same clear stop
        assert run.main([str(rd)]) == 3
        rows = alerts.read_alerts(rd / "alerts")
        assert len(rows) == n and all(r["stop"] and "game 3 (battle seed 9)" in r["message"] for r in rows)
        assert {r["kind"] for r in rows} == {"crash_loop" if fails_in == "gate" else "resume_refused"}
    assert (rd / "workers" / "unplayable" / "9.json").is_file()
    text = status.render(status.status(rd))
    assert "(STOP)" in text and ("could not be played" in text or fails_in != "gate")
