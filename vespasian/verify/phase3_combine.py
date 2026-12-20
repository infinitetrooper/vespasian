"""Phase 3's combined formal result on build 0b970865ed1f... (user decision 2026-12-18, decisions.md row "Phase 3 after
formal-r4's calculator fix: carry over the 45 passes by an old-vs-new replay; formal run on the rest, rolling").

    python -m vespasian.verify.phase3_combine [--out runs/phase-3/formal-combined]

Three sources, nothing re-run against Showdown:
  - formal-r6 (run seed 7124179905875002433, build 0b97...): every check it ran (3.0c re-scored, accepted by the user
    2026-12-20 "A"); its reg PASS is confirmed by formal-r7-reg.
  - formal-r4 (build 7582855b7a9f...): the 32 passes the identity replay carried over (runs/phase-3/carryover/
    carryover.json: ok, needs_rerun empty, 0 differences in every compared calculator answer). Each carried row keeps
    formal-r4's figures and gets build_hash 0b97... with a 'carried' record naming the replay.
  - 3.16a-c, judged here by Phase 3's own check code (Phase3.c_3_16a/b/c, unchanged) on saved job outputs: the
    narrowing run of formal-r4 (carried as data: 200 jobs, 1,977,014 calculator answers compared, 0 differences) with
    its probability dumps (runs/phase-3/dumps, recomputed here by vespasian.calc.probcheck), and formal-r6's own
    differential (3.14) and speed differential (3.4c) runs where it has them, else formal-r4's carried ones.
Writes verify.json (formal, every check but 3.8 and exit) and refuses to finish if the manifest rule
(vespasian/calc/manifest.py refusal) would refuse it.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from vespasian.calc import manifest as manifestlib
from vespasian.verify import phase3 as p3

RUNS = p3.RUNS_DIR
R4, R6, R7 = RUNS / "formal-r4", RUNS / "formal-r6", RUNS / "formal-r7-reg"
CARRY = RUNS / "carryover" / "carryover.json"
JUDGED_HERE = ("3.16a", "3.16b", "3.16c")


def _load(p: Path) -> dict:
    return json.loads(Path(p).read_text())


def _job_index(v: dict, run_dir: Path) -> dict:
    """name -> (seed, output file) for every finished job of a call (outputs moved into the run's own folder)."""
    out = {}
    for j in v.get("jobs", []):
        if j.get("returncode") != 0 or not j.get("output"):
            continue
        f = run_dir / "jobs" / Path(j["output"]).name
        if f.exists():
            out[j["name"]] = (j.get("seed"), f)
    return out


class SavedPhase3(p3.Phase3):
    """Phase 3's checks reading saved job outputs instead of running jobs. Seeds are the ones those jobs ran with."""

    def __init__(self, out: Path, build: dict, saved: dict, seeds: dict):
        super().__init__(RUNS, run_seed=0, formal=True, build=build)  # RUNS: narrow() reads RUNS/dumps
        self.progress = Path(out) / "progress.jsonl"
        self.taken = set()
        self.saved, self.saved_seeds, self.read = saved, seeds, []

    def seed_for(self, name: str, shard: int = 0) -> int:
        s = self.saved[name][0] if name in self.saved else self.saved_seeds[name]
        self.seeds[name] = s
        return s

    def node_job(self, job, args, *, name, seed, progress_check=None, native=False, target=1):
        if name not in self.saved:
            raise p3.JobError(f"{name}: no saved output to judge from")
        s, f = self.saved[name]
        if s != seed:
            raise p3.JobError(f"{name}: saved job ran with seed {s}, the check asked for {seed}")
        self.read.append(str(f.relative_to(p3.ROOT)))
        self.jobs.append({"name": name, "job": job, "seed": seed, "output": str(f.relative_to(p3.ROOT)), "saved": True})
        return json.loads(f.read_text())


def judge_3_16(out: Path, build: dict, r4: dict, r6: dict) -> dict:
    i4, i6 = _job_index(r4, R4), _job_index(r6, R6)
    saved = {k: v for k, v in i4.items() if k.startswith("3.11:narrow/")}
    for prefix, name in (("3.14:diff/", "3.14:diff"), ("3.4c:speeddiff/", "3.4c:speeddiff")):
        src, sv = (i6, r6) if any(k.startswith(prefix) for k in i6) else (i4, r4)
        saved.update({k: v for k, v in src.items() if k.startswith(prefix)})
    seeds = {**r4.get("seeds", {}), **{k: v for k, v in r6.get("seeds", {}).items()
                                      if k in ("3.14:diff", "3.4c:speeddiff") and any(n.startswith(k + "/") for n in i6)}}
    p = SavedPhase3(out, build, saved, seeds)
    rows = {}
    for cid in JUDGED_HERE:
        t = time.time()
        res = p.fn_for(cid)()
        row = p3._blank(cid)
        row.update(status="pass" if res["ok"] else "fail", measured=p3._jsonable(res["measured"]),
                   counts=p3._jsonable(res.get("counts") or {}), formal=True, build_hash=build["source_hash"],
                   run_seed=r6.get("run_seed"), started=p3._now(), finished=p3._now(),
                   seconds=round(time.time() - t, 2),
                   judged_from={"how": "Phase3.c_" + cid.replace(".", "_") + " on saved job outputs "
                                       "(vespasian/verify/phase3_combine.py)",
                                "narrowing_run": "formal-r4, carried as data by the identity replay",
                                "jobs_read": sorted(set(p.read)), "seeds": dict(p.seeds)})
        rows[cid] = row
    return rows


def combine(out: Path) -> dict:
    build = p3.build_state()
    bh = build["source_hash"]
    if build["addon_hash"] != bh:
        raise SystemExit(f"stale build: addon {build['addon_hash']}, source {bh}")
    r4, r6, r7, carry = _load(R4 / "verify.json"), _load(R6 / "verify.json"), _load(R7 / "verify.json"), _load(CARRY)
    if not carry.get("ok") or carry.get("needs_rerun"):
        raise SystemExit(f"the carry-over replay does not carry everything: {carry.get('needs_rerun')}")
    if carry.get("new_build") != bh:
        raise SystemExit(f"the carry-over replay's new build is not {bh}")
    v = json.loads(json.dumps(r6))
    checks = v["checks"]
    carried = []
    for cid, c in carry["checks"].items():
        if not c.get("carried"):
            continue
        if c.get("differences") != 0:
            raise SystemExit(f"{cid}: carried with {c.get('differences')} differences")
        src = r4["checks"][cid]
        if src.get("status") != "pass" or src.get("formal") is not True:
            raise SystemExit(f"{cid}: formal-r4 row is not a formal pass")
        row = json.loads(json.dumps(src))
        row["carried"] = {"from": "formal-r4", "formal_r4_run_seed": r4.get("run_seed"),
                          "formal_r4_build_hash": src.get("build_hash"),
                          "replay": "runs/phase-3/carryover/carryover.json (identity replay, old vs new build)",
                          "calculator_calls_compared": c.get("calculator_calls_compared"), "differences": 0,
                          "decision": "decisions.md 2026-12-18, Phase 3 after formal-r4's calculator fix"}
        row["build_hash"] = bh
        checks[cid] = row
        carried.append(cid)
    reg7 = r7["checks"]["reg"]
    if reg7.get("status") == "pass" and reg7.get("build_hash") == bh:
        checks["reg"]["confirmed_by"] = {"run": "formal-r7-reg", "run_seed": r7.get("run_seed"),
                                         "seconds": reg7.get("seconds")}
    out.mkdir(parents=True, exist_ok=True)
    checks.update(judge_3_16(out, build, r4, r6))
    v["summary"] = p3._summary(checks)
    v["combined"] = {"at": p3._now(), "how": __doc__.strip().splitlines()[0], "carried": carried,
                     "judged_here": list(JUDGED_HERE), "from_formal_r6": sorted(set(checks) - set(carried) - set(JUDGED_HERE)),
                     "sources": {"formal_r4": str(R4), "formal_r6": str(R6), "formal_r7_reg": str(R7), "carryover": str(CARRY)}}
    reason = manifestlib.refusal(v, bh)
    v["combined"]["manifest_refusal"] = reason
    (out / "verify.json").write_text(json.dumps(v, indent=1) + "\n")
    return v


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m vespasian.verify.phase3_combine")
    ap.add_argument("--out", default=str(RUNS / "formal-combined"))
    a = ap.parse_args(argv)
    v = combine(Path(a.out))
    s = v["summary"]
    print(json.dumps({"pass": s["pass"], "fail": s["failed"], "not_run": s["not_run_ids"],
                      "manifest_refusal": v["combined"]["manifest_refusal"],
                      **{c: v["checks"][c]["status"] for c in JUDGED_HERE}}, indent=1))
    return 0 if v["combined"]["manifest_refusal"] is None else 1


if __name__ == "__main__":
    sys.exit(main())
