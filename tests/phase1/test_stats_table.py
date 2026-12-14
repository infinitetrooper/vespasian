"""The compact stats table kept after cleanup (the plan's named exception) and its check.

Contract (vespasian/pool/table.py):
  build(stats_dir, entries, species, *, fmt, months, cutoff=1500) -> table dict:
      {"format", "cutoff", "months", "battles": {month: n}, "source": {relpath: sha256},
       "entries": {name: {"spreads", "moves", "items", "abilities", "teammates": {value: weight}}}}
      One row per pool entry under the entry's name (members' counts merged); and each Mega in the stats
      also gets its own row beside its base (e.g. "Alpha-Mega" next to "Alpha").
      Blended usage weight of a value = sum over months of battles_m * share_m / sum of battles_m, where
      share_m = that value's count / the category's total count for that row in month m (0 if absent).
  write(table, path) gzip JSON; load(path) -> table.
  check(table, stats_dir) -> {"entries_checked", "mismatches": [str]}: recomputes every row from the raw
      chaos files and compares every value and weight (abs. tolerance 1e-9) and every source checksum.
"""
from __future__ import annotations

import json

import pytest

from . import synthetic_stats as S


def _table(tmp_path):
    from vespasian.pool import rule_b, table

    stats = tmp_path / "stats"
    sp = S.write(stats)
    entries = rule_b.build(stats, sp, fmt=S.FMT, months=S.MONTHS, cutoff=S.CUTOFF, n=7)
    return table.build(stats, entries, sp, fmt=S.FMT, months=S.MONTHS, cutoff=S.CUTOFF), stats


def test_table_contents(tmp_path):
    t, _ = _table(tmp_path)
    assert set(t["entries"]) == set(S.EXPECTED_ORDER) | {"Alpha-Mega"}
    assert len(t["source"]) == 2 * len(S.MONTHS)  # summary + chaos per month
    row = t["entries"]["Eps"]
    for cat in ("spreads", "moves", "items", "abilities", "teammates"):
        assert row[cat], cat
    # moves for Eps: month 1 {protect 4, tackle 1, '' 0.5}, month 2 {protect 4, tackle 2, '' 0.5}; battles 1000/3000
    assert row["moves"]["protect"] == pytest.approx((1000 * 4 / 5.5 + 3000 * 4 / 6.5) / 4000)
    assert row["moves"]["tackle"] == pytest.approx((1000 * 1 / 5.5 + 3000 * 2 / 6.5) / 4000)


def test_write_load_check_and_planted_fault(tmp_path):
    from vespasian.pool import table

    t, stats = _table(tmp_path)
    p = tmp_path / "stats-table.json.gz"
    table.write(t, p)
    t2 = table.load(p)
    assert json.dumps(t2, sort_keys=True) == json.dumps(t, sort_keys=True)
    ok = table.check(t2, stats)
    assert ok["entries_checked"] == len(t["entries"]) and ok["mismatches"] == []
    t2["entries"]["Beta"]["items"]["leftovers"] += 0.01
    assert table.check(t2, stats)["mismatches"]
    t3 = table.load(p)
    del t3["entries"]["Gamma"]["moves"]["tackle"]
    assert table.check(t3, stats)["mismatches"]
