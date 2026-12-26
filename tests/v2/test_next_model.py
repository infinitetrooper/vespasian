"""A next model needs a settings file and data, no code (docs/v2-runbook.md, "Making V3"): a stand-in md-v3 goes through
check, odds, stamp, the real render, a small training run and a benchmark against a stand-in md-v2, as commands."""
import json
import os
import subprocess
import sys

import pytest

from tests.v2 import packs
from tests.v2.test_benchmark import make_run, v2_settings
from vespasian import models
from vespasian.league import model_api, versions

ROOT = model_api.ROOT
TINY = ROOT / "tests" / "v2" / "fixtures" / "tiny-pack"
BEST = "md-v2-run/versions/V0.pt"


def command(*args, code=0) -> str:
    p = subprocess.run([sys.executable, "-m", *map(str, args)], cwd=ROOT, capture_output=True, text=True, timeout=500,
                       env={**os.environ, "VESPASIAN_CALC_VERIFY": "1"})
    assert p.returncode == code, f"{args}: exit {p.returncode}\n{p.stdout[-2000:]}\n{p.stderr[-3000:]}"
    return p.stdout


@pytest.fixture(scope="module")
def v3(tmp_path_factory):
    """What the runbook says to change, and nothing else: name, release, paths, a share, the judge, the opponent. The pack has
    the tiny pack's teams; a real run refuses that one, which a made-up judge rated."""
    d = tmp_path_factory.mktemp("md-v3")
    pack = d / "pack"
    pack.mkdir()
    v2 = v2_settings()
    (d / "md-v2.json").write_text(models.dumps(v2))
    best, = make_run(d / "md-v2-run", seeds=(21,), settings=v2)
    judge = versions.read_meta(best)["weights_sha256"]                  # `stamp --judge` writes it; it takes no random weights

    s = packs.unstamped(json.loads((ROOT / "models" / "md-v2.json").read_text()))
    s.update(name="md-v3", release="Vespasian MD V3", start_from=str(best))
    s["pool"]["universe"] = str(pack / "universe.json")
    s["teams"].update(pack=str(pack / "pack.json.gz"), mix={"top": 0.5, "mutant": 0.3, "legal": 0.2})
    s["odds"].update(buckets=str(pack / "buckets.json.gz"), sets=str(pack / "sets.json.gz"))
    s["builder"].update(judge="md-v2", judge_weights_sha256=judge, judge_pool="all")
    packs.as_if_real(TINY / "pack.json.gz", pack, s["builder"], judge)
    s["benchmark"].update(opponent="md-v2", teams=models.team_source(v2))
    (d / "md-v3.json").write_text(models.dumps(s))
    command("vespasian.league.benchmark", "--pin-opponent", "--settings", d / "md-v3.json", "--opponent", best,
            "--opponent-settings", d / "md-v2.json")
    command("vespasian.odds", "build", "--pack", pack / "pack.json.gz", "--out", pack, "--settings", d / "md-v3.json")
    assert "not stamped yet" in command("vespasian.models", "check", d / "md-v3.json")
    command("vespasian.models", "stamp", d / "md-v3.json")
    assert "ready to launch" in command("vespasian.models", "check", d / "md-v3.json")
    return d


def test_its_odds_are_its_own(v3):
    s = models.load(v3 / "md-v3.json")
    assert s["odds"]["buckets_sha256"] != models.load(v3 / "md-v2.json")["odds"]["buckets_sha256"]      # other shares


def test_a_real_configuration_renders_from_the_file_alone(v3, tmp_path):
    from vespasian.ops import launch, runcfg

    w = launch.finalize_model(v3 / "md-v3.json", tmp_path / "md-v3-run-config.json", run_seed=5, k_updates=7)
    cfg = w["config"]
    runcfg.validate(cfg)
    assert w["final"] and cfg["dev"] is False and cfg["k_updates"] == 7 and cfg["settings"]["name"] == "md-v3"
    assert cfg["settings"]["profile"] == models.profile(models.load(v3 / "md-v3.json"))
    launch.check_model(v3 / "md-v3.json", cfg)
    config, run_dir = launch.places(v3 / "md-v3.json", None, None)
    assert (config.name, run_dir.name) == ("md-v3-run-config.json", "md-v3")


def test_it_trains_and_is_held_against_v2(v3):
    run = v3 / "run"
    command("vespasian.models", "render", v3 / "md-v3.json", "--dev", "--model", "tiny", "--k", 2, "--gate-pairs", 4,
            "--dev-run", '{"batch": 256, "max_in_flight": 4, "max_checks": 1}', "--out", run / "run-config.json")
    command("vespasian.ops.run", run)
    live = json.loads((run / "start-record.json").read_text())["actual"]                # V2's speed settings, inherited
    assert live["actor"]["device"] == "cpu" and live["learner"]["options"]["flat_adam"] is True
    league = json.loads((run / "league.json").read_text())
    assert league["trainer"]["updates"] >= 2 and min(league["trainer"]["games_by_sheets"].values()) > 0
    assert league["records"][0]["weights_sha256"] == model_api.weights_sha256(_weights(v3 / BEST))
    assert "md-v3" in command("vespasian.ops.status", run)

    newest = f"I{league['records'][-1]['version']}.pt"                    # I0 when the one gate check was not passed
    # its settings.json is the development one ("model": tiny); the benchmark takes the settings the run was made with
    out = command("vespasian.league.benchmark", "--model", run / "iterations" / newest, "--settings", run / "settings.json",
                  "--opponent", v3 / BEST, "--opponent-settings", v3 / "md-v2.json", "--pairs", 4, "--seed", 7,
                  "--out", v3 / "bench", "--also", "pack")
    r = json.loads((v3 / "bench" / "benchmark.json").read_text())
    assert "VERDICT: NOT VALID" in out and r["games"] == r["pack"]["games"] == 8
    assert [r["seats"][s]["profile"]["name"] for s in "AB"] == ["md-v3", "md-v2"]
    assert r["teams"] == models.team_source(models.load(v3 / "md-v2.json")) and r["tainted"] == r["pack"]["tainted"] == 0
    assert set(r["pack"]["by_sheets"]) == {"open", "closed"} and r["pack"]["problems"] == []
    assert not [p for p in r["problems"] if "games" in p], r["problems"]
    assert r["run"] == {"folder": "run", "names": "iteration", "version": league["best"], "best": league["best"]}
    assert not [p for p in r["problems"] if "training run" in p or "opponent" in p], r["problems"]


def _weights(path):
    from vespasian.league import versions

    return versions.load_version(path)[0]
