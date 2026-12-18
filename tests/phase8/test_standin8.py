"""Full games through the local server against the scripted stand-in (written before the code;
docs/verification/phase-8.md, Part B; checks 8.2, 8.7c, 8.8a, 8.8c, 8.10). Development counts only.

    node engine/tools/bot_standin.js --port P --bot Vespasian --games N --seed S --teams FILE
                                     [--format gen9championsvgc2026regmd|gen9championsvgc2026regmdbo3]
                                     [--deny-sheets] [--forfeit-at TURN] [--leave-at TURN] [--timer]
        prints one JSON line per game {"room", "format", "winner", "ended": "win"|"tie"|"forfeit"|"left",
        "errors", "invalid", "refused", "timeouts", "turns", "kinds": {...}} and a last line {"done": true, ...}
    Saved game folder (reading 8): <games_dir>/<room>/ with battle.log (the lines the bot received), odds.jsonl,
    decisions.jsonl, sent.jsonl, result.json {"room", "format", "winner", "ended", "sheets": "open"|"closed",
    "counted": bool}; <games_dir>/results.jsonl gets one line per counted game.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SEED_STANDIN = 81004
TEAMS = ROOT / "engine" / "test" / "fixtures" / "bot-teams" / "legal.txt"


@pytest.fixture(scope="module")
def session(tmp_path_factory):
    from vespasian.bot.session import LocalSession

    base = tmp_path_factory.mktemp("p8session")
    s = LocalSession(base / "rt", model="v0", seed=SEED_STANDIN, games_dir=base / "games", calc_mode="verify",
                     page=False)
    s.start(timeout=60)
    yield s
    s.stop()


def standin(session, *extra, games=1):
    r = subprocess.run(["node", "engine/tools/bot_standin.js", "--port", str(session.info["server_port"]),
                        "--bot", "Vespasian", "--games", str(games), "--seed", str(SEED_STANDIN),
                        "--teams", str(TEAMS), *map(str, extra)],
                       cwd=ROOT, capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stderr[-3000:]
    lines = [json.loads(x) for x in r.stdout.splitlines() if x.strip()]
    assert lines[-1].get("done") is True
    return lines[:-1]


def test_a_full_game_with_no_errors_saved_in_its_folder(session):
    (g,) = standin(session, "--timer")
    assert g["ended"] in ("win", "tie") and g["errors"] == 0 and g["invalid"] == 0 and g["timeouts"] == 0
    d = Path(session.games_dir) / g["room"]
    for f in ("battle.log", "odds.jsonl", "decisions.jsonl", "sent.jsonl", "result.json"):
        assert (d / f).is_file(), f
    res = json.loads((d / "result.json").read_text())
    assert res["counted"] is True and res["sheets"] == "open" and res["format"] == "gen9championsvgc2026regmd"
    counted = [json.loads(x)["room"] for x in (Path(session.games_dir) / "results.jsonl").read_text().splitlines()]
    assert g["room"] in counted


def test_forfeit_is_saved_but_not_counted(session):
    (g,) = standin(session, "--forfeit-at", 2)
    assert g["ended"] == "forfeit" and g["errors"] == 0
    res = json.loads((Path(session.games_dir) / g["room"] / "result.json").read_text())
    assert res["counted"] is False
    counted = (Path(session.games_dir) / "results.jsonl").read_text()
    assert g["room"] not in counted


def test_denied_sheets_play_closed_and_flagged(session):
    (g,) = standin(session, "--deny-sheets")
    assert g["errors"] == 0 and g["invalid"] == 0
    res = json.loads((Path(session.games_dir) / g["room"] / "result.json").read_text())
    assert res["sheets"] == "closed"


def test_bo3_games_each_on_their_own(session):
    games = standin(session, "--format", "gen9championsvgc2026regmdbo3")
    assert 2 <= len(games) <= 3 and all(g["errors"] == 0 for g in games)
    assert len({g["room"] for g in games}) == len(games)
    for g in games:
        dec = [json.loads(x) for x in (Path(session.games_dir) / g["room"] / "decisions.jsonl").read_text()
               .splitlines()]
        assert dec and dec[0]["kind"] == "preview"   # a fresh start each game


def test_the_local_servers_validator_decides(session):
    """8.3a at development size: the stand-in submits each fixture team to the local server (its own validator,
    through the protocol) and reports accepted / rejected with the server's message."""
    fx = ROOT / "engine" / "test" / "fixtures" / "bot-teams"
    for name, expect in (("legal.json", True), ("illegal.json", False)):
        r = subprocess.run(["node", "engine/tools/bot_standin.js", "validate", "--port",
                            str(session.info["server_port"]), "--teams", str(fx / name)],
                           cwd=ROOT, capture_output=True, text=True, timeout=300)
        assert r.returncode == 0, r.stderr[-2000:]
        rows = [json.loads(x) for x in r.stdout.splitlines() if x.strip()]
        fixtures = json.loads((fx / name).read_text())
        assert [x["name"] for x in rows] == [f["name"] for f in fixtures]
        for row, f in zip(rows, fixtures):
            assert row["accepted"] is expect, row
            if not expect:
                assert f["message"] in row["message"], (row, f["message"])


def test_server_game_inputs_identical_to_training(session):
    """8.4a at development size: a finished server game's logged seed, teams and choices are replayed in the engine
    and every decision the bot made is compared with the training path's inputs for the same position."""
    (g,) = standin(session)
    log = session.server_log(g["room"])          # the server's own log.json for that battle (logchallenges)
    r = subprocess.run(["node", "engine/tools/bot_inputs.js", "server", "--log", str(log), "--game",
                        str(Path(session.games_dir) / g["room"])], cwd=ROOT, capture_output=True, text=True,
                       timeout=600)
    assert r.returncode == 0, r.stderr[-2000:]
    rep = json.loads(r.stdout.splitlines()[-1])
    assert rep["positions"] > 0 and rep["identical"] == rep["positions"], rep["differences"][:3]
