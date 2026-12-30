"""V3's games in Rust (battles/, vespasian/rsbattles; docs/battles.md). The marks of the full runs are in thresholds.json; here the same
comparisons run on a few games. Skipped where the library is not built: python -m vespasian.rsbattles.build."""
from __future__ import annotations

import gzip
import json
import re

import numpy as np
import pytest

from vespasian.rsbattles import identity
from vespasian.rsbattles.build import LIBRARY
from vespasian.rsbattles.pool import ANSWER, Pool, Server
from vespasian.rsenc import wire
from vespasian.rsenc.build import ROOT

built = pytest.mark.skipif(not LIBRARY.exists(), reason="the library of V3's games is not built")


@pytest.fixture(scope="module")
def teams() -> list[str]:
    pack = json.loads(gzip.decompress((ROOT / "data/packs/md-v2/pack.json.gz").read_bytes()))
    return [t["packed"] for t in pack["teams"][:40]]


@pytest.fixture
def pool():
    p = Pool(threads=2)
    yield p
    p.close()


def specs(teams, n: int, **more) -> list[dict]:
    return [{"id": i, "seed": 1000 + i, "teams": [teams[i % 40], teams[(7 * i + 3) % 40]], "closed": i % 2 == 1, "record": True, **more}
            for i in range(n)]


def play(pool: Pool, games: list[dict], keep=lambda rows: slice(None)) -> tuple[dict, dict]:
    """Every decision's row and block and every game's end. The answers depend on the decision alone; `keep`: which of the waiting
    decisions are answered next."""
    seen, ends, new = {}, {}, games
    waiting = np.empty(0, dtype=ANSWER)
    while new or len(waiting):
        now = keep(waiting)
        rest = np.delete(waiting, now) if isinstance(now, np.ndarray) else waiting[:0]
        batch, new = pool.step(waiting[now], new), []
        answers = np.empty(len(batch), dtype=ANSWER)
        for i, row in enumerate(batch.rows.tolist()):
            g, _, _, rq, q, n, side, *_ = row
            seen[g, side, rq, n] = (row[7:], batch.places(i), bytes(batch.block(i)))
            answers[i] = (g, q, (g * 31 + rq * 17 + side * 5) % n)
        ends.update({int(e["g"]): e for e in batch.ends})
        waiting = np.concatenate([rest, answers])
    return seen, ends


@built
def test_the_same_games_as_showdown_with_todays_inputs():
    r = identity.run(120, 5, jobs=2)  # (each job's 60th game goes to the turn cap)
    assert r["same"], r["different"]
    assert r["refused choices"] > 0 and r["reason turncap"] > 0 and r["evaluation games"] > 0
    assert r["decisions"] > 500 and r["open"] > 100 and r["closed"] > 100 and r["hidden"] > 0


@built
@pytest.mark.parametrize("control", sorted(identity.CONTROLS))
def test_the_comparison_sees_a_fault_put_in_on_purpose(control):
    assert not identity.run(6, 5, control=control)["same"]


@built
def test_threads_and_the_order_of_answers_change_nothing(teams):
    games = specs(teams, 16)
    results = []
    for threads, keep in ((1, lambda w: slice(None)), (4, lambda w: slice(None)), (3, lambda w: np.arange(0, len(w), 3))):
        p = Pool(threads)
        seen, ends = play(p, games, keep)
        assert len(p) == 0 and len(ends) == 16
        results.append((seen, {g: (e["result"], e["record"]["choices"][:2], e["decisions"]) for g, e in ends.items()}))
        p.close()
    assert results[0][0] == results[1][0] and results[0][1] == results[1][1]
    assert results[0][0] == results[2][0]


@built
def test_a_player_is_not_told_what_it_cannot_see(teams):
    """The other side's two Pokémon that stay at home get other items, moves, natures and spreads: a closed-sheet player's rows are the
    same to the end."""
    a, b = teams[0], teams[9]
    sets = [s.split("|") for s in b.split("]")]
    for s, item in zip(sets[4:], ("LightClay", "IcyRock")):
        s[2], s[4], s[5], s[6] = item, "Protect,Rest,SleepTalk,Substitute", "Bold", "32,,32,,2,"
    other = "]".join("|".join(s) for s in sets)
    assert other != b
    seen = []
    for team in (b, other):
        p = Pool(1)
        games = [{"id": i, "seed": 50 + i, "teams": [a, team], "closed": True, "shuffle": False} for i in range(6)]
        rows, new, answers = {}, games, []
        while new or answers:
            batch, new = p.step(answers, new), []
            answers = []
            for i, (g, _, _, rq, q, n, side, kind, _) in enumerate(batch.rows.tolist()):
                if side == 0:
                    rows[g, rq, q] = bytes(batch.block(i))
                answers.append((g, q, 0 if kind == 2 else (rq * 13 + side) % n))  # (choice 0 of a preview brings the first four)
        seen.append(rows)
        p.close()
    assert len(seen[0]) > 30 and seen[0] == seen[1]


def test_the_games_never_read_the_battles_state():
    source = "".join(p.read_text() for p in (ROOT / "battles/core/src").glob("*.rs"))
    for name in ("state", "legal_actions", "events", "queued_switch_ins", "setup", "fork"):
        assert not re.search(rf"battle\.{name}\(", source), name
    assert "Omniscient" not in source


@built
def test_a_mistake_is_refused_and_plays_nothing(pool, teams):
    batch = pool.step((), specs(teams, 2))
    g, q, n = (int(batch.rows[0][k]) for k in ("game", "q", "n"))
    for answers, games in ([(99, 1, 0)], ()), ([(g, 77, 0)], ()), ([(g, q, n)], ()), ([(g, q, 0), (g, q, 1)], ()), ((), specs(teams, 1)), \
            ((), [{"id": 5}]):
        with pytest.raises(ValueError):
            pool.step(answers, games)
    assert len(pool) == 2 and len(pool.step([(g, q, 0)])) == 0  # (the other player still owes its choice)
    end = pool.step((), [{"id": 9, "seed": 1, "teams": ["Nobody||||||||||", teams[0]], "closed": False}]).ends[0]
    assert end["reason"] == "crash" and end["error"] and end["result"] is None and len(pool) == 2


@built
def test_the_blocks_outlive_the_pool(teams):
    p = Pool(1)
    batch = p.step((), specs(teams, 3))
    block, rows = batch.block(2), batch.rows
    p.close()
    for call in (p.step, p.__len__):
        with pytest.raises(RuntimeError):
            call()
    del batch, p
    arrays = wire.decode(bytes(block))
    assert arrays and rows["n"].tolist() == [90] * 6


@built
def test_the_server_plays_a_schedulers_games(teams):
    class Scheduler:
        left, ends, begun = 9, [], 0

        def next_game(self, worker):
            self.left -= 1
            return None if self.left < 0 else {"g": f"x{self.left}", "seed": self.left, "teams": {"p1": teams[1], "p2": teams[2]},
                                               "players": {"p1": "py", "p2": "py"}, "shuffle": True, "rules": "closed" if self.left % 2 else "open"}

        def on_begin(self, m):
            self.begun += 1

        def on_end(self, m):
            self.ends.append(m)

    s, asked = Scheduler(), []

    def policy(batch, names):
        asked.extend(zip(names, batch.rows))
        return batch.rows["q"] % batch.rows["n"], None

    with Server(policy, s, threads=2, games=4) as server:
        server.go()
        while len(s.ends) < 9:
            server.pump()
            assert server.totals()["open_games"] <= 4
        totals = server.totals()
    assert s.begun == 9 and {e["g"] for e in s.ends} == {f"x{i}" for i in range(9)} and totals["games_finished"] == 9
    assert totals["decisions"] == sum(e["decisions"] for e in s.ends) and totals["replies"] == len(asked)
    assert asked[0][0] == "x8" and {name for name, _ in asked} == {f"x{i}" for i in range(9)}


@built
@pytest.mark.parametrize("more", [{"rules": "opn"}, {"purpose": "test"}, {"inputs": {"p1": "md-v1"}}, {"players": {"p1": "py", "p2": "random"}}])
def test_the_server_refuses_a_game_it_cannot_play(teams, more):
    class Scheduler:
        def next_game(self, worker):
            return {"g": 1, "seed": 1, "teams": {"p1": teams[1], "p2": teams[2]}, "players": {"p1": "py", "p2": "py"}, **more}

    with Server(lambda batch, names: ([], None), Scheduler(), threads=1, games=1) as server:
        server.go()
        with pytest.raises(ValueError):
            server.pump()
