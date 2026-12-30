"""The Hugging Face files of a release, made from the training run and the bot's saved games.

    python tools/release/package.py --release MD-V2 [--model latest|N] [--games showdown-live/games]
                                    [--name vespasian-md] [--out .cache/release/<name>]
        --release: a name of showdown-live/models.json, which says where its training run is.
        writes <name>.safetensors (vespasian/league/export.py); config.json, which names it and its checksum (what
        `showdown-live play` downloads by, and what Hugging Face counts downloads by); and README.md, the model card:
        docs/release/model-card.md with every {{BLANK}} filled in. Prints JSON {"folder", "iteration", "file", "sha256", "highest_elo"}.
        Reads the run and the games only; refuses a folder that already exists, and leaves none behind when something is missing.

    fill(template, values) -> text      ReleaseError when a blank has no value or a value has no blank
    results(run_dir, version, weights_sha256) -> dict      from league.json: the promotion's own self-test, moves chosen
        as in training
    showdown(games_dir, release) -> dict      the highest rating after a rated best-of-one game that this release played with
        look-ahead, games from while it was still training included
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
sys.path.insert(0, str(ROOT))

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
    y = row["yardstick_detail"]["maxdamage"]
    return {"MAXDAMAGE_GAMES": f"{y['games']:,}", "MAXDAMAGE_RATE": f"{100 * y['rate']:.1f}%", "MAXDAMAGE_VALUE": f"{100 * y['rate']:.1f}"}


def showdown(games_dir, release: str) -> dict:
    file = Path(games_dir) / "ladder.jsonl"
    rows = [json.loads(x) for x in file.read_text().splitlines() if x.strip()] if file.is_file() else []
    after = [x["rating_after"] for x in rows if not x["set"] and x["rating_after"] is not None
             and (x.get("model") or "").startswith(release + " ") and "+la" in (x.get("model_sha") or "")]
    if not after:
        raise ReleaseError(f"{games_dir} has no rated games of {release} with look-ahead")
    return {"SHOWDOWN_PEAK": max(after)}


def package(release: str, model, run_dir, games_dir, name: str, out) -> dict:
    from vespasian.league import export, sources, versions

    out = Path(out)
    if out.exists():
        raise ReleaseError(f"{out} already exists: move it away first")
    src = sources.load(model, run_dir)[1]["file"]
    if src is None:
        raise ReleaseError(f"{model} is not a stored version")
    meta = versions.read_meta(src)
    sha, n = meta["weights_sha256"], int(meta["version"])
    values = {"NAME": name, **results(run_dir, n, sha), **showdown(games_dir, release)}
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
            "highest_elo": values["SHOWDOWN_PEAK"]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--release", required=True, help="the release's name in showdown-live/models.json, such as MD-V2")
    ap.add_argument("--model", default="latest", help="latest (default: the best of the run) or a stored version number")
    ap.add_argument("--games", default=str(ROOT / "showdown-live" / "games"), help="the bot's saved games")
    ap.add_argument("--name", default="vespasian-md", help="the release's file name")
    ap.add_argument("--out", default=None, help="the folder to make (default .cache/release/<name>)")
    a = ap.parse_args(argv)
    try:
        run = ROOT / json.loads((ROOT / "showdown-live" / "models.json").read_text())[a.release]
        d = package(a.release, a.model, run, a.games, a.name, a.out or ROOT / ".cache" / "release" / a.name)
    except (ValueError, OSError, KeyError) as e:
        print(f"not made: {e}", file=sys.stderr)
        return 2
    print(json.dumps(d, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
