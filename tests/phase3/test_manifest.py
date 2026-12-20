"""Checks 3.19c and 3.19d (written before the code): the manifest can only be rewritten by the command that
runs this phase's full suite at the full formal counts and passes.

vespasian/calc/manifest.py:
    REQUIRED_CHECKS: every id in thresholds3.THRESHOLDS except "3.8" (run after the formal pass) and "exit"
    refusal(verify, build_hash) -> str | None
        None (may write) only if: verify["formal"] is True; every REQUIRED_CHECKS row is present with status
        "pass" and "formal": True; every row's build_hash equals build_hash. Otherwise a reason naming the first
        problem found.
    write_manifest(path, verify, build_hash, sources) -> dict
        raises ManifestRefused(reason) when refusal() gives a reason; otherwise writes
        {showdown_commit, files: {relPath: sha256}, build_hash, verify_run_seed, written} and returns it.
    missing_sources(table_rows, sources) -> list[str]   ported rows whose Showdown file is not in sources (3.19d)
"""
from __future__ import annotations

import json

import pytest

BH = "c" * 64
SOURCES = {"showdown_commit": "24c80eefdadc02bbcac1d3a3e69c9f89dad244f7",
           "files": {"sim/battle-actions.ts": "a" * 64, "data/items.ts": "b" * 64}}


def passing_verify():
    from vespasian.calc.manifest import REQUIRED_CHECKS

    return {"formal": True, "run_seed": 77,
            "checks": {cid: {"status": "pass", "formal": True, "build_hash": BH} for cid in REQUIRED_CHECKS}}


def test_required_checks_are_every_check_but_the_bot_and_exit():
    from vespasian.calc.manifest import REQUIRED_CHECKS
    from vespasian.verify.thresholds3 import THRESHOLDS

    assert set(REQUIRED_CHECKS) == set(THRESHOLDS) - {"3.8", "exit"}


def test_a_full_formal_pass_on_one_build_may_write(tmp_path):
    from vespasian.calc.manifest import refusal, write_manifest

    v = passing_verify()
    assert refusal(v, BH) is None
    m = write_manifest(tmp_path / "manifest.json", v, BH, SOURCES)
    on_disk = json.loads((tmp_path / "manifest.json").read_text())
    assert on_disk == m
    assert m["showdown_commit"] == SOURCES["showdown_commit"]
    assert m["files"] == SOURCES["files"]
    assert m["build_hash"] == BH
    assert m["verify_run_seed"] == 77


@pytest.mark.parametrize("break_it", ["not_formal", "dev_row", "failed_row", "missing_row", "other_build", "stale_arg"])
def test_anything_less_is_refused_and_nothing_is_written(tmp_path, break_it):
    from vespasian.calc.manifest import ManifestRefused, refusal, write_manifest

    v = passing_verify()
    some = sorted(v["checks"])[0]
    arg = BH
    if break_it == "not_formal":
        v["formal"] = False
    elif break_it == "dev_row":
        v["checks"][some]["formal"] = False
    elif break_it == "failed_row":
        v["checks"]["3.14a"]["status"] = "fail"
    elif break_it == "missing_row":
        del v["checks"]["3.2a"]
    elif break_it == "other_build":
        v["checks"][some]["build_hash"] = "d" * 64
    elif break_it == "stale_arg":
        arg = "e" * 64
    assert isinstance(refusal(v, arg), str)
    with pytest.raises(ManifestRefused):
        write_manifest(tmp_path / "manifest.json", v, arg, SOURCES)
    assert not (tmp_path / "manifest.json").exists()


def test_missing_sources_names_unlisted_files():
    from vespasian.calc.manifest import missing_sources

    rows = [{"kind": "item", "id": "choiceband", "status": "ported", "source": {"file": "data/items.ts", "handler": "x"}},
            {"kind": "ability", "id": "hugepower", "status": "ported",
             "source": {"file": "data/abilities.ts", "handler": "y"}},
            {"kind": "move", "id": "tackle", "status": "not_affecting", "reason": "z"}]
    assert missing_sources(rows, SOURCES) == ["data/abilities.ts"]
