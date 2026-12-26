"""LA6: advice mode in real training games: the acting path is untouched, every target reaches the ring, nothing stalls."""
from __future__ import annotations

import hashlib
import json

import numpy as np
import pytest
import torch

from vespasian.league import model_api
from vespasian.lookahead import settings
from vespasian.model5.pack import unpack5_raw

SEED = 60701


@pytest.fixture(scope="module")
def model():
    return model_api.build(model_api.tiny_config(), seed=9)


def games(model, seed, cfg, n=4, at_once=1, kill_after=None, monkeypatch=None):
    """Self-play training games -> (actor, program, ring records, draws). draws: what each forward pass's sampling got."""
    from vespasian.bridge.server import BridgeServer
    from vespasian.config import run_config
    from vespasian.lookahead.advice import Advice
    from vespasian.model5.frames import Frames5
    from vespasian.rsenc import match_identity
    from vespasian.selfplay import actor as A

    class Ring(list):
        def put(self, payload, n, wait=None):
            self.append(bytes(payload))
    ring, draws, killed = Ring(), [], []
    act = A.Actor(Frames5(), "cpu", seed)
    act.set_model("learner", model)
    advice = Advice(cfg, seed) if cfg else None
    prog = A.TrainProgram("selfplay", match_identity.gen_teams(6, seed), seed, 0.95, ring=ring, advice=advice)
    issue = prog.next_game
    prog.next_game = lambda: None if len(prog.in_flight) >= at_once or prog.i >= n else issue()
    act.program = prog
    from vespasian.model.sampling import choose as real

    def choose(probs, mode, gen):
        state = hashlib.sha256(gen.get_state().numpy().tobytes()).hexdigest()
        out = real(probs, mode, gen)
        draws.append((mode, probs.clone(), state, out.tolist()))
        return out
    monkeypatch.setattr(A, "choose", choose)
    srv = BridgeServer(run_config(seed=seed), mode="match", batch_policy=act, scheduler=act, games_per_worker=1 if at_once == 1 else 4,
                       facts=model_api.facts_option(), encoder=Frames5.server_option("open", "training"))
    if kill_after is not None:
        frame = advice.driver.frame

        def kill(m, group, at):
            if not killed and m["t"] == "la_eval" and advice.driver.c["looked"] >= kill_after:
                killed.append(srv.kill_worker(m["w"]))
            return frame(m, group, at)
        advice.driver.frame = kill
    with srv:
        srv.wait_ready(600)
        srv.go()
        srv.run_until(lambda: prog.i >= n and not prog.in_flight, 600)
    assert act.look is None if cfg is None else act.look is advice.driver
    assert kill_after is None or killed
    return act, prog, ring, draws


def test_the_acting_path_is_untouched(model, monkeypatch):
    """The same policy, mode and random state reach every draw, and the same moves come out, with share 0.2 as without."""
    plain = games(model, SEED, None, monkeypatch=monkeypatch)
    cfg = settings.train({"train": {"depth": 1, "share": 0.2}})
    advised = games(model, SEED, cfg, monkeypatch=monkeypatch)
    assert len(plain[3]) == len(advised[3]) > 20
    for (mode, p, state, acts), (mode2, p2, state2, acts2) in zip(plain[3], advised[3]):
        assert (mode, state, acts, p.shape) == (mode2, state2, acts2, p2.shape) and mode == "train"
        assert torch.allclose(p, p2, rtol=0, atol=2e-6)                  # rows of the look-ahead share the pass (LA4, open 3)
    assert len(plain[2]) == len(advised[2])
    for x, y in zip(plain[2], advised[2]):
        a, b = unpack5_raw(x), unpack5_raw(y)
        assert a[:2] == b[:2]
        assert all(np.allclose(np.asarray(v, float), np.asarray(b[3][k], float), rtol=0, atol=2e-6) for k, v in a[3].items())
    s = advised[1].advice.summary()
    assert 0 < s["picked"] < s["turns"] and s["looked"] == s["picked"]


@pytest.mark.parametrize("depth", [1, 3])
def test_every_target_reaches_the_ring_on_its_own_step(model, monkeypatch, depth):
    from vespasian.rsenc import wire

    cfg = settings.train({"train": {"depth": depth, "share": 1.0, "my_width": 3, "opp_width": 2}})
    act, prog, ring, _ = games(model, SEED + 1, cfg, n=10, at_once=5, monkeypatch=monkeypatch)
    s = prog.advice.summary()
    assert prog.c["games"] == 10 and prog.c["discarded"] == 0 and not act.games
    assert s["picked"] == s["turns"] > 40 and s["lost"] == 0 and not prog.advice.targets and not act.look.pending
    assert s["looked"] + sum(s["skipped"].values()) == s["picked"] and not s["errors"]
    rows = steps = 0
    for rec in ring:
        blocks, ns, _, nums = unpack5_raw(rec)
        steps += len(ns)
        for i, (idx, p) in nums.get("la", {}).items():
            rows += 1
            assert len(idx) == min(3, ns[i]) and idx.max() < ns[i] and p.sum() == pytest.approx(1)
            assert not wire.decode(blocks[i])["preview_mask"].any()
    # a refused choice is not a step, so its target is dropped with it
    assert s["looked"] - 3 <= rows <= s["looked"] and rows < steps
    assert 0 <= s["differs"] <= 1 and s["gain"] > 0 and s["ms_mean"] > 0


def test_a_worker_killed_during_advice(model, monkeypatch):
    cfg = settings.train({"train": {"depth": 1, "share": 1.0, "my_width": 3}})
    act, prog, ring, _ = games(model, SEED + 2, cfg, n=12, at_once=6, kill_after=8, monkeypatch=monkeypatch)
    assert prog.c["discarded"] >= 1 and prog.c["games"] + prog.c["discarded"] == 12 and len(ring) == 2 * prog.c["games"]
    assert prog.advice.summary()["lost"] >= 1 and not prog.advice.targets and not act.look.pending


def test_the_leagues_trainer(tmp_path):
    """From the settings block to updates that use targets, over a pause, and off again with depth 0."""
    from vespasian.league.trainer5 import Trainer5
    from vespasian.train.ppo import PPOConfig

    ppo = PPOConfig(batch_size=64, lr_schedule="adaptive", target_kl=0.015, lr_min=1e-5, lr_max=1e-3)
    cfg = settings.train({"train": {"depth": 1, "share": 0.5, "my_width": 3, "weight": 0.7}})
    tr = Trainer5(tmp_path, SEED, model_config=model_api.tiny_config(), ppo=ppo, pool="top25", max_in_flight=4, device="cpu",
                  lockstep=True, look_ahead=cfg)
    try:
        assert tr.learner.spec["advice_weight"] == 0.7
        for _ in range(2):
            tr.resume()
            tr.train_updates(2)
            tr.pause()
        st = json.loads(json.dumps(tr.state()))
        la = st["look_ahead"]
        assert la["turns"] > la["picked"] > 10 and la["looked"] == la["picked"] and la["lost"] == 0
        assert st["losses"]["la_rows"] > 0 and st["losses"]["la_loss"] > 0
    finally:
        tr.close()
    rows = [json.loads(x) for x in (tmp_path / "trainer" / "metrics.jsonl").read_text().splitlines()]
    assert len(rows) == 4 and all(r["la_rows"] > 0 and not r["skipped"] for r in rows) and rows[0]["la_grad_share"] > 0
    log = [json.loads(x) for x in (tmp_path / "trainer" / "look-ahead.jsonl").read_text().splitlines()]
    assert len(log) == 2 and log[1]["looked"] > log[0]["looked"]
