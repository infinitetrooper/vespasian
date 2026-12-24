"""The stand-in models and the soak (docs/v2-plan.md, W1). The games here need the calculator in verify mode."""
import json

import pytest
import torch

from vespasian.league import model_api, versions
from vespasian.league.play import canonical_team
from vespasian.v2 import soak, standin


@pytest.fixture(autouse=True)
def verify_mode(monkeypatch):
    monkeypatch.setenv("VESPASIAN_CALC_VERIFY", "1")


# ---- stand-ins
def test_standin_is_a_version_file_with_weights_from_its_seed(tmp_path):
    a, b, c = (standin.make(tmp_path / f"{k}.pt", seed) for k, seed in (("a", 1), ("b", 1), ("c", 2)))
    assert a["weights_sha256"] == b["weights_sha256"] != c["weights_sha256"]
    model, meta = versions.load_version(tmp_path / "a.pt")
    assert model_api.config_of(model) == model_api.tiny_config() == meta["model_config"]
    fresh = model_api.build(model_api.tiny_config(), 1).state_dict()
    assert all(torch.equal(fresh[k], v) for k, v in model.state_dict().items())


def test_standin_cli_and_v1_stamp(tmp_path, monkeypatch, capsys):
    out = tmp_path / "deep" / "v1.pt"
    now = model_api.schema_stamp()
    monkeypatch.setattr(model_api, "schema_stamp", lambda: {**now, "schema_version": "phase4-schema2:0123456789ab:wire1"})
    assert standin.main(["--out", str(out), "--seed", "2", "--schema", "v1"]) == 0
    assert json.loads(capsys.readouterr().out)["schema_version"] == standin.V1_SCHEMA
    raw = torch.load(out, map_location="cpu", weights_only=True)
    assert raw["meta"]["schema_version"] == standin.V1_SCHEMA
    assert raw["meta"]["weights_sha256"] == model_api.weights_sha256(raw["weights"])
    standin.main(["--out", str(out), "--seed", "2"])
    assert versions.read_meta(out)["schema_version"] == "phase4-schema2:0123456789ab:wire1"


def test_standin_refuses_what_it_does_not_know(tmp_path):
    with pytest.raises(ValueError, match="config"):
        standin.make(tmp_path / "x.pt", 1, "huge")
    with pytest.raises(ValueError, match="schema"):
        standin.make(tmp_path / "x.pt", 1, schema="v9")


# ---- the soak's reading of what the engine says
LINES = ["worker 3: game lg7: the encoder refused a position: history: x is unknown",
         'worker 3: game lg7 discarded (crash: history: x is unknown) {"seed": "sodium,1", "choices": []}',
         "worker 3: game lg9 crashed: Error: boom", "    at somewhere (file.js:1:2)",
         'worker 0: game lg9 discarded (hang) "record failed: gone"', "a warning about nothing"]


def test_causes_come_from_the_workers_words():
    said, records = soak.causes_of(LINES)
    assert said == {"lg7": ["the encoder refused a position: history: x is unknown", "crash: history: x is unknown"],
                    "lg9": ["crashed: Error: boom", "hang"]}
    assert records["lg7"] == {"seed": "sodium,1", "choices": []}


@pytest.mark.parametrize("field", ["unplayable", "discarded", "tainted", "other_teams", "failures"])
def test_passed_needs_every_game(field):
    good = {"games": 5, "finished": 5, "unplayable": 0, "discarded": 0, "tainted": 0, "other_teams": 0, "failures": []}
    assert soak.passed(good)
    assert not soak.passed({**good, field: [1] if field == "failures" else 1})
    assert not soak.passed({**good, "finished": 4})


def test_a_pack_is_refused_until_packs_can_be_read(tmp_path, monkeypatch):
    pack = tmp_path / "pack.json.gz"
    pack.write_bytes(b"x")
    monkeypatch.setattr(soak, "PACK_JS", tmp_path / "pack.js")
    with pytest.raises(ValueError, match="cannot read team packs yet"):
        soak.run(1, 1, team_source=f"pack:{pack}")
    (tmp_path / "pack.js").write_text("")
    assert soak.check_source(f"pack:{pack}") == f"pack:{pack}"
    for bad in ("pack:", "random", f"pack:{pack}.gone"):
        with pytest.raises(ValueError):
            soak.check_source(bad)


def test_pack_teams_come_through_the_team_generator(monkeypatch):
    from vespasian.league import play

    seen = []
    monkeypatch.setattr(play, "teams_for_seeds", lambda seeds, pool: seen.append((len(seeds), pool)) or {s: str(s) for s in seeds})
    teams = soak.pack_teams(6, 1, 0, "pack:x")
    assert seen == [(6, "pack:x")] and len(set(teams)) == 6
    assert teams == soak.pack_teams(6, 1, 0, "pack:x") != soak.pack_teams(6, 2, 0, "pack:x")


def test_bad_arguments():
    with pytest.raises(ValueError, match="rules"):
        soak.run(1, 1, "half")
    with pytest.raises(ValueError, match="games"):
        soak.run(0, 1)


# ---- real games
def test_legal_teams_are_new_valid_and_the_same_for_a_seed():
    teams = soak.legal_teams(12, 3, 0)
    assert len({canonical_team(t) for t in teams}) == 12
    assert teams == soak.legal_teams(12, 3, 0) != soak.legal_teams(12, 3, 1)


def test_soak_finishes_open_games_and_does_not_depend_on_the_processes(tmp_path):
    a = soak.run(10, 11, "open", chunk=5, processes=2)
    assert soak.passed(a), a
    assert a["finished"] == 10 and a["decisions"] > 100 and a["causes"] == {}
    b = soak.run(10, 11, "open", chunk=5, processes=1)
    assert {k: v for k, v in a.items() if k != "seconds"} == {k: v for k, v in b.items() if k != "seconds"}


def test_soak_cli_closed(tmp_path, capsys):
    out = tmp_path / "r" / "soak.json"
    assert soak.main(["--games", "6", "--seed", "4", "--rules", "closed", "--out", str(out)]) == 0
    said = json.loads(capsys.readouterr().out)
    report = json.loads(out.read_text())
    assert said["passed"] and report["rules"] == "closed" and report["finished"] == 6
