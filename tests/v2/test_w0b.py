"""Package W0b of V2: every place that picks the calculator's mode honours VESPASIAN_CALC_VERIFY=1 through one helper
(vespasian/calc/mode.py; engine/src/calc/mode.js has its own test, engine/test/v2_calc_mode.test.js). Written before the
code. Without the variable nothing changes; a formal check and a bot on a real server refuse to start while it is set, as
a real run does (tests/v2/test_w0.py)."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SWITCH = "VESPASIAN_CALC_VERIFY"


class Seen(Exception):
    pass


def _bridge_facts(monkeypatch, call) -> dict:
    """The facts option `call` gives the game workers; the workers are not started."""
    from vespasian.bridge import server

    def stop(self, *a, facts=None, **kw):
        raise Seen(json.dumps(facts))

    monkeypatch.setattr(server.BridgeServer, "__init__", stop)
    with pytest.raises(Seen) as e:
        call()
    return json.loads(str(e.value))


def _places(monkeypatch, tmp_path) -> dict:
    from tests.phase4 import test_rsenc_bridge, test_rsenc_match
    from tests.phase5 import test_frames5_bridge
    from vespasian.bench import throughput4
    from vespasian.calc import mode
    from vespasian.league import model_api
    from vespasian.model5 import routing, rustcheck
    from vespasian.rsenc import match_identity
    from vespasian.selfplay import run5

    return {
        "helper": mode.facts_option(),
        "model_api": model_api.facts_option(),
        "run5": run5._facts_option(),
        "rustcheck": rustcheck._facts(None),
        "routing": _bridge_facts(monkeypatch, lambda: routing.run_routing(10, 1, 91_001, n_teams=2)),
        "match_identity": _bridge_facts(monkeypatch, lambda: match_identity.run(10, 91_002, n_teams=2)),
        "throughput4": _bridge_facts(monkeypatch, lambda: throughput4.run(1, 1, 91_003, tmp_path / "bench")),
        "test_rsenc_bridge": test_rsenc_bridge._facts_mode(),
        "test_rsenc_match": test_rsenc_match._facts_mode(),
        "test_frames5_bridge": test_frames5_bridge._facts_mode(),
    }


@pytest.mark.parametrize("value, want", [(None, "production"), ("", "production"), ("0", "production"),
                                         ("true", "production"), ("1", "verify")])
def test_every_place_picks_the_same_mode(monkeypatch, tmp_path, value, want):
    assert (ROOT / "calc" / "manifest.json").exists()
    monkeypatch.delenv(SWITCH, raising=False)
    if value is not None:
        monkeypatch.setenv(SWITCH, value)
    got = _places(monkeypatch, tmp_path)
    assert got == {k: {"mode": want} for k in got} and len(got) == 10


def test_a_mode_given_by_the_caller_stays(monkeypatch, tmp_path):
    from vespasian.bench import throughput4
    from vespasian.model5 import rustcheck

    monkeypatch.setenv(SWITCH, "1")
    assert rustcheck._facts({"mode": "production"}) == {"mode": "production"}
    got = _bridge_facts(monkeypatch, lambda: throughput4.run(1, 1, 91_004, tmp_path, facts_mode="production"))
    assert got == {"mode": "production"}


def test_without_a_manifest_it_is_verify_as_before(monkeypatch, tmp_path):
    from vespasian.calc import mode

    monkeypatch.delenv(SWITCH, raising=False)
    assert mode.facts_option(tmp_path / "manifest.json") == {"mode": "verify"}


def test_only_the_helper_reads_the_variable_in_python():
    reads = [p.relative_to(ROOT).as_posix() for p in (ROOT / "vespasian").rglob("*.py")
             if re.search(rf"[\"']{SWITCH}[\"']", p.read_text(encoding="utf-8"))]
    assert reads == ["vespasian/calc/mode.py"]


# ------------------------------------------------------------------------------------------- what is refused under it
FORMAL = {"phase-4": "run", "phase-5": "run", "phase-5-attempt": "attempt", "phase-5-fullpool": "fullpool",
          "phase-6": "run", "phase-7": "run", "phase-8": "run", "phase-9": "run"}


@pytest.mark.parametrize("cmd", FORMAL)
def test_a_formal_check_is_refused_while_the_variable_is_set(cmd, monkeypatch, capsys):
    """In this process, with the phase's own work replaced: a missing refusal must not start a real formal check."""
    import importlib

    from vespasian.verify import __main__ as cli

    phase = importlib.import_module("vespasian.verify." + cmd[:7].replace("-", ""))

    def started(*a, **kw):
        raise Seen("started")

    monkeypatch.setattr(phase, FORMAL[cmd], started)
    argv = [cmd] + (["1"] if FORMAL[cmd] != "run" else [])
    for value in ("1", "0"):
        monkeypatch.setenv(SWITCH, value)
        assert cli.main(argv) == 2
        assert f"refused: {SWITCH}" in capsys.readouterr().err
        with pytest.raises(Seen):
            cli.main([*argv, "--dev"])                 # development may use it
        if FORMAL[cmd] == "run":
            assert cli.main([*argv, "--list"]) == 0    # nothing is checked
    for value in (None, ""):
        monkeypatch.delenv(SWITCH, raising=False)
        if value is not None:
            monkeypatch.setenv(SWITCH, value)
        with pytest.raises(Seen):
            cli.main(argv)


@pytest.fixture
def live(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "showdown-live"))
    from showdown_live import run

    return run


FAR = ("wss://example.invalid/showdown/websocket", "https://example.invalid/action.php")
NEAR = ("ws://127.0.0.1:1/showdown/websocket", "http://127.0.0.1:2/action.php")


def test_a_bot_on_a_real_server_is_refused_while_the_variable_is_set(monkeypatch, live):
    """Every way in (showdown_live/run.py): the addresses `start` uses, a session, and a login by itself. Nothing connects:
    the first step after the refusal is replaced."""
    from showdown_live import Refused

    def started(*a, **k):
        raise Seen("started")

    monkeypatch.setattr(live, "local_facts", started)
    monkeypatch.setattr(live, "start_client", started)
    session = dict(password="x", model=None, label="V0", sha="0", home="/none", team="/none")
    for value in ("1", "0"):
        monkeypatch.setenv(SWITCH, value)
        with pytest.raises(Refused, match=SWITCH):
            live.addresses(None, None, {})
        assert live.addresses(*NEAR, {}) == NEAR
        for server, login in (FAR, (NEAR[0], FAR[1]), (FAR[0], NEAR[1])):
            with pytest.raises(Refused, match=SWITCH):
                live.run(live.LiveConfig(server, login, "vbot"), **session)
            with pytest.raises(Refused, match=SWITCH):
                live.login_only(live.LiveConfig(server, login, "vbot"), password="x")
        with pytest.raises(Seen):
            live.run(live.LiveConfig(*NEAR, "vbot"), **session)
        with pytest.raises(Seen):
            live.login_only(live.LiveConfig(*NEAR, "vbot"), password="x")
    for value in (None, ""):
        monkeypatch.delenv(SWITCH, raising=False)
        if value is not None:
            monkeypatch.setenv(SWITCH, value)
        assert live.addresses(None, None, {}) == (live.DEFAULT_SERVER, live.DEFAULT_LOGIN_SERVER)
        with pytest.raises(Seen):
            live.run(live.LiveConfig(*FAR, "vbot"), **session)


def test_start_on_the_real_server_is_refused_before_anything_is_read(monkeypatch, live, tmp_path, capsys):
    """The command itself. Without the refusal it would go on to the missing .env, never to a connection."""
    from showdown_live import cli

    monkeypatch.setattr(cli, "_nice", lambda: None)
    monkeypatch.delenv("SHOWDOWN_LIVE_LOOPBACK_ONLY", raising=False)
    monkeypatch.setenv(SWITCH, "1")
    assert cli.main(["start", "--home", str(tmp_path)]) == 2
    assert f"refused: {SWITCH}" in capsys.readouterr().err
    monkeypatch.delenv(SWITCH)
    assert cli.main(["start", "--home", str(tmp_path)]) == 2
    assert "no .env in" in capsys.readouterr().err


def test_a_pinned_copy_is_checked_in_the_mode_its_run_would_use(monkeypatch):
    """ops/pin.py asks the copy to load both add-ons; check_settings refuses a real run under the switch right after."""
    from vespasian.calc.buildhash import build_hash
    from vespasian.ops import pin

    def loads(value):
        monkeypatch.delenv(SWITCH, raising=False)
        if value is not None:
            monkeypatch.setenv(SWITCH, value)
        return subprocess.run(["node", "-e", pin._LOAD_ADDONS_JS, str(ROOT)], capture_output=True, text=True, timeout=120)

    assert loads("1").returncode == 0
    approved = json.loads((ROOT / "calc" / "manifest.json").read_text())["build_hash"] == build_hash(ROOT)
    for value in (None, "0"):
        r = loads(value)
        assert (r.returncode == 0) if approved else ("fact calculator not loaded (BUILD)" in r.stderr), r.stderr


# ------------------------------------------------------------------------------------------------ the regression script
def test_the_regression_sets_the_switch_unless_told_otherwise(tmp_path):
    """A part sees the variable at 1 by default; VESPASIAN_CALC_VERIFY= (empty) runs the suites as production would."""
    probe = "tests/v2/test_w0b.py::test_probe_of_the_regression_script"
    for given, want in ((None, "1"), ("1", "1"), ("", "")):
        env = {**os.environ, "PY": sys.executable, "VESPASIAN_W0B_PROBE": str(tmp_path / "seen")}
        env.pop(SWITCH, None)
        if given is not None:
            env[SWITCH] = given
        p = subprocess.run([str(ROOT / "tools/v2/regress.sh"), "--out", str(tmp_path / "o"), probe], env=env,
                           capture_output=True, text=True, timeout=300)
        assert p.returncode == 0, p.stdout + p.stderr
        assert (tmp_path / "seen").read_text() == want
        assert f"{SWITCH}={want}" in p.stdout


def test_probe_of_the_regression_script():
    out = os.environ.get("VESPASIAN_W0B_PROBE")
    if out:
        Path(out).write_text(os.environ.get(SWITCH, "unset"))
