"""Models made on another Showdown commit (vespasian/config.py same_rules): V1's files name 24c80ee, this code is pinned to
a later one with the same Regulation M-D rules, and V1 still has to load, play the benchmark and judge teams."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
import torch

from vespasian.config import FROZEN, same_rules

ROOT = Path(__file__).resolve().parents[2]
V1_COMMIT = "24c80eefdadc02bbcac1d3a3e69c9f89dad244f7"
RULES = json.loads((ROOT / "data/showdown-rules.json").read_text())


def test_the_pin_is_recorded_and_v1s_showdown_has_the_same_rules():
    assert FROZEN["showdown_commit"] != V1_COMMIT and same_rules(FROZEN["showdown_commit"]) and same_rules(V1_COMMIT)
    assert RULES[V1_COMMIT] == RULES[FROZEN["showdown_commit"]]


@pytest.mark.parametrize("other", ["0" * 40, V1_COMMIT[:7], "", None, 5, [V1_COMMIT], "deadbeef"])
def test_any_other_commit_is_not(other):
    assert same_rules(other) is False


def test_a_commit_with_another_digest_is_refused(monkeypatch):
    from vespasian import config

    monkeypatch.setattr(config, "_rules", lambda: {**RULES, V1_COMMIT: "0" * 64})
    assert not same_rules(V1_COMMIT) and same_rules(FROZEN["showdown_commit"])


@pytest.fixture
def stored(tmp_path):
    """A stored version whose file says it was made on `commit`."""
    from vespasian.league import model_api, versions

    def make(commit):
        p = tmp_path / "V8.pt"
        versions.save_version(p, model_api.build(model_api.tiny_config(), seed=1), version=8, training_step=3)
        raw = torch.load(p, map_location="cpu", weights_only=True)
        raw["meta"]["showdown_commit"] = commit
        torch.save(raw, p)
        return p
    return make


def test_a_version_from_v1s_showdown_loads_with_its_own_weights_and_says_where_it_is_from(stored):
    from vespasian.league import versions

    p = stored(V1_COMMIT)
    model, meta = versions.load_version(p)
    assert meta["showdown_commit"] == V1_COMMIT == versions.read_meta(p)["showdown_commit"]
    want = torch.load(p, map_location="cpu", weights_only=True)["weights"]
    assert all(torch.equal(v, want[k]) for k, v in model.state_dict().items())


def test_a_version_from_an_unknown_showdown_is_refused_with_both_commits(stored):
    from vespasian.league import versions

    with pytest.raises(versions.VersionMismatch, match="showdown_commit") as e:
        versions.load_version(stored("0" * 40))
    assert "0" * 40 in str(e.value) and FROZEN["showdown_commit"] in str(e.value)


def test_a_real_file_from_before_the_update_loads_in_the_published_format(tmp_path):
    """The golden model was stored on V1's Showdown; exported as V1 is for Hugging Face, it loads and keeps its origin."""
    from vespasian.league import export, golden, versions

    assert versions.read_meta(golden.GOLDEN)["showdown_commit"] == V1_COMMIT
    export.export_version(golden.GOLDEN, tmp_path / "v1.safetensors")
    model, meta = export.load_model_file(tmp_path / "v1.safetensors")
    assert meta["showdown_commit"] == V1_COMMIT and not model.training


def test_a_team_search_made_before_the_update_can_still_be_packed(tmp_path):
    from vespasian.teambuilder import universe as un

    now = un.load(un.build(tmp_path / "universe.json"))
    of = lambda **new: un.Universe({**now.data, **new})  # noqa: E731
    assert now.data["showdown_commit"] == FROZEN["showdown_commit"]
    assert un.same_list(now, now) and un.same_list(of(showdown_commit=V1_COMMIT), now)
    assert not un.same_list(of(showdown_commit="f" * 40), now) and not un.same_list(of(showdown_commit=None), now)
    assert not un.same_list(of(showdown_commit=V1_COMMIT, species=now.data["species"][1:]), now)
