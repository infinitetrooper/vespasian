"""Rated games and challenges, one at a time, only ever on this computer: the pinned Showdown server on 127.0.0.1 with
the login stub, a scripted opponent that uses the same server's rated search, and one that challenges. The client's
protocol handling, every row of its state table, is in release_ladder.test.js; what `start` refuses is in test_live8.py.
"""
from __future__ import annotations

import json
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from livetest.session import LoginStub, descendants, make_home, start_command, start_server

ROOT = Path(__file__).resolve().parents[2]
FX = ROOT / "engine" / "test" / "fixtures" / "bot-teams"
TEAM = FX / "legal.json"
SEED_LADDER = 101001
BO1, BO3 = "gen9championsvgc2026regmd", "gen9championsvgc2026regmdbo3"
SECRET = "planted-ladder-password-" + os.urandom(6).hex()


# ------------------------------------------------------------------------------------------------- on the local server
@pytest.fixture(scope="module")
def local(tmp_path_factory):
    base = tmp_path_factory.mktemp("p10ladder")
    stub = LoginStub()
    srv = start_server(base / "server", login_stub=stub)
    yield {"base": base, "srv": srv, "stub": stub, "url": srv.url}
    srv.stop()
    stub.close()


class Bot:
    """The bot client process in ladder mode, with the stand-in pipeline and brain."""

    def __init__(self, local, name, fmt, games, *extra, team=TEAM):
        self.dir = local["base"] / name
        self.out = open(local["base"] / f"{name}.log", "w+")
        self.p = subprocess.Popen(
            ["node", "showdown-live/src/main.js", "--url", local["url"], "--name", name, "--login-server",
             local["stub"].url, "--password-stdin", "--games-dir", str(self.dir), "--random-brain",
             "--standin-pipeline", "--no-chat", "--team", str(team), "--ladder", fmt, "--max-games", str(games),
             "--search-delay-ms", "300", *map(str, extra)],
            cwd=ROOT, stdout=self.out, stderr=subprocess.STDOUT, stdin=subprocess.PIPE, text=True,
            start_new_session=True)
        self.p.stdin.write(SECRET + "\n")
        self.p.stdin.close()

    def text(self):
        self.out.flush()
        return Path(self.out.name).read_text()

    def sent(self):
        f = self.dir / "messages.jsonl"
        return [json.loads(x)["text"] for x in f.read_text().splitlines()] if f.is_file() else []

    def events(self, *names):
        rows = [json.loads(x) for x in self.text().splitlines() if x.startswith("{") and x.endswith("}")]
        return [x for x in rows if x.get("event") in names]

    def lines(self):
        f = self.dir / "ladder.jsonl"
        return [json.loads(x) for x in f.read_text().splitlines()] if f.is_file() else []

    def until(self, test, what, timeout=120):
        end = time.time() + timeout
        while not test():
            assert time.time() < end and self.p.poll() is None, f"{what}: {self.text()[-3000:]}"
            time.sleep(0.05)

    def close(self):
        if self.p.poll() is None:
            self.p.kill()
            self.p.wait()
        self.out.close()


@pytest.fixture
def bots(local):
    made = []

    def make(*a, **k):
        made.append(Bot(local, *a, **k))
        return made[-1]

    yield make
    for b in made:
        b.close()


def standin(local, bot, *extra, how="--ladder", name="foe"):
    """The scripted opponent: by the rated search, or (how=None) by challenges."""
    return subprocess.Popen(["node", "showdown-live/livetest/bot_standin.js", *([how] if how else []), "--port",
                             str(local["srv"].port), "--bot", bot, "--seed", str(SEED_LADDER), "--teams", str(TEAM), "--name", bot + name,
                             *map(str, extra)], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            start_new_session=True)


def ended(p, timeout=300):
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        p.kill()
        raise
    assert p.returncode == 0, err[-3000:]
    return [json.loads(x) for x in out.splitlines()][:-1]


def test_n_rated_bo1_games_one_at_a_time_and_then_the_end(local, bots):
    """Three games are offered, two are played. Every connection of the client stays on this computer; the server's
    own ratings file is in the runtime folder; the password is in no file."""
    from showdown_live import safety

    b = bots("vladderone", BO1, 2)
    count = safety.ConnectionCounter([b.p.pid], every_s=0.2)
    count.start()
    foe = standin(local, "vladderone", "--games", 3)
    try:
        assert b.p.wait(timeout=300) == 0, b.text()
    finally:
        seen = count.stop()
        time.sleep(1)
        foe.kill()                    # it is still searching for its third game
        out, _ = foe.communicate()
    games = [json.loads(x) for x in out.splitlines()]
    assert seen["outside"] == [] and seen["seen"]
    lines = b.lines()
    assert len(lines) == 2 and [x["room"] for x in lines] == [g["room"] for g in games]
    for x, g in zip(lines, games):
        assert x["format"] == BO1 and x["set"] is False and x["sheets"] == "open" and x["off_training"] is False
        assert x["won"] is (None if g["ended"] == "tie" else g["winner"] == "vladderone")
        assert x["rating_before"] >= 1000 and x["rating_after"] >= 1000
        assert (b.dir / x["room"] / "result.json").is_file()
    assert lines[0]["rating_before"] == 1000 and lines[1]["rating_before"] == lines[0]["rating_after"]
    msgs = b.sent()
    assert sum(m.startswith("|/search") for m in msgs) == 2
    events = [m for m in msgs if m.startswith("|/search") or "/choose" in m]
    second = [i for i, m in enumerate(events) if m.startswith("|/search")][1]
    assert all(lines[0]["room"] in m for m in events[1:second]) and all(lines[1]["room"] in m for m in events[second + 1:])
    assert "|rated|" in (b.dir / lines[0]["room"] / "battle.log").read_text()
    assert (local["srv"].runtime / "ps" / "config" / "ladders" / f"{BO1}.tsv").is_file()
    assert not (ROOT / "node_modules" / "pokemon-showdown" / "config" / "ladders").exists()
    assert SECRET not in b.text()
    assert safety.find_secret(SECRET, [local["base"]]) == []


def test_bo3_counts_the_set(local, bots):
    b = bots("vladderset", BO3, 1)
    games = ended(standin(local, "vladderset", "--games", 1, "--format", BO3))
    assert b.p.wait(timeout=60) == 0, b.text()
    (x,) = b.lines()
    assert x["set"] is True and x["room"].startswith("game-bestof3-") and x["rooms"] == [g["room"] for g in games]
    assert 2 <= len(games) <= 3 and x["sheets"] == "open"
    if not any(g["ended"] == "tie" for g in games):
        assert x["won"] is (sum(g["winner"] == "vladderset" for g in games) == 2)
    assert x["rating_before"] == 1000 and x["rating_after"] is not None
    assert sum(m.startswith("|/search") for m in b.sent()) == 1


def test_a_denied_sheet_and_a_forfeit_are_told_apart(local, bots):
    b = bots("vladderff", BO1, 1)
    ended(standin(local, "vladderff", "--games", 1, "--deny-sheets", "--forfeit-at", 2))
    assert b.p.wait(timeout=60) == 0, b.text()
    (x,) = b.lines()
    assert (x["ended"], x["won"], x["sheets"], x["off_training"]) == ("forfeit", True, "closed", True)
    assert x["rating_after"] > x["rating_before"]


def test_a_challenge_during_the_search_is_played_and_then_the_search_goes_on(local, bots):
    """Bo3 while the queue is Bo1: the search is cancelled first, the set is played, then a rated game follows."""
    b = bots("vchalsearch", BO1, 2)
    b.until(lambda: b.events("searching"), "no search")
    games = ended(standin(local, "vchalsearch", "--games", 1, "--format", BO3, how=None))
    ended(standin(local, "vchalsearch", "--games", 1, name="two"))
    assert b.p.wait(timeout=60) == 0, b.text()
    units = b.events("unit")
    assert [(u["kind"], u["format"]) for u in units] == [("challenge", BO3), ("rated", BO1)]
    assert units[0]["room"].startswith("game-bestof3-") and units[0]["rooms"] == [g["room"] for g in games]
    msgs = [m.split(",")[0] for m in b.sent() if m.startswith(("|/search", "|/cancelsearch", "|/accept", "|/reject"))]
    assert msgs == [f"|/search {BO1}", "|/cancelsearch", "|/accept vchalsearchfoe", f"|/search {BO1}"]
    assert [x["room"] for x in b.lines()] == [units[1]["room"]]
    saved = [json.loads(x) for x in (b.dir / "results.jsonl").read_text().splitlines()]
    assert {x["room"]: x["rated"] for x in saved} == {**{g["room"]: False for g in games}, units[1]["room"]: True}


def test_a_rated_opponent_and_a_challenger_at_the_same_moment_never_two_games(local, bots):
    """Whoever comes first is played; the other waits or is turned down. No two games overlap."""
    b = bots("vchalboth", BO1, 1)
    b.until(lambda: b.events("searching"), "no search")
    one = standin(local, "vchalboth", "--games", 1)
    two = standin(local, "vchalboth", "--games", 1, how=None, name="two")
    try:
        assert b.p.wait(timeout=300) == 0, b.text()
    finally:
        for p in (one, two):
            p.kill()
            p.communicate()
    assert len(b.events("unit")) == 1 and len(b.events("battle")) == 1, b.text()


def test_a_challenge_during_a_game_is_turned_down(local, bots):
    b = bots("vchalbusy", BO1, 1)
    p = standin(local, "vchalbusy", "--games", 1, "--think-ms", 100)
    b.until(lambda: any("/choose" in m for m in b.sent()), "no game")
    p.send_signal(signal.SIGSTOP)                # the opponent thinks, so that the game does not end meanwhile
    two = standin(local, "vchalbusy", "--games", 1, how=None, name="two")
    try:
        b.until(lambda: "|/reject vchalbusytwo" in b.sent(), "not turned down")
    finally:
        p.send_signal(signal.SIGCONT)
        two.kill()
        two.communicate()
    ended(p)
    assert b.p.wait(timeout=60) == 0, b.text()
    assert "|/reject vchalbusytwo" in b.sent() and not any(m.startswith("|/accept ") for m in b.sent())
    assert [(c["action"], c["reason"]) for c in b.events("challenge")] == [("declined", "in a game")]


def test_challenges_only_never_searches(local, bots):
    b = bots("vchalonly", BO1, 1, "--challenges-only")
    b.until(lambda: b.events("mode"), "not online")
    games = ended(standin(local, "vchalonly", "--games", 1, "--deny-sheets", how=None))
    assert b.p.wait(timeout=60) == 0, b.text()
    (u,) = b.events("unit")
    assert (u["kind"], u["room"], u["sheets"], u["off_training"]) == ("challenge", games[0]["room"], "closed", True)
    assert not any(m.startswith("|/search") for m in b.sent()) and b.lines() == []


def test_the_first_signal_finishes_the_open_game(local, bots):
    b = bots("vladderstop", BO1, 5)
    p = standin(local, "vladderstop", "--games", 1, "--think-ms", 100)
    b.until(lambda: any("/choose" in m for m in b.sent()), "no game")
    b.p.send_signal(signal.SIGTERM)
    ended(p)
    assert b.p.wait(timeout=60) == 0, b.text()
    (x,) = b.lines()
    assert x["ended"] in ("win", "tie") and x["rating_after"] is not None
    assert sum(m.startswith("|/search") for m in b.sent()) == 1


@pytest.mark.parametrize("how", ["second signal", "grace"])
def test_the_second_signal_or_the_end_of_the_grace_time_ends_at_once(local, bots, how):
    name = "vladdertwo" if how == "grace" else "vladderthree"
    b = bots(name, BO1, 5, *(["--stop-grace-s", "0"] if how == "grace" else []))
    p = standin(local, name, "--games", 1, "--think-ms", 100)
    try:
        b.until(lambda: any("/choose" in m for m in b.sent()), "no game")
        p.send_signal(signal.SIGSTOP)            # the opponent thinks, so that the game cannot end by itself
        b.p.send_signal(signal.SIGTERM)
        if how != "grace":
            time.sleep(1)
            assert b.p.poll() is None
            b.p.send_signal(signal.SIGINT)
        assert b.p.wait(timeout=10) == 1
        (x,) = b.lines()
        assert x["ended"] == "stopped" and x["won"] is None
    finally:
        p.kill()
        p.communicate()


def test_a_team_the_server_refuses_stops_without_a_second_search(local, bots, tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps([json.loads((FX / "illegal.json").read_text())[0]]))
    b = bots("vladderbad", BO1, 3, team=bad)
    assert b.p.wait(timeout=60) == 1
    assert "the server refused the search" in b.text() and "Species Clause" in b.text()
    assert sum(m.startswith("|/search") for m in b.sent()) == 1 and b.lines() == []


# ------------------------------------------------------------------------------------------------- the start command
def _start(local, home, name, *extra, server=None):
    make_home(home, name, SECRET)
    log = open(home / "out.txt", "w")
    p = subprocess.Popen(start_command(home, server or local["srv"], local["stub"], "--model", "v0", "--calc-mode",
                                       "verify", *extra), cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
                         start_new_session=True)
    log.close()
    return p


def _until_a_choice(p, home, timeout=240):
    sent, end = home / "games" / "messages.jsonl", time.time() + timeout
    while not (sent.is_file() and "/choose move" in sent.read_text()):
        assert time.time() < end and p.poll() is None, (home / "out.txt").read_text()
        time.sleep(0.2)


def _stop_all(*procs):
    for q in procs:
        if q.poll() is None:
            q.terminate()
            try:
                q.wait(timeout=30)
            except subprocess.TimeoutExpired:
                q.kill()
                q.wait()


def test_the_start_command_end_to_end(local):
    """`python showdown-live start`: the guard, the real (untrained) model and the real pipeline; Ctrl-C in the first
    rated game lets it finish, then the results. The calculator runs in its development mode, as in Phase 8's tests."""
    from showdown_live import safety

    home = local["base"] / "live-home"
    p = _start(local, home, "vladderlive")
    foe = standin(local, "vladderlive", "--games", 1, "--think-ms", 100)
    count = safety.ConnectionCounter([p.pid], every_s=0.2).start()
    try:
        _until_a_choice(p, home)
        count.add_pids(descendants(p.pid))
        p.send_signal(signal.SIGINT)
        ended(foe, timeout=400)
        assert p.wait(timeout=120) == 0, (home / "out.txt").read_text()
    finally:
        seen = count.stop()
        _stop_all(p, foe)
    assert seen["outside"] == [] and seen["seen"]
    out = (home / "out.txt").read_text()
    (x,) = [json.loads(y) for y in (home / "games" / "ladder.jsonl").read_text().splitlines()]
    for part in (f"vladderlive: model V0 ({x['model_sha']}), team {home / 'team.txt'}, rated bo1 + challenges, one game",
                 "online as vladderlive", "searching for a rated game", "Stopping: the open game is finished first",
                 f"{x['room']}: ", "rating 1000 -> ", f"Model V0 ({x['model_sha']})\n  Rated bo1: 1 game, ",
                 "Account rating now (last seen): bo1 "):
        assert part in out, out
    dec = [json.loads(y) for y in (home / "games" / x["room"] / "decisions.jsonl").read_text().splitlines()]
    assert dec and x["ended"] in ("win", "tie")
    assert '"errors":0' in (home / "games" / "bot.log").read_text().replace(" ", "")
    assert SECRET not in out
    assert [str(f) for f in safety.find_secret(SECRET, [local["base"]])] == [str(home / ".env")]
    r = subprocess.run([sys.executable, "showdown-live", "results", "--home", str(home)], cwd=ROOT, capture_output=True,
                       text=True, timeout=60)
    assert r.returncode == 0 and r.stdout == out[out.index("Model V0 ("):]


class Proxy:
    """A TCP proxy in front of the local server, so that a test can cut the bot's connection and refuse new ones."""

    def __init__(self, port):
        self.to, self.open, self.up, self.silent = port, [], True, set()
        self.lis = socket.create_server(("127.0.0.1", 0))
        self.url = f"ws://127.0.0.1:{self.lis.getsockname()[1]}/showdown/websocket"
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                a, _ = self.lis.accept()
            except OSError:
                return
            if not self.up:
                a.close()
                continue
            b = socket.create_connection(("127.0.0.1", self.to))
            self.open += [a, b]
            for x, y in ((a, b), (b, a)):
                threading.Thread(target=self._pump, args=(x, y), daemon=True).start()

    @staticmethod
    def _end(s):
        try:
            s.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def _pump(self, x, y):
        try:
            while data := x.recv(65536):
                if not {x, y} & self.silent:
                    y.sendall(data)
        except OSError:
            pass
        self._end(x)
        self._end(y)

    def silence(self):
        """Nothing passes any more on the connections open now, and none of them is closed: Wi-Fi gone, laptop asleep."""
        self.silent |= set(self.open)

    def cut(self):
        for s in self.open:
            self._end(s)
        self.open.clear()

    def close(self):
        self.cut()
        self.lis.close()


def test_a_lost_connection_is_made_again_and_the_open_game_is_finished_and_counted_once(local):
    from showdown_live.results import by_model

    home, proxy = local["base"] / "drop-home", Proxy(local["srv"].port)
    p = _start(local, home, "vladderdrop", "--backoff-s", "1,2", "--max-games", "1", server=proxy)
    foe = standin(local, "vladderdrop", "--games", 1, "--think-ms", 100)
    try:
        _until_a_choice(p, home)
        proxy.up = False
        proxy.cut()
        time.sleep(1.8)                          # one try fails
        proxy.up = True
        (g,) = ended(foe, timeout=400)
        assert p.wait(timeout=120) == 0, (home / "out.txt").read_text()
    finally:
        _stop_all(p, foe)
        proxy.close()
    out, games = (home / "out.txt").read_text(), home / "games"
    assert "connection lost; trying again in 1 s" in out and "no connection; trying again in 2 s" in out, out
    assert out.count("online as vladderdrop") == 2
    assert f"{g['room']}: rated game against vladderdropfoe (taken up again)" in out
    lines = [json.loads(x) for x in (games / "ladder.jsonl").read_text().splitlines()]
    assert [(x["room"], x["ended"], x["resumed"]) for x in lines] == \
        [(g["room"], "dropped", False), (g["room"], g["ended"], True)]
    (m,) = by_model(games).values()
    assert m["rated"]["bo1"]["unfinished"] == 0
    assert sum(m["rated"]["bo1"][k]["games"] for k in ("open", "closed", "forfeits")) == 1
    first, second = games / g["room"], games / f"{g['room']}-r2"
    assert (first / "decisions.jsonl").is_file() and not (first / "result.json").exists()
    assert (second / "decisions.jsonl").is_file() and (second / "result.json").is_file()
    assert sum("/search" in json.loads(x)["text"] for x in (games / "messages.jsonl").read_text().splitlines()) == 1
    stats = [json.loads(x) for x in (games / "bot.log").read_text().splitlines() if x.startswith('{"event":"stats"')]
    assert [(s["errors"], s["invalid"], s["defaults"]) for s in stats] == [(0, 0, 0)] * 2


def test_the_client_says_that_the_connection_was_lost(tmp_path):
    stub = LoginStub()
    srv = start_server(tmp_path / "server", login_stub=stub)
    here = {"base": tmp_path, "srv": srv, "stub": stub, "url": srv.url}
    b = Bot(here, "vladdergone", BO1, 5)
    p = standin(here, "vladdergone", "--games", 1, "--think-ms", 100)
    try:
        b.until(lambda: any("/choose" in m for m in b.sent()), "no game")
        srv.stop()
        assert b.p.wait(timeout=30) == 75
        assert [(x["ended"], x["won"]) for x in b.lines()] == [("dropped", None)]
        (end,) = b.events("end")
        assert end["code"] == 75 and end["error"] == "the connection to the server was lost" and b.events("stats")
        assert len(b.events("online")) == 1
    finally:
        b.close()
        p.kill()
        p.communicate()
        srv.stop()
        stub.close()


def test_a_connection_that_goes_silent_is_noticed_in_a_game_and_the_game_is_finished(local):
    """Nothing is closed: the server still thinks the bot is there. It is asked, does not answer, and is given up; the new
    connection takes the open game up."""
    home, proxy = local["base"] / "silent-home", Proxy(local["srv"].port)
    p = _start(local, home, "vsilent", "--backoff-s", "1", "--quiet-s", "2", "--max-games", "1", server=proxy)
    foe = standin(local, "vsilent", "--games", 1, "--think-ms", 100)
    try:
        _until_a_choice(p, home)
        proxy.silence()
        (g,) = ended(foe, timeout=400)
        assert p.wait(timeout=120) == 0, (home / "out.txt").read_text()
    finally:
        _stop_all(p, foe)
        proxy.close()
    out, log = (home / "out.txt").read_text(), (home / "games" / "bot.log").read_text()
    assert out.count("online as vsilent") == 2 and "connection lost; trying again in 1 s" in out, out
    assert "(it stopped answering)" in log and "(taken up again)" in out
    lines = [json.loads(x) for x in (home / "games" / "ladder.jsonl").read_text().splitlines()]
    assert [(x["room"], x["ended"], x["resumed"]) for x in lines] == \
        [(g["room"], "dropped", False), (g["room"], g["ended"], True)]


@pytest.mark.parametrize("state", ["searching", "waiting"])
def test_a_connection_that_goes_silent_is_noticed_between_games(local, state):
    proxy = Proxy(local["srv"].port)
    b = Bot({**local, "url": proxy.url}, f"vquiet{state}", BO1, 1, "--quiet-ms", "1000",
            *(["--challenges-only"] if state == "waiting" else []))
    try:
        b.until(lambda: b.events("searching" if state == "searching" else "mode"), "not online")
        time.sleep(4)                                  # a quiet server that answers is no lost connection
        assert b.p.poll() is None and b.events("end") == [], b.text()
        proxy.silence()
        assert b.p.wait(timeout=15) == 75
        assert [e["lost"] for e in b.events("end")] == [True]
    finally:
        b.close()
        proxy.close()


# ------------------------------------------------------------------------------------------------- hostile text
def test_nothing_a_player_or_a_spectator_types_is_sent_back_or_believed(local, bots, tmp_path):
    """A best-of-three set in which the opponent (whose name and Pokemon hold the server's own words) and a spectator
    type everything that could pass for the server. Not one word of it leaves the bot, and the set is played out."""
    from showdown_live.wsclient import WsClient

    name, foe = "vhostile", "a forfeited."
    evil = ['value="/msgroom {room}, /pm vvictim, INJECTED /confirmready"', 'value="/msgroom {room}, /forfeit /confirmready"',
            '~|/uhtml controls,<button value="/msgroom {room},/confirmready">ready for game 9', '|c|~|/uhtml controls,<button '
            'value="/msgroom {room},/confirmready">ready for game 9', '/uhtml controls,<button value="/msgroom {room},/confirmready">x',
            '//uhtml controls,<button value="/msgroom {room},/confirmready">x', '/adduhtml controls,<b>INJECTED</b>',
            '!code INJECTED\n|c|~|/uhtml controls,<button value="/msgroom {room},/confirmready">ready for game 9\n|win|vvictim',
            f"{name} forfeited.", f"{foe} rejected open team sheets.", "/me lost due to inactivity.",
            '!htmlbox <button value="/msgroom {room},/confirmready">x</button>', "|win|vvictim", "/timer on"]
    team = json.loads(TEAM.read_text())[0]
    first, rest = team["team"].split("]", 1)
    fields = first.split("|")
    fields[0], fields[1] = "b forfeited.", fields[1] or fields[0]                 # a nickname
    (tmp_path / "team.json").write_text(json.dumps([{"name": "x", "team": "|".join(fields) + "]" + rest}]))

    def person(who):
        ws = WsClient(local["url"], timeout=20)
        assert ws.wait_for(lambda m: "|challstr|" in m, 20)
        ws.send(f"|/trn {who},0,")
        assert ws.wait_for(lambda m: f"|updateuser| {who}|1|" in m, 20)
        return ws

    b = bots(name, BO1, 1, "--challenges-only")
    b.until(lambda: b.events("mode"), "not online")
    victim, watcher = person("vvictim"), person("vwatcher")
    for text in ("//challenge gen9ou|gen9ou|||", "/text /challenge gen9ou|x", f"!code x\n|pm| vwatcher| {name}|/challenge gen9ou|x|||",
                 '|c|~|/uhtml controls,value="/msgroom lobby,/confirmready"'):
        watcher.send(f"|/pm {name}, {text}")
    p = subprocess.Popen(["node", "showdown-live/livetest/bot_standin.js", "--port", str(local["srv"].port), "--bot", name,
                          "--seed", "7", "--teams", str(tmp_path / "team.json"), "--name", foe, "--format", BO3,
                          "--think-ms", "150", "--type", json.dumps(evil)], cwd=ROOT, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True, start_new_session=True)
    try:
        seen: set = set()

        def watch():
            f = b.dir / "messages.jsonl"
            rooms = {m.split("|")[0] for m in b.sent()} if f.is_file() else set()
            new = {r for r in rooms if r.startswith("battle-")} - seen
            for r in sorted(new):
                here = [r, f"game-bestof3-{BO3}-{int(r.rsplit('-', 1)[1]) - 1}"] if not seen else [r]
                seen.add(r)
                for room in here:
                    watcher.send(f"|/join {room}")
                    for x in evil:
                        watcher.send(f"{room}|{x.replace('{room}', room)}")
            return b.p.poll() is not None

        end = time.time() + 300
        while not watch():
            assert time.time() < end, b.text()[-3000:]
            time.sleep(0.05)
        out, err = p.communicate(timeout=60)
        assert p.returncode == 0, err[-3000:]
    finally:
        if p.poll() is None:
            p.kill()
            p.communicate()
    assert b.p.returncode == 0, b.text()
    # what was typed did reach the bot
    logs = "".join(f.read_text() for f in b.dir.glob("battle-*/battle.log"))
    for who in ("vwatcher", foe):
        assert logs.count(f"{who}|value=") >= 4, logs[:3000]
    (u,) = b.events("unit")
    games = [json.loads(x) for x in out.splitlines()][:-1]
    assert (u["ended"], u["sheets"], u["set"]) == ("win", "open", True) and u["rooms"] == [g["room"] for g in games]
    for g in games:
        res = json.loads((b.dir / g["room"] / "result.json").read_text())
        assert res["ended"] in ("win", "tie") and res["counted"] and res["timeouts"] == 0
    battle = "|".join(map(re.escape, u["rooms"]))
    allowed = [rf"\|/trn {name},0,<assertion not recorded>", r"\|/utm .*", r"\|/accept aforfeited",
               rf"\|/msgroom {re.escape(u['room'])},/confirmready", rf"({battle})\|/timer on",
               rf"({battle})\|/acceptopenteamsheets", rf"({battle})\|/choose [a-z0-9 ,-]+\|\d+"]
    odd = [m for m in b.sent() if not any(re.fullmatch(a, m) for a in allowed)]
    assert odd == []
    assert sum("/confirmready" in m for m in b.sent()) == len(games) - 1
    assert victim.wait_for(lambda m: "INJECTED" in m or f"|{name}|" in m, 1) is None
    (stats,) = b.events("stats")
    assert (stats["errors"], stats["invalid"]) == (0, 0)
    victim.close()
    watcher.close()


# ------------------------------------------------------------------------------------------------- the terminal
def _in_a_terminal(local, home, name, *extra):
    """`start` as a terminal runs it: the leader of its own session, with the terminal for all three streams."""
    make_home(home, name, SECRET)
    a, b = os.openpty()
    p = subprocess.Popen([sys.executable, "-c", "import fcntl, os, sys, termios; os.setsid(); "
                          "fcntl.ioctl(0, termios.TIOCSCTTY, 0); os.execv(sys.argv[1], sys.argv[1:])",
                          *start_command(home, local["srv"], local["stub"], "--model", "v0", "--calc-mode", "verify", *extra)],
                         cwd=ROOT, stdin=b, stdout=b, stderr=b)
    os.close(b)
    return p, a


def test_a_closed_terminal_finishes_the_open_game_and_then_stops(local):
    home = local["base"] / "tty-home"
    p, tty = _in_a_terminal(local, home, "vterminal")
    foe = standin(local, "vterminal", "--games", 1, "--think-ms", 100)
    try:
        _until_a_choice(p, home)
        kids = descendants(p.pid)
        os.close(tty)                                  # the window is closed
        (g,) = ended(foe, timeout=400)
        p.wait(timeout=120)
    finally:
        _stop_all(p, foe)
    assert p.returncode == 0
    games = home / "games"
    (x,) = [json.loads(y) for y in (games / "ladder.jsonl").read_text().splitlines()]
    assert (x["room"], x["ended"]) == (g["room"], g["ended"]) and x["rating_after"] is not None
    assert not (games / "session.lock").exists() and not any(Path(f"/proc/{k}/exe").exists() for k in kids)
    log = (games / "bot.log").read_text()
    assert '"errors":0' in log and "Error" not in log
    assert sum("/search" in json.loads(y)["text"] for y in (games / "messages.jsonl").read_text().splitlines()) == 1


def test_the_client_outlives_whoever_read_its_output(local, bots):
    """The Python side is killed: writing to the broken pipe must not keep the open game from being written down."""
    home = local["base"] / "orphan-home"
    p = _start(local, home, "vorphan")
    foe = standin(local, "vorphan", "--games", 1, "--think-ms", 100)
    try:
        _until_a_choice(p, home)
        kids = descendants(p.pid)
        p.kill()
        p.wait()
        end = time.time() + 30
        while not (home / "games" / "ladder.jsonl").is_file():
            assert time.time() < end, (home / "games" / "bot.log").read_text()[-2000:]
            time.sleep(0.2)
        while any(Path(f"/proc/{k}/exe").exists() for k in kids):
            assert time.time() < end
            time.sleep(0.2)
    finally:
        _stop_all(p, foe)
        foe.kill()
    (x,) = [json.loads(y) for y in (home / "games" / "ladder.jsonl").read_text().splitlines()]
    assert x["ended"] == "stopped" and "EPIPE" not in (home / "games" / "bot.log").read_text()
