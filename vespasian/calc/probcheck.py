"""The independently written probability recompute (checks 3.10b and 3.16b) [C11].

Written apart from the calculator (calc/core/src/hidden.rs and engine/src/calc/odds.js): it shares no code with
them and works only from values the harness dumps from the REFERENCE (Showdown's own damage function on a copy
of the battle with each bucket's representative spread set; Showdown's own speed for the speed statements).
The rules it applies are decisions.md's ("Made during build", "Phase 3 bucket statements and ruling out"):
a bucket's statements are computed on its representative; a probability is the weight of the remaining buckets
for which the statement holds divided by the weight of the remaining buckets; a bucket is ruled out only when
every member is contradicted; when nothing remains the odds reset to the usage prior.

    statements(rolls_by_bucket: dict[b, list[int]], hp: int) -> {"certain_ko": {b: bool}, "possible_ko": {b: bool}}
        certain_ko: the lowest roll >= hp; possible_ko: the highest roll >= hp (the target's HP known exactly;
        the harness passes the values after Showdown's damage step, so a survive-at-1-HP effect counts)
    statements_band(dealt_by_bucket: dict[b, dict[hp, list[int]]]) -> same shape
        the target's HP known only as the percentage shown: certain when it holds for every HP the percentage
        allows, possible when it holds for some (dealt values per possible HP, from the reference)
    faster(my_speed, their_speed_by_bucket, trick_room) -> {b: bool}
        strictly faster (strictly slower under Trick Room); an exact tie is neither faster nor slower
    slower(my_speed, their_speed_by_bucket, trick_room) -> {b: bool}
    probability(weights, remaining, holds) -> float
        raises ValueError if nothing remains or the remaining weight is 0 (the caller resets to the prior first)
    narrow(remaining, consistent: dict[b, list[bool]], prior, weights=None) -> (set, reset: bool)
        keeps a bucket if ANY of its members is consistent with the observation; if nothing is left (or, with
        weights, nothing of positive weight), returns (prior, True)
    check_records(records, tol=1e-6) -> summary   (3.10b / 3.16b at scale: records dumped by
        engine/src/harness/calc_narrow.js, one per probability; see _check_one)

CLI: python -m vespasian.calc.probcheck <dump.jsonl> [--out summary.json]   prints one JSON summary
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

TOL = 1e-6


def statements(rolls_by_bucket: dict, hp: int) -> dict:
    certain, possible = {}, {}
    for b, rolls in rolls_by_bucket.items():
        if not rolls:
            raise ValueError(f"bucket {b}: no values")
        certain[b] = min(rolls) >= hp
        possible[b] = max(rolls) >= hp
    return {"certain_ko": certain, "possible_ko": possible}


def statements_band(dealt_by_bucket: dict) -> dict:
    certain, possible = {}, {}
    for b, by_hp in dealt_by_bucket.items():
        if not by_hp:
            raise ValueError(f"bucket {b}: no possible HP")
        cs, ps = [], []
        for hp, dealt in by_hp.items():
            hp = int(hp)
            if not dealt:
                raise ValueError(f"bucket {b}: no values at HP {hp}")
            cs.append(min(dealt) >= hp)
            ps.append(max(dealt) >= hp)
        certain[b] = all(cs)
        possible[b] = any(ps)
    return {"certain_ko": certain, "possible_ko": possible}


def faster(my_speed: int, their_speed_by_bucket: dict, trick_room: bool) -> dict:
    if trick_room:
        return {b: my_speed < s for b, s in their_speed_by_bucket.items()}
    return {b: my_speed > s for b, s in their_speed_by_bucket.items()}


def slower(my_speed: int, their_speed_by_bucket: dict, trick_room: bool) -> dict:
    if trick_room:
        return {b: my_speed > s for b, s in their_speed_by_bucket.items()}
    return {b: my_speed < s for b, s in their_speed_by_bucket.items()}


def probability(weights: dict, remaining, holds: dict) -> float:
    rem = list(remaining)
    if not rem:
        raise ValueError("no bucket remains (reset to the prior first)")
    den = math.fsum(weights[b] for b in rem)
    if not den > 0:
        raise ValueError("the remaining buckets weigh 0 (reset to the prior first)")
    num = math.fsum(weights[b] for b in rem if holds[b])
    return num / den


def narrow(remaining, consistent: dict, prior, weights: dict | None = None):
    kept = {b for b in remaining if any(consistent.get(b, [True]))}
    if not kept or (weights is not None and not math.fsum(weights[b] for b in kept) > 0):
        return set(prior), True
    return kept, False


# ---------------------------------------------------------------------------------------------------------
# At scale: one record per probability the calculator gave (written by the harness)
#   {"id", "weights": {b: w}, "remaining": [b], "statement": "certain_ko" | "possible_ko" | "faster" | "slower",
#    "ref": {"kind": "hp", "hp": int, "dealt": {b: [16]}}
#         | {"kind": "band", "dealt": {b: {hp: [16]}}}
#         | {"kind": "speed", "mine": int, "theirs": {b: int}, "trick_room": bool},
#    "calc": float, "range": {"certain": bool, "impossible": bool} | null}

def _holds(rec: dict) -> dict:
    ref = rec["ref"]
    st = rec["statement"]
    if ref["kind"] == "hp":
        return statements(ref["dealt"], int(ref["hp"]))[st]
    if ref["kind"] == "band":
        return statements_band(ref["dealt"])[st]
    if ref["kind"] == "speed":
        fn = faster if st == "faster" else slower if st == "slower" else None
        if fn is None:
            raise ValueError(f"statement {st} with speed values")
        return fn(int(ref["mine"]), {b: int(s) for b, s in ref["theirs"].items()}, bool(ref["trick_room"]))
    raise ValueError(f"unknown ref kind {ref['kind']}")


def _check_one(rec: dict, tol: float) -> list[str]:
    out = []
    calc = rec["calc"]
    if not (isinstance(calc, (int, float)) and math.isfinite(calc) and 0.0 <= calc <= 1.0):
        out.append(f"{rec.get('id')}: probability {calc!r} is not in [0, 1]")
        return out
    weights = {str(b): float(w) for b, w in rec["weights"].items()}
    remaining = [str(b) for b in rec["remaining"]]
    holds = {str(b): v for b, v in _holds(rec).items()}
    want = probability(weights, remaining, holds)
    if abs(want - calc) > tol:
        out.append(f"{rec.get('id')}: calculator {calc} != recomputed {want}")
    rng = rec.get("range")
    if rng:
        if rng.get("certain") and calc != 1.0:
            out.append(f"{rec.get('id')}: the guaranteed range says certain but the probability is {calc}")
        if rng.get("impossible") and calc != 0.0:
            out.append(f"{rec.get('id')}: the guaranteed range says impossible but the probability is {calc}")
    return out


def check_records(records, tol: float = TOL) -> dict:
    n, problems = 0, []
    by_statement = {}
    for rec in records:
        n += 1
        by_statement[rec["statement"]] = by_statement.get(rec["statement"], 0) + 1
        try:
            problems.extend(_check_one(rec, tol))
        except (KeyError, ValueError, TypeError) as e:
            problems.append(f"{rec.get('id')}: {type(e).__name__}: {e}")
    return {"records": n, "by_statement": by_statement, "mismatches": len(problems), "examples": problems[:20],
            "passed": n > 0 and not problems}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m vespasian.calc.probcheck")
    ap.add_argument("dump")
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    with Path(args.dump).open(encoding="utf-8") as f:
        summary = check_records(json.loads(line) for line in f if line.strip())
    text = json.dumps(summary)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
