"""`start --open` and `start --close`: one kind of team sheets only. The client's side is in sheets_only.test.js."""
import json
import subprocess

import pytest

from livetest.session import make_home, start_command
from showdown_live import cli, run
from test_ladder10 import BO1, BO3, ROOT, bots, ended, local, standin  # noqa: F401 (local and bots are fixtures)


@pytest.mark.parametrize("argv,sheets,fmt", [
    ([], None, "bo1"), (["--format", "bo3"], None, "bo3"),
    (["--open"], "open", "bo3"), (["--open-team-sheets"], "open", "bo3"), (["--open", "--format", "bo3"], "open", "bo3"),
    (["--close"], "closed", "bo1"), (["--closed"], "closed", "bo1"), (["--closed-team-sheets"], "closed", "bo1"),
    (["MD-V1", "I8", "--look-ahead", "--open"], "open", "bo3"),
])
def test_the_flags_and_the_format_they_choose(argv, sheets, fmt):
    a = cli.parse(["start", *argv])
    assert (a.sheets, run.rated_format(a.format, a.sheets)) == (sheets, fmt)


def test_open_and_close_do_not_go_together():
    with pytest.raises(SystemExit):
        cli.parse(["start", "--open", "--close"])


@pytest.mark.parametrize("argv,says", [(["--open", "--format", "bo1"], "best of three"),
                                       (["--close", "--format", "bo3"], "best of one")])
def test_a_format_that_cannot_keep_the_promise_is_refused_before_anything_connects(argv, says, tmp_path, capsys):
    assert cli.main(["start", *argv, "--home", str(tmp_path), "--server", "ws://127.0.0.1:1", "--login-server",
                     "http://127.0.0.1:1/"]) == 2
    assert says in capsys.readouterr().err


def test_close_on_a_real_server_whose_opponent_accepts_open_sheets(local, bots):  # noqa: F811
    b = bots("vsheetsclosed", BO1, 1, "--sheets", "closed")
    ended(standin(local, "vsheetsclosed", "--games", 1))
    assert b.p.wait(timeout=60) == 0, b.text()
    (x,) = b.lines()
    assert (x["format"], x["sheets"], x["ended"]) == (BO1, "closed", "win")
    assert [m.split("|")[1] for m in b.sent() if "openteamsheets" in m] == ["/rejectopenteamsheets"]


def test_open_on_a_real_server_plays_best_of_three_with_open_sheets(local, bots):  # noqa: F811
    b = bots("vsheetsopen", BO3, 1, "--sheets", "open")
    ended(standin(local, "vsheetsopen", "--games", 1, "--format", BO3))
    assert b.p.wait(timeout=60) == 0, b.text()
    (x,) = b.lines()
    assert (x["format"], x["set"], x["sheets"]) == (BO3, True, "open")


@pytest.mark.parametrize("flag,fmt,kind", [("--open", BO3, "open"), ("--close", BO1, "closed")])
def test_the_whole_start_command(local, tmp_path, flag, fmt, kind):  # noqa: F811
    name = f"vstart{kind}"
    home = make_home(tmp_path / "home", name)
    p = subprocess.Popen(start_command(home, local["srv"], local["stub"], "--model", "v0", "--calc-mode", "verify",
                                       "--max-games", 1, flag), cwd=ROOT, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True)
    foe = standin(local, name, "--games", 1, "--format", fmt)
    try:
        out, _ = p.communicate(timeout=240)
    finally:
        for q in (p, foe):
            if q.poll() is None:
                q.kill()
            q.communicate()
    assert p.returncode == 0 and f"{kind} team sheets only" in out.splitlines()[0], out
    (x,) = [json.loads(line) for line in (home / "games" / "ladder.jsonl").read_text().splitlines()]
    assert (x["format"], x["sheets"]) == (fmt, kind)
