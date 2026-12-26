"""MD V2 package W10: the benchmark match, the model file's input profile and the bot's use of it (docs/v2-plan.md 2.8 and
package W10). Written before the code.

The games are played by a stand-in for play.play_games with the signature of plan 2.7, so these tests judge the benchmark
and not the models. One test at the end plays a tiny real benchmark, once play_games takes `rules` and `inputs` (W9).
"""
from __future__ import annotations

import json
from fractions import Fraction
from pathlib import Path

import pytest

from tests.v2 import packs
from vespasian import models
from vespasian.league import benchmark, export, model_api, play, schedule, versions
from vespasian.v2 import standin

ROOT = Path(__file__).resolve().parents[2]
TINY = "tests/v2/fixtures/tiny-pack"
V1 = models.load(ROOT / "models" / "md-v1.json")


def v2_settings(**odds) -> dict:
    """models/md-v2.json on the tiny pack, stamped, for the input schema this build has."""
    from vespasian.encoder import schema

    s = packs.judged_v2()
    s["pool"]["universe"] = f"{TINY}/universe.json"
    s["teams"]["pack"] = f"{TINY}/pack.json.gz"
    s["odds"] = {"buckets": f"{TINY}/buckets.json.gz", "buckets_sha256": None, "sets": f"{TINY}/sets.json.gz",
                 "sets_sha256": None, **odds}
    s["inputs"]["schema_version"] = schema.SCHEMA_VERSION
    s["benchmark"]["opponent_weights_sha256"] = s["builder"]["judge_weights_sha256"] = PINNED        # V1 is both
    return models.stamped(s)


V1_SEED = 2
PINNED = model_api.weights_sha256(model_api.build(model_api.tiny_config(), V1_SEED))      # the stand-in V1 of `files`


def make_run(folder: Path, seeds=(1,), best=None, settings=None, schema=None) -> list:
    """What a benchmark reads of a training run: versions made from `seeds`, league.json and settings.json."""
    how = {} if schema is None else {"schema": schema}
    records = [{"version": n, "weights_sha256": standin.make(folder / "versions" / f"V{n}.pt", seed, **how)["weights_sha256"]}
               for n, seed in enumerate(seeds)]
    (folder / "league.json").write_text(json.dumps({"best": len(seeds) - 1 if best is None else best, "records": records}))
    if schema != "v1":                                       # V1's run is older than the settings files
        (folder / "settings.json").write_text(models.dumps(settings or v2_settings()))
    return [folder / "versions" / f"V{n}.pt" for n in range(len(seeds))]


@pytest.fixture(scope="module")
def files(tmp_path_factory):
    d = tmp_path_factory.mktemp("versions")
    return make_run(d / "md-v2-run")[0], make_run(d / "md-v1-run", seeds=(7, V1_SEED), schema="v1")[1]


@pytest.fixture(autouse=True)
def as_on_the_mac(monkeypatch, request):
    """What a real benchmark needs and the cloud lacks: the approved calculator, committed code and a stamped md-v2.json."""
    committed = benchmark._committed
    if request.node.name != "test_a_tiny_real_benchmark":
        monkeypatch.delenv("VESPASIAN_CALC_VERIFY", raising=False)
        monkeypatch.setattr(models, "check_pack", lambda settings, root=None: None)      # the tiny pack is a test pack
        monkeypatch.setattr(benchmark, "_code", lambda: {"commit": "c" * 40, "clean": True})
        monkeypatch.setattr(benchmark, "_committed", lambda name: models.settings_sha256(v2_settings())
                            if name == "md-v2" else committed(name))


class Player:
    """play.play_games of plan 2.7 without games. A wins the first `wins` games it is asked for, then draws `draws`, then
    loses. `change(row, n)` alters the n-th game's row; `tainted` = the numbers of the tainted games; it breaks
    (as a crash would) before game `stop_at`, and leaves out the games in `lose`."""

    def __init__(self, wins=0, draws=0, change=None, tainted=(), stop_at=None, lose=()):
        self.wins, self.draws, self.change = wins, draws, change
        self.tainted, self.stop_at, self.lose = tainted, stop_at, lose
        self.n, self.calls = 0, []

    def __call__(self, a, b, schedule, *, sampling_a="trimmed", sampling_b="trimmed", max_in_flight=1, pool=None,
                 record=False, log_dir=None, rules="open", inputs=None):
        self.calls.append({"schedule": schedule, "pool": pool, "rules": rules, "inputs": inputs,
                           "sampling": (sampling_a, sampling_b), "record": record, "models": (a, b)})
        games, scores, tainted = [], [], 0
        for g in schedule:
            n, self.n = self.n, self.n + 1
            if n == self.stop_at:
                raise RuntimeError("the machine went to sleep")
            tainted += n in self.tainted
            if n in self.lose:
                continue
            row = {"battle_seed": g["battle_seed"], "team_seed": g["team_seed"], "seat_of": g["seat_of"],
                   "reason": "win", "result": {}, "turns": 9, "replays": 0, "teams_ok": True,
                   "logged_seed": play.seed_string(g["battle_seed"]), "rules": rules(g) if callable(rules) else rules,
                   "inputs": {k: v["name"] for k, v in inputs.items()}}
            if self.change:
                self.change(row, n)
            games.append(row)
            scores.append(1 if n < self.wins else 0.5 if n < self.wins + self.draws else 0)
        return {"scores": scores, "games": games, "tainted": tainted, "decisions": 10 * len(games),
                "one_pass_share": 1.0, "device": "cpu"}


@pytest.fixture
def bench(files, tmp_path):
    def go(player, out="out", settings=None, opponent=V1, paths=files, **kw):
        return benchmark.run(*paths, settings or v2_settings(), opponent, out=tmp_path / out, player=player,
                             say=lambda _: None, **kw)
    return go


# ------------------------------------------------------------------------------------------------------ the verdict
def test_550_of_1000_passes_and_549_and_a_half_fails(bench, tmp_path):
    r = bench(Player(wins=549, draws=2))
    assert (r["verdict"], r["pass"], r["valid"], r["problems"]) == ("PASS", True, True, [])
    assert (r["score"], r["games"], r["rate"]) == (550.0, 1000, "11/20")
    assert json.loads((tmp_path / "out" / "benchmark.json").read_text()) == r
    r = bench(Player(wins=549, draws=1), "low")
    assert (r["verdict"], r["pass"], r["valid"], r["score"]) == ("FAIL", False, True, 549.5)
    assert Fraction(r["rate"]) == Fraction(1099, 2000)


def test_the_result_names_what_was_played(bench, files):
    p = Player(wins=600)
    r = bench(p)
    games = schedule.schedule(r["seed"], "final", 0, 500)
    assert [g for c in p.calls for g in c["schedule"]] == games
    assert r["schedule_sha256"] == schedule.fingerprint(games) and r["commit"] == "c" * 40
    a, b = r["seats"]["A"], r["seats"]["B"]
    assert [s["weights_sha256"] for s in (a, b)] == [versions.read_meta(f)["weights_sha256"] for f in files]
    assert [s["profile"]["name"] for s in (a, b)] == ["md-v2", "md-v1"]
    assert [s["settings_sha256"] for s in (a, b)] == [models.settings_sha256(v2_settings()), models.settings_sha256(V1)]
    assert (r["tainted"], r["replayed"], r["teams"], r["sheets"]) == (0, 0, "full", "open")
    for c in p.calls:
        assert c["pool"] == "full" and c["rules"] == "open" and c["sampling"] == ("trimmed", "trimmed") and c["record"]
        assert c["inputs"] == {"A": models.profile(v2_settings()), "B": models.profile(V1)}


def test_replayed_games_are_counted_and_do_not_spoil_the_match(bench):
    r = bench(Player(wins=600, change=lambda row, n: row.update(replays=1) if n < 3 else None))
    assert r["pass"] and r["replayed"] == 3


def _set(at=5, **kw):
    return lambda row, n: row.update(kw) if n == at else None


@pytest.mark.parametrize("fault, words", [
    ({"tainted": {999}}, "tainted"), ({"lose": {500}}, "missing"), ({"change": _set(rules="closed")}, "sheets"),
    ({"change": _set(teams_ok=False)}, "scheduled teams"), ({"change": _set(logged_seed="x")}, "scheduled teams"),
    ({"change": _set(battle_seed=1)}, "missing"), ({"change": _set(seat_of={"A": "p2", "B": "p2"})}, "scheduled"),
    ({"change": _set(inputs={"A": "md-v2", "B": "md-v2"})}, "inputs"),
    ({"change": lambda row, n: row.pop("rules")}, "sheets"), ({"change": lambda row, n: row.pop("inputs")}, "inputs"),
])
def test_a_match_with_a_fault_is_not_valid_and_never_a_pass(bench, fault, words):
    r = bench(Player(wins=1000, **fault))
    assert (r["verdict"], r["pass"], r["valid"]) == ("NOT VALID", False, False)
    assert any(words in p for p in r["problems"]), r["problems"]


@pytest.mark.parametrize("what, words", [
    ("pairs", "500 pairs"), ("seed", "given by hand"), ("no pin", "is null"), ("other pin", "is not the one the settings name"),
    ("bar", "min_rate"), ("mixed", "sheets"), ("teams", "teams"), ("verify", "calculator"),
    ("dirty", "uncommitted"), ("opponent", "models/md-v1.json"), ("unstamped", "sha256"), ("same", "same weights"),
    ("own settings", "models/md-v2.json")])
def test_a_match_that_is_not_the_agreed_one_is_not_valid(bench, monkeypatch, files, tmp_path, both_sheets, what, words):
    s, kw = v2_settings(), {}
    if what == "pairs":
        kw["pairs"] = 4
    if what == "bar":
        s["benchmark"]["min_rate"] = 0.5
    if what == "seed":
        kw["seed"] = 7
    if what == "no pin":
        s["benchmark"]["opponent_weights_sha256"] = None
    if what == "other pin":
        s["benchmark"]["opponent_weights_sha256"] = s["builder"]["judge_weights_sha256"] = "0" * 64
    if "pin" in what:                                         # launched like this, so nothing was changed after it
        path, = make_run(tmp_path / "pin", settings=s)
        kw["paths"] = (path, files[1])
    if what == "mixed":                                       # both models could play it, but V2's rule is open sheets
        kw = {k: v for k, v in both_sheets.items() if k != "settings"}
        s = both_sheets["settings"]
        s["benchmark"]["sheets"] = "mixed"
    if what == "teams":
        s["benchmark"]["teams"] = models.team_source(s)
    if what == "verify":
        monkeypatch.setenv("VESPASIAN_CALC_VERIFY", "1")
    if what == "dirty":
        monkeypatch.setattr(benchmark, "_code", lambda: {"commit": "c" * 40, "clean": False})
    if what == "opponent":
        kw["opponent"] = {**V1, "ppo": {**V1["ppo"], "lr": 0.1}}
    if what == "own settings":
        s["ppo"]["lr"] = 0.1
    if what == "unstamped":
        s["odds"]["sets_sha256"] = None
    if what == "same":
        standin.make(tmp_path / "twin.pt", 1, schema="v1")
        kw["paths"] = (files[0], tmp_path / "twin.pt")
    r = bench(Player(wins=1000), settings=s, **kw)
    assert (r["verdict"], r["pass"]) == ("NOT VALID", False)
    assert any(words in p for p in r["problems"]), r["problems"]


def test_the_interval_holds_the_rate_and_counts_pairs_not_games():
    lo, hi = benchmark.interval([[1, 0]] * 275 + [[1, 1]] * 137 + [[0, 0]] * 88)
    assert lo < 0.549 < hi and 0.028 < (hi - lo) / 2 < 0.034                       # 3.1 points at 1,000 games
    wide = benchmark.interval([[1, 1]] * 275 + [[0, 0]] * 225)                     # both games of a pair always alike
    assert (wide[1] - wide[0]) > 1.35 * (hi - lo)
    lo, hi = benchmark.interval([[1, 1]] * 4)
    assert lo < 0.8 and hi == 1                                                    # 8 wins of 8 prove little
    assert benchmark.interval([]) is None


# --------------------------------------------------------------------------------- which V1, which V2, which games
def test_the_seed_comes_from_the_two_models_and_the_settings(bench, files, tmp_path):
    r = bench(Player(wins=600))
    a, b = r["seats"]["A"]["weights_sha256"], r["seats"]["B"]["weights_sha256"]
    rule = v2_settings()["benchmark"]
    seats = {"A": {"weights_sha256": a}, "B": {"weights_sha256": b}}
    assert r["seed"] == benchmark.match_seed(seats, rule, 500) and r["seed_given"] is False
    others = [benchmark.match_seed(x, y, n) for x, y, n in (
        ({**seats, "A": {"weights_sha256": "0" * 64}}, rule, 500), ({**seats, "B": {"weights_sha256": "0" * 64}}, rule, 500),
        (seats, {**rule, "min_rate": 0.56}, 500), (seats, rule, 4))]               # a rehearsal shows none of the games
    assert len({r["seed"], *others}) == 5
    assert bench(Player(wins=600), "again")["seed"] == r["seed"]                  # one version, one match
    assert "from both weights" in benchmark.report(r)


def test_pinning_the_opponent(files, tmp_path, capsys):
    f = tmp_path / "s.json"
    s = v2_settings()
    s["benchmark"]["opponent_weights_sha256"] = None
    f.write_text(models.dumps(s))
    args = ["--pin-opponent", "--settings", str(f), "--opponent-settings", str(ROOT / "models" / "md-v1.json"), "--opponent"]
    assert benchmark.main([*args, str(files[1])]) == 0 and PINNED in capsys.readouterr().out
    assert models.load(f) == v2_settings() and f.read_text() == models.dumps(v2_settings())
    assert benchmark.main([*args, str(files[1])]) == 0                             # the same one again changes nothing
    other, = make_run(tmp_path / "other", seeds=(8,), schema="v1")
    assert benchmark.main([*args, str(other)]) == 2 and "already names" in capsys.readouterr().err
    assert benchmark.main([*args, str(files[0])]) == 2                             # V2's own file is no V1
    assert models.load(f) == v2_settings()


def test_only_the_best_version_of_v1s_finished_run_can_be_pinned(files, tmp_path, capsys, monkeypatch):
    from vespasian.ops import pin

    def pin_it(opponent, *more, judge=None):
        s = v2_settings()
        s["benchmark"]["opponent_weights_sha256"] = None
        s["builder"]["judge_weights_sha256"] = judge
        (tmp_path / "s.json").write_text(models.dumps(s))
        code = benchmark.main(["--pin-opponent", "--settings", str(tmp_path / "s.json"), "--opponent-settings",
                               str(ROOT / "models" / "md-v1.json"), "--opponent", str(opponent), *more])
        assert (models.load(tmp_path / "s.json")["benchmark"]["opponent_weights_sha256"] is None) == (code == 2)
        return code, capsys.readouterr().err

    weak = files[1].with_name("V0.pt")                      # an older version of the same run: weaker, so easier to beat
    sha = versions.read_meta(weak)["weights_sha256"]
    code, said = pin_it(weak, judge=sha)
    assert code == 2 and "V0 is not the current best version of the training run md-v1-run, which is V1" in said
    alone = standin_alone(tmp_path, V1_SEED, "v1")
    code, said = pin_it(alone, judge=PINNED)
    assert code == 2 and "--opponent-run" in said
    assert pin_it(alone, "--opponent-run", str(files[1].parents[1]), judge=PINNED)[0] == 0
    # the teams were judged by another V1, or nobody has said by which
    code, said = pin_it(files[1], judge=sha)
    assert code == 2 and "both name md-v1" in said and sha[:12] in said
    code, said = pin_it(files[1])
    assert code == 2 and "judge_weights_sha256 is null" in said
    asked = []
    monkeypatch.setattr(pin, "running", lambda run, bots=True: asked.append((Path(run).name, bots)) or [123])
    code, said = pin_it(files[1], judge=PINNED)
    assert code == 2 and "still going" in said and asked == [("md-v1-run", False)]


def test_settings_that_name_two_versions_of_one_opponent_are_refused():
    s = v2_settings()
    s["benchmark"]["opponent_weights_sha256"] = "0" * 64
    with pytest.raises(models.SettingsError, match="benchmark.opponent_weights_sha256.*both are md-v1"):
        models.check(s)
    s["builder"]["judge"] = "md-v0"                                                # another model judged: no conflict
    models.check(s)


def test_a_match_against_a_weaker_v1_is_no_pass(bench, files, tmp_path):
    """Pinned after the training, before the match: the settings and the run's both name it, and it still does not count."""
    weak = files[1].with_name("V0.pt")
    s = v2_settings()
    s["benchmark"]["opponent_weights_sha256"] = s["builder"]["judge_weights_sha256"] = versions.read_meta(weak)["weights_sha256"]
    path, = make_run(tmp_path / "weak", settings=s)
    r = bench(Player(wins=1000), "weak-out", settings=s, paths=(path, weak))
    assert r["verdict"] == "NOT VALID" and any("the opponent: V0 is not the current best" in p for p in r["problems"])
    assert r["opponent_run"] == {"folder": "md-v1-run", "names": "version", "version": 0, "best": 1}
    # the agreed one, by a file that names no run
    r = bench(Player(wins=1000), "alone", paths=(files[0], standin_alone(tmp_path, V1_SEED, "v1")))
    assert not r["pass"] and any("the opponent: not shown" in p for p in r["problems"])
    s["builder"]["judge_weights_sha256"] = None                                    # nothing says who judged the teams
    assert any("judge_weights_sha256 is null" in p for p in benchmark._not_the_agreed_match(
        s, V1, {"A": {"weights_sha256": "a"}, "B": {"weights_sha256": "b"}}, 500, "production", {"clean": True}, None))


def test_the_opponent_cannot_be_changed_after_the_launch(bench, files, tmp_path):
    launched = v2_settings()
    launched["benchmark"]["opponent_weights_sha256"] = launched["builder"]["judge_weights_sha256"] = "0" * 64
    path, = make_run(tmp_path / "changed", settings=launched)
    player = Player(wins=1000)
    with pytest.raises(benchmark.Refused, match="can't be changed after the launch"):
        bench(player, "changed-out", paths=(path, files[1]))
    assert player.n == 0 and not (tmp_path / "changed-out").exists()


def test_only_the_runs_current_best_version_can_pass(bench, files, tmp_path):
    old, best = make_run(tmp_path / "run", seeds=(5, 6))
    r = bench(Player(wins=1000), "old", paths=(old, files[1]))
    assert r["verdict"] == "NOT VALID" and r["run"] == {"folder": "run", "names": "version", "version": 0, "best": 1}
    assert any("V0 is not the current best" in p and "V1" in p for p in r["problems"])
    r = bench(Player(wins=600), "best", paths=(best, files[1]))
    assert r["pass"] and r["run"] == {"folder": "run", "names": "version", "version": 1, "best": 1}
    assert "the training run run: V1, its current best version" in benchmark.report(r)
    assert [(e["folder"], e["version"], e["verdict"], e["rehearsal"]) for e in r["earlier"]] == [("old", 0, "NOT VALID", False)]
    text = benchmark.report(r)
    assert "another chance" in text and "old: V0" in text and str(tmp_path) not in text
    # another file under the same name, and a file without its run
    standin.make(old, 9)
    r = bench(Player(wins=1000), "swapped", paths=(old, files[1]))
    assert not r["pass"] and any("no version of the training run" in p for p in r["problems"])
    r = bench(Player(wins=1000), "alone", paths=(standin_alone(tmp_path), files[1]))
    assert not r["pass"] and any("--run" in p for p in r["problems"])


def standin_alone(tmp_path, seed=6, schema=None):
    standin.make(tmp_path / "alone.pt", seed, **({} if schema is None else {"schema": schema}))
    return tmp_path / "alone.pt"


def test_the_run_must_have_been_made_with_these_settings(bench, files, tmp_path):
    s = v2_settings()
    s["benchmark"]["opponent_weights_sha256"] = None                               # written in after the launch: no fault
    path, = make_run(tmp_path / "late", settings=s)
    assert bench(Player(wins=600), "late-out", paths=(path, files[1]))["pass"]
    s["ppo"]["lr"] = 0.1
    path, = make_run(tmp_path / "other", settings=s)
    r = bench(Player(wins=600), "other-out", paths=(path, files[1]))
    assert not r["pass"] and any("settings.json" in p for p in r["problems"])


def test_results_beside_it_are_listed_as_they_are_now(bench, tmp_path):
    r = bench(Player(wins=600))
    assert r["earlier"] == [] and "Other results" not in benchmark.report(r)
    bench(Player(wins=4), "rehearsal", pairs=2)
    (tmp_path / "broken").mkdir()
    (tmp_path / "broken" / "benchmark.json").write_text("{")
    again = benchmark.check(tmp_path / "out")
    assert again["pass"] and [e["folder"] for e in again["earlier"]] == ["broken", "rehearsal"]
    assert "(a rehearsal)" in benchmark.report(again) and "can't be read" in benchmark.report(again)


# --------------------------------------------------------------------------------------------- refused before a game
def test_wrong_files_are_refused_before_any_game(bench, files, tmp_path):
    p = Player()
    with pytest.raises(benchmark.Refused, match="md-v1"):                          # the opponent's settings are not V1's
        bench(p, opponent=v2_settings())
    other = v2_settings()
    other["inputs"]["schema_version"] = 9
    with pytest.raises(benchmark.Refused, match="schema"):                         # these weights read other inputs
        bench(p, settings=other)
    changed = v2_settings(buckets_sha256=None)
    changed["odds"]["buckets_sha256"] = "0" * 64
    with pytest.raises(benchmark.Refused, match="buckets.json.gz"):
        bench(p, settings=changed)
    gone = v2_settings()
    gone["odds"]["sets"] = "data/none.json.gz"
    with pytest.raises(benchmark.Refused, match="none.json.gz"):
        bench(p, settings=gone)
    none = v2_settings()
    none["benchmark"] = None
    with pytest.raises(benchmark.Refused, match="benchmark"):
        bench(p, settings=none)
    assert not p.calls and not (tmp_path / "out").exists()


def test_a_player_that_would_ignore_the_rules_or_inputs_is_refused(bench):
    def old(a, b, schedule, *, sampling_a="trimmed", sampling_b="trimmed", max_in_flight=1, pool=None, record=False):
        raise AssertionError("played")
    with pytest.raises(benchmark.Refused, match="rules.*inputs"):
        bench(old)


# ------------------------------------------------------------------------------------------------- stopping, resuming
def test_a_stopped_match_goes_on_where_it_was_and_gives_the_same_result(bench, tmp_path):
    whole = bench(Player(wins=560), "whole")
    with pytest.raises(RuntimeError, match="sleep"):
        bench(Player(wins=560, stop_at=350))
    half = json.loads((tmp_path / "out" / "benchmark.json").read_text())
    assert half["verdict"] == "NOT VALID" and half["games"] == 300 and any("700 games" in p for p in half["problems"])
    p = Player(wins=260)                                                           # games 300 to 559 of the match
    r = bench(p)
    assert p.n == 700 and r["pass"] and {**r, "seconds": 0, "earlier": []} == {**whole, "seconds": 0, "earlier": []}
    assert [e["folder"] for e in r["earlier"]] == ["whole"]
    p = Player()
    assert bench(p) == r and p.n == 0                                              # a finished match is not played again


def test_a_folder_never_mixes_two_matches(bench, files, tmp_path, monkeypatch):
    bench(Player(wins=560))
    before = {f.name: f.read_bytes() for f in (tmp_path / "out").iterdir() if f.is_file()}
    p = Player(wins=1000)
    with pytest.raises(benchmark.Refused, match="seed_given"):
        bench(p, seed=1)
    with pytest.raises(benchmark.Refused, match="pairs"):
        bench(p, pairs=600)
    standin.make(tmp_path / "other.pt", 9)
    with pytest.raises(benchmark.Refused, match="seats.A.weights_sha256"):
        bench(p, paths=(tmp_path / "other.pt", files[1]))
    s = v2_settings()
    s["ppo"]["lr"] = 0.1
    with pytest.raises(benchmark.Refused, match="seats.A.settings_sha256"):
        bench(p, settings=s)
    monkeypatch.setattr(benchmark, "_code", lambda: {"commit": "d" * 40, "clean": True})
    with pytest.raises(benchmark.Refused, match="commit"):
        bench(p)
    assert not p.calls
    assert before == {f.name: f.read_bytes() for f in (tmp_path / "out").iterdir() if f.is_file()}
    (tmp_path / "mine").mkdir()
    (tmp_path / "mine" / "notes.txt").write_text("mine")
    with pytest.raises(benchmark.Refused, match="not empty"):
        bench(p, "mine")


def test_two_runs_in_one_folder_at_once_are_refused(bench):
    def second(row, n):
        if n == 0:
            with pytest.raises(benchmark.Refused, match="another"):
                bench(Player())

    assert bench(Player(wins=600, change=second))["pass"]


def test_a_changed_result_file_is_found(bench, tmp_path):
    out = tmp_path / "out"
    r = bench(Player(wins=540))
    assert benchmark.check(out) == r
    (out / "benchmark.json").write_text(json.dumps({**r, "pass": True, "verdict": "PASS"}))
    with pytest.raises(benchmark.Refused, match="benchmark.json"):
        benchmark.check(out)
    bench(Player())                                                                # a re-run writes the true one again
    assert benchmark.check(out)["verdict"] == "FAIL"
    plan = json.loads((out / "plan.json").read_text())
    (out / "plan.json").write_text(json.dumps({**plan, "commit": "e" * 40}))
    with pytest.raises(benchmark.Refused, match="plan"):
        benchmark.check(out)


# ------------------------------------------------------------------------------------------- the report-only match
@pytest.fixture
def both_sheets(tmp_path):
    """An opponent that can play closed sheets too: V2 itself, with other weights."""
    theirs, = make_run(tmp_path / "b", seeds=(3,))
    s = v2_settings()
    s["benchmark"].update(opponent="md-v2",
                          opponent_weights_sha256=versions.read_meta(theirs)["weights_sha256"])
    path, = make_run(tmp_path / "a", settings=s)                                   # the run was launched with this opponent
    return {"paths": (path, theirs), "settings": s, "opponent": s}


def test_the_pack_match_gives_open_and_closed_and_common_and_rare_apart(bench, both_sheets):
    p = Player(wins=4 + 8)
    r = bench(p, pairs=8, also="pack", seed=4, **both_sheets)       # a seed that draws both kinds of teams from the tiny pack
    assert r["games"] == 16 and r["score"] == 12                                   # the main match alone
    k = r["pack"]
    assert (k["games"], k["score"], k["problems"]) == (16, 0, [])
    call = p.calls[-1]
    assert call["pool"] == f"pack:{TINY}/pack.json.gz" and call["inputs"]["B"]["name"] == "md-v2"
    rules = [call["rules"](g) for g in call["schedule"]]
    assert rules == ["open"] * 4 + ["closed"] * 4 + ["open"] * 4 + ["closed"] * 4   # whole pairs, both seatings each
    assert not {g["battle_seed"] for g in call["schedule"]} & {g["battle_seed"] for g in p.calls[0]["schedule"]}
    assert k["by_sheets"]["open"]["games"] == k["by_sheets"]["closed"]["games"] == 8
    assert sum(k["by_teams"][t]["games"] for t in ("common", "rare")) == 16
    text = benchmark.report(r)
    assert all(w in text for w in ("NOT VALID", "open sheets", "closed sheets", "common teams", "rare teams", "95%"))


def test_a_later_model_can_be_held_to_mixed_sheets(bench, both_sheets, files, tmp_path, monkeypatch):
    """Its settings choose; pairs and bar stay. md-v2 itself can't (see `mixed` above)."""
    s = {**both_sheets["settings"], "name": "md-v3"}
    s["benchmark"] = {**s["benchmark"], "sheets": "mixed", "teams": models.team_source(both_sheets["opponent"])}
    committed = benchmark._committed
    monkeypatch.setattr(benchmark, "_committed", lambda n: models.settings_sha256(s) if n == "md-v3" else
                        models.settings_sha256(both_sheets["opponent"]) if n == "md-v2" else committed(n))
    path, = make_run(tmp_path / "v3", settings=s)
    kw = {"settings": s, "opponent": both_sheets["opponent"], "paths": (path, both_sheets["paths"][1])}
    p = Player(wins=550)
    r = bench(p, **kw)
    assert r["pass"] and r["sheets"] == "mixed", r["problems"]
    assert r["by_sheets"]["open"]["games"] == r["by_sheets"]["closed"]["games"] == 500
    assert "closed sheets" in benchmark.report(r)
    assert not bench(Player(wins=549), "low", **kw)["pass"]
    s["benchmark"]["min_rate"] = 0.5
    r = bench(Player(wins=1000), "bar", **kw)
    assert not r["pass"] and any("min_rate" in x for x in r["problems"])
    s["benchmark"].update(opponent="md-v1", opponent_weights_sha256=PINNED)
    path, = make_run(tmp_path / "against-v1", settings=s)
    with pytest.raises(benchmark.Refused, match="open sheets only"):               # V1 can't play closed sheets
        bench(Player(), "v1", settings=s, paths=(path, files[1]))


def test_an_open_only_opponent_plays_the_pack_match_open(bench):
    p = Player(wins=550)
    r = bench(p, also="pack")
    assert r["pass"] and set(r["pack"]["by_sheets"]) == {"open"} and r["pack"]["sheets"] == "open"


def test_a_fault_in_the_pack_match_is_shown_and_does_not_touch_the_verdict(bench):
    r = bench(Player(wins=550, tainted={1500}), also="pack")
    assert r["pass"] and any("tainted" in p for p in r["pack"]["problems"])


# --------------------------------------------------------------------------------------------------- the command
def test_the_command(files, tmp_path, capsys, monkeypatch):
    (tmp_path / "s.json").write_text(models.dumps(v2_settings()))
    args = ["--model", str(files[0]), "--settings", str(tmp_path / "s.json"), "--opponent", str(files[1]),
            "--opponent-settings", str(ROOT / "models" / "md-v1.json"), "--out"]
    for wins, code, word in ((550, 0, "PASS"), (549, 1, "FAIL")):
        monkeypatch.setattr(play, "play_games", Player(wins=wins))
        out = str(tmp_path / f"w{wins}")
        assert benchmark.main([*args, out]) == code
        assert f"VERDICT: {word}" in capsys.readouterr().out
        assert benchmark.main(["--check", out]) == code
    monkeypatch.setattr(play, "play_games", Player(wins=1000, tainted={3}))
    assert benchmark.main([*args, str(tmp_path / "bad")]) == 3
    monkeypatch.setattr(play, "play_games", Player(wins=1000))
    short = str(tmp_path / "short")
    assert benchmark.main([*args, short, "--pairs", "4"]) == 0                     # a rehearsal: its end is no error,
    assert "VERDICT: NOT VALID" in capsys.readouterr().out
    assert benchmark.main(["--check", short]) == 3                                 # and --check never takes it for a pass
    assert benchmark.main([*args, short, "--seed", "8"]) == 2
    assert "refused" in capsys.readouterr().err
    monkeypatch.setattr(play, "play_games", Player(wins=1000))
    assert benchmark.main([*args, str(tmp_path / "seeded"), "--seed", "8"]) == 0       # 500 pairs, but games chosen by hand
    assert "given by hand" in capsys.readouterr().out and benchmark.main(["--check", str(tmp_path / "seeded")]) == 3

    def broken(*a, rules, inputs, **kw):
        raise play.UnplayableGame("game 5 was discarded 4 times", {})
    monkeypatch.setattr(play, "play_games", broken)
    assert benchmark.main([*args, str(tmp_path / "broken")]) == 3
    assert "game 5" in capsys.readouterr().err and benchmark.main(["--check", str(tmp_path / "broken")]) == 3


# ----------------------------------------------------------------------------------------- the model file's profile
@pytest.fixture
def exported(files, tmp_path):
    def go(settings, name="m.safetensors"):
        dest = tmp_path / name
        export.export_version(files[0], dest, settings=settings)
        return dest
    return go


def test_a_model_file_names_its_inputs_and_settings(exported):
    from vespasian.league import sources

    s = v2_settings()
    model, meta = sources.from_file(exported(s))
    assert meta["input_profile"] == models.profile(s) == model.input_profile
    assert meta["settings_sha256"] == models.settings_sha256(s)


def test_settings_without_checksums_get_the_files_own(exported):
    s = v2_settings()
    s["odds"].update(buckets_sha256=None, sets_sha256=None)
    assert export.load_model_file(exported(s))[1]["input_profile"] == models.profile(v2_settings())


def test_a_model_file_without_the_new_metadata_is_v1s(files, tmp_path):
    from vespasian.league import sources

    export.export_version(files[1], tmp_path / "v1.safetensors")
    model, meta = sources.from_file(tmp_path / "v1.safetensors")
    assert meta["input_profile"]["name"] == model.input_profile["name"] == "md-v1"
    assert meta["input_profile"]["buckets"] == "data/bucket-table.json.gz"


@pytest.mark.parametrize("which", ["buckets", "sets"])
def test_a_model_whose_odds_file_is_missing_or_changed_is_refused(exported, tmp_path, which):
    from vespasian.league import sources

    f = tmp_path / f"{which}.json.gz"
    f.write_bytes((ROOT / TINY / f"{which}.json.gz").read_bytes())
    dest = exported(v2_settings(**{which: str(f)}))
    sources.from_file(dest)
    f.write_bytes(f.read_bytes() + b"x")
    with pytest.raises(sources.ModelSourceError, match=f.name):
        sources.from_file(dest)
    f.unlink()
    with pytest.raises(sources.ModelSourceError, match=f.name):
        sources.from_file(dest)


def test_a_damaged_profile_is_refused(exported, tmp_path):
    from tests.phase10.test_export10 import edit_meta

    dest = exported(v2_settings())
    for change in (lambda m: m.update(input_profile=3), lambda m: m["input_profile"].pop("closed"),
                   lambda m: m["input_profile"].update(sets=None, sets_sha256=None),
                   lambda m: m["input_profile"].update(buckets_sha256=None), lambda m: m.pop("settings_sha256")):
        with pytest.raises(export.ModelFileError, match="input_profile|settings_sha256"):
            export.load_model_file(edit_meta(dest, tmp_path / "bad.safetensors", change))


@pytest.mark.parametrize("stamp", ["phase4-schema2:abc:wire1", "phase4-schema1:000000000000:wire1", "phase4-schema1",
                                   "phase4-schema1:83a519130095:wire2", None])
def test_only_v1s_own_stamp_makes_a_file_without_a_profile_v1s(stamp):
    """Number 1 alone is not enough: other inputs could be called version 1 too."""
    from vespasian.league import sources

    meta = {} if stamp is None else {"schema_version": stamp}
    with pytest.raises(export.ModelFileError, match="input_profile"):
        export.profile_of(meta, "m.safetensors")
    assert sources._profile(None, meta) is None
    assert export.V1_STAMP == standin.V1_SCHEMA
    assert export.profile_of({"schema_version": standin.V1_SCHEMA}, "m")["name"] == "md-v1"


def test_a_v2_model_file_whose_metadata_was_taken_out_is_refused(exported, files, tmp_path):
    from tests.phase10.test_export10 import edit_meta

    def strip(m):
        del m["input_profile"], m["settings_sha256"]
    with pytest.raises(export.ModelFileError, match="not V1"):
        export.load_model_file(edit_meta(exported(v2_settings()), tmp_path / "bare.safetensors", strip))


def test_export_finds_the_settings_of_the_run(files, tmp_path, capsys):
    run = tmp_path / "run"
    (run / "versions").mkdir(parents=True)
    (run / "versions" / "V0.pt").write_bytes(files[0].read_bytes())
    s = v2_settings()
    (run / "settings.json").write_text(models.dumps(s))
    out = tmp_path / "x.safetensors"
    assert export.main([str(run / "versions" / "V0.pt"), str(out)]) == 0           # the smoke check's form
    assert json.loads(capsys.readouterr().out)["input_profile"] == "md-v2"
    assert export.load_model_file(out)[1]["settings_sha256"] == models.settings_sha256(s)
    from vespasian.league import sources

    assert sources.version(run, 0)[0].input_profile["name"] == "md-v2"             # and the bot, playing from the run
    (tmp_path / "v1.json").write_text(models.dumps(V1))
    assert export.main([str(files[1]), str(tmp_path / "y.safetensors"), "--settings", str(tmp_path / "v1.json")]) == 0
    assert export.load_model_file(tmp_path / "y.safetensors")[1]["input_profile"]["name"] == "md-v1"


def test_the_benchmark_takes_model_files_and_checks_their_settings(bench, exported, files):
    s = v2_settings()
    dest = exported(s)
    r = bench(Player(wins=600), paths=(dest, files[1]), run_dir=files[0].parents[1])
    assert r["pass"]
    r = bench(Player(wins=600), "no-run", paths=(dest, files[1]))                  # a model file says of no run what it is
    assert not r["pass"] and any("--run" in p for p in r["problems"])
    s["ppo"]["lr"] = 0.1
    with pytest.raises(benchmark.Refused, match="settings_sha256"):
        bench(Player(), "other", settings=s, paths=(dest, files[1]))


# ------------------------------------------------------------------------------------------------------- the bot
def test_the_brain_tells_the_client_the_models_profile(exported, tmp_path, monkeypatch):
    import socket

    monkeypatch.syspath_prepend(str(ROOT / "showdown-live"))
    from showdown_live import brain
    from vespasian.league import sources
    from vespasian.bridge import protocol

    model, _ = sources.from_file(exported(v2_settings()))
    b = brain.Brain(model, games_dir=tmp_path / "games")
    with brain.serve(b) as srv, socket.create_connection((srv.host, srv.port)) as c:
        c.sendall(protocol.encode({"t": "profile"}))
        got = protocol.FrameDecoder().feed(c.recv(1 << 16))
    p = list(got)[0]["profile"]
    assert p["name"] == "md-v2" and p["closed"] == "believed"
    assert p["buckets"] == str(ROOT / TINY / "buckets.json.gz") and p["sets"] == str(ROOT / TINY / "sets.json.gz")


def test_a_model_switched_in_brings_its_own_profile(exported, tmp_path, monkeypatch):
    """The bot changes to a new version, or another model, between games; its client then asks for the profile again."""
    import socket

    monkeypatch.syspath_prepend(str(ROOT / "showdown-live"))
    from showdown_live import brain
    from vespasian.bridge import protocol
    from vespasian.league import sources

    v2, _ = sources.from_file(exported(v2_settings()))
    v1 = sources.load("golden")[0]
    v1.input_profile = None
    b = brain.Brain(v1, games_dir=tmp_path / "games")

    def asked(srv):
        with socket.create_connection((srv.host, srv.port)) as c:
            c.sendall(protocol.encode({"t": "profile"}))
            return list(protocol.FrameDecoder().feed(c.recv(1 << 16)))[0]["profile"]

    with brain.serve(b) as srv:
        assert asked(srv) is None
        b.use(v2)
        got = asked(srv)
        assert got["name"] == "md-v2" and got["closed"] == "believed" and b.counter is not None
        b.use(v1)
        assert asked(srv) is None


# -------------------------------------------------------------------------------------------- one real benchmark
@pytest.mark.skipif(not benchmark.takes_profiles(play.play_games),
                    reason="play.play_games does not take `rules` and `inputs` yet (docs/v2-plan.md, package W9)")
def test_a_tiny_real_benchmark(files, tmp_path):
    r = benchmark.run(*files, v2_settings(), V1, out=tmp_path / "out", pairs=2, also="pack",
                      say=lambda _: None)
    assert r["verdict"] == "NOT VALID" and r["games"] == 4 and r["pack"]["games"] == 4
    assert r["tainted"] == r["pack"]["tainted"] == 0 and r["pack"]["problems"] == []
    assert not [p for p in r["problems"] if "games" in p], r["problems"]           # only what a rehearsal always says
    assert r["seats"]["A"]["profile"]["name"] != r["seats"]["B"]["profile"]["name"]
    assert benchmark.check(tmp_path / "out") == r
