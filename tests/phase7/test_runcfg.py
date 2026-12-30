"""Check 7.9: one frozen run configuration (vespasian/ops/runcfg.py). Part A. Written before the code.

Interface:
    runcfg.FORMAT = "vespasian-run-config/1"
    runcfg.LOCK_FILES = thresholds7 "7.9" lock_files (paths relative to the project root)
    runcfg.REQUIRED = ("format", "frozen", "run_seed", "k_updates", "pool", "model", "ppo", "opponent_mix", "gate",
                       "checkpoint_every_s", "disk", "caching", "calculator_build_hash", "encoder_build_hash", "dev")
    runcfg.ConfigError (ValueError)      a configuration that may not drive a run
    runcfg.ConfigMismatch (RuntimeError) resuming under another hash without an override
    runcfg.template(**overrides) -> dict  a complete configuration from config.FROZEN and the plan's values
        (checkpoint_every_s 600, disk {"cap_bytes": 50e9, "min_free_bytes": 10e9}, caching "off", "dev": False,
        opponent_mix {"past_share": 0.2}, ...); overrides replace top-level keys
    runcfg.validate(cfg) -> cfg   raises ConfigError naming the first problem: a REQUIRED key missing; "frozen" not
        equal to config.FROZEN (key by key); "caching" not "off" or "on"; checkpoint_every_s other than 600 unless
        "dev" is true; disk cap or free-disk floor other than the plan's unless "dev" is true
    runcfg.load(path) -> cfg      read + validate
    runcfg.write(path, cfg)       validate + atomic write (sorted keys)
    runcfg.lock_hashes(root) -> {path: sha256}    raises ConfigError if a lock file is missing
    runcfg.config_hash(cfg, root) -> hex   sha256 over the canonical JSON of {"config": cfg, "locks": lock_hashes(root)}
    runcfg.History(run_dir)       run-history.json {"segments": [{"n", "config_hash", "started", "reason",
                                  "previous_hash"}]}
        .segments  .current() -> segment or None
        .start(hash) -> segment 1 (reason "start"); refused (ConfigError) if a history exists
        .check(hash, override=None) -> the current segment if hash equals it; ConfigMismatch (naming both hashes) if
            not and override is None; with an override reason: a new segment n+1, written atomically, returned
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _fake_root(tmp_path) -> Path:
    from vespasian.verify.thresholds7 import THRESHOLDS as T

    r = tmp_path / "root"
    for rel in T["7.9"]["lock_files"]:
        p = r / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"lock {rel}\n")
    return r


def _leaves(d, prefix=()):
    for k, v in d.items():
        if isinstance(v, dict) and v:
            yield from _leaves(v, prefix + (k,))
        else:
            yield prefix + (k,), v


def _set(d, path, value):
    for k in path[:-1]:
        d = d[k]
    d[path[-1]] = value


def test_template_is_complete_and_carries_the_frozen_settings():
    from vespasian.config import FROZEN
    from vespasian.ops import runcfg

    cfg = runcfg.template(run_seed=11)
    assert set(runcfg.REQUIRED) <= set(cfg)
    assert cfg["frozen"] == dict(FROZEN)
    assert cfg["caching"] == "off" and cfg["checkpoint_every_s"] == 600 and cfg["dev"] is False
    assert cfg["disk"] == {"cap_bytes": 50 * 10**9, "min_free_bytes": 10 * 10**9}
    assert cfg["opponent_mix"]["past_share"] == 0.2
    assert runcfg.validate(cfg) is cfg


def test_the_hash_changes_with_every_field(tmp_path):
    import copy

    from vespasian.ops import runcfg

    root = _fake_root(tmp_path)
    cfg = runcfg.template(run_seed=11)
    h0 = runcfg.config_hash(cfg, root)
    assert len(h0) == 64 and h0 == runcfg.config_hash(copy.deepcopy(cfg), root)
    seen = {h0}
    for path, v in _leaves(cfg):
        c = copy.deepcopy(cfg)
        _set(c, path, ("x" + str(v)) if not isinstance(v, (int, float)) or isinstance(v, bool) else v + 1)
        h = runcfg.config_hash(c, root)
        assert h not in seen, path
        seen.add(h)


def test_the_hash_includes_every_lock_file(tmp_path):
    from vespasian.ops import runcfg
    from vespasian.verify.thresholds7 import THRESHOLDS as T

    root = _fake_root(tmp_path)
    cfg = runcfg.template(run_seed=11)
    h0 = runcfg.config_hash(cfg, root)
    for rel in T["7.9"]["lock_files"]:
        p = root / rel
        old = p.read_text()
        p.write_text(old + " ")
        assert runcfg.config_hash(cfg, root) != h0, rel
        p.write_text(old)
    assert runcfg.config_hash(cfg, root) == h0
    (root / "uv.lock").unlink()
    with pytest.raises(runcfg.ConfigError):
        runcfg.config_hash(cfg, root)


def test_the_hash_is_the_same_in_a_fresh_process(tmp_path):
    from vespasian.ops import runcfg

    cfg = runcfg.template(run_seed=11)
    p = tmp_path / "run-config.json"
    runcfg.write(p, cfg)
    code = ("import sys, json; from vespasian.ops import runcfg; "
            "print(runcfg.config_hash(runcfg.load(sys.argv[1]), sys.argv[2]))")
    out = subprocess.run([sys.executable, "-c", code, str(p), str(ROOT)], cwd=ROOT, capture_output=True,
                         text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == runcfg.config_hash(runcfg.load(p), ROOT)


@pytest.mark.parametrize("bad, word", [
    (lambda c: c["frozen"].__setitem__("workers", 4), "workers"),
    (lambda c: c["frozen"].__setitem__("ppo_passes", 3), "ppo_passes"),
    (lambda c: c.__setitem__("caching", "maybe"), "caching"),
    (lambda c: c.__setitem__("checkpoint_every_s", 60), "checkpoint_every_s"),
    (lambda c: c["disk"].__setitem__("cap_bytes", 60 * 10**9), "cap_bytes"),
    (lambda c: c.pop("k_updates"), "k_updates"),
])
def test_a_configuration_that_may_not_drive_a_run_is_refused(bad, word):
    from vespasian.ops import runcfg

    cfg = runcfg.template(run_seed=11)
    bad(cfg)
    with pytest.raises(runcfg.ConfigError) as e:
        runcfg.validate(cfg)
    assert word in str(e.value)


def test_a_dev_configuration_may_shorten_the_interval_only_when_marked_dev():
    from vespasian.ops import runcfg

    cfg = runcfg.template(run_seed=11, checkpoint_every_s=60, dev=True)
    assert runcfg.validate(cfg)["checkpoint_every_s"] == 60


def test_history_override_starts_a_new_numbered_segment(tmp_path):
    from vespasian.ops import runcfg

    h = runcfg.History(tmp_path)
    assert h.current() is None
    s1 = h.start("a" * 64)
    assert s1["n"] == 1 and s1["reason"] == "start"
    with pytest.raises(runcfg.ConfigError):
        h.start("a" * 64)
    assert h.check("a" * 64)["n"] == 1
    with pytest.raises(runcfg.ConfigMismatch) as e:
        h.check("b" * 64)
    assert "a" * 64 in str(e.value) and "b" * 64 in str(e.value)
    s2 = h.check("b" * 64, override="smaller steps after the plateau")
    assert s2["n"] == 2 and s2["previous_hash"] == "a" * 64 and s2["reason"] == "smaller steps after the plateau"
    again = runcfg.History(tmp_path)
    assert [s["n"] for s in again.segments] == [1, 2]
    assert again.check("b" * 64)["n"] == 2 and len(again.segments) == 2
    doc = json.loads((tmp_path / "run-history.json").read_text())
    assert [s["config_hash"] for s in doc["segments"]] == ["a" * 64, "b" * 64]


# ---- added with the code (Part A) -------------------------------------------------------------------------------
def test_past_share_is_a_share_and_dev_must_be_a_bool():
    from vespasian.ops import runcfg

    for bad in ({"opponent_mix": {"past_share": 1.3}}, {"dev": "yes"}, {"run_seed": -1}, {"k_updates": 0}):
        with pytest.raises(runcfg.ConfigError):
            runcfg.validate(runcfg.template(**{"run_seed": 11, **bad}))
    assert runcfg.validate(runcfg.template(run_seed=11, k_updates=400))["k_updates"] == 400


def test_write_and_load_round_trip(tmp_path):
    from vespasian.ops import runcfg

    cfg = runcfg.template(run_seed=11, calculator_build_hash="c" * 64)
    runcfg.write(tmp_path / "run-config.json", cfg)
    assert runcfg.load(tmp_path / "run-config.json") == cfg
    bad = dict(cfg, caching="maybe")
    with pytest.raises(runcfg.ConfigError):
        runcfg.write(tmp_path / "bad.json", bad)
    assert not (tmp_path / "bad.json").exists()


def test_the_verify_jobs_pass(tmp_path):
    from vespasian.ops import runcfg

    rows = runcfg.run_checks(709, tmp_path)
    assert [r["id"] for r in rows] == ["7.0a", "7.9a", "7.9b"]
    assert all(r["pass"] for r in rows), rows
