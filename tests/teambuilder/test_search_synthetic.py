"""The search, the finalists and the run folder on the made-up judge (plan 3.7, 4.2 to 4.8). The formal sizes are
C7 to C10's in `verify`; these are small."""
from __future__ import annotations

import dataclasses
import gzip
import hashlib
import json
import math

import numpy as np
import pytest

from vespasian.teambuilder import finalists as fin
from vespasian.teambuilder import evolve as se
from vespasian.teambuilder.generate import Row, accept_all, random_team
from vespasian.teambuilder.judge import SyntheticJudge
from vespasian.teambuilder.matchups import Cache, Matchup, SyntheticMatchups
from vespasian.teambuilder.report import variety
from vespasian.teambuilder.team import LEVELS, merge_key, team_id
from vespasian.teambuilder.universe import SyntheticUniverse, Universe, rng_for

U = SyntheticUniverse(1, n_species=24, n_moves=12, learn=8, n_items=8)
J = SyntheticJudge(U, 1)
SMALL = se.Settings(survivors=30, children=60, immigrants=10, opponents=8, refresh=4, panel=16, generations=7)
TEAMS = [random_team(U, rng_for(1, "x", i)) for i in range(60)]


def go(folder, settings=SMALL, judge=J, seed=5, **kw):
    se.search(folder, U, SyntheticMatchups(judge), settings, seed, accept_all, log=lambda _: None, **kw)
    return folder


def hashes(folder):
    return {str(p.relative_to(folder)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(folder.rglob("*"))
            if p.suffix in (".jsonl", ".gz", ".npy") or p.name == "elo_preview.json"}


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    return go(tmp_path_factory.mktemp("tb") / "run")


# ---- the judge and the cache --------------------------------------------------------------------------------------

def test_the_judge_is_seeded_and_symmetric():
    noisy = SyntheticJudge(U, 1, gamma=1.0, noise=1.0)
    same = SyntheticJudge(U, 1, gamma=1.0, noise=1.0)
    for a, b in zip(TEAMS[:30], TEAMS[30:]):
        assert noisy.p(a, b) == same.p(a, b)
        assert noisy.p(a, b) + noisy.p(b, a) == pytest.approx(1)
        assert J.p(a, b) == pytest.approx(1 / (1 + math.exp(J.theta(b) - J.theta(a))))
    assert SyntheticJudge(U, 2).theta(TEAMS[0]) != J.theta(TEAMS[0])
    logit = [math.log(SyntheticJudge(U, 1, noise=1.0).p(a, b) / SyntheticJudge(U, 1, noise=1.0).p(b, a)) -
             J.theta(a) + J.theta(b) for a, b in zip(TEAMS[:30], TEAMS[30:])]
    assert 0.6 < np.std(logit) < 1.4


def test_styles_make_a_cycle():
    j = SyntheticJudge(U, 1, gamma=2.0)
    by_class = [[s for s in U.ids() if j.style_class[s] == c] for c in range(3)]
    filler = {**TEAMS[0]["mons"][0]}
    teams = [{"mons": [{**filler, "species": s, "item": "i000", "moves": U.species[s]["moves"][:4]} for s in ids[:4]]}
             for ids in by_class]
    for c in range(3):
        a, b = j.profile(teams[c]), j.profile(teams[(c + 1) % 3])
        assert a.style == c
        assert j.p_of(a._replace(theta=0.0), b._replace(theta=0.0)) == pytest.approx(1 / (1 + math.exp(-2.0)))


def test_games_are_won_as_often_as_p_says():
    a, b = TEAMS[0], TEAMS[1]
    n = 3000
    assert abs(sum(J.play(a, b, i) for i in range(n)) / n - J.p(a, b)) < 0.03


def test_no_team_beats_the_upper_bound():
    small = SyntheticUniverse(2, 9, 12, 8, 8)
    j = SyntheticJudge(small, 2)
    assert max(j.theta(random_team(small, rng_for(0, "b", i))) for i in range(2000)) < j.upper_bound()


def test_the_cache_asks_once_and_answers_from_both_sides():
    class Counting(SyntheticMatchups):
        asked = 0

        def estimate(self, pairs):
            Counting.asked += len(pairs)
            return super().estimate(pairs)

    c = Cache(Counting(J, {team_id(t): Row(t, {}) for t in TEAMS}))
    a, b, d = (team_id(t) for t in TEAMS[:3])
    x, y = c.estimate([(a, b), (b, a)])
    assert x.score + y.score == pytest.approx(1) and (x.v_a, x.v_b) == (y.v_b, y.v_a)
    assert c.estimate([(a, b)]) == [x] and Counting.asked == 1
    c.estimate([(a, d)], store=False)
    assert len(c.known) == 1
    c.keep({a})
    assert not c.known


# ---- one generation -----------------------------------------------------------------------------------------------

def test_matchmaking_gives_new_teams_and_survivors_their_opponents():
    ids = [f"t{i:03d}" for i in range(100)]
    known = {(ids[0], ids[1]): Matchup(0.5, 1)}
    pairs = se.matchmaking(ids, survivors=30, panel=ids[:16], settings=SMALL, known=known, seed=1, generation=3)
    assert len({frozenset(p) for p in pairs}) == len(pairs) and all(a != b for a, b in pairs)
    assert (ids[0], ids[1]) not in pairs and (ids[1], ids[0]) not in pairs, "a known pair is not asked again"
    started = [a for a, _ in pairs]
    assert all(started.count(i) == 4 for i in ids[:30]) and all(started.count(i) == 8 for i in ids[30:])
    for i in ids[30:]:
        assert sum(b in ids[:16] for a, b in pairs if a == i) >= 4, "half from the panel"
    assert pairs == se.matchmaking(ids, survivors=30, panel=ids[:16], settings=SMALL, known=known, seed=1, generation=3)


def test_selection_keeps_the_best_of_each_kind():
    base = TEAMS[0]
    twin = {"mons": [{**base["mons"][0], "nature": "n99"}, *base["mons"][1:]]}
    rows = [Row(t, {}, id=team_id(t)) for t in (base, twin, TEAMS[1], TEAMS[2])]
    got = se.select(rows, [1500.0, 1510.0, 1490.0, 1520.0], "stats", 2)
    assert [rows.index(r) for r in got] == [3, 1]
    assert len(se.select(rows, [1.0, 2.0, 3.0, 4.0], "stats", 10)) == 3


# ---- a run --------------------------------------------------------------------------------------------------------

def test_the_run_folder(run):
    config = json.loads((run / "config.json").read_text())
    assert config["seed"] == 5 and config["judge"]["spec"] == "synthetic:1" and config["settings"]["survivors"] == 30
    assert config["universe_sha256"] == U.sha256
    assert json.loads((run / "universe.json").read_text()) == U.data
    gens = sorted(run.glob("gen-*"))
    assert [g.name for g in gens] == [f"gen-{i:04d}" for i in range(8)] and all((g / "DONE").exists() for g in gens)
    rows = [json.loads(x) for x in (gens[3] / "population.jsonl").read_text().splitlines()]
    assert len(rows) == 100 and [r["rank"] for r in rows] == list(range(1, 101))
    assert [r["elo"] for r in rows] == sorted((r["elo"] for r in rows), reverse=True)
    assert set(rows[0]) == {"id", "team", "keys", "origin", "outside_judge_pool", "elo", "rank", "survivor"}
    assert set(rows[0]["keys"]) == set(LEVELS) and rows[0]["id"] == team_id(rows[0]["team"])
    survivors = [r for r in rows if r["survivor"]]
    assert len(survivors) == 30 and len({r["keys"]["stats"] for r in survivors}) == 30
    with gzip.open(gens[3] / "matchups.jsonl.gz", "rt") as fh:
        assert set(json.loads(fh.readline())) == {"a", "b", "score", "weight", "v_a", "v_b"}
    progress = json.loads((gens[5] / "progress.json").read_text())
    assert progress["generation"] == 5 and progress["new_against_old"] > 0.6
    assert json.loads((gens[4] / "progress.json").read_text())["new_against_old"] is None


def test_the_search_improves_and_never_repeats_a_team(run):
    def pop(g):
        return [json.loads(x) for x in (run / f"gen-{g:04d}" / "population.jsonl").read_text().splitlines()]
    first, last = (np.mean([J.theta(r["team"]) for r in pop(g) if r["survivor"]]) for g in (0, 7))
    assert last > first + 1
    new = [r["id"] for g in range(8) for r in pop(g) if g == 0 or r["origin"].get("generation") == g]
    assert len(new) == len(set(new)) == 100 + 7 * 70


def test_same_seed_same_files_and_resume_changes_nothing(run, tmp_path):
    assert hashes(go(tmp_path / "again")) == hashes(run)
    cut = go(tmp_path / "cut")
    for g in (3, 4, 5, 6, 7):                       # as if killed while writing generation 3
        (cut / f"gen-{g:04d}" / "DONE").unlink()
    (cut / "gen-0003" / "population.jsonl").write_text("half a li")
    go(cut, resume=True)
    assert hashes(cut) == hashes(run)


def test_resume_extends_a_run_and_refuses_another_configuration(run, tmp_path):
    short = go(tmp_path / "short", dataclasses.replace(SMALL, generations=2))
    with pytest.raises(ValueError, match="already"):
        go(short)
    with pytest.raises(ValueError, match="settings.children"):
        go(short, dataclasses.replace(SMALL, children=61), resume=True)
    with pytest.raises(ValueError, match="seed"):
        go(short, seed=6, resume=True)
    with pytest.raises(ValueError, match="judge.spec"):
        go(short, judge=SyntheticJudge(U, 2), resume=True)
    go(short, SMALL, resume=True)
    assert hashes(short) == hashes(run)


def test_it_stops_when_three_checks_show_no_progress():
    assert not se.stalled([None, 0.9, 0.52, 0.51])
    assert se.stalled([0.9, 0.52, 0.51, 0.50])
    assert not se.stalled([0.51, 0.53, 0.51, 0.50])
    assert not se.stalled([None, None, None])


def test_the_pool_filter_holds_through_a_whole_run(tmp_path):
    data = {**U.data, "species": [{**s, "in_default_judge_pool": i < 12} for i, s in enumerate(U.data["species"])]}
    u = Universe(data)
    settings = dataclasses.replace(SMALL, generations=2, pool="judge")
    se.search(tmp_path / "r", u, SyntheticMatchups(SyntheticJudge(u, 1)), settings, 1, accept_all, log=lambda _: None)
    rows = [json.loads(x) for x in (tmp_path / "r" / "gen-0002" / "population.jsonl").read_text().splitlines()]
    assert all(r["outside_judge_pool"] == 0 for r in rows)


# ---- finalists and variety ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("level", list(LEVELS))
def test_finalists_share_no_key_and_are_ranked_by_one_round_robin(run, level, tmp_path):
    fin.finalists(run, U, SyntheticMatchups(J), accept_all, count=20, top=8, level=level, out=tmp_path / "final")
    rows = [json.loads(x) for x in (tmp_path / "final" / "top.jsonl").read_text().splitlines()]
    assert len({merge_key(r["team"], level) for r in rows}) == len(rows) <= 8
    assert [r["rank"] for r in rows] == list(range(1, len(rows) + 1))
    m = np.load(tmp_path / "final" / "matrix_preview.npy")
    assert m.shape == (len(rows), len(rows)) and np.allclose(m + m.T, 1) and np.all(np.diag(m) == 0.5)
    if len(rows) > 1:
        assert m[0, 1] == pytest.approx(J.p(rows[0]["team"], rows[1]["team"]), abs=1e-6)
    theta = [J.theta(r["team"]) for r in rows]
    assert theta == sorted(theta, reverse=True), "exact probabilities rank the teams by true strength"


def test_variety_by_hand():
    def t(species, item="i0", move="m0", ability="a0"):
        return {"mons": [{"species": s, "item": item, "ability": ability, "moves": [move], "nature": "n", "sp": []}
                         for s in species]}
    six, other = "abcdef", "abcxyz"
    u = Universe({**U.data, "species": [{"id": s, "name": s, "base": s, "in_default_judge_pool": s != "z"}
                                       for s in "abcdefxyz"]})
    v = variety([t(six), t(six, item="i1"), t(six, move="m1"), t(other)], u)
    assert v["distinct"] == {"stats": 4, "items": 3, "moves": 2, "six": 2}
    assert v["pokemon"] == 9 and v["counts"]["a"] == 4 and v["counts"]["d"] == 3 and v["counts"]["z"] == 1
    assert v["mean_shared"] == pytest.approx((6 + 6 + 6 + 3 + 3 + 3) / 6)
    assert v["teams_outside_judge_pool"] == 1
