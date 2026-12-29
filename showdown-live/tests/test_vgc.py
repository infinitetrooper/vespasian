"""The bot on Showdown and on vgc.bot at once (run.py, cli.py `start`), on this computer only: the pinned Showdown server and
livetest/arena.js in vgc.bot's place. The game client itself is tested in vgc.test.js.

What must hold: both sites play at the same time with one game process and one copy of the model; each site's trouble is its
own; one stop ends both, after their open games; without a token nothing changes; the token is in no file and no output.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import threading
import time
from pathlib import Path

import pytest

from livetest.session import LoginStub, descendants, make_home, start_command, start_server
from showdown_live import Refused, cli, run
from showdown_live.env import read_vgc
from showdown_live.results import format_vgc

ROOT = Path(__file__).resolve().parents[2]
TOKEN = "vgc-Test+Token/7f3a"
LADDERS = "gen9championsvgc2026regmdots,gen9championsvgc2026regmdrandom"
TEAMS = str(ROOT / "engine" / "test" / "fixtures" / "bot-teams" / "legal.json")
SEED = 121301


# ------------------------------------------------------------------------------------------------- the settings
def _env(tmp_path, text):
    f = tmp_path / ".env"
    f.write_text(text)
    f.chmod(0o600)
    return f


def test_the_token_comes_from_the_file_only_and_the_name_is_optional(tmp_path, monkeypatch):
    monkeypatch.setenv("VGC_BOT_TOKEN", "from-the-environment")
    assert read_vgc(tmp_path / ".env") is None
    assert read_vgc(_env(tmp_path, "HF_TOKEN=x\nVGC_BOT_TOKEN=\n")) is None
    assert read_vgc(_env(tmp_path, f"HF_TOKEN=x\nVGC_BOT_TOKEN='{TOKEN}'\n")) == ("Vespasian", TOKEN, [])
    assert read_vgc(_env(tmp_path, f"VGC_BOT_NAME=Other\nVGC_BOT_TOKEN={TOKEN}\n"))[0] == "Other"
    (tmp_path / ".env").chmod(0o644)
    (warning,) = read_vgc(tmp_path / ".env")[2]
    assert "chmod 600" in warning and TOKEN not in warning


def test_no_test_can_reach_the_real_site(monkeypatch):
    assert run.vgc_address(None, None, {}) == run.VGC_SERVER
    assert run.vgc_address(None, "ws://127.0.0.1:1/", {}) is None                # a test of Showdown alone
    assert run.vgc_address("ws://127.0.0.1:1/", None, {}) == "ws://127.0.0.1:1/"
    with pytest.raises(Refused, match="only connect to this computer"):
        run.vgc_address(None, None, {"SHOWDOWN_LIVE_LOOPBACK_ONLY": "1"})
    with pytest.raises(Refused, match="for tests only"):
        run.vgc_address("wss://vgc.bot/", None, {})
    monkeypatch.setenv("VESPASIAN_CALC_VERIFY", "1")
    with pytest.raises(Refused):
        run.vgc_address(None, None, {})


def test_only_vgc_without_a_token_is_refused(tmp_path, capsys):
    assert cli.main(["start", "--only", "vgc", "--home", str(tmp_path / "home")]) == 2
    assert "no VGC_BOT_TOKEN" in capsys.readouterr().err


def test_the_results_per_ladder_count_a_battle_once(tmp_path):
    assert format_vgc(tmp_path) == []
    row = {"format": "gen9championsvgc2026regmdots", "set": False, "won": True, "ended": "win", "model": "MD-V2 I1", "model_sha": "a" * 12}
    rows = [{**row, "room": "b-1", "won": None, "ended": "dropped"}, {**row, "room": "b-1"}, {**row, "room": "b-2", "won": False,
            "ended": "forfeit"}, {**row, "room": "b-3", "format": "gen9championsvgc2026regmdrandom", "won": None, "ended": "stopped"}]
    (tmp_path / "ladder.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    assert format_vgc(tmp_path) == [f"vgc.bot, model MD-V2 I1 ({'a' * 12})", "  open sheets: 2 games, 1 won, 1 lost (50%)",
                                    "  closed sheets, random teams: 0 games, 0 won, 0 lost; left before the end 1"]


# ------------------------------------------------------------------------------------------------- the two together
class Arena:
    """livetest/arena.js as a process; .ended: one line per battle that is over."""

    def __init__(self, *more):
        self.proc = subprocess.Popen(["node", "showdown-live/livetest/arena.js", "--name", "Vespasian", "--token", TOKEN, "--ladders",
                                      LADDERS, *more], cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.url, self.ended = json.loads(self.proc.stdout.readline())["url"], []
        threading.Thread(target=lambda: self.ended.extend(map(json.loads, self.proc.stdout)), daemon=True).start()

    def tell(self, what):
        self.proc.stdin.write(what + "\n")
        self.proc.stdin.flush()


class Both:
    """`start` on both sites; an opponent that keeps finding the bot on Showdown."""

    def __init__(self, tmp_path, *more, arena=()):
        from vespasian.league import sources, versions

        league = tmp_path / "run"
        versions.save_version(league / "versions" / "V1.pt", sources.v0(SEED)[0], version=1, training_step=0)
        (league / "league.json").write_text(json.dumps({"best": 1}))
        self.dir, self.home, self.out = tmp_path, make_home(tmp_path / "home", "vsptwo"), tmp_path / "out.txt"
        _env(tmp_path, f"HF_TOKEN=x\nVGC_BOT_TOKEN={TOKEN}\n")
        self.stub, self.arena = LoginStub(), Arena(*arena)
        self.srv = start_server(tmp_path / "rt", login_stub=self.stub)
        self.log = open(self.out, "w")
        self.bot = subprocess.Popen(start_command(self.home, self.srv, self.stub, "--vgc-server", self.arena.url, "--league", league,
                                                  "--calc-mode", "verify", "--backoff-s", "0.5", *more),
                                    cwd=ROOT, stdout=self.log, stderr=subprocess.STDOUT)
        self.foe = subprocess.Popen(["node", "showdown-live/livetest/bot_standin.js", "--ladder", "--port", str(self.srv.port), "--bot",
                                     "vsptwo", "--seed", str(SEED), "--teams", TEAMS, "--name", "vsptwofoe", "--games", "9",
                                     "--think-ms", "50"], cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)

    def text(self):
        return self.out.read_text()

    def until(self, what, seconds=90):
        end = time.time() + seconds
        while not (what(self.text()) if callable(what) else what in self.text()):
            assert time.time() < end and self.bot.poll() is None, self.text()
            time.sleep(0.1)

    def rows(self, folder):
        f = self.home / folder / "ladder.jsonl"
        return [json.loads(x) for x in f.read_text().splitlines()] if f.is_file() else []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.arena.proc.stdin.close()
        for p in (self.bot, self.foe, self.arena.proc):
            if p.poll() is None:
                p.kill()
            p.wait()
        self.srv.stop()
        self.stub.close()
        self.log.close()


def _alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


def test_both_play_at_once_with_one_game_process_and_one_stop_ends_them(tmp_path):
    """The first run as vgc.bot asks for it: it comes online paused, and plays there once it is resumed."""
    with Both(tmp_path, arena=("--paused",)) as b:
        b.until("vgc.bot: paused")
        b.until("Showdown: battle-")
        assert not b.rows("games-vgc")
        b.arena.tell("resume")
        b.until("vgc.bot: resumed")
        b.until(lambda t: len(b.rows("games-vgc")) >= 2 and len(b.rows("games")) >= 1)
        below = descendants(b.bot.pid)
        assert len(below) == 1, below                             # the game process, for both
        b.bot.send_signal(signal.SIGTERM)
        assert b.bot.wait(timeout=90) == 0, b.text()
        assert not any(_alive(p) for p in below)
        time.sleep(0.3)
        vgc, showdown = b.rows("games-vgc"), b.rows("games")
        assert {r["ended"] for r in vgc + showdown} <= {"win", "tie"}, vgc + showdown
        assert {r["room"] for r in vgc} == {x["room"] for x in b.arena.ended} and not any(x["refused"] for x in b.arena.ended)
        assert {r["model_sha"] for r in vgc} == {r["model_sha"] for r in showdown}
        said = b.text()
        assert "Showdown: Stopping" in said and "vgc.bot: Stopping" in said and "vgc.bot, model V1" in said
        assert not (b.home / "games" / "session.lock").exists()
        for f in (x for x in tmp_path.rglob("*") if x.is_file() and x != tmp_path / ".env"):
            assert TOKEN.encode() not in f.read_bytes(), f


def test_one_sites_trouble_is_its_own(tmp_path):
    with Both(tmp_path) as b:
        b.until(lambda _: b.rows("games-vgc"))
        b.arena.tell("drop")                                      # a restart of the site, a battle open: taken up again
        b.until(lambda t: "vgc.bot: connection lost" in t and t.count("vgc.bot: online") == 2)
        n = len(b.rows("games-vgc"))
        b.until(lambda _: len(b.rows("games-vgc")) > n + 1)
        assert b.text().count("Showdown: online") == 1
        b.arena.tell("kick")                                      # another login: no retry, and Showdown plays on
        b.until("vgc.bot: no more games here. The other site goes on.")
        n = len(b.rows("games"))
        b.until(lambda _: len(b.rows("games")) > n)
        b.bot.send_signal(signal.SIGTERM)
        assert b.bot.wait(timeout=90) == 2 and b.text().count("vgc.bot: online") == 2, b.text()


def test_when_the_game_process_dies_both_come_back(tmp_path):
    with Both(tmp_path) as b:
        b.until(lambda t: "Showdown: battle-" in t and b.rows("games-vgc"))
        (pid,) = descendants(b.bot.pid)
        os.kill(pid, signal.SIGKILL)
        b.until(lambda t: t.count("Showdown: online") == 2 and t.count("vgc.bot: online") == 2)
        assert len(descendants(b.bot.pid)) == 1
        n = len(b.rows("games-vgc"))
        b.until(lambda _: len(b.rows("games-vgc")) > n)
        b.bot.send_signal(signal.SIGTERM)
        time.sleep(1)
        b.bot.send_signal(signal.SIGINT)                          # at once
        assert b.bot.wait(timeout=30) in (0, 1), b.text()


@pytest.mark.parametrize("only", ["vgc", "showdown"])
def test_one_site_alone(tmp_path, only):
    with Both(tmp_path, "--only", only, "--max-games", "1") as b:
        assert b.bot.wait(timeout=90) == 0, b.text()
        assert bool(b.rows("games-vgc")) is (only == "vgc") and bool(b.rows("games")) is (only == "showdown")
        assert "vgc.bot: " not in b.text()
