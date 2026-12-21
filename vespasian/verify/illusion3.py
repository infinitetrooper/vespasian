"""The focused Illusion re-check of the 2026-12-20/21 leak fix (user decision 2026-12-21, option C: "just limit to
illusion tests only, limited focused test"; docs/decisions.md, "Path to launch: cuts to the formal schedule").

It replaces the full Phase 3 re-runs (3.10b, 3.11a-g, 3.12a-d, 3.15a-d, 3.16a-c at formal counts). The leak fix
changed the state reader (engine/src/calc/state.js) only while an opponent holds an Illusion user, so every other
input is unchanged byte for byte and Phase 3's formal pass carries for them. This re-check plays only games where a
team holds an Illusion user (Zoroark-Hisui, the pool's only one): engine/src/harness/illusion_teams.js forces one
onto a side (p1 in even games, p2 in odd), the other side as the harness normally builds it.

It reuses Phase 3's harnesses and pass marks (vespasian/verify/phase3.py): the narrowing job with the reference
cross-check on (3.10b, 3.11a-c, 3.11f, 3.11g, the real-game part of 3.16a, 3.16b, 3.16c), the state job (3.15a,
3.15b with their existing Illusion exclusions; 3.15a's scenario states too), plus the scripted Illusion unit tests
and a coverage mark (every game held an Illusion user). Counts are the focused ones (`count_mark` returns the asked
count). Seeds are derived from a fresh run seed by name ("illusion3:<name>") and refused if any is in any seed
register or verify.json under the repo's runs folders (main and every worktree) or among the fast tests' seeds.

    python -m vespasian.verify.illusion3 --games 100 --points 1200 --processes 4 --out DIR [--seed S]
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from vespasian.calc import seeds as seedlib
from vespasian.verify import phase3

ROOT = phase3.ROOT
REPO = ROOT.parents[2] if ROOT.parent.name == "worktrees" else ROOT  # the main checkout (worktrees sit in .cache)
PREFIX = "illusion3:"
# the combined hunt's seed ranges (9,300,000+ and 11,0xx,xxx), not all in a register: never used here
RESERVED_RANGES = ((9_300_000, 10_000_000), (11_000_000, 11_100_000))

# the scripted Illusion cases (the leak fix's own tests in full; the Illusion tests of the other files by name)
UNIT_FILES_WHOLE = ["engine/test/calc_hidden_leaks.test.js", "engine/test/calc_illusion_copies.test.js",
                    "engine/test/illusion_teams.test.js"]
UNIT_FILES_NAMED = ["engine/test/calc_state.test.js", "engine/test/calc_core.test.js", "engine/test/calc_facts.test.js",
                    "engine/test/calc_speed.test.js", "engine/test/calc_bot_harness.test.js",
                    "engine/test/bot_inputs_residue.test.js", "engine/test/calc_r2_causes.test.js",
                    "engine/test/calc_merge.test.js", "engine/test/bot_pipeline.test.js"]
UNIT_PATTERN = "Illusion|illusion|disguis|Zoroark"

MARKS = (
    ("coverage", "Every game holds an Illusion user (narrowing and state runs)"),
    ("3.10b", "Probabilities in [0, 1], consistent with ranges, recomputed independently"),
    ("3.11a", "The true spread's bucket is never ruled out"),
    ("3.11b", "Unusual spreads: the guaranteed range contains the truth"),
    ("3.11c", "Contradicted buckets reset to the usage prior"),
    ("3.11f", "Narrowing never changes the guaranteed range"),
    ("3.11g", "Average buckets remaining by turn (information only)"),
    ("3.16a-real", "Bucket damage and Speed equal the reference with that spread (real-game part of 3.16a)"),
    ("3.16b", "Every probability equals the independent recompute (1e-6)"),
    ("3.16c", "Ruled-out buckets equal those ruled out with the reference's values"),
    ("3.15a", "The input equals the battle field by field (Illusion positions, and every scenario state)"),
    ("3.15b", "A battle rebuilt from the input gives the same reference values (existing Illusion exclusions)"),
    ("units", "The scripted Illusion cases (unit tests)"),
)


def used_seeds(roots, fixed=()) -> set[int]:
    """Every seed under `roots` (runs folders): each seeds*.jsonl register's run and derived seeds, and each
    verify.json's run seed and named seeds; plus `fixed`."""
    out = {int(x) for x in fixed}
    for root in roots:
        root = Path(root)
        if not root.is_dir():
            continue
        for reg in root.rglob("seeds*.jsonl"):
            out |= seedlib.SeedRegister(reg).used_all()
        for vf in root.rglob("verify.json"):
            try:
                v = json.loads(vf.read_text())
            except (OSError, ValueError):
                continue
            if isinstance(v.get("run_seed"), int):
                out.add(v["run_seed"])
            for s in (v.get("seeds") or {}).values():
                if isinstance(s, int):
                    out.add(s)
    return out


def all_runs_roots() -> list[Path]:
    roots = [REPO / "runs"]
    wt = REPO / ".cache" / "worktrees"
    if wt.is_dir():
        roots += sorted(p / "runs" for p in wt.iterdir() if (p / "runs").is_dir())
    return roots


def coverage_ok(m: dict, need: int) -> bool:
    """The narrowing run: `need` games played, one forced Illusion pair per game, every game's events read."""
    il = m.get("illusion")
    if not il:
        return False
    return (m.get("games", 0) >= need and il["teams"]["pairs"] == m["games"] and il["events"]["games"] == m["games"]
            and il["events"]["sides"] >= m["games"])


def state_coverage_ok(s: dict) -> bool:
    """The state run: every game played came from a forced Illusion pair (each shard draws every game's pair)."""
    il = s.get("illusion")
    if not il:
        return False
    return (s.get("games", 0) > 0 and il["events"]["games"] == s["games"] and il["events"]["sides"] >= s["games"]
            and il["teams"]["pairs"] >= s["games"] and s.get("illusionSideReads", 0) > 0)


class IllusionCheck(phase3.Phase3):
    def __init__(self, out_dir: Path, run_seed: int, build: dict, *, games: int, points: int, processes: int,
                 taken: set[int]):
        super().__init__(out_dir, run_seed, formal=False, build=build)
        self.processes = processes
        self.n["narrow_games"] = games
        self.n["narrow_per_shard"] = -(-games // processes)
        self.n["state_points"] = points
        self.taken = set(taken)

    def seed_for(self, name: str, shard: int = 0) -> int:
        s = seedlib.derive(self.run_seed, PREFIX + name)
        if s in self.taken or any(lo <= s < hi for lo, hi in RESERVED_RANGES):
            raise seedlib.SeedReused(f"seed {s} derived for {name!r} was already used (or is in the hunt's ranges)")
        self.seeds[name] = s
        return s

    def count_mark(self, cid: str, key: str, asked: int) -> int:
        return asked

    def node_job(self, job: str, args: dict, **kw) -> dict:
        if job in ("narrow", "state"):
            args = {**args, "illusion": 1}
        return super().node_job(job, args, **kw)

    def state(self) -> dict:
        def fn():
            seed = self.seed_for("3.15:state")
            per = -(-self.n["state_points"] // self.processes)
            calls = [{"job": "state", "args": {"points": per, "shard": k, "shards": self.processes},
                      "name": f"3.15:state/s{k}", "seed": seed, "progress_check": f"3.15/s{k}", "native": True}
                     for k in range(self.processes)]
            parts = self.parallel(calls)
            m = phase3.merge_state(parts)
            il: dict = {}
            for p in parts:
                phase3._deep_sum(il, {"teams": p["illusion"]["teams"], "events": p["illusion"]["events"]}
                                 if p.get("illusion") else {})
            m["illusion"] = il or None
            m["games_per_shard"] = [p.get("games") for p in parts]
            return m
        return self.shared("state", fn)

    # ---- marks ------------------------------------------------------------------------------------------
    def c_coverage(self):
        m, s = self.narrow(), self.state()
        ok = coverage_ok(m, self.n["narrow_games"]) and state_coverage_ok(s)
        return phase3._res(ok, {"narrow": {"games": m["games"], "illusion": m.get("illusion")},
                                "state": {"games": s["games"], "points": s["points"],
                                          "illusion_side_reads": s["illusionSideReads"], "illusion": s.get("illusion")}},
                           {"games": m["games"]})

    def c_3_16a_real(self):
        m = self.narrow()
        bv, sv = m["bucketValues"], m["speedValues"]
        ok = (self._narrow_base_ok(m) and bv["compared"] > 0 and bv["mismatches"] == 0 and sv["compared"] > 0
              and sv["mismatches"] == 0)
        return phase3._res(ok, {"bucket_values": bv, "speed_values": sv,
                                "examples": {k: (m.get("examples") or {}).get(k, []) for k in ("bucketValues", "speedValues")}},
                           {"bucket_values": bv["compared"], "speed_values": sv["compared"]})

    def c_units(self):
        def fn():
            whole = self.node_tests(UNIT_FILES_WHOLE, ".")
            named = self.node_tests(UNIT_FILES_NAMED, UNIT_PATTERN)
            return {"whole_files": whole, "illusion_named": named}
        u = self.py_task("units", fn)
        ok = u["whole_files"]["ok"] and u["illusion_named"]["ok"]
        return phase3._res(ok, u, {"tests": u["whole_files"]["tests"] + u["illusion_named"]["tests"]})


MARK_FN = {"coverage": "c_coverage", "3.16a-real": "c_3_16a_real", "units": "c_units"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def run(out_dir: Path, *, games: int, points: int, processes: int, run_seed: int | None = None) -> tuple[dict, int]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    build = phase3.build_state()
    if build["addon_hash"] != build["source_hash"]:
        raise phase3.Refused(f"the addon's build hash {build['addon_hash']} is not the source tree's {build['source_hash']}")
    taken = used_seeds(all_runs_roots(), fixed=phase3.fast_test_seeds())
    run_seed = seedlib.fresh_run_seed() if run_seed is None else int(run_seed)
    if run_seed in taken or any(lo <= run_seed < hi for lo, hi in RESERVED_RANGES):
        raise seedlib.SeedReused(f"run seed {run_seed} was already used")
    chk = IllusionCheck(out_dir, run_seed, build, games=games, points=points, processes=processes, taken=taken)
    # every job seed up front, so a reused seed refuses before anything runs
    names = [f"3.11:narrow/s{k}" for k in range(-(-games // chk.n["narrow_per_shard"]))] + ["3.15:state"]
    for nm in names:
        chk.seed_for(nm)
    chk.seeds = {}
    res = {"what": "focused Illusion re-check of the 2026-12-20/21 leak fix (user decision 2026-12-21, option C)",
           "run_seed": run_seed, "seed_prefix": PREFIX, "seeds_checked_against": len(taken),
           "counts": {"games": games, "points": points, "processes": processes,
                      "narrow_per_shard": chk.n["narrow_per_shard"]},
           "build": build, "git": phase3.git_info(), "node": platform.node(), "started": _now(), "marks": {}}
    path = out_dir / "result.json"
    t0 = time.time()
    for mid, title in MARKS:
        fn = getattr(chk, MARK_FN.get(mid, "c_" + mid.replace(".", "_")))
        started = time.time()
        try:
            r = fn()
            status = "pass" if r["ok"] else "fail"
        except Exception as e:  # noqa: BLE001 - recorded as an error, never a pass
            import traceback
            r = {"ok": False, "measured": {"error": repr(e), "traceback": traceback.format_exc()[-4000:]}}
            status = "error"
        res["marks"][mid] = {"title": title, "status": status, "seconds": round(time.time() - started, 1), **r}
        res["seeds"] = dict(chk.seeds)
        res["jobs"] = chk.jobs
        path.write_text(json.dumps(res, indent=1, default=phase3._jsonable) + "\n")
        phase3._log(f"  {mid}: {status}")
    res["finished"] = _now()
    res["seconds"] = round(time.time() - t0, 1)
    res["all_pass"] = all(m["status"] == "pass" for m in res["marks"].values())
    res["errors_seen"] = chk.seen
    path.write_text(json.dumps(res, indent=1, default=phase3._jsonable) + "\n")
    return res, 0 if res["all_pass"] else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m vespasian.verify.illusion3")
    ap.add_argument("--games", type=int, required=True)
    ap.add_argument("--points", type=int, required=True)
    ap.add_argument("--processes", type=int, default=4)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--seed", type=int, default=None)
    a = ap.parse_args(argv)
    res, code = run(a.out, games=a.games, points=a.points, processes=a.processes, run_seed=a.seed)
    print(json.dumps({k: res[k] for k in ("run_seed", "all_pass", "seconds")}
                     | {"marks": {k: v["status"] for k, v in res["marks"].items()}}))
    return code


if __name__ == "__main__":
    os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
    sys.exit(main())
