"""`start --model-file`: the bot plays a model file and needs no training folder (docs/release)."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TEAMS = ROOT / "engine" / "test" / "fixtures" / "bot-teams" / "legal.txt"
SEED_LOCAL_GAME = 101002


def test_from_file_is_ready_to_play(golden_file):
    from vespasian.league import sources

    model, meta = sources.from_file(golden_file)
    assert meta["file"] == str(golden_file) and meta["source"] == "file" and not model.training
    assert all(p.device.type == "cpu" and not p.requires_grad for p in model.parameters())


def test_the_flag_is_on_start_and_excludes_model():
    from showdown_live import cli

    assert cli.parser().parse_args(["start"]).model_file is None
    assert cli.parser().parse_args(["start", "--model-file", "a.safetensors"]).model_file == "a.safetensors"
    with pytest.raises(SystemExit):
        cli.parser().parse_args(["start", "--model-file", "a", "--model", "v0"])


def test_start_loads_the_model_in_the_file(golden_file, tmp_path):
    """The weights are the stored version's, and the label names them. A file that is missing: test_live8.py."""
    from showdown_live import run as live
    from vespasian.league import golden, model_api, versions

    model, label, sha = live.load_model("latest", golden_file, tmp_path / "none", 0)
    want = versions.read_meta(golden.GOLDEN)
    assert model_api.weights_sha256(model) == want["weights_sha256"]
    assert (label, sha) == (f"V{want['version']}", want["weights_sha256"][:12])


def test_one_local_game_plays_to_its_end_from_the_file(golden_file, tmp_path):
    """No training folder: the league given does not exist."""
    from livetest.session import LocalSession

    s = LocalSession(tmp_path / "rt", model_file=golden_file, league=tmp_path / "no-league", seed=SEED_LOCAL_GAME)
    try:
        info = s.start(timeout=60)
        assert info["model"]["file"] == str(golden_file) and info["model"]["source"] == "file"
        r = subprocess.run(["node", "showdown-live/livetest/bot_standin.js", "--port", str(info["server_port"]), "--bot",
                            "Vespasian", "--games", "1", "--seed", str(SEED_LOCAL_GAME), "--teams", str(TEAMS)],
                           cwd=ROOT, capture_output=True, text=True, timeout=600)
        assert r.returncode == 0, r.stderr[-3000:]
        game, done = [json.loads(x) for x in r.stdout.splitlines() if x.strip()]
        assert done["done"] is True and game["ended"] in ("win", "tie")
        assert game["errors"] == 0 and game["invalid"] == 0
    finally:
        assert s.stop()["left"] == []
