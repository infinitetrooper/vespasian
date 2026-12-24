"""Package W0 of V2 (docs/v2-plan.md): the development switch for the calculator, the frozen V1 fixture and the
regression script. Written before the code.

    VESPASIAN_CALC_VERIFY=1     model_api.facts_option() and run5's facts option are {"mode": "verify"}, and a worker's
                                max-damage bot uses the verify-mode calculator; any real run is refused while the
                                variable is set at all. Without it nothing changes.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from tests.v2 import make_v1_fixture as fx

ROOT = Path(__file__).resolve().parents[2]
SWITCH = "VESPASIAN_CALC_VERIFY"


# ------------------------------------------------------------------------------------------------ the switch
def _options() -> list[dict]:
    from vespasian.league import model_api
    from vespasian.selfplay import run5

    return [model_api.facts_option(), model_api.bridge_options()["facts"], run5._facts_option()]


def test_without_the_variable_the_facts_option_is_what_it_was(monkeypatch, tmp_path):
    from vespasian.league import model_api
    from vespasian.selfplay import run5

    assert (ROOT / "calc" / "manifest.json").exists()
    for value in (None, "", "0", "true"):   # only "1" turns the switch on
        monkeypatch.delenv(SWITCH, raising=False)
        if value is not None:
            monkeypatch.setenv(SWITCH, value)
        assert _options() == [{"mode": "production"}] * 3, value
    monkeypatch.setattr(model_api, "ROOT", tmp_path)
    monkeypatch.setattr(run5, "MANIFEST", tmp_path / "manifest.json")
    assert model_api.facts_option() == run5._facts_option() == {"mode": "verify"}   # no manifest: verify, as before


def test_with_the_variable_the_facts_option_is_verify(monkeypatch):
    monkeypatch.setenv(SWITCH, "1")
    assert _options() == [{"mode": "verify"}] * 3


def test_a_real_run_is_refused_while_the_variable_is_set(monkeypatch):
    from vespasian.ops import run, runcfg

    real = runcfg.template(run_seed=5, k_updates=10, **runcfg.live_builds(ROOT))
    assert real["dev"] is False
    no_word = {k: v for k, v in real.items() if k != "dev"}
    for value in ("1", "0", "yes"):   # set at all: a real run does not guess what was meant
        monkeypatch.setenv(SWITCH, value)
        for cfg in (real, no_word):
            with pytest.raises(run.Refused, match=SWITCH):
                run.check_settings(cfg, ROOT)
        run.check_settings(run.dev_config(5), ROOT)   # a development run may use it
    for value in (None, ""):
        monkeypatch.delenv(SWITCH, raising=False)
        if value is not None:
            monkeypatch.setenv(SWITCH, value)
        try:
            run.check_settings(real, ROOT)
        except run.Refused as e:   # this machine may lack the Mac's GPU; the switch must not be the reason
            assert SWITCH not in str(e)


def _worker_game(switch: str | None, facts: dict | None) -> tuple[dict, str]:
    """One max-damage against random game in a real worker, this test playing the bridge: (its end frame, stderr)."""
    from vespasian.bridge.protocol import FrameDecoder, encode

    teams = json.loads(subprocess.run(["node", "-e", """
        const {teamFromSeed} = require('./engine/src/teamgen'); const {Teams} = require('pokemon-showdown');
        const t = s => { const x = teamFromSeed(s).team; return typeof x === 'string' ? x : Teams.pack(x); };
        process.stdout.write(JSON.stringify({p1: t(11), p2: t(12)}));"""], cwd=ROOT, capture_output=True, text=True,
        check=True).stdout)
    env = {k: v for k, v in os.environ.items() if k != SWITCH}
    if switch is not None:
        env[SWITCH] = switch
    with socket.create_server(("127.0.0.1", 0)) as server:
        server.settimeout(120)
        cfg = {"mode": "match", "worker": 0, "gen": 0, "host": "127.0.0.1", "port": server.getsockname()[1], "seed": 1}
        if facts:
            cfg["facts"] = facts
        p = subprocess.Popen(["node", str(ROOT / "engine" / "src" / "worker.js"), json.dumps(cfg)], cwd=ROOT, env=env,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        end = None
        try:
            conn, _ = server.accept()
            with conn:
                conn.settimeout(120)
                dec = FrameDecoder()
                while end is None:
                    data = conn.recv(1 << 16)
                    assert data, "the worker closed the connection"
                    for m in dec.feed(data):
                        if m["t"] == "ready":
                            conn.sendall(encode({"t": "go"}) + encode({
                                "t": "game", "g": "a", "seed": 7, "teams": teams, "shuffle": False,
                                "players": {"p1": "maxdamage", "p2": "random"}, "botSeeds": {"p1": 1, "p2": 2}}))
                        elif m["t"] == "end":
                            end = m
                conn.sendall(encode({"t": "stop"}))
        finally:
            try:
                err = p.communicate(timeout=30)[1]
            except subprocess.TimeoutExpired:
                p.kill()
                err = p.communicate()[1]
    return end, err


def test_the_workers_max_damage_bot_gets_the_verify_calculator():
    """Without the switch the bot loads the production calculator, which plays only when the installed build is the
    approved one; with it the game is played either way, with facts asked for or not."""
    from vespasian.calc.buildhash import build_hash

    approved = json.loads((ROOT / "calc" / "manifest.json").read_text())["build_hash"] == build_hash(ROOT)
    for facts in ({"mode": "verify"}, None):
        end, err = _worker_game("1", facts)
        assert end["reason"] in ("win", "tie"), err
        assert "fact calculator not loaded" not in err
        assert sum(1 for t in end["trace"] if t["s"] == "p1" and t["outcome"] == "accepted") >= 2
        plain, err = _worker_game(None, facts)
        if approved:
            assert plain["trace"] == end["trace"] and plain["result"] == end["result"]
        else:
            assert plain["reason"] == "crash" and "fact calculator not loaded (BUILD)" in err


# ------------------------------------------------------------------------------------------------ the V1 fixture
def test_the_fixture_script_gives_the_same_file_twice():
    a, b = (fx.dump(fx.make(120, 7)) for _ in range(2))
    assert a == b
    assert fx.dump(fx.make(120, 8)) != a


def test_the_stored_fixture_is_whole():
    f = fx.load()
    assert len(f["positions"]) == fx.POSITIONS == 5000 == sum(g["positions"] for g in f["games"])
    assert all(len(h) == 64 and int(h, 16) >= 0 for h in f["positions"])
    assert len(set(f["positions"])) > 4900                      # different positions, not one repeated
    assert len({g["seed"] for g in f["games"]}) == len(f["games"]) >= 100
    assert 0.1 < sum(g["hidden"] for g in f["games"]) / len(f["games"]) < 0.4   # both ways of showing names
    s = f["source"]
    assert (s["schema_version"], s["wire_version"], s["rules"], s["seed"]) == (1, 1, "open", fx.SEED)
    import hashlib
    assert s["bucket_table_sha256"] == hashlib.sha256(fx.BUCKETS.read_bytes()).hexdigest()
    assert fx.dump(f) == fx.FIXTURE.read_bytes()


def test_the_first_positions_still_encode_to_the_fixture_with_both_encoders():
    r = fx.compare(fx.load(), 300, python=True)
    assert r == {"compared": 300, "rust_differ": [], "python_differ": [], "games_differ": {}}


def test_the_comparison_finds_a_changed_hash_and_a_changed_game():
    f = fx.load()
    f["positions"][5] = "0" * 64
    f["games"][1]["seed"] += 1
    r = fx.compare(f, 40)
    assert r["rust_differ"] == [5]
    assert r["games_differ"] == {0: "hashes", 1: "decisions"}


# ------------------------------------------------------------------------------------------------ the regression script
def _regress():
    sys.path.insert(0, str(ROOT / "tools" / "v2"))
    try:
        import regress
    finally:
        sys.path.pop(0)
    return regress


def test_every_bad_end_of_a_part_is_a_failure():
    judge = _regress().judge
    ok = '{"start": "t.py::a"}\n{"id": "t.py::a", "outcome": "passed", "why": ""}\n'
    assert judge("t.py", ok, 0, False) == {"failed": {}, "passed": 1, "skipped": 0}
    assert list(judge("t.py", ok, 3, False)["failed"]) == ["t.py [part exited 3]"]
    assert list(judge("t.py", ok + '{"start": "t.py::b"}\n', -9, True)["failed"]) == ["t.py [part timed out]"]
    assert "t.py::b" in judge("t.py", ok + '{"start": "t.py::b"}\n', -9, True)["failed"]["t.py [part timed out]"]
    assert list(judge("t.py", "", 0, False)["failed"]) == ["t.py [no tests ran]"]
    assert list(judge("t.py", '{"collect": "t.py", "why": "x"}\n', 2, False)["failed"]) == ["t.py [does not load]"]
    assert list(judge("t.py", '{"id": "t.py::a", "outcome": "error", "why": "x"}\n', 1, False)["failed"]) == ["t.py::a"]
    assert list(judge("a.test.js", '{"id": "s > t", "outcome": "failed", "why": "x"}\n', 1, False)["failed"]) == [
        "a.test.js > s > t"]
    assert judge("t.py", "", 5, False)["failed"]                 # pytest found nothing and nothing was skipped
    assert not judge("t.py", '{"id": "t.py", "outcome": "skipped", "why": ""}\n', 5, False)["failed"]


def test_a_long_file_has_a_limit_of_its_own_and_starts_first(monkeypatch, tmp_path):
    """test_switch.py needs 18 minutes: at the common limit of 570 s most of its tests never ran."""
    regress = _regress()
    assert set(regress.LONG) <= set(regress.all_parts()) and regress.limit_of("tests/phase9/test_switch.py::test_x") == 3600
    assert regress.limit_of("tests/v2/test_w0.py") == regress.PART_TIMEOUT_S == 570
    order = []
    monkeypatch.setattr(regress, "run_part", lambda part, out: order.append(part) or {
        "part": part, "seconds": 0, "failed": {}, "passed": 1, "skipped": 0})
    regress.run_all(["a.py", "tests/phase1/test_bridge.py", "b.py", "tests/phase9/test_switch.py"], tmp_path, 1)
    assert order == ["tests/phase9/test_switch.py", "a.py", "b.py", "tests/phase1/test_bridge.py"]
    quick = tmp_path / "test_slow.py"
    quick.write_text("import time\ndef test_a(): time.sleep(30)\n")
    monkeypatch.undo()
    monkeypatch.setitem(regress.LONG, str(quick), 2)
    r = regress.run_part(str(quick), tmp_path)
    assert list(r["failed"]) == [f"{quick} [part timed out]"] and "no end after 2 s" in r["failed"][f"{quick} [part timed out]"]


def test_a_regression_in_the_background_gives_its_tests_the_usual_signals():
    """`nohup ... &` starts it with SIGHUP and SIGINT ignored, and a program under test then never hears that its terminal closed."""
    show = "import signal, subprocess, sys\nimport regress\nregress.usual_signals()\n" \
           "subprocess.run([sys.executable, '-c', 'import signal; print(signal.getsignal(1).name, signal.getsignal(2).__name__)'])"
    start = "import os, signal, sys\nfor s in (1, 2): signal.signal(s, signal.SIG_IGN)\nos.execv(sys.executable, [sys.executable, '-c', sys.argv[1]])"
    r = subprocess.run([sys.executable, "-c", start, show], cwd=ROOT / "tools" / "v2", capture_output=True, text=True)
    assert r.stdout.split() == ["SIG_DFL", "default_int_handler"], r.stderr


def test_the_bot_has_its_place_in_the_regression():
    """The tests under showdown-live/ run with the others, and no name in the serial list has gone stale."""
    regress = _regress()
    parts = set(regress.all_parts())
    assert {"showdown-live/tests/test_live8.py", "showdown-live/tests/v2_bot_profile.test.js", "tests/v2/test_w0.py",
            "engine/test/v2_obs4.test.js"} <= parts
    assert not regress.SERIAL - parts


def test_only_failures_outside_the_baseline_count(tmp_path, monkeypatch, capsys):
    regress = _regress()
    base = tmp_path / "baseline.txt"
    base.write_text("# a comment\ntests/v2/test_w0.py::known\ntests/v2/test_w0.py::mended\ntests/phase1/test_x.py::other\n")
    read = regress.read_baseline
    monkeypatch.setattr(regress, "read_baseline", lambda: read(base))
    fails = {"tests/v2/test_w0.py::known": "x"}
    calls = []

    def part(p, out):
        calls.append(out.name)
        return {"part": p, "seconds": 0, "failed": dict(fails), "passed": 1, "skipped": 0}

    monkeypatch.setattr(regress, "run_part", part)
    argv = ["--out", str(tmp_path / "o"), "tests/v2/test_w0.py"]
    assert regress.main(argv) == 0
    r = json.loads((tmp_path / "o" / "result.json").read_text())
    assert r["new"] == [] and r["baseline_now_passing"] == ["tests/v2/test_w0.py::mended"]   # not the file left out
    fails["tests/v2/test_w0.py::new one"] = "y"
    assert regress.main(argv) == 1
    assert "tests/v2/test_w0.py::new one" in capsys.readouterr().out
    calls.clear()
    assert regress.main([*argv, "--retry"]) == 1 and calls == ["o", "retry"]   # it failed again


def test_a_path_that_names_no_test_is_refused_and_every_test_file_is_a_part():
    regress = _regress()
    with pytest.raises(SystemExit):
        regress.parts_of(["tests/nowhere"])
    every = regress.parts_of([])
    assert "tests/v2/test_w0.py" in every and "engine/test/worker_match.test.js" in every
    assert regress.SERIAL <= set(every), "a file in the serial list does not exist"
    assert regress.parts_of(["tests/v2/test_w0.py::test_x"]) == ["tests/v2/test_w0.py::test_x"]
    assert set(regress.parts_of(["engine/test"])) == {p for p in every if p.startswith("engine/")}


def test_the_script_runs_on_its_own_checkout_from_any_folder(tmp_path):
    p = subprocess.run([str(ROOT / "tools" / "v2" / "regress.sh"), "--out", str(tmp_path / "o"),
                        "engine/test/shuffle.test.js", "tests/phase1/test_protocol.py"], cwd=tmp_path,
                       env={**os.environ, "PY": sys.executable}, capture_output=True, text=True)
    assert p.returncode == 0, p.stdout + p.stderr
    assert json.loads((tmp_path / "o" / "result.json").read_text())["root"] == str(ROOT)
