"""TEST TOOL ONLY: games of the bot with a look-ahead against the scripted opponent, on a local server, and a report made from
its records (docs/verification/look-ahead/LA5.md). Everything stays on 127.0.0.1.

    PYTHONPATH=.:showdown-live python -m livetest.look_ahead_check --league DIR --model N --out DIR --games 20
        [--look-ahead depth=2] [--closed] [--seed S] [--calc-mode verify] [--record-inputs]

Prints one JSON object: games, errors, the turns looked ahead and the reasons of the others, the time from the server's request
to the bot's answer (`looks_ms`: turns with a look-ahead; `turns_ms`: all with a choice), `late` (a look-ahead was begun and
the answer came after budget_ms),
`records_differ` (what the client played is not what the brain wrote down), and the one-pass report's verdict (5.12). It exits
with 1 when a game has an error, an answer is late or records differ.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEAMS = ROOT / "engine" / "test" / "fixtures" / "bot-teams" / "legal.json"


def _lines(folder, name):
    return [(f.parent.name, json.loads(x)) for f in sorted(Path(folder).glob(f"games/*/{name}")) for x in f.read_text().splitlines()]


def _times(ms) -> dict | None:
    ms = sorted(ms)
    return ms and {"count": len(ms), "mean": round(sum(ms) / len(ms)), "p50": ms[len(ms) // 2],
                   "p95": ms[min(len(ms) - 1, int(0.95 * len(ms)))], "max": ms[-1]} or None


def report(out, brain, budget_ms: int) -> dict:
    from vespasian.model5.onepass import one_pass_report

    decisions = [(g, r) for g, r in _lines(out, "decisions.jsonl") if r["n"] > 1]
    odds = {(g, o["q"]): o for g, o in _lines(out, "odds.jsonl")}
    looks = [r for _, r in decisions if r.get("look_ahead")]
    looked = [r for r in looks if not r["look_ahead"]["reason"]]
    differ = []
    for g, r in decisions:
        o, look = odds.get((g, r["q"])), r.get("look_ahead")
        if (o is None or o["i"] != r["i"] or o["value"] != r["value"] or bool(look) != ("look_ahead" in o)
                or (look and (bool(look["reason"]) != bool(o["look_ahead"]["reason"]) or (look["reason"] and r["i"] != look["raw"])))):
            differ.append([g, r["q"]])
    results = [json.loads(f.read_text()) for f in Path(out).glob("games/*/result.json")]
    return {"games": len(results), "sheets": Counter(r["sheets"] for r in results), "ended": Counter(r["ended"] for r in results),
            "decisions": len(decisions), "turns": len(looks), "looked_ahead": len(looked),
            "reasons": Counter(r["look_ahead"]["reason"] for r in looks if r["look_ahead"]["reason"]),
            "cut": Counter(o["look_ahead"].get("cut") for o in odds.values() if not (o.get("look_ahead") or {"reason": 1})["reason"]),
            "other_move": sum(r["i"] != r["look_ahead"]["raw"] for r in looked),
            "looks_ms": _times([r["reply_ms"] for r in looked]), "turns_ms": _times([r["reply_ms"] for _, r in decisions if not r["preview"]]),
            "late": sum(r["reply_ms"] > budget_ms and "rows" in r["look_ahead"] for r in looks), "records_differ": differ,
            "one_pass": one_pass_report(brain.counter, brain.played)["passed"]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--league", required=True)
    ap.add_argument("--model", default="latest")
    ap.add_argument("--out", required=True)
    ap.add_argument("--games", type=int, default=20)
    ap.add_argument("--look-ahead", default="depth=2")
    ap.add_argument("--closed", action="store_true", help="the opponent refuses open team sheets")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--calc-mode", default="verify")
    ap.add_argument("--record-inputs", action="store_true")
    a = ap.parse_args(argv)
    os.environ["SHOWDOWN_LIVE_LOOPBACK_ONLY"] = "1"
    from livetest.session import LocalSession

    s = LocalSession(a.out, model=a.model, league=a.league, calc_mode=a.calc_mode, seed=a.seed, look_ahead=a.look_ahead,
                     record_inputs=a.record_inputs)
    s.start(timeout=120)
    try:
        r = subprocess.run(["node", "showdown-live/livetest/bot_standin.js", "--port", str(s.info["server_port"]), "--bot", "Vespasian",
                            "--games", str(a.games), "--seed", str(a.seed), "--teams", str(TEAMS), *(["--deny-sheets"] if a.closed else [])],
                           cwd=ROOT, capture_output=True, text=True)
        done = json.loads(r.stdout.splitlines()[-1]) if r.stdout else {"stderr": r.stderr[-2000:]}
    finally:
        left = s.stop()["left"]
    stats = [json.loads(x) for x in (Path(a.out) / "bot.log").read_text().splitlines() if x.startswith('{"event":"stats"')][-1:]
    out = {"standin": done, "client": stats[0] if stats else None, "left": left,
           **report(a.out, s.brain, s.brain.looks.cfg["budget_ms"] if s.brain.looks else 5000)}
    print(json.dumps(out, indent=1))
    bad = (r.returncode or done.get("errors") or done.get("invalid") or done.get("timeouts") or out["late"] or out["records_differ"] or left
           or out["games"] != a.games or not stats or stats[0]["errors"] or stats[0]["defaults"] or stats[0]["timeouts"] or not out["one_pass"])
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
