"""The facts that tools/v2/smoke.sh checks after a step: python tools/v2/smoke_check.py FOLDER WHAT [PID].

WHAT: universe, pack, wait-for-kill (needs the run's PID), training, status, export, benchmark or soak. The last line says
what was found; the exit code is 1, with the fact named, when something is not as it must be.
"""
from __future__ import annotations

import json
import math
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
FORMS = 289
KILL_WAIT_S = 1500


class Wrong(Exception):
    pass


def need(ok, what: str) -> None:
    if not ok:
        raise Wrong(what)


def load(path):
    return json.loads(Path(path).read_text())


def universe(s: Path) -> str:
    u = load(s / "universe.json")
    need(len(u["species"]) == FORMS, f"{len(u['species'])} forms, not {FORMS}")
    return f"{FORMS} forms"


def pack(s: Path) -> str:
    from vespasian.teambuilder import pack as packs
    from vespasian.teambuilder.universe import load as load_universe

    p, u = packs.load(s / "pack" / "pack.json.gz"), load_universe(s / "pack" / "universe.json")
    problems = packs.check(p, u)
    need(problems == [], f"pack.check: {problems[:5]}")
    seen = {f for t in p["teams"] if t["split"] == "train" for f in t["forms"]}
    need(len(seen) == FORMS, f"{FORMS - len(seen)} forms are in no train team")
    need(p["judge"]["stand_in"] is True and p["builder"]["pack"]["test"] is True, "the pack does not say that it is a test pack")
    return f"pack.check is empty, every form is in a train team; {json.dumps(p['counts'], sort_keys=True)}"


def _league(run: Path) -> dict:
    try:
        return load(run / "league.json")
    except (OSError, ValueError):
        return {}


def wait_for_kill(s: Path, pid: int) -> str:
    """Returns once the run has recorded its first gate check, saved, and made a learner update after the save."""
    t0 = time.monotonic()
    while time.monotonic() - t0 < KILL_WAIT_S:
        league = _league(s / "run")
        if league.get("checks"):
            need(len(league["checks"]) == 1, "the run was already past its first check")
            need(any((s / "run" / "rolling").iterdir()), "nothing was saved yet")
            at = {"updates": league["trainer"]["updates"], "check": league["checks"][0]}
            (s / "at-the-kill.json").write_text(json.dumps(at))
            return f"check 1 is recorded after {at['updates']} updates"
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            raise Wrong("the run ended before its first check") from None
        time.sleep(0.5)
    raise Wrong(f"no gate check after {KILL_WAIT_S} s")


def training(s: Path) -> str:
    run, before = s / "run", load(s / "at-the-kill.json")
    league = _league(run)
    st, checks = league["trainer"], league["checks"]
    need(len(checks) == 2, f"{len(checks)} gate checks, not 2")
    need(checks[0] == before["check"], "the check recorded before the kill is not the one in the record now")
    need(st["updates"] >= 3 and st["updates"] > before["updates"], f"{st['updates']} updates ({before['updates']} at the kill)")
    need(st["skipped"] == 0, f"{st['skipped']} updates were skipped")
    kinds = st["games_by_sheets"]
    need(kinds["open"] > 0 and kinds["closed"] > 0, f"training games by sheets: {kinds}")
    rows = [json.loads(x) for x in (run / "metrics" / "losses.jsonl").read_text().splitlines()]
    numbers = [v for r in rows for v in r["value"].values() if isinstance(v, (int, float))]
    need(len(rows) >= 3 and numbers and all(map(math.isfinite, numbers)), "a loss is missing or not finite")
    for c in checks:
        slices = c["vs_best"]["slices"]
        need(all(slices[k]["games"] == 4 for k in ("open", "closed")), f"check {c['check']}: slices {slices}")
        need(set(c["yardstick_detail"]) == {"random", "maxdamage"}, f"check {c['check']}: yardsticks {sorted(c['yardstick_detail'])}")
        need(all(y["slices"][k]["games"] == 4 for y in c["yardstick_detail"].values() for k in ("open", "closed")),
             f"check {c['check']}: a yardstick lacks a slice")
    alerts = sorted(p.name for p in (run / "alerts").glob("*.json")) if (run / "alerts").is_dir() else []
    need(not alerts, f"alerts: {alerts}")
    need(any(" resumed " in x for x in (run / "run.log").read_text().splitlines()), "run.log does not say that the run was resumed")
    from vespasian.league import versions

    stored = sorted(p for p in (run / "iterations").glob("I*.pt") if p.name.count(".") == 1)
    names = [f"I{r['version']}.pt" for r in league["records"]]
    need("I0.pt" in names and [p.name for p in stored] == sorted(names), f"the iterations are {[p.name for p in stored]}, the record says {names}")
    for p in stored:
        model, meta = versions.load_version(p)
        need(model.open_only is False and meta["schema_version"].startswith("phase4-schema2:"), f"{p.name}: {meta['schema_version']}")
    return (f"killed after {before['updates']} updates and went on to {st['updates']}; training games {kinds}; 2 checks with both "
            f"slices and both yardsticks; {', '.join(p.name for p in stored)} load")


def status(s: Path) -> str:
    text = (s / "logs" / "status.log").read_text()
    line = next((x for x in text.splitlines() if "md-v2" in x), None)
    need(line and "50%" in line, f"the status screen does not name the model and its sheets:\n{text}")
    need(any("Sheets" in x or "sheets" in x for x in text.splitlines()), "no line about the sheets")
    return line.strip()


def export(s: Path) -> str:
    from vespasian import models
    from vespasian.league.export import load_model_file

    settings = models.load(s / "run" / "settings.json")
    model, meta = load_model_file(s / "export" / "md-v2-smoke.safetensors")
    need(meta["input_profile"] == models.profile(settings), "the file's input_profile is not the settings'")
    need(meta["settings_sha256"] == models.settings_sha256(settings), "the file's settings_sha256 is not the settings'")
    need(meta["input_profile"]["name"] == "md-v2" and meta["input_profile"]["closed"] == "believed", str(meta["input_profile"]))
    need(model.open_only is False, "the model is marked open-only")
    return f"loads back; profile {meta['input_profile']['name']}, settings {meta['settings_sha256'][:12]}"


def benchmark(s: Path) -> str:
    r = load(s / "bench" / "benchmark.json")
    for name, m in (("the benchmark", r), ("the pack match", r["pack"])):
        need((m["games"], m["of"], m["tainted"]) == (8, 8, 0), f"{name}: {m['games']} of {m['of']} games, {m['tainted']} tainted")
    names = [r["seats"][x]["profile"]["name"] for x in "AB"]
    need(names == ["md-v2", "md-v1"], f"the inputs were {names}")
    need(r["pack"]["problems"] == [], f"the pack match: {r['pack']['problems']}")
    # a rehearsal is never valid, for these reasons and no other
    rest = [p for p in r["problems"] if not any(k in p for k in (
        "a rehearsal: 4 pairs", "seed was given by hand", "opponent_weights_sha256 is null", "I0 is not the current best",
        "the opponent: not shown to be the best version of its training run: no readable league.json",
        "in verify mode", "uncommitted changes", "are not those of models/md-v2.json", "a stand-in judge ("))]
    need(rest == [], f"the benchmark: {rest}")
    need(any("a stand-in judge (" in p for p in r["problems"]), "the benchmark did not name the pack's stand-in judge")
    first = (s / "logs" / "benchmark.log").read_text()
    need("VERDICT: NOT VALID" in first and r["verdict"] == "NOT VALID", f"the verdict is {r['verdict']}")
    return f"8 + 8 games, 0 tainted, inputs {names[0]} against {names[1]}, VERDICT: {r['verdict']} (a rehearsal)"


def soak(s: Path) -> str:
    r = load(s / "soak.json")
    bad = {k: r[k] for k in ("unplayable", "discarded", "tainted", "other_teams")}
    need(r["finished"] == r["games"] and not any(bad.values()), f"{r['finished']} of {r['games']} games, {bad}, {r['causes']}")
    return f"{r['finished']} of {r['games']} closed games finished, {bad}"


WHAT = {"universe": universe, "pack": pack, "wait-for-kill": wait_for_kill, "training": training, "status": status,
        "export": export, "benchmark": benchmark, "soak": soak}


def main(argv) -> int:
    folder, what, *rest = argv
    try:
        print(WHAT[what](Path(folder), *map(int, rest)))
    except (Wrong, OSError, KeyError, TypeError, ValueError) as e:
        print(f"{what}: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
