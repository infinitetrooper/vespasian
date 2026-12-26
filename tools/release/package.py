"""The Hugging Face files of a release, made from the training run and the bot's saved games.

    python tools/release/package.py [--model latest|N] [--run runs/final] [--games showdown-live/games]
                                    [--name vespasian-md] [--out .cache/release/<name>]
        writes <name>.safetensors (vespasian/league/export.py); config.json, which names it and its checksum (what
        `showdown-live play` downloads by, and what Hugging Face counts downloads by); and README.md, the model card:
        docs/release/model-card.md with every {{BLANK}} filled in. Prints JSON {"folder", "iteration", "file", "sha256", "games"}. Reads the run and
        the games only; refuses a folder that already exists, and leaves none behind when something is missing.

    fill(template, values) -> text      ReleaseError when a blank has no value or a value has no blank
    results(run_dir, version, weights_sha256) -> dict      from league.json: the promotion's own self-test, moves chosen
        as in training
    showdown(games_dir, weights_sha256, look_ahead=False) -> dict      rated best-of-one games of exactly these weights (a saved
        game holds the first 12 digits of their hash): the highest rating after a game, the last one, and the records. Games
        with look-ahead carry a longer mark (HASH+la1) and are counted apart
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "showdown-live")]

CARD = ROOT / "docs" / "release" / "model-card.md"
BLANK = re.compile(r"\{\{([A-Z0-9_]+)\}\}")


class ReleaseError(ValueError):
    """Something the release needs is missing."""


def fill(template: str, values: dict) -> str:
    want = set(BLANK.findall(template))
    if want != set(values):
        raise ReleaseError(f"the model card's blanks and the values differ: {sorted(want ^ set(values))}")
    return BLANK.sub(lambda m: str(values[m[1]]), template)


def results(run_dir, version: int, weights_sha256: str) -> dict:
    d = json.loads((Path(run_dir) / "league.json").read_text())
    row = next((r for r in d["records"] if r["version"] == version), None)
    if row is None:
        raise ReleaseError(f"league.json has no record of version {version}")
    if row["weights_sha256"] != weights_sha256:
        raise ReleaseError(f"version {version}: the stored weights are not the ones league.json tested")
    out = {}
    for bot in ("random", "maxdamage"):
        y = row["yardstick_detail"][bot]
        out[f"{bot.upper()}_GAMES"], out[f"{bot.upper()}_RATE"] = f"{y['games']:,}", f"{100 * y['rate']:.1f}% won"
        out[f"{bot.upper()}_VALUE"] = f"{100 * y['rate']:.1f}"
    return out


def showdown(games_dir, weights_sha256: str, look_ahead: bool = False) -> dict:
    from showdown_live.results import ladder_summary

    mark = weights_sha256[:12]
    mine = (lambda x: (x.get("model_sha") or "").startswith(mark + "+la")) if look_ahead else (lambda x: x.get("model_sha") == mark)
    s = ladder_summary(games_dir, mine)["bo1"]
    kinds = ("open", "closed", "forfeits")
    if s["last_rating"] is None or not (s["open"]["games"] and s["closed"]["games"]):
        raise ReleaseError(f"{games_dir} has no rated games of this model with open and with closed sheets"
                           + (", with look-ahead" if look_ahead else ""))
    rows = [json.loads(x) for x in (Path(games_dir) / "ladder.jsonl").read_text().splitlines() if x.strip()]
    say = lambda g: f"{g['won']:,} won, {g['lost']:,} lost" + (f", {g['tied']:,} drawn" if g["tied"] else "")
    best = max((x for x in rows if not x["set"] and mine(x) and x["rating_after"] is not None), key=lambda x: x["rating_after"])
    total = {k: sum(s[kind][k] for kind in kinds) for k in ("games", "won", "lost", "tied")}
    out = {"RATING": s["last_rating"], "ALL": f"{total['games']:,}: {say(total)}",
           "PEAK": best["rating_after"]}
    out |= {k.upper(): say(s[k]) for k in kinds}
    if look_ahead:
        out["PEAK_SHEETS"] = best["sheets"]         # look-ahead works with open sheets only, so the page says which it was
    return {("LOOKAHEAD_" if look_ahead else "SHOWDOWN_") + k: v for k, v in out.items()}


def package(model, run_dir, games_dir, name: str, out) -> dict:
    from vespasian.league import export, sources, versions

    out = Path(out)
    if out.exists():
        raise ReleaseError(f"{out} already exists: move it away first")
    src = sources.load(model, run_dir)[1]["file"]
    if src is None:
        raise ReleaseError(f"{model} is not a stored version")
    meta = versions.read_meta(src)
    sha, n = meta["weights_sha256"], int(meta["version"])
    values = {"NAME": name, **results(run_dir, n, sha), **showdown(games_dir, sha),
              **showdown(games_dir, sha, look_ahead=True)}
    out.mkdir(parents=True)
    try:
        file = out / f"{name}.safetensors"
        export.export_version(src, file)
        weights = export.load_model_file(file)[0].parameters()
        values["PARAMETERS"] = f"{sum(p.numel() for p in weights) / 1e6:.1f}"
        values["SIZE"] = max(1, round(file.stat().st_size / 1e6))
        values["SHA256"] = hashlib.sha256(file.read_bytes()).hexdigest()
        (out / "config.json").write_text(json.dumps({
            "file": file.name, "sha256": values["SHA256"], "name": name, "library_name": "vespasian",
            "format": export.FORMAT}, indent=1) + "\n")
        (out / "README.md").write_text(fill(CARD.read_text(), values))
    except BaseException:
        shutil.rmtree(out)
        raise
    return {"folder": str(out), "iteration": n, "file": file.name, "sha256": values["SHA256"],
            "games": {k: v for k, v in values.items() if k.startswith(("SHOWDOWN", "LOOKAHEAD"))}}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--model", default="latest", help="latest (default: the best of the run) or a stored version number")
    ap.add_argument("--run", default=str(ROOT / "runs" / "final"), help="the training run's folder")
    ap.add_argument("--games", default=str(ROOT / "showdown-live" / "games"), help="the bot's saved games")
    ap.add_argument("--name", default="vespasian-md", help="the release's file name")
    ap.add_argument("--out", default=None, help="the folder to make (default .cache/release/<name>)")
    a = ap.parse_args(argv)
    try:
        d = package(a.model, a.run, a.games, a.name, a.out or ROOT / ".cache" / "release" / a.name)
    except (ValueError, OSError, KeyError) as e:
        print(f"not made: {e}", file=sys.stderr)
        return 2
    print(json.dumps(d, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
