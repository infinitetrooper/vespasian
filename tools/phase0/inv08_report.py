"""Phase 0, investigation 0.8 (throwaway): print the tables for 0.8.md from the classifier output.

usage: python -I tools/phase0/inv08_report.py runs/phase-0/inv08/classified.json [summary|full]
  summary: cause tables per candidate;  full: the complete mismatch list (every mismatch, one row each)
"""
import collections
import json
import sys

d = json.load(open(sys.argv[1]))
mode = sys.argv[2] if len(sys.argv) > 2 else "summary"
rules = d["rules"]


def esc(s):
    return str(s).replace("|", "/").replace("\n", " ")


if mode == "summary":
    for who, name in (("sim", "A (simulator on a copy)"), ("calc", "B (Smogon calc)")):
        ms = d["mismatches"][who]
        by = collections.Counter(m["cause"] or "UNEXPLAINED" for m in ms)
        print(f"\n#### Candidate {name}: {len(ms)} mismatches, "
              f"{sum(m['explained'] for m in ms)} explained, {sum(not m['explained'] for m in ms)} unexplained\n")
        print("| cause | kind | count | moves (count) | what it is |")
        print("|---|---|---|---|---|")
        for cause, n in by.most_common():
            moves = collections.Counter(m["move"] for m in ms if (m["cause"] or "UNEXPLAINED") == cause)
            mv = ", ".join(f"{k} {v}" for k, v in moves.most_common())
            ids = cause.split("+")
            kind = "+".join(dict.fromkeys(rules[i]["kind"] for i in ids if i in rules)) or "-"
            text = " / ".join(rules[i]["text"] for i in ids if i in rules) or "no verified cause"
            print(f"| {cause} | {kind} | {n} | {esc(mv)} | {esc(text)} |")
else:
    for who, name in (("sim", "A"), ("calc", "B")):
        ms = d["mismatches"][who]
        print(f"\n#### Every candidate-{name} mismatch ({len(ms)})\n")
        print("| # | game.turn | attacker -> target | move (hit, crit) | HP before | actual | predicted | cause | evidence (verification) |")
        print("|---|---|---|---|---|---|---|---|---|")
        for i, m in enumerate(ms, 1):
            hit = f"h{m['hit']}" + (", crit" if m["crit"] else "")
            print(f"| {i} | {m['game']}.{m['turn']} | {esc(m['attacker'])} -> {esc(m['target'])} | {m['move']} ({hit}) | "
                  f"{m['hpBefore']} | {m['actual']} | {m['predicted']} | {m['cause'] or 'UNEXPLAINED'} | {esc(m['evidence'])} |")
