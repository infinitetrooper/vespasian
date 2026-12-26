"""What the promoted models of one training run are called (user decision 2026-12-26).

They are iterations: I0, I1, I2, stored as iterations/I<n>.pt. A version is a release, such as MD V2, so "MD V2, I8" is the
ninth model that MD V2's training made. Runs started before this (V1's) called them versions, V0, V1, V2 in versions/V<n>.pt,
and go on as they began: the folder on disk decides, no setting. In league.json, checkpoints and version files the number
keeps its key, "version", so every stored file still reads.

    ITERATIONS, VERSIONS                 the two ways: .letter, .folder, .word
        .name(n) -> "I8"        .file(run_dir, n) -> Path        .files(run_dir) -> {n: Path}, without optimiser states
    of_run(run_dir)                      VERSIONS when the run folder holds versions/, else ITERATIONS (also a new folder)
    of_file(path) -> its name, "I8" or "V8", or None when the file is not named like one
    of_meta(meta)                        a loaded model's name: from the file it was read from, else its stored "name" (an
                                         exported model file), else "V<n>"
    published_line(record) -> "against V1: 61.2% of 500 games (56.8 to 65.4)", a gate check's "benchmark" record in words
    number(text) -> int | None           "I8", "v8" and "8" are all 8
"""
from __future__ import annotations

import dataclasses
import re
from pathlib import Path

_NAME = re.compile(r"([IV])(\d+)")
_TEXT = re.compile(r"[iv]?(\d+)", re.IGNORECASE | re.ASCII)


@dataclasses.dataclass(frozen=True)
class Names:
    letter: str
    folder: str
    word: str

    def name(self, n) -> str:
        return f"{self.letter}{int(n)}"

    def file(self, run_dir, n) -> Path:
        return Path(run_dir) / self.folder / f"{self.name(n)}.pt"

    def files(self, run_dir) -> dict[int, Path]:
        d = Path(run_dir) / self.folder
        if not d.is_dir():
            return {}
        found = {p: _NAME.fullmatch(p.stem) for p in d.iterdir() if p.suffix == ".pt"}
        return {int(m[2]): p for p, m in found.items() if m and m[1] == self.letter}


ITERATIONS = Names("I", "iterations", "iteration")
VERSIONS = Names("V", "versions", "version")


def of_run(run_dir) -> Names:
    return VERSIONS if (Path(run_dir) / VERSIONS.folder).is_dir() else ITERATIONS


def of_file(path) -> str | None:
    p = Path(path)
    return p.stem if p.suffix == ".pt" and _NAME.fullmatch(p.stem) else None


def of_meta(meta: dict) -> str:
    return (of_file(meta["file"]) if meta.get("file") else None) or meta.get("name") or VERSIONS.name(meta["version"])


def published_line(r: dict) -> str:
    who = f"against {r['opponent'].removeprefix('md-').upper()}"
    if "skipped" in r:
        return f"{who}: skipped, {r['skipped']}"
    return f"{who}: {100 * r['rate']:.1f}% of {r['games']} games ({100 * r['low']:.1f} to {100 * r['high']:.1f})"


def number(text) -> int | None:
    m = _TEXT.fullmatch(str(text).strip())
    return int(m[1]) if m else None


__all__ = ["Names", "ITERATIONS", "VERSIONS", "of_run", "of_file", "of_meta", "published_line", "number"]
