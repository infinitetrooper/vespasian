"""The committed stats table (data/stats-table.json.gz), checked without the raw files (added by U5).

The full check against the raw files (every value and weight) is the "table" check of `verify phase-1`,
run before the raw files are deleted. These tests keep guarding the committed file afterwards: its pool
rows are Phase 0's frozen list in order, its Mega rows sit beside pool bases, its source checksums are
Phase 0's, and the max-damage bot's spread provider (engine/src/spreads.js) picks each row's most common
spread (equal weights to the spread text that sorts first).
"""
from __future__ import annotations

import json
import subprocess

import pytest

from vespasian.pool import table
from vespasian.pool.frozen import frozen_pool
from vespasian.pool.stats import BATTLES, CUTOFF, FMT, MONTHS, expected_checksums


@pytest.fixture(scope="module")
def committed(request):
    from pathlib import Path

    p = Path(__file__).resolve().parents[2] / "data/stats-table.json.gz"
    assert p.is_file(), "data/stats-table.json.gz is missing"
    return table.load(p)


def test_committed_table_matches_frozen_pool_and_sources(committed):
    t = committed
    assert t["format"] == FMT and t["cutoff"] == CUTOFF and t["months"] == MONTHS
    assert t["battles"] == BATTLES
    assert t["pool"] == [p["entry"] for p in frozen_pool()]
    assert all(e in t["entries"] for e in t["pool"])
    for mega, base in t["megas"].items():
        assert base in t["pool"] and mega in t["entries"] and mega.startswith(base.split("-")[0])
    assert set(t["entries"]) == set(t["pool"]) | set(t["megas"])
    exp = expected_checksums()
    assert len(t["source"]) == 2 * len(MONTHS)
    for rel, sha in t["source"].items():
        assert exp[rel][0] == sha, rel
    for row, cats in t["entries"].items():
        assert set(cats) == set(table.CATEGORIES), row
        for c, vals in cats.items():
            assert vals, (row, c)
            # the files also list some values with a count of 0; they are kept (everything the stats list)
            assert all(w >= 0 for w in vals.values()) and any(w > 0 for w in vals.values()), (row, c)
            assert sum(vals.values()) <= 1 + 1e-9, (row, c)


def test_spread_provider_picks_most_common(committed, root):
    want = {}
    for row, cats in committed["entries"].items():
        best = min(cats["spreads"].items(), key=lambda kv: (-kv[1], kv[0]))[0]
        nature, sp = best.split(":")
        want[row] = {"nature": nature, "evs": dict(zip(["hp", "atk", "def", "spa", "spd", "spe"], map(int, sp.split("/"))))}
    js = ("const {spreads}=require('./engine/src/spreads');"
          "const rows=JSON.parse(require('fs').readFileSync(0,'utf8'));"
          "const out={};for(const r of rows)out[r]=spreads(r);process.stdout.write(JSON.stringify(out));")
    p = subprocess.run(["node", "-e", js], input=json.dumps(sorted(want)), capture_output=True, text=True,
                       cwd=root, timeout=120)
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    assert got == want
