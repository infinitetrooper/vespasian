"""A development run whose training games are V3's, in Rust (speed.rust_game_threads; docs/battles.md, "In a training run"). Written
before the code. Whole games are compared with Showdown in tests/battles; here the trainer is: the learner reads the same samples, game
by game, whichever side plays the games."""
from __future__ import annotations

import gzip
import hashlib
import json
from types import SimpleNamespace

import numpy as np
import pytest
import torch

from tests.v2.test_league_mix import PACK, PROFILE, SEED, v2_config, v2_settings
from vespasian import models
from vespasian.bridge import server
from vespasian.league import model_api, play, schedule, trainer5, versions
from vespasian.model.sampling import TRIM_RATIO, fixed_distributions, full_probs, trimmed
from vespasian.model5 import pack
from vespasian.ops import disk, launch, run, runcfg
from vespasian.rsbattles.build import LIBRARY, build_hash
from vespasian.rsenc.build import ROOT
from vespasian.selfplay.actor import Actor
from vespasian.selfplay.learner import raw_samples5, rollout5_from_raw, samples5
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


def test_the_configuration_names_the_build_that_plays():
    """So that its hash covers it. A run without games in Rust says nothing about them."""
    cfg = models.render(with_speed(rust_game_threads=1), run_seed=1, k_updates=2, dev=True)
    assert cfg["battles_build_hash"] == build_hash()
    run.check_settings(cfg)
    with pytest.raises(run.Refused, match="battles_build_hash"):
        run.check_settings({**cfg, "battles_build_hash": "0" * 64})
    plain = models.render(with_speed(), run_seed=1, k_updates=2, dev=True)
    assert not set(runcfg.RUST_BUILDS) & set(plain)
    with pytest.raises(run.Refused, match="uses no such library"):
        run.check_settings({**plain, "battles_build_hash": build_hash()})


def test_nothing_is_kept_for_every_game(tmp_path, scripted):
    """A run has 100 million of them, and may not restart in days."""
    kept = played(tmp_path, 240, 2, in_flight=16)["kept"]
    assert kept and not {k: n for k, n in kept.items() if n > 60}


# ------------------------------------------------------------------------------------------------ the same training data
def scripted_answers(self, groups, more=None):
    """Stands in for the models: the choice and the win chance depend on the game, the side and how many it was asked before, so both sides play the same games."""
    for rows in groups.values():
        width = max(int(r[1]["n"]) for r in rows)
        mask, logits, value = torch.zeros(len(rows), width, dtype=torch.bool), torch.full((len(rows), width), -float("inf")), torch.zeros(len(rows))
        for j, (_, m, G, _, _) in enumerate(rows):
            seen = G.meta.setdefault("asked", {"p1": 0, "p2": 0})      # (a worker counts q over all its games)
            seen[m["s"]] += 1
            h = int.from_bytes(hashlib.sha256(f"{G.g} {m['s']} {seen[m['s']]}".encode()).digest()[:6], "little")
            n = int(m["n"])
            mask[j, :n], logits[j, :n], value[j] = True, -60.0, (h >> 20) % 1000 / 1000    # (no draw gets a chance of e^-60)
            logits[j, h % n] = 0.0
        yield rows, mask, logits, value


def played(folder, games: int, threads: int | None, in_flight: int = 32, lockstep: bool = False, **more) -> dict:
    """The first `games` training games of a run: every ring record, the counters, and the full logs."""
    tr = trainer5.Trainer5(folder, SEED, model_config=model_api.tiny_config(), pool=PACK, max_in_flight=in_flight, device="cpu",
                           lockstep=lockstep, ppo=PPOConfig(lr=3e-4, entropy_coef=0.01, batch_size=8192, gae_lambda=0.95),
                           sheets={"closed_share": 0.5}, profile=PROFILE, opponent_mix={"past_share": 0.5}, rust_game_threads=threads, **more)
    try:
        versions.save_version(folder / "V0.pt", tr.model, version=0, training_step=0, optimizer_state=tr.snapshot()["optimizer"])
        tr.add_opponent(0, folder / "V0.pt")
        records, sizes = [], []
        tr.ring.put = lambda payload, n, wait: records.append(bytes(payload))
        tr.resume()
        names, end = [], tr.program.on_end
        if threads is None:
            tr.program.audit = names
        else:
            tr.program.on_end = lambda G, msg: (names.extend((G.g, r[0]) for r in msg.get("records", ())), end(G, msg))
        issue = tr.program.next_game
        tr.program.next_game = lambda: issue() if tr.game_no < games else None
        batch = type(tr.actor).__call__
        policy = tr.srv.batch_policy
        tr.srv.batch_policy = lambda msgs, *names: (sizes.append(len(msgs)), batch(policy, msgs, *names))[1]
        while tr.games + tr.discarded < games:
            tr.srv.pump(0.005)
            assert len(tr.program.in_flight) <= in_flight
        live = tr.live_settings()
        kept = {f"{type(o).__name__}.{k}": len(v) for o in (tr, tr.program, tr.actor, tr.mix) for k, v in vars(o).items() if isinstance(v, (list, dict, set))}
        tr.pause()
        st = tr.state()
    finally:
        tr.close()
    assert len(names) == len(records) and len({x[:2] for x in names}) == len(names)
    logs = {p.name: json.loads(p.read_text()) for p in (folder / "gamelogs" / "train").glob("*.log")}
    return {"records": {x[:2]: r for x, r in zip(names, records)}, "sizes": sizes, "live": live, "logs": logs, "kept": kept,
            "counts": {k: st[k] for k in ("games", "discarded", "draws", "capped", "decisions", "feed_counts", "trajectories_by_kind",
                                          "games_by_sheets", "mix_games", "schedule_seeds_in_training", "training_seeds_checked")},
            "past": sorted(map(tuple, st["mix"]["versions"]))}


@pytest.fixture
def scripted(monkeypatch):
    monkeypatch.setenv("VESPASIAN_CALC_VERIFY", "1")
    monkeypatch.setattr(Actor, "_answers", scripted_answers)
    monkeypatch.setattr(disk, "keep_full_log", lambda seed, i: i % 8 == 0)


def plain(record) -> list:
    """What the learner reads of a record, in a form that compares."""
    return [(bytes(block), n, {k: (v.dtype.str, v.shape, v.tobytes()) for k, v in pack._expand(opp).items()}, *rest) for block, n, opp, *rest in raw_samples5(record)]


@built
def test_the_learner_reads_the_same_from_both_sides(tmp_path, scripted):
    a = played(tmp_path / "node", 60, None)
    b = played(tmp_path / "rust", 60, 2)
    assert a["records"].keys() == b["records"].keys() and len(a["records"]) > 80
    assert [k for k in a["records"] if plain(a["records"][k]) != plain(b["records"][k])] == []
    assert all(r[:4] == pack.FLAT for r in b["records"].values())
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


@built
def test_a_game_the_model_failed_in_is_not_learned_from(tmp_path, scripted, monkeypatch):
    def failing(self, groups, more=None):
        for rows, mask, logits, value in scripted_answers(self, groups, more):
            for j, r in enumerate(rows):
                if r[2].g.endswith("3") and r[2].meta["asked"][r[1]["s"]] == 2:
                    value[j] = float("nan")
            yield rows, mask, logits, value

    monkeypatch.setattr(Actor, "_answers", failing)
    a = played(tmp_path / "rust", 20, 1)
    assert a["counts"]["games"] == 20 and {g for g, _ in a["records"]} == {f"lt{i}" for i in range(20)} - {"lt3", "lt13"}
    assert sum(a["counts"]["feed_counts"].values()) == 18


# ------------------------------------------------------------------------------------------------ ending decided games
def test_ending_decided_games_is_a_setting():
    cfg = models.render(with_speed(rust_game_threads=1, end_decided=0.95), run_seed=1, k_updates=2, dev=True)
    assert run.trainer_options(cfg)["end_decided"] == 0.95
    real = models.load(run.ROOT / "models/md-v3.json")
    real["speed"]["end_decided"] = 0.95
    real = models.render(real, run_seed=1, k_updates=2, dev=False)
    assert run.trainer_options(real)["end_decided"] == 0.95
    run.check_early_ending(real, 10_000_000)
    for check in (lambda: run.check_early_ending(real, 9_999_999), lambda: launch._settings(real, run.ROOT)):
        with pytest.raises((run.Refused, launch.Refused), match="until it has 10,000,000 training games"):
            check()
    run.check_early_ending(cfg, 0)                                      # a development run may, for tests
    assert "end_decided" not in run.trainer_options(models.render(with_speed(rust_game_threads=1), run_seed=1, k_updates=2, dev=True))
    with pytest.raises(models.SettingsError, match="speed.end_decided"):
        models.check(with_speed(end_decided=0.95))
    for bad in (0.5, 1, True, "0.95"):
        with pytest.raises(models.SettingsError, match="speed.end_decided"):
            models.check(with_speed(rust_game_threads=1, end_decided=bad))


def lopsided(decided: float, games: int = 60, from_round: int = 7, record: bool = False, values=(0.97, 0.02)) -> tuple:
    """Games with scripted answers, both sides learning. From `from_round` on p1 gives itself values[0] and p2 values[1], before that both 0.5.
    `values` can also be a function of the game, the side, and the round.
    -> ({game: (end frame, {side: samples})}, {(game, side, round): (kind, value)})."""
    from tests.battles.test_battles import specs
    from vespasian.rsbattles.pool import ANSWER, Pool

    teams = [t["packed"] for t in json.loads(gzip.decompress((ROOT / PACK.removeprefix("pack:")).read_bytes()))["teams"][:40]]
    new = specs(teams, games, record=record, learn=(True, True), lam=0.95, decided=decided)
    pool, ends, asked, answers, numbers = Pool(threads=2), {}, {}, np.empty(0, ANSWER), None
    while new or len(answers):
        batch, new = pool.step(answers, new, numbers), []
        for e in batch.ends:
            ends[int(e["g"])] = e, {side: raw_samples5(bytes(r)) for side, _, r in e["records"]}
        answers, numbers = np.empty(len(batch), ANSWER), np.empty((len(batch), 3))
        for i, (g, _, _, rq, q, n, side, kind, _) in enumerate(batch.rows.tolist()):
            v = values(g, side, rq) if callable(values) else values[side] if rq >= from_round else 0.5
            asked[g, side, rq] = kind, v
            answers[i], numbers[i] = (g, q, (g * 31 + rq * 17 + side * 5) % n), (-1.0, v, 0.1)
    pool.close()
    return ends, asked


@built
def test_a_decided_game_ends_with_the_estimates_as_its_result():
    full, _ = lopsided(0)
    cut, asked = lopsided(0.95)
    ended = [g for g, (e, _) in cut.items() if e["reason"] == "decided"]
    long = [g for g, (e, _) in full.items() if g in ended or cut[g][0] == e]
    assert len(full) == len(cut) == len(long) == 60 and len(ended) > 25        # every other game is the same one
    for g in ended:
        end, sides = cut[g]
        assert end["result"]["winner"] == "p1" and not end["result"]["draw"]
        last = max(rq for h, _, rq in asked if h == g)
        assert all(asked[g, s, last][0] == 0 for s in (0, 1)) and last >= 7      # both were asked for a move at that moment
        for side, result in (("p1", 0.97), ("p2", 0.02)):
            got, whole = sides[side], full[g][1][side]
            assert 0 < len(got) < len(whole)
            assert [(bytes(x[0]), x[1], x[3], x[4], x[5]) for x in got] == [(bytes(x[0]), x[1], x[3], x[4], x[5]) for x in whole[:len(got)]]
            assert got[-1][7] == pytest.approx(result, abs=1e-6)               # the last played choice led to a position worth `result`
            assert len(got) == sum(1 for h, s, rq in asked if h == g and s == (side == "p2") and rq < last)


@built
def test_what_does_not_end_early():
    everything, asked = lopsided(0.95, games=400, from_round=2, record=False)
    rest = [g for g, (e, _) in everything.items() if e["reason"] != "decided"]
    assert 50 <= len(rest) <= 115                                                # one in 5 is played out
    assert all(e["reason"] in ("win", "tie") for e, _ in lopsided(0.95, record=True)[0].values())
    assert all(e["reason"] in ("win", "tie") for e, _ in lopsided(0.95, values=(0.97, 0.06))[0].values())     # only one side is sure
    assert all(e["reason"] in ("win", "tie") for e, _ in lopsided(0.95, values=(0.97, 0.97))[0].values())     # both think they win


@built
def test_an_estimate_of_an_earlier_moment_does_not_end_a_game():
    # p2 always says it loses. p1 says it wins only on turns where p2 has a single choice and is not asked, so the two never agree at one moment.
    _, asked = lopsided(0, games=300)
    alone = {(g, rq) for (g, side, rq), (kind, _) in asked.items() if side == 0 and kind == 0 and (g, 1, rq) not in asked}
    assert len(alone) > 20
    ends, _ = lopsided(0.95, games=300, values=lambda g, side, rq: 0.02 if side else 0.97 if (g, rq) in alone else 0.5)
    assert not [g for g, (e, _) in ends.items() if e["reason"] == "decided"]


@built
def test_a_trainer_learns_from_decided_games(tmp_path, scripted, monkeypatch):
    def sure(self, groups, more=None):
        for rows, mask, logits, value in scripted_answers(self, groups, more):
            for j, r in enumerate(rows):
                value[j] = 0.98 if r[1]["s"] == "p1" else 0.01
            yield rows, mask, logits, value

    monkeypatch.setattr(Actor, "_answers", sure)
    a = played(tmp_path / "rust", 40, 1, end_decided=0.95)
    assert a["counts"]["games"] == 40 and a["counts"]["discarded"] == 0 and a["live"]["rust_games"]["end_decided"] == 0.95
    assert sum(a["counts"]["feed_counts"].values()) == 40


# ------------------------------------------------------------------------------------------------ drawing, and reading a record
@built
def test_a_draw_follows_the_models_chances():
    from vespasian.rsbattles.pool import draw

    probs = fixed_distributions()
    width, many = max(len(p) for p in probs), 20_000
    scores = torch.full((len(probs), width), 1e9)                     # (what lies past a row's choices is never read)
    for row, p in zip(scores, probs):
        row[:len(p)] = p.log().float() + 3
    counts, u = np.array([len(p) for p in probs]), (np.arange(many) + 0.5) / many
    for trim in (0.0, TRIM_RATIO):
        for i, n in enumerate(counts):
            full = full_probs(scores[i, :n])
            want = trimmed(full) if trim else full
            choices, numbers = draw(scores[i:i + 1].repeat(many, 1).numpy(), np.full(many, 0.25), np.full(many, n), u, np.full(many, trim))
            got = np.bincount(choices, minlength=n) / many            # evenly spaced draws: each share is right to one draw
            assert np.abs(got - want.numpy()).max() <= 1.01 / many and not got[want.numpy() == 0].any()
            np.testing.assert_allclose(numbers[:, 0], full.log().numpy()[choices], rtol=1e-12)
            np.testing.assert_allclose(numbers[:, 2], float(-torch.xlogy(full, full).sum()), rtol=1e-12)
            assert (numbers[:, 1] == 0.25).all()


@built
def test_a_draw_without_finite_scores_says_so():
    from vespasian.rsbattles.pool import draw

    scores = np.zeros((4, 3), np.float32)
    scores[0, 1], scores[1, 0], scores[3, 2] = np.nan, -np.inf, np.nan
    choices, numbers = draw(scores, [0.5, 0.5, np.inf, 0.5], [2, 3, 3, 2], [0.99, 0.0, 0.5, 0.0], [0, 0, 0, 0])
    assert choices.tolist() == [1, 0, 1, 0] and np.isnan(numbers).all(1).tolist() == [True, True, True, False]
    for bad in ([0, 1, 1, 1], [4, 1, 1, 1], [1, 1]):
        with pytest.raises(ValueError):
            draw(scores, np.zeros(4), bad, np.zeros(4), np.zeros(4))


@built
def test_a_damaged_record_is_refused(tmp_path, scripted):
    record = max(played(tmp_path / "rust", 4, 1)["records"].values(), key=len)
    assert len(pack.read_flat(record)) > 3
    n = int.from_bytes(record[12:16], "little")
    for bad in (record[:-1], record + b"x", record[:20], b"VTR2" + record[4:], record[:4] + bytes(4) + record[8:],
                record[:16] + n.to_bytes(4, "little") + record[20:], record[:32] + b"\x00\x00\xc0\x7f" + record[36:]):
        with pytest.raises(pack.PackError):
            pack.read_flat(bad)


@built
def test_the_batch_made_in_rust_is_the_one_made_in_python(tmp_path, scripted):
    """Tensor for tensor, whichever step a batch starts and ends at, with and without labels and team preview."""
    from tests.phase5.test_fastbatch5 import same

    records = list(played(tmp_path / "rust", 30, 1)["records"].values())
    old, new = ([x for r in records for x in read(r)] for read in (raw_samples5, samples5))
    assert len(old) == len(new) > 300 and {len(x) for x in new} == {2}
    for a, b in ((0, len(old)), (3, 100), (len(old) - 1, len(old)), (50, 51)):
        same(rollout5_from_raw(old[a:b]), rollout5_from_raw(new[a:b]))
    for bad in (records[0][:-1], records[0] + b"x", records[0][:32] + b"\x00\x00\xc0\x7f" + records[0][36:],
                records[0].replace(b"V4EN", b"XXXX", 1)):
        said = []
        for read in (raw_samples5, samples5):
            with pytest.raises(ValueError) as e:
                rollout5_from_raw(read(bad))
            said.append((e.type, str(e.value)))
        assert said[0] == said[1]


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
    lines = [json.loads(x) for x in (rd / "trainer" / "waits.jsonl").read_text().splitlines()]
    assert [r["update"] for r in lines] == [1, 2] and all(r["games"] > 0 and r["learning"] > 0 and r["playing"] > 0 and r["decisions"] >= r["calls"] > 0 for r in lines)
    assert all(abs(r["wall"] - sum(r[k] for k in ("choosing", "joining", "waits_games", "waits_teams", "waits_learner"))) < 0.01 and r["joining"] >= 0
               for r in lines)
    st = json.loads((rd / "league.json").read_text())["trainer"]
    assert st["updates"] == 2 and st["games"] > 30 and st["discarded"] == 0 and min(st["games_by_sheets"].values()) > 5
    assert not any("trainer-workers" in x for x in trained)
    record = json.loads((rd / "start-record.json").read_text())
    assert record["equal"] is False and record["mismatches"] == ["workers"]       # it says that no Node worker played


# ------------------------------------------------------------------------------------------------ self-test games
def self_test(b, inputs, threads, games: int = 40) -> dict:
    a = model_api.build(model_api.tiny_config(), seed=1)
    sched = schedule.schedule(SEED, "gate", 1, pairs=games // 2)
    return play.play_games(a, b, sched, max_in_flight=16, pool=PACK, device="cpu", record=True, inputs=inputs, rust_threads=threads,
                           rules=lambda g: ("open", "closed")[g["pair"] % 2])


@built
def test_self_test_games_between_two_models_are_the_same_in_rust(monkeypatch):
    monkeypatch.setenv("VESPASIAN_CALC_VERIFY", "1")
    b, inputs = model_api.build(model_api.tiny_config(), seed=2), {"A": PROFILE, "B": PROFILE}
    node = self_test(b, inputs, None)
    monkeypatch.setattr(server, "BridgeServer", None)
    rust = self_test(b, inputs, 2)
    for r in (node, rust):
        assert len({x["replay"].pop("gameId") for x in r["games"]}) == 40      # (the workers' own order)
    assert rust["games"] == node["games"] and rust["scores"] == node["scores"]
    assert rust["decisions"] == node["decisions"] and rust["one_pass_share"] == node["one_pass_share"] == 1.0
    assert all(g["teams_ok"] for g in rust["games"]) and {g["rules"] for g in rust["games"]} == {"open", "closed"}


@built
def test_games_against_a_bot_or_other_inputs_stay_with_the_workers(monkeypatch):
    class Asked(Exception):
        pass

    def refuse(*a, **k):
        raise Asked

    monkeypatch.setattr(server, "BridgeServer", refuse)
    with pytest.raises(Asked):
        self_test("random", {"A": PROFILE}, 2)
    with pytest.raises(Asked):
        self_test(model_api.build(model_api.tiny_config(), seed=2), {"A": PROFILE, "B": {**PROFILE, "name": "other"}}, 2)


def test_a_run_with_training_games_in_rust_plays_its_self_tests_there_too():
    for speed, threads in (({"rust_game_threads": 2}, run.SELF_TEST_THREADS), ({}, None)):
        me = SimpleNamespace(cfg=models.render(with_speed(**speed), run_seed=1, k_updates=2, dev=True), opts={})
        player = run.Run._build_player(me)
        assert getattr(player, "keywords", {}).get("rust_threads") == threads
