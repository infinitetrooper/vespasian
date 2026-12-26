"""MD V2 package W9: the league with both sheet types, the team pack, slices and start_from (docs/v2-plan.md 2.7 and
package W9). Written before the code.

The first part needs no engine: the rules of a game, the specs sent to the engine, the gate's slices, the loop with the
scripted trainer and player of vespasian/league/scripted.py. The last part plays real games on the tiny pack.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import types
from pathlib import Path

import pytest
import torch

from vespasian import models
from vespasian.league import gate, loop, mix, mix_rules, model_api, play, schedule, trainer5, versions
from vespasian.league.scripted import ScriptedPlayer, ScriptedTrainer
from vespasian.ops import run
from vespasian.selfplay.actor import subseed
from vespasian.v2 import soak, standin

ROOT = Path(__file__).resolve().parents[2]
TINY = "tests/v2/fixtures/tiny-pack"
PACK = f"pack:{TINY}/pack.json.gz"
SEED = 4242
FLOOR = {"open": 0.5, "closed": 0.5}              # exact halves are the easiest to test; md-v2 has 0.45
V2_FLOOR = {"open": 0.45, "closed": 0.45}


def v2_settings(**teams) -> dict:
    """models/md-v2.json on the tiny pack, stamped, with the shares the generator has unless `teams` says others."""
    s = models.load(ROOT / "models" / "md-v2.json")
    teams = {"mix": dict(models.SHARES["mix"]), **teams}
    s["pool"]["universe"] = f"{TINY}/universe.json"
    s["teams"].update(pack=f"{TINY}/pack.json.gz", **teams)
    s["odds"] = {"buckets": f"{TINY}/buckets.json.gz", "buckets_sha256": None, "sets": f"{TINY}/sets.json.gz",
                 "sets_sha256": None}
    return models.stamped(s)


def v2_config(pairs=4, dev_run=None, **settings) -> dict:
    s = v2_settings()
    s["model"]["config"] = "tiny"
    s["gate"].update(pairs=pairs, eval_pairs=pairs, rating_pairs=pairs, round_robin_pairs=0, top_choice=False)
    s.update(settings)
    return models.render(s, run_seed=SEED, k_updates=2, dev=True, dev_run=dev_run)


PROFILE = models.profile(v2_settings())


# ------------------------------------------------------------------------------------------------- the rules of a game
def test_training_rules_have_the_share_and_no_pattern_with_the_past_version_games():
    past = mix.OpponentMix(seed=1)
    for share in (0.5, 0.3):
        got = [mix_rules.training_rules(SEED, i, share) == "closed" for i in range(100_000)]
        assert abs(sum(got) / len(got) - share) < 0.005
        among = [c for i, c in enumerate(got) if past.is_past_game(i)]
        assert len(among) == 20_000 and abs(sum(among) / len(among) - share) < 0.01


def test_training_rules_depend_on_the_seed_and_the_game_number_alone():
    a = [mix_rules.training_rules(1, i, 0.5) for i in range(200)]
    assert a == [mix_rules.training_rules(1, i, 0.5) for i in range(200)]
    assert a != [mix_rules.training_rules(2, i, 0.5) for i in range(200)]
    u = int.from_bytes(hashlib.sha256(b"vespasian/v2/sheets|1|7").digest()[:4], "big") / 2 ** 32
    assert mix_rules.training_rules(1, 7, u) == "open" and mix_rules.training_rules(1, 7, u + 1e-9) == "closed"
    assert {mix_rules.training_rules(1, i, 0) for i in range(500)} == {"open"}
    assert {mix_rules.training_rules(1, i, 1) for i in range(500)} == {"closed"}


@pytest.mark.parametrize("share", [-0.1, 1.1, "half", None, True, float("nan")])
def test_a_share_is_a_number_from_0_to_1(share):
    with pytest.raises(ValueError, match="share"):
        mix_rules.training_rules(1, 0, share)
    with pytest.raises(ValueError, match="share"):
        mix_rules.schedule_rules({"pair": 0}, share)


def test_schedule_rules_give_exact_halves_and_one_rule_to_a_pair():
    games = schedule.schedule(SEED, "gate", 1, 500)
    rules = [mix_rules.schedule_rules(g, 0.5) for g in games]
    assert rules.count("closed") == rules.count("open") == 500
    by_pair, seats = {}, set()
    for g, r in zip(games, rules):
        by_pair.setdefault(g["pair"], set()).add(r)
        seats.add((r, g["seat_of"]["A"]))
    assert all(len(v) == 1 for v in by_pair.values())
    assert seats == {(r, s) for r in ("open", "closed") for s in ("p1", "p2")}
    assert [mix_rules.schedule_rules({"pair": k}, 0.5) for k in range(8)] == ["open", "open", "closed", "closed"] * 2
    for share, want in ((0, 0), (1, 1000), (0.3, 300)):
        assert sum(mix_rules.schedule_rules(g, share) == "closed" for g in games) == want


def test_the_benchmark_and_the_league_agree_on_half_closed():
    from vespasian.league import benchmark

    for g in schedule.schedule(SEED, "final", 1, 40):
        assert benchmark.sheets_of(g, "mixed") == mix_rules.schedule_rules(g, 0.5)


# ------------------------------------------------------------------------------------------------- the gate's slices
def results(open_, closed) -> list:
    """`open_` and `closed` are (score, games)."""
    out = []
    for rules, (score, games) in (("open", open_), ("closed", closed)):
        wins, half = int(score), score != int(score)
        out += [{"rules": rules, "score": 1 if i < wins else 0.5 if half and i == wins else 0} for i in range(games)]
    return out


def test_judge_slices():
    s = gate.judge_slices(results((300, 500), (260, 500)), FLOOR)
    assert s == {"open": {"games": 500, "score": 300.0, "rate": 0.6, "pass": True},
                 "closed": {"games": 500, "score": 260.0, "rate": 0.52, "pass": True}}
    s = gate.judge_slices(results((249.5, 500), (400, 500)), FLOOR)
    assert (s["open"]["pass"], s["closed"]["pass"]) == (False, True)
    s = gate.judge_slices(results((400, 500), (249.5, 500)), FLOOR)
    assert (s["open"]["pass"], s["closed"]["pass"]) == (True, False)
    s = gate.judge_slices(results((250, 500), (250, 500)), FLOOR)                      # exactly at the floor passes
    assert s["open"]["pass"] and s["closed"]["pass"]
    s = gate.judge_slices(results((3, 10), (3, 10)), {"open": 0.3, "closed": 0.31})    # exact, not in floating point
    assert (s["open"]["pass"], s["closed"]["pass"]) == (True, False)


def test_a_slice_without_games_shows_nothing_and_does_not_pass():
    s = gate.judge_slices(results((5, 5), (0, 0)), FLOOR)
    assert s["closed"] == {"games": 0, "score": 0.0, "rate": None, "pass": False}
    with pytest.raises(ValueError, match="half"):
        gate.judge_slices([{"rules": "half", "score": 1}], FLOOR)


def _check(open_rate, closed_rate, older=0.5, floor=FLOOR, league=(0, 1, 2)):
    sched = schedule.schedule(SEED, "gate", 1, 100)
    asked = []

    def play_(opponent, games, sampling):
        asked.append(opponent)
        n: dict = {}
        out = []
        for g in games:
            r = mix_rules.schedule_rules(g, 0.5)
            i = n[r] = n.get(r, 0) + 1
            rate = older if opponent != 2 else open_rate if r == "open" else closed_rate
            out.append(1 if i <= rate * 100 else 0)
        return out
    kw = {} if floor is None else {"rules_of": lambda g: mix_rules.schedule_rules(g, 0.5), "slice_floor": floor}
    return gate.run_check(1, 2, list(league), sched, play_, pause=lambda: None, resume=lambda: None, pairs=100, **kw), asked


def test_a_check_needs_both_slices():
    r, asked = _check(0.6, 0.55)
    assert r["promoted"] and r["failed_rule"] is None and asked == [2, 0, 1]
    assert r["vs_best"]["slices"]["closed"] == {"games": 100, "score": 55.0, "rate": 0.55, "pass": True}
    r, asked = _check(0.8, 0.49)
    assert not r["promoted"] and r["failed_rule"] == "slice:closed" and asked == [2]     # nothing left to decide
    assert r["vs_best"]["passed"]                                                     # the total did pass
    r, _ = _check(0.49, 0.8)
    assert r["failed_rule"] == "slice:open"
    r, _ = _check(0.5, 0.5)
    assert r["failed_rule"] == "best" and "slices" in r["vs_best"]                      # the old rule comes first
    r, _ = _check(0.8, 0.6, older=0.4)
    assert r["failed_rule"] == "older:0,1"


def test_a_check_without_a_floor_is_todays():
    r, _ = _check(0.8, 0.49, floor=None)
    assert r["promoted"] and set(r["vs_best"]) == {"opponent", "games", "score", "rate", "passed"}


def test_md_v2_asks_for_45_percent_of_each_kind():
    """A version at 60% and 50% is a better one; the floor is the gate's own "never below 45%"."""
    assert models.load(ROOT / "models" / "md-v2.json")["gate"]["slice_floor"] == V2_FLOOR == dict.fromkeys(V2_FLOOR, float(gate.OLDER_MIN))
    assert _check(0.66, 0.45, floor=V2_FLOOR)[0]["promoted"]                     # exactly 45% passes
    assert _check(0.7, 0.44, floor=V2_FLOOR)[0]["failed_rule"] == "slice:closed"


def test_a_failed_slice_is_left_out_of_the_count_that_stops_the_run():
    from vespasian.league.state import PLATEAU, LeagueState

    st = LeagueState.new()
    slice_, _ = _check(0.8, 0.49)
    best, _ = _check(0.5, 0.5)
    older, _ = _check(0.8, 0.6, older=0.4)

    def feed(r):
        return st.on_gate({**r, "check": st.last_check + 1})
    for _ in range(PLATEAU - 1):
        assert feed(slice_) == []
    assert st.consecutive_failures == 0 and st.below45_streak == 0 and st.promotions == 0
    assert st.history[0]["failed_rule"] == "slice:closed"
    for i in range(PLATEAU - 1):
        assert feed(older if i == 3 else best) == [] and st.consecutive_failures == i + 1
        assert feed(slice_) == [] and st.consecutive_failures == i + 1           # nor does it start the count again
    assert feed(best) == ["stop"] and st.stopped == "plateau"
    assert LeagueState.from_json(st.to_json()).stamp() == st.stamp()


def test_twelve_failures_on_a_slice_in_a_row_stop_the_run_with_a_reason_of_their_own():
    """Before: a run whose checks all beat the best and all failed with closed sheets went on for ever, without an alert."""
    from vespasian.league.state import PLATEAU, SLICE_STOP, SLICES_IN_A_ROW, Halted, LeagueState

    slice_, best, good = _check(0.8, 0.49)[0], _check(0.5, 0.5)[0], _check(0.6, 0.55)[0]
    assert SLICES_IN_A_ROW == PLATEAU == 12 and SLICE_STOP == "slice_floor"

    def feed(st, *rs):
        return [st.on_gate({**r, "check": st.last_check + 1}) for r in rs][-1]
    st = LeagueState.new()
    feed(st, *[slice_] * 11)
    assert st.stopped is None and st.slice_failures() == 11
    st = LeagueState.from_json(st.to_json())                                    # the count survives a restart
    assert feed(st, slice_) == ["stop"] and st.stopped == SLICE_STOP and st.consecutive_failures == 0
    with pytest.raises(Halted, match="slice_floor"):
        feed(st, slice_)
    st.continue_after_plateau("the floor was looked at")
    assert st.slice_failures() == 0 and feed(st, *[slice_] * 11) == [] and feed(st, slice_) == ["stop"]
    # another failure or a promotion in between begins the count again
    for other in (best, good):
        st = LeagueState.new()
        feed(st, *[slice_] * 11, other, *[slice_] * 11)
        assert st.stopped is None and st.slice_failures() == 11
    # nothing new is saved: a run without slices has the files it always had
    assert "slice" not in json.dumps(LeagueState.new().to_json()) and "slice" not in json.dumps(st.stamp())


def test_a_slice_rule_is_only_taken_when_the_total_passed():
    from vespasian.league.state import LeagueState

    r, _ = _check(0.5, 0.5)
    with pytest.raises(ValueError):
        LeagueState.new().on_gate({**r, "failed_rule": "slice:closed"})         # the best rule failed, not a slice
    with pytest.raises(ValueError):
        LeagueState.new().on_gate({**_check(0.8, 0.49)[0], "failed_rule": "slice:"})


# ------------------------------------------------------------------------------------------- what the engine is sent
class _Teams:
    def get(self, i, what):
        return f"team-{i}-{what}"


def owner(**kw):
    """What the training program reads of its trainer."""
    o = types.SimpleNamespace(run_seed=SEED, ppo_cfg=types.SimpleNamespace(gae_lambda=0.95), ring=None, _ring_wait=None,
                              max_in_flight=10 ** 9, game_no=0, training_seeds_checked=0, schedule_seeds_in_training=0,
                              teams=_Teams(), mix=mix.OpponentMix(seed=subseed(SEED, "mix")),
                              _frozen_key=lambda v: f"snap:V{v}", sheets=None, profile=None)
    for v in (0, 1):
        o.mix.add_version(v)
    vars(o).update(kw)
    return o


def training_specs(o, n) -> list:
    p, out = trainer5._program_class()(o), []
    for _ in range(n):
        spec, sides, meta, track = p.next_game()
        out.append({"spec": spec, "sides": {s: [r.model, r.mode, r.train] for s, r in sides.items()}, "meta": meta,
                    "track": track})
    return out


def league_specs(n, **kw) -> list:
    games = schedule.schedule(SEED, "gate", 3, pairs=n // 2)
    teams = {s: f"t{s}" for g in games for s in g["team_seed"].values()}
    p = play.LeaguePlayer({}, {"A": "trimmed", "B": "trimmed"}, None, games, teams, 10 ** 9,
                          types.SimpleNamespace(arrays=True), play.ForwardCounter(), record=True, **kw)
    return [p.next_game(0) for _ in range(n)]


def _sha(x) -> str:
    return hashlib.sha256(json.dumps(x, sort_keys=True).encode()).hexdigest()


def test_without_settings_the_games_are_todays():
    """50 training games and 50 league games, hashed on commit 8938620, before this package."""
    assert _sha(training_specs(owner(), 50)) == "23e26aee01ffce5a8325203247ac3438ed2268fe90fb40d0d3181b67e324023c"
    assert _sha(league_specs(50)) == "d78630b59fec5e5f1b15d24d063c92bc1f80328e928196a6f1484484a796caff"
    cfg = run.dev_config(SEED)
    assert not {"sheets", "profile"} & set(run.trainer_options(cfg)) and run.evaluation_options(cfg) == {}
    plain = loop.LoopConfig(run_seed=1, k_updates=1)
    assert set(plain.identity()) == {"run_seed", "pairs", "eval_pairs", "rating_pairs", "pool", "model_config"}


def test_training_games_get_their_sheets_and_the_profile():
    v1 = training_specs(owner(), 60)
    v2 = training_specs(owner(sheets={"closed_share": 0.5}, profile=PROFILE), 60)
    rules = [x["spec"].pop("rules") for x in v2]
    assert rules == [mix_rules.training_rules(SEED, i, 0.5) for i in range(60)] and set(rules) == {"open", "closed"}
    assert all(x["spec"].pop("inputs") == {"p1": "md-v2", "p2": "md-v2"} for x in v2)
    assert [x["meta"].pop("rules") for x in v2] == rules
    for x in v1:
        x["spec"].pop("rules")
    assert v1 == v2                                                             # and nothing else is different


def test_after_a_stop_the_same_game_numbers_get_the_same_games():
    """A trainer that goes on from a saved state (game number and mix) issues the games the first one would have."""
    kw = {"sheets": {"closed_share": 0.5}, "profile": PROFILE}
    o = owner(**kw)
    training_specs(o, 30)
    saved = json.loads(json.dumps({"game_no": o.game_no, "mix": o.mix.to_json()}))
    ahead = training_specs(o, 40)
    again = training_specs(owner(game_no=saved["game_no"], mix=mix.OpponentMix.from_json(saved["mix"]), **kw), 40)
    assert again == ahead and {x["spec"]["rules"] for x in again} == {"open", "closed"}


def test_league_games_get_their_sheets_and_each_seat_its_inputs():
    v1 = league_specs(20)
    games = schedule.schedule(SEED, "gate", 3, pairs=10)
    rules = [mix_rules.schedule_rules(g, 0.5) for g in games]
    v2 = league_specs(20, rules=rules, inputs={"A": "md-v2", "B": "md-v1"})
    assert [x["rules"] for x in v2] == rules
    for g, a, b in zip(games, v1, v2):
        assert b.pop("inputs") == {g["seat_of"]["A"]: "md-v2", g["seat_of"]["B"]: "md-v1"}
        assert {**a, "rules": b["rules"]} == b


def test_an_open_only_model_is_refused_before_any_game_starts(tmp_path, monkeypatch):
    standin.make(tmp_path / "v1.pt", 2, schema="v1")
    old, _ = versions.load_version(tmp_path / "v1.pt")
    new = model_api.build(model_api.tiny_config(), 1)
    monkeypatch.setattr(play, "teams_for_seeds", lambda *a, **k: pytest.fail("it went on to the teams"))
    games = schedule.schedule(SEED, "gate", 1, 4)
    for a, b in ((old, new), (new, old), (old, "random")):
        for rules in ("closed", lambda g: mix_rules.schedule_rules(g, 0.5)):
            with pytest.raises(ValueError, match="open sheets only"):
                play.play_games(a, b, games, rules=rules)
    for bad in ("half", lambda g: None):
        with pytest.raises(ValueError, match="rules"):
            play.play_games(new, "random", games, rules=bad)


def test_the_inputs_of_both_sides_must_be_the_files_they_name(monkeypatch):
    v1 = models.profile(models.load(ROOT / "models" / "md-v1.json"))
    got = play.bridge_profiles(PROFILE, v1, PROFILE)
    assert got["default_profile"] == "md-v2" and set(got["profiles"]) == {"md-v2", "md-v1"}
    p = got["profiles"]["md-v2"]
    assert p["closed"] == "believed" and Path(p["sets"]) == ROOT / TINY / "sets.json.gz" and Path(p["buckets"]).is_absolute()
    assert got["profiles"]["md-v1"]["sets"] is None
    assert play.bridge_profiles(None, None) == {}
    with pytest.raises(ValueError, match="same name|called"):
        play.bridge_profiles(PROFILE, {**v1, "name": "md-v2"})
    with pytest.raises(ValueError, match="buckets"):
        play.bridge_profiles({**PROFILE, "buckets_sha256": "0" * 64})
    new = model_api.build(model_api.tiny_config(), 1)
    monkeypatch.setattr(play, "teams_for_seeds", lambda *a, **k: pytest.fail("it went on to the teams"))
    games = schedule.schedule(SEED, "gate", 1, 1)
    with pytest.raises(ValueError, match="inputs"):
        play.play_games(new, new, games, inputs={"A": PROFILE})
    with pytest.raises(ValueError, match="inputs"):
        play.play_games(new, "random", games, inputs={"B": PROFILE})


def test_the_trainer_refuses_an_open_only_past_version(tmp_path):
    standin.make(tmp_path / "v1.pt", 2, schema="v1")
    o = owner(sheets={"closed_share": 0.5}, paths={}, mix=mix.OpponentMix(seed=1))
    with pytest.raises(ValueError, match="open sheets only"):
        trainer5.Trainer5.add_opponent(o, 0, tmp_path / "v1.pt")
    o.sheets = None
    trainer5.Trainer5.add_opponent(o, 0, tmp_path / "v1.pt")
    assert o.mix.versions == [0]


# ----------------------------------------------------------------------------------------------------- teams of a pack
SEEDS = [1, 77, 2 ** 31 + 1, 2 ** 31 + 77]


def test_teams_come_from_the_pack():
    a = play.teams_for_seeds(SEEDS, pool=PACK)
    assert set(a) == set(SEEDS) and a == play.teams_for_seeds(SEEDS[::-1], pool=PACK)
    assert a != play.teams_for_seeds(SEEDS)
    teams, meta = play.drawn_teams(SEEDS, PACK)
    assert teams == a and {s: m["split"] for s, m in meta.items()} == dict(zip(SEEDS, ["train"] * 2 + ["heldout"] * 2))
    assert play.drawn_teams([1], None)[1] == {}


def test_other_shares_reach_the_generator():
    settings = v2_settings(mix={"top": 0.0, "mutant": 0.0, "legal": 1.0})
    pool = play.pack_pool(settings["teams"], settings["odds"])
    assert pool != PACK and json.loads(json.dumps(pool)) == pool
    seeds = list(range(40))
    _, meta = play.drawn_teams(seeds, pool)
    assert {m["section"] for m in meta.values()} == {"legal"}
    assert {m["section"] for m in play.drawn_teams(seeds, PACK)[1].values()} != {"legal"}
    default = v2_settings()
    assert play.pack_pool(default["teams"], default["odds"]) == PACK                # the plan's own shares: the name says all
    far = {**default["odds"], "buckets": "tests/v2/fixtures/w4-odds/buckets.json.gz"}
    assert play.pack_pool(default["teams"], far) != PACK                            # odds from elsewhere must be named
    v1 = models.load(ROOT / "models" / "md-v1.json")
    assert play.pack_pool(v1["teams"], v1["odds"]) == "full"


def test_the_default_shares_are_the_generators():
    assert play.PACK_SHARES == models.SHARES                # engine/src/teamgen/shares.json, which the generator reads


# ----------------------------------------------------------------------------------------------------- the run's options
def test_the_run_reads_the_settings_block():
    cfg = v2_config()
    o = run.trainer_options(cfg)
    assert (o["sheets"], o["profile"], o["pool"]) == ({"closed_share": 0.5}, PROFILE, PACK)
    lc = run.league_options(cfg)
    assert (lc["closed_share"], lc["slice_floor"], lc["profile"], lc["start_from"]) == (0.5, V2_FLOOR, PROFILE, None)
    assert run.league_options(run.dev_config(1)) == {}
    e = run.evaluation_options(cfg)
    assert e["inputs"] == {"A": PROFILE} and e["rules"]({"pair": 2}) == "closed" and e["rules"]({"pair": 0}) == "open"
    s = v2_settings(mix={"top": 0.5, "mutant": 0.4, "legal": 0.1})
    pool = run.pool_of(models.render(s, run_seed=1, k_updates=1, dev=True))
    assert pool["source"] == PACK and pool["settings"]["teams"]["mix"]["mutant"] == 0.4


def test_changed_files_are_refused_at_every_start(tmp_path):
    cfg = v2_config()
    run.check_settings(cfg)
    for where, key in (("profile", "buckets"), ("profile", "sets"), ("teams", "pack")):
        bad = copy.deepcopy(cfg)
        bad["settings"][where][f"{key}_sha256"] = "0" * 64
        with pytest.raises(run.Refused, match=key):
            run.check_settings(bad)
        bad["settings"][where][key] = str(tmp_path / "gone.json.gz")
        with pytest.raises(run.Refused, match=key):
            run.check_settings(bad)


# ----------------------------------------------------------------------------------------------- the loop, scripted
def config(**kw):
    kw = {"run_seed": SEED, "k_updates": 1, "pairs": 20, "eval_pairs": 4, "rating_pairs": 4, "round_robin_pairs": 4,
          "top_choice": False, "model_config": model_api.tiny_config(), "closed_share": 0.5, "slice_floor": FLOOR,
          "profile": PROFILE, **kw}
    return loop.LoopConfig(**kw)


class Player(ScriptedPlayer):
    """Remembers what it was asked; gate games: every closed game lost at the checks in `lose_closed`."""

    def __init__(self, *a, lose_closed=(), **kw):
        super().__init__(*a, **kw)
        self.lose_closed, self.asked = lose_closed, []

    def __call__(self, a, b, sched, **kw):
        self.asked.append({"sched": sched, "rules": [kw["rules"](g) for g in sched] if "rules" in kw else None,
                           "inputs": kw.get("inputs"), "bot": isinstance(b, str)})
        out = super().__call__(a, b, sched, **kw)
        if sched[0]["kind"] == "gate" and sched[0]["index"] in self.lose_closed:
            out["scores"] = [0.0 if g["rules"] == "closed" else 1.0 for g in out["games"]]
            for i in [i for i, g in enumerate(out["games"]) if g["rules"] == "closed"][:8]:
                out["scores"][i] = 1.0                                             # 20 + 8 of 40 = 70%, closed 40%
        return out


def test_the_loop_plays_both_sheets_and_records_the_slices(tmp_path):
    tr = ScriptedTrainer(seed=1)
    p = Player(tr, gate={1: 0.8, 2: 0.8, 3: 0.8}, lose_closed=(2,))
    lg = loop.League(tmp_path / "run", config(), tr, player=p)
    lg.run(checks=3)
    for c in p.asked:
        assert c["rules"] == [mix_rules.schedule_rules(g, 0.5) for g in c["sched"]]
        assert c["inputs"] == ({"A": PROFILE} if c["bot"] else {"A": PROFILE, "B": PROFILE})
    one, two, _ = lg.checks
    assert two["failed_rule"] == "slice:closed" and not two["promoted"] and two["vs_best"]["passed"]
    s = two["vs_best"]["slices"]
    assert (s["open"]["rate"], s["closed"]["rate"], s["closed"]["pass"]) == (1.0, 0.4, False)
    assert set(one["yardstick_detail"]["random"]["slices"]) == {"open", "closed"}          # no pack: no rare teams known
    v0, v1 = lg.records[:2]
    assert v0["yardstick_detail"]["maxdamage"]["slices"]["closed"]["games"] == 4
    assert v1["rating_detail"]["0"]["open"]["games"] == 4
    log = loop.games_log(tmp_path / "run")
    assert {g["rules"] for g in log} == {"open", "closed"}
    assert log and all(g["rules"] == mix_rules.schedule_rules({"pair": g["game"] // 2}, 0.5) for g in log)
    assert loop.judge_6_8(tmp_path / "run", min_promotions=1)["schedule_match"] == 1.0


def test_a_run_that_fails_on_closed_sheets_every_time_stops_with_an_alert(tmp_path, monkeypatch):
    from vespasian.league import summary
    from vespasian.ops import alerts, run

    tr = ScriptedTrainer(seed=1)
    lg = loop.League(tmp_path / "run", config(), tr, player=Player(tr, gate=dict.fromkeys(range(1, 30), 0.8), lose_closed=range(1, 30)))
    beats = []
    job = object.__new__(run.Run)                               # the command's own end of a run, without its machine room
    vars(job).update(league=lg, rd=tmp_path / "run", alert_dir=tmp_path / "run" / "alerts", _own_alerts=set(), _alerts_mod=alerts,
                     note=lambda text: None, beat=lambda phase, **kw: beats.append(phase), close=lambda: None,
                     guard=type("G", (), {"check": lambda self, force=False: None})(), _disk_sample=lambda: None)
    assert job.go() == run.EXIT_STOP and beats == ["stopped"]
    assert lg.state.checks == 12 and lg.state.stopped == "slice_floor" and [r["version"] for r in lg.records] == [0]
    alert, = alerts.read_alerts(job.alert_dir)
    assert alert["kind"] == "slice_floor" and alert["stop"] and "last 12 checks" in alert["message"]
    assert alert["data"]["failed_rule"] == "slice:closed" and "plateau: look" in alert["message"]
    assert json.loads((tmp_path / "run" / summary.JSON_NAME).read_text())["reason"].startswith("slice_floor: 12 gate checks")


def test_a_check_that_was_interrupted_is_played_again_with_the_same_sheets(tmp_path):
    tr = ScriptedTrainer(seed=1)
    crash = Player(tr, crash_at=(3, 7))                                                # V0's 2 yardsticks, then the gate
    lg = loop.League(tmp_path / "run", config(), tr, player=crash)
    with pytest.raises(RuntimeError, match="scripted crash"):
        lg.run(checks=1)
    tr2 = ScriptedTrainer(seed=9)
    again = Player(tr2)
    lg2 = loop.League(tmp_path / "run", config(), tr2, player=again)
    lg2.run(checks=1)
    assert again.asked[0]["sched"] == crash.asked[-1]["sched"] and again.asked[0]["rules"] == crash.asked[-1]["rules"]
    assert lg2.checks[0]["attempt"] == 2


@pytest.mark.parametrize("change", [{"closed_share": 0.25}, {"slice_floor": None}, {"profile": {**PROFILE, "name": "x"}}])
def test_a_folder_is_not_resumed_with_other_sheets(tmp_path, change):
    tr = ScriptedTrainer(seed=1)
    loop.League(tmp_path / "run", config(), tr, player=Player(tr))
    with pytest.raises(loop.LeagueError, match="refused"):
        loop.League(tmp_path / "run", config(**change), tr, player=Player(tr))


def test_a_game_with_other_sheets_than_scheduled_stops_the_loop(tmp_path):
    tr = ScriptedTrainer(seed=1)

    def wrong(a, b, sched, **kw):
        out = ScriptedPlayer(tr)(a, b, sched, **kw)
        out["games"][5]["rules"] = "open"
        return out
    with pytest.raises(loop.ScheduleMismatch, match="sheets"):
        loop.League(tmp_path / "run", config(), tr, player=wrong)


def test_a_floor_needs_games_of_both_kinds():
    with pytest.raises(ValueError, match="closed"):
        config(pairs=2)                                                            # both pairs would be open
    with pytest.raises(ValueError, match="closed"):
        config(closed_share=0)
    config(closed_share=0, slice_floor=None)


def test_common_and_rare_teams_are_told_apart_by_pair():
    games = [{"pair": k // 2, "rules": "open", "tiers": t} for k, t in enumerate(
        [{"A": "common", "B": "rare"}, {"A": "rare", "B": "common"}, {"A": "common", "B": "common"},
         {"A": "common", "B": "common"}])]
    s = mix_rules.slices(games, [1, 0.5, 1, 1])
    assert s["rare"] == {"games": 2, "score": 1.5, "rate": 0.75} and s["common"]["score"] == 2
    assert s["open"]["games"] == 4 and s["closed"] == {"games": 0, "score": 0.0, "rate": None}


# ---- start_from
def test_v0_has_the_weights_of_start_from_and_this_builds_stamp(tmp_path):
    want = standin.make(tmp_path / "v1.pt", 5, schema="v1")["weights_sha256"]
    tr = ScriptedTrainer(seed=1)
    fresh = tr.snapshot()["optimizer"]
    lg = loop.League(tmp_path / "run", config(start_from=str(tmp_path / "v1.pt")), tr, player=Player(tr))
    assert lg.records[0]["weights_sha256"] == want
    model, meta = versions.load_version(tmp_path / "run" / "iterations" / "I0.pt")
    assert meta["weights_sha256"] == want and meta["schema_version"] == model_api.schema_stamp()["schema_version"]
    assert model.open_only is False                                       # a V1 start may play closed sheets from here on
    assert versions.load_optimizer_state(tmp_path / "run" / "iterations" / "I0.pt")["state"] == fresh["state"] == {}
    (tmp_path / "v1.pt").unlink()                                         # a resume does not need the file any more
    tr2 = ScriptedTrainer(seed=1)
    loop.League(tmp_path / "run", config(start_from=str(tmp_path / "v1.pt")), tr2, player=Player(tr2))
    assert model_api.weights_sha256(tr2.model) == want


def test_start_from_must_have_the_runs_shape(tmp_path):
    standin.make(tmp_path / "golden.pt", 5, "golden")
    tr = ScriptedTrainer(seed=1)
    with pytest.raises(loop.LeagueError, match="start_from"):
        loop.League(tmp_path / "run", config(start_from=str(tmp_path / "golden.pt")), tr, player=Player(tr))
    assert not (tmp_path / "run" / "league.json").exists()


def test_the_run_checks_start_from(tmp_path):
    f = tmp_path / "v1.pt"
    standin.make(f, 5, schema="v1")
    sha = hashlib.sha256(f.read_bytes()).hexdigest()
    cfg = v2_config(start_from=str(f), start_from_sha256=sha)
    assert run.league_options(cfg)["start_from"] == str(f)
    run.check_start_from(cfg)
    cfg["settings"]["start_from_sha256"] = "0" * 64
    with pytest.raises(run.Refused, match="start_from"):
        run.check_start_from(cfg)
    f.unlink()
    with pytest.raises(run.Refused, match="start_from"):
        run.check_start_from(cfg)


def test_a_pinned_run_finds_start_from_in_the_project_folder(tmp_path):
    """A run's own copy of the code holds committed files only, and runs/ is not one of them."""
    from vespasian.ops import pin

    code, project = tmp_path / "run" / "code", tmp_path / "project"
    for d in (code, project / "runs"):
        d.mkdir(parents=True)
    (project / "runs" / "V9.pt").write_text("x")
    (tmp_path / "run" / pin.RECORD).write_text(json.dumps({"format": pin.FORMAT, "project_root": str(project)}))
    assert run._file("runs/V9.pt", code) == project / "runs" / "V9.pt"
    (code / "runs").mkdir()
    (code / "runs" / "V9.pt").write_text("y")
    assert run._file("runs/V9.pt", code) == code / "runs" / "V9.pt"


# ---- what people read
def test_status_and_summary_show_the_sheets(tmp_path):
    from vespasian.league import summary
    from vespasian.ops import runcfg, status

    tr = ScriptedTrainer(seed=1)
    rd = tmp_path / "run"
    lg = loop.League(rd, config(), tr, player=Player(tr, gate={1: 0.8}))
    lg.run(checks=1)
    runcfg.write(rd / "run-config.json", v2_config())
    text = status.render(status.status(rd))
    assert "Model: md-v2, 50% of the games with closed sheets" in text and re.search(r"Sheets.*open \d\.\d+.*closed \d\.\d+", text)
    assert max(map(len, text.splitlines())) <= status.MAX_WIDTH
    lg._write_summary()
    doc = json.loads((rd / summary.JSON_NAME).read_text())
    assert doc["sheets"][1]["maxdamage"] == {"open": 1.0, "closed": 0.0} and "| Closed sheets |" in (rd / summary.MD_NAME).read_text()
    assert not any("closed-sheet run" in x for x in doc["next_steps"])                    # it plays them already
    assert summary.missing(doc) == []


def test_the_weekly_report_shows_the_sheets_and_keeps_none_of_it(tmp_path):
    from vespasian.league.report import DAY
    from vespasian.league.scripted import Clock

    clock, tr = Clock(), ScriptedTrainer(seed=1)
    lg = loop.League(tmp_path / "run", config(), tr, player=Player(tr), clock=clock)
    clock.t += 7.5 * DAY
    lg.run(checks=1)
    text = (tmp_path / "run" / "reports" / "report-week-001.md").read_text()
    assert "with closed sheets" in text and "against the max-damage bot: open 100.0%, closed 0.0%." in text
    assert "sheets" not in json.dumps(lg.reports.to_json())


# --------------------------------------------------------------------------------------------- real games (tiny pack)
@pytest.fixture
def verify_mode(monkeypatch):
    monkeypatch.setenv("VESPASIAN_CALC_VERIFY", "1")


@pytest.mark.parametrize("rules", ["open", "closed"])
def test_a_small_soak_on_the_pack(verify_mode, monkeypatch, tmp_path, rules):
    monkeypatch.chdir(tmp_path)                                           # the path is the project's, whatever the folder
    r = soak.run(10, 3, rules, PACK, processes=1)
    assert soak.passed(r) and "believed" in r["inputs"], r


def test_real_league_games_on_the_pack(verify_mode):
    model = model_api.build(model_api.tiny_config(), 1)
    v1 = models.profile(models.load(ROOT / "models" / "md-v1.json"))
    r = play.play_games(model, model_api.build(model_api.tiny_config(), 2), schedule.schedule(SEED, "gate", 1, 4), pool=PACK,
                        max_in_flight=4, record=True, rules=lambda g: mix_rules.schedule_rules(g, 0.5),
                        inputs={"A": PROFILE, "B": PROFILE})
    assert [g["rules"] for g in r["games"]] == ["open"] * 4 + ["closed"] * 4
    assert all(g["teams_ok"] and g["inputs"] == {"A": "md-v2", "B": "md-v2"} for g in r["games"])
    assert all(set(g["tiers"].values()) <= {"common", "rare"} for g in r["games"])
    assert r["tainted"] == 0 and r["one_pass_share"] == 1.0
    r = play.play_games(model, model, schedule.schedule(SEED, "gate", 2, 1), max_in_flight=2, record=True,
                        inputs={"A": PROFILE, "B": v1})
    assert all(g["inputs"] == {"A": "md-v2", "B": "md-v1"} and g["rules"] == "open" for g in r["games"]) and r["tainted"] == 0


def test_a_run_of_two_updates_on_the_pack(verify_mode, tmp_path):
    from vespasian.ops import runcfg

    f = tmp_path / "start.pt"
    want = standin.make(f, 5, schema="v1")["weights_sha256"]
    rd = tmp_path / "run"
    runcfg.write(rd / "run-config.json", v2_config(dev_run={"max_in_flight": 4, "batch": 256, "max_checks": 1},
                                                   start_from=str(f), start_from_sha256=hashlib.sha256(f.read_bytes()).hexdigest()))
    assert run.Run(rd).go() == 0
    d = json.loads((rd / "league.json").read_text())
    assert d["records"][0]["weights_sha256"] == want
    st = d["trainer"]
    assert st["updates"] == 2 and st["skipped"] == 0
    assert st["games_by_sheets"]["open"] > 0 and st["games_by_sheets"]["closed"] > 0
    assert sum(st["games_by_sheets"].values()) == st["games"]
    assert all(torch.isfinite(torch.tensor(float(st["losses"][k]))) for k in ("policy", "value", "pred", "entropy"))
    rec = d["checks"][0]
    assert {k: v["games"] for k, v in rec["vs_best"]["slices"].items()} == {"open": 4, "closed": 4}
    for y in rec["yardstick_detail"].values():
        assert y["slices"]["open"]["games"] == y["slices"]["closed"]["games"] == 4
        assert y["slices"]["common"]["games"] + y["slices"]["rare"]["games"] == 8
    log = loop.games_log(rd)
    assert all(g["rules"] == mix_rules.schedule_rules({"pair": g["game"] // 2}, 0.5) for g in log)
    f.unlink()                                                            # the start file is not needed again
    r = run.Run(rd, limits={"max_checks": 2})
    try:
        assert r.trainer.state()["games_by_sheets"] == st["games_by_sheets"] and r.trainer.game_no == st["game_no"]
    finally:
        r.close()


def test_a_benchmark_draws_the_pack_match_with_the_models_own_shares(verify_mode, tmp_path):
    """The benchmark compares the teams played with its own draw by A's settings, so a lost share would be a problem named."""
    from vespasian.league import benchmark

    standin.make(tmp_path / "a.pt", 1)
    standin.make(tmp_path / "b.pt", 2)
    s = v2_settings(mix={"top": 0.0, "mutant": 0.0, "legal": 1.0})
    s["benchmark"]["opponent"] = "md-v2"
    r = benchmark.run(tmp_path / "a.pt", tmp_path / "b.pt", s, s, seed=3, out=tmp_path / "out", pairs=4, also="pack",
                      in_flight=4, say=lambda _: None)
    assert r["pack"]["problems"] == [] and r["pack"]["by_sheets"]["closed"]["games"] == 4 and r["pack"]["tainted"] == 0
