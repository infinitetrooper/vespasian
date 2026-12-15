"""4.21: the Python dictionary loader (checksum, reserved IDs, capacity, regulation, mechanic, pool coverage)."""
from __future__ import annotations

import gzip
import json
import re
import shutil
from pathlib import Path

import pytest

from vespasian import dictionary as dmod

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
CATS = ["species", "moves", "items", "abilities", "types"]


@pytest.fixture(scope="module")
def d():
    return dmod.load()


def test_checksum_file_matches_and_tamper_is_refused(tmp_path):
    dmod.load()  # the real one loads
    shutil.copy(DATA / "dictionary.json", tmp_path / "dictionary.json")
    shutil.copy(DATA / "dictionary.json.sha256", tmp_path / "dictionary.json.sha256")
    dmod.load(tmp_path)  # an exact copy loads
    p = tmp_path / "dictionary.json"
    assert '"dictionary_version":1' in p.read_text()
    p.write_text(p.read_text().replace('"dictionary_version":1', '"dictionary_version":2', 1))
    with pytest.raises(dmod.DictionaryError):
        dmod.load(tmp_path)


def test_missing_checksum_is_refused(tmp_path):
    shutil.copy(DATA / "dictionary.json", tmp_path / "dictionary.json")
    with pytest.raises(dmod.DictionaryError):
        dmod.load(tmp_path)


def test_reserved_ids(d):
    assert d.reserved == {"none": 0, "unknown": 1, "hidden": 2}
    for cat in CATS:
        assert d.id(cat, "no-such-key-xyz") == 1  # unknown
        assert min(e["n"] for e in d.entries(cat)) == 3


def test_live_ids_contiguous_unique_sorted(d):
    for cat in CATS:
        es = d.entries(cat)
        assert [e["n"] for e in es] == list(range(3, 3 + len(es)))
        keys = [e["key"] for e in es]
        assert keys == sorted(keys) and len(set(keys)) == len(keys)


def test_capacity_and_spare(d):
    for cat in CATS:
        cap = d.capacity(cat)
        assert cap % 64 == 0
        used = len(d.entries(cat))
        live = sum(1 for e in d.entries(cat) if not e.get("retired"))
        spare = cap - 3 - used
        assert spare / (live + spare) >= 0.20, (cat, spare, live)
    assert d.capacity("regulation") == 8 and d.capacity("mechanic") == 8
    assert d.capacity("species") == 512 and d.capacity("moves") == 704


def test_regulation_marker_reads_the_training_format(d):
    cfg = (ROOT / "engine/src/config.js").read_text()
    fmt = re.search(r"const FORMAT_ID = '([^']+)'", cfg).group(1)
    assert [e["key"] for e in d.entries("regulation")] == [fmt]
    assert d.regulation_id(fmt) == 3
    for other in ["gen9championsvgc2026regmc", "gen9vgc2026regf", "", "anything"]:
        with pytest.raises(dmod.DictionaryError):
            d.regulation_id(other)


def test_mechanic_field_only_mega(d):
    assert [e["key"] for e in d.entries("mechanic")] == ["mega"]
    assert d.mechanic_id("mega") == 3 and d.mechanic_id(None) == 0
    with pytest.raises(dmod.DictionaryError):
        d.mechanic_id("tera")


def test_pool_and_mega_rows_resolve(d):
    table = json.loads(gzip.open(DATA / "stats-table.json.gz", "rt").read())
    names = list(table["pool"]) + list(table["megas"])
    assert len(table["pool"]) == 100 and names
    for n in names:
        i = d.id("species", re.sub(r"[^a-z0-9]", "", n.lower()))  # Showdown's id rule
        assert i not in (0, 1, 2), n


def test_cosmetic_alias_resolves_to_base(d):
    assert d.id("species", "vivillonpolar") == d.id("species", "vivillon")
    assert d.id("species", "rotomwash") != d.id("species", "rotomheat")
