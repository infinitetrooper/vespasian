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

from vespasian import models
from vespasian.league import benchmark, export, play, schedule
from vespasian.v2 import standin

ROOT = Path(__file__).resolve().parents[2]
TINY = "tests/v2/fixtures/tiny-pack"
SEED = 7101
V1 = models.load(ROOT / "models" / "md-v1.json")


def v2_settings(**odds) -> dict:
    """models/md-v2.json on the tiny pack, stamped, for the input schema this build has."""
    from vespasian.encoder import schema

    s = models.load(ROOT / "models" / "md-v2.json")
    s["pool"]["universe"] = f"{TINY}/universe.json"
    s["teams"]["pack"] = f"{TINY}/pack.json.gz"
    s["odds"] = {"buckets": f"{TINY}/buckets.json.gz", "buckets_sha256": None, "sets": f"{TINY}/sets.json.gz",
                 "sets_sha256": None, **odds}
    s["inputs"]["schema_version"] = schema.SCHEMA_VERSION
    return models.stamped(s)


@pytest.fixture(scope="module")
def files(tmp_path_factory):
    d = tmp_path_factory.mktemp("versions")
    standin.make(d / "v2.pt", 1)
    standin.make(d / "v1.pt", 2, schema="v1")
    return d / "v2.pt", d / "v1.pt"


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
    def go(player, out="out", settings=None, opponent=V1, seed=SEED, paths=files, **kw):
        return benchmark.run(*paths, settings or v2_settings(), opponent, seed=seed, out=tmp_path / out, player=player,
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
    games = schedule.schedule(SEED, "final", 0, 500)
    assert [g for c in p.calls for g in c["schedule"]] == games
    assert r["schedule_sha256"] == schedule.fingerprint(games) and r["seed"] == SEED and r["commit"] == "c" * 40
    a, b = r["seats"]["A"], r["seats"]["B"]
    from vespasian.league import versions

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
    ("pairs", "500 pairs"), ("bar", "min_rate"), ("closed", "sheets"), ("teams", "teams"), ("verify", "calculator"),
    ("dirty", "uncommitted"), ("opponent", "models/md-v1.json"), ("unstamped", "sha256"), ("same", "same weights"),
    ("own settings", "models/md-v2.json")])
def test_a_match_that_is_not_the_agreed_one_is_not_valid(bench, monkeypatch, files, tmp_path, what, words):
    s, kw = v2_settings(), {}
    if what == "pairs":
        kw["pairs"] = 4
    if what == "bar":
        s["benchmark"]["min_rate"] = 0.5
    if what == "closed":
        s["benchmark"]["sheets"] = "closed"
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
    assert p.n == 700 and r["pass"] and {**r, "seconds": 0} == {**whole, "seconds": 0}
    p = Player()
    assert bench(p) == r and p.n == 0                                              # a finished match is not played again


def test_a_folder_never_mixes_two_matches(bench, files, tmp_path, monkeypatch):
    bench(Player(wins=560))
    before = {f.name: f.read_bytes() for f in (tmp_path / "out").iterdir() if f.is_file()}
    p = Player(wins=1000)
    with pytest.raises(benchmark.Refused, match="seed"):
        bench(p, seed=SEED + 1)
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
def both_sheets(monkeypatch, files, tmp_path):
    """An opponent that can play closed sheets too: V2 itself, with other weights."""
    standin.make(tmp_path / "b.pt", 3)
    s = v2_settings()
    s["benchmark"]["opponent"] = "md-v2"
    return {"paths": (files[0], tmp_path / "b.pt"), "settings": s, "opponent": s}


def test_the_pack_match_gives_open_and_closed_and_common_and_rare_apart(bench, both_sheets):
    p = Player(wins=4 + 8)
    r = bench(p, pairs=8, also="pack", seed=3, **both_sheets)       # a seed that draws both kinds of teams from the tiny pack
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
            "--opponent-settings", str(ROOT / "models" / "md-v1.json"), "--seed", "7", "--out"]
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
    assert benchmark.main([*args[:-3], "--seed", "8", "--out", short]) == 2
    assert "refused" in capsys.readouterr().err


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


def test_a_v2_file_that_lost_its_profile_is_not_taken_for_v1(monkeypatch):
    with pytest.raises(export.ModelFileError, match="input_profile"):
        export.profile_of({"schema_version": "phase4-schema2:abc:wire1"}, "m.safetensors")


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
    r = bench(Player(wins=600), paths=(dest, files[1]))
    assert r["pass"]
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


# -------------------------------------------------------------------------------------------- one real benchmark
@pytest.mark.skipif(not benchmark.takes_profiles(play.play_games),
                    reason="play.play_games does not take `rules` and `inputs` yet (docs/v2-plan.md, package W9)")
def test_a_tiny_real_benchmark(files, tmp_path):
    r = benchmark.run(*files, v2_settings(), V1, seed=SEED, out=tmp_path / "out", pairs=2, also="pack",
                      say=lambda _: None)
    assert r["verdict"] == "NOT VALID" and r["games"] == 4 and r["pack"]["games"] == 4
    assert r["tainted"] == r["pack"]["tainted"] == 0 and r["pack"]["problems"] == []
    assert not [p for p in r["problems"] if "games" in p], r["problems"]           # only what a rehearsal always says
    assert r["seats"]["A"]["profile"]["name"] != r["seats"]["B"]["profile"]["name"]
    assert benchmark.check(tmp_path / "out") == r
