"""Stand-ins for a real pack, for the tests of what comes after it. A real run takes no pack that a stand-in judge rated, and
there is no other in the repository, so these tests write what a real pack would say of itself."""
from __future__ import annotations

import copy
import hashlib
from dataclasses import asdict
from pathlib import Path

from vespasian import models
from vespasian.teambuilder import pack as pk

JUDGE = "ab" * 32       # the weights of a judge that does not exist
V2 = models.ROOT / "models" / "md-v2.json"
# a search that V1 judges, at V2's sizes: the other form of the block. md-v2.json itself takes its teams from a file
SEARCH = {
    "judge": "md-v1", "judge_weights_sha256": None, "judge_pool": "default", "judge_sheets": "open", "uncounted": True,
    "seed": 1, "generations": 40, "niche_keep": 8, "niche_children": 32, "niche_screen": 4, "niche_pass": 8, "six_keep": 4,
    "pack": {"top": 500, "coverage": 8, "mutants": 16000, "legal": 8000, "heldout_share": 0.1, "form_cap": 0.5}}


def judged_v2() -> dict:
    """models/md-v2.json with teams from a search that V1 judges, which the settings of a later model may ask for, before the
    judge and the opponent are stamped: the tests have stand-ins for both. The packs of a search are drawn by the usual shares."""
    s = {**models.load(V2), "builder": copy.deepcopy(SEARCH)}
    s["teams"]["mix"] = dict(models.SHARES["mix"])
    s["benchmark"]["opponent_weights_sha256"] = None
    return s


def made_for(builder: dict, weights: str = JUDGE) -> dict:
    """The `judge` and `builder` of a pack that was made as the settings' builder block asks."""
    return {"judge": {"name": builder["judge"], "spec": "V9.pt", "weights_sha256": weights, "inputs": None, "stand_in": False},
            "builder": {"seed": builder["seed"], "generation": builder["generations"],
                        "settings": asdict(models.search_settings(builder)),
                        "pack": {**builder["pack"], "seed": builder["seed"], "test": False}}}


def gz(path: Path, data: dict) -> str:
    path.write_bytes(pk.to_bytes(data))
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_empty(settings: dict, **more) -> None:
    """A pack without teams and its odds, at the places the settings name: right in everything the settings are held against."""
    s = copy.deepcopy(settings)
    sha = gz(Path(s["teams"]["pack"]), {**made_for(s["builder"]), **more})
    mix = s["teams"]["mix"]
    gz(Path(s["odds"]["buckets"]), {"stats_table_sha256": f"pack:{sha}", "method": {"mix": mix}, "rows": {}})
    gz(Path(s["odds"]["sets"]), {"pack_sha256": sha, "mix": mix})


def as_if_real(source: Path, out: Path, builder: dict, weights: str = JUDGE) -> Path:
    """The teams of a test pack in a pack that says a real judge made it as `builder` asks."""
    pack = pk.load(source)
    made = made_for(builder, weights)
    pack["judge"], pack["builder"] = made["judge"], {**pack["builder"], **made["builder"]}
    return pk.write(pack, out, source.with_name("universe.json"))
