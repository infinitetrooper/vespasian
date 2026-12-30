"""Every self-test of MD V2 also plays the final V1, for the record only, and 20 misses in a row stop the run (the owner,
2026-12-26). The loop runs with the scripted trainer and player; the last test plays real games.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from tests.v2.test_league_mix import PROFILE, SEED, Player, config, v2_config, v2_settings
from vespasian import models
from vespasian.league import benchmark, loop, model_api, names, play, schedule, versions
from vespasian.league.scripted import ScriptedTrainer
from vespasian.ops import disk, launch, pin, run, status
from vespasian.v2 import standin

ROOT = Path(__file__).resolve().parents[2]
V1 = models.load(ROOT / "models" / "md-v1.json")
V1_SEED = 2
PINNED = model_api.weights_sha256(model_api.build(model_api.tiny_config(), V1_SEED))
BLOCK = {"opponent": "md-v1", "opponent_weights_sha256": PINNED, "teams": "full", "sheets": "open", "pairs": 10}


@pytest.fixture
def project(tmp_path, monkeypatch) -> Path:
    """A project folder with V1's finished run in runs/final: V7 is another model, V8 the pinned one."""
    d = tmp_path / "project"
    for n, seed in ((7, 5), (8, V1_SEED)):
        standin.make(d / "runs" / "final" / "versions" / f"V{n}.pt", seed, schema="v1")
    monkeypatch.setattr(pin, "project_root", lambda root: d)
    return d


class WithV1(Player):
    """The scripted player; against V1 it scores `v1` of the games, or raises it."""

    def __init__(self, *a, v1=0.6, **kw):
        super().__init__(*a, **kw)
        self.v1, self.met = v1, []

    def __call__(self, a, b, sched, **kw):
        if (kw.get("label") or {}).get("purpose") != "benchmark":
            return super().__call__(a, b, sched, **kw)
        self.met.append({"sched": sched, "weights": model_api.weights_sha256(b), "inputs": kw["inputs"], "pool": kw["pool"],
                         "rules": {kw["rules"](g) for g in sched}, "sampling": (kw["sampling_a"], kw["sampling_b"])})
        if isinstance(self.v1, BaseException):
            raise self.v1
        out = super().__call__(a, b, sched, **kw)
        wins = round(self.v1 * len(sched))
        out["scores"] = [1.0] * wins + [0.0] * (len(sched) - wins)
        return out


GATES = {1: 0.8, 2: 0.4, 3: 0.4, 4: 0.8, 5: 0.5, 6: 0.8}                  # promotions, a rollback, a miss, a slice miss


def league(folder, block, v1=0.6, gate=GATES, lose_closed=(6,), **kw):
    tr = ScriptedTrainer(seed=1)
    p = WithV1(tr, gate=gate, lose_closed=lose_closed, v1=v1)
    return loop.League(folder, config(gate_benchmark=block, **kw), tr, player=p), tr, p


def outcome(lg, tr) -> dict:
    """Everything a run decides or trains, without the times and the session."""
    drop = ("benchmark", "session", "eval_seconds")
    return json.loads(json.dumps({
        "state": lg.state.to_json(), "best": lg.best, "ratings": lg.ratings.to_json(), "eval_games": lg.eval_games,
        "checks": [{k: v for k, v in c.items() if k not in drop} for c in lg.checks],
        "records": [{k: v for k, v in r.items() if k != "path"} for r in lg.records], "trainer": tr.state(), "rates": tr.rates,
        "weights": model_api.weights_sha256(tr.model),
        "games": [{k: v for k, v in g.items() if k != "session"} for g in loop.games_log(lg.run_dir)]}, default=list))


# ---------------------------------------------------------------------------------------------- for the record only
@pytest.mark.parametrize("v1", [1.0, 0.0, RuntimeError("a worker died")], ids=["wins all", "loses all", "crash"])
def test_the_match_changes_nothing_a_run_decides_or_trains(tmp_path, project, v1):
    off, tr, _ = league(tmp_path / "off", None)
    off.run(checks=6)
    want = outcome(off, tr)
    assert "benchmark" not in off.checks[0]
    assert off.state.promotions == 2 and off.state.rollbacks == 1 and off.state.consecutive_failures == 1
    on, tr, p = league(tmp_path / "on", BLOCK, v1=v1)
    on.run(checks=6)
    assert outcome(on, tr) == want and len(p.met) == 6
    if isinstance(v1, Exception):
        assert {c["benchmark"]["skipped"] for c in on.checks} == {f"{type(v1).__name__}: {v1}"}
    else:
        assert {c["benchmark"]["rate"] for c in on.checks} == {v1}


def test_the_match_is_the_benchmarks_own_and_the_record_is_kept(tmp_path, project):
    said = []
    lg, _, p = league(tmp_path / "run", BLOCK)
    lg.progress = said.append
    lg.run(checks=2)
    for c, m in enumerate(p.met, 1):
        assert m["sched"] == schedule.schedule(SEED, "final", benchmark.GATE_INDEX0 + c, 10)
        assert (m["weights"], m["pool"], m["rules"], m["sampling"]) == (PINNED, "full", {"open"}, ("trimmed", "trimmed"))
        assert m["inputs"] == {"A": PROFILE, "B": models.profile(V1)}
    assert p.met[0]["sched"] != p.met[1]["sched"]
    r = json.loads((tmp_path / "run" / "league.json").read_text())["checks"][-1]["benchmark"]
    assert r.pop("seconds") >= 0
    low, high = r.pop("low"), r.pop("high")
    assert r == {"opponent": "md-v1", "pairs": 10, "games": 20, "wins": 12, "draws": 0, "rate": 0.6} and low < 0.6 < high
    assert "against V1: 60.0% of 20 games" in said[-1]


def test_its_replayed_games_raise_no_alert():
    job = object.__new__(run.Run)
    vars(job).update(league=None, fields={}, eval_discarded=0, player=lambda a, b, sched, **kw: {"replays": 3})
    job._play(None, None, [], label={"purpose": "benchmark", "role": "published"})
    assert job.eval_discarded == 0
    job._play(None, None, [], label={"purpose": "rating", "role": "reference"})
    assert job.eval_discarded == 3


def test_an_interrupted_self_test_plays_v1_in_the_same_games(tmp_path, project):
    lg, _, p = league(tmp_path / "run", BLOCK, v1=KeyboardInterrupt())      # a stop is a stop, not a skipped match
    with pytest.raises(KeyboardInterrupt):
        lg.run(checks=1)
    lg, _, again = league(tmp_path / "run", BLOCK)
    lg.run(checks=1)
    assert again.met[0]["sched"] == p.met[0]["sched"] and lg.checks[0]["attempt"] == 2


# ---------------------------------------------------------------------------------------------- V1's file
def test_the_pinned_version_is_found_by_its_weights(project):
    path, model, profile = benchmark.published(BLOCK)
    assert path.name == "V8.pt" and model_api.weights_sha256(model) == PINNED and profile == models.profile(V1)


def _gone(d):
    shutil.rmtree(d / "runs")


def _others(d):
    (d / "runs/final/versions/V8.pt").unlink()


def _broken(d):
    (d / "runs/final/versions/V8.pt").write_bytes(b"cut short")


def _changed(d):
    """V8 says it is the pinned model and holds other weights."""
    raw = versions._raw(d / "runs/final/versions/V8.pt")
    k = next(k for k, v in raw["weights"].items() if v.is_floating_point())
    raw["weights"][k] = raw["weights"][k] + 1
    from vespasian.league import guard

    guard.atomic_torch_save(raw, d / "runs/final/versions/V8.pt")


@pytest.mark.parametrize("spoil, words", [(_gone, "no version files"), (_others, "none of the 1"), (_broken, "none of the 2"),
                                          (_changed, "weights")])
def test_without_v1s_file_the_match_is_skipped_and_the_run_goes_on(tmp_path, project, spoil, words):
    spoil(project)
    lg, _, p = league(tmp_path / "run", BLOCK)
    lg.run(checks=2)
    assert p.met == [] and lg.state.checks == 2 and lg.best == 1
    for c in lg.checks:
        assert set(c["benchmark"]) == {"opponent", "skipped"} and words in c["benchmark"]["skipped"]


def test_an_opponent_that_is_not_pinned_is_skipped(tmp_path, project):
    lg, _, _ = league(tmp_path / "run", {**BLOCK, "opponent_weights_sha256": None})
    lg.run(checks=1)
    assert "--pin-opponent" in lg.checks[0]["benchmark"]["skipped"]


def test_launch_says_whether_the_file_is_there(project):
    cfg = {"settings": {"gate_benchmark": BLOCK}}
    assert "V8.pt" in launch.published_line(cfg) and "20 games against md-v1" in launch.published_line(cfg)
    _others(project)
    assert launch.published_line(cfg).startswith("WARNING")
    assert launch.published_line({"settings": {}}) is None and launch.published_line({}) is None


# ---------------------------------------------------------------------------------------------- the settings
def test_v2s_settings_reach_the_loop_and_v1_has_neither():
    s = models.load(ROOT / "models" / "md-v2.json")
    assert s["gate"]["plateau"] == 20 and s["benchmark"]["gate_pairs"] == 250
    cfg = v2_config()
    o = run.league_options(cfg)
    assert o["plateau"] == 20 and "plateau" not in cfg["gate"]
    assert o["gate_benchmark"] == {"opponent": "md-v1", "opponent_weights_sha256": s["benchmark"]["opponent_weights_sha256"],
                                   "teams": "full", "sheets": "open", "pairs": 250}
    v1 = models.render(V1, run_seed=1, k_updates=1, dev=True)
    assert "settings" not in v1 and run.league_options(v1) == {}
    assert (config().plateau, config().gate_benchmark) == (12, None)


def test_0_or_no_gate_pairs_means_off():
    for change in ({"gate_pairs": 0}, {}):
        s = v2_settings()
        del s["benchmark"]["gate_pairs"], s["gate"]["plateau"]
        s["benchmark"].update(change)
        o = run.league_options(models.render(s, run_seed=1, k_updates=1, dev=True))
        assert "gate_benchmark" not in o and "plateau" not in o


@pytest.mark.parametrize("plateau", [12, 20])
def test_the_run_stops_after_its_own_number_of_misses(tmp_path, plateau):
    lg, _, _ = league(tmp_path / "run", None, gate={}, lose_closed=(), plateau=plateau, round_robin_pairs=0)
    out = lg.run(checks=plateau - 1)
    assert out["ended_by"] == "checks" and lg.state.consecutive_failures == plateau - 1
    assert lg.run()["ended_by"] == "plateau" and lg.state.checks == plateau
    assert f"the run after {plateau} " in (tmp_path / "run" / "plateau-summary.md").read_text()


def test_the_stop_on_one_kind_of_sheets_stays_at_12(tmp_path):
    lg, _, _ = league(tmp_path / "run", None, gate=dict.fromkeys(range(1, 30), 0.8), lose_closed=range(1, 30), plateau=20,
                      round_robin_pairs=0)
    assert lg.run()["ended_by"] == "slice_floor" and lg.state.checks == 12


# ---------------------------------------------------------------------------------------------- status
def test_status_shows_the_newest_self_tests(tmp_path, project):
    lg, _, _ = league(tmp_path / "run", BLOCK)
    lg.run(checks=4)
    lg, _, _ = league(tmp_path / "run", BLOCK, v1=RuntimeError("x" * 300))
    lg.run(checks=1)
    lines = [x for x in status.render(status.status(tmp_path / "run")).splitlines() if "against V1" in x]
    assert len(lines) == 3 and lines[0].startswith("  Check 5 against V1: skipped, RuntimeError: xxx")
    assert lines[1].startswith("  Check 4 against V1: 60.0% of 20 games (") and max(map(len, lines)) <= status.MAX_WIDTH
    off, _, _ = league(tmp_path / "off", None)
    off.run(checks=1)
    assert "against V1" not in status.render(status.status(tmp_path / "off"))
    assert names.published_line({"opponent": "md-v1", "rate": 0.612, "games": 500, "low": 0.568, "high": 0.654}) == \
        "against V1: 61.2% of 500 games (56.8 to 65.4)"


# ---------------------------------------------------------------------------------------------- real games
def test_real_games_against_a_stand_in_v1(tmp_path, project):
    new = model_api.build(model_api.tiny_config(), 1)
    kw = {"run_seed": SEED, "check": 1, "player": play.play_games, "max_in_flight": 4, "log_dir": tmp_path / "workers"}
    block = {**BLOCK, "pairs": 2}
    a, b = (benchmark.at_gate(new, PROFILE, block, **kw) for _ in range(2))
    assert a["games"] == 4 and {**a, "seconds": 0} == {**b, "seconds": 0}


# ---------------------------------------------------------------------------------------------- fewer games for the record
def test_early_self_tests_and_games_for_the_record_at_one_in_three(tmp_path, project):
    """The owner, 2026-12-31: a self-test every 2 hours, V1 and V2 every 6."""
    gates = {1: 0.8, 2: 0.4, 3: 0.5, 4: 0.8, 5: 0.5, 6: 0.5, 7: 0.5, 8: 0.5}
    lg, tr, p = league(tmp_path / "run", BLOCK, gate=gates, lose_closed=(), k_updates=4, first_updates=[1, 2], record_every=3,
                       gate_benchmark_also=[{**BLOCK, "opponent": "md-v1", "pairs": 5}])
    lg.run(checks=8)
    assert [s["updates"] for s in lg.segments] == [1, 2, 4, 4, 4, 4, 4, 4]
    assert [c["check"] for c in lg.checks if "benchmark" in c] == [2, 5, 8]
    assert [len(m["sched"]) for m in p.met] == [20, 10] * 3
    assert [c["benchmark_also"][0]["games"] for c in lg.checks if "benchmark" in c] == [10] * 3
    assert [c["check"] for c in lg.checks if c["yardsticks"]] == [1, 2, 4, 5, 8]        # 1 and 4 were promoted
    assert [r["check"] for r in status.status(tmp_path / "run")["published"]][-2:] == [8, 8]


def test_what_decides_is_the_same_with_fewer_games_for_the_record(tmp_path, project):
    def decided(lg):
        return lg.state.to_json(), lg.best, lg.ratings.to_json(), [(c["vs_best"], c["promoted"]) for c in lg.checks]

    often, _, _ = league(tmp_path / "often", BLOCK)
    seldom, _, _ = league(tmp_path / "seldom", BLOCK, record_every=3)
    often.run(checks=6)
    seldom.run(checks=6)
    assert json.dumps(decided(often), default=str) == json.dumps(decided(seldom), default=str)


def test_the_settings_reach_the_loop_and_are_absent_without_them():
    s = v2_settings()
    s["benchmark"]["gate_pairs"] = 250
    plain = models.render(s, run_seed=1, k_updates=2, dev=True)
    assert not {"first_updates", "record_every", "misses_join", "gate_benchmark_also"} & set(run.league_options(plain))
    also = {k: v for k, v in BLOCK.items() if k != "pairs"}
    s["gate"].update(first_updates=[170, 170], record_every=3, misses_join=True)
    s["benchmark"]["gate_also"] = [also]
    o = run.league_options(models.render(s, run_seed=1, k_updates=2, dev=True))
    assert o["misses_join"] is True and (o["first_updates"], o["record_every"], o["gate_benchmark_also"]) == ([170, 170], 3, [{**also, "pairs": 250}])
    for key, bad in (("first_updates", []), ("first_updates", [0]), ("record_every", 0)):
        with pytest.raises(models.SettingsError, match=key):
            models.check({**s, "gate": {**s["gate"], key: bad}})


def test_a_missed_challenger_joins_the_past_opponents_and_nothing_it_decides_changes(tmp_path, project):
    plain, before, _ = league(tmp_path / "plain", None)
    plain.run(checks=6)
    lg, tr, _ = league(tmp_path / "run", None, misses_join=True)
    lg.run(checks=6)
    assert lg.state.to_json() == plain.state.to_json() and lg.ratings.to_json() == plain.ratings.to_json()
    assert before.opponents == [0, 1, 2] and lg.state.rollbacks == 1           # GATES: 3 is the rollback
    assert tr.opponents == [0, 1, "C2", 2, "C5", "C6"]
    assert sorted(p.name for p in (tmp_path / "run" / "checks").glob("*.pt")) == [f"check-{c:04d}.pt" for c in (2, 5, 6)]
    (tmp_path / "run" / "run-config.json").write_text(json.dumps({"run_seed": SEED}))
    kept = disk._Records(tmp_path / "run")
    assert {f"checks/check-000{c}.pt" for c in (2, 5, 6)} <= kept.required()
    assert kept.deletable("checks/check-0005.pt.optim.pt", 1)
    assert not kept.deletable("checks/check-0005.pt", 1) and kept.deletable("checks/check-0003.pt", 1)
    model, _ = versions.load_version(tmp_path / "run" / "checks" / "check-0005.pt")
    assert model_api.weights_sha256(model) == lg.checks[4]["challenger_sha256"]


def test_it_is_played_and_known_again_after_a_restart(tmp_path):
    from vespasian.league.trainer5 import Trainer5

    def trainer():
        return Trainer5(tmp_path / "t", SEED, model_config=model_api.tiny_config(), device="cpu", opponent_mix={"past_share": 1.0})

    tr = trainer()
    try:
        path = tmp_path / "check-0002.pt"
        versions.save_version(path, tr.model, version=0, training_step=0)
        tr.add_opponent(0, path)
        tr.add_opponent("C2", path)
        assert {tr.mix.next_game()["opponent"] for _ in range(40)} == {0, "C2"}
        saved = json.loads(json.dumps(tr.state(), default=str))
    finally:
        tr.close()
    tr = trainer()
    try:
        tr.restore(saved)
        assert set(tr.paths) == {0, "C2"} and tr.mix.loaded == [0, "C2"] and tr.mix.next_game()["opponent"] in (0, "C2")
        tr.mix.record("C2", 1)
    finally:
        tr.close()
