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


def unstamped(settings: dict) -> dict:
    """A copy of a model's settings with every hash `stamp` and `--pin-opponent` fill in back at null, as a new model starts."""
    return {k: unstamped(v) if isinstance(v, dict) else None if k.endswith("_sha256") else v for k, v in settings.items()}
