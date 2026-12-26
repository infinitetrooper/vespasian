"""The real run's learning rate (user decision 2026-12-22, docs/decisions.md "Phase 4 formal findings and the real run's
learning rate"): "The adaptive rule will take over. Have no other rules about updating the learning rate". Written before
the code.

What is pinned here:
  - configuration: the run configuration carries lr_schedule, target_kl, lr_min and lr_max; the trainer gets exactly
    them; a real configuration that does not name its schedule, or whose settings the trainer refuses, is refused;
  - the rate lives in the optimiser state only: ppo.next_lr is the only thing that changes it after the start. The rate
    every update trained with equals next_lr folded over the updates' KLs, through failed checks, pauses and resumes;
    a rollback restores the rate saved with the version it goes back to;
  - the guard: after every load (a resume, a rollback) the live rate must equal the saved one, else LeagueError; the 7.2
    comparison still reports a planted difference;
  - a run saved by a version that still had the step-down is refused with a clear message;
  - the learner's log, the run's losses series and `status` show the rate, the KL and the change.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
import torch

from tests.phase7.helpers7 import (ADAPTIVE, Died, FakeClock, ScriptedPlayer, ScriptedTrainer7, gate_script,
                                   loop_config, scripted_kl)

ROOT = Path(__file__).resolve().parents[2]
KEYS = ("lr_schedule", "target_kl", "lr_min", "lr_max")
ATTEMPT_3 = {"lr": 0.0003, "lr_schedule": "adaptive", "target_kl": 0.015, "lr_min": 0.00001, "lr_max": 0.001}


def _league(run_dir, trainer, clock, *, script=None, k=5, every=600.0):
    from vespasian.league import loop
    from vespasian.ops import ckpt

    return loop.League(run_dir, loop_config(k_updates=k), trainer, player=ScriptedPlayer(trainer, gate=script or {}),
                       clock=clock, store=ckpt.RollingStore(Path(run_dir) / "rolling", keep=3), checkpoint_every_s=every,
                       chunk_updates=1, config_hash="hash-A", witness=True)


def _expected(n, cfg=None, start=None, first=1, kl=scripted_kl) -> list:
    """The rates of updates first..n, from next_lr alone."""
    from vespasian.train.ppo import PPOConfig, next_lr

    cfg = cfg or PPOConfig(**ADAPTIVE)
    lr, out = cfg.lr if start is None else start, []
    for u in range(first, n + 1):
        out.append((u, lr))
        lr, _ = next_lr(lr, kl(u), cfg)
    return out


# ------------------------------------------------------------------------------------------------ the loop
def test_eleven_failed_checks_change_neither_rate_nor_entropy(tmp_path):
    clock = FakeClock()
    tr = ScriptedTrainer7(seed=1, clock=clock)
    lg = _league(tmp_path / "run", tr, clock, k=3)
    lg.run(checks=11)
    assert lg.state.consecutive_failures == 11 and [c["actions"] for c in lg.checks] == [[]] * 11
    assert tr.rates == _expected(33)
    assert len({r for _, r in tr.rates}) > 2                       # the rule really moved it
    assert all(c["entropy_coef"] == 0.01 for c in lg.checks) and tr.entropy_coef == 0.01
    # each check's record holds the rate the next update trains with
    nxt = dict(_expected(34))
    assert [c["lr"] for c in lg.checks] == [nxt[c["step"] + 1] for c in lg.checks]


def test_a_fixed_schedule_never_moves(tmp_path):
    from vespasian.train.ppo import PPOConfig

    clock = FakeClock()
    ppo = PPOConfig(lr=2e-4, entropy_coef=0.02)
    tr = ScriptedTrainer7(seed=1, clock=clock, ppo=ppo, die_at_update=30)
    script = gate_script(20, promote=(1,), below45=(3, 4))
    with pytest.raises(Died):
        _league(tmp_path / "run", tr, clock, script=script, k=3).run(checks=11)
    tr2 = ScriptedTrainer7(seed=2, clock=FakeClock(), ppo=ppo)
    lg = _league(tmp_path / "run", tr2, tr2.clock, script=script, k=3)
    lg.run(checks=2)
    assert {r for _, r in tr.rates + tr2.rates} == {2e-4} and {c["lr"] for c in lg.checks} == {2e-4}
    assert {c["entropy_coef"] for c in lg.checks} == {0.02}


@pytest.mark.parametrize("die", [18, 29, 40])
def test_a_resume_continues_from_the_adapted_rate_as_if_never_interrupted(tmp_path, die):
    from vespasian.ops import resume

    run, clock = tmp_path / "run", FakeClock()
    tr = ScriptedTrainer7(seed=1, clock=clock, die_at_update=die)
    with pytest.raises(Died):
        _league(run, tr, clock, k=40).run(checks=1)
    tr2 = ScriptedTrainer7(seed=9, clock=FakeClock())
    assert tr2.lr == 3e-4
    lg2 = _league(run, tr2, tr2.clock, k=40)
    at = tr2.updates
    want = dict(_expected(41))
    assert 0 < at < die and tr2.lr == want[at + 1] != 3e-4
    seq = lg2.resumed_from["seq"]
    assert resume.compare(json.loads((run / "rolling" / f"witness-{seq:08d}.json").read_text()),
                          resume.fields_of(lg2)) == []
    lg2.run(checks=1)
    assert tr2.rates == _expected(40)[at:]


def test_a_clean_pause_and_resume_keeps_the_rate(tmp_path):
    from vespasian.league import loop

    class PauseAt(loop.LoopHooks):
        def after_chunk(self, league, info):
            if info["step"] == 7:
                raise loop.PauseRun("low_disk")

    run, clock = tmp_path / "run", FakeClock()
    tr = ScriptedTrainer7(seed=1, clock=clock)
    lg = _league(run, tr, clock, k=20)
    lg.hooks, lg._hooked = PauseAt(), True
    with pytest.raises(loop.PauseRun):
        lg.run(checks=1)
    tr2 = ScriptedTrainer7(seed=9, clock=FakeClock())
    lg2 = _league(run, tr2, tr2.clock, k=20)
    assert tr2.updates == 7
    lg2.run(checks=1)
    assert tr2.rates == _expected(20)[7:]


def test_a_rollback_restores_the_rate_saved_with_the_version(tmp_path):
    from vespasian.league import versions
    from vespasian.train.ppo import saved_lr

    run, clock = tmp_path / "run", FakeClock()
    tr = ScriptedTrainer7(seed=1, clock=clock, kl=lambda u: 0.05 if u <= 8 else 0.015)      # down for 8 updates
    lg = _league(run, tr, clock, script=gate_script(9, promote=(1,), below45=(2, 3)), k=3)
    lg.run(checks=3)
    assert lg.checks[2]["actions"] == ["rollback"]
    v1 = saved_lr(versions.load_optimizer_state(lg.records[1]["path"]))
    assert v1 == pytest.approx(3e-4 / 1.5 ** 3)                    # V1 was saved after update 3
    assert tr.rates[-1][1] < v1                                    # the learner had moved on (update 9's rate)
    assert tr.lr == v1 == lg.checks[2]["lr"]
    # and the next resume starts from the restored rate
    tr2 = ScriptedTrainer7(seed=9, clock=FakeClock())
    _league(run, tr2, tr2.clock, k=3)
    assert tr2.lr == v1


# ------------------------------------------------------------------------------------------------ the guard
class _LosesTheRate(ScriptedTrainer7):
    """A load that puts the starting rate back (what the old set_hparams path did)."""

    def load(self, weights, optimizer_state) -> None:
        super().load(weights, optimizer_state)
        for g in self.opt.param_groups:
            g["lr"] = self.cfg.lr


def test_a_resume_that_loses_the_adapted_rate_is_refused(tmp_path):
    from vespasian.league.loop import LeagueError

    run, clock = tmp_path / "run", FakeClock()
    lg = _league(run, ScriptedTrainer7(seed=1, clock=clock), clock, k=3)
    lg.run(checks=1)
    with pytest.raises(LeagueError, match="learning rate.*0.0003"):
        _league(run, _LosesTheRate(seed=2, clock=FakeClock()), FakeClock(), k=3)


def test_a_rollback_that_loses_the_saved_rate_is_refused(tmp_path):
    from vespasian.league.loop import LeagueError

    clock = FakeClock()
    lg = _league(tmp_path / "run", _LosesTheRate(seed=1, clock=clock), clock, k=3,
                 script=gate_script(9, promote=(1,), below45=(2, 3)))
    with pytest.raises(LeagueError, match="rollback.*learning rate"):
        lg.run(checks=3)


def test_a_checkpoint_whose_two_records_of_the_rate_disagree_is_refused(tmp_path):
    from vespasian.league.loop import LeagueError

    run, clock = tmp_path / "run", FakeClock()
    lg = _league(run, ScriptedTrainer7(seed=1, clock=clock), clock, k=3)
    lg.run(checks=1)
    _, payload = lg.store.latest()
    for g in payload["trainer"]["optimizer"]["param_groups"]:
        g["lr"] = 3e-4
    lg.store.write(payload)
    with pytest.raises(LeagueError, match="learning rate"):
        _league(run, ScriptedTrainer7(seed=2, clock=FakeClock()), FakeClock(), k=3)


def test_the_resume_comparison_reports_a_planted_rate_or_entropy_difference(tmp_path):
    from vespasian.ops import resume

    run, clock = tmp_path / "run", FakeClock()
    _league(run, ScriptedTrainer7(seed=1, clock=clock), clock, k=3).run(checks=1)
    tr2 = ScriptedTrainer7(seed=2, clock=FakeClock())
    lg2 = _league(run, tr2, tr2.clock, k=3)
    w = json.loads((run / "rolling" / f"witness-{lg2.resumed_from['seq']:08d}.json").read_text())
    assert resume.compare(w, resume.fields_of(lg2)) == []
    tr2.entropy_coef = 0.005
    assert [d["field"] for d in resume.compare(w, resume.fields_of(lg2))] == ["entropy_coef"]
    tr2.entropy_coef = 0.01
    tr2.opt.param_groups[0]["lr"] = 3e-4
    assert {d["field"] for d in resume.compare(w, resume.fields_of(lg2))} == {"optimizer", "lr"}
    # a learner process that holds another rate than the one saved is seen too
    tr2.opt.param_groups[0]["lr"] = w["lr"][0]
    tr2.learner_hparams = lambda: {"lr": 1e-4, "entropy_coef": 0.01, "param_group_lrs": [1e-4]}
    assert [d["field"] for d in resume.compare(w, resume.fields_of(lg2))] == ["lr"]


def test_a_run_saved_with_the_step_down_is_refused_clearly(tmp_path):
    from vespasian.league.loop import LeagueError, main

    run, clock = tmp_path / "run", FakeClock()
    lg = _league(run, ScriptedTrainer7(seed=1, clock=clock), clock, k=3)
    lg.run(checks=1)
    _, payload = lg.store.latest()
    payload["league"]["state"].update(format="vespasian-league-state-v1", lr=1.5e-4, stepdowns=1)
    lg.store.write(payload)
    (run / "league.json").write_text(json.dumps(payload["league"]))
    with pytest.raises(LeagueError, match="step-down.*new run folder"):
        _league(run, ScriptedTrainer7(seed=2, clock=FakeClock()), FakeClock(), k=3)
    assert main(["continue", str(run), "--reason", "x"]) == 2      # the command line refuses too, no traceback


# ------------------------------------------------------------------------------------------------ the learner's commands
@pytest.mark.parametrize("which", ["reference", "fast"])
def test_the_learners_save_and_load_carry_the_rate_and_training_goes_on_identically(tmp_path, which):
    """The learner's own command handler with Phase 5's real trainers: saved after 2 updates, loaded into a fresh
    trainer (the starting rate, another shuffle seed), the next updates use the same rates and give the same weights as
    without a break: nothing is copied by hand. A state whose shuffle generator was dropped gives other weights."""
    import copy
    import types

    from tests.phase5.test_adaptive_lr5 import _rollout
    from vespasian.model.net import ThinNet
    from vespasian.selfplay.learner import GRAD_SHARE_EVERY, _command
    from vespasian.train.ppo import PPOConfig, PPOTrainer
    from vespasian.train.ppo5 import FastPPOTrainer

    T = {"reference": PPOTrainer, "fast": FastPPOTrainer}[which]
    cfg = PPOConfig(batch_size=512, **ADAPTIVE)
    torch.manual_seed(3)
    m = ThinNet(width=32)
    m2 = copy.deepcopy(m)
    m3 = copy.deepcopy(m)
    a, b, dropped = T(m, cfg, seed=5), T(m2, cfg, seed=6), T(m3, cfg, seed=5)
    ctl = {"version": types.SimpleNamespace(value=0)}

    def up(t, seed):                                                # as learner_main: the share at update 0, 100, ...
        return t.update(_rollout(1024, seed), measure_share=t.updates % GRAD_SHARE_EVERY == 0)

    rows = [up(a, 40 + i) for i in range(2)]
    assert rows[-1]["lr_next"] != 3e-4
    r = _command({"t": "save", "path": str(tmp_path / "s.pt")}, m, a, tmp_path / "w.pt", ctl, [], 2)
    assert r["ok"] and r["lr"] == a.current_lr()
    assert b.current_lr() == 3e-4
    r = _command({"t": "load", "path": str(tmp_path / "s.pt")}, m2, b, tmp_path / "w2.pt", ctl, [], 0)
    assert r["ok"] and r["lr"] == b.current_lr() == a.current_lr()
    assert torch.equal(a.gen.get_state(), b.gen.get_state()) and a.updates == b.updates == 2
    raw = torch.load(tmp_path / "s.pt", weights_only=True)
    del raw["shuffle"]
    torch.save(raw, tmp_path / "dropped.pt")
    assert _command({"t": "load", "path": str(tmp_path / "dropped.pt")}, m3, dropped, tmp_path / "w3.pt", ctl, [], 0)["ok"]
    for i in range(3):
        x, y, _ = up(a, 60 + i), up(b, 60 + i), up(dropped, 60 + i)
        assert (x["lr"], x["lr_next"], x["lr_change"]) == (y["lr"], y["lr_next"], y["lr_change"])
        assert {k: v for k, v in x.items()} == {k: v for k, v in y.items()}
    assert all(torch.equal(p, q) for p, q in zip(m.state_dict().values(), m2.state_dict().values()))
    assert not all(torch.equal(p, q) for p, q in zip(m.state_dict().values(), m3.state_dict().values()))   # the control
    q = _command({"t": "hparams?"}, m2, b, tmp_path / "w2.pt", ctl, [], 3)
    assert q["lr"] == b.current_lr() and set(q["param_group_lrs"]) == {q["lr"]} and q["entropy_coef"] == 0.01
    assert [q[k] for k in KEYS] == ["adaptive", 0.015, 1e-5, 1e-3]
    bad = _command({"t": "hparams", "lr": 1e-3, "entropy_coef": 0.0}, m2, b, tmp_path / "w2.pt", ctl, [], 3)
    assert not bad["ok"] and b.current_lr() == q["lr"] and b.cfg.entropy_coef == 0.01


@pytest.mark.parametrize("which", ["reference", "fast"])
@pytest.mark.parametrize("shuffle", [True, False])                  # a restart; a rollback
def test_the_first_update_after_a_load_cannot_raise_the_rate(tmp_path, which, shuffle):
    """After a load every sample was played by the loaded weights, so the first update's KL lacks the part that older
    weights' samples normally bring and reads low. That update may lower the rate, not raise it; a skipped one does not
    use this up; the update after it follows the rule as always."""
    import types

    from tests.phase5.test_adaptive_lr5 import _rollout
    from vespasian.model.net import ThinNet
    from vespasian.selfplay.learner import _command
    from vespasian.train.ppo import PPOConfig, PPOTrainer
    from vespasian.train.ppo5 import FastPPOTrainer

    torch.manual_seed(3)
    m = ThinNet(width=32)
    t = {"reference": PPOTrainer, "fast": FastPPOTrainer}[which](m, PPOConfig(batch_size=512, **ADAPTIVE), seed=5)
    ctl = {"version": types.SimpleNamespace(value=0)}
    inner, kl = t._update, [0.0]

    def scripted(*a, **kw):                                         # the real update, with the KL we want it to read
        return dict(inner(*a, **kw), approx_kl=kl[0])
    t._update = scripted

    def up(value, nan=False):
        kl[0] = value
        ro = _rollout(512, 40)
        if nan:
            ro.returns[0] = float("nan")
        st = t.update(ro)
        return st["lr_change"], st["lr_next"]

    def load():
        assert _command({"t": "load", "path": str(p)}, m, t, tmp_path / "w.pt", ctl, [], 0)["ok"]

    p = tmp_path / "s.pt"
    assert up(0.0074) == ("up", pytest.approx(4.5e-4))              # an uninterrupted run: the rule as it was
    assert up(0.05) == ("down", pytest.approx(3e-4))
    assert _command({"t": "save", "path": str(p)}, m, t, tmp_path / "w.pt", ctl, [], 2)["ok"]
    if not shuffle:
        raw = torch.load(p, weights_only=True)
        del raw["shuffle"]
        torch.save(raw, p)
    load()
    assert up(0.0074) == ("hold", pytest.approx(3e-4))
    assert up(0.0074) == ("up", pytest.approx(4.5e-4))
    load()
    assert up(0.05) == ("down", pytest.approx(2e-4))
    assert up(0.0074) == ("up", pytest.approx(3e-4))
    load()
    assert up(0.0074, nan=True) == ("hold", pytest.approx(3e-4))
    assert up(0.0074) == ("hold", pytest.approx(3e-4))
    assert up(0.0074) == ("up", pytest.approx(4.5e-4))


# ------------------------------------------------------------------------------------------------ the shuffle generator
class _Shuffles(ScriptedTrainer7):
    """A trainer with a minibatch-shuffle generator of its own, as Phase 5's (it draws once per update)."""

    saves_shuffle = True

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.gen = torch.Generator().manual_seed(77)
        self.draws_made: list = []

    def train_updates(self, n: int) -> dict:
        for _ in range(int(n)):
            super().train_updates(1)
            self.draws_made.append(int(torch.randint(0, 2**40, (1,), generator=self.gen)))
        return {"updates": int(n), "games": 3 * int(n)}

    def snapshot(self) -> dict:
        return dict(super().snapshot(), shuffle={"generator": self.gen.get_state(), "updates": self.updates})

    def load(self, weights, optimizer_state, shuffle=None) -> None:
        super().load(weights, optimizer_state)
        if shuffle is not None:
            self.gen.set_state(shuffle["generator"])
            self.updates = shuffle["updates"]


class _IgnoresTheShuffle(_Shuffles):
    def load(self, weights, optimizer_state, shuffle=None) -> None:
        super().load(weights, optimizer_state)


@pytest.mark.parametrize("rolling", [True, False])
def test_a_resume_continues_the_shuffle_generator_and_refuses_a_state_without_it(tmp_path, rolling):
    from vespasian.league import loop
    from vespasian.league.loop import LeagueError
    from vespasian.ops import resume

    def open_(run, trainer, k=3):
        if rolling:
            return _league(run, trainer, trainer.clock, k=k)
        return loop.League(run, loop_config(k_updates=k), trainer, player=ScriptedPlayer(trainer), clock=trainer.clock)

    whole = _Shuffles(seed=1, clock=FakeClock())
    open_(tmp_path / "whole", whole).run(checks=4)
    run = tmp_path / "run"
    a = _Shuffles(seed=1, clock=FakeClock())
    open_(run, a).run(checks=2)
    b = _Shuffles(seed=1, clock=FakeClock())
    lg = open_(run, b)
    if rolling:
        r = resume.shuffle_report(lg)
        assert r["equal"] is True and r["saved"] == r["live"] and r["updates"] == 6
        b.gen.manual_seed(1)                                        # a planted difference is reported
        assert resume.shuffle_report(lg)["equal"] is False
        b.gen.set_state(a.gen.get_state())
    lg.run(checks=2)
    assert a.draws_made + b.draws_made == whole.draws_made
    with pytest.raises(LeagueError, match="shuffle generator"):     # a load that loses it
        open_(run, _IgnoresTheShuffle(seed=1, clock=FakeClock()))
    if rolling:
        _, payload = lg.store.latest()
        del payload["trainer"]["shuffle"]
        lg.store.write(payload)
    else:
        raw = torch.load(run / "trainer-checkpoint.pt", weights_only=True)
        del raw["shuffle"]
        torch.save(raw, run / "trainer-checkpoint.pt")
    with pytest.raises(LeagueError, match="no shuffle generator.*new run folder"):
        open_(run, _Shuffles(seed=1, clock=FakeClock()))


def test_a_rollback_leaves_the_shuffle_generator_running(tmp_path):
    tr = _Shuffles(seed=1, clock=FakeClock())
    lg = _league(tmp_path / "run", tr, tr.clock, script=gate_script(9, promote=(1,), below45=(2, 3)), k=3)
    lg.run(checks=4)
    assert lg.checks[2]["actions"] == ["rollback"]
    g = torch.Generator().manual_seed(77)
    assert tr.draws_made == [int(torch.randint(0, 2**40, (1,), generator=g)) for _ in range(12)]


def test_a_trainer_without_a_shuffle_generator_is_reported_as_such(tmp_path):
    from vespasian.ops import resume

    tr = ScriptedTrainer7(seed=1, clock=FakeClock())
    _league(tmp_path / "run", tr, tr.clock, k=3).run(checks=1)
    tr2 = ScriptedTrainer7(seed=2, clock=FakeClock())
    assert resume.shuffle_report(_league(tmp_path / "run", tr2, tr2.clock, k=3))["equal"] is None


def test_saved_lr_refuses_groups_that_disagree():
    from vespasian.train.ppo import saved_lr

    assert saved_lr({"param_groups": [{"lr": 2e-4}, {"lr": 2e-4}]}) == 2e-4
    for bad in ({"param_groups": [{"lr": 2e-4}, {"lr": 1e-4}]}, {"param_groups": []}, {}):
        with pytest.raises(ValueError):
            saved_lr(bad)


# ------------------------------------------------------------------------------------------------ the configuration
def test_the_configuration_drives_the_trainer(tmp_path):
    from vespasian.ops import run, runcfg

    real = runcfg.template(run_seed=5, k_updates=10)
    ppo = run.trainer_options(real)["ppo"]
    assert {k: getattr(ppo, k) for k in ATTEMPT_3} == ATTEMPT_3
    real["ppo"] = dict(real["ppo"], target_kl=0.02, lr_min=2e-5, lr_max=5e-4)
    ppo = run.trainer_options(real)["ppo"]
    assert (ppo.target_kl, ppo.lr_min, ppo.lr_max) == (0.02, 2e-5, 5e-4)
    # a fixed schedule still works
    real["ppo"] = {**{k: v for k, v in real["ppo"].items() if k not in KEYS}, "lr_schedule": "fixed"}
    ppo = run.trainer_options(real)["ppo"]
    assert ppo.lr_schedule == "fixed" and ppo.target_kl is None and ppo.lr == real["ppo"]["lr"]


def test_the_run_refuses_a_schedule_it_cannot_run_and_a_real_one_that_is_not_named():
    from vespasian.ops import run

    def refused(ppo, match, dev=False):
        with pytest.raises(run.Refused, match=match):
            run.check_lr_settings({"dev": dev, "ppo": ppo})

    base = {"lr": 3e-4, "entropy_coef": 0.01, "batch_size": 8192, "gae_lambda": 0.95}
    good = dict(base, **ATTEMPT_3)
    run.check_lr_settings({"dev": False, "ppo": good})
    run.check_lr_settings({"dev": True, "ppo": dict(base, lr_schedule="fixed")})
    refused(dict(base, lr_schedule="fixed"), "adaptive")             # user decision 2026-12-22: the only rule
    run.check_lr_settings({"dev": True, "ppo": base})                # an older development configuration: fixed
    refused(base, "lr_schedule")
    refused({k: v for k, v in good.items() if k != "target_kl"}, "target_kl")
    refused({k: v for k, v in good.items() if k != "target_kl"}, "target_kl", dev=True)
    refused(dict(good, lr_schedule="step"), "lr_schedule")
    refused(dict(good, lr_min=1e-3, lr_max=1e-3), "lr_min")
    refused(dict(good, lr_schedule="fixed"), "fixed", dev=True)


def test_the_final_configuration_matches_attempt_3s_menu_end_to_end(tmp_path, monkeypatch):
    """5.5's passing attempt -> the chain's prepare-config guard on the repository's own final configuration -> the
    trainer's settings."""
    from vespasian.ops import run
    from vespasian.selfplay.run5 import ATTEMPT5_1

    spec = importlib.util.spec_from_file_location("chain_final", ROOT / "tools" / "formal" / "chain.py")
    chain = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(chain)
    (tmp_path / "config").mkdir()
    p = tmp_path / "config" / "final-run-config.json"
    p.write_text((ROOT / "config" / "final-run-config.json").read_text())
    d = tmp_path / "runs" / "phase-5" / "attempt-3"
    d.mkdir(parents=True)
    menu = dict(ATTEMPT5_1, **ATTEMPT_3)
    (d / "result.json").write_text(json.dumps({"attempt": 3, "formal": True, "passed": True, "menu": menu}))
    monkeypatch.setattr(chain, "CHECKOUT", tmp_path)
    monkeypatch.setattr("vespasian.ops.runcfg.live_builds", lambda root: {})

    class C:
        def stop(self, msg):
            raise SystemExit(msg)

        def log(self, msg):
            pass

    chain.prepare_config(C(), 174)
    cfg = json.loads(p.read_text())["config"]
    run.check_lr_settings(cfg)
    ppo = run.trainer_options(cfg)["ppo"]
    for k in ("lr", "entropy_coef", "batch_size", "gae_lambda", *KEYS):
        assert getattr(ppo, k) == menu[k], k


# ------------------------------------------------------------------------------------------------ the run command
def test_the_run_logs_the_rate_and_resumes_on_it(tmp_path):
    """ops.run end to end (scripted trainer): the losses series carries rate, KL and change for every update, across a
    stop and a resume the rates are next_lr's alone, and `status` shows them."""
    from vespasian.ops import monitor, run, runcfg, status

    def go(rd, checks):
        r = run.Run(rd, limits={"max_checks": checks, "witness": True})
        assert r.go() == 0
        return r

    for name in ("whole", "split"):
        (tmp_path / name).mkdir()
        cfg = run.dev_config(77, k_updates=5, trainer="scripted", player="scripted")
        cfg["ppo"] = dict(cfg["ppo"], entropy_coef=0.013)
        runcfg.write(tmp_path / name / "run-config.json", cfg)
    go(tmp_path / "whole", 8)
    go(tmp_path / "split", 3)
    r = go(tmp_path / "split", 8)
    assert r.trainer.entropy_coef == 0.013
    rec = [json.loads(x) for x in (tmp_path / "split" / "resumes.jsonl").read_text().splitlines()]
    assert [x["field_differences"] for x in rec] == [[]]
    keys = ("approx_kl", "lr", "lr_next", "lr_change")
    a, b = ([(x["step"], *(x["value"][k] for k in keys)) for x in monitor.read_series(tmp_path / n, "losses")]
            for n in ("whole", "split"))
    assert a == b and [x[0] for x in a] == list(range(1, 41))
    assert all(x[3] == y[2] for x, y in zip(a, a[1:]))              # each update trains with the last one's lr_next
    assert len({x[2] for x in a}) > 2
    d = status.status(tmp_path / "split")
    assert d["learning_rate"]["lr"] == a[-1][3] and d["learning_rate"]["kl"] == a[-1][1]
    assert "Learning rate" in status.render(d)


# ------------------------------------------------------------------------------------------------ review of 2026-12-22
def _run_folder(rd, **ppo):
    from vespasian.ops import run, runcfg

    rd.mkdir(parents=True, exist_ok=True)
    cfg = run.dev_config(77, k_updates=5, trainer="scripted", player="scripted", gate_script={"1": 0.6})
    cfg["ppo"] = dict(cfg["ppo"], **ppo)
    runcfg.write(rd / "run-config.json", cfg)


def _alerts(rd):
    from vespasian.ops import alerts

    return [(a["kind"], a["stop"], a["message"]) for a in alerts.read_alerts(rd / "alerts")]


def test_a_refused_resume_writes_an_alert_and_a_refused_first_start_does_not(tmp_path):
    from vespasian.ops import run, status

    rd = tmp_path / "run"
    _run_folder(rd, target_kl=0.5)                                    # settings the trainer refuses
    assert run.main([str(rd)]) == 3 and _alerts(rd) == []
    _run_folder(rd)
    assert run.main([str(rd), "--max-checks", "1"]) == 0 and _alerts(rd) == []
    _run_folder(rd, target_kl=0.02)                                   # another configuration, no override
    assert run.main([str(rd)]) == 3
    (kind, stop, msg), = _alerts(rd)
    assert kind == "resume_refused" and stop and "ConfigMismatch" in msg
    assert "resume_refused" in status.render(status.status(rd))
    (rd / "run-config.json").unlink()                                 # unreadable configuration: also a refusal
    assert run.main([str(rd)]) == 3 and len(_alerts(rd)) == 2


def test_an_override_whose_bounds_leave_the_saved_rate_outside_is_refused_and_starts_no_segment(tmp_path, capsys):
    from vespasian.ops import run, runcfg

    rd = tmp_path / "run"
    _run_folder(rd)
    assert run.main([str(rd), "--max-checks", "1"]) == 0
    _run_folder(rd, lr=2e-5, lr_max=5e-5)
    capsys.readouterr()
    assert run.main([str(rd), "--override", "lower", "--max-checks", "2"]) == 3
    err = capsys.readouterr().err
    assert "outside" in err and "5e-05" in err
    assert len(runcfg.History(rd).segments) == 1 and _alerts(rd)[0][0] == "resume_refused"


def test_an_override_is_refused_when_only_the_best_versions_rate_is_outside(tmp_path):
    """A rollback would bring that rate back in the middle of the run."""
    from vespasian.league import loop, versions
    from vespasian.ops import ckpt
    from vespasian.train.ppo import saved_lr

    run_dir, clock = tmp_path / "run", FakeClock()
    tr = ScriptedTrainer7(seed=1, clock=clock, kl=lambda u: 0.05)       # falls every update
    lg = _league(run_dir, tr, clock, k=3, script=gate_script(9, promote=(1,)))
    lg.run(checks=2)
    best = saved_lr(versions.load_optimizer_state(lg.records[1]["path"]))
    cfg = loop_config(k_updates=3, lr_bounds=(1e-5, best * 0.9))
    assert tr.lr < best * 0.9
    tr2 = ScriptedTrainer7(seed=2, clock=FakeClock())
    with pytest.raises(loop.LeagueError, match="I1.*outside"):
        loop.League(run_dir, cfg, tr2, player=ScriptedPlayer(tr2), clock=tr2.clock,
                    store=ckpt.RollingStore(run_dir / "rolling", keep=3), config_hash="hash-B", config_override="x")


def test_an_override_with_another_starting_rate_says_it_is_not_applied(tmp_path):
    from vespasian.ops import run

    rd = tmp_path / "run"
    _run_folder(rd)
    r = run.Run(rd, limits={"max_checks": 1})
    assert r.go() == 0
    rate = r.trainer.lr
    _run_folder(rd, lr=5e-4)
    r = run.Run(rd, override="try", limits={"max_checks": 2})
    assert r.trainer.lr == rate != 5e-4
    r.close()
    log = (rd / "run.log").read_text()
    assert "0.0005 is NOT applied" in log and repr(rate) in log


def test_a_resume_reports_whether_the_rate_had_moved(tmp_path):
    from vespasian.ops import resume, run

    assert resume.rate_report(3e-4, 2e-4)["reset_to_start_test"] == "exercised"
    assert resume.rate_report(3e-4, 3e-4)["reset_to_start_test"].startswith("not exercised")
    assert resume.rate_report(3e-4, None)["reset_to_start_test"].startswith("not recorded")
    rd = tmp_path / "run"
    _run_folder(rd)
    assert run.main([str(rd), "--witness", "--max-checks", "1"]) == 0
    assert run.main([str(rd), "--witness", "--max-checks", "2"]) == 0
    rec = json.loads((rd / "resumes.jsonl").read_text())
    assert rec["learning_rate"]["start"] == 3e-4 != rec["learning_rate"]["restored"]
    assert rec["learning_rate"]["reset_to_start_test"] == "exercised"


def test_6_8_reports_the_distinct_rates(tmp_path):
    from vespasian.league import loop

    assert loop.rates_seen(tmp_path) is None
    (tmp_path / "trainer").mkdir()
    (tmp_path / "trainer" / "metrics.jsonl").write_text("".join(json.dumps({"update": i, "lr": x}) + "\n" for i, x in
                                                                 enumerate((3e-4, 2e-4, 3e-4, 2e-4))) + '{"cut')
    assert loop.rates_seen(tmp_path) == {"updates": 4, "distinct": 2, "rates": [2e-4, 3e-4]}
