"""Independent review of Phase 0 investigation 0.1 (throwaway reviewer diagnostic, not product code).

Re-plays 0.1's two player modes with the original seeds (1,000 games in each of the 12 Champions doubles
formats, master seed = sha256 of the format id, exactly as tools/phase0/inv01_run.py) and records, with
observation-only instrumentation, the battle's true state:
  - at every refused choice ("requestOnly" player, attempt 1): which hidden fact caused it;
  - at every change the "trueLegal" player (attempt 2) made to a request: what the battle really said
    (trapped / disabled value, whether the Pokemon is its side's last active one, whether any switch was
    possible at all).
The harness itself (tools/phase0/inv01_champions_doubles.js) is not changed: an instrumented copy is
written into the output folder; the instrumentation only appends log lines and changes no choice.

Usage (from the project root):
    .venv/bin/python -I tools/phase0/inv01_review.py [--out runs/phase-1/review-0.1] [--games 1000]
"""

import argparse
import collections
import glob
import hashlib
import json
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HARNESS = ROOT / "tools/phase0/inv01_champions_doubles.js"

PATCHES = [
    ("const WATCHDOG_MS = 60_000;", """const WATCHDOG_MS = 60_000;
const REVIEW_LOG = process.env.REVIEW_LOG;
function reviewLog(obj) { if (REVIEW_LOG) fs.appendFileSync(REVIEW_LOG, JSON.stringify(obj) + '\\n'); }
function activeState(side) {
	return side.active.map((p, i) => p ? {slot: i, name: p.name, fainted: p.fainted, trapped: p.trapped,
		maybeTrapped: !!p.maybeTrapped, lastActive: p.isLastActive(),
		disabled: p.moveSlots.filter(ms => ms.disabled).map(ms => ({move: ms.move, disabled: ms.disabled, source: ms.disabledSource || null}))} : null);
}"""),
    ("""	receiveError(error) {
		this.rejected.push(error.message);""", """	receiveError(error) {
		this.rejected.push(error.message);
		try {
			const battle = this.getBattle && this.getBattle();
			const side = battle && battle.sides.find(sd => sd.id === this.reviewSideId);
			reviewLog({kind: 'refusal', format: battle && battle.format.id, turn: battle && battle.turn,
				side: this.reviewSideId, message: error.message, lastChoice: this.sent[this.sent.length - 1],
				active: side ? activeState(side) : null});
		} catch (e) { reviewLog({kind: 'instrumentError', error: String(e)}); }"""),
    ("""	receiveRequest(request) {
		if (!request.wait) this.requests++;""", """	receiveRequest(request) {
		if (request.side) this.reviewSideId = request.side.id;
		if (!request.wait) this.requests++;"""),
    ("""			if (pokemon.trapped && !a.trapped) {""", """			if (pokemon.trapped && !a.trapped) {
				reviewLog({kind: 'patchTrapped', format: battle.format.id, turn: battle.turn, side: side.id, name: pokemon.name,
					trueValue: pokemon.trapped, lastActive: pokemon.isLastActive(), canSwitchIn: battle.canSwitch(side) > 0});"""),
    ("""					a.moves.forEach((m, j) => { if (trulyDisabled[j]) m.disabled = true; });""", """					a.moves.forEach((m, j) => {
						if (trulyDisabled[j] && !m.disabled) {
							const slot = pokemon.moveSlots.find(ms => ms.id === m.id);
							reviewLog({kind: 'patchDisabled', format: battle.format.id, turn: battle.turn, side: side.id, name: pokemon.name,
								move: m.id, trueValue: slot && slot.disabled, source: slot && slot.disabledSource, lastActive: pokemon.isLastActive()});
						}
						if (trulyDisabled[j]) m.disabled = true;
					});"""),
]


def instrumented_copy(out: Path) -> Path:
    s = HARNESS.read_text()
    for old, new in PATCHES:
        assert s.count(old) == 1, f"harness changed; cannot instrument at: {old[:60]!r}"
        s = s.replace(old, new)
    # The copy lives under runs/, so require('pokemon-showdown') resolves to the project's node_modules.
    dst = out / "inv01_instrumented.js"
    dst.write_text(s)
    return dst


def sh(*cmd: str) -> str:
    return subprocess.run(cmd, capture_output=True, text=True, check=False).stdout.strip()


def classify(out: Path, mode: str) -> dict:
    totals = collections.Counter()
    for f in sorted(glob.glob(str(out / mode / "games" / "*.summary.json"))):
        s = json.loads(Path(f).read_text())
        for k in ("finished", "crashes", "hangs", "rejectedChoices", "gamesWithRejected",
                  "patchedHiddenTrapped", "patchedHiddenDisabled"):
            totals[k] += s.get(k, 0)
    events = []
    for f in glob.glob(str(out / mode / "review" / "*.jsonl")):
        events += [json.loads(line) for line in Path(f).read_text().splitlines()]
    cls = collections.Counter()
    for e in events:
        if e["kind"] == "refusal":
            m = e["message"]
            typ = "Unavailable" if m.startswith("[Unavailable") else "Invalid"
            act = [a for a in (e["active"] or []) if a]
            if "trapped" in m:
                by_design = any(a["trapped"] == "hidden" and a["lastActive"] for a in act)
                cls[f"refusal {typ} trapped: " + ("hidden trapping, last active" if by_design else "OTHER")] += 1
            elif "is disabled" in m:
                mm = re.search(r"'s (.+) is disabled", m)
                srcs = sorted({d["source"] or "?" for a in act if a["lastActive"] for d in a["disabled"]
                               if d["disabled"] == "hidden" and mm and d["move"] == mm.group(1)})
                cls[f"refusal {typ} disabled: " + (f"hidden disabling ({', '.join(srcs)}), last active" if srcs else "OTHER")] += 1
            else:
                cls[f"refusal {typ} other: {m}"] += 1
        elif e["kind"] == "patchTrapped":
            cls[f"patch trapped: true={e['trueValue']} lastActive={e['lastActive']} canSwitchIn={e['canSwitchIn']}"] += 1
        elif e["kind"] == "patchDisabled":
            cls[f"patch disabled: true={e['trueValue']} lastActive={e['lastActive']} source={e['source']}"] += 1
        else:
            cls[f"{e['kind']}"] += 1
    return {"totals": dict(totals), "classes": dict(sorted(cls.items()))}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "runs/phase-1/review-0.1"))
    ap.add_argument("--games", type=int, default=1000)
    ap.add_argument("--parallel", type=int, default=4)
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    js = instrumented_copy(out)
    power = [{"label": "start", "batt": sh("pmset", "-g", "batt"), "therm": sh("pmset", "-g", "therm")}]
    subprocess.run(["node", str(js), "formats", str(out / "formats.json")], check=True, cwd=ROOT)
    doubles = [f["id"] for f in json.loads((out / "formats.json").read_text())["champions"]
               if f["gameType"] == "doubles"]
    result = {"formats": doubles, "modes": {}}
    for mode in ("requestOnly", "trueLegal"):
        (out / mode / "games").mkdir(parents=True, exist_ok=True)
        (out / mode / "review").mkdir(parents=True, exist_ok=True)

        def play(fid: str, mode: str = mode) -> int:
            seed = "sodium," + hashlib.sha256(fid.encode()).hexdigest()[:32]
            env = {"REVIEW_LOG": str(out / mode / "review" / f"{fid}.jsonl"), "PATH": sh("sh", "-c", "echo $PATH")}
            return subprocess.run(["node", str(js), "games", fid, str(args.games), seed, str(out / mode / "games"), mode],
                                  cwd=ROOT, env=env, capture_output=True, text=True).returncode

        with ThreadPoolExecutor(max_workers=args.parallel) as ex:
            list(ex.map(play, doubles))
        power.append({"label": f"after {mode}", "batt": sh("pmset", "-g", "batt"), "therm": sh("pmset", "-g", "therm")})
        result["modes"][mode] = classify(out, mode)
    result["power"] = power
    (out / "review.json").write_text(json.dumps(result, indent=1))
    print(json.dumps({m: r for m, r in result["modes"].items()}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
