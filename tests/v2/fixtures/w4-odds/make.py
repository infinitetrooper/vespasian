"""Makes the stand-in spread odds in this folder: python tests/v2/fixtures/w4-odds/make.py

For the tests of the pack team generator (W4) only, until the real odds (W5, `python -m vespasian.odds`) are merged. It
has the format of data/bucket-table.json.gz over the tiny pack: a row for every form, made of the spreads its train
teams run (sections top and mutant, by mix share x team weight), plus one general spread with 5% of the row, as the
real odds add to short rows. `megas` is left empty: the generator never asks for a Mega form.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT))

from vespasian.calc.buckets import make_buckets         # noqa: E402
from vespasian.teambuilder import pack                  # noqa: E402

MIX = {"top": 0.7, "mutant": 0.2}
GENERAL = "Jolly:2/32/0/0/0/32"
TINY = HERE.parent / "tiny-pack"


def table() -> dict:
    p = pack.load(TINY / "pack.json.gz")
    names = {s["id"]: s["name"] for s in json.loads((TINY / "universe.json").read_text())["species"]}
    rows: dict = defaultdict(lambda: defaultdict(float))
    for t in p["teams"]:
        if t["section"] in MIX and t["split"] == "train":
            for form, packed in zip(t["forms"], t["packed"].split("]"), strict=True):
                f = packed.split("|")
                spread = f"{f[5]}:" + "/".join(str(int(x or 0)) for x in f[6].split(","))
                rows[names[form]][spread] += MIX[t["section"]] * t["weight"]
    for row in rows.values():
        row[GENERAL] = sum(row.values()) * 0.05 / 0.95
    return {"stats_table_sha256": f"pack:{pack.sha256_of(TINY / 'pack.json.gz')}", "method": {"stand-in": "see make.py"},
            "pool": sorted(rows), "megas": {}, "rows": {n: make_buckets(dict(rows[n])) for n in sorted(rows)}}


if __name__ == "__main__":
    data = gzip.compress(json.dumps(table(), sort_keys=True, separators=(",", ":")).encode(), 9, mtime=0)
    (HERE / "buckets.json.gz").write_bytes(data)
    (HERE / "buckets.json.gz.sha256").write_text(f"{hashlib.sha256(data).hexdigest()}  buckets.json.gz\n")
    print(len(data))
