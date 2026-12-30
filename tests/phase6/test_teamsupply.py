"""The league trainer's teams (vespasian/league/teamsupply.py): a team is a pure function of its seed, so making them ahead
in the background changes no game; it only keeps the training loop from waiting (soak of 2026-12-22, stopped at 160
decisions/s against 214: the loop stood still for each batch of 64 games' teams, fetched twice)."""
import threading
import time

import pytest

from vespasian.league.teamsupply import TeamSupply

WHAT = ("team_a", "team_b")


def seed_of(i, w):
    return 10 * i + WHAT.index(w)


class Fetch:
    def __init__(self, delay=0.0):
        self.calls, self.threads, self.delay = [], [], delay

    def __call__(self, seeds, first_game):
        assert seed_of(first_game, "team_a") == min(seeds)
        self.calls.append(list(seeds))
        self.threads.append(threading.current_thread())
        time.sleep(self.delay)
        return {s: f"team{s}" for s in seeds}


def play(sup, start, n):
    return [(sup.get(i, "team_a"), sup.get(i, "team_b")) for i in range(start, start + n)]


def test_every_game_gets_the_teams_of_its_own_seeds_and_no_seed_is_made_twice():
    f = Fetch()
    s = TeamSupply(seed_of, f, batch=8)
    try:
        assert play(s, 0, 100) == [(f"team{10 * i}", f"team{10 * i + 1}") for i in range(100)]
    finally:
        s.close()
    made = [x for c in f.calls for x in c]
    assert len(made) == len(set(made))
    assert f.threads[0] is threading.main_thread()                    # nothing to prepare ahead of the first batch
    assert all(t is not threading.main_thread() for t in f.threads[1:])


def test_the_loop_does_not_wait_once_the_next_batch_is_made_ahead():
    f = Fetch(delay=0.2)
    s = TeamSupply(seed_of, f, batch=20)
    try:
        play(s, 0, 1)                                                 # the first batch: waited for
        t0 = time.monotonic()
        for i in range(1, 80):
            play(s, i, 1)
            time.sleep(0.02)                                          # 20 games last 0.4 s, a batch takes 0.2 s
        assert time.monotonic() - t0 < 79 * 0.02 * 1.8
        assert s.waits == 1
    finally:
        s.close()


def test_old_teams_are_let_go():
    s = TeamSupply(seed_of, Fetch(), batch=8)
    try:
        play(s, 0, 200)
        assert len(s.teams) <= 2 and len(s._ahead) <= 1
    finally:
        s.close()


def test_a_restart_goes_on_from_any_game():
    f = Fetch()
    s = TeamSupply(seed_of, f, batch=8)
    try:
        play(s, 0, 5)
        assert play(s, 5000, 3) == [(f"team{10 * i}", f"team{10 * i + 1}") for i in range(5000, 5003)]
        assert play(s, 40, 2) == [("team400", "team401"), ("team410", "team411")]
    finally:
        s.close()


def test_a_failure_in_the_background_is_raised_not_swallowed():
    def bad(seeds, first_game):
        if min(seeds) >= 80:
            raise RuntimeError("teamseeds.js failed: boom")
        return {x: "t" for x in seeds}

    s = TeamSupply(seed_of, bad, batch=8)
    try:
        with pytest.raises(RuntimeError, match="boom"):
            play(s, 0, 40)
    finally:
        s.close()


# ---- the helper process that stays (play.TeamMaker)
PACK = "pack:data/packs/md-v2/pack.json.gz"
SEEDS = [5, 6, 7, 2**31 + 5, 2**32 - 1]


def test_one_helper_answers_every_ask_as_a_helper_of_its_own_would():
    from vespasian.league import play

    with play.TeamMaker(PACK) as maker:
        first = maker.drawn(SEEDS)
        pid = maker._p.pid
        assert maker.drawn(SEEDS[::-1]) == first                      # what was asked before changes nothing
        assert maker.drawn([]) == ({}, {}) and maker._p.pid == pid
    for s in SEEDS:
        assert play.drawn_teams([s], PACK) == ({s: first[0][s]}, {s: first[1][s]})


def test_a_helper_that_ends_says_why():
    from vespasian.league import play

    with play.TeamMaker("pack:nowhere.json.gz") as maker, pytest.raises(RuntimeError, match="nowhere.json.gz is missing"):
        maker.drawn([1])


def test_close_ends_an_ask_that_waits():
    from vespasian.league import play

    maker, seen = play.TeamMaker(PACK), []

    def ask():
        try:
            maker.drawn(range(200_000))
        except RuntimeError as e:
            seen.append(e)

    t = threading.Thread(target=ask)
    t.start()
    time.sleep(1.5)
    maker.close()
    t.join(10)
    assert not t.is_alive() and seen and maker._p is None


def test_an_ask_that_fails_says_why_and_the_next_one_gets_a_new_helper():
    from vespasian.league import play

    with play.TeamMaker(PACK) as maker:
        with pytest.raises(RuntimeError, match="nofolder"):
            maker.drawn([3], ["/nofolder"])
        assert list(maker.drawn([3])[0]) == [3]


def test_nothing_starts_after_close():
    from vespasian.league import play

    maker = play.TeamMaker(PACK)
    maker.close()
    with pytest.raises(RuntimeError, match="closed"):
        maker.drawn([3])
    assert maker._p is None
