"""The scoring of trial models (vespasian/score/, docs/scoring.md): the arithmetic on made-up numbers, and whole games with tiny models."""
from __future__ import annotations

import json
import math

import numpy as np
import pytest

from vespasian.league import model_api, versions
from vespasian.rsbattles.build import LIBRARY
from vespasian.score import games, measure, positions, rating, report

built = pytest.mark.skipif(not LIBRARY.exists(), reason="the library of V3's games is not built")


# ------------------------------------------------------------------------------------------------ rating
def test_a_rating_is_the_one_that_explains_the_scores():
    members = {"weak": 700.0, "strong": 900.0}
    expect = {k: 1 / (1 + 10 ** ((v - 820) / 400)) for k, v in members.items()}
    assert rating.rate(sum(expect.values()) / 2, list(members.values()), 1000) == pytest.approx(820, abs=1e-6)


def test_a_model_that_wins_or_loses_everything_still_gets_a_rating():
    low, high = rating.rate(0.0, [700.0, 900.0], 100), rating.rate(1.0, [700.0, 900.0], 100)
    assert math.isfinite(low) and math.isfinite(high) and low < 0 < 1200 < high


def test_the_range_covers_the_true_rating_as_often_as_it_says():
    rng, members, hits = np.random.default_rng(3), [700.0, 850.0, 950.0], 0
    p = np.array([1 / (1 + 10 ** ((m - 800) / 400)) for m in members])
    for _ in range(400):
        pairs = (rng.random((300, 3, 2)) < p[None, :, None]).mean(2)
        r, z = rating.rated(pairs, members, 2)
        hits += abs(r - 800) < 1.96 * np.sqrt((z ** 2).sum())
    assert 0.92 <= hits / 400 <= 0.98


def test_strengths_come_back_from_a_round_robin_and_keep_the_anchor():
    true = {"a": 700.0, "b": 850.0, "c": 948.0}
    cells = {(x, y): (100000 / (1 + 10 ** ((true[y] - true[x]) / 400)), 100000) for x in true for y in true if x < y}
    got = rating.strengths(cells, "c", 948.0)
    assert got["c"] == 948.0 and all(abs(got[k] - true[k]) < 1 for k in true)


# ------------------------------------------------------------------------------------------------ measures
def test_a_guess_is_scored_for_the_turn_and_for_each_pokemon():
    joint = np.array([[0, 0], [0, 1], [1, 0], [1, 1]])
    q, p = np.array([.4, .1, .2, .3]), np.array([.5, 0, 0, .5])
    g = measure.guess(np.log(q), p, 3, joint)
    assert g["hit"] == 0 and g["loss"] == pytest.approx(-math.log(.3))
    assert g["excess"] == pytest.approx(.5 * math.log(.5 / .4) + .5 * math.log(.5 / .3))
    # slot a: .5 and .5, the first is guessed; slot b: .6 for option 0. The real choice was option 1 of both
    assert (g["mons"], g["mon_hits"]) == (2, 0)
    assert measure.guess(np.log(q), p, 0, joint)["mon_hits"] == 2


def test_a_pokemon_with_one_option_is_not_counted():
    g = measure.guess(np.log([.6, .4]), np.array([1., 0]), 0, np.array([[0, 0], [1, 0]]))
    assert (g["mons"], g["mon_hits"]) == (1, 1)


def test_being_too_sure_is_taken_out_of_what_a_model_knows():
    """The same knowledge, said twice as surely: a worse loss, the same `known`. A model that knows nothing gains nothing."""
    rng, rows = np.random.default_rng(1), {k: np.zeros((400, len(measure.COLUMNS))) for k in ("right", "sure", "none")}
    for i in range(400):
        p = rng.dirichlet(np.ones(8))
        choice = int(rng.choice(8, p=p))
        for k, scores in (("right", np.log(p)), ("sure", 2 * np.log(p)), ("none", np.zeros(8))):
            measure.add_guess(rows[k][i], measure.guess(scores, p, choice, None), False)
    unit = np.arange(400) // 2
    excess, known = ({k: f(r).mean() for k, r in rows.items()} for f in (lambda r: r[:, measure.AT["turn_excess"]], lambda r: measure.known(r, unit)))
    assert excess["sure"] > .1 and known["sure"] == pytest.approx(0, abs=1e-9) and known["right"] == pytest.approx(0, abs=1e-9)
    assert known["none"] == pytest.approx(excess["none"]) and known["none"] > .3


def test_a_perfect_reader_has_no_excess_loss():
    p = np.array([.7, .3])
    assert measure.guess(np.log(p), p, 0, None)["excess"] == pytest.approx(0)


def test_the_judge_error_takes_out_the_luck():
    rng, true = np.random.default_rng(1), np.full(20000, .7)
    wins = rng.binomial(16, true)
    assert measure.judge_error(true, wins, 16).mean() == pytest.approx(0, abs=.002)
    assert measure.judge_error(true + .2, wins, 16).mean() == pytest.approx(.04, abs=.002)


def test_a_ratio_and_its_influence():
    num, den = np.array([1., 2, 3]), np.array([2., 2, 2])
    r, z = measure.ratio(num, den)
    assert r == 1 and z.sum() == pytest.approx(0) and z == pytest.approx([-1 / 6, 0, 1 / 6])


def test_how_often_it_is_right_when_sure():
    row = np.zeros(len(measure.COLUMNS))
    for turn, value, won in ((3, .97, 1), (3, .02, 1), (3, .9, 1), (0, .99, 1)):
        measure.add_judge(row, turn, value, won, float("nan"))
    assert (row[measure.AT["sure_n"]], row[measure.AT["sure_right"]]) == (2, 1)


def test_the_effect_of_a_switch_comes_back_from_a_crossed_trial(tmp_path):
    """16 runs, 7 switches, luck of 7 points a run: the range must hold the true effects about 95 times in 100."""
    rng, hits, of = np.random.default_rng(2), 0, 0
    base = np.array([[(i >> b) & 1 for b in range(4)] for i in range(16)])
    x = np.column_stack([base, base[:, 0] ^ base[:, 1] ^ base[:, 2], base[:, 1] ^ base[:, 2] ^ base[:, 3], base[:, 0] ^ base[:, 2] ^ base[:, 3]])
    true = np.array([20, 0, -15, 5, 0, 30, 0])
    for _ in range(60):
        y = 800 + x @ true + rng.normal(0, 7, 16)
        (tmp_path / "scores.json").write_text(json.dumps({f"r{i}/final": {
            "rating": {"value": v, "low": v, "high": v}, "run": {"switches": {f"s{j}": bool(b) for j, b in enumerate(x[i])}}} for i, v in enumerate(y)}))
        got = report.switches(tmp_path)["rating"]
        hits += sum(abs(got[f"s{j}"][0] - t) < got[f"s{j}"][1] for j, t in enumerate(true))
        of += 7
    assert .92 <= hits / of <= .98 and "| Rating |" in report.switches_table({"rating": got})


def test_the_switches_lead_with_the_guess_on_the_fixed_games():
    row = {"a": (0.1, 0.05)}
    lines = report.switches_table({"other": row, "itself_guess_known": row, "rating": row, "fixed_guess_known": row}).splitlines()[4:]
    assert [x.split(":")[0].split(" |")[0].strip("| ") for x in lines] == ["Fixed", "Rating", "Itself", "other"]


# ------------------------------------------------------------------------------------------------ whole games
@pytest.fixture(scope="module")
def tiny(tmp_path_factory):
    d = tmp_path_factory.mktemp("models")
    for k in (1, 2):
        versions.save_version(d / f"m{k}.pt", model_api.build(model_api.tiny_config(), seed=k), version=k, training_step=k)
    return d


@built
def test_the_same_games_come_back_whatever_else_is_played(tiny):
    a, b = (games.load(tiny / f"m{k}.pt") for k in (1, 2))
    whole = games.match(a, b, 0, 6, seed=5, reference=b)
    parts = np.concatenate([games.match(a, b, 0, 2, seed=5, reference=b), games.match(a, b, 2, 6, seed=5, reference=b)])
    assert whole.shape == (12, len(measure.COLUMNS)) and np.allclose(whole, parts, atol=1e-3)
    c = {k: whole[:, i] for i, k in enumerate(measure.COLUMNS)}
    assert set(c["score"]) <= {0, .5, 1} and c["closed"].tolist() == [0] * 4 + [1] * 4 + [0] * 4
    assert (c["turn_n"] > 0).all() and (c["turn_hit"] <= c["turn_n"]).all() and (c["turn_excess"] > 0).all()
    assert (c["preview_n"] == 1).all() and (c["judge0_n"] == 1).all()


@built
def test_seats_and_teams_are_swapped_and_the_score_is_the_first_models(tiny):
    a, b = (games.load(tiny / f"m{k}.pt") for k in (1, 2))
    here, there = (games.match(x, y, 0, 20, seed=5, closed=False)[:, 0] for x, y in ((a, b), (b, a)))
    assert 0 < here.mean() < 1 and not np.array_equal(here, there)
    listed = games.listed(0, 2, 5, True)
    assert listed[0]["teams"] == listed[1]["teams"][::-1] and listed[0]["seat"] == listed[1]["seat"] != listed[2]["seat"]


@built
def test_an_open_only_model_is_refused_a_closed_game(tiny):
    a, b = (games.load(tiny / f"m{k}.pt") for k in (1, 2))
    b.open_only = True
    with pytest.raises(ValueError, match="open sheets"):
        games.match(a, b, 0, 4, seed=5)
    assert len(games.match(a, b, 0, 2, seed=5, closed=False)) == 4


@built
def test_fixed_positions_are_read_back_and_scored(tiny, tmp_path):
    m = games.load(tiny / "m1.pt")
    positions.make(m, 0, 6, seed=9, to=tmp_path / "set.npz")
    s = positions.read(tmp_path / "set.npz")
    rows = positions.scored(m, s)
    c = {k: rows[:, i] for i, k in enumerate(measure.COLUMNS)}
    assert len(rows) == 12 and c["score"].tolist() == [.5] * 12            # both sides of every game: one won, one lost
    assert (c["preview_n"] == 2).all() and (c["judge0_n"] == 2).all() and c["turn_n"].sum() > 20
    with np.load(tmp_path / "set.npz") as f:                                # the opponent's own chances are kept with each choice
        assert np.allclose(np.add.reduceat(f["chances"], f["chance_at"]), 1, atol=1e-5)


# ------------------------------------------------------------------------------------------------ the command
@built
def test_a_trial_folder_from_end_to_end(tiny, tmp_path):
    trial, panel = tmp_path / "trial", tmp_path / "panel"
    for k, name in enumerate(("run-a", "run-b"), 3):
        (trial / name).mkdir(parents=True)
        for file in ("final.pt", "part25.pt"):
            versions.save_version(trial / name / file, model_api.build(model_api.tiny_config(), seed=k * 10 + len(file)), version=1, training_step=1)
        (trial / name / "done.json").write_text(json.dumps({"name": name, "games": 5}))
    panel.mkdir()
    for k in (1, 2):
        (panel / f"M{k}.pt").write_bytes((tiny / f"m{k}.pt").read_bytes())
    (panel / "panel.json").write_text(json.dumps({"anchor": "M2", "rating": 900, "reference": "M2", "seed": 4, "members": {
        "M1": {"file": "M1.pt", "sheets": "both"}, "M2": {"file": "M2.pt", "sheets": "open"}}}))
    positions.make(games.load(panel / "M1.pt"), 0, 4, seed=9, to=panel / "positions-M1-0.npz")
    report.panel(panel, tmp_path / "out", pairs=4, jobs=2)
    report.fixed(panel / "M2.pt", "M2", panel, 3, 5, 2)
    assert set(json.loads((panel / "strengths.json").read_text())) == {"M1", "M2"}
    args = dict(pairs=4, part_pairs=2, between=2, bot_pairs=0, jobs=2)
    got = report.run(trial, panel, tmp_path / "out", **args)
    assert set(got) == {"run-a/final", "run-b/final", "run-a/part25", "run-b/part25"}
    r = got["run-a/final"]
    assert r["games"] == 16 and r["rating"]["low"] < r["rating"]["value"] < r["rating"]["high"] and set(r["members"]) == {"M1", "M2"}
    assert {"rating", "rating_open", "rating_closed", "between", "fixed_judge_M1", "fixed_judge_M2", "itself_guess_known", "guess_known", "fixed_guess_known", "fixed_guess_known_M1", "guess_too_sure", "guess_turn", "guess_mon", "guess_excess", "judge", "fixed_judge", "fixed_guess_turn"} <= set(r)
    before = {p: p.stat().st_mtime_ns for p in (tmp_path / "out").rglob("*.npz") if p.name != "units.npz"}
    assert report.run(trial, panel, tmp_path / "out", **args) == got       # finished games are kept, not played again
    assert before == {p: p.stat().st_mtime_ns for p in before}
    d = report.compare(tmp_path / "out", ["run-a/final"], ["run-b/final"])
    assert d["rating"]["difference"] == pytest.approx(r["rating"]["value"] - got["run-b/final"]["rating"]["value"], abs=.2)
    assert report.compare(tmp_path / "out", ["run-a/final"], ["run-a/part25"])["rating"]["games"] > 0    # with fewer pairs, too
    positions.make(games.load(panel / "M2.pt"), 0, 4, seed=8, to=panel / "positions-M1-0.npz")
    again = report.run(trial, panel, tmp_path / "out", **args)["run-a/final"]                              # other positions, other answers
    assert again["fixed_judge"] != r["fixed_judge"] and again["rating"] == r["rating"]


@built
def test_a_member_that_a_run_trained_against_is_left_out(tiny, tmp_path):
    sha = versions.read_meta(tiny / "m1.pt")["weights_sha256"]
    members = {"M1": {"file": "m1.pt", "sheets": "both"}, "M2": {"file": "m2.pt", "sheets": "both"}}
    assert set(report.unseen(tiny, members, [{"past_opponents": [sha]}, {}])) == {"M2"}
    with pytest.raises(ValueError, match="no member"):
        report.unseen(tiny, {"M1": members["M1"]}, [{"past_opponents": [sha]}])
