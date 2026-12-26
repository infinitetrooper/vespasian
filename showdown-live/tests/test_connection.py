"""The connection loop, the lock and the lines `start` prints, without any server (written before the code).

    keep_connected(attempt, stop, *, steps=BACKOFF_S, log=print, rnd=random.random) -> exit code
        attempt() -> (code, seconds it was online); LOST is tried again after a growing pause, anything else ends it
    Stop()      counts the stop signals; .count; .wait(seconds) -> True when one came
    Lock(path)  one `start` per games folder; .release()
"""
from __future__ import annotations

import html
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import quote, quote_plus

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
      "rating_before": 1012, "rating_after": 1030}, "battle-1: won, open sheets, rating 1012 -> 1030"),
    ({"event": "unit", "kind": "rated", "room": "battle-1", "won": None, "ended": "dropped", "sheets": "unknown",
      "rating_before": None, "rating_after": None}, "battle-1: no winner (dropped), unknown sheets, no rating seen"),
    ({"event": "unit", "kind": "challenge", "room": "battle-2", "won": False, "ended": "forfeit", "sheets": "closed",
      "rating_before": None, "rating_after": None}, "battle-2: lost (forfeit), closed sheets"),
    ({"event": "unit", "kind": "challenge", "room": "battle-2", "won": False, "ended": "win", "sheets": "open",
      "rating_before": None, "rating_after": None, "model": "V5", "resumed_by": {"model": "V6", "model_sha": "b"}},
     "battle-2: lost, open sheets, begun by model V5, which it counts for"),
    ({"event": "unit", "kind": "challenge", "room": "battle-2", "won": None, "ended": "tie", "sheets": "open",
      "rating_before": None, "rating_after": None}, "battle-2: no winner (tie), open sheets"),
    ({"event": "game", "room": "battle-2"}, None), ({"event": "stats"}, None),
])
def test_one_plain_line_per_event(event, line):
    assert run.say(event) == line


def test_a_closed_terminal_is_a_first_stop_and_never_a_second():
    stop = run.Stop()
    stop.hangup()
    stop.hangup()                                                     # the shell and the terminal may both say it
    assert stop.count == 1
    stop()
    assert stop.count == 2
    stop.hangup()
    assert stop.count == 2


@pytest.mark.parametrize("what", ["stdout", "stderr"])
def test_nothing_that_is_printed_ends_a_session_whose_terminal_is_gone(what):
    code = (f"import sys, time; sys.path[:0] = [{str(LIVE)!r}, {str(LIVE.parent)!r}]\n"
            "from showdown_live.cli import _say\n"
            f"time.sleep(0.3)\nfor i in range(3): _say('x' * 10000, err={what == 'stderr'})\n"
            "sys.exit(7)")
    p = subprocess.Popen([sys.executable, "-c", code], **{what: subprocess.PIPE})
    getattr(p, what).close()
    assert p.wait(timeout=60) == 7


PASSWORD = 'p/&ss "w\u00f6rd" <1>\'+%~*!(\u00e9)\\'


def test_every_written_form_of_the_password_is_redacted():
    js = subprocess.run([run.NODE, "-e", "const p = JSON.parse(process.argv[1]); console.log(JSON.stringify([p, "
                         "encodeURIComponent(p), new URLSearchParams({x: p}).toString().slice(2)]))", json.dumps(PASSWORD)],
                        capture_output=True, text=True, check=True).stdout
    lower = re.sub("%..", lambda m: m[0].lower(), quote_plus(PASSWORD))
    forms = [*json.loads(js), quote(PASSWORD), quote(PASSWORD, safe=""), quote_plus(PASSWORD), lower,
             html.escape(PASSWORD), json.dumps(PASSWORD)[1:-1], json.dumps(PASSWORD, ensure_ascii=False)[1:-1]]
    assert [f for f in forms if run.redactor(PASSWORD)(f"a {f} b") != "a *** b"] == []
    # the client's own one takes the same forms
    out = subprocess.run([run.NODE, "-e", "const {redactor} = require('./showdown-live/src/client'); const [p, f] = "
                          "JSON.parse(process.argv[1]); console.log(JSON.stringify(f.map(redactor(p))))",
                          json.dumps([PASSWORD, forms])], cwd=LIVE.parent, capture_output=True, text=True, check=True).stdout
    assert [f for f, x in zip(forms, json.loads(out)) if x != "***"] == []


class FakeClient:
    """A client process that says these lines ("wait": until it got a signal) and then ends with this code."""

    def __init__(self, lines, code, last_s=0.0):
        self.code, self.sent, self.last_s = code, [], last_s
        self.stdout = self._out(lines)

    def _out(self, lines):
        for line in lines:
            end = time.time() + 10
            while line == "wait" and not self.sent and time.time() < end:
                time.sleep(0.02)
            if line != "wait":
                yield json.dumps(line) + "\n"

    def send_signal(self, s):
        self.sent.append(s)

    def wait(self):
        time.sleep(self.last_s)
        return self.code


def _session(tmp_path, stop, log):
    cfg = run.LiveConfig("ws://127.0.0.1:1/", "http://127.0.0.1:1/", "V")
    return run._Session(cfg, PASSWORD, [], {}, None, stop, open(tmp_path / "bot.log", "a"), log)


ONLINE = {"event": "online", "name": "V"}
BATTLE = {"event": "battle", "room": "battle-1", "kind": "rated", "opponent": "x", "resumed": False}
UNIT = {"event": "unit", "kind": "challenge", "room": "battle-1", "won": True, "ended": "win", "sheets": "open"}


@pytest.mark.parametrize("before, is_open", [([ONLINE], False), ([ONLINE, BATTLE], True), ([ONLINE, BATTLE, UNIT], False)])
def test_the_first_stop_says_whether_a_game_is_open(tmp_path, before, is_open):
    said, stop = [], run.Stop()

    def log(line):
        said.append(line)
        if line == run.say(before[-1]):
            stop.count = 1

    assert _session(tmp_path, stop, log)._follow(FakeClient([*before, "wait"], 0))[0] == 0
    (line,) = [x for x in said if x.startswith("Stopping: ")]
    assert ("the open game is finished first" in line) is is_open and ("no game is open" in line) is not is_open


@pytest.mark.parametrize("unanswered", [True, False])
def test_a_server_that_leaves_the_search_unanswered_is_asked_less_and_less_often(tmp_path, monkeypatch, unanswered):
    monkeypatch.setattr(run, "GOOD_S", 1)
    end = {"event": "end", "code": run.LOST, "error": "x", "unanswered": unanswered}
    code, up = _session(tmp_path, run.Stop(), print)._follow(FakeClient([ONLINE, end], run.LOST, last_s=1.1))
    assert code == run.LOST and (up >= run.GOOD_S) is not unanswered


@pytest.mark.parametrize("error", [OSError("down"), ValueError("odd"), KeyError("x"), AssertionError()])
def test_any_failure_of_the_version_check_is_tried_again(tmp_path, monkeypatch, error):
    def fail(*_):
        raise error

    monkeypatch.setattr(run, "server_facts", fail)
    said = []
    assert _session(tmp_path, run.Stop(), said.append)._guard() == run.LOST
    assert len(said) == 1 and said[0].startswith("cannot reach ws://127.0.0.1:1/: ") and not said[0].endswith(": ")


def test_the_password_is_not_in_bot_log(tmp_path):
    said = []
    s = _session(tmp_path, run.Stop(), said.append)
    s._follow(FakeClient([{"event": "end", "code": 2, "error": f"no: pass={quote_plus(PASSWORD)} {PASSWORD}"}], 2))
    s.logfile.close()
    assert '"no: pass=*** ***"' in (tmp_path / "bot.log").read_text() and said == ["no: pass=*** ***"]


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
                        "import showdown_live.cli, showdown_live.run, showdown_live.brain, showdown_live.results, showdown_live.local, \\\n"
                        " showdown_live.local_session\n"
                        "print([m for m in sys.modules if m.split('.')[0] == 'livetest'])"], capture_output=True, text=True)
    assert r.stdout.strip() == "[]", r.stderr
