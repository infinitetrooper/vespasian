"""Showdown's own form data for species names, through engine/tools/species_forms.js (checks 1.9b, 1.9c).

    species_data(names, formatid) -> {name: record}
        One record per name, the shape tools/phase0/c13_species.js wrote: name (Showdown's canonical
        name), exists, baseSpecies, forme, isMega, battleOnly, changesFrom, requiredItem, baseStats, types,
        gender, num; `megaFrom` (record of the forme a Mega evolves from) for Megas; `base` (record of the
        base species) and `isCosmeticOfBase` for every name.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "engine/tools/species_forms.js"


def species_data(names, formatid: str = "gen9championsvgc2026regmd", node: str = "node") -> dict:
    names = list(dict.fromkeys(names))
    p = subprocess.run([node, str(TOOL), formatid], input=json.dumps(names), capture_output=True,
                       text=True, cwd=ROOT, timeout=120)
    if p.returncode != 0:
        raise RuntimeError(f"species_forms.js failed ({p.returncode}): {p.stderr.strip()[-2000:]}")
    out = json.loads(p.stdout)
    if out.get("format") != formatid:
        raise RuntimeError(f"species_forms.js read format {out.get('format')!r}, asked for {formatid!r}")
    return out["species"]
