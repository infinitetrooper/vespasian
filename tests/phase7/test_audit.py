"""Check 7.11: the cached-fact audit. Caching was not built (Phase 3, 3.18: "caching not needed" - U12 moved fact
assembly into Rust and 3.7 reached F uncached), so the audit reports "caching off, audit off" and refuses to load
any cache code (vespasian/ops/audit.py). Part B. Written before the code.

Interface:
    audit.CachingOff (RuntimeError)        raised by load_cache() always: there is no cache to load
    audit.CachingNotBuilt (RuntimeError)   a run configuration asked for caching "on"; the message names check 3.18
        and says to stop and ask the user (a cache would need Phase 3's checks 3.18 and this phase's 7.11 first)
    audit.caching_state(cfg) -> "off"      cfg["caching"] == "off"; "on" raises CachingNotBuilt; anything else
        raises ValueError
    audit.cache_code_files(root) -> [relative paths]   product code that could be a fact cache: files under
        engine/src/calc/ or calc/*/src/ or vespasian/ whose name contains "cache" (case-insensitive), excluding
        vespasian/ops/audit.py itself and Python's own __pycache__ folders (bytecode, not a fact cache)
    audit.loaded_cache_modules(modules=sys.modules) -> [names]  loaded Python modules whose dotted name contains
        "cache" and starts with "vespasian." (excluding vespasian.ops.audit)
    audit.assert_no_cache(cfg, root) -> {"caching": "off", "audit": "off", "audited": 0, "differences": 0,
        "cache_code_files": [], "loaded_cache_modules": []}; raises CachingNotBuilt (cfg on) or CachingOff naming the
        files / modules if any are found
    audit.status_line(cfg) -> "caching: off (Phase 3, 3.18: not needed) - audit: off"
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def test_the_project_has_caching_off_and_no_cache_code():
    from vespasian.ops import audit

    r = audit.assert_no_cache({"caching": "off"}, ROOT)
    assert r == {"caching": "off", "audit": "off", "audited": 0, "differences": 0, "cache_code_files": [],
                 "loaded_cache_modules": []}


def test_caching_on_is_refused_and_names_3_18():
    from vespasian.ops import audit

    with pytest.raises(audit.CachingNotBuilt) as e:
        audit.caching_state({"caching": "on"})
    assert "3.18" in str(e.value)
    with pytest.raises(audit.CachingNotBuilt):
        audit.assert_no_cache({"caching": "on"}, ROOT)
    with pytest.raises(ValueError):
        audit.caching_state({"caching": "sometimes"})


def test_loading_a_cache_always_refuses():
    from vespasian.ops import audit

    with pytest.raises(audit.CachingOff):
        audit.load_cache()


def test_a_planted_cache_file_is_found(tmp_path):
    from vespasian.ops import audit

    (tmp_path / "engine" / "src" / "calc").mkdir(parents=True)
    (tmp_path / "engine" / "src" / "calc" / "fact_cache.js").write_text("module.exports = {}\n")
    (tmp_path / "calc" / "core" / "src").mkdir(parents=True)
    (tmp_path / "calc" / "core" / "src" / "FactCache.rs").write_text("\n")
    (tmp_path / "vespasian" / "ops").mkdir(parents=True)
    (tmp_path / "vespasian" / "ops" / "audit.py").write_text("\n")
    (tmp_path / "vespasian" / "ops" / "__pycache__").mkdir()
    (tmp_path / "vespasian" / "ops" / "__pycache__" / "audit.cpython-312.pyc").write_bytes(b"")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "cache-notes.md").write_text("\n")
    assert sorted(audit.cache_code_files(tmp_path)) == ["calc/core/src/FactCache.rs", "engine/src/calc/fact_cache.js"]
    with pytest.raises(audit.CachingOff) as e:
        audit.assert_no_cache({"caching": "off"}, tmp_path)
    assert "fact_cache.js" in str(e.value)


def test_a_loaded_cache_module_is_found():
    from vespasian.ops import audit

    fake = {"vespasian.calc.factcache": object(), "vespasian.ops.audit": sys.modules.get("vespasian.ops.audit"),
            "functools": sys.modules["functools"]}
    assert audit.loaded_cache_modules(fake) == ["vespasian.calc.factcache"]
    assert audit.loaded_cache_modules() == []


def test_the_status_line():
    from vespasian.ops import audit

    assert audit.status_line({"caching": "off"}) == "caching: off (Phase 3, 3.18: not needed) - audit: off"
