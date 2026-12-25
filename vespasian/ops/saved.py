"""A saved copy of a run folder just before its first gate check (verify only: checks 7.3d and 7.8a start from it;
user decision 2026-12-20, "Start from a saved copy", docs/decisions.md).

Before, every 7.3d trial and 7.8a's monitoring run trained a fresh run for K updates (about 2 h at the formal K)
before there was a gate check to kill or to log, against 1,800 s and 900 s. Now the run command, given the verify
limit `save_before_gate` (`--save-before-gate DIR`), copies its own folder right after the first gate check's begin
checkpoint (the challenger saved, attempt 0, no gate game played), and each trial starts from a copy of that folder.

    save(run_dir, dest, *, league, sidecar) -> identity          the run calls it from its begin-checkpoint hook
        dest gets every file of run_dir except PROCESS_FILES (this session's heartbeat, roles, pids, start record and
        shared-memory ring record) and temporary files; every .jsonl file is cut back to its last whole line (a line
        being appended while the folder was copied); dest/saved-copy.json is the identity: {"format", "home" (the
        folder saved), "check": 1, "rolling_seq", "rolling_sha256" (the begin checkpoint), "updates", "run_seed",
        "config_hash", "session", "run_time_s", "saved_at", "sha256", "files", "bytes"} where sha256 covers every
        other file of dest (folder_sha256). Written into a temporary folder and renamed, so dest is whole or absent.
    identity(saved_dir) -> the identity, after checking the folder still hashes to it (SavedCopyError otherwise)
    folder_sha256(d, skip=(IDENTITY,)) -> (sha256, files, bytes)  sha256 over the sorted lines "<path>\\t<sha256>"
    copy_to(saved_dir, dest) -> started-from record              a run folder started from the copy
        The loop records files by path (each version's path, the check in progress, the trainer's opponents), so a
        plain copy would read the home folder's files and, after its check, delete the home folder's challenger file.
        copy_to copies the folder, rewrites the begin checkpoint with every path under the home folder moved under
        dest (written as the next rolling checkpoint; the older ones, which hold the old paths, and their witness files
        are removed) and league.json to match, checks that no path into the home folder or the copy is left, and
        writes dest/started-from.json: {"saved": {"path", "sha256", "home", "check", "rolling_seq", "updates",
        "run_seed", "run_time_s"}, "dest", "paths_moved", "rolling_seq" (dest's checkpoint)}. The run's state is the
        saved one: a resumed run restores everything (7.2a), so it plays check 1 from its first game as attempt 1.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from pathlib import Path

from vespasian.ops import pin

FORMAT = "vespasian-saved-copy/1"
IDENTITY = "saved-copy.json"
STARTED_FROM = "started-from.json"
# files that belong to the process that wrote them, or to the launch (the pinned code), not to the run's state
PROCESS_FILES = frozenset({"heartbeat.json", "roles.json", "pids.jsonl", "start-record.json", "trainer/ring.json",
                           "supervisor.jsonl", "supervisor.stderr.log", pin.CODE, pin.RECORD})


class SavedCopyError(RuntimeError):
    """A saved copy that is missing, changed, or not at the first gate check's begin checkpoint."""


def _sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def folder_sha256(d, skip=(IDENTITY,)) -> tuple:
    d = Path(d)
    lines, n, size = [], 0, 0
    for p in sorted(x for x in d.rglob("*") if x.is_file()):
        rel = p.relative_to(d).as_posix()
        if rel in skip:
            continue
        lines.append(f"{rel}\t{_sha256_file(p)}\n")
        n += 1
        size += p.stat().st_size
    return hashlib.sha256("".join(lines).encode()).hexdigest(), n, size


def _temporary(name: str) -> bool:
    return ".tmp" in name


def _ignore(root: Path):
    def ignore(dirpath, names):
        rel = Path(dirpath).resolve().relative_to(root.resolve())
        out = set()
        for n in names:
            r = (rel / n).as_posix()
            if r in PROCESS_FILES or _temporary(n):
                out.add(n)
        return out
    return ignore


def _whole_lines(d: Path) -> None:
    for p in d.rglob("*.jsonl"):
        data = p.read_bytes()
        if data and not data.endswith(b"\n"):
            p.write_bytes(data[:data.rfind(b"\n") + 1])


def _atomic_json(path: Path, obj) -> None:
    tmp = path.with_name(f"{path.name}.tmp{os.getpid()}")
    with open(tmp, "w") as fh:
        json.dump(obj, fh, indent=1, sort_keys=True)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def save(run_dir, dest, *, league, sidecar) -> dict:
    run_dir, dest = Path(run_dir), Path(dest)
    ip = league.in_progress or {}
    if int(ip.get("check", -1)) != 1 or int(ip.get("attempt", -1)) != 0:
        raise SavedCopyError(f"a saved copy is made at the first gate check's begin checkpoint, not at {ip}")
    if dest.exists():
        raise SavedCopyError(f"{dest} exists; a saved copy is never overwritten")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f"{dest.name}.tmp-{os.getpid()}")
    shutil.rmtree(tmp, ignore_errors=True)
    shutil.copytree(run_dir, tmp, ignore=_ignore(run_dir))
    _whole_lines(tmp)
    sha, files, size = folder_sha256(tmp)
    ident = {"format": FORMAT, "home": str(run_dir), "check": 1, "rolling_seq": int(sidecar["seq"]),
             "rolling_sha256": sidecar["sha256"], "updates": int(ip.get("step", 0)),
             "run_seed": int(league.cfg.run_seed), "config_hash": league.config_hash, "session": league.session,
             "run_time_s": float(league.run_time_s), "saved_at": time.time(), "sha256": sha, "files": files,
             "bytes": size}
    _atomic_json(tmp / IDENTITY, ident)
    os.replace(tmp, dest)
    return ident


def identity(saved_dir) -> dict:
    sd = Path(saved_dir)
    try:
        ident = json.loads((sd / IDENTITY).read_text())
    except (OSError, ValueError) as e:
        raise SavedCopyError(f"{sd}: no saved copy ({e})") from None
    if ident.get("format") != FORMAT:
        raise SavedCopyError(f"{sd}: not a saved copy ({ident.get('format')!r})")
    sha, files, _ = folder_sha256(sd)
    if (sha, files) != (ident["sha256"], ident["files"]):
        raise SavedCopyError(f"{sd}: the saved copy changed (sha256 {sha}, {files} files; saved as "
                             f"{ident['sha256']}, {ident['files']} files)")
    return ident


def _move(x, old: str, new: str, count: list):
    if isinstance(x, str):
        if x == old or x.startswith(old + "/"):
            count[0] += 1
            return new + x[len(old):]
        return x
    if isinstance(x, dict):
        return {_move(k, old, new, count): _move(v, old, new, count) for k, v in x.items()}
    if isinstance(x, list):
        return [_move(v, old, new, count) for v in x]
    if isinstance(x, tuple):
        return tuple(_move(v, old, new, count) for v in x)
    return x


def _strings(x):
    if isinstance(x, str):
        yield x
    elif isinstance(x, dict):
        for k, v in x.items():
            yield from _strings(k)
            yield from _strings(v)
    elif isinstance(x, (list, tuple)):
        for v in x:
            yield from _strings(v)


def copy_to(saved_dir, dest) -> dict:
    from vespasian.ops.ckpt import RollingStore

    sd, dest = Path(saved_dir), Path(dest)
    ident = identity(sd)
    if dest.exists():
        raise SavedCopyError(f"{dest} exists; a run started from the saved copy gets a new folder")
    shutil.copytree(sd, dest)
    (dest / IDENTITY).unlink()
    store = RollingStore(dest / "rolling")
    meta, payload = store.latest()
    if meta["seq"] != ident["rolling_seq"] or meta["sha256"] != ident["rolling_sha256"]:
        raise SavedCopyError(f"{sd}: its newest checkpoint is {meta['seq']}, not the saved begin checkpoint "
                             f"{ident['rolling_seq']}")
    old, new = ident["home"], str(dest)
    count = [0]
    payload["league"] = _move(payload["league"], old, new, count)
    payload["trainer"]["state"] = _move(payload["trainer"]["state"], old, new, count)
    left = [s for s in list(_strings(payload["league"])) + list(_strings(payload["trainer"]["state"]))
            if old in s or str(sd) in s]
    if left:
        raise SavedCopyError(f"paths into {old} or {sd} left after the move: {left[:5]}")
    side = store.write(payload)
    for p in list(store.dir.iterdir()):                 # only the rewritten checkpoint stays
        if not p.name.startswith(f"ckpt-{side['seq']:08d}."):
            p.unlink()
    _atomic_json(dest / "league.json", payload["league"])
    rec = {"saved": {"path": str(sd), "sha256": ident["sha256"], "home": old, "check": ident["check"],
                     "rolling_seq": ident["rolling_seq"], "updates": ident["updates"], "run_seed": ident["run_seed"],
                     "run_time_s": ident["run_time_s"]},
           "dest": new, "paths_moved": count[0], "rolling_seq": int(side["seq"])}
    _atomic_json(dest / STARTED_FROM, rec)
    return rec
