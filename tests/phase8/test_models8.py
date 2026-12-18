"""The stand-in model source (written before the code; docs/verification/phase-8.md, "Built ahead: the stand-in
model source"). Phase 6's version store is built at the same time on wip/phase-6; until the two are joined the bot
loads its model through vespasian/bot/models.py, which reads Phase 6's own file format:

    one torch file per version, <league>/versions/V<n>.pt = {"format": "vespasian-version/1", "meta": {...},
    "weights": state_dict}; meta.model_config = {"kind": "full5", "width": W, "layers": L}

    SOURCE                          "standin" until the integration step re-points it to Phase 6 ("league")
    save_standin(path, model, *, version, training_step)   writes one file in that format (tests and dev runs)
    latest(league_dir) -> (model, meta)      the highest V<n>; ModelSourceError when there is none
    version(league_dir, n) -> (model, meta)  V<n>; ModelSourceError naming the file when missing
    v0(seed) -> (model, meta)                fresh random Phase 5 weights from the seed (meta["version"] == 0)
    golden() -> (model, meta)                Phase 6's golden fixture (after integration; the stand-in refuses)
    Every model is on the CPU, in eval mode. A file of another format or model kind is refused, naming the field.
"""
from __future__ import annotations

import pytest
import torch

TINY = {"width": 32, "layers": 1}


def _tiny(seed):
    from vespasian.model5.net import make_model5

    return make_model5(seed, TINY, any_size=True)


def _league(tmp_path, versions=(1, 2, 3)):
    from vespasian.bot import models

    d = tmp_path / "league"
    (d / "versions").mkdir(parents=True)
    for n in versions:
        models.save_standin(d / "versions" / f"V{n}.pt", _tiny(100 + n), version=n, training_step=10 * n)
    return d


def test_source_is_the_standin_until_phase6_joins():
    from vespasian.bot import models

    assert models.SOURCE == "standin"


def test_file_format_is_phase6s(tmp_path):
    from vespasian.bot import models

    d = _league(tmp_path, versions=(1,))
    raw = torch.load(d / "versions" / "V1.pt", map_location="cpu", weights_only=False)
    assert raw["format"] == "vespasian-version/1"
    assert set(raw) == {"format", "meta", "weights"}
    assert raw["meta"]["model_config"]["kind"] == "full5"
    assert raw["meta"]["model_config"]["width"] == 32 and raw["meta"]["model_config"]["layers"] == 1
    assert raw["meta"]["version"] == 1 and raw["meta"]["training_step"] == 10
    assert raw["meta"]["showdown_commit"] == "24c80eefdadc02bbcac1d3a3e69c9f89dad244f7"
    assert models.VERSION_FORMAT == "vespasian-version/1"


def test_latest_is_the_highest_version(tmp_path):
    from vespasian.bot import models

    d = _league(tmp_path, versions=(1, 3, 2))
    model, meta = models.latest(d)
    assert meta["version"] == 3
    ref = _tiny(103)
    for (k, a), (_, b) in zip(model.state_dict().items(), ref.state_dict().items()):
        assert torch.equal(a, b), k


def test_version_n_and_missing_version(tmp_path):
    from vespasian.bot import models

    d = _league(tmp_path)
    _, meta = models.version(d, 2)
    assert meta["version"] == 2
    with pytest.raises(models.ModelSourceError, match="V7.pt"):
        models.version(d, 7)
    with pytest.raises(models.ModelSourceError):
        models.latest(tmp_path / "empty")


def test_v0_is_random_weights_from_a_seed_and_repeatable():
    from vespasian.bot import models

    a, meta = models.v0(seed=8001)
    b, _ = models.v0(seed=8001)
    c, _ = models.v0(seed=8002)
    assert meta["version"] == 0
    sa, sb, sc = a.state_dict(), b.state_dict(), c.state_dict()
    assert all(torch.equal(sa[k], sb[k]) for k in sa)
    assert any(not torch.equal(sa[k], sc[k]) for k in sa)


def test_models_are_on_the_cpu_in_eval_mode(tmp_path):
    from vespasian.bot import models

    for model, _ in (models.latest(_league(tmp_path)), models.v0(seed=8003)):
        assert not model.training
        assert all(p.device.type == "cpu" for p in model.parameters())
        assert all(not p.requires_grad for p in model.parameters())


def test_wrong_format_or_kind_is_refused_naming_the_field(tmp_path):
    from vespasian.bot import models

    d = _league(tmp_path, versions=(1,))
    p = d / "versions" / "V1.pt"
    raw = torch.load(p, map_location="cpu", weights_only=False)
    bad = dict(raw, format="something-else/9")
    torch.save(bad, d / "versions" / "V2.pt")
    with pytest.raises(models.ModelSourceError, match="format"):
        models.version(d, 2)
    bad = dict(raw, meta=dict(raw["meta"], model_config={"kind": "thin-standin"}))
    torch.save(bad, d / "versions" / "V3.pt")
    with pytest.raises(models.ModelSourceError, match="kind"):
        models.version(d, 3)


def test_golden_is_refused_by_the_standin():
    from vespasian.bot import models

    with pytest.raises(models.ModelSourceError, match="Phase 6"):
        models.golden()
