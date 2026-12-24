"""Every Pokemon, Mega Evolution, move, item and ability of the legal list has a dictionary ID of its own (docs/v2-plan.md,
W1): the model can tell any two of them apart, and none is read as "unknown" (1), "none" (0) or "hidden" (2)."""
import json
import subprocess

import pytest

from vespasian import dictionary
from vespasian.teambuilder import universe


@pytest.fixture(scope="module")
def legal(tmp_path_factory):
    return universe.load(universe.build(tmp_path_factory.mktemp("universe") / "universe.json"))


MEGAS = """const {Dex} = require('pokemon-showdown'); const d = Dex.mod('champions'), out = [];
for (const s of JSON.parse(process.argv[1])) out.push(...Object.values(d.items.get(s).megaStone).map(n => d.species.get(n))
  .map(m => [m.id, d.abilities.get(m.abilities[0]).id]));
console.log(JSON.stringify(out));"""


@pytest.fixture(scope="module")
def names(legal):
    species, stones = legal.data["species"], legal.data["stones"]
    megas = json.loads(subprocess.run(["node", "-e", MEGAS, json.dumps(stones)], cwd=universe.ROOT, check=True,
                                      capture_output=True, text=True).stdout)
    assert len(megas) >= len(stones) > 80
    return {"species": sorted({s["id"] for s in species} | {m for m, _ in megas}),
            "moves": sorted({m for s in species for m in s["moves"]}),
            "items": sorted({*legal.data["items"], *stones}),
            "abilities": sorted({a for s in species for a in s["abilities"]} | {a for _, a in megas})}


@pytest.mark.parametrize("category, at_least", [("species", 370), ("moves", 500), ("items", 170), ("abilities", 200)])
def test_every_name_has_an_id_of_its_own(names, category, at_least):
    d = dictionary.load()
    ids = {k: d.id(category, k) for k in names[category]}
    assert len(ids) >= at_least
    assert [k for k, n in ids.items() if n in d.reserved.values()] == []
    shared = {n: [k for k in ids if ids[k] == n] for n in set(ids.values())}
    assert [v for v in shared.values() if len(v) > 1] == []
    assert max(ids.values()) < d.capacity(category)


def test_an_unknown_name_would_be_seen():
    assert dictionary.load().id("moves", "notamove") == dictionary.UNKNOWN
