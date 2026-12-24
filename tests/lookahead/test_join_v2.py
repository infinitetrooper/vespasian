"""LA7: look-ahead together with MD V2: closed sheets, input profiles and pack teams in matches; advice in a run on both kinds of
sheets, from the settings file; the league's own games stay without it."""
from __future__ import annotations

import json
import subprocess
import sys

import pytest

from vespasian import models
from vespasian.league import benchmark, compare, loop, model_api, play, schedule
from vespasian.lookahead import settings as look_settings
from vespasian.v2 import standin

ROOT = play.ROOT
TINY = "tests/v2/fixtures/tiny-pack"
PACK = f"pack:{TINY}/pack.json.gz"
SEED = 70701


@pytest.fixture(autouse=True)
def verify_mode(monkeypatch):
    monkeypatch.setenv("VESPASIAN_CALC_VERIFY", "1")


def v2_settings(look_ahead=None) -> dict:
    """models/md-v2.json on the tiny pack with the tiny model."""
    s = models.load(ROOT / "models" / "md-v2.json")
    s["pool"]["universe"] = f"{TINY}/universe.json"
    s["teams"]["pack"] = f"{TINY}/pack.json.gz"
    s["odds"] = {"buckets": f"{TINY}/buckets.json.gz", "buckets_sha256": None, "sets": f"{TINY}/sets.json.gz", "sets_sha256": None}
    s["model"]["config"] = "tiny"
    s["gate"].update(pairs=4, eval_pairs=4, rating_pairs=4, round_robin_pairs=0, top_choice=False)
    if look_ahead:
        s["look_ahead"] = look_ahead
    return models.check(models.stamped(s))


@pytest.fixture(scope="module")
def model():
    return model_api.build(model_api.tiny_config(), seed=9)


# ------------------------------------------------------------------------------------------------ matches
@pytest.mark.parametrize("rules", ["open", "closed"])
def test_compare_with_and_without_look_ahead_on_the_pack(tmp_path, rules):
    standin.make(tmp_path / "a.pt", 1)
    f = tmp_path / "md-la.json"
    f.write_text(models.dumps(v2_settings({"play": {"depth": 1, "my_width": 3}})))
    out = tmp_path / "out"
    p = subprocess.run([sys.executable, "-m", "vespasian.league.compare", "--a", str(tmp_path / "a.pt"), "--b", str(tmp_path / "a.pt"),
                        "--settings-a", str(f), "--settings-b", str(f), "--look-ahead-b", "depth=0", "--rules", rules, "--teams", "pack",
                        "--pairs", "2", "--seed", "6", "--in-flight", "4", "--out", str(out)],
                       capture_output=True, text=True, cwd=ROOT, timeout=900)
    assert p.returncode == 0, p.stderr
    assert f"{rules} sheets, look-ahead depth 1 against 0" in p.stdout
    r = json.loads((out / "result.json").read_text())
    assert (r["rules"], r["a"]["depth"], r["b"]["depth"]) == (rules, 1, 0) and r["a"]["look_ahead"]["my_width"] == 3
    assert r["a"]["settings"] == "md-v2" and r["a"]["inputs"] == r["b"]["inputs"] == models.profile(v2_settings())
    look = r["look_ahead"]
    assert look["looked"] > 5 and not look["errors"] and set(look["by_sheets"]) == {rules}, look
    assert not any("closed" in reason and reason != "unsupported:closed-sheets:options" for reason in look["skipped"]), look["skipped"]
    games = [json.loads(x) for x in (out / "games.jsonl").read_text().splitlines()]
    assert len(games) == 4 and all(g["rules"] == rules and g["inputs"] == {"A": "md-v2", "B": "md-v2"} and g["tiers"] for g in games)


def test_what_compare_refuses(tmp_path):
    standin.make(tmp_path / "a.pt", 1)
    a, s, kw = tmp_path / "a.pt", v2_settings(), {"pairs": 1, "seed": 1, "out": tmp_path / "o", "say": lambda _: None}
    look = look_settings.play({"play": {"depth": 1}})
    with pytest.raises(ValueError, match="both sides or for neither"):
        compare.compare(a, a, settings_a=s, **kw)
    with pytest.raises(ValueError, match="names none"):
        compare.compare(a, a, teams="pack", **kw)
    v1 = models.load(ROOT / "models" / "md-v1.json")
    with pytest.raises(ValueError, match="schema"):                      # a V2 file with V1's settings
        compare.compare(a, a, settings_a=v1, settings_b=v1, **kw)
    assert not (tmp_path / "o").exists()
    with pytest.raises(ValueError, match="by guesses"):
        compare.compare(a, a, look_a=look, rules="closed", **kw)


def test_the_settings_files_block_is_the_default_and_the_flag_goes_over_it():
    s = v2_settings({"play": {"depth": 2, "worlds": 2}})
    assert compare.parse_look("", s) == look_settings.play(s["look_ahead"])
    assert compare.parse_look("depth=1", s) == {**look_settings.play(s["look_ahead"]), "depth": 1}
    assert compare.parse_look("depth=0", s) is None and compare.parse_look("", v2_settings()) is None


def test_both_seats_look_ahead_in_closed_games_and_each_has_its_depth(model):
    prof = models.profile(v2_settings())
    r = play.play_games(model, model, schedule.schedule(SEED, "final", 0, 4), max_in_flight=4, pool=PACK, record=True,
                        rules=lambda g: ("open", "closed")[g["pair"] % 2], inputs={"A": prof, "B": prof},
                        look_ahead={"A": {"depth": 1, "my_width": 3}, "B": {"depth": 2, "my_width": 2, "worlds": 2}})
    assert r["depth"] == {"A": 1, "B": 2} and all(g["depth"] == {"A": 1, "B": 2} for g in r["games"])
    by = r["look_ahead"]["by_sheets"]
    assert by["open"]["looked"] > 5 and by["closed"]["looked"] > 5 and not r["look_ahead"]["errors"]
    assert sum(x["decisions"] for x in by.values()) == r["look_ahead"]["decisions"] and r["onepass"]["passed"]


# ------------------------------------------------------------------------------------------------ the league's own games
class Asked:
    """The league's real player at depth 0, without playing."""

    def __init__(self, depth=None):
        from vespasian.league.scripted import ScriptedTrainer
        self.trainer, self.depth, self.kw = ScriptedTrainer(seed=1), depth, []

    def __call__(self, *a, **kw):
        from vespasian.league.scripted import ScriptedPlayer

        self.kw.append(kw)
        out = ScriptedPlayer(self.trainer, gate={1: 0.8})(*a, **kw)
        return {**out, **({"depth": self.depth} if self.depth else {})}


def config():
    return loop.LoopConfig(run_seed=SEED, k_updates=1, pairs=20, eval_pairs=4, rating_pairs=4, round_robin_pairs=0, closed_share=0.5,
                           slice_floor={"open": 0.5, "closed": 0.5}, profile=models.profile(v2_settings()), top_choice=False,
                           model_config=model_api.tiny_config())


def test_gate_yardstick_and_rating_games_are_at_depth_0_and_say_so(tmp_path):
    p = Asked()
    lg = loop.League(tmp_path / "run", config(), p.trainer, player=p)
    lg.run(checks=1)
    assert p.kw and not any("look_ahead" in kw for kw in p.kw)
    log = loop.games_log(tmp_path / "run")
    assert {g["purpose"] for g in log} >= {"gate", "yardstick", "rating"} and all(g["depth"] == {"A": 0, "B": 0} for g in log)
    p = Asked({"A": 1, "B": 0})
    with pytest.raises(loop.LeagueError, match="looked ahead"):
        loop.League(tmp_path / "other", config(), p.trainer, player=p).run(checks=1)


def test_the_benchmark_records_depth_0_and_does_not_count_other_games(tmp_path):
    standin.make(tmp_path / "a.pt", 1)
    standin.make(tmp_path / "b.pt", 2)
    s = v2_settings({"play": {"depth": 2}})                               # the block is for the bot and for compare
    s["benchmark"].update(opponent="md-v2")

    def player(a, b, sched, *, rules="open", inputs=None, depth=None, **kw):
        assert "look_ahead" not in kw
        games = [{**g, "reason": "win", "turns": 3, "replays": 0, "teams_ok": True, "logged_seed": play.seed_string(g["battle_seed"]),
                  "rules": rules, "inputs": {k: v["name"] for k, v in inputs.items()}} for g in sched]
        return {"scores": [1.0] * len(sched), "games": games, "tainted": 0, "depth": depth or {"A": 0, "B": 0}}
    kw = {"seed": 3, "pairs": 2, "say": lambda _: None}
    r = benchmark.run(tmp_path / "a.pt", tmp_path / "b.pt", s, s, out=tmp_path / "o1", player=player, **kw)
    assert [r["seats"][x]["depth"] for x in "AB"] == [0, 0] and not any("looked ahead" in p for p in r["problems"])
    import functools
    looked = functools.partial(player, depth={"A": 1, "B": 0})
    r = benchmark.run(tmp_path / "a.pt", tmp_path / "b.pt", s, s, out=tmp_path / "o2", player=looked, **kw)
    assert any("looked ahead" in p for p in r["problems"]) and r["verdict"] == "NOT VALID"


# ------------------------------------------------------------------------------------------------ training, from the settings file
def test_a_run_with_both_kinds_of_sheets_trains_on_advice_from_both(tmp_path):
    from vespasian.ops import run, runcfg

    s = v2_settings({"play": {"depth": 1}, "train": {"depth": 1, "share": 0.5, "my_width": 3}})
    s["name"] = "md-la"
    f = tmp_path / "md-la.json"
    f.write_text(models.dumps(s))
    rd = tmp_path / "run"
    cfg = models.render(models.load(f), run_seed=SEED, k_updates=2, dev=True, dev_run={"max_in_flight": 4, "batch": 256, "max_checks": 1})
    runcfg.write(rd / "run-config.json", cfg)
    assert run.Run(rd).go() == 0
    st = json.loads((rd / "league.json").read_text())["trainer"]
    la = st["look_ahead"]
    assert st["updates"] == 2 and st["games_by_sheets"]["open"] > 0 and st["games_by_sheets"]["closed"] > 0
    assert la["by_sheets"]["open"]["looked"] > 5 and la["by_sheets"]["closed"]["looked"] > 5 and not la["errors"], la
    assert sum(x["looked"] for x in la["by_sheets"].values()) == la["looked"]
    rows = [json.loads(x) for x in (rd / "trainer" / "metrics.jsonl").read_text().splitlines()]
    assert len(rows) == 2 and all(r["la_rows"] > 0 and not r["skipped"] for r in rows)
    assert all(g["depth"] == {"A": 0, "B": 0} for g in loop.games_log(rd))        # play.depth 1 is not for the gate
