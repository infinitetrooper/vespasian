"""LA4: look-ahead in the actor's games (play and advice mode) and the comparison command."""
from __future__ import annotations

import json
import subprocess
import sys

import numpy as np
import pytest

from vespasian.league import model_api, play
from vespasian.lookahead import settings
from vespasian.selfplay import gpufault

SEED = 70501


@pytest.fixture(scope="module")
def model():
    return model_api.build(model_api.tiny_config(), seed=9)


# ------------------------------------------------------------------------------------------------ the actor
def _actor_games(model, seed, look, train, games=2):
    """Games of the actor, one at a time: (the driver, the ends, the ring's records, targets)."""
    from vespasian.bridge.server import BridgeServer
    from vespasian.config import run_config
    from vespasian.eval.schedule import pair_schedule
    from vespasian.model5.frames import Frames5
    from vespasian.rsenc import match_identity
    from vespasian.selfplay import actor as A

    class Ring(list):
        def put(self, payload, n, wait=None):
            self.append(bytes(payload))
    ring, ends, targets = Ring(), [], []
    act = A.Actor(Frames5(), "cpu", seed)
    act.set_model("learner", model)
    teams = match_identity.gen_teams(6, seed)
    if train:
        prog = A.TrainProgram("selfplay", teams, seed, 0.95, ring=ring)
    else:
        prog = A.MatchProgram([("x", pair_schedule(games, seed, n_teams=6), A.SideRole("learner", "trimmed", "eval", look=look),
                                A.SideRole("learner", "trimmed", "eval"))], teams)
    issue, end = prog.next_game, prog.on_end

    def next_game():
        if prog.in_flight or len(ends) >= games:
            return None
        got = issue()
        if got and train and look:
            for role in got[1].values():
                role.look = look
            import vespasian.lookahead.driver as D
            if act.look is None:
                act.look = D.Driver()
                act.look.on_target = lambda *t: targets.append(t)
        return got
    prog.next_game = next_game
    prog.on_end = lambda G, m: (end(G, m), ends.append(m))
    act.program = prog
    srv = BridgeServer(run_config(seed=seed), mode="match", batch_policy=act, scheduler=act, games_per_worker=1,
                       facts=model_api.facts_option(), encoder=Frames5.server_option("open", "training" if train else "evaluation"))
    with srv:
        srv.wait_ready(600)
        srv.go()
        srv.run_until(lambda: len(ends) >= games, 600)
    return act, ends, ring, targets


def test_the_actors_evaluation_games_look_ahead(model):
    act, ends, _, _ = _actor_games(model, SEED + 5, settings.play({"play": {"depth": 1}}), train=False)
    assert len(ends) == 2 and all(e["reason"] in ("win", "tie", "turncap") for e in ends)
    assert act.look.c["looked"] > 5 and not act.look.errors and not act.look.pending
    answered = sum(1 for e in ends for t in e["trace"] if t.get("q") is not None)
    assert act.c["decisions"] == answered


def test_dropped_gpu_work_leaves_no_trace_in_a_look_ahead(monkeypatch):
    """macOS drops passes that hold a look-ahead's rows (gpufault.py): they are computed again with the same rows."""
    from tests.phase5.test_gpufault5 import planted

    def games(bad):
        with monkeypatch.context() as mp:
            _, waits = planted(mp, bad)
            act, ends, _, _ = _actor_games(model_api.build(model_api.tiny_config(), seed=9), SEED + 5,
                                           settings.play({"play": {"depth": 1}}), train=False)
        return act, [e["trace"] for e in ends], [w for w in waits if w in gpufault.WAITS_S]     # (time.sleep serves other threads too)

    act, plain, none = games(())
    again, dropped, waits = games((3, 9, 10, 30))
    assert not none and act.retry.drops == 0 and len(waits) == again.retry.drops == 4
    assert dropped == plain and again.look.c["looked"] == act.look.c["looked"] > 5 and not again.look.errors


def test_advice_leaves_the_acting_path_and_the_ring_as_they_are(model):
    from vespasian.model5.pack import unpack5_raw

    cfg = settings.train({"train": {"depth": 1, "share": 1.0, "my_width": 3}})
    plain = _actor_games(model, SEED + 6, None, train=True)
    advised = _actor_games(model, SEED + 6, cfg, train=True)
    assert plain[0].look is None and plain[2] and len(advised[2]) == len(plain[2])
    for x, y in zip(plain[2], advised[2]):                                # the learner's records, but for the last digits
        (blocks, ns, _, nums), other = unpack5_raw(x), unpack5_raw(y)     # the model gives a row in another batch
        assert (blocks, ns) == other[:2]
        for k, v in nums.items():
            assert np.allclose(np.asarray(v, float), np.asarray(other[3][k], float), rtol=0, atol=2e-6), k
    assert advised[0].c["decisions"] == plain[0].c["decisions"]
    turns = [t for e in advised[1] for t in e["trace"] if t.get("q") is not None]
    assert 5 < len(advised[3]) <= len(turns)
    assert len(advised[3]) + advised[0].look.c["raw"] == advised[0].look.c["started"] and advised[0].look.c["lost"] == 0


# ------------------------------------------------------------------------------------------------ the command
def test_compare_from_the_command_line(tmp_path):
    from vespasian.v2 import standin

    standin.make(tmp_path / "a.pt", 1)
    standin.make(tmp_path / "b.pt", 2, config={"kind": "full5", "width": 64, "layers": 1})

    def run(*more):
        return subprocess.run([sys.executable, "-m", "vespasian.league.compare", "--a", str(tmp_path / "a.pt"), "--b",
                               str(tmp_path / "b.pt"), "--pairs", "2", "--seed", "5", "--teams", "top25", *more],
                              capture_output=True, text=True, cwd=play.ROOT, timeout=600)
    out = tmp_path / "out"
    p = run("--look-ahead-a", "depth=1,my_width=3", "--look-ahead-b", "depth=0", "--out", str(out))
    assert p.returncode == 0, p.stderr
    assert "over 2 pairs" in p.stdout and "look-aheads a second" in p.stdout and "one-pass check passed" in p.stdout
    r = json.loads((out / "result.json").read_text())
    games = [json.loads(x) for x in (out / "games.jsonl").read_text().splitlines()]
    looks = [json.loads(x) for x in (out / "looks.jsonl").read_text().splitlines()]
    assert sorted(g["index"] for g in games) == [0, 1, 2, 3] and r["a"]["look_ahead"]["my_width"] == 3
    assert r["b"]["look_ahead"] is None and r["score"] == sum(g["score"] for g in games) / 4
    assert len(looks) == r["look_ahead"]["decisions"] and {x["game_seed"] for x in looks} == {g["battle_seed"] for g in games}
    assert "not empty" in run("--out", str(out)).stderr
    assert "look_ahead.play.dept" in run("--look-ahead-a", "dept=1", "--out", str(tmp_path / "x")).stderr


def test_the_interval_is_over_pairs():
    from vespasian.league.compare import score

    s = score({0: 1, 1: 1, 2: 1, 3: 0, 4: 0, 5: 1, 7: 1})
    assert s["pairs"] == 3 and s["score"] == pytest.approx(2 / 3)
    assert s["high"] - s["score"] == pytest.approx(1.96 * np.std([1, .5, .5], ddof=1) / 3 ** .5)
    assert score({0: 1}) == {"pairs": 0, "games": 0, "score": None, "low": None, "high": None}


def test_teams_from_a_pack():
    seeds = [2 ** 31 + 5, 2 ** 31 + 9]
    got = play.teams_for_seeds(seeds, pool="pack:tests/v2/fixtures/tiny-pack/pack.json.gz")
    assert set(got) == set(seeds) and got != play.teams_for_seeds(seeds)
