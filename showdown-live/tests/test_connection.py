"""The connection loop, the lock and the lines `start` prints, without any server (written before the code).

    keep_connected(attempt, stop, *, steps=BACKOFF_S, log=print, rnd=random.random) -> exit code
        attempt() -> (code, seconds it was online); LOST is tried again after a growing pause, anything else ends it
    Stop()      counts the stop signals; .count; .wait(seconds) -> True when one came
    Lock(path)  one `start` per games folder; .release()
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from showdown_live import Refused, run

LIVE = Path(run.__file__).resolve().parents[1]


class FakeStop:
    """A clock that jumps: the pauses asked for, and a stop during the k-th of them."""

    def __init__(self, stop_at=None):
        self.count, self.pauses, self.stop_at = 0, [], stop_at

    def wait(self, seconds):
        self.pauses.append(seconds)
        if self.stop_at == len(self.pauses):
            self.count = 1
        return self.count > 0


def loop(results, stop=None, rnd=lambda: 0.0):
    stop, said, todo = stop or FakeStop(), [], list(results)
    code = run.keep_connected(lambda: todo.pop(0), stop, rnd=rnd, log=said.append)
    return code, stop.pauses, said, todo


def test_the_pauses_grow_are_never_under_5_s_and_are_capped():
    lost = [(run.LOST, 0.0)] * 9
    code, pauses, said, _ = loop([*lost, (0, 3.0)])
    assert code == 0 and pauses == [5, 10, 20, 40, 80, 160, 300, 300, 300]
    assert "trying again in 5 s" in said[0] and "trying again in 300 s" in said[-1]
    _, spread, _, _ = loop([*lost, (0, 3.0)], rnd=lambda: 1.0)
    assert spread == pytest.approx([1.2 * x for x in pauses])


def test_a_connection_that_held_for_a_minute_starts_the_pauses_again():
    lost = run.LOST
    _, pauses, _, _ = loop([(lost, 0), (lost, 0), (lost, 59), (lost, 60), (lost, 0), (1, 0)])
    assert pauses == [5, 10, 20, 5, 10]


@pytest.mark.parametrize("code", [0, 1, 2, 3])
def test_nothing_but_a_lost_connection_is_tried_again(code):
    got, pauses, _, todo = loop([(code, 0.0), (0, 0.0)])
    assert (got, pauses, len(todo)) == (code, [], 1)


def test_a_stop_during_the_pause_or_with_the_loss_ends_at_once_and_says_what_it_means():
    code, pauses, said, todo = loop([(run.LOST, 0), (run.LOST, 0), (0, 0)], FakeStop(stop_at=2))
    assert (code, len(pauses), len(todo)) == (0, 2, 1)
    assert "may be lost on time" in said[-1]
    stop = FakeStop()
    stop.count = 1
    code, pauses, said, _ = loop([(run.LOST, 100)], stop)
    assert (code, pauses) == (0, []) and "may be lost on time" in said[-1]


def test_one_start_per_games_folder(tmp_path):
    f = tmp_path / "session.lock"
    lock = run.Lock(f)
    assert f.read_text().split() == [str(os.getpid())]
    with pytest.raises(Refused, match=rf"{os.getpid()}.*{re.escape(str(f))}"):
        run.Lock(f)
    lock.release()
    assert not f.exists()
    gone = subprocess.Popen([sys.executable, "-c", ""])
    gone.wait()
    for left in (str(gone.pid), "", "not a pid"):                     # a crash left it behind
        f.write_text(left)
        run.Lock(f).release()
        assert not f.exists()


@pytest.mark.parametrize("event, line", [
    ({"event": "online", "name": "V"}, "online as V"),
    ({"event": "mode", "rated": False, "reason": "this account is not registered as a bot"},
     "rated games: off (this account is not registered as a bot); challenges only"),
    ({"event": "mode", "rated": True, "reason": None}, None),
    ({"event": "searching", "format": "x"}, "searching for a rated game"),
    ({"event": "challenge", "from": "X", "format": "gen9championsvgc2026regmdbo3", "action": "accepted", "reason": None},
     "challenge from X (bo3): accepted"),
    ({"event": "challenge", "from": "X", "format": "gen9championsvgc2026regmd", "action": "declined", "reason": "in a game"},
     "challenge from X (bo1): declined (in a game)"),
    ({"event": "challenge", "from": "X", "format": "gen9ou", "action": "declined", "reason": "a format it does not play"},
     "challenge from X (gen9ou): declined (a format it does not play)"),
    ({"event": "unit", "kind": "rated", "room": "battle-1", "won": True, "ended": "win", "sheets": "open",
      "rating_before": 1012, "rating_after": 1030}, "battle-1: won (win), open sheets, rating 1012 -> 1030"),
    ({"event": "unit", "kind": "rated", "room": "battle-1", "won": None, "ended": "dropped", "sheets": "unknown",
      "rating_before": None, "rating_after": None}, "battle-1: no winner (dropped), unknown sheets, no rating seen"),
    ({"event": "unit", "kind": "challenge", "room": "battle-2", "won": False, "ended": "forfeit", "sheets": "closed",
      "rating_before": None, "rating_after": None}, "battle-2: lost (forfeit), closed sheets"),
    ({"event": "game", "room": "battle-2"}, None), ({"event": "stats"}, None),
])
def test_one_plain_line_per_event(event, line):
    assert run.say(event) == line


def test_the_product_never_loads_the_test_tools():
    """`livetest` may stand only in main.js's lazy stand-in, which the two test flags use."""
    allowed = {("main.js", "const testTools = () => require('../livetest/standin');      // loaded only for the two stand-in flags")}
    found = set()
    for f in [*(LIVE / "showdown_live").glob("*.py"), *(LIVE / "src").glob("*.js"), LIVE / "__main__.py"]:
        for line in f.read_text().splitlines():
            if re.search(r"(?:import|from|require\(|spawn|Popen).*livetest|livetest.*(?:import|\.js)", line):
                found.add((f.name, line.strip()))
    assert found == allowed
    r = subprocess.run([sys.executable, "-c", f"import sys; sys.path[:0] = [{str(LIVE)!r}, {str(LIVE.parent)!r}]\n"
                        "import showdown_live.cli, showdown_live.run, showdown_live.brain, showdown_live.results\n"
                        "print([m for m in sys.modules if m.split('.')[0] == 'livetest'])"], capture_output=True, text=True)
    assert r.stdout.strip() == "[]", r.stderr
