"""Fresh seeds for Phase 3's formal runs (check 3.0b; decisions.md row "Phase 3 seeds and progress lines").

A formal run draws a fresh 64-bit run seed from the operating system, derives each check's seed from it by
name, and refuses to start if the run seed or any derived seed was ever used in development (the register,
runs/phase-3/seeds-dev.jsonl, written by `verify phase-3 --dev`) or is one of the fast tests' fixed seeds.

    fresh_run_seed() -> int                   from the operating system, 0 <= seed < 2**63
    derive(run_seed, name) -> int             sha256 of "<run_seed>:<name>", first 4 bytes: 0 <= x < 2**32;
                                              deterministic, different names give different seeds
    SeedRegister(path)                        the development-seed register (one JSON line per run)
        .add(run_seed, purpose, derived=None) appends {run_seed, purpose, time[, derived: {name: seed}]}
        .used() -> set[int]                   every run seed ever added
        .used_all() -> set[int]               every run seed and every derived seed ever recorded
    check_fresh(run_seed, register, fixed=(), names=())
                                              raises SeedReused if the run seed, or the seed derived from it
                                              for any of `names`, is in the register (run or derived seeds)
                                              or among `fixed` (the fast tests' fixed seeds)
"""
from __future__ import annotations

import hashlib
import json
import secrets
import time
from pathlib import Path


class SeedReused(ValueError):
    """A formal run's seed was already used in development or by a fast test (3.0b)."""


def fresh_run_seed() -> int:
    return secrets.randbits(63)


def derive(run_seed: int, name: str) -> int:
    digest = hashlib.sha256(f"{int(run_seed)}:{name}".encode()).digest()
    return int.from_bytes(digest[:4], "big")


class SeedRegister:
    def __init__(self, path):
        self.path = Path(path)

    def add(self, run_seed: int, purpose: str, derived: dict | None = None) -> dict:
        line = {"run_seed": int(run_seed), "purpose": str(purpose), "time": time.time()}
        if derived:
            line["derived"] = {str(k): int(v) for k, v in derived.items()}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a") as f:
            f.write(json.dumps(line) + "\n")
        return line

    def _lines(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [json.loads(raw) for raw in self.path.read_text().splitlines() if raw.strip()]

    def used(self) -> set[int]:
        return {int(x["run_seed"]) for x in self._lines()}

    def used_all(self) -> set[int]:
        out = set()
        for x in self._lines():
            out.add(int(x["run_seed"]))
            out.update(int(v) for v in (x.get("derived") or {}).values())
        return out


def check_fresh(run_seed: int, register: SeedRegister, fixed=(), names=()) -> None:
    taken = register.used_all() | {int(s) for s in fixed}
    if int(run_seed) in taken:
        raise SeedReused(f"run seed {run_seed} was already used in development or by a fast test")
    for name in names:
        s = derive(run_seed, name)
        if s in taken:
            raise SeedReused(f"seed {s} derived for {name!r} from run seed {run_seed} was already used")
