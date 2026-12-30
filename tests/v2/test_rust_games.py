"""A development run whose training games are V3's, in Rust (speed.rust_game_threads; docs/battles.md, "In a training run"). Written
before the code. Whole games are compared with Showdown in tests/battles; here the trainer is: what the learner is given, game by game,
is the same bytes whichever side plays the games."""
from __future__ import annotations

import hashlib
import json

import pytest
import torch

from tests.v2.test_league_mix import PACK, PROFILE, SEED, v2_config, v2_settings
from vespasian import models
from vespasian.league import model_api, trainer5, versions
from vespasian.ops import disk, run, runcfg
from vespasian.rsbattles.build import LIBRARY
from vespasian.selfplay.actor import Actor
from vespasian.train.ppo import PPOConfig

built = pytest.mark.skipif(not LIBRARY.exists(), reason="the library of V3's games is not built")


# ------------------------------------------------------------------------------------------------ the setting
def with_speed(**speed) -> dict:
    s = v2_settings()
    s["speed"] = {**s["speed"], **speed}
    return s


def test_the_setting_reaches_the_trainer_and_is_absent_without_it():
    cfg = models.render(with_speed(rust_game_threads=2), run_seed=1, k_updates=2, dev=True)
    assert run.trainer_options(cfg)["rust_game_threads"] == 2
    without = models.render(with_speed(), run_seed=1, k_updates=2, dev=True)
    assert "rust_game_threads" not in run.trainer_options(without) and "rust_game_threads" not in json.dumps(without)
    cfg["trainer"].pop("rust_game_threads")
    with pytest.raises(runcfg.ConfigError, match="trainer.rust_game_threads"):
        runcfg.validate(cfg)
    without["trainer"]["rust_game_threads"] = 2
    with pytest.raises(runcfg.ConfigError, match="trainer.rust_game_threads"):
        runcfg.validate(without)


@pytest.mark.parametrize("value", [0, True, 1.5, "2"])
def test_a_bad_number_of_threads_is_refused(value):
    with pytest.raises(models.SettingsError, match="speed.rust_game_threads"):
        models.check(with_speed(rust_game_threads=value))


def test_inputs_the_rust_games_cannot_make_are_refused():
    s = with_speed(rust_game_threads=1)
    s["sheets"]["closed_facts"] = "neutral"
    with pytest.raises(models.SettingsError, match="speed.rust_game_threads"):
        models.check(s)


def test_a_real_run_refuses_it():
    cfg = models.render(with_speed(rust_game_threads=1), run_seed=1, k_updates=2, dev=True)
    run.check_game_settings(cfg)
    with pytest.raises(run.Refused, match="rust_game_threads"):
        run.check_game_settings({**cfg, "dev": False})


# ------------------------------------------------------------------------------------------------ the same training data
def scripted_answers(self, groups, more=None):
    """Stands in for the models: the choice and the win chance depend on the game, the side and how many it was asked before, so both sides play the same games."""
    for rows in groups.values():
        width = max(int(r[1]["n"]) for r in rows)
        mask, logits, value = torch.zeros(len(rows), width, dtype=torch.bool), torch.full((len(rows), width), -1e4), torch.zeros(len(rows))
        for j, (_, m, G, _, _) in enumerate(rows):
            seen = G.meta.setdefault("asked", {"p1": 0, "p2": 0})      # (a worker counts q over all its games)
            seen[m["s"]] += 1
            h = int.from_bytes(hashlib.sha256(f"{G.g} {m['s']} {seen[m['s']]}".encode()).digest()[:6], "little")
            n = int(m["n"])
            mask[j, :n], logits[j, h % n], value[j] = True, 0.0, (h >> 20) % 1000 / 1000
        yield rows, mask, logits, value


def played(folder, games: int, threads: int | None, in_flight: int = 32, lockstep: bool = False) -> dict:
    """The first `games` training games of a run: every ring record, the counters, and the full logs."""
    tr = trainer5.Trainer5(folder, SEED, model_config=model_api.tiny_config(), pool=PACK, max_in_flight=in_flight, device="cpu",
                           lockstep=lockstep, ppo=PPOConfig(lr=3e-4, entropy_coef=0.01, batch_size=8192, gae_lambda=0.95),
                           sheets={"closed_share": 0.5}, profile=PROFILE, opponent_mix={"past_share": 0.5}, rust_game_threads=threads)
    try:
        versions.save_version(folder / "V0.pt", tr.model, version=0, training_step=0, optimizer_state=tr.snapshot()["optimizer"])
        tr.add_opponent(0, folder / "V0.pt")
        records, sizes = [], []
        tr.ring.put = lambda payload, n, wait: records.append(bytes(payload))
        tr.resume()
        tr.program.audit = names = []
        issue = tr.program.next_game
        tr.program.next_game = lambda: issue() if tr.game_no < games else None
        batch = type(tr.actor).__call__
        policy = tr.srv.batch_policy
        tr.srv.batch_policy = lambda msgs: (sizes.append(len(msgs)), batch(policy, msgs))[1]
        while tr.games + tr.discarded < games:
            tr.srv.pump(0.005)
            assert len(tr.program.in_flight) <= in_flight
        live = tr.live_settings()
        tr.pause()
        st = tr.state()
    finally:
        tr.close()
    assert len(names) == len(records) and len({x[:2] for x in names}) == len(names)
    logs = {p.name: json.loads(p.read_text()) for p in (folder / "gamelogs" / "train").glob("*.log")}
    return {"records": {x[:2]: r for x, r in zip(names, records)}, "sizes": sizes, "live": live, "logs": logs,
            "counts": {k: st[k] for k in ("games", "discarded", "draws", "capped", "decisions", "feed_counts", "trajectories_by_kind",
                                          "games_by_sheets", "mix_games", "schedule_seeds_in_training", "training_seeds_checked")},
            "past": sorted(map(tuple, st["mix"]["versions"]))}


@pytest.fixture
def scripted(monkeypatch):
    monkeypatch.setenv("VESPASIAN_CALC_VERIFY", "1")
    monkeypatch.setattr(Actor, "_answers", scripted_answers)
    monkeypatch.setattr(disk, "keep_full_log", lambda seed, i: i % 8 == 0)


@built
def test_the_learner_gets_the_same_bytes_from_both_sides(tmp_path, scripted):
    a = played(tmp_path / "node", 60, None)
    b = played(tmp_path / "rust", 60, 2)
    assert a["records"].keys() == b["records"].keys() and len(a["records"]) > 80
    assert [k for k in a["records"] if a["records"][k] != b["records"][k]] == []
    assert a["counts"] == b["counts"] and a["past"] == b["past"] and a["counts"]["games"] == 60
    assert min(a["counts"]["games_by_sheets"].values()) > 10 and set(a["counts"]["feed_counts"]) == {"train_self", "train_past"}
    assert len(a["logs"]) == 8 and a["logs"] == b["logs"]
    assert "rust_games" not in a["live"] and b["live"]["rust_games"]["threads"] == 2 and len(b["live"]["rust_games"]["build"]) == 64


@built
def test_choosing_beside_the_games_changes_no_game(tmp_path, scripted):
    a = played(tmp_path / "beside", 40, 1)
    b = played(tmp_path / "in-turn", 40, 1, lockstep=True)
    assert a["records"] == b["records"] and a["counts"] == b["counts"]
    # in turn, a batch holds what all 32 games wait for; beside the games, what half of them do
    assert b["sizes"][0] == 64 and a["sizes"][:2] == [32, 32]


# ------------------------------------------------------------------------------------------------ a whole run
@built
def test_a_development_run_learns_from_rust_games_and_goes_on_after_a_stop(tmp_path, monkeypatch):
    monkeypatch.setenv("VESPASIAN_CALC_VERIFY", "1")
    from vespasian.bridge import server

    trained = []
    monkeypatch.setattr(server, "BridgeServer", type("Spy", (server.BridgeServer,), {
        "__init__": lambda self, *a, **kw: (trained.append(str(kw.get("log_dir"))), super(server.BridgeServer, self).__init__(*a, **kw))[1]}))
    cfg = v2_config(pairs=4, dev_run={"batch": 512, "max_in_flight": 4, "max_checks": 1},
                    speed={"games_in_flight": 32, "rust_game_threads": 2, "learner": {"flat_adam": True}})
    cfg["k_updates"] = 1
    rd = tmp_path / "run"
    runcfg.write(rd / "run-config.json", cfg)
    assert run.main([str(rd)]) == run.EXIT_OK
    cfg["dev_run"]["max_checks"] = 2
    runcfg.write(rd / "run-config.json", cfg)
    assert run.main([str(rd), "--override", "one more check"]) == run.EXIT_OK
    rows = [json.loads(x) for x in (rd / "trainer" / "metrics.jsonl").read_text().splitlines()]
    assert len(rows) == 2 and not any(r["skipped"] for r in rows)
    st = json.loads((rd / "league.json").read_text())["trainer"]
    assert st["updates"] == 2 and st["games"] > 30 and st["discarded"] == 0 and min(st["games_by_sheets"].values()) > 5
    assert not any("trainer-workers" in x for x in trained)
    record = json.loads((rd / "start-record.json").read_text())
    assert record["equal"] is False and record["mismatches"] == ["workers"]       # it says that no Node worker played
