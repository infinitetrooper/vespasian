"""The team builder's judge reads the inputs it was trained with (W12a): V1 as it always did, a later model through its own
settings: its spread odds and, when asked, closed sheets. Needs Node and both add-ons, the calculator in verify mode."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.v2 import packs
from tests.v2.test_benchmark import v2_settings
from vespasian import models
from vespasian.league import model_api, versions
from vespasian.teambuilder import __main__ as cli
from vespasian.teambuilder import evolve, games, judge as ju
from vespasian.teambuilder import pack as pk
from vespasian.teambuilder.generate import Row
from vespasian.teambuilder.matchups import PreviewMatchups
from vespasian.teambuilder.nodeproc import NodeError, NodePool
from vespasian.v2 import standin

ROOT = Path(__file__).resolve().parents[2]
TINY = ROOT / "tests/v2/fixtures/tiny-pack"
SMALL = ["--survivors", "8", "--children", "8", "--immigrants", "2", "--opponents", "4", "--refresh", "2", "--panel", "4"]


@pytest.fixture(autouse=True)
def verify_mode(monkeypatch):
    monkeypatch.setenv("VESPASIAN_CALC_VERIFY", "1")


@pytest.fixture(scope="module")
def pool():
    import os

    before = os.environ.get("VESPASIAN_CALC_VERIFY")
    os.environ["VESPASIAN_CALC_VERIFY"] = "1"
    with NodePool(1) as p:
        yield p
    if before is None:
        del os.environ["VESPASIAN_CALC_VERIFY"]


@pytest.fixture(scope="module")
def v2_file(tmp_path_factory):
    """models/md-v2.json on the tiny pack, as a file"""
    f = tmp_path_factory.mktemp("settings") / "md-v2.json"
    f.write_text(models.dumps(v2_settings()))
    return f


@pytest.fixture(scope="module")
def teams():
    return [t["packed"] for t in pk.load(TINY / "pack.json.gz")["teams"] if t["section"] == "top"][:12]


def trained(path, seed, schema=None):
    """A version file that looks like one of a training run."""
    standin.make(path, seed, schema=schema)
    raw = versions._raw(path)
    raw["meta"]["training_step"] = 9
    versions.guard.atomic_torch_save(raw, path)
    return str(path)


def test_v1_keeps_its_inputs_and_v2_brings_its_own(v2_file):
    assert ju.inputs_of(ROOT / "models/md-v1.json") is None
    got = ju.inputs_of(v2_file)
    assert got["sheets"] == "open" and got["profile"] == models.profile(models.load(v2_file))
    assert ju.inputs_of(v2_file, "closed")["sheets"] == "closed"
    with pytest.raises(ValueError, match="md-v1 cannot judge with closed sheets"):
        ju.inputs_of(ROOT / "models/md-v1.json", "closed")


@pytest.mark.parametrize("sheets", ["open", "closed"])
def test_the_previews_are_the_ones_its_real_games_begin_with(pool, teams, v2_file, sheets):
    """Check C12 for a judge with inputs of its own: the builder's positions are, byte for byte, the workers'."""
    inputs = ju.inputs_of(v2_file, sheets)
    model = model_api.build(model_api.tiny_config(), 3)
    schedule = [{"team_seed": {"A": k, "B": (k + 1) % 12}, "seat_of": {"A": "p1", "B": "p2"}, "battle_seed": 100 + k} for k in range(12)]
    seen = {}

    def watch(msgs, player):
        for x in msgs:
            if x["kind"] == "preview":
                seen[player.games[str(x["g"])].index, x["s"]] = bytes(x["enc"])

    r = games.play_packed(model, model, schedule, dict(enumerate(teams)), watch=watch, inputs=inputs, max_in_flight=8)
    assert r["tainted"] == r["discarded"] == 0 and len(seen) == 24
    pairs = [(teams[k], teams[(k + 1) % 12], 100 + k) for k in range(12)]
    ours = [x for chunk in pool.preview(pairs, inputs=inputs) for x in chunk]
    assert [seen[k, s] for k in range(12) for s in ("p1", "p2")] == [b for x in ours for b in x]
    plain = [x for chunk in pool.preview(pairs) for x in chunk]
    differ = sum(a != b for a, b in zip(ours, plain, strict=True))      # open: only where V1 would guess another spread
    assert differ == 12 if sheets == "closed" else differ > 0, "V1's inputs are others"
    assert [x for chunk in pool.preview(pairs) for x in chunk] == plain and \
        [x for chunk in pool.preview(pairs, inputs=inputs) for x in chunk] == ours, "one service can serve both by turns"


def test_the_matchups_use_the_judges_inputs(pool, teams, v2_file):
    model = model_api.build(model_api.tiny_config(), 3)
    roster = {str(k): Row({}, {}, t, str(k)) for k, t in enumerate(teams)}
    pairs = [(str(k), str(k + 1)) for k in range(0, 12, 2)]
    got = {}
    for name, inputs in (("v1", None), ("open", ju.inputs_of(v2_file)), ("closed", ju.inputs_of(v2_file, "closed"))):
        got[name] = PreviewMatchups(ju.ModelJudge("m", model, {}, "md-v2", inputs), pool, dict(roster)).estimate(pairs)
    assert got["v1"] == PreviewMatchups(ju.ModelJudge("m", model, {}), pool, dict(roster)).estimate(pairs)
    assert len({str(x) for x in got.values()}) == 3


def test_a_wrong_profile_is_an_error_and_not_v1s_table(pool, teams, v2_file):
    bad = ju.inputs_of(v2_file)
    with pytest.raises(NodeError, match="sha256"):
        list(pool.preview([(teams[0], teams[1], None)], inputs={**bad, "profile": {**bad["profile"], "buckets_sha256": "0" * 64}}))
    with pytest.raises(NodeError, match="open or closed"):
        list(pool.preview([(teams[0], teams[1], None)], inputs={**bad, "sheets": "both"}))


def test_a_model_that_does_not_read_v1s_inputs_must_be_named(tmp_path, v2_file, capsys):
    v2, v1 = trained(tmp_path / "v2.pt", 1), trained(tmp_path / "v1.pt", 2, "v1")
    argv = ["search", "--run", str(tmp_path / "r"), "--generations", "1", *SMALL]
    assert cli.main([*argv, "--judge", v2]) == 2 and "--judge-settings" in capsys.readouterr().err
    assert cli.main([*argv, "--judge", v1, "--judge-settings", str(v2_file)]) == 2 and "schema 1" in capsys.readouterr().err
    assert cli.main([*argv, "--judge", v1, "--judge-sheets", "closed"]) == 2 and "closed" in capsys.readouterr().err
    assert not (tmp_path / "r").exists()


def test_the_command_takes_its_values_and_the_judges_inputs_from_the_settings(tmp_path, v2_file, capsys):
    """V3 as the runbook makes it: its settings name md-v2 as the judge, and md-v2.json beside them says what that reads."""
    judge = trained(tmp_path / "v2-best.pt", 1)
    s = packs.unstamped(models.load(ROOT / "models/md-v2.json"))
    s["name"] = "md-v3"
    s["builder"].update(judge="md-v2", judge_pool="all", judge_sheets="closed", seed=5, generations=1, survivors=8, children=8,
                        immigrants=2, opponents=4, refresh=2, panel=4, niche_keep=0, niche_children=0, niche_screen=0,
                        niche_pass=0, six_keep=2)
    s["builder"]["pack"].update(top=8, coverage=1)
    (tmp_path / "md-v2.json").write_text(v2_file.read_text())
    file = tmp_path / "md-v3.json"
    s["builder"]["niche_keep"] = 1
    file.write_text(models.dumps(s))
    assert cli.main(["search", "--settings", str(file), "--judge", judge, "--run", str(tmp_path / "r"),
                                              "--niche-keep", "0"]) == 0, capsys.readouterr().err
    config = json.loads((tmp_path / "r" / "config.json").read_text())
    assert config["seed"] == 5 and config["judge"]["name"] == "md-v2"
    assert config["judge"]["inputs"] == ju.inputs_of(v2_file, "closed")
    want = vars(models.search_settings(s["builder"])) | {"niche_keep": 0}
    assert config["settings"] == want and evolve.last_generation(tmp_path / "r") == 1
    made = pk.judge_of(config["judge"])
    assert made["stand_in"] is False and made["inputs"]["profile"] == "md-v2" and made["inputs"]["sheets"] == "closed"
    # the steps after the search load the judge as the run had it
    with cli.run_tools(tmp_path / "r") as (_, _, provider, _, _):
        assert provider.judge.inputs == config["judge"]["inputs"]
    # another file than the one the settings were stamped with
    s["builder"]["judge_weights_sha256"] = "0" * 64
    file.write_text(models.dumps(s))
    assert cli.main(["search", "--settings", str(file), "--judge", judge, "--run", str(tmp_path / "q")]) == 2
    assert "judge_weights_sha256" in capsys.readouterr().err
