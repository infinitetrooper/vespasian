"""Which model `start` plays: a release's name and one of its versions, or its latest one, which the bot follows between
games (showdown_live/models.py)."""
from __future__ import annotations

import copy
import json
import signal
import subprocess
import time
from pathlib import Path

import pytest

from livetest.session import LoginStub, make_home, start_command, start_server
from showdown_live import Refused, cli, models, run
from test_connection import BATTLE, ONLINE, UNIT, FakeClient, _session

ROOT = Path(__file__).resolve().parents[2]
TEAMS = "engine/test/fixtures/bot-teams/legal.json"
SEED = 101004
LIST = {"MD-V1": "runs/final", "MD-V10": "runs/ten", "Champions-V1": "runs/champions"}


# ------------------------------------------------------------------------------------------------- the words
@pytest.mark.parametrize("words, want", [
    ([], ("MD-V1", "latest")),
    (["MD-V1"], ("MD-V1", "latest")),
    (["mdv1"], ("MD-V1", "latest")),
    (["MD-V1", "latest"], ("MD-V1", "latest")),
    (["MD-V1", "V7"], ("MD-V1", 7)),
    (["md-v1", "7"], ("MD-V1", 7)),
    (["MD-V1-latest"], ("MD-V1", "latest")),
    (["MD-V1-V7"], ("MD-V1", 7)),
    (["mdv1v12"], ("MD-V1", 12)),
    (["MD-V10"], ("MD-V10", "latest")),
    (["MD-V10", "v3"], ("MD-V10", 3)),
    (["champions-v1", "latest"], ("Champions-V1", "latest")),
    (["latest"], ("MD-V1", "latest")),
    (["V7"], ("MD-V1", 7)),
    (["MD-V10", "I8"], ("MD-V10", 8)),
    (["md-v10-i8"], ("MD-V10", 8)),
    (["mdv1i8"], ("MD-V1", 8)),
    (["I8"], ("MD-V1", 8)),
])
def test_a_model_and_a_version_can_be_written_in_every_natural_way(words, want):
    assert models.pick(words, LIST) == want


@pytest.mark.parametrize("words", [["MD-V2"], ["MD-V1", "best"], ["MD-V1", "V7", "V8"], ["MD-V1", "MD-V10"], ["MD-V11"],
                                   ["MD-V1", "-3"], ["V1.5"], ["MD-V1", "V0"], ["MD-V1", "I0"], [""]])
def test_anything_else_is_refused_and_the_models_are_named(words):
    with pytest.raises(Refused) as e:
        models.pick(words, LIST)
    assert all(name in str(e.value) for name in LIST)


@pytest.mark.parametrize("argv, words, rest", [
    (["MD-V1", "--latest"], ["MD-V1", "latest"], {}),
    (["MD-V1", "-latest"], ["MD-V1", "latest"], {}),
    (["MD-V1", "--v7", "--challenges-only"], ["MD-V1", "v7"], {"challenges_only": True}),
    (["--challenges-only", "MD-V1", "V7"], ["MD-V1", "V7"], {"challenges_only": True}),
    (["MD-V1", "--i8"], ["MD-V1", "i8"], {}),
    (["--max-games", "3", "MD-V1"], ["MD-V1"], {"max_games": 3}),
    (["--model", "latest"], [], {"model": "latest"}),
    ([], [], {"model": None, "challenges_only": False}),
])
def test_the_command_line_takes_them_with_dashes_and_beside_options(argv, words, rest):
    a = cli.parse(["start", *argv])
    assert a.which == words and {k: getattr(a, k) for k in rest} == rest


@pytest.mark.parametrize("argv", [["MD-V1", "--model", "5"], ["MD-V1", "--league", "x"], ["V7", "--model-file", "x"]])
def test_a_name_and_a_development_option_do_not_go_together(argv, tmp_path, capsys):
    assert cli.main(["start", *argv, "--home", str(tmp_path), "--server", "ws://127.0.0.1:1", "--login-server",
                     "http://127.0.0.1:1"]) == 2
    assert "goes without" in capsys.readouterr().err


def test_the_list_in_the_repository():
    listed = {"MD-V3": "md-v3", "MD-V2": "md-v2", "MD-V1": "final"}           # the newest first: the one a double click plays
    assert list(models.read_models().items()) == [(k, str(ROOT / "runs" / v)) for k, v in listed.items()]


@pytest.mark.parametrize("text", ["", "[]", "{}", '{"MD-V1": 3}', '{"MD-V1": "a", "mdv1": "b"}', '{"V7": "a"}', '{"I7": "a"}', '{"latest": "a"}'])
def test_a_list_that_cannot_be_used_is_refused_with_its_name(tmp_path, text):
    f = tmp_path / "models.json"
    f.write_text(text)
    with pytest.raises(Refused, match="models.json"):
        models.read_models(f)


# ------------------------------------------------------------------------------------------------- the latest version
def promote(league, n, best=None):
    from vespasian.league import sources, versions

    versions.save_version(league / "versions" / f"V{n}.pt", sources.v0(SEED + n)[0], version=n, training_step=0)
    (league / "league.json").write_text(json.dumps({"best": n if best is None else best}))


def test_a_promotion_is_seen_once_and_only_when_the_league_says_so(tmp_path):
    promote(tmp_path, 1)
    said = []
    f = models.Follow(tmp_path, "MD-V1", said.append)
    _, label, sha = f.first()
    assert label == "MD-V1 V1" and f.newer() is None
    promote(tmp_path, 2, best=1)                      # written, not promoted yet
    assert f.newer() is None
    (tmp_path / "league.json").write_text('{"be')     # being written
    assert f.newer() is None
    (tmp_path / "league.json").write_text('{"best": 2}')
    model, label, sha2 = f.newer()
    assert label == "MD-V1 V2" and sha2 != sha and not model.training
    assert f.newer() is None and said == []


def test_a_promoted_version_that_cannot_be_played_is_said_once_and_the_bot_goes_on(tmp_path):
    promote(tmp_path, 1)
    said = []
    f = models.Follow(tmp_path, "MD-V1", said.append)
    f.first()
    (tmp_path / "versions" / "V2.pt").write_bytes(b"no model")
    (tmp_path / "league.json").write_text('{"best": 2}')
    assert f.newer() is None and f.newer() is None
    assert len(said) == 1 and "V2.pt" in said[0] and "MD-V1 V1" in said[0]


# ------------------------------------------------------------------------------------------------- between games
class Following:
    """A Follow that has a newer version from the first time it is asked."""

    def __init__(self):
        self.asked, self.next = 0, ("model 8", "MD-V1 V8", "8" * 12)

    def newer(self):
        self.asked += 1
        got, self.next = self.next, None
        return got


def follow(tmp_path, monkeypatch, lines, code=0, every=0.0, stop=None, log=None):
    monkeypatch.setattr(run, "NEWER_EVERY_S", every)
    said = []
    s = _session(tmp_path, stop or run.Stop(), log or said.append)
    s.follow = Following()
    client = FakeClient(lines, code)
    got = s._follow(client)
    return s, client, got[0], said


def test_an_idle_bot_is_asked_to_end_between_games_without_a_time_limit(tmp_path, monkeypatch):
    s, client, code, said = follow(tmp_path, monkeypatch, [ONLINE, "wait"])
    assert client.sent == [signal.SIGUSR2] and code == 0 and s.next[1] == "MD-V1 V8"
    assert any("MD-V1 V8" in x for x in said)


def test_an_open_game_is_never_interrupted_and_its_end_is_the_moment(tmp_path, monkeypatch):
    def a_long_game():
        yield from (ONLINE, BATTLE)
        time.sleep(1)                                                  # and it ends with its game open

    s, client, code, _ = follow(tmp_path, monkeypatch, a_long_game(), every=0.3)
    assert client.sent == [] and s.next is None and s.follow.asked == 0
    # the period has not passed when the game ends: its end is a moment to look all the same
    s, client, code, _ = follow(tmp_path, monkeypatch, [ONLINE, BATTLE, UNIT, "wait"], every=3600.0)
    assert client.sent == [signal.SIGUSR2] and s.next[1] == "MD-V1 V8"


def test_a_stop_during_the_switch_is_still_a_first_stop(tmp_path, monkeypatch):
    stop = run.Stop()

    def log(line):
        if "MD-V1 V8" in line:
            stop.count = 1

    def lines():
        yield from (ONLINE, "wait")
        time.sleep(1)

    client = FakeClient(lines(), 0)
    monkeypatch.setattr(run, "NEWER_EVERY_S", 0.0)
    s = _session(tmp_path, stop, log)
    s.follow = Following()
    s._follow(client)
    assert client.sent == [signal.SIGUSR2, signal.SIGTERM]


class Brain:
    def __init__(self):
        self.model = "model 7"

    def use(self, model):
        self.model = model


@pytest.mark.parametrize("code, stops, left, want, model, starts", [
    (0, 0, None, 1, "model 8", 2),              # the switch, then a second client (which ends with 1)
    (0, 1, None, 0, "model 7", 1),              # he stopped it meanwhile
    (0, 0, 0, 0, "model 7", 1),                 # --max-games is reached
    (run.LOST, 0, None, run.LOST, "model 7", 1),       # a lost connection may have a game open: it keeps its model
])
def test_the_new_version_plays_only_after_a_clean_end(tmp_path, monkeypatch, code, stops, left, want, model, starts):
    stop, args = run.Stop(), []
    s = _session(tmp_path, stop, lambda _: None)
    s.brain, s.left = Brain(), left
    s.args = ["--model-label", "MD-V1 V7", "--model-sha", "7" * 12]
    monkeypatch.setattr(s, "_guard", lambda: None)
    monkeypatch.setattr(run, "terminate", lambda p: None)
    monkeypatch.setattr(run, "start_client", lambda a, *_: args.append(list(a)))

    def client(_):
        if len(args) > 1:
            return 1, 5.0
        s.next = ("model 8", "MD-V1 V8", "8" * 12)
        stop.count = stops
        return code, 5.0

    monkeypatch.setattr(s, "_follow", client)
    assert s.attempt()[0] == want and s.brain.model == model and len(args) == starts
    if starts == 2:
        assert args[1][:4] == ["--model-label", "MD-V1 V8", "--model-sha", "8" * 12]


def test_copies_follow_by_themselves_and_hold_the_same_model(tmp_path):
    """Two sites: each changes between its own games, and the newer model is loaded once."""
    promote(tmp_path, 1)
    a = models.Follow(tmp_path, "MD-V1", print)
    first = a.first()
    b = copy.copy(a)
    promote(tmp_path, 2)
    assert a.newer()[0] is b.newer()[0] is not first[0]
    assert a.newer() is None and b.newer() is None


def test_a_promotion_during_a_game_plays_from_the_next_game_on(tmp_path):
    """The whole of it on the private server: V1 finishes the game that is open, V2 plays the next one."""
    league, home = tmp_path / "run", make_home(tmp_path / "home", "vfollow")
    promote(league, 1)
    stub = LoginStub()
    srv = start_server(tmp_path / "rt", login_stub=stub)
    out = tmp_path / "out.txt"
    log = open(out, "w")
    p = subprocess.Popen(start_command(home, srv, stub, "--league", league, "--calc-mode", "verify", "--max-games", 2),
                         cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
    foe = subprocess.Popen(["node", "showdown-live/livetest/bot_standin.js", "--ladder", "--port", str(srv.port), "--bot",
                            "vfollow", "--seed", str(SEED), "--teams", TEAMS, "--name", "vfollowfoe", "--games", "2",
                            "--think-ms", "300"], cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    try:
        sent, end = home / "games" / "messages.jsonl", time.time() + 120
        while not (sent.is_file() and "/choose move" in sent.read_text()):
            assert time.time() < end and p.poll() is None, out.read_text()
            time.sleep(0.1)
        promote(league, 2)
        assert p.wait(timeout=240) == 0, out.read_text()
    finally:
        for q in (p, foe):
            if q.poll() is None:
                q.kill()
            q.wait()
        srv.stop()
        stub.close()
        log.close()
    rows = [json.loads(x) for x in (home / "games" / "ladder.jsonl").read_text().splitlines()]
    assert [r["model"] for r in rows] == ["V1", "V2"] and rows[0]["model_sha"] != rows[1]["model_sha"]
    assert all(r["ended"] in ("win", "tie") and "resumed_by" not in r for r in rows), rows
    assert out.read_text().count("online as vfollow") == 2


# ------------------------------------------------------------------------------------------------- the results
def test_a_model_saved_before_it_had_a_release_name_is_one_model_with_its_later_games(tmp_path):
    from showdown_live.results import by_model

    row = {"format": "x", "set": False, "rooms": [], "opponent": "x", "sheets": "open", "won": True, "ended": "win",
           "rating_before": 1000, "rating_after": 1020}
    (tmp_path / "ladder.jsonl").write_text("".join(json.dumps({**row, "t": t, "room": f"b-{t}", "model": m, "model_sha": s}) + "\n"
                                                   for t, m, s in ((1, "V7", "a" * 12), (2, "MD-V1 V7", "a" * 12), (3, "MD-V2 V7", "b" * 12))))
    got = by_model(tmp_path)
    assert list(got) == [f"MD-V1 V7 ({'a' * 12})", f"MD-V2 V7 ({'b' * 12})"]
    assert got[f"MD-V1 V7 ({'a' * 12})"]["rated"]["bo1"]["open"]["games"] == 2


def test_an_iteration_is_said_as_one_and_followed(tmp_path):
    from vespasian.league import names, sources, versions

    def store(n):
        versions.save_version(names.ITERATIONS.file(tmp_path, n), sources.v0(SEED + n)[0], version=n, training_step=0)
        (tmp_path / "league.json").write_text(json.dumps({"best": n}))

    store(8)
    f = models.Follow(tmp_path, "MD-V2", print)
    assert f.first()[1] == "MD-V2 I8"
    store(9)
    assert f.newer()[1] == "MD-V2 I9"
