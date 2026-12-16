"""The dictionary (4.21): an ID for every Champions Pokemon form, move, item, ability and type.

    load(data_dir=None) -> Dictionary    checks data/dictionary.json against data/dictionary.json.sha256

Dictionary:
    id(category, key)      the ID; cosmetic forms resolve to their base; an unknown key gives 1
    capacity(category)     size of the encoder's embedding table for the category
    entries(category)      the entries (each has "n", "key", the properties; moves, items and abilities also "desc")
    regulation_id(fmt)     the regulation marker; any format but the training format raises
    mechanic_id(name)      the mechanic field: 0 for None, the ID of "mega"; any other value raises
    reserved               {"none": 0, "unknown": 1, "hidden": 2}

The file is built by engine/tools/dict_build.js; layout in docs/verification/phase-4-early.md section 2.
Nothing here reads anything but the two files.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parents[2] / "data"
CATEGORIES = ("species", "moves", "items", "abilities", "types", "regulation", "mechanic")
UNKNOWN = 1


class DictionaryError(ValueError):
    pass


def read_checked(data_dir: Path, name: str) -> bytes:
    """Bytes of data_dir/name, after checking them against data_dir/name.sha256."""
    body = (data_dir / name).read_bytes()
    try:
        line = (data_dir / (name + ".sha256")).read_text()
    except FileNotFoundError as e:
        raise DictionaryError(f"{name}: checksum file missing") from e
    want, _, fname = line.strip().partition("  ")
    if fname != name or hashlib.sha256(body).hexdigest() != want:
        raise DictionaryError(f"{name}: checksum does not match")
    return body


class Dictionary:
    def __init__(self, raw: dict, sha256: str):
        self.raw = raw
        self.sha256 = sha256
        self.reserved = dict(raw["reserved"])
        self.dictionary_version = raw["dictionary_version"]
        self.layout_version = raw["layout_version"]
        self._ids: dict[str, dict[str, int]] = {}
        for cat in CATEGORIES:
            c = raw["categories"][cat]
            ids = {e["key"]: e["n"] for e in c["entries"]}
            for alias, base in c.get("aliases", {}).items():
                ids[alias] = ids[base]
            self._ids[cat] = ids

    def id(self, category: str, key: str) -> int:
        return self._ids[category].get(key, UNKNOWN)

    def capacity(self, category: str) -> int:
        return self.raw["categories"][category]["capacity"]

    def entries(self, category: str) -> list[dict]:
        return self.raw["categories"][category]["entries"]

    def regulation_id(self, fmt: str) -> int:
        ids = self._ids["regulation"]
        if fmt not in ids:
            raise DictionaryError(f"regulation marker: {fmt!r} is not the training format {sorted(ids)}")
        return ids[fmt]

    def mechanic_id(self, name: str | None) -> int:
        if name is None:
            return self.reserved["none"]
        ids = self._ids["mechanic"]
        if name not in ids:
            raise DictionaryError(f"mechanic {name!r} is not live (only {sorted(ids)})")
        return ids[name]


def load(data_dir: Path | str | None = None) -> Dictionary:
    d = Path(data_dir) if data_dir is not None else DATA_DIR
    body = read_checked(d, "dictionary.json")
    raw = json.loads(body)
    if raw.get("kind") != "vespasian-dictionary":
        raise DictionaryError("not a dictionary file")
    return Dictionary(raw, hashlib.sha256(body).hexdigest())


def compose_text(entry: dict) -> str:
    """The exact text embedded for a move, item or ability (4.23): its description; a Mega Stone's text also
    names each form it gives, with that form's types, ability and base stats."""
    text = entry["desc"]
    for f in entry.get("mega_forms") or []:
        s = f["baseStats"]
        text += (f" Mega Evolves {f['from']} into {f['species']}: {'/'.join(f['types'])} type, ability {f['ability']}, "
                 f"base stats {s['hp']}/{s['atk']}/{s['def']}/{s['spa']}/{s['spd']}/{s['spe']}.")
    return text
