"""Real games and the real-game matrix (plan 4.2, 5.1, 5.2). The bookkeeping is tested on the made-up judge; the engine
tests at the end need Node and both add-ons (VESPASIAN_TB_ENGINE=1)."""
from __future__ import annotations

import json
import os
from collections import Counter

import numpy as np
import pytest

from vespasian.teambuilder import games as ga
from vespasian.teambuilder import evolve as se
from vespasian.teambuilder.finalists import finalists
from vespasian.teambuilder.generate import Row, accept_all, random_team
from vespasian.teambuilder.judge import SyntheticJudge
from vespasian.teambuilder.matchups import GameMatchups, SyntheticMatchups
from vespasian.teambuilder.team import team_id
from vespasian.teambuilder.universe import SyntheticUniverse, rng_for

engine = pytest.mark.skipif(os.environ.get("VESPASIAN_TB_ENGINE") != "1", reason="VESPASIAN_TB_ENGINE is not 1")
U = SyntheticUniverse(1, n_species=24, n_moves=12, learn=8, n_items=8)
J = SyntheticJudge(U, 1, temperature=4.0)
ROWS = [Row(t, {}, id=team_id(t)) for t in (random_team(U, rng_for(1, "g", i)) for i in range(12))]
IDS = [r.id for r in ROWS]
ROSTER = {r.id: r for r in ROWS}


def test_a_pairs_games_are_seeded_and_share_the_seats():
    g = ga.pair_games("a", "b", range(8), 5, "x")
    assert Counter(x["a_seat"] for x in g) == {"p1": 4, "p2": 4}
    assert len({x["battle_seed"] for x in g}) == 8 and all(0 <= x["battle_seed"] < 2 ** 32 for x in g)
    assert g[2:4] == ga.pair_games("a", "b", range(2, 4), 5, "x")
    assert g != ga.pair_games("a", "b", range(8), 6, "x")


def test_game_matchups_are_the_mean_score_with_the_games_as_weight():
    p = GameMatchups(J, ROSTER, games_per_pair=200)
    m = p.estimate([(IDS[0], IDS[1])])[0]
    assert m.weight == 200 and m.v_a is None and abs(m.score - J.p(ROWS[0].team, ROWS[1].team)) < 0.12
    assert p.estimate([(IDS[2], IDS[3]), (IDS[0], IDS[1])])[1] == m, "the same pair, the same games"
    assert GameMatchups(J, ROSTER, games_per_pair=200, stage="final").estimate([(IDS[0], IDS[1])])[0] != m


def test_the_matrix_by_hand():
    results = [{"a": "x", "b": "y", "score": s} for s in (1.0, 1.0, 0.5)] + [{"a": "z", "b": "x", "score": 0.0}]
    won, played = ga.tally(results, ["x", "y", "z"])
    assert won.tolist() == [[0, 2.5, 1], [0.5, 0, 0], [0, 0, 0]]
    assert played.tolist() == [[0, 3, 1], [3, 0, 0], [1, 0, 0]]
    flat = ga.matrix(won, played)
    assert flat[0, 1] == pytest.approx(3.5 / 5) and flat[2, 0] == pytest.approx(1 / 3) and flat[1, 2] == 0.5
    assert np.allclose(flat + flat.T, 1) and np.all(np.diag(flat) == 0.5)
    prior = np.array([[0.5, 0.8, 0.5], [0.2, 0.5, 0.5], [0.5, 0.5, 0.5]])
    assert ga.matrix(won, played, prior)[0, 1] == pytest.approx((2.5 + 4 * 0.8) / 7)


def test_a_game_the_engine_cannot_play_counts_for_nothing(monkeypatch):
    won, played = ga.tally([{"a": "x", "b": "y", "score": None}, {"a": "x", "b": "y", "score": 1.0}], ["x", "y"])
    assert won.tolist() == [[0, 1], [0, 0]] and played.tolist() == [[0, 1], [1, 0]]
    monkeypatch.setattr(ga, "play", lambda judge, games, roster: [{**g, "score": s} for g, s in zip(games, (1.0, None, None, None))])
    got = GameMatchups(J, ROSTER).estimate([(IDS[0], IDS[1]), (IDS[2], IDS[3])])
    assert [(m.score, m.weight) for m in got] == [(1.0, 1), (0.5, 0)]


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    d = tmp_path_factory.mktemp("g") / "run"
    settings = se.Settings(survivors=20, children=30, immigrants=5, opponents=6, panel=8, generations=1)
    se.search(d, U, SyntheticMatchups(J), settings, 3, accept_all, log=lambda _: None)
    finalists(d, U, SyntheticMatchups(J), accept_all, count=15, top=8)
    return d


def test_the_real_game_step(run):
    ga.real_games(run, J, accept_all, per_pair=8, top_up=24, log=lambda _: None)
    lines = (run / "games" / "results.jsonl").read_text()
    results = [json.loads(x) for x in lines.splitlines()]
    assert set(results[0]) == {"a", "b", "a_seat", "battle_seed", "score", "turns", "reason"}
    ids = [d["id"] for d in se.read_rows(run / "final" / "top.jsonl")]
    counts = np.load(run / "games" / "counts.npy")
    assert np.array_equal(counts, counts.T) and set(np.unique(counts)) == {0, 8, 32}
    assert all((row == 32).sum() >= 3 for row in counts), "each team's three worst matchups were topped up"
    seats = Counter((r["a"], r["b"], r["a_seat"]) for r in results)
    assert all(seats[a, b, "p1"] == seats[a, b, "p2"] for a, b, _ in seats)
    m = np.load(run / "games" / "matrix_games.npy")
    assert m.shape == (8, 8) and np.allclose(m + m.T, 1)
    elo = json.loads((run / "games" / "elo_games.json").read_text())
    assert sorted(r["id"] for r in elo["ratings"]) == sorted(ids) and elo["prior"] == "flat"
    assert [r["rank"] for r in elo["ratings"]] == list(range(1, 9)) and 0.3 < elo["p1_score_rate"] < 0.7

    # killed in the middle of a line: the finished games stay, the rest is played again, the end is the same
    before = (run / "games" / "matrix_games.npy").read_bytes()
    (run / "games" / "results.jsonl").write_text(lines[:len(lines) // 2])
    ga.real_games(run, J, accept_all, per_pair=8, top_up=24, log=lambda _: None)
    assert (run / "games" / "matrix_games.npy").read_bytes() == before
    assert (run / "games" / "results.jsonl").read_text() == lines


def test_the_prior_follows_the_calibration(run):
    def used(prior="auto"):
        ga.real_games(run, J, accept_all, per_pair=2, top_up=0, prior=prior, log=lambda _: None)
        return json.loads((run / "games" / "elo_games.json").read_text())["prior"]
    assert used() == "flat" and used("preview") == "preview"
    (run / "calibration.json").write_text(json.dumps({"strata": {"random": {"verdict": "PASS"}}}))
    assert used() == "preview" and used("flat") == "flat"
    (run / "calibration.json").write_text(json.dumps({"strata": {"random": {"verdict": "PASS"},
                                                                 "finalists": {"verdict": "WEAK"}}}))
    assert used() == "flat", "the finalists' own verdict is the one that counts when there is one"
    (run / "calibration.json").unlink()


@engine
def test_real_games_finish_with_the_teams_they_were_given(tmp_path):
    from vespasian.teambuilder import universe as un
    from vespasian.teambuilder.generate import fill
    from vespasian.teambuilder.judge import load_judge
    from vespasian.teambuilder.nodeproc import NodePool
    u = un.load(un.build(tmp_path / "universe.json"))
    with NodePool(2) as pool:
        rows, _ = fill(4, lambda i: (random_team(u, rng_for(1, "games", i)), {}), pool.validate, set())
    roster = {r.id: r for r in rows}
    games = [g for a, b in ((0, 1), (2, 3)) for g in ga.pair_games(rows[a].id, rows[b].id, range(2), 1, "t")]
    model = load_judge("golden").model
    seen = []
    out = ga.play_packed(model, model, [{"team_seed": {"A": 0, "B": 1}, "seat_of": {"A": "p1", "B": "p2"},
                                         "battle_seed": 9}], {0: rows[0].packed, 1: rows[1].packed},
                         watch=lambda msgs, player: seen.extend(m["kind"] for m in msgs))
    assert out["games"][0]["teams_ok"] and out["one_pass_share"] == 1.0 and seen.count("preview") == 2
    got = ga.play(load_judge("golden"), games, roster)
    assert [{k: g[k] for k in games[0]} for g in got] == games
    assert all(g["score"] in (0, 0.5, 1) and g["reason"] in ("win", "tie", "turncap") and g["turns"] > 0 for g in got)


@engine
def test_a_game_that_always_crashes_is_reported_and_the_rest_are_played(tmp_path):
    """A team Showdown refuses to unpack stands in for an engine fault."""
    from vespasian.teambuilder import universe as un
    from vespasian.teambuilder.generate import fill
    from vespasian.teambuilder.judge import load_judge
    from vespasian.teambuilder.nodeproc import NodePool
    u = un.load(un.build(tmp_path / "universe.json"))
    with NodePool(1) as pool:
        rows, _ = fill(2, lambda i: (random_team(u, rng_for(1, "games", i)), {}), pool.validate, set())
    model = load_judge("golden").model
    seats = {"A": "p1", "B": "p2"}
    r = ga.play_packed(model, model, [{"team_seed": {"A": 0, "B": 2}, "seat_of": seats, "battle_seed": 1},
                                      {"team_seed": {"A": 0, "B": 1}, "seat_of": seats, "battle_seed": 2}],
                       {0: rows[0].packed, 1: rows[1].packed, 2: ""}, log_dir=tmp_path / "logs")
    assert [g["reason"] for g in r["games"]] == [ga.UNPLAYABLE, "win"] and r["discarded"] == 4
