"""Going wide: the screen of random teams, the trial of many children, the cap per six and a given start (screen.py,
evolve.py; docs/team-builder-decisions.md, "Going wide")."""
from __future__ import annotations

import dataclasses
import gzip
import json
from collections import Counter

import numpy as np
import pytest

from tests.teambuilder.test_search_synthetic import J, SMALL, TEAMS, U, go, hashes
from vespasian.teambuilder import evolve as se
from vespasian.teambuilder import screen as sc
from vespasian.teambuilder.generate import Row, accept_all, random_team
from vespasian.teambuilder.matchups import SyntheticMatchups
from vespasian.teambuilder.team import merge_key, team_id
from vespasian.teambuilder.universe import rng_for

TINY = sc.Sizes(teams=1200, guessed=8000, guess_ratio=20, batch=400, stages=((2, 100), (4, 40), (8, 20)), bank=300,
                panel_from=200, panel=24, last=8)
WIDE = dataclasses.replace(SMALL, trialled=300, trial=3, per_six=4, generations=4)


def screen(folder, **kw):
    return sc.screen(folder, U, SyntheticMatchups(J), accept_all, TINY, 5, log=lambda _: None, **kw)


@pytest.fixture(scope="module")
def screened(tmp_path_factory):
    d = tmp_path_factory.mktemp("wide") / "screen"
    screen(d)
    return d


def test_a_quick_rating_allows_for_the_strength_of_the_opponents():
    """Exact chances against known opponents give the true strength back, whoever the opponents are."""
    theta = {f"o{i}": i - 2.0 for i in range(5)}
    elo = {k: 1500 + 400 * v / np.log(10) for k, v in theta.items()}
    for own in (-1.0, 0.0, 1.5):
        for met in (("o0", "o1"), ("o3", "o4")):
            scores = [(o, 1 / (1 + np.exp(theta[o] - own))) for o in met]
            assert se.quick_rating(scores, elo) == pytest.approx(1500 + 400 * own / np.log(10), abs=1e-6)
    assert np.isfinite(se.quick_rating([("o0", 1.0)], elo))


def test_the_screen_keeps_strong_teams(screened):
    top = se.read_rows(screened / "top.jsonl")
    assert len(top) == len({r["id"] for r in top}) == 80
    assert [r["rating"] for r in top] == sorted((r["rating"] for r in top), reverse=True)
    assert all(team_id(r["team"]) == r["id"] for r in top)
    everyone = sorted((J.theta(random_team(U, rng_for(1, "y", i))) for i in range(1200)), reverse=True)
    kept = [J.theta(r["team"]) for r in top]
    assert np.mean(kept) > everyone[90], "as good as the best 1 in 13 of a random 1,200"
    counts = json.loads((screened / "DONE").read_text())
    assert counts == {"teams": 1200, "guessed": 8000, "kept": 80}


def test_the_guess_finds_better_teams_than_chance(screened):
    plain, guided = (np.concatenate([np.load(screened / f"batch-{b:04d}.npz")["first"] for b in part]) for part in ((0, 1, 2), (3,)))
    assert guided.mean() > np.quantile(plain, 0.8)


def test_what_a_set_is_worth_comes_back_from_teams():
    rng = np.random.default_rng(3)
    true = rng.normal(0, 100, 200)
    teams = np.array([rng.choice(200, 6, replace=False) for _ in range(8000)])
    base, w = sc.worth(teams, 1500 + true[teams].sum(1) + rng.normal(0, 150, len(teams)), 200)
    assert np.corrcoef(w, true)[0, 1] > 0.98


def test_drawn_teams_follow_the_clauses():
    mons = [m for t in TEAMS for m in t["mons"]]
    bank = sc.Bank(mons, [None] * len(mons), U)
    drawn = bank.draw(500, np.random.default_rng(1))
    assert drawn.shape == (500, 6)
    for t in drawn.tolist():
        got = bank.row(t, "x").team["mons"]
        assert len({m["item"] for m in got}) == 6 and len({U.species[m["species"]]["base"] for m in got}) == 6


def test_the_screen_resumes_and_refuses_another_configuration(screened, tmp_path):
    d = tmp_path / "s"
    screen(d)
    files = {p.name: p.read_bytes() for p in d.iterdir() if p.suffix == ".jsonl"}
    assert files == {p.name: p.read_bytes() for p in screened.iterdir() if p.suffix == ".jsonl"}
    for name in ("batch-0001.jsonl", "batch-0002.jsonl", "top.jsonl", "DONE"):
        (d / name).unlink()
    screen(d, resume=True)
    assert files == {p.name: p.read_bytes() for p in d.iterdir() if p.suffix == ".jsonl"}
    with pytest.raises(ValueError, match="already"):
        screen(d)
    with pytest.raises(ValueError, match="seed"):
        sc.screen(d, U, SyntheticMatchups(J), accept_all, TINY, 6, resume=True, log=lambda _: None)


def test_the_cap_per_six():
    base = TEAMS[0]
    six = [{"mons": [{**base["mons"][0], "item": f"i{k:03d}"}, *base["mons"][1:]]} for k in range(5)]
    rows = [Row(t, {}, id=team_id(t)) for t in (*six, TEAMS[1])]
    got = se.select(rows, [9.0, 8.0, 7.0, 6.0, 5.0, 1.0], "stats", 6, six_keep=2)
    assert [rows.index(r) for r in got] == [0, 1, 5]


def test_a_wide_run(tmp_path):
    run = go(tmp_path / "wide", WIDE)
    g = run / "gen-0002"
    rows = se.read_rows(g / "population.jsonl")
    assert len(rows) == 100, "only the best of the trialled children join"
    assert max(Counter(r["keys"]["six"] for r in rows if r["survivor"]).values()) <= 4
    with gzip.open(g / "tried.txt.gz", "rt") as fh:
        tried = fh.read().split()
    assert len(tried) == len(set(tried)) == 300
    children = [r["id"] for r in rows if r["origin"].get("generation") == 2 and r["origin"]["op"] != "random"]
    assert len(children) == 60 and set(children) <= set(tried)
    plain = go(tmp_path / "plain", dataclasses.replace(SMALL, generations=4))
    best = [np.mean([J.theta(r["team"]) for r in se.read_rows(d / "gen-0004" / "population.jsonl")[:30]]) for d in (run, plain)]
    assert best[0] > best[1], "more children tried find better teams"


def test_a_wide_run_resumes_to_the_same_files(tmp_path):
    whole = hashes(go(tmp_path / "a", WIDE))
    cut = go(tmp_path / "b", WIDE)
    for k in (3, 4):
        (cut / f"gen-{k:04d}" / "DONE").unlink()
    go(cut, WIDE, resume=True)
    assert hashes(cut) == whole


def test_a_run_from_given_teams(screened, tmp_path):
    parts = [se.start_teams([screened / "top.jsonl"], part=(k, 3)) for k in range(3)]
    assert sorted(team_id(t) for p in parts for t in p) == sorted(r["id"] for r in se.read_rows(screened / "top.jsonl"))
    settings = dataclasses.replace(WIDE, generations=2)
    run = go(tmp_path / "from", settings, start=parts[1])
    first = se.read_rows(run / "gen-0000" / "population.jsonl")
    assert {r["id"] for r in first} == {team_id(t) for t in parts[1]} and {r["origin"]["op"] for r in first} == {"start"}
    with pytest.raises(ValueError, match="start_sha256"):
        go(run, settings, start=parts[2], resume=True)
    again = se.start_teams([run, screened / "top.jsonl"])
    kept = [r["id"] for r in se.read_rows(run / "gen-0002" / "population.jsonl") if r["survivor"]]
    assert [team_id(t) for t in again][:len(kept)] == kept, "a run gives its last survivors, best first"
    assert len({merge_key(t, "stats") + team_id(t) for t in again}) == len(again)
