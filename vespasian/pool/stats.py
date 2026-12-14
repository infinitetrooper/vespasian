"""The pinned Smogon usage stats: Phase 0's checksum list, the re-download and the checksum check (1.9a).

    expected_checksums(path=docs/verification/phase-0.md) -> {relpath: (sha256, size)}
        The 280 files of Phase 0's appendix "Stats file checksums" (relpath is the path under
        https://www.smogon.com/stats/, e.g. "2026-11/gen9championsvgc2026regmc-1500.txt").
    verify(stats_dir, expected) -> {"ok": int, "mismatched": [relpath], "missing": [relpath]}
        Each file stats_dir/relpath is compared by sha256 and size.
    download(dest, expected, *, workers=4, retries=3) -> {"downloaded", "already_present", "failed", "bytes"}
        Fetches every file from https://www.smogon.com/stats/<relpath> into dest/<relpath> (pre-approved
        download; formal run only). A file already present with the right checksum is not fetched again.
        A downloaded file is only moved into place once complete.

Layout under the stats folder (the site's own layout): <month>/<fmt>-<cutoff>.txt (usage summary table)
and <month>/chaos/<fmt>-<cutoff>.json (detailed per-Pokémon data).

Pinned values used by Phase 1 (docs/phase-0-decision-report.md, "Numbers frozen for later phases"):
FMT, MONTHS, CUTOFF, BATTLES (the battles of each month, from the summary tables).
"""
from __future__ import annotations

import hashlib
import re
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PHASE0_REPORT = ROOT / "docs/verification/phase-0.md"
BASE_URL = "https://www.smogon.com/stats/"
DEFAULT_DIR = ROOT / "runs/phase-1/stats"

FMT = "gen9championsvgc2026regmc"           # [B1] the pool and usage data stay Reg M-C's
MONTHS = ["2026-09", "2026-10", "2026-11"]  # [B3]
CUTOFF = 1500                               # [B3]
BATTLES = {"2026-09": 1_631_943, "2026-10": 1_649_648, "2026-11": 1_063_949}
EXPECTED_FILES = 280

_LINE = re.compile(r"^([0-9a-f]{64})\s+(\d+)\s+(\S+)$")


def expected_checksums(path: Path | str = PHASE0_REPORT) -> dict[str, tuple[str, int]]:
    text = Path(path).read_text()
    i = text.find("## Appendix: Stats file checksums")
    if i < 0:
        raise ValueError(f"{path}: no 'Appendix: Stats file checksums' section")
    block = text[i:].split("```", 2)
    if len(block) < 3:
        raise ValueError(f"{path}: the checksum appendix has no code block")
    out: dict[str, tuple[str, int]] = {}
    for line in block[1].splitlines():
        line = line.strip()
        if not line:
            continue
        m = _LINE.match(line)
        if not m:
            raise ValueError(f"{path}: unreadable checksum line {line!r}")
        rel = m[3]
        if rel in out:
            raise ValueError(f"{path}: {rel} listed twice")
        out[rel] = (m[1], int(m[2]))
    return out


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify(stats_dir: Path | str, expected: dict[str, tuple[str, int]]) -> dict:
    stats_dir = Path(stats_dir)
    ok, mismatched, missing = 0, [], []
    for rel in sorted(expected):
        sha, size = expected[rel]
        p = stats_dir / rel
        if not p.is_file():
            missing.append(rel)
        elif p.stat().st_size != size or sha256_file(p) != sha:
            mismatched.append(rel)
        else:
            ok += 1
    return {"ok": ok, "mismatched": mismatched, "missing": missing}


def _fetch(rel: str, dest: Path, sha: str, size: int, retries: int) -> tuple[str, str, int]:
    p = dest / rel
    if p.is_file() and p.stat().st_size == size and sha256_file(p) == sha:
        return rel, "already_present", 0
    p.parent.mkdir(parents=True, exist_ok=True)
    part = p.with_name(p.name + ".part")
    last = ""
    for attempt in range(retries):
        try:
            req = urllib.request.Request(BASE_URL + rel, headers={"User-Agent": "stats-fetch/1.0"})
            with urllib.request.urlopen(req, timeout=120) as r, open(part, "wb") as f:
                while chunk := r.read(1 << 20):
                    f.write(chunk)
            n = part.stat().st_size
            part.replace(p)
            return rel, "downloaded", n
        except Exception as e:  # network errors are retried, then reported
            last = f"{type(e).__name__}: {e}"
            part.unlink(missing_ok=True)
            time.sleep(2 * (attempt + 1))
    return rel, f"failed: {last}", 0


def download(dest: Path | str, expected: dict[str, tuple[str, int]], *, workers: int = 4, retries: int = 3) -> dict:
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    out = {"downloaded": 0, "already_present": 0, "failed": [], "bytes": 0}
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(_fetch, rel, dest, sha, size, retries) for rel, (sha, size) in sorted(expected.items())]
        for f in futs:
            rel, status, n = f.result()
            if status == "downloaded":
                out["downloaded"] += 1
                out["bytes"] += n
            elif status == "already_present":
                out["already_present"] += 1
            else:
                out["failed"].append(f"{rel}: {status}")
    return out


if __name__ == "__main__":  # python -m vespasian.pool.stats [dest]: download and check (formal run)
    import json
    import sys

    d = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_DIR
    exp = expected_checksums()
    res = download(d, exp)
    res["verify"] = verify(d, exp)
    res["verify"]["expected"] = len(exp)
    print(json.dumps(res, indent=1))
