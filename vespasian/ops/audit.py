"""The cached-fact audit (check 7.11, B7 amended), for a project where caching is off.

Phase 3 decided fact caching is not needed (check 3.18: U12 moved the fact assembly into Rust and 3.7 reached the
speed floor uncached), so no cache was built and there is nothing to audit. This module makes that a checked fact:

  - caching_state(cfg): the run configuration must say "caching": "off"; "on" is refused (CachingNotBuilt, naming
    3.18: a cache would first need Phase 3's cache checks and this phase's 7.11 audit, so the build stops and asks
    the user);
  - load_cache() always refuses (CachingOff): there is no cache to load;
  - cache_code_files(root) / loaded_cache_modules(): product files that could be a fact cache, and loaded vespasian
    modules with "cache" in their name; assert_no_cache() requires both to be empty;
  - status_line(cfg): the line `status` prints.
7.11b (the 1-in-1,000 audit rate) and 7.11c (the planted-difference stop) are not applicable while caching is off.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

SELF = "vespasian/ops/audit.py"
SELF_MODULE = "vespasian.ops.audit"
STATUS = "caching: off (Phase 3, 3.18: not needed) - audit: off"


class CachingOff(RuntimeError):
    """There is no fact cache (caching is off); also raised when cache code is found or loaded."""


class CachingNotBuilt(RuntimeError):
    """A run configuration asked for caching "on", which was never built (Phase 3, 3.18)."""


def caching_state(cfg) -> str:
    v = (cfg or {}).get("caching")
    if v == "off":
        return "off"
    if v == "on":
        raise CachingNotBuilt(
            "the run configuration asks for \"caching\": \"on\", but fact caching was never built: Phase 3 decided "
            "it is not needed (check 3.18). A cache would first need Phase 3's cache checks (3.18) and this phase's "
            "audit (7.11, B7 amended); stop and ask the user before building one.")
    raise ValueError(f"run configuration \"caching\" must be \"off\" (got {v!r})")


def load_cache(*_a, **_k):
    raise CachingOff("caching is off (Phase 3, 3.18: not needed); there is no fact cache to load")


def _scan_dirs(root: Path):
    yield root / "engine" / "src" / "calc"
    calc = root / "calc"
    if calc.is_dir():
        for sub in sorted(calc.iterdir()):
            if sub.is_dir():
                yield sub / "src"
    yield root / "vespasian"


def cache_code_files(root) -> list:
    root = Path(root)
    out = []
    for base in _scan_dirs(root):
        if not base.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
            dirnames[:] = [d for d in dirnames if d != "__pycache__"]
            for name in filenames:
                if "cache" not in name.lower():
                    continue
                rel = (Path(dirpath) / name).relative_to(root).as_posix()
                if rel == SELF:
                    continue
                out.append(rel)
    return sorted(set(out))


def loaded_cache_modules(modules=None) -> list:
    mods = sys.modules if modules is None else modules
    return sorted(n for n in list(mods) if n.startswith("vespasian.") and "cache" in n.lower() and n != SELF_MODULE)


def assert_no_cache(cfg, root) -> dict:
    caching_state(cfg)
    files = cache_code_files(root)
    mods = loaded_cache_modules()
    if files or mods:
        raise CachingOff(f"caching is off, but cache code was found: files {files}, loaded modules {mods}")
    return {"caching": "off", "audit": "off", "audited": 0, "differences": 0, "cache_code_files": [],
            "loaded_cache_modules": []}


def status_line(cfg) -> str:
    caching_state(cfg)
    return STATUS
