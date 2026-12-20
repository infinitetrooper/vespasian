"""Check 9.10, clean start for the real run [C25] (docs/verification/phase-9-design.md).

    python -m vespasian.ops.cleanstart [--cleanup [--confirm]] [--json]
        without --cleanup: judges 9.10 and prints the result (exit 0 pass, 1 fail);
        --cleanup: lists what the Phase 9 cleanup removes (everything under runs/); with --confirm it removes it.

After cleanup: no checkpoints, league, models or logs from any phase remain, and no preview model is kept; the kept
input tables match their checksums (data/kept-tables.sha256); the final run's configuration file and its hash are
committed (tracked by git, unchanged since the last commit, the hash file matching, marked final); a dry run of the
launch command validates the configuration and exits without training.

The cleanup touches only runs/'s contents. A model file elsewhere is never deleted by it: 9.10 fails naming it, for a
person to look at. games/ holds the user's own games against the bot (decisions.md, "Phase 8 saved games"): it is
reported, kept and not counted as a phase's log.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

from vespasian.verify.thresholds9 import THRESHOLDS as T

ROOT = Path(__file__).resolve().parents[2]
KEPT = tuple(T["9.10"]["kept_tables"])
CHECKSUMS = T["9.10"]["checksums"]
CONFIG = T["9.10"]["config"]
CONFIG_HASH = T["9.10"]["config_hash"]
MODEL_SUFFIXES = (".pt", ".pth", ".ckpt", ".safetensors", ".onnx", ".mlmodel")
SKIP_DIRS = {".git", ".venv", "node_modules", ".cache", ".pnpm-store", "target", "__pycache__", ".pytest_cache"}
FIXTURE_PART = "fixtures"          # test fixtures (tests/**/fixtures/*.pt): tiny files the fast tests load


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def write_kept_checksums(root=ROOT) -> Path:
    root = Path(root)
    path = root / CHECKSUMS
    path.write_text("".join(f"{_sha(root / rel)}  {rel}\n" for rel in KEPT))
    return path


def kept_tables(root=ROOT) -> dict:
    root = Path(root)
    path = root / CHECKSUMS
    listed = {}
    if path.exists():
        for line in path.read_text().splitlines():
            if line.strip():
                sha, rel = line.split("  ", 1)
                listed[rel] = sha
    missing = [rel for rel in KEPT if not (root / rel).is_file()]
    unlisted = [rel for rel in KEPT if rel not in listed]
    mismatched = [rel for rel in KEPT if rel in listed and rel not in missing and _sha(root / rel) != listed[rel]]
    return {"ok": path.exists() and not (missing or unlisted or mismatched), "checksums": str(path.relative_to(root)),
            "missing": missing, "unlisted": unlisted, "mismatched": mismatched, "tables": len(KEPT)}


def leftovers(root=ROOT) -> dict:
    root = Path(root)
    runs = sorted(p.relative_to(root).as_posix() for p in (root / "runs").iterdir()) if (root / "runs").is_dir() else []
    models = []

    def walk(d: Path):
        for p in sorted(d.iterdir()):
            if p.is_dir():
                if p.name in SKIP_DIRS or p.is_symlink() or p == root / "runs":
                    continue
                walk(p)
            elif p.suffix in MODEL_SUFFIXES:
                rel = p.relative_to(root)
                if rel.parts[0] == "tests" and FIXTURE_PART in rel.parts:
                    continue
                models.append(rel.as_posix())
    walk(root)
    games = root / "games"
    return {"runs": runs, "models": models, "kept_user_games": games.is_dir() and any(games.iterdir())}


def cleanup(root=ROOT, *, confirm: bool = False) -> dict:
    root = Path(root)
    d = root / "runs"
    items = sorted(d.iterdir()) if d.is_dir() else []
    names = [p.relative_to(root).as_posix() for p in items]
    if not confirm:
        return {"would_remove": names}
    for p in items:
        if p.is_dir() and not p.is_symlink():
            shutil.rmtree(p)
        else:
            p.unlink()
    return {"removed": names}


def _git(root: Path, *args) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)


def committed(root: Path, rel: str) -> bool:
    tracked = _git(root, "ls-files", "--error-unmatch", rel).returncode == 0
    clean = _git(root, "diff", "--quiet", "HEAD", "--", rel).returncode == 0
    return tracked and clean


def dry_run_command(root=ROOT) -> tuple:
    p = subprocess.run([sys.executable, "-m", "vespasian.ops.launch", "--dry-run"], cwd=root, capture_output=True,
                       text=True, timeout=600)
    return p.returncode, (p.stdout + p.stderr)[-4000:]


def check(root=ROOT, *, dry_run=None) -> dict:
    from vespasian.ops import launch

    root = Path(root)
    failed = []
    left = leftovers(root)
    if left["runs"]:
        failed.append("runs_not_empty")
    if left["models"]:
        failed.append("model_files_left")
    kt = kept_tables(root)
    if not kt["ok"]:
        failed.append("kept_tables_do_not_match_their_checksums")
    cfg_ok = committed(root, CONFIG) and committed(root, CONFIG_HASH)
    if not cfg_ok:
        failed.append("final_configuration_not_committed")
    hash_ok, final = False, False
    try:
        w = json.loads((root / CONFIG).read_text())
        h = json.loads((root / CONFIG_HASH).read_text())
        final = bool(w.get("final")) and not w.get("unconfirmed") and bool(h.get("final"))
        hash_ok = h.get("config_hash") == launch.wrapper_hash(w, root)
    except (OSError, ValueError, KeyError):
        pass
    if not final:
        failed.append("final_configuration_is_a_draft")
    if not hash_ok:
        failed.append("configuration_hash_does_not_match")
    code, out = (dry_run or (lambda: dry_run_command(root)))()
    if code != 0:
        failed.append("launch_dry_run_refused")
    return {"ok": not failed, "failed": failed, "leftovers": left, "kept_tables": kt, "config_committed": cfg_ok,
            "config_final": final, "config_hash_matches": hash_ok, "dry_run": {"exit": code, "output": out}}


def main(argv=None) -> int:
    import argparse

    ap = argparse.ArgumentParser(prog="python -m vespasian.ops.cleanstart", description=__doc__.splitlines()[0])
    ap.add_argument("--cleanup", action="store_true", help="list what the Phase 9 cleanup removes (runs/'s contents)")
    ap.add_argument("--confirm", action="store_true", help="with --cleanup: remove it")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if a.cleanup:
        r = cleanup(ROOT, confirm=a.confirm)
        print(json.dumps(r, indent=1))
        return 0
    r = check(ROOT)
    print(json.dumps(r, indent=1, default=str) if a.json else
          ("9.10 PASS" if r["ok"] else f"9.10 FAIL: {', '.join(r['failed'])}"))
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
