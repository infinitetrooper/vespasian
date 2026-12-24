"""`start --model-file`: the bot plays a model file and needs no training folder (docs/release)."""
from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TEAMS = ROOT / "engine" / "test" / "fixtures" / "bot-teams" / "legal.txt"
SEED_LOCAL_GAME = 101002
SEED_MODEL_FILE = 101003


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


def v2_file(folder, *, facts, **odds):
    """A V2 model file: small random weights with the settings that name its odds and what it knows with closed sheets."""
    from tests.v2.test_benchmark import v2_settings
    from vespasian.league import export
    from vespasian.v2 import standin

    settings = v2_settings(**odds)
    settings["sheets"]["closed_facts"] = facts
    standin.make(folder / "V0.pt", SEED_MODEL_FILE)
    export.export_version(folder / "V0.pt", folder / "v2.safetensors", settings=settings)
    return folder / "v2.safetensors"


def one_game(s, info, *more):
    """The stand-in's report of one whole game: played to its end, with no error and no refused choice."""
    r = subprocess.run(["node", "showdown-live/livetest/bot_standin.js", "--port", str(info["server_port"]), "--bot",
                        "Vespasian", "--games", "1", "--seed", str(SEED_LOCAL_GAME), "--teams", str(TEAMS), *more],
                       cwd=ROOT, capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stderr[-3000:]
    game, done = [json.loads(x) for x in r.stdout.splitlines() if x.strip()]
    assert done["done"] is True and game["ended"] in ("win", "tie")
    assert game["errors"] == 0 and game["invalid"] == 0
    until = time.monotonic() + 20            # the bot writes the result after the stand-in has seen the end
    while not (found := list(s.games_dir.glob("*/result.json"))) and time.monotonic() < until:
        time.sleep(0.05)
    [result] = found
    return result.parent


def test_one_local_game_with_the_odds_the_model_file_names(tmp_path):
    """MD V2, W10: the brain names the model's inputs and the bot plays with that model's odds."""
    from livetest.session import LocalSession
    from tests.v2.test_benchmark import TINY

    s = LocalSession(tmp_path / "rt", model_file=v2_file(tmp_path, facts="neutral", sets=None), seed=SEED_LOCAL_GAME)
    try:
        info = s.start(timeout=60)
        assert info["model"]["input_profile"]["buckets"] == f"{TINY}/buckets.json.gz"
        one_game(s, info)
    finally:
        assert s.stop()["left"] == []


def test_a_whole_closed_game_by_guesses(tmp_path):
    """A model that trained on closed sheets plays one to its end with its guesses, and nothing calls it off-training."""
    from livetest.session import LocalSession
    from tests.v2.test_benchmark import TINY

    s = LocalSession(tmp_path / "rt", model_file=v2_file(tmp_path, facts="believed"), seed=SEED_LOCAL_GAME,
                     record_inputs=True)
    try:
        info = s.start(timeout=60)
        assert info["model"]["input_profile"]["closed"] == "believed"
        assert info["model"]["input_profile"]["sets"] == f"{TINY}/sets.json.gz"
        folder = one_game(s, info, "--deny-sheets")
        rows, inputs = ([json.loads(x) for x in (folder / f).read_text().splitlines()]
                        for f in ("decisions.jsonl", "inputs.jsonl"))
        assert len(rows) == len(inputs) and {(r["rules"], r["off_training"]) for r in rows} == {("closed", False)}
        asked = [(r, x) for r, x in zip(rows, inputs) if r["n"] > 1]     # one legal choice is made without the model
        assert len(asked) > 3
        for r, x in asked:                   # each opposing Pokemon: what obs4 does not show is a guess with its chance
            assert r["not_computed"] == 0
            for m in x["obs4"]["opp"]:
                b = m["belief"]
                assert (m["item"] is None) == (b["itemP"] > 0) and (b["item"] is None or m["item"] is None)
                assert b["moves"] or len(m["moves"]) >= 4
        result = json.loads((folder / "result.json").read_text())
        assert (result["sheets"], result["off_training"]) == ("closed", False)
    finally:
        assert s.stop()["left"] == []
