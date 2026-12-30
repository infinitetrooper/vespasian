"""The trainer's optional settings, made for V3 (docs/decisions.md, "V3's trainer: settings only"): one pass, larger steps, a
steady rate, the opponent mix, games in flight, and the rating stop rule. Without them everything is as MD V2 has it.
"""
from __future__ import annotations

import copy
import json
import selectors
import socket
from pathlib import Path

import pytest
import torch

from tests.phase5.test_adaptive_lr5 import _cfg, _pair, _rollout
from tests.v2.test_league_mix import Player, config, v2_config, v2_settings
from vespasian import models
from vespasian.league import loop, mix, rating, trainer5
from vespasian.league.scripted import ScriptedTrainer
from vespasian.ops import run, runcfg
from vespasian.train import ppo

ROOT = Path(__file__).resolve().parents[2]
NEW = {"ppo.passes": 1, "ppo.keep": 0.5, "ppo.minibatch": 1024, "ppo.accumulate": 2, "opponent_mix.floor": 0.01, "opponent_mix.half_life": 200,
       "opponent_mix.redraw_every": 1000, "opponent_mix.power": 8, "ppo.entropy_schedule": [[1000, 0.03], [4000, 0.01]],
       "speed.games_in_flight": 2048,
       "gate.min_gain": {"points": 20, "doublings": 2, "first_games": 1000, "checks": 5}}


def put(d, key, value):
    *path, last = key.split(".")
    for k in path:
        d = d[k]
    d[last] = value


# ------------------------------------------------------------------------------------------------ MD V2 is untouched
def test_md_v2s_settings_still_give_the_running_models_configuration(monkeypatch):
    want = json.loads((ROOT / "config" / "md-v2-run-config.json").read_text())["config"]
    # MD V2 is locked on its own calculator and encoder (its pinned copy); a configuration made here names this checkout's
    own = {k: want[k] for k in runcfg.live_builds(ROOT)}
    monkeypatch.setattr(runcfg, "live_builds", lambda root: own)
    got = models.render(models.load(ROOT / "models" / "md-v2.json"), run_seed=want["run_seed"], k_updates=want["k_updates"])
    assert got == want
    stored = json.loads((ROOT / "config" / "md-v2-run-config.hash.json").read_text())
    assert runcfg.config_hash(got, ROOT) == stored["config_hash"]
    kw = run.trainer_options(want)
    assert (kw["max_in_flight"], kw["ppo"].passes, kw["ppo"].accumulate) == (256, 2, 1)


def test_the_mix_and_its_saved_state_are_as_before_with_md_v2s_block():
    a, b = mix.OpponentMix(3), mix.OpponentMix(3, past_share=0.2, weighting="struggle", max_loaded=4)
    for m in (a, b):
        for v in range(7):
            m.add_version(v)
        for i in range(2_000):
            g = m.next_game()["opponent"]
            if g != "self":
                m.record(g, float(i % 3 == 0))
    assert a.to_json() == b.to_json() and set(a.to_json()) == {
        "seed", "weighting", "past_share", "max_loaded", "redraw_every", "versions", "i", "past_games", "since_draw", "set_draws",
        "loaded", "pending"}
    assert all(type(n) is int for _, _, n in a.to_json()["versions"])


# ------------------------------------------------------------------------------------------------ settings reach the code
def test_every_new_setting_reaches_the_trainer_and_the_loop():
    s = v2_settings()
    for k, v in NEW.items():
        put(s, k, v)
    put(s, "opponent_mix.past_share", 0.5)
    s["ppo"].update(entropy_coef=0.03, lr_schedule="fixed", lr=1e-4, target_kl=None, lr_min=None, lr_max=None, batch_size=16384)
    del s["speed"]["actor_device"]
    cfg = models.render(s, run_seed=1, k_updates=2, dev=True)
    kw = run.trainer_options(cfg)
    assert (kw["ppo"].passes, kw["ppo"].accumulate, kw["ppo"].batch_size, kw["ppo"].lr_schedule) == (1, 2, 16384, "fixed")
    assert kw["ppo"].keep == 0.5
    assert kw["opponent_mix"] == {"past_share": 0.5, "weighting": "struggle", "max_loaded": 4, "floor": 0.01, "half_life": 200,
                                  "redraw_every": 1000, "power": 8}
    assert kw["ppo"].entropy_schedule == ((1000, 0.03), (4000, 0.01))
    assert kw["max_in_flight"] == 2048 and "actor_device" not in kw                       # the learner's GPU chooses the moves
    assert run.max_in_flight_of(cfg) != 2048                                              # self-tests play as they did
    assert run.league_options(cfg)["min_gain"] == NEW["gate.min_gain"] and "min_gain" not in cfg["gate"]


@pytest.mark.parametrize("key, value", [
    ("ppo.keep", 0.2), ("ppo.minibatch", 2048), ("ppo.keep", 1.5), ("ppo.passes", 3), ("ppo.passes", 0), ("ppo.passes", True), ("ppo.accumulate", 0), ("opponent_mix.floor", 0),
    ("opponent_mix.half_life", 0), ("opponent_mix.power", 0), ("opponent_mix.power", 17), ("ppo.entropy_schedule", []),
    ("ppo.entropy_schedule", [[5, 0.01], [5, 0.02]]), ("ppo.entropy_schedule", [[5, 0]]), ("ppo.entropy_schedule", [[5]]), ("ppo.entropy_schedule", [[5, "0.01"]]), ("opponent_mix.redraw_every", 0), ("opponent_mix.weighting", "hardest"),
    ("opponent_mix.past_share", 1.5), ("speed.games_in_flight", 0), ("gate.min_gain.points", 0), ("gate.min_gain.checks", 0)])
def test_a_bad_value_is_refused_by_its_name(key, value):
    s = v2_settings()
    put(s, "gate.min_gain", dict(NEW["gate.min_gain"]))
    put(s, key, value)
    with pytest.raises(models.SettingsError, match=key):
        models.check(s)


def test_a_run_configuration_with_a_mix_the_code_refuses_is_refused():
    for bad in ({"past_share": 1.5}, {"past_share": 0.5, "floor": 0}, {"past_share": 0.5, "nonsense": 1}, None):
        with pytest.raises(runcfg.ConfigError, match="opponent_mix"):
            runcfg.validate(runcfg.template(run_seed=1, opponent_mix=bad))


def test_games_in_flight_come_from_the_settings_only():
    cfg = v2_config()
    cfg["trainer"]["games_in_flight"] = 4096
    with pytest.raises(runcfg.ConfigError, match="trainer.games_in_flight"):
        runcfg.validate(cfg)


def test_a_batch_is_whole_steps():
    s = v2_settings()
    put(s, "ppo.accumulate", 3)                                   # 8,192 rows are not whole steps of 1,536
    with pytest.raises(ValueError, match="accumulate 3 needs a batch_size"):
        runcfg.ppo_config(v2_config(ppo=s["ppo"])["ppo"])


def test_the_ring_has_room_for_every_game_in_flight_at_a_pause():
    assert trainer5.ring_bytes(8192, 256) == int(2.5 * 8192 * 24_000)                     # MD V2's
    assert trainer5.ring_bytes(16384, 4096) >= (16384 + 18.9 * 4096) * 24_000


def test_more_games_mean_more_reads_of_a_worker_before_a_batch(monkeypatch):
    """What one pump leaves in a socket is missing from its batch. MD V2's 32 games a worker keep the one read they had."""
    from vespasian.bridge import server
    from vespasian.bridge.protocol import encode
    from vespasian.config import FROZEN

    monkeypatch.setattr(server, "READ_BYTES", 1000)
    for games, reads in ((32, 1), (64, 1), (256, 4), (4096, 64)):
        srv = server.BridgeServer({k: FROZEN[k] for k in ("workers", "transport", "operating_point", "format_id")}, mode="match", batch_policy=list, scheduler=object(), games_per_worker=games)
        ours, theirs = socket.socketpair()
        got = []
        monkeypatch.setattr(srv, "_handle", lambda conn, m: got.append(m))
        try:
            ours.setblocking(False)
            conn = server._Conn(ours)
            frame = encode({"t": "x", "pad": "." * (1000 - len(encode({"t": "x", "pad": ""})))})
            theirs.sendall(frame * 10)
            srv.sel = selectors.DefaultSelector()
            srv.sel.register(ours, selectors.EVENT_READ, conn)
            monkeypatch.setattr(srv, "_supervise", lambda: None)
            srv.pump(0)
            assert (srv.reads, len(got)) == (reads, min(reads, 10))
        finally:
            srv.sel.close()
            ours.close()
            theirs.close()


# ------------------------------------------------------------------------------------------------ one pass
def test_one_pass_is_the_first_half_of_two(monkeypatch):
    """Both trainers, and with the look-ahead's targets: the numbers of pass 1 and no NaN for the pass that is not there."""
    a, b, ref, fast = _pair(_cfg(passes=1))
    a2, _, two, _ = _pair(_cfg())
    calls = []
    monkeypatch.setattr(two.opt, "step", lambda f=two.opt.step: (f(), calls.append(copy.deepcopy(a2.state_dict()))))
    ro = _rollout(2048, 7)
    x, y, z = (t.update(copy.deepcopy(ro)) for t in (ref, fast, two))
    assert (x["passes"], x["minibatches"], z["minibatches"]) == (1, 4, 8) and x.keys() == y.keys()
    for k, v in x.items():
        assert y[k] == (pytest.approx(v, rel=1e-4, abs=1e-6) if isinstance(v, (int, float)) else v), k
    assert all(torch.equal(p, calls[3][k]) for k, p in a.state_dict().items())
    assert x["pred_acc"] == x["pred_acc_first_pass"] == z["pred_acc_first_pass"]
    assert all(float((p - q).abs().max()) <= 1e-6 for p, q in zip(a.parameters(), b.parameters()))
    ro.la = (torch.zeros(2048, 4, dtype=torch.long) - 1, torch.zeros(2048, 4))
    ro.la[0][::2, 0], ro.la[1][::2, 0] = 0, 1.0
    for t in (ref, fast):
        la = t.update(copy.deepcopy(ro))["la"]
        assert la["loss"] == la["loss"] and la["loss_second"] is None


# ------------------------------------------------------------------------------------------------ past versions
def test_half_the_games_go_to_past_versions():
    m = mix.OpponentMix(1, past_share=0.5)
    m.add_version(0)
    got = [m.next_game()["opponent"] for _ in range(1000)]
    assert got.count(0) == 500


def test_with_a_half_life_a_version_that_beats_the_learner_again_is_seen_soon():
    long, short = mix.OpponentMix(1), mix.OpponentMix(1, half_life=200)
    for m in (long, short):
        m.add_version(0)
        for i in range(20_000):
            m.record(0, float(i % 10 > 0))
        for i in range(400):
            m.record(0, float(i % 10 > 5))
    assert long.win_rate(0) > 0.88 and long.weights()[0] == mix.FLOOR
    assert short.win_rate(0) < 0.55 and short.weights()[0] > 0.2
    back = mix.OpponentMix.from_json(json.loads(json.dumps(short.to_json())))
    assert back.to_json() == short.to_json() and back.half_life == 200


def test_a_low_floor_sends_the_games_to_the_versions_that_still_win():
    share = {}
    for floor in (mix.FLOOR, 0.001):
        m = mix.OpponentMix(1, past_share=1, floor=floor, redraw_every=20)
        for v in range(50):
            m.add_version(v)
            m.stats[v] = [50.0, 100] if v >= 47 else [98.0, 100]
        got = [m.next_game()["opponent"] for _ in range(5_000)]
        share[floor] = sum(v >= 47 for v in got) / len(got)
    assert share[mix.FLOOR] < 0.5 < 0.75 < share[0.001]


def test_the_power_leans_to_the_harder_ones_around_an_even_game():
    rates = {0: 0.3, 1: 0.5, 2: 0.6, 3: 0.75}
    weights = {}
    for power in (1, 2, 8):
        m = mix.OpponentMix(1, power=power, floor=0.0025)
        for v, r in rates.items():
            m.add_version(v)
            m.stats[v] = [r * 10_000 - 1, 9_998]                                         # win_rate(v) is exactly r
        weights[power] = m.weights()
        assert weights[power][1] == pytest.approx(0.25)                                  # so the floor means the same at every power
        assert mix.OpponentMix.from_json(json.loads(json.dumps(m.to_json()))).power == power
    assert weights[2] == {v: (1 - m.win_rate(v)) ** 2 for v in rates}                    # today's rule, to the last bit
    assert weights[8][2] == pytest.approx(0.25 * 0.8 ** 8) and weights[8][3] == 0.0025 and weights[8][0] > weights[2][0]
    assert "power" not in mix.OpponentMix(1).to_json()


# ------------------------------------------------------------------------------------------------ exploration over the run
SCHEDULE = [[2048, 0.03], [8192, 0.01]]


def test_the_entropy_schedule_is_flat_then_falls_evenly_then_flat():
    c = _cfg(entropy_coef=0.03, entropy_schedule=SCHEDULE)
    assert [ppo.entropy_at(c, d) for d in (0, 2048, 8192, 10 ** 9)] == [0.03, 0.03, 0.01, 0.01]
    assert ppo.entropy_at(c, 4096) == pytest.approx((0.03 * 0.01) ** 0.5)                # halfway in doublings
    assert ppo.entropy_at(_cfg(), 5000) == 0.01
    with pytest.raises(ValueError, match="entropy_coef"):                                # one of two numbers would be ignored
        _cfg(entropy_coef=0.02, entropy_schedule=SCHEDULE)


@pytest.mark.parametrize("which", [0, 1])
def test_an_update_learns_with_the_schedules_value_and_a_saved_state_goes_on_with_it(which):
    """The third update of 1,024 stands at 2,048 decisions, the sixth at 5,120: the same weights as with that fixed value."""
    planned = _cfg(entropy_coef=0.03, entropy_schedule=SCHEDULE)
    for updates in (2, 5):
        value = ppo.entropy_at(planned, updates * 1024)
        got = []
        for cfg in (planned, _cfg(entropy_coef=value), _cfg(entropy_coef=0.5)):
            tr = _pair(cfg)[2 + which]
            tr.load_shuffle_state({**tr.shuffle_state(), "updates": updates})
            assert tr.entropy_coef == ppo.entropy_at(cfg, updates * 1024)
            tr.update(_rollout(1024, 7), measure_share=True)
            got.append(torch.cat([p.detach().reshape(-1) for p in tr.params]))
        assert torch.equal(got[0], got[1]) and not torch.equal(got[0], got[2])


def test_changed_settings_hold_after_a_restart():
    m = mix.OpponentMix(1, half_life=50)
    for v in range(6):
        m.add_version(v)
    while len(m.loaded) < 4:
        m.next_game()
    again = mix.OpponentMix.from_json(m.to_json(), past_share=0.5, max_loaded=2)
    assert (again.past_share, again.max_loaded, again.half_life, again.i) == (0.5, 2, None, m.i)
    again.next_game(), again.next_game()
    assert len(again.loaded) == 2


# ------------------------------------------------------------------------------------------------ the steady rate
def test_a_real_run_may_have_a_steady_rate_but_must_name_it():
    p = {"lr": 1e-4, "entropy_coef": 0.01, "batch_size": 8192, "gae_lambda": 0.95}
    run.check_lr_settings({"dev": False, "ppo": {**p, "lr_schedule": "fixed"}})
    with pytest.raises(run.Refused, match="lr_schedule"):
        run.check_lr_settings({"dev": False, "ppo": p})


def test_a_state_saved_with_another_rate_goes_on_with_the_steady_one(tmp_path):
    first = ScriptedTrainer(seed=1)
    loop.League(tmp_path / "run", config(), first, player=Player(first)).run(checks=1)
    tr = ScriptedTrainer(seed=1)
    before = tr.lr
    said = []
    loop.League(tmp_path / "run", config(fixed_lr=before / 7), tr, player=Player(tr), progress=said.append)
    assert [g["lr"] for g in tr.opt.param_groups] == [before / 7] and any("steady rate" in x for x in said)


def test_a_real_run_refuses_an_entropy_schedule_for_now():
    p = {"lr": 1e-4, "entropy_coef": 0.03, "batch_size": 8192, "gae_lambda": 0.95, "lr_schedule": "fixed", "entropy_schedule": SCHEDULE}
    run.check_lr_settings({"dev": True, "ppo": p})
    with pytest.raises(run.Refused, match="entropy_schedule"):
        run.check_lr_settings({"dev": False, "ppo": p})


# ------------------------------------------------------------------------------------------------ the stop rule
RULE = {"points": 20, "doublings": 2, "first_games": 100, "checks": 3}


def checks_of(curve, every=20, n=200):
    """Check records of a learner whose rating is curve(games); the best is version 0, rated 0."""
    return [{"check": i, "best": 0, "training_games": i * every,
             "vs_best": {"games": 1000, "rate": 1 / (1 + 10 ** (-curve(i * every) / 400))}} for i in range(1, n + 1)]


def test_a_steady_rise_goes_on_and_a_flat_line_stops():
    import math

    def slope(points):
        return checks_of(lambda g: points * math.log2(g))

    up, flat = (rating.gains(slope(p), {0: 0.0}, RULE) for p in (30, 10))
    assert [g["games"] for g in up] == [200, 400, 800, 1600, 3200]
    assert all(g["gain"] == pytest.approx(30, abs=5) for g in up[1:]) and not rating.too_little(up, RULE)
    assert all(g["gain"] == pytest.approx(10, abs=2) for g in flat[1:]) and rating.too_little(flat, RULE)
    assert not rating.too_little(flat[:1], RULE)                                         # one doubling is not two


def test_one_good_doubling_starts_the_count_again():
    found = [{"gain": g} for g in (30, 5, 25, 19.9)]
    assert not rating.too_little(found, RULE) and rating.too_little([*found, {"gain": -3}], RULE)


def test_readings_never_share_a_check():
    few = checks_of(lambda g: 0.0, every=150, n=12)                                      # the first doublings are one check long
    assert [g["check"] for g in rating.gains(few, {0: 0.0}, RULE)] == [6, 11]


def test_checks_from_before_the_rule_are_left_out():
    new = checks_of(lambda g: 0.0)
    old = [{k: v for k, v in c.items() if k != "training_games"} for c in new[:3]]
    assert rating.gains(old + new[3:], {0: 0.0}, RULE) == rating.gains(new[3:], {0: 0.0}, RULE)
    assert rating.gains(old, {0: 0.0}, RULE) == []


def test_the_run_stops_says_why_and_can_go_on(tmp_path):
    rule = {"points": 20, "doublings": 2, "first_games": 2, "checks": 1}
    tr = ScriptedTrainer(seed=1)
    c = config(min_gain=rule, plateau=100)
    lg = loop.League(tmp_path / "run", c, tr, player=Player(tr, gate=dict.fromkeys(range(1, 99), 0.5)))
    assert lg.run(checks=50)["ended_by"] == "rating_gain" and lg.state.checks == 8        # readings at 2, 4 and 8 games
    assert [x["training_games"] for x in lg.checks] == list(range(1, 9)) and lg.checks[-1]["actions"] == ["stop"]
    why = json.loads((tmp_path / "run" / "plateau-summary.json").read_text())["reason"]
    assert why.startswith("rating_gain: the last 2 doublings") and "0 and 0 points" in why
    tr2 = ScriptedTrainer(seed=1)
    lg = loop.League(tmp_path / "run", c, tr2, player=Player(tr2, gate=dict.fromkeys(range(1, 99), 0.5)))
    with pytest.raises(loop.Halted, match="rating_gain"):
        lg.run()
    lg.continue_after_plateau("the owner said so")
    assert lg.run(checks=50)["ended_by"] == "rating_gain" and lg.state.checks == 32       # two new doublings
    tr = ScriptedTrainer(seed=1)
    plain = loop.League(tmp_path / "plain", config(), tr, player=Player(tr))
    plain.run(checks=1)
    assert "training_games" not in plain.checks[0]


def test_the_command_ends_with_an_alert_of_the_rules_name(tmp_path):
    from vespasian.ops import alerts

    tr = ScriptedTrainer(seed=1)
    lg = loop.League(tmp_path / "run", config(min_gain={"points": 20, "doublings": 1, "first_games": 1, "checks": 1}), tr,
                     player=Player(tr, gate=dict.fromkeys(range(1, 30), 0.5)))
    job = object.__new__(run.Run)
    vars(job).update(league=lg, rd=tmp_path / "run", alert_dir=tmp_path / "run" / "alerts", _own_alerts=set(), _alerts_mod=alerts,
                     note=lambda text: None, beat=lambda phase, **kw: None, close=lambda: None,
                     guard=type("G", (), {"check": lambda self, force=False: None})(), _disk_sample=lambda: None)
    assert job.go() == run.EXIT_STOP
    alert, = alerts.read_alerts(job.alert_dir)
    assert alert["kind"] == "rating_gain" and alert["stop"] and "the last 1 doublings" in alert["message"]


# ------------------------------------------------------------------------------------------------ on real games
def test_a_run_with_v3s_settings_on_real_games(tmp_path, monkeypatch):
    """One pass, two minibatches a step, a steady rate, half the games against past versions; stopped and gone on."""
    monkeypatch.setenv("VESPASIAN_CALC_VERIFY", "1")
    cfg = v2_config(pairs=4, dev_run={"batch": 1024, "max_in_flight": 4, "max_checks": 1},
                    opponent_mix={"past_share": 0.5, "weighting": "struggle", "max_loaded": 3, "floor": 0.01, "half_life": 100,
                                  "redraw_every": 200, "power": 8},
                    speed={"games_in_flight": 64, "learner": {"flat_adam": True}},
                    ppo={**v2_settings()["ppo"], "passes": 1, "accumulate": 2, "lr_schedule": "fixed", "lr": 1e-4,
                         "entropy_coef": 0.03, "entropy_schedule": [[512, 0.03], [1024, 0.01]], "target_kl": None, "lr_min": None, "lr_max": None})
    cfg["k_updates"] = 1
    rd = tmp_path / "run"
    runcfg.write(rd / "run-config.json", cfg)
    assert run.main([str(rd)]) == run.EXIT_OK
    cfg["dev_run"]["max_checks"] = 2
    runcfg.write(rd / "run-config.json", cfg)
    assert run.main([str(rd), "--override", "one more check"]) == run.EXIT_OK
    rows = [json.loads(x) for x in (rd / "trainer" / "metrics.jsonl").read_text().splitlines()]
    assert len(rows) == 2 and all((r["passes"], r["samples"], r["lr"], r["lr_change"]) == (1, 1024, 1e-4, "fixed") for r in rows)
    assert not any(r["skipped"] for r in rows)
    assert [r["entropy_coef"] for r in rows] == [0.03, 0.01]                               # the second after a restart
    st = json.loads((rd / "league.json").read_text())["trainer"]
    assert st["entropy_coef"] == 0.01 and st["mix"]["power"] == 8
    assert st["mix_games"]["past"] / st["mix_games"]["all"] == pytest.approx(0.5, abs=0.02)
    assert st["mix"]["half_life"] == 100 and st["feed_counts"]["train_past"] > 0
