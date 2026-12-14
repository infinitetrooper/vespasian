"""Phase 0, investigation 0.1 driver (throwaway measurement script, not product code).

1. Lists every Champions format from Showdown's own format data (node helper `formats`).
2. Runs the detector self-test (an invalid choice must be counted).
3. Plays N random-vs-random games in every Champions doubles format, 4 formats at a time
   (one Node process per format), each format with its own fixed master seed.
4. Aggregates, applies the 0.1 trust check and writes summary.json + tables.md.

Usage (from the project root):
    .venv/bin/python tools/phase0/inv01_run.py [--games 1000] [--out runs/phase-0/inv01]
"""

import argparse
import hashlib
import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NODE_SCRIPT = ROOT / "tools/phase0/inv01_champions_doubles.js"
SHOWDOWN = ROOT / "node_modules/pokemon-showdown"


def sh(*cmd: str) -> str:
    return subprocess.run(cmd, capture_output=True, text=True, check=False).stdout.strip()


def power_snapshot(label: str) -> dict:
    return {
        "label": label,
        "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "pmset_batt": sh("pmset", "-g", "batt"),
        "pmset_therm": sh("pmset", "-g", "therm"),
    }


def master_seed(formatid: str) -> str:
    # fixed, reproducible per-format master seed (sha256 of the format id)
    return "sodium," + hashlib.sha256(formatid.encode()).hexdigest()[:32]


def is_candidate(f: dict) -> bool:
    # B1 candidates: single-game (not Bo3) Champions VGC doubles formats.
    return f["gameType"] == "doubles" and "VGC" in f["name"] and not f["bestOf"]


def run_format(formatid: str, n: int, out: Path, mode: str) -> dict:
    seed = master_seed(formatid)
    t0 = time.time()
    p = subprocess.run(
        ["node", str(NODE_SCRIPT), "games", formatid, str(n), seed, str(out / "games"), mode],
        capture_output=True, text=True, cwd=ROOT,
    )
    summary_file = out / "games" / f"{formatid}.summary.json"
    summary = json.loads(summary_file.read_text()) if summary_file.exists() else None
    return {
        "formatid": formatid, "seed": seed, "exit": p.returncode, "stdout": p.stdout.strip(),
        "stderr": p.stderr.strip()[-4000:], "wall_s": round(time.time() - t0, 1), "summary": summary,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--games", type=int, default=1000)
    ap.add_argument("--out", default=str(ROOT / "runs/phase-0/inv01"))
    ap.add_argument("--parallel", type=int, default=4)
    ap.add_argument("--player", choices=["requestOnly", "trueLegal"], default="trueLegal")
    args = ap.parse_args()
    out = Path(args.out)
    (out / "games").mkdir(parents=True, exist_ok=True)

    meta = {
        "started": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "showdown_package_version": json.loads((SHOWDOWN / "package.json").read_text())["version"],
        "showdown_dependency_spec": json.loads((ROOT / "package.json").read_text())["dependencies"]["pokemon-showdown"],
        "node": sh("node", "--version"),
        "games_per_format": args.games,
        "player_mode": args.player,
        "parallel_processes": args.parallel,
        "other_heavy_processes_at_start": sh("sh", "-c", "ps -Ao pcpu,comm -r | head -6"),
        "power": [power_snapshot("start")],
    }

    fmt_file = out / "champions-formats.json"
    subprocess.run(["node", str(NODE_SCRIPT), "formats", str(fmt_file)], check=True, cwd=ROOT)
    formats = json.loads(fmt_file.read_text())
    meta["formats_total"] = formats["totalFormats"]
    champions = formats["champions"]
    doubles = [f for f in champions if f["gameType"] == "doubles"]

    st = subprocess.run(["node", str(NODE_SCRIPT), "selftest"], capture_output=True, text=True, cwd=ROOT)
    meta["selftest"] = {"exit": st.returncode, "stdout": st.stdout.strip()}
    print(st.stdout.strip())

    with ThreadPoolExecutor(max_workers=args.parallel) as ex:
        runs = list(ex.map(lambda f: run_format(f["id"], args.games, out, args.player), doubles))
    meta["power"].append(power_snapshot("end"))
    meta["finished"] = datetime.now(timezone.utc).isoformat(timespec="seconds")

    rows = []
    for f, r in zip(doubles, runs):
        s = r["summary"] or {}
        passed = (
            r["exit"] == 0 and s.get("finished") == args.games and s.get("crashes") == 0
            and s.get("rejectedChoices") == 0 and s.get("hangs") == 0
        )
        rows.append({"format": f, "run": r, "trust_pass": passed, "candidate": is_candidate(f)})
        print(r["stdout"] or r["stderr"][-500:])

    result = {
        "meta": meta,
        "rows": rows,
        "candidates_all_pass": all(x["trust_pass"] for x in rows if x["candidate"]),
        "all_doubles_pass": all(x["trust_pass"] for x in rows),
        "selftest_pass": st.returncode == 0,
    }
    (out / "summary.json").write_text(json.dumps(result, indent=1))
    (out / "tables.md").write_text(tables(champions, rows, args.games, args.player))
    print(f"candidates pass: {result['candidates_all_pass']}; all doubles pass: {result['all_doubles_pass']}; "
          f"selftest: {result['selftest_pass']}")
    return 0 if result["candidates_all_pass"] and result["selftest_pass"] else 1


def tables(champions: list, rows: list, n: int, mode: str) -> str:
    L = ["### Champions formats (from Dex.formats / getRuleTable)", "",
         "| id | name | game type | team size | bring/pick | best of | team gen | open team sheets | mod | section | ladder-visible |",
         "|---|---|---|---|---|---|---|---|---|---|---|"]
    for f in champions:
        size = f"{f['minTeamSize']}" if f["minTeamSize"] == f["maxTeamSize"] else f"{f['minTeamSize']}-{f['maxTeamSize']}"
        pick = f"bring {f['maxTeamSize']}, pick {f['pickedTeamSize']}" if f["pickedTeamSize"] else "all"
        L.append(f"| {f['id']} | {f['name']} | {f['gameType']} | {size} | {pick} | {f['bestOf'] or 1} | "
                 f"{f['teamGenerator'] or '-'} | {f['openTeamSheets']} | {f['mod']} | {f['section']} | "
                 f"{'yes' if f['searchShow'] else 'no'} |")
    L += ["", "### Rules of the doubles formats (declared ruleset / banlist)", "",
          "| id | ruleset | banlist |", "|---|---|---|"]
    for f in champions:
        if f["gameType"] != "doubles":
            continue
        L.append(f"| {f['id']} | {', '.join(f['ruleset'])} | {', '.join(f['banlist']) or '-'} |")
    L += ["", f"### {n} random-vs-random games per doubles format (player mode: {mode})", "",
          "| format | B1 candidate | finished | P1 wins | P2 wins | ties | turn-limit ties | crashes | hangs | "
          "rejected choices (games) | hidden trapped / disabled facts the player was given | bigerror lines | "
          "team preview games | turns median / mean / max | mega events (games with one) | other mechanic events | trust check |",
          "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for x in rows:
        s = x["run"]["summary"] or {}
        ev = dict(s.get("mechanicEvents", {}))
        mega = ev.pop("mega", 0)
        ts = s.get("turnStats", {})
        L.append(
            f"| {x['format']['id']} | {'yes' if x['candidate'] else 'no'} | {s.get('finished')}/{n} | "
            f"{s.get('winnerP1')} | {s.get('winnerP2')} | {s.get('ties')} | {s.get('turnLimitTies')} | "
            f"{s.get('crashes')} | {s.get('hangs')} | {s.get('rejectedChoices')} ({s.get('gamesWithRejected')}) | "
            f"{s.get('patchedHiddenTrapped')} / {s.get('patchedHiddenDisabled')} | {s.get('bigerrorLines')} | "
            f"{s.get('teamPreviewGames')} | {ts.get('median')} / {ts.get('mean', 0):.1f} / {ts.get('max')} | "
            f"{mega} ({s.get('gamesWithMechanicEvent')}) | {json.dumps(ev) if ev else 'none'} | "
            f"{'PASS' if x['trust_pass'] else 'FAIL'} |")
    L += ["", "### Team construction (formats without their own generator)", "",
          "| format | master seed | teams built | candidate sets drawn | sets rejected (illegal / clause) | full teams rejected by validateTeam |",
          "|---|---|---|---|---|---|"]
    for x in rows:
        s = x["run"]["summary"] or {}
        tb = s.get("teamBuilder")
        if isinstance(tb, dict):
            L.append(f"| {x['format']['id']} | `{x['run']['seed']}` | {tb['teamsBuilt']} | {tb['candidateSets']} | "
                     f"{tb['setsRejected']} | {tb['teamsRejected']} |")
        else:
            L.append(f"| {x['format']['id']} | `{x['run']['seed']}` | format's own generator ({x['format']['teamGenerator']}) | - | - | - |")
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    sys.exit(main())
