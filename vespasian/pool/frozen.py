"""Phase 0's frozen pool list, read from docs/phase-0-decision-report.md (check 1.9d).

    frozen_pool(path=docs/phase-0-decision-report.md) -> list of
        {"rank", "entry", "usage", "team_appearances", "folded": [names]}
    The table under "### The frozen pool list" in section B4 (100 rows, ranks 1-100 in order).
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REPORT = ROOT / "docs/phase-0-decision-report.md"
POOL_SIZE = 100


def frozen_pool(path: Path | str = REPORT) -> list[dict]:
    text = Path(path).read_text()
    i = text.find("### The frozen pool list")
    if i < 0:
        raise ValueError(f"{path}: no '### The frozen pool list' section")
    rows = []
    started = False
    for line in text[i:].splitlines()[1:]:
        s = line.strip()
        if not s.startswith("|"):
            if started:
                break
            continue
        started = True
        cells = [c.strip() for c in s.strip("|").split("|")]
        if cells[0] in ("rank",) or set(cells[0]) <= set("-: "):
            continue
        if len(cells) != 5:
            raise ValueError(f"{path}: pool row with {len(cells)} cells: {line!r}")
        rank, entry, usage, teams, folded = cells
        rows.append({
            "rank": int(rank), "entry": entry, "usage": float(usage),
            "team_appearances": int(teams.replace(",", "")),
            "folded": [] if folded in ("-", "") else [f.strip() for f in folded.split(",")],
        })
    if len(rows) != POOL_SIZE or [r["rank"] for r in rows] != list(range(1, POOL_SIZE + 1)):
        raise ValueError(f"{path}: frozen pool table has {len(rows)} rows, ranks not 1-{POOL_SIZE} in order")
    return rows
