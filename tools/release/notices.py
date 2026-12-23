"""THIRD_PARTY_NOTICES.md: every package in the four lock files that is installed here, with its version and licence.

    python tools/release/notices.py            rewrite the file (needs the packages installed: vespasian.ops.bootstrap)
    python tools/release/notices.py --check    exit 1 if a Rust or Node package in a lock file is missing from it

The Python table names the direct dependencies only: what PyTorch brings along differs between systems.
"""
from __future__ import annotations

import importlib.metadata as md
import json
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "THIRD_PARTY_NOTICES.md"
PYTHON = ("torch", "numpy", "pytest")
HEAD = """# Third-party notices

Vespasian's own code is under the [MIT licence](LICENSE). It builds on the work below, which keeps its own licences.

## Material that is part of this repository

| What | Where | Terms |
| --- | --- | --- |
| [Pokémon Showdown](https://github.com/smogon/pokemon-showdown), the simulator | The Rust damage calculator (`calc/`) is a port of its code. The tables in `calc/data/` and `data/dictionary.json` are made from its data. | MIT, copyright (c) 2011-2026 Guangcong Luo and other contributors. The full notice is in [LICENSE](LICENSE). |
| [Smogon usage statistics](https://www.smogon.com/stats/), September to November 2026 | `data/stats-table.json.gz`, `data/bucket-table.json.gz` | Compiled by Smogon from games on Pokémon Showdown. We found no licence statement for them, and use them with credit. |
| [Qwen3-Embedding-8B](https://huggingface.co/Qwen/Qwen3-Embedding-8B) | `data/desc-vectors.npy` is this model's output for Showdown's text descriptions. The model itself is not included. | Apache 2.0 |

## Downloaded at setup, not part of this repository

[Pokémon Showdown's web client](https://github.com/smogon/pokemon-showdown-client) is under the **AGPLv3**. Setup downloads
it to your computer for local play. If you publish a changed copy, or let others use one over a network, its licence asks you to share your source.

Pokémon and all related names are trademarks of Nintendo, Creatures Inc. and GAME FREAK inc. This is an unofficial fan
project. It is not affiliated with or endorsed by them, Smogon or Pokémon Showdown.
"""


def node_locked() -> set:
    text = (ROOT / "pnpm-lock.yaml").read_text()
    block = text.split("\npackages:\n", 1)[1].split("\nsnapshots:\n", 1)[0]
    keys = re.findall(r"^  '?((?:@[^/\s]+/)?[^@\s']+)@([^\s']+?)'?:$", block, re.M)
    return {(n, "pinned commit" if v.startswith("https:") else v) for n, v in keys}


def rust_locked() -> set:
    out = set()
    for ws in ("calc", "encoder"):
        for p in tomllib.loads((ROOT / ws / "Cargo.lock").read_text())["package"]:
            if "source" in p:
                out.add((p["name"], p["version"]))
    return out


def node_licences() -> dict:
    out = {}
    for f in (ROOT / "node_modules" / ".pnpm").glob("*/node_modules/**/package.json"):
        rel = f.relative_to(ROOT / "node_modules" / ".pnpm").parts[2:-1]
        if len(rel) != (2 if rel[0].startswith("@") else 1):
            continue
        d = json.loads(f.read_text())
        lic = d.get("license") or d.get("licenses") or "not stated"
        if isinstance(lic, list):
            lic = " OR ".join(x["type"] if isinstance(x, dict) else str(x) for x in lic)
        out[d["name"]] = lic["type"] if isinstance(lic, dict) else lic
    return out


def rust_licences() -> dict:
    out = {}
    for f in (ROOT / ".cache" / "cargo" / "registry" / "src").glob("*/*/Cargo.toml"):
        p = tomllib.loads(f.read_text())["package"]
        out[(p["name"], p["version"])] = p.get("license") or "see its licence file"
    return out


def table(title: str, rows) -> str:
    lines = [f"\n## {title}\n", "| Package | Version | Licence |", "| --- | --- | --- |"]
    return "\n".join(lines + [f"| {n} | {v} | {lic} |" for n, v, lic in sorted(rows)]) + "\n"


def build() -> str:
    nl, rl = node_licences(), rust_licences()
    other = "not installed here (another system's build)"
    py = []
    for n in PYTHON:
        m = md.metadata(n)
        lic = m.get("License-Expression") or (m.get("License") or "see the package").splitlines()[0]
        py.append((n, m["Version"].split("+")[0], lic))
    return (HEAD + table("Python packages (direct)", py)
            + table("Rust packages", [(n, v, rl.get((n, v), other)) for n, v in rust_locked()])
            + table("Node packages", [(n, v, nl.get(n, other)) for n, v in node_locked()]))


def missing(text: str) -> list:
    return sorted(f"{n} {v}" for n, v in rust_locked() | node_locked() if f"| {n} | {v} |" not in text)


def main(argv=None) -> int:
    if "--check" in (sys.argv[1:] if argv is None else argv):
        gone = missing(OUT.read_text() if OUT.is_file() else "")
        for x in gone:
            print(f"missing from {OUT.name}: {x}")
        return 1 if gone else 0
    OUT.write_text(build())
    return 0


if __name__ == "__main__":
    sys.exit(main())
