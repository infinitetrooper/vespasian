"""Phase 5 teams: the reduced pool, the hold-out and the team stream (checks 5.5, 5.9a, 5.10; docs/verification/
phase-5.md, readings 4 and 5).

    top25() -> the 25 frozen pool entries of rank 1-25 (vespasian.pool.frozen.frozen_pool), in rank order
    pick_holdout(seed) -> {"seed", "top25", "held_out": 3 entries, "trained": the other 22 (rank order)}
        a pure function of the seed: random.Random(f"holdout:{seed}").sample(top25(), 3), held_out in the sampled
        order. The run records it in its configuration (5.9a).
    TeamStream(seed, pool=None, require_any=None, source=None, settings=None, split=None)
        a long-lived `node engine/tools/teams5.js stream` process (the Phase 4 generator's own teams, nothing
        changed); pool None = the full 100-entry pool (the 70/30 generator of 5.10), else the reduced-pool list;
        require_any keeps only teams holding a listed entry (5.9b's evaluation teams).
        .next() -> {"i", "seed", "packed", "species", "source"}; .take(n) -> n of them; .close() stops only the
        process this object started; a context manager. .counts: teams read and the species seen.
        source "pack:<path>" draws from V2's team pack instead (engine/src/teamgen/pack.js), with the shares and the odds
        of the model settings file `settings`; all teams come from its split `split`, "train" unless "heldout" is
        asked for, and each has "meta": {"section", "split", "tier", "packId"}. pool cannot be given with it.
    assert_no_holdout(species_lists, held_out) -> the number of teams checked; raises HoldoutError naming the team and
        the species if any held-out entry appears (5.9a: 0 appearances, asserted over every training game's teams).
"""
from __future__ import annotations

import json
import random
import subprocess
import threading
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "engine" / "tools" / "teams5.js"
POOL_TOP = 25
HELD_OUT = 3


class HoldoutError(AssertionError):
    """A held-out species appeared in a training team (5.9a)."""


class TeamStreamError(RuntimeError):
    pass


def top25() -> list[str]:
    from vespasian.pool.frozen import frozen_pool

    rows = [r for r in frozen_pool() if r["rank"] <= POOL_TOP]
    rows.sort(key=lambda r: r["rank"])
    return [r["entry"] for r in rows]


def pick_holdout(seed: int) -> dict:
    top = top25()
    held = random.Random(f"holdout:{int(seed)}").sample(top, HELD_OUT)
    return {"seed": int(seed), "top25": top, "held_out": held, "trained": [s for s in top if s not in held]}


def assert_no_holdout(species_lists, held_out) -> int:
    held = set(held_out)
    n = 0
    for k, sp in enumerate(species_lists):
        bad = [s for s in sp if s in held]
        if bad:
            raise HoldoutError(f"held-out species {', '.join(bad)} in training team {k} ({', '.join(sp)}) [5.9a]")
        n += 1
    return n


class TeamStream:
    def __init__(self, seed: int, pool=None, require_any=None, node: str = "node", source: str | None = None,
                 settings=None, split: str | None = None):
        self.seed = int(seed)
        self.pool = list(pool) if pool else None
        self.require_any = list(require_any) if require_any else None
        self.source = source
        if source is None and (settings is not None or split is not None):
            raise ValueError("settings and split only say how to draw from a source")
        if source is not None and self.pool:
            raise ValueError("a team pack is drawn from whole: pool cannot be given with a source")
        argv = [node, str(TOOL), "stream", "--seed", str(self.seed)]
        if self.pool:
            argv += ["--pool", ",".join(self.pool)]
        if self.require_any:
            argv += ["--require-any", ",".join(self.require_any)]
        for name, value in (("--source", source), ("--settings", settings), ("--split", split)):
            if value is not None:
                argv += [name, str(value)]
        self.proc = subprocess.Popen(argv, cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, text=True, bufsize=1)
        self._err: list[str] = []
        self._t = threading.Thread(target=self._drain_err, daemon=True)
        self._t.start()
        self.lock = threading.Lock()
        self.read = 0
        self.species = Counter()

    def _drain_err(self):
        for line in self.proc.stderr:
            self._err.append(line)
            del self._err[:-50]

    def next(self) -> dict:
        with self.lock:
            if self.proc.poll() is not None:
                raise TeamStreamError(f"the team stream exited ({self.proc.returncode}): {''.join(self._err)[-1500:]}")
            self.proc.stdin.write("more\n")
            self.proc.stdin.flush()
            line = self.proc.stdout.readline()
            if not line:
                self.proc.wait(timeout=30)
                raise TeamStreamError(f"the team stream ended ({self.proc.returncode}): {''.join(self._err)[-1500:]}")
            t = json.loads(line)
            self.read += 1
            self.species.update(t["species"])
            return t

    def take(self, n: int) -> list[dict]:
        return [self.next() for _ in range(int(n))]

    @property
    def counts(self) -> dict:
        return {"teams": self.read, "species": dict(self.species), "seed": self.seed,
                "pool": self.source or (len(self.pool) if self.pool else "full"), "require_any": self.require_any}

    def close(self) -> None:
        p = self.proc
        if p.poll() is None:
            try:
                p.stdin.close()
            except OSError:
                pass
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()          # only the process this object started
                p.wait()
        for f in (p.stdout,):
            try:
                f.close()
            except OSError:
                pass

    def __enter__(self) -> "TeamStream":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def __del__(self):  # pragma: no cover - safety net
        try:
            if self.proc.poll() is None:
                self.close()
        except Exception:
            pass


__all__ = ["top25", "pick_holdout", "assert_no_holdout", "TeamStream", "HoldoutError", "TeamStreamError"]
