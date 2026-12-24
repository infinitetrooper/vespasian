"""Rated ladder games (phase 10, part D), only ever on this computer: the pinned Showdown server on 127.0.0.1 with the
login stub, and a scripted opponent that uses the same server's rated search. The refusals come first: each is made
before anything connects. The client's protocol handling is in showdown-live/tests/release_ladder.test.js.

    python -m vespasian.bot live --account NAME --confirm-live --ladder bo1|bo3 --confirm-ladder --max-games N
                                 --team FILE [--stop-grace-s S]
    live.ladder_preflight(kind, *, confirm, max_games, team, stop_grace_s=None) -> dict | None
"""
from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FX = ROOT / "engine" / "test" / "fixtures" / "bot-teams"
TEAM = FX / "legal.json"
SEED_LADDER = 101001
BO1, BO3 = "gen9championsvgc2026regmd", "gen9championsvgc2026regmdbo3"
SECRET = "planted-ladder-password-" + os.urandom(6).hex()


# ------------------------------------------------------------------------------------------------- refusals
FULL = ["--confirm-live", "--ladder", "bo1", "--confirm-ladder", "--max-games", "1", "--team", str(TEAM)]


def _without(*names):
    out, skip = [], False
    for i, x in enumerate(FULL):
        if skip:
            skip = False
        elif x in names:
            skip = x in ("--max-games", "--team", "--ladder")
        else:
            out.append(x)
    return out


def _illegal(tmp_path):
    f = tmp_path / "illegal.json"
    f.write_text(json.dumps([json.loads((FX / "illegal.json").read_text())[0]]))
    return _without("--team") + ["--team", str(f)]


@pytest.mark.parametrize("args, says", [
    (_without("--confirm-live"), "--confirm-live"),
    (_without("--confirm-ladder"), "--confirm-ladder"),
    (_without("--max-games"), "--max-games"),
    (_without("--max-games") + ["--max-games", "0"], "--max-games"),
    (_without("--team"), "--team"),
    (_without("--team") + ["--team", "/no/such/team.txt"], "no such file"),
    (_illegal, "Species Clause"),
    (_without("--ladder"), "--ladder"),
])
def test_each_missing_piece_refuses_before_connecting(tmp_path, args, says):
    args = args(tmp_path) if callable(args) else args
    lis = socket.socket()
    lis.bind(("127.0.0.1", 0))
    lis.listen()
    lis.setblocking(False)
    url = f"127.0.0.1:{lis.getsockname()[1]}"
    r = subprocess.run([sys.executable, "-m", "vespasian.bot", "live", "--account", "vbot", "--server",
                        f"ws://{url}/showdown/websocket", "--login-server", f"http://{url}/action.php", "--runtime",
                        str(tmp_path / "rt"), *args], cwd=ROOT, capture_output=True, text=True, timeout=120,
                       env={**os.environ, "VESPASIAN_BOT_PASSWORD": SECRET})
    assert r.returncode == 2 and says in r.stderr, r.stderr
    assert SECRET not in r.stdout + r.stderr
    with pytest.raises(BlockingIOError):
        lis.accept()
    lis.close()
    assert not (tmp_path / "rt").exists()


def test_preflight_values():
    from showdown_live import run as live

    assert live.ladder_preflight(None, confirm=False, max_games=None, team=None) is None
    p = live.ladder_preflight("bo3", confirm=True, max_games=5, team=TEAM)
    assert p == {"kind": "bo3", "format": BO3, "max_games": 5, "stop_grace_s": 3600}
    assert live.ladder_preflight("bo1", confirm=True, max_games=5, team=TEAM, stop_grace_s=0)["stop_grace_s"] == 0


# ------------------------------------------------------------------------------------------------- on the local server
@pytest.fixture(scope="module")
def local(tmp_path_factory):
    from showdown_live import run as live
    from livetest.session import start_server

    base = tmp_path_factory.mktemp("p10ladder")
    stub = live.LoginStub()
    srv = start_server(base / "server", login_stub=stub)
    yield {"base": base, "srv": srv, "stub": stub, "url": f"ws://127.0.0.1:{srv.port}/showdown/websocket"}
    srv.stop()
    stub.close()


class Bot:
    """The bot client process in ladder mode, with the stand-in pipeline and brain."""

    def __init__(self, local, name, fmt, games, *extra, team=TEAM):
        self.dir = local["base"] / name
        self.out = open(local["base"] / f"{name}.log", "w+")
        self.p = subprocess.Popen(
            ["node", "showdown-live/src/main.js", "--url", local["url"], "--name", name, "--login-server",
             local["stub"].url, "--use-password-env", "--games-dir", str(self.dir), "--random-brain",
             "--standin-pipeline", "--no-chat", "--team", str(team), "--ladder", fmt, "--max-games", str(games),
             "--search-delay-ms", "300", *map(str, extra)],
            cwd=ROOT, stdout=self.out, stderr=subprocess.STDOUT, env={**os.environ, "VESPASIAN_BOT_PASSWORD": SECRET},
            start_new_session=True)

    def text(self):
        self.out.flush()
        return Path(self.out.name).read_text()

    def sent(self):
        f = self.dir / "messages.jsonl"
        return [json.loads(x)["text"] for x in f.read_text().splitlines()] if f.is_file() else []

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


def standin(local, bot, *extra):
    return subprocess.Popen(["node", "showdown-live/livetest/bot_standin.js", "--ladder", "--port", str(local["srv"].port),
                             "--bot", bot, "--seed", str(SEED_LADDER), "--teams", str(TEAM), "--name", bot + "foe",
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


def test_challenges_are_declined_while_laddering(local, bots):
    b = bots("vladderdec", BO1, 1)
    b.until(lambda: any(m.startswith("|/search") for m in b.sent()), "no search")
    p = subprocess.run(["node", "-e", """
const ws = new WebSocket(process.argv[1]); const send = t => ws.send(t);
ws.onmessage = e => { const t = String(e.data);
  if (t.includes('|challstr|')) send('|/trn challenger,0,');
  if (/updateuser\\|.challenger\\|1/.test(t)) { send('|/utm ' + process.argv[2]); send('|/challenge vladderdec, %s'); }
  if (/rejected the challenge|rejected your challenge|\\/log .*reject/i.test(t)) { console.log('declined'); process.exit(0); } };
setTimeout(() => process.exit(1), 60000);""" % BO1, local["url"], json.loads(TEAM.read_text())[0]["team"]],
                       cwd=ROOT, capture_output=True, text=True, timeout=90)
    b.until(lambda: "|/reject challenger" in b.sent(), "not declined")
    assert p.stdout.strip() == "declined", p.stderr
    assert not any(m.startswith("|/accept ") for m in b.sent())
    b.p.send_signal(signal.SIGTERM)
    assert b.p.wait(timeout=30) == 0
    assert "|/cancelsearch" in b.sent() and b.lines() == []


def test_the_first_signal_finishes_the_open_game(local, bots):
    b = bots("vladderstop", BO1, 5)
    p = standin(local, "vladderstop", "--games", 1)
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
    p = standin(local, name, "--games", 1)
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


def test_the_live_command_end_to_end(local):
    """`python -m vespasian.bot live --ladder bo1`: the guard, the real (untrained) model and the real pipeline;
    Ctrl-C in the first of three rated games lets it finish, then the summary. The calculator runs in its development mode, as in Phase 8's tests."""
    from showdown_live import safety

    rt = local["base"] / "live-rt"
    p = subprocess.Popen([sys.executable, "-m", "vespasian.bot", "live", "--account", "vladderlive", "--confirm-live",
                          "--server", local["url"], "--login-server", local["stub"].url, "--model", "v0", "--runtime",
                          str(rt), "--calc-mode", "verify", "--ladder", "bo1", "--confirm-ladder", "--max-games", "3",
                          "--team", str(TEAM)], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                         start_new_session=True, env={**os.environ, "VESPASIAN_BOT_PASSWORD": SECRET})
    foe = standin(local, "vladderlive", "--games", 1)
    sent = rt / "games" / "messages.jsonl"
    try:
        end = time.time() + 240
        while not (sent.is_file() and "/choose" in sent.read_text()):
            assert time.time() < end and p.poll() is None, "no game"
            time.sleep(0.2)
        p.send_signal(signal.SIGINT)
        ended(foe, timeout=400)
        out, err = p.communicate(timeout=120)
    finally:
        for q in (p, foe):
            if q.poll() is None:
                q.terminate()
                q.wait(timeout=30)
    assert p.returncode == 0, err[-3000:]
    assert "3 rated games" in out and "Stopping: an open game is finished first" in out and "Rated Bo1: rating 1000 at the start" in out, out
    (x,) = [json.loads(y) for y in (rt / "games" / "ladder.jsonl").read_text().splitlines()]
    dec = [json.loads(y) for y in (rt / "games" / x["room"] / "decisions.jsonl").read_text().splitlines()]
    assert dec and x["ended"] in ("win", "tie")
    assert '"errors":0' in (rt / "bot.log").read_text().replace(" ", "")
    assert SECRET not in out + err and safety.find_secret(SECRET, [local["base"]]) == []


def test_a_lost_connection_ends_with_a_summary_and_no_reconnect(tmp_path, bots):
    from showdown_live import run as live
    from livetest.session import start_server

    stub = live.LoginStub()
    srv = start_server(tmp_path / "server", login_stub=stub)
    here = {"base": tmp_path, "srv": srv, "stub": stub, "url": f"ws://127.0.0.1:{srv.port}/showdown/websocket"}
    b = Bot(here, "vladderdrop", BO1, 5)
    p = standin(here, "vladderdrop", "--games", 1)
    try:
        b.until(lambda: any("/choose" in m for m in b.sent()), "no game")
        srv.stop()
        assert b.p.wait(timeout=30) == 1
        assert [(x["ended"], x["won"]) for x in b.lines()] == [("dropped", None)]
        text = b.text()
        assert '"event":"ladder_end"' in text and '"event":"stats"' in text and "connection to the server was lost" in text
        assert text.count('"event":"online"') == 1
    finally:
        b.close()
        p.kill()
        p.communicate()
        srv.stop()
        stub.close()
