"""Check 1.9 (a-d) on synthetic files, plus the readers for Phase 0's frozen list and checksums.

Contracts:
  vespasian/pool/frozen.py  frozen_pool(path=docs/phase-0-decision-report.md) -> list of
      {"rank", "entry", "usage", "team_appearances", "folded": [names]} (the B4 table, 100 rows).
  vespasian/pool/stats.py   expected_checksums(path=docs/verification/phase-0.md) -> {relpath: (sha256, size)}
      (the appendix, 280 files); verify(stats_dir, expected) -> {"ok": int, "mismatched": [relpath], "missing": [relpath]};
      download(dest, expected) fetches from https://www.smogon.com/stats/<relpath> (pre-approved; formal run only).
  vespasian/pool/rule_a.py and rule_b.py, written separately (neither is tools/phase0/c13_pool.py):
      build(stats_dir, species, *, fmt, months, battles_from_files=True, cutoff=1500, latest=months[-1], n=100)
      -> list of {"rank", "entry", "usage", "team_appearances", "members": [stats names]}
      rule A reads the usage summary tables; rule B reads the detailed "chaos" files.
  vespasian/pool/check.py   check_rule(entries, species, *, n=100, floor=2000) -> {"entries", "megas",
      "cosmetic", "separate_forms_ok", "floor_ok", "problems": [str]}.
  vespasian/pool/forms.py   species_data(names, formatid) -> {name: record} via engine/tools/species_forms.js.
"""
from __future__ import annotations

import hashlib

import pytest

from . import synthetic_stats as S


def _build(mod, tmp_path, n=7):
    sp = S.write(tmp_path)
    return mod.build(tmp_path, sp, fmt=S.FMT, months=S.MONTHS, cutoff=S.CUTOFF, n=n), sp


@pytest.mark.parametrize("rule", ["rule_a", "rule_b"])
def test_rule_folds_and_ranks(rule, tmp_path):
    import importlib

    mod = importlib.import_module(f"vespasian.pool.{rule}")
    entries, _ = _build(mod, tmp_path)
    assert [e["entry"] for e in entries] == S.EXPECTED_ORDER
    assert [e["rank"] for e in entries] == list(range(1, 8))
    for name, members in S.EXPECTED_MEMBERS.items():
        e = next(x for x in entries if x["entry"] == name)
        assert set(e["members"]) == members
    for e in entries:
        assert e["team_appearances"] == S.EXPECTED_TEAMS[e["entry"]]
    assert entries[0]["usage"] == pytest.approx(37.75)


def test_two_rules_agree_and_are_separate_code(tmp_path, root):
    from vespasian.pool import rule_a, rule_b

    a, _ = _build(rule_a, tmp_path)
    b = rule_b.build(tmp_path, S.species(), fmt=S.FMT, months=S.MONTHS, cutoff=S.CUTOFF, n=7)
    assert [(e["entry"], e["team_appearances"]) for e in a] == [(e["entry"], e["team_appearances"]) for e in b]
    src_a = (root / "vespasian/pool/rule_a.py").read_text()
    src_b = (root / "vespasian/pool/rule_b.py").read_text()
    for src in (src_a, src_b):
        assert "c13_pool" not in src and "tools.phase0" not in src and "tools/phase0" not in src
    assert "rule_b" not in src_a and "rule_a" not in src_b, "independent scripts do not import each other"


def test_check_rule_passes_and_catches_planted_faults(tmp_path):
    from vespasian.pool import rule_a
    from vespasian.pool.check import check_rule

    entries, sp = _build(rule_a, tmp_path)
    ok = check_rule(entries, sp, n=7, floor=30)
    assert ok["entries"] == 7 and ok["megas"] == 0 and ok["cosmetic"] == 0
    assert ok["separate_forms_ok"] and ok["floor_ok"] and ok["problems"] == []
    bad = [dict(e) for e in entries]
    bad[0] = {**bad[0], "entry": "Alpha-Mega"}
    assert check_rule(bad, sp, n=7, floor=30)["megas"] == 1
    bad2 = [dict(e) for e in entries] + [{"rank": 8, "entry": "Beta-F", "usage": 0.1, "team_appearances": 99, "members": ["Beta-F"]}]
    assert check_rule(bad2, sp, n=8, floor=30)["cosmetic"] == 1
    assert check_rule(entries, sp, n=7, floor=31)["floor_ok"] is False


def test_frozen_pool_reader(root):
    from vespasian.pool.frozen import frozen_pool

    pool = frozen_pool()
    assert len(pool) == 100
    assert [p["rank"] for p in pool] == list(range(1, 101))
    assert pool[0]["entry"] == "Rillaboom"
    assert pool[99]["entry"] == "Toxtricity" and pool[99]["team_appearances"] == 14_521
    g = next(p for p in pool if p["entry"] == "Garchomp")
    assert set(g["folded"]) == {"Garchomp-Mega-Z", "Garchomp-Mega"}


def test_checksum_list_and_verify(tmp_path):
    from vespasian.pool.stats import expected_checksums, verify

    exp = expected_checksums()
    assert len(exp) == 280
    assert all(len(sha) == 64 and size > 0 for sha, size in exp.values())
    # verify against two synthetic files
    (tmp_path / "m").mkdir()
    good = tmp_path / "m" / "a.txt"
    good.write_bytes(b"hello")
    bad = tmp_path / "m" / "b.txt"
    bad.write_bytes(b"tampered")
    mine = {
        "m/a.txt": (hashlib.sha256(b"hello").hexdigest(), 5),
        "m/b.txt": (hashlib.sha256(b"original").hexdigest(), 8),
        "m/c.txt": ("0" * 64, 1),
    }
    r = verify(tmp_path, mine)
    assert r["ok"] == 1 and r["mismatched"] == ["m/b.txt"] and r["missing"] == ["m/c.txt"]


def test_species_forms_from_showdown():
    from vespasian.pool.forms import species_data

    d = species_data(["Charizard-Mega-Y", "Indeedee-F", "Meowstic-F", "Rotom-Wash"], "gen9championsvgc2026regmd")
    assert d["Charizard-Mega-Y"]["isMega"] is True
    assert d["Charizard-Mega-Y"]["megaFrom"]["name"] == "Charizard"
    assert d["Indeedee-F"]["baseStats"] != d["Indeedee-F"]["base"]["baseStats"]
    assert d["Rotom-Wash"]["types"] != d["Rotom-Wash"]["base"]["types"]
