"""Phase 0 / investigation 0.2 (throwaway): download Smogon usage stats for Champions formats.

Downloads, for each of the last 3 full months (default 2026-09, 2026-10, 2026-11):
  - the usage table (<fmt>-<cutoff>.txt) for EVERY Champions format listed that month, at all four
    rating cutoffs (0, 1500, 1630, 1760) -- small files, used for battle counts;
  - for every Champions DOUBLES format (game type read from the pinned Showdown's format data in
    runs/phase-0/results/champions-formats.json; formats Showdown doesn't know are fetched too and
    classified later), the detailed per-Pokemon files: chaos/<fmt>-<cutoff>.json and
    moveset/<fmt>-<cutoff>.txt, plus leads/ and metagame/ at all four cutoffs.

Everything goes under runs/phase-0/usage/<month>/<kind>/. A manifest with URL, size and sha256 of
every file is written to runs/phase-0/usage/manifest.json.

Usage (from the project root):
    .venv/bin/python -I tools/phase0/fetch_usage_stats.py [months...]
"""

import hashlib
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "runs/phase-0/usage"
BASE = "https://www.smogon.com/stats"
CUTOFFS = ["0", "1500", "1630", "1760"]
UA = {"User-Agent": "phase0-usage-fetch/0.1 (python-urllib)"}


def get(url: str) -> bytes:
    for attempt in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=120) as r:
                return r.read()
        except Exception as e:  # network blip: retry with backoff
            if attempt == 3:
                raise
            print(f"  retry {url}: {e}", file=sys.stderr)
            time.sleep(2 * (attempt + 1))
    raise RuntimeError("unreachable")


def listing(url: str) -> list[str]:
    html = get(url).decode("utf-8", "replace")
    return re.findall(r'href="([^"/][^"]*)"', html)


def main(months: list[str]) -> None:
    fmts = json.loads((ROOT / "runs/phase-0/results/champions-formats.json").read_text())
    gametype = {f["id"]: f["gameType"] for f in fmts}
    manifest = {"base": BASE, "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "files": []}
    for month in months:
        top = listing(f"{BASE}/{month}/")
        champ = sorted({re.sub(r"-\d+\.txt$", "", h) for h in top if "champions" in h and h.endswith(".txt")})
        doubles = [f for f in champ if gametype.get(f) == "doubles" or f not in gametype]
        print(f"{month}: champions formats {champ}; detailed for {doubles}")
        jobs = []
        for f in champ:
            for c in CUTOFFS:
                jobs.append(("usage", f"{f}-{c}.txt", f"{BASE}/{month}/{f}-{c}.txt"))
        for f in doubles:
            for c in CUTOFFS:
                jobs.append(("chaos", f"{f}-{c}.json", f"{BASE}/{month}/chaos/{f}-{c}.json"))
                for kind in ("moveset", "leads", "metagame"):
                    jobs.append((kind, f"{f}-{c}.txt", f"{BASE}/{month}/{kind}/{f}-{c}.txt"))
        for kind, name, url in jobs:
            dest = OUT / month / kind / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            if not dest.exists():
                dest.write_bytes(get(url))
            data = dest.read_bytes()
            manifest["files"].append({
                "month": month, "kind": kind, "name": name, "url": url,
                "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                "in_showdown": name.rsplit("-", 1)[0] in gametype,
                "gametype": gametype.get(name.rsplit("-", 1)[0], "unknown"),
            })
        manifest[f"{month}_champions_formats"] = champ
        manifest[f"{month}_detailed_formats"] = doubles
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=1))
    print(f"{len(manifest['files'])} files, {sum(x['bytes'] for x in manifest['files'])/1e6:.1f} MB")


if __name__ == "__main__":
    main(sys.argv[1:] or ["2026-09", "2026-10", "2026-11"])
