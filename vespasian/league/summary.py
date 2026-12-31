"""Check 6.7 (summary part): the plateau summary and its required contents [A9, C23].

When the run stops on the plateau rule it writes plateau-summary.json (and a readable plateau-summary.md beside it).
Required, and checked by `missing()` (which names each item that is absent or incomplete):
  reason                            why the run stopped
  versions_with_ratings             every promoted version with its rating [C23]
  yardstick_table                   each version's results against the random and max-damage bots
  last_12_gate_results_with_rule    the last 12 gate checks, each with the rule it failed (None if promoted)
When known, the plan's agreed defaults are included too: days run, games played, speed, disk used, a round-robin of
versions, the commands to resume or continue, and suggested next steps. An MD V2 run adds "sheets": each version's yardstick rates
with open and closed sheets and, for teams of a pack, with common and rare teams.
"""
from __future__ import annotations

import json
import math
import numbers
import os
import tempfile
from pathlib import Path

from vespasian.league.names import ITERATIONS, VERSIONS
from vespasian.verify.thresholds6 import THRESHOLDS as _T

REQUIRED = tuple(_T["6.7"]["summary_items"])
LAST = _T["6.7"]["plateau"]          # 12
OPTIONAL = ("days", "games", "speed", "disk_bytes", "round_robin", "commands", "next_steps", "sheets")
JSON_NAME = "plateau-summary.json"
MD_NAME = "plateau-summary.md"


def _rating(x):
    return None if x is None else float(x)


def build(info: dict) -> dict:
    """{"json": the summary, "markdown": the same for reading}. Items missing from `info` are left out (and so named
    by `missing`)."""
    doc: dict = {}
    if info.get("reason"):
        doc["reason"] = str(info["reason"])
    if "versions" in info:
        doc["versions_with_ratings"] = [dict(v, rating=_rating(v.get("rating"))) if "rating" in v else dict(v)
                                        for v in info["versions"]]
    if "yardsticks" in info:
        doc["yardstick_table"] = [dict(y) for y in info["yardsticks"]]
    if "gate_results" in info:
        results = list(info["gate_results"])
        doc["gate_checks_total"] = len(results)
        doc["last_12_gate_results_with_rule"] = [dict(g) for g in results[-LAST:]]
    if info.get("names"):
        doc["names"] = str(info["names"])            # what the run calls them: "iteration", or "version" in older runs
    for k in OPTIONAL:
        if k in info:
            doc[k] = json.loads(json.dumps(info[k]))
    doc = json.loads(json.dumps(doc))
    return {"json": doc, "markdown": _markdown(doc)}


def _fmt(x, pct=False):
    if x is None:
        return "-"
    if pct and isinstance(x, numbers.Real):
        return f"{100 * x:.1f}%"
    if isinstance(x, float):
        return f"{x:.1f}"
    return str(x)


def _markdown(doc: dict) -> str:
    names = ITERATIONS if doc.get("names") == ITERATIONS.word else VERSIONS
    word = names.word.capitalize()
    out = ["# Plateau summary", ""]
    out += [f"**Why the run stopped:** {doc.get('reason', '(missing)')}", ""]
    facts = [("Days run", doc.get("days")), ("Games played", doc.get("games")),
             ("Speed (average games learned per second)", doc.get("speed")), ("Disk used (bytes)", doc.get("disk_bytes"))]
    facts = [(k, v) for k, v in facts if v is not None]
    if facts:
        out += [f"- {k}: {_fmt(v)}" for k, v in facts] + [""]
    out += [f"## {word}s and ratings", "", f"| {word} | Rating | Promoted at check |", "|---|---|---|"]
    for v in doc.get("versions_with_ratings", []):
        out.append(f"| {names.letter}{v.get('version')} | {_fmt(v.get('rating'))} | {_fmt(v.get('promoted_at_check'))} |")
    out += ["", "## Yardsticks (win rate)", "", f"| {word} | Random | Max-damage |", "|---|---|---|"]
    for y in doc.get("yardstick_table", []):
        out.append(f"| {names.letter}{y.get('version')} | {_fmt(y.get('random'), True)} | {_fmt(y.get('maxdamage'), True)} |")
    if doc.get("sheets"):
        out += ["", "## Yardsticks by sheets and teams (win rate)", "",
                f"| {word} | Bot | Open sheets | Closed sheets | Common teams | Rare teams |", "|---|---|---|---|---|---|"]
        for v in doc["sheets"]:
            for bot in ("random", "maxdamage"):
                r = v.get(bot) or {}
                out.append(f"| {names.letter}{v['version']} | {bot} | " + " | ".join(
                    _fmt(r.get(k), True) for k in ("open", "closed", "common", "rare")) + " |")
    out += ["", f"## Last {LAST} gate checks", "", "| Check | Promoted | Score vs best | Failed rule |",
            "|---|---|---|---|"]
    for g in doc.get("last_12_gate_results_with_rule", []):
        out.append(f"| {g.get('check')} | {'yes' if g.get('promoted') else 'no'} | {_fmt(g.get('best_rate'), True)} "
                   f"| {g.get('failed_rule') or '-'} |")
    if doc.get("commands"):
        out += ["", "## Commands", ""] + [f"- {k}: `{v}`" for k, v in doc["commands"].items()]
    if doc.get("next_steps"):
        out += ["", "## Suggested next steps", ""] + [f"- {s}" for s in doc["next_steps"]]
    return "\n".join(out) + "\n"


def _atomic_write(path: Path, text: str) -> None:
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise


def write(dir, info: dict) -> Path:
    """Write plateau-summary.json and plateau-summary.md into `dir`; return the json's path. Always writes what it
    has (a halted run never loses its summary); `missing()` is the check that it is complete."""
    d = Path(dir)
    d.mkdir(parents=True, exist_ok=True)
    doc = build(info)
    _atomic_write(d / MD_NAME, doc["markdown"])
    p = d / JSON_NAME
    _atomic_write(p, json.dumps(doc["json"], indent=1, sort_keys=True) + "\n")
    return p


def _finite_number(x) -> bool:
    return isinstance(x, numbers.Real) and not isinstance(x, bool) and math.isfinite(x)


def missing(doc: dict) -> list:
    """The REQUIRED items a summary (its json) lacks or holds incompletely; [] when complete."""
    out = []
    if not (isinstance(doc.get("reason"), str) and doc["reason"].strip()):
        out.append("reason")
    vs = doc.get("versions_with_ratings")
    if not (isinstance(vs, list) and vs and all(isinstance(v, dict) and "version" in v and _finite_number(
            v.get("rating")) for v in vs)):
        out.append("versions_with_ratings")
    ys = doc.get("yardstick_table")
    if not (isinstance(ys, list) and ys and all(isinstance(y, dict) and "version" in y and _finite_number(
            y.get("random")) and _finite_number(y.get("maxdamage")) for y in ys)):
        out.append("yardstick_table")
    gs = doc.get("last_12_gate_results_with_rule")
    total = doc.get("gate_checks_total", LAST)
    want = min(LAST, total) if isinstance(total, int) and not isinstance(total, bool) and total >= 0 else LAST
    if not (isinstance(gs, list) and len(gs) == want and all(
            isinstance(g, dict) and "check" in g and "failed_rule" in g and "promoted" in g for g in gs)):
        out.append("last_12_gate_results_with_rule")
    return [k for k in REQUIRED if k in out]
