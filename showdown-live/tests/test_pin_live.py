"""A run that trains from its own copy of the code (vespasian/ops/pin.py) and the bot: showdown-live always plays with
the project folder's code. A version it can read is played; one made with other model inputs is refused, by the version
store, before anything connects.
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

import pytest
import torch

from livetest.session import LoginStub, make_home, probe_online, start_command, start_server

ROOT = Path(__file__).resolve().parents[2]
SEED_PINNED = 101003
COMMIT = "0123456789abcdef0123456789abcdef01234567"


@pytest.fixture()
def league(tmp_path):
    from vespasian.league import sources, versions

    d = tmp_path / "run"
    versions.save_version(d / "versions" / "V1.pt", sources.v0(SEED_PINNED)[0], version=1, training_step=0)
    (d / "league.json").write_text(json.dumps({"best": 1}))
    (d / "pin.json").write_text(json.dumps({"format": "vespasian-pin/1", "commit": COMMIT, "project_root": str(ROOT)}))
    code = d / "code" / "showdown-live"                      # the copy: anything run from here would end the test
    code.mkdir(parents=True)
    (code / "__main__.py").write_text("raise SystemExit('the pinned copy was run')\n")
    (d / "code" / "vespasian").mkdir()
    (d / "code" / "vespasian" / "__init__.py").write_text("raise SystemExit('the pinned copy was imported')\n")
    return d


def _tree(d):
    return {str(p.relative_to(d)): (p.read_bytes(), p.stat().st_mtime_ns) for p in sorted(d.rglob("*")) if p.is_file()}


def test_a_pinned_runs_version_plays_with_the_project_folders_code(league, tmp_path):
    """Online, one challenge game played, and the league folder byte for byte what it was."""
    before = _tree(league)
    stub = LoginStub()
    srv = start_server(tmp_path / "rt", login_stub=stub)
    home = make_home(tmp_path / "home", "vsppinned")
    log = open(tmp_path / "out.txt", "w+")
    p = subprocess.Popen(start_command(home, srv, stub, "--league", league, "--calc-mode", "verify", "--challenges-only",
                                       "--max-games", 1), cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
    try:
        end = time.time() + 90
        while not probe_online(srv.port, "vsppinned"):
            assert time.time() < end and p.poll() is None, Path(log.name).read_text()
            time.sleep(0.3)
        r = subprocess.run(["node", "showdown-live/livetest/bot_standin.js", "--port", str(srv.port), "--bot", "vsppinned",
                            "--games", "1", "--seed", str(SEED_PINNED), "--teams",
                            "engine/test/fixtures/bot-teams/legal.json"], cwd=ROOT, capture_output=True, text=True, timeout=600)
        assert r.returncode == 0, r.stderr[-2000:]
        assert p.wait(timeout=60) == 0, Path(log.name).read_text()
    finally:
        if p.poll() is None:
            p.terminate()
            p.wait(timeout=60)
        log.close()
        srv.stop()
        stub.close()
    text = Path(log.name).read_text()
    assert "model V1 (" in text and "Model V1 (" in text and "Challenges: 1 game" in text, text
    (line,) = [json.loads(x) for x in (home / "games" / "results.jsonl").read_text().splitlines()]
    assert line["model"] == "V1" and line["rated"] is False
    assert _tree(league) == before


def test_a_version_made_for_other_inputs_is_refused_with_the_pin_named(league, tmp_path):
    f = league / "versions" / "V1.pt"
    d = torch.load(f, map_location="cpu", weights_only=True)
    field = next(k for k in d["meta"] if "schema" in k)
    d["meta"][field] = "0" * 64
    torch.save(d, f)
    stub_url = "http://127.0.0.1:9/"

    class At:
        url = "ws://127.0.0.1:9/showdown/websocket"

    class Stub:
        url = stub_url

    home = make_home(tmp_path / "home", "vsppinned")
    r = subprocess.run(start_command(home, At, Stub, "--league", league), cwd=ROOT, capture_output=True, text=True,
                       timeout=120, env=dict(os.environ))
    assert r.returncode == 2 and field in r.stderr, r.stderr
    assert f"pinned to commit {COMMIT[:12]}" in r.stderr and "Nothing was connected" in r.stderr
    assert not (home / "games").exists()
    (league / "pin.json").unlink()                           # the same refusal without a pin does not speak of one
    r = subprocess.run(start_command(home, At, Stub, "--league", league), cwd=ROOT, capture_output=True, text=True,
                       timeout=120)
    assert r.returncode == 2 and field in r.stderr and "pinned" not in r.stderr
