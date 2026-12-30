"""Check 6.13: the Elo-style strength rating [C23].

One joint Bradley-Terry fit, on the Elo scale (400 points per factor of 10 in the odds), over every stored result:
the gate games (each check's games against the best and the older versions) and the reference games (1,000
team-swapped games of each promoted version against each fixed reference version, V0, V5 and V15). V0 is fixed at 0.
The fit is the maximum-likelihood one, found by the minorise-maximise method (Hunter 2004) run to convergence.

Every version other than V0 also gets one virtual draw against V0 (reading 13): a weak prior so that a version that
won or lost every game it played still has a finite rating. It moves a 1,000-game rating by well under a point.

The fit is refreshed for every version at each promotion, so versions rated before V5 or V15 existed sit on the same
scale as later ones; no earlier version plays extra games when a reference appears. Each stored rating lists the
references that existed when it was computed. References never change once fixed (also across a restart).

Deterministic: results are summed into exact half-point totals per pair (order does not matter) and the iteration is
fixed, so the same results give bit-identical ratings.
"""
from __future__ import annotations

import json
import math
import numbers
import os
import tempfile
from pathlib import Path

import numpy as np

from vespasian.verify.thresholds6 import THRESHOLDS as _T

_M = _T["6.13"]
ELO_SCALE = _M["elo_scale"]              # 400
REFERENCES = tuple(_M["references"])     # (0, 5, 15)
ANCHOR = _M["anchor"]                    # V0 = 0
KINDS = ("gate", "reference")
VIRTUAL_DRAWS = 1                        # per version other than the anchor, against the anchor
FORMAT = "vespasian-ratings-v1"
_TOL = 1e-12                             # convergence: largest change of any log-strength in one sweep
_MAX_SWEEPS = 1_000_000


def gap_for_rate(rate: float) -> float:
    """The Elo gap that gives an expected score of `rate`: 400 log10(rate / (1 - rate)). 60% -> 70.4 points."""
    if not (0.0 < rate < 1.0):
        raise ValueError(f"rate must be strictly between 0 and 1, got {rate!r}")
    return ELO_SCALE * math.log10(rate / (1.0 - rate))


def gains(checks: list, ratings: dict, rule: dict, since: int = 1) -> list:
    """How much the learner's rating rose with each doubling of its training games (models/<name>.json, "gate.min_gain").

    checks: the league's check records, in order, each with "training_games" (all training games finished before it;
    checks from before the rule was asked for lack it and are left out).
    The learner's rating at a check is that of the version it played there as the best, in `ratings`, plus the gap its win
    rate against it gives: games the check plays anyway, and finer than the 35 points a promotion takes. One check of 1,000
    games is some 11 points off, so a reading is the mean of the last rule["checks"] of them. Readings are taken at the first
    check with rule["first_games"], twice, four times, ... as many games; while two of them would share a check, the
    earlier one is dropped.
    since: only doublings that began at the check before this one or later (the stop itself, after a run was continued) -> [{"games", "check", "rating",
    "gain"}], one a doubling."""
    checks, seen = [c for c in checks if "training_games" in c], []
    for c in checks:
        n = c["vs_best"]["games"]
        rate = min(max(c["vs_best"]["rate"], 0.5 / n), 1 - 0.5 / n)
        seen.append(ratings[c["best"]] + gap_for_rate(rate))
    out, games, last = [], rule["first_games"], None
    for i, c in enumerate(checks):
        if c["training_games"] < games:
            continue
        while games <= c["training_games"]:
            games *= 2
        now = float(np.mean(seen[max(0, i - rule["checks"] + 1):i + 1]))
        if last is not None and i - last[0] >= rule["checks"] and checks[last[0]]["check"] >= since - 1:
            out.append({"games": c["training_games"], "check": c["check"], "rating": now, "gain": now - last[1]})
        last = (i, now)
    return out


def too_little(found: list, rule: dict) -> bool:
    """Whether the last rule["doublings"] doublings each gained less than rule["points"]."""
    last = found[-rule["doublings"]:]
    return len(last) == rule["doublings"] and all(g["gain"] < rule["points"] for g in last)


def _version(name, v) -> int:
    if isinstance(v, bool) or not isinstance(v, numbers.Integral) or v < 0:
        raise ValueError(f"{name} must be a version number (integer >= 0), got {v!r}")
    return int(v)


def validate(row: dict) -> dict:
    """A result row: {"a", "b", "score" (a's score, draws half), "games", "kind": "gate" | "reference"}."""
    for k in ("a", "b", "score", "games", "kind"):
        if k not in row:
            raise ValueError(f"rating result lacks {k!r}: {row!r}")
    a, b = _version("a", row["a"]), _version("b", row["b"])
    if a == b:
        raise ValueError(f"a version cannot be rated against itself: {row!r}")
    g = row["games"]
    if isinstance(g, bool) or not isinstance(g, numbers.Integral) or g <= 0:
        raise ValueError(f"games must be a positive integer: {row!r}")
    s = row["score"]
    if isinstance(s, bool) or not isinstance(s, numbers.Real) or not math.isfinite(s) or s < 0 or s > g \
            or float(s) * 2 != int(float(s) * 2):
        raise ValueError(f"score must be a whole or half number of points in 0..games: {row!r}")
    if row["kind"] not in KINDS:
        raise ValueError(f"only gate and reference games are rated (never training games): {row!r}")
    return {"a": a, "b": b, "score": float(s), "games": int(g), "kind": row["kind"]}


def fit(results, anchor: int = ANCHOR) -> dict:
    """{version: rating} from one joint fit over `results`, with `anchor` fixed at 0."""
    rows = [validate(r) for r in results]
    versions = sorted({anchor} | {r["a"] for r in rows} | {r["b"] for r in rows})
    idx = {v: i for i, v in enumerate(versions)}
    n = len(versions)
    if n == 1:
        return {anchor: 0.0}
    # half-point totals summed exactly (they are integers once doubled), so the order of rows does not matter
    wins2 = np.zeros((n, n), dtype=np.int64)     # 2 x score of i against j
    games = np.zeros((n, n), dtype=np.int64)
    for r in rows:
        i, j = idx[r["a"]], idx[r["b"]]
        s2 = int(round(r["score"] * 2))
        wins2[i, j] += s2
        wins2[j, i] += 2 * r["games"] - s2
        games[i, j] += r["games"]
        games[j, i] += r["games"]
    k = idx[anchor]
    for i in range(n):                            # one virtual draw of each version against the anchor
        if i != k:
            wins2[i, k] += VIRTUAL_DRAWS
            wins2[k, i] += VIRTUAL_DRAWS
            games[i, k] += VIRTUAL_DRAWS
            games[k, i] += VIRTUAL_DRAWS
    W = wins2.sum(axis=1).astype(np.float64) / 2.0   # each version's total score
    N = games.astype(np.float64)

    # MM, one version at a time (cyclic): gamma_i <- W_i / sum_j N_ij / (gamma_i + gamma_j); then anchor = 1.
    gamma = np.ones(n, dtype=np.float64)
    for _ in range(_MAX_SWEEPS):
        old = np.log(gamma)
        for i in range(n):
            gamma[i] = W[i] / float(np.sum(N[i] / (gamma[i] + gamma)))
        gamma /= gamma[k]
        if float(np.max(np.abs(np.log(gamma) - old))) < _TOL:
            break
    else:  # pragma: no cover
        raise RuntimeError("the rating fit did not converge")
    elo = ELO_SCALE * np.log10(gamma)
    elo[k] = 0.0
    return {v: float(elo[idx[v]]) for v in versions}


def _atomic_write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as fh:
            json.dump(obj, fh, indent=1, sort_keys=True)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise


class Ratings:
    """The run's rating store: every rated result, the fixed references and every stored rating (JSON)."""

    def __init__(self, path):
        self.path = Path(path)
        self._results: list = []
        self._references: list = []            # [{"version": v, "weights_sha256": str | None}]
        self._stored: dict = {}                # version -> [{"rating", "references", "promoted"}]

    @property
    def results(self) -> list:
        return [dict(r) for r in self._results]

    @property
    def references(self) -> tuple:
        return tuple(r["version"] for r in self._references)

    @property
    def stored(self) -> dict:
        return {v: [dict(e, references=list(e["references"])) for e in es] for v, es in self._stored.items()}

    def add(self, rows) -> None:
        clean = [validate(r) for r in rows]
        self._results.extend(clean)

    def fix_reference(self, version: int, weights_sha256: str | None = None) -> None:
        """Make V0, V5 or V15 a reference. Fixing one again changes nothing; a fixed reference never changes."""
        v = _version("version", version)
        if v not in REFERENCES:
            raise ValueError(f"only versions {REFERENCES} are references, got {v}")
        for r in self._references:
            if r["version"] == v:
                if weights_sha256 is not None and r["weights_sha256"] not in (None, weights_sha256):
                    raise ValueError(f"reference V{v} is fixed with weights {r['weights_sha256']}; "
                                     f"refusing to change it to {weights_sha256}")
                if r["weights_sha256"] is None and weights_sha256 is not None:
                    r["weights_sha256"] = weights_sha256
                return
        self._references.append({"version": v, "weights_sha256": weights_sha256})
        self._references.sort(key=lambda r: r["version"])

    def refresh(self, promoted: int) -> dict:
        """Refit every version jointly from all stored results at the promotion of `promoted`, and store it."""
        promoted = _version("promoted", promoted)
        ratings = fit(self._results)
        refs = list(self.references)
        out = {}
        for v, x in ratings.items():
            entry = {"rating": x, "references": list(refs), "promoted": promoted}
            self._stored.setdefault(v, []).append(entry)
            out[v] = dict(entry, references=list(refs))
        return out

    def latest(self) -> dict:
        """{version: its most recent stored rating}."""
        return {v: es[-1]["rating"] for v, es in self._stored.items() if es}

    def to_json(self) -> dict:
        return {"format": FORMAT, "results": self.results,
                "references": [dict(r) for r in self._references],
                "stored": {str(v): es for v, es in self.stored.items()}}

    def save(self) -> Path:
        _atomic_write_json(self.path, self.to_json())
        return self.path

    @classmethod
    def load(cls, path) -> "Ratings":
        return cls.from_json(json.loads(Path(path).read_text()), path)

    @classmethod
    def from_json(cls, d: dict, path) -> "Ratings":
        """The store from its to_json() (the league loop keeps it inside its one atomically written state file)."""
        if d.get("format") != FORMAT:
            raise ValueError(f"not a rating store ({FORMAT}): format is {d.get('format')!r}")
        st = cls(path)
        st.add(d["results"])
        for r in d["references"]:
            st.fix_reference(r["version"], r.get("weights_sha256"))
        st._stored = {int(v): [dict(e, references=list(e["references"])) for e in es]
                      for v, es in d["stored"].items()}
        return st
