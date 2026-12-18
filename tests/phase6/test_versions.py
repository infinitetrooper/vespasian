"""Check 6.4: league compatibility. Written before the code (vespasian/league/model_api.py, versions.py, golden.py).

The model behind the league is reached only through vespasian/league/model_api.py. Until Phase 5 is merged it is a
STAND-IN backed by Phase 2's thin model (ThinNet); the integration step swaps in Phase 5's model behind the same
functions and rebuilds the golden fixture (docs/verification/phase-6.md, "Stand-in model").

model_api:
    KIND                         the model family's name ("full5": Phase 5's model; "thin-standin" before the integration step)
    tiny_config() -> dict        the smallest model (golden fixture, fast tests); standard_config() -> the real size
    build(config, seed) -> torch module with fresh weights made only from the seed (CPU)
    config_of(model) -> dict     the configuration it was built from (JSON-able; includes "kind")
    forward(model, positions) -> (logits Float[B, N] with -inf where illegal, value Float[B])
    fixed_positions(n, seed) -> positions   n fixed, distinct positions the model accepts (6.4's 100 positions)
    weights_sha256(model_or_state) -> hex   over every tensor's name, dtype, shape and bytes
    schema_stamp() -> {"schema_version", "dictionary_sha256", "description_sha256"} of the inputs this model reads
versions:
    FORMAT = "vespasian-version/1"
    META_FIELDS = schema_version, dictionary_sha256, description_sha256, model_config, showdown_commit,
                  yardstick_version, training_step (plus "version", "software": torch/python/git stamps, "saved_at")
    MUST_MATCH = schema_version, dictionary_sha256, description_sha256, showdown_commit, model kind
    save_version(path, model, *, version, training_step, optimizer_state=None) -> meta
        one torch file {"format", "meta", "weights"} written atomically (temporary file, then rename), full-precision
        weights; refuses (guard.NonFinite) any weight that is not finite, and writes nothing then. optimizer_state, if
        given, goes to <path>.optim.pt beside it (the best version's, kept at all times [C22]).
    read_meta(path) -> meta
    load_version(path) -> (model, meta)   raises VersionMismatch (a ValueError) naming the field, the stored value
        and this build's value when a MUST_MATCH field differs, before any weight is used
    load_optimizer_state(path) -> dict | None
golden:
    GOLDEN = tests/phase6/fixtures/golden-version.pt (committed; < 1 MB) and golden-outputs.pt (its expected outputs
    on fixed_positions(8, seed=GOLDEN_SEED)); `python -m vespasian.league.golden --write` rebuilds both
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
import torch

from vespasian.config import FROZEN
from vespasian.verify.thresholds6 import THRESHOLDS as T

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).resolve().parent / "fixtures"
M = T["6.4"]


def _tiny(seed=1):
    from vespasian.league import model_api

    return model_api.build(model_api.tiny_config(), seed=seed)


def _outputs(model, n, seed):
    from vespasian.league import model_api

    with torch.no_grad():
        logits, value = model_api.forward(model, model_api.fixed_positions(n, seed))
    return logits.float().cpu(), value.float().cpu()


def _maxdiff(a, b):
    both_inf = torch.isinf(a) & torch.isinf(b) & (torch.sign(a) == torch.sign(b))
    assert torch.equal(torch.isinf(a), torch.isinf(b))
    d = torch.where(both_inf, torch.zeros_like(a), (a - b).abs())
    return float(d.max()) if d.numel() else 0.0


def test_stored_version_carries_every_field(tmp_path):
    from vespasian.league import model_api, versions

    m = _tiny()
    meta = versions.save_version(tmp_path / "V4.pt", m, version=4, training_step=1234)
    for k in M["meta_fields"]:
        assert k in meta, k
    stamp = model_api.schema_stamp()
    assert meta["schema_version"] == stamp["schema_version"]
    assert meta["dictionary_sha256"] == stamp["dictionary_sha256"]
    assert meta["description_sha256"] == stamp["description_sha256"]
    assert meta["model_config"] == model_api.config_of(m)
    assert meta["showdown_commit"] == FROZEN["showdown_commit"]
    assert meta["yardstick_version"] == T["6.6"]["yardstick_version"]
    assert meta["training_step"] == 1234 and meta["version"] == 4
    assert "torch" in meta["software"]
    assert versions.read_meta(tmp_path / "V4.pt") == meta
    raw = torch.load(tmp_path / "V4.pt", map_location="cpu", weights_only=True)
    assert raw["format"] == versions.FORMAT
    assert all(t.dtype == torch.float32 for t in raw["weights"].values() if t.is_floating_point())
    assert not list(tmp_path.glob("*.tmp*"))


def test_schema_stamp_reads_the_committed_tables():
    from vespasian.league import model_api

    s = model_api.schema_stamp()
    assert len(s["dictionary_sha256"]) == 64 and len(s["description_sha256"]) == 64
    assert s["dictionary_sha256"] == (ROOT / "data" / "dictionary.json.sha256").read_text().split()[0]


def test_reload_in_a_fresh_process_reproduces_100_outputs(tmp_path):
    from vespasian.league import versions

    m = _tiny(seed=7)
    path = tmp_path / "V1.pt"
    versions.save_version(path, m, version=1, training_step=10)
    logits, value = _outputs(m, M["positions"], seed=6)
    code = ("import sys, torch; from vespasian.league import model_api, versions; "
            "m, meta = versions.load_version(sys.argv[1]); "
            "torch.manual_seed(12345); "
            "out = model_api.forward(m, model_api.fixed_positions(int(sys.argv[3]), 6)); "
            "torch.save({'logits': out[0].float().cpu(), 'value': out[1].float().cpu()}, sys.argv[2])")
    subprocess.run([sys.executable, "-c", code, str(path), str(tmp_path / "out.pt"), str(M["positions"])],
                   cwd=ROOT, check=True)
    other = torch.load(tmp_path / "out.pt", weights_only=True)
    assert other["logits"].shape[0] == M["positions"]
    assert _maxdiff(logits, other["logits"]) <= M["max_diff"]
    assert _maxdiff(value, other["value"]) <= M["max_diff"]


@pytest.mark.parametrize("field,bad", [("schema_version", "999"), ("dictionary_sha256", "0" * 64),
                                       ("description_sha256", "f" * 64), ("showdown_commit", "deadbeef")])
def test_a_mismatched_version_is_refused_with_a_clear_message(tmp_path, field, bad):
    from vespasian.league import versions

    path = tmp_path / "V2.pt"
    versions.save_version(path, _tiny(), version=2, training_step=5)
    raw = torch.load(path, map_location="cpu", weights_only=True)
    good = raw["meta"][field]
    raw["meta"][field] = bad
    torch.save(raw, path)
    with pytest.raises(versions.VersionMismatch) as e:
        versions.load_version(path)
    msg = str(e.value)
    assert field in msg and str(bad) in msg and str(good) in msg and "V2.pt" in msg
    assert isinstance(e.value, ValueError)


def test_another_model_kind_is_refused(tmp_path):
    from vespasian.league import versions

    path = tmp_path / "V3.pt"
    versions.save_version(path, _tiny(), version=3, training_step=5)
    raw = torch.load(path, map_location="cpu", weights_only=True)
    raw["meta"]["model_config"] = dict(raw["meta"]["model_config"], kind="some-other-model")
    torch.save(raw, path)
    with pytest.raises(versions.VersionMismatch, match="kind"):
        versions.load_version(path)


def test_a_non_finite_weight_is_never_written(tmp_path):
    from vespasian.league import guard, versions

    m = _tiny()
    with torch.no_grad():
        next(iter(m.parameters())).view(-1)[0] = float("nan")
    with pytest.raises(guard.NonFinite):
        versions.save_version(tmp_path / "V9.pt", m, version=9, training_step=1)
    assert not list(tmp_path.iterdir())


def test_optimizer_state_is_kept_beside_the_version(tmp_path):
    from vespasian.league import versions

    m = _tiny()
    opt = torch.optim.Adam(m.parameters(), lr=1e-3)
    versions.save_version(tmp_path / "V5.pt", m, version=5, training_step=1, optimizer_state=opt.state_dict())
    st = versions.load_optimizer_state(tmp_path / "V5.pt")
    assert st is not None and st["param_groups"][0]["lr"] == 1e-3
    versions.save_version(tmp_path / "V6.pt", m, version=6, training_step=1)
    assert versions.load_optimizer_state(tmp_path / "V6.pt") is None


# ---- the golden fixture -----------------------------------------------------------------------------------------------
def test_golden_fixture_is_committed_small_and_loads():
    from vespasian.league import golden, model_api, versions

    assert golden.GOLDEN == FIXTURES / "golden-version.pt"
    assert golden.GOLDEN.exists(), "the golden version file is committed as a test fixture"
    assert golden.GOLDEN.stat().st_size < M["golden_max_bytes"]
    m, meta = versions.load_version(golden.GOLDEN)
    expected = torch.load(golden.OUTPUTS, map_location="cpu", weights_only=True)
    with torch.no_grad():
        logits, value = model_api.forward(m, model_api.fixed_positions(expected["n"], golden.GOLDEN_SEED))
    assert _maxdiff(logits.float(), expected["logits"]) <= M["max_diff"]
    assert _maxdiff(value.float(), expected["value"]) <= M["max_diff"]


def test_golden_fixture_plays_a_full_game():
    """Every later phase: the golden version loads and plays one full game against the random bot (real engine,
    one game in flight)."""
    from vespasian.league import golden, play

    r = play.play_one_game(golden.GOLDEN, opponent="random", seed=60401)
    assert r["finished"] is True
    assert r["reason"] in ("win", "tie", "turncap")
    assert r["decisions"] >= 1
    assert r["one_pass_share"] == 1.0
    json.dumps(r)


def test_verify_jobs_6_4abc_pass_on_phase5s_model(tmp_path):
    """The verify entry point's jobs for 6.4a-c (versions.run_checks) pass at development size."""
    from vespasian.league import versions

    res = versions.run_checks(60404, tmp_path, dev=True)
    assert [r["id"] for r in res] == ["6.4a", "6.4b", "6.4c"]
    assert all(r["pass"] for r in res), res
    json.dumps(res)
