"""The bot's model source (docs/verification/phase-8.md, "Integration step 3: the league's version store").

Written first as the stand-in's tests (Phase 8 part C, "Built ahead: the stand-in model source"); at integration
step 3 the same tests run against the real source, Phase 6's version store (vespasian/league/versions.py), which
vespasian/league/sources.py now reads. The two tests that were about the stand-in itself (its SOURCE name and its refusal
of the golden fixture) are replaced by their counterparts on the real source (SOURCE is "league"; the golden fixture
loads and is Phase 6's committed file).

    one torch file per version, <league>/versions/V<n>.pt = {"format": "vespasian-version/1", "meta": {...},
    "weights": state_dict}, written by vespasian.league.versions.save_version

    SOURCE = "league"; STORE names Phase 6's version store; DEFAULT_LEAGUE = <project>/runs/final (the final run)
    latest(league_dir) -> (model, meta)      the latest promoted version: league.json's "best" when the folder holds
                                             one (a version file the league never committed is not played), else
                                             the highest V<n>; ModelSourceError when there is none
    version(league_dir, n) -> (model, meta)  V<n>; ModelSourceError naming the file when missing
    v0(seed) -> (model, meta)                fresh random Phase 5 weights from the seed (meta["version"] == 0)
    golden() -> (model, meta)                Phase 6's golden fixture (tests/phase6/fixtures/golden-version.pt)
    Every model is on the CPU, in eval mode. A file of another format, model kind, schema, dictionary, description
    table or Showdown commit is refused, naming the field.
"""
from __future__ import annotations

import json

import pytest
import torch

TINY = {"kind": "full5", "width": 32, "layers": 1}


def _tiny(seed):
    from vespasian.league import model_api

    return model_api.build(TINY, seed=seed)


def _league(tmp_path, versions=(1, 2, 3)):
    from vespasian.league import versions as store

    d = tmp_path / "league"
    (d / "versions").mkdir(parents=True)
    for n in versions:
        store.save_version(d / "versions" / f"V{n}.pt", _tiny(100 + n), version=n, training_step=10 * n)
    return d


def test_source_is_phase6s_league_store():
    from vespasian.league import sources

    assert sources.SOURCE == "league"
    assert "vespasian/league/versions.py" in sources.STORE
    assert sources.DEFAULT_LEAGUE.parts[-2:] == ("runs", "final")
    assert not hasattr(sources, "save_standin")


def test_file_format_is_phase6s(tmp_path):
    from vespasian.league import sources
    from vespasian.league import versions as store

    d = _league(tmp_path, versions=(1,))
    raw = torch.load(d / "versions" / "V1.pt", map_location="cpu", weights_only=True)
    assert raw["format"] == "vespasian-version/1"
    assert set(raw) == {"format", "meta", "weights"}
    assert raw["meta"]["model_config"]["kind"] == "full5"
    assert raw["meta"]["model_config"]["width"] == 32 and raw["meta"]["model_config"]["layers"] == 1
    assert raw["meta"]["version"] == 1 and raw["meta"]["training_step"] == 10
    assert raw["meta"]["showdown_commit"] == "54ec6f0868122a11932f820f89494ad6acb0f733"
    assert sources.VERSION_FORMAT == store.FORMAT == "vespasian-version/1"
    _, meta = sources.version(d, 1)
    assert meta["source"] == "league" and meta["file"] == str(d / "versions" / "V1.pt")
    for f in store.META_FIELDS:
        assert f in meta, f


def test_latest_is_the_highest_version(tmp_path):
    from vespasian.league import sources

    d = _league(tmp_path, versions=(1, 3, 2))
    model, meta = sources.latest(d)
    assert meta["version"] == 3
    ref = _tiny(103)
    for (k, a), (_, b) in zip(model.state_dict().items(), ref.state_dict().items()):
        assert torch.equal(a, b), k


def test_latest_is_the_leagues_best_when_it_has_league_json(tmp_path):
    """A promotion writes V<n>.pt just before the check commits (league.json). If the run stops in between, that file
    was never promoted: the latest promoted version is league.json's "best"."""
    from vespasian.league import sources

    d = _league(tmp_path, versions=(0, 1, 2, 3))
    (d / "league.json").write_text(json.dumps({"best": 2, "records": [{"version": v} for v in (0, 1, 2)]}))
    model, meta = sources.latest(d)
    assert meta["version"] == 2
    ref = _tiny(102)
    assert all(torch.equal(a, b) for a, b in zip(model.state_dict().values(), ref.state_dict().values()))
    (d / "versions" / "V2.pt").unlink()
    with pytest.raises(sources.ModelSourceError, match="V2.pt"):
        sources.latest(d)


def test_version_n_and_missing_version(tmp_path):
    from vespasian.league import sources

    d = _league(tmp_path)
    _, meta = sources.version(d, 2)
    assert meta["version"] == 2
    with pytest.raises(sources.ModelSourceError, match="V7.pt"):
        sources.version(d, 7)
    with pytest.raises(sources.ModelSourceError):
        sources.latest(tmp_path / "empty")


def test_v0_is_random_weights_from_a_seed_and_repeatable():
    from vespasian.league import sources
    from vespasian.league import model_api

    a, meta = sources.v0(seed=8001)
    b, _ = sources.v0(seed=8001)
    c, _ = sources.v0(seed=8002)
    assert meta["version"] == 0 and meta["model_config"] == model_api.standard_config()
    sa, sb, sc = a.state_dict(), b.state_dict(), c.state_dict()
    assert all(torch.equal(sa[k], sb[k]) for k in sa)
    assert any(not torch.equal(sa[k], sc[k]) for k in sa)


def test_models_are_on_the_cpu_in_eval_mode(tmp_path):
    from vespasian.league import sources

    for model, _ in (sources.latest(_league(tmp_path)), sources.v0(seed=8003), sources.golden()):
        assert not model.training
        assert all(p.device.type == "cpu" for p in model.parameters())
        assert all(not p.requires_grad for p in model.parameters())


def test_wrong_format_or_kind_is_refused_naming_the_field(tmp_path):
    from vespasian.league import sources

    d = _league(tmp_path, versions=(1,))
    p = d / "versions" / "V1.pt"
    raw = torch.load(p, map_location="cpu", weights_only=True)
    bad = dict(raw, format="something-else/9")
    torch.save(bad, d / "versions" / "V2.pt")
    with pytest.raises(sources.ModelSourceError, match="format"):
        sources.version(d, 2)
    bad = dict(raw, meta=dict(raw["meta"], model_config={"kind": "thin-standin"}))
    torch.save(bad, d / "versions" / "V3.pt")
    with pytest.raises(sources.ModelSourceError, match="kind"):
        sources.version(d, 3)


def test_other_inputs_or_simulator_are_refused_naming_the_field(tmp_path):
    """Phase 6's own check (6.4c): a version made for other inputs or another Showdown is refused, not played."""
    from vespasian.league import sources

    d = _league(tmp_path, versions=(1,))
    raw = torch.load(d / "versions" / "V1.pt", map_location="cpu", weights_only=True)
    for k, field in enumerate(("schema_version", "dictionary_sha256", "description_sha256", "showdown_commit")):
        torch.save(dict(raw, meta=dict(raw["meta"], **{field: "something-else"})), d / "versions" / f"V{10 + k}.pt")
        with pytest.raises(sources.ModelSourceError, match=field):
            sources.version(d, 10 + k)


def test_golden_is_phase6s_committed_fixture():
    from vespasian.league import sources
    from vespasian.league import golden as golden_mod
    from vespasian.league import model_api

    model, meta = sources.golden()
    assert meta["file"] == str(golden_mod.GOLDEN) and meta["source"] == "league"
    exp = torch.load(golden_mod.OUTPUTS, map_location="cpu", weights_only=True)
    assert model_api.weights_sha256(model) == exp["weights_sha256"] == meta["weights_sha256"]
    for spec in ("golden", "GOLDEN"):
        assert sources.load(spec)[1]["file"] == str(golden_mod.GOLDEN)
