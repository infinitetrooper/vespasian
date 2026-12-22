"""The encoder, history, dictionary, description-vector, name-hiding, shuffle, coverage, narrowing, exposure and speed
checks of `verify phase-4` (4.7-4.27 apart from the generator's), built in the merge step. Phase4
(vespasian/verify/phase4.py) inherits these methods; each returns _res(ok, measured, counts).

Two kinds of check:
  - whole-file checks (the schema, the scripted positions, the dictionary, the vectors, the archetype file, 4.18):
    the fast tests that define them are run here as they are (pytest / node --test, one process, by test name), so the
    formal call runs exactly what the fast suite runs, on the committed files; their counts and output are recorded;
  - counted checks (4.7b, 4.9, 4.10, 4.12, 4.14, 4.15, 4.20, 4.24, 4.25b, 4.26, 4.27): positions come from
    engine/tools/positions4.js (sample, mirror, pairs) on seeds derived from the call's run seed, streamed and encoded
    here with vespasian.encoder.Encoder4; formal counts from thresholds4.py, development counts in DEV4 below.
Shard seeds are derived from the registered job seed (seedlib.derive(job_seed, "shard<i>")), so every position of a
call follows from its run seed.
"""
from __future__ import annotations

import concurrent.futures
import json
import math
import os
import re
import subprocess
import sys
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np

from vespasian.calc import seeds as seedlib
from vespasian.calc.progress import ProgressWriter
from vespasian.config import FROZEN
from vespasian.verify.thresholds4 import THRESHOLDS as T

ROOT = Path(__file__).resolve().parents[2]
POSITIONS = "engine/tools/positions4.js"

# Development counts (a count mark applies to the asked count in a dev call; formal counts are the marks).
DEV4 = {
    "sample_games": 16, "sample_decisions": 300, "closed_games": 4, "closed_decisions": 60, "mirror": 30,
    "pairs_detail": 8, "spread_at": {"preview": 4, "turn1": 4, "after5": 4}, "spread_observed": 8, "unobserved": 12,
    "names_games": 10_000, "shuffle_games": 10_000, "narrow_games": 2, "mask_decisions": 200, "shuffle_decisions": 100,
    "rsenc_positions": 2_000, "rsenc_match_decisions": 20_000,
}
# Job seeds this module derives from the run seed (registered up front by a dev call; checked by a formal call).
JOB_SEEDS4 = ("sample:open", "sample:closed", "mirror", "pairs:item", "pairs:move", "pairs:ability",
              *(f"pairs:spread:{m}:{a}" for m in ("open", "closed") for a in ("preview", "turn1", "after5")),
              "pairs:spread-observed", "pairs:unobserved", "names", "shuffle", "narrow", "bench", "rsenc",
              "rsenc:match")
NARROW_SHARD = 100  # games per gen_narrow.js process
# 4.20 runs at most this many gen_narrow.js shards at once, formal and dev (user decision 2026-12-20, decisions.md:
# 0.22 games/s on 4 processes against 0.13 on 8). A shard's seed comes from its shard number alone, so the count
# cannot change a result.
NARROW_PROCESSES = 4
RSENC_SHARD = 12_500  # decisions per encoder_identity.js process (4.28a)
SAMPLE_SHARD = 250  # games per positions4.js sample process


def _res(ok: bool, measured, counts=None, note: str | None = None) -> dict:
    out = {"ok": bool(ok), "measured": measured, "counts": counts or {}}
    if note:
        out["note"] = note
    return out


def _junit(path: Path) -> dict:
    if not path.exists():
        return {"tests": 0, "failures": 0, "errors": 0, "skipped": 0, "failed": []}
    root = ET.parse(path).getroot()
    suites = [root] if root.tag == "testsuite" else list(root)
    out = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0, "failed": []}
    for s in suites:
        for k in ("tests", "failures", "errors", "skipped"):
            out[k] += int(s.get(k, 0))
        for case in s.iter("testcase"):
            if case.find("failure") is not None or case.find("error") is not None:
                out["failed"].append(f"{case.get('classname')}::{case.get('name')}")
    return out


def order_only_lock(name: str, a: dict, b: dict) -> bool:
    """4.15b: whether two views' column `name` differs only by what the turn's visible order decides. Encore, Disable and
    Taunt last one turn more or less depending on whether their target still acts in the turn they land (Showdown's
    queue.willMove; obs4/history.js onStart): the same Pokémon under the same locks, exactly one turn apart."""
    kinds = {f"lock_{k}_turns_left": k for k in ("encore", "disable", "taunt")}
    if name not in kinds:
        return False
    kind, seen = kinds[name], False
    ma, mb = a["history"]["mons"], b["history"]["mons"]
    if set(ma) != set(mb):
        return False
    for m in ma:
        la, lb = ma[m]["locks"].get(kind), mb[m]["locks"].get(kind)
        if la == lb:
            continue
        if not la or not lb or la.get("move") != lb.get("move") or abs(la["turnsLeft"] - lb["turnsLeft"]) != 1:
            return False
        seen = True
    return seen


class Phase4Checks:
    """Mixin for vespasian.verify.phase4.Phase4 (uses self.out, self.formal, self.processes, self.seed_for,
    self.shared, self.jobs, self.lock, self.progress, self.run_seed)."""

    # ---- helpers ------------------------------------------------------------------------------------------
    def n4(self, key):
        return DEV4[key]

    def encoder(self):
        def make():
            from vespasian.encoder import Encoder4, schema
            return {"enc": Encoder4(), "schema": schema.build(), "lock": threading.Lock()}
        return self.shared("encoder", make)

    def tests(self, name: str, *, py: list[str] | None = None, k: str | None = None, node: list[str] | None = None,
              pattern: str | None = None) -> dict:
        """Runs fast tests as they are (pytest without workers; node --test one file at a time) and records counts."""
        logs = self.out / "tests"
        logs.mkdir(parents=True, exist_ok=True)
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", name)
        res: dict = {"ok": True}
        if py:
            xml = logs / f"{safe}.junit.xml"
            argv = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={xml}", *py]
            if k:
                argv += ["-k", k]
            t = time.time()
            p = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True)
            (logs / f"{safe}.pytest.log").write_text(p.stdout + "\n" + p.stderr)
            j = _junit(xml)
            j.update(returncode=p.returncode, seconds=round(time.time() - t, 1), args=py + ([f"-k {k}"] if k else []))
            res["pytest"] = j
            res["ok"] &= p.returncode == 0 and j["tests"] > 0 and j["failures"] == 0 and j["errors"] == 0
        if node:
            argv = ["node", "--test", "--test-concurrency=1", "--test-reporter=tap"]
            if pattern:
                argv.append(f"--test-name-pattern={pattern}")
            argv += node
            t = time.time()
            p = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True)
            (logs / f"{safe}.node.log").write_text(p.stdout + "\n" + p.stderr)
            num = lambda key: int((re.findall(rf"^# {key} (\d+)", p.stdout, re.M) or ["0"])[-1])
            failed = re.findall(r"^not ok \d+ - (.*)$", p.stdout, re.M)
            res["node"] = {"tests": num("tests"), "pass": num("pass"), "fail": num("fail"), "failed": failed[:20],
                           "returncode": p.returncode, "seconds": round(time.time() - t, 1), "files": node,
                           "pattern": pattern}
            res["ok"] &= p.returncode == 0 and num("tests") > 0 and num("fail") == 0
        return res

    def stream(self, args: list, fn, *, name: str, check: str, target: int | None = None) -> int:
        """Runs positions4.js with args and calls fn(row) for each JSON line as it arrives; returns the line count."""
        argv = ["node", POSITIONS, *map(str, args)]
        logf = self.out / "logs" / (re.sub(r"[^A-Za-z0-9_.-]+", "_", name) + ".log")
        logf.parent.mkdir(parents=True, exist_ok=True)
        prog = ProgressWriter(self.progress, check, self.run_seed, target, None, every_s=T["4.0c"]["progress_every_s"])
        started = time.time()
        n = 0
        with open(logf, "w") as err:
            p = subprocess.Popen(argv, cwd=ROOT, stdout=subprocess.PIPE, stderr=err, text=True, bufsize=1 << 20)
            try:
                for line in p.stdout:
                    if not line.strip():
                        continue
                    fn(json.loads(line))
                    n += 1
                    prog.update(n)
            finally:
                p.stdout.close()
                rc = p.wait()
        prog.close(n)
        ended = time.time()
        frozen = None
        for ln in logf.read_text().splitlines():
            if ln.startswith("frozen {"):
                frozen = json.loads(ln[len("frozen "):])
        rec = {"name": name, "job": "positions4", "seed": None, "frozen": frozen, "progress_check": check, "started": started,
               "ended": ended, "seconds": round(ended - started, 2), "returncode": rc,
               "log": str(logf.relative_to(ROOT)) if logf.is_relative_to(ROOT) else str(logf), "args": argv[2:]}
        with self.lock:
            self.jobs.append(rec)
        if rc != 0:
            raise RuntimeError(f"{' '.join(argv)} failed (exit {rc}): {logf.read_text()[-1500:]}")
        return n

    def run_parallel(self, calls, max_workers: int | None = None):
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers or self.processes) as ex:
            return [f.result() for f in [ex.submit(c) for c in calls]]

    # ---- the open-sheet sample: 4.7b, 4.9, 4.12, 4.24b, 4.26b -------------------------------------------
    def _tensor_rules(self, sch):
        """Per tensor: column masks for the 4.9 range / category checks and the 4.12 markers."""
        rules = {}
        markers = {(f["group"], f["marker"]) for f in sch["fields"] if f.get("marker")}
        for t, spec in sch["tensors"].items():
            c = spec["shape"][-1]
            rules[t] = {"lo": np.full(c, -np.inf), "hi": np.full(c, np.inf), "num": np.zeros(c, bool),
                        "cat": np.zeros(c, bool), "dict": np.zeros(c, bool), "marker": np.zeros(c, bool),
                        "name_id": np.zeros(c, bool), "mask": spec.get("rows_mask")}
        for f in sch["fields"]:
            r, col = rules[f["tensor"]], f["column"]
            if f["kind"] == "cat":
                r["cat"][col] = True
                if f["vocab"] in ("species", "moves", "items", "abilities", "types"):
                    r["dict"][col] = True
            else:
                r["num"][col] = True
                r["lo"][col], r["hi"][col] = f["range"]
            if (f["group"], f["name"]) in markers:
                r["marker"][col] = True
            if f["name_id"]:
                r["name_id"][col] = True
        return rules

    def sample(self, rules_mode: str) -> dict:
        key = f"sample:{rules_mode}"

        def go():
            E = self.encoder()
            enc, sch = E["enc"], E["schema"]
            from vespasian.encoder import shuffle_position
            want_shapes = {k: tuple(v) for k, v in enc.shapes().items()}
            tr = self._tensor_rules(sch)
            open_mode = rules_mode == "open"
            if self.formal:
                games = T["4.9"]["games"] if open_mode else 0
                decisions = T["4.7b"]["decisions"] if open_mode else T["4.14a"]["decisions"]
            else:
                games = self.n4("sample_games") if open_mode else self.n4("closed_games")
                decisions = self.n4("sample_decisions") if open_mode else self.n4("closed_decisions")
            mask_n = 2_000 if self.formal else self.n4("mask_decisions")
            shuffle_n = T["4.10"]["positions"] if self.formal else self.n4("shuffle_decisions")
            seed = self.seed_for(key)
            t = {"decisions": 0, "previews": 0, "turns": 0, "games_asked": 0, "shape_sets": set(), "bad_shape": 0,
                 "nonfinite": 0, "out_of_range": 0, "bad_category": 0, "unknown_ids": 0, "examples": [],
                 "marker_unknown": 0, "rules_wrong": 0, "unknown_checked": 0, "unknown_carrying": 0,
                 "masked": 0, "mask_bad": 0, "shuffled": 0, "shuffle_differs": 0, "encode_s": 0.0,
                 "facts_dropped_illusion": 0}
            lock = threading.Lock()

            def one(row):
                obs4, opts = row["obs4"], row["opts"]
                with E["lock"]:
                    # claim this position's turn for the masked and shuffled comparisons here, under the one lock
                    # every reader of these counters holds, so no two threads see a half-updated count
                    t["decisions"] += 1
                    do_mask = open_mode and t["masked"] < mask_n
                    do_shuffle = open_mode and t["shuffled"] < shuffle_n
                    k_shuffle = t["shuffled"]
                    t["masked"] += do_mask
                    t["shuffled"] += do_shuffle
                    t0 = time.perf_counter()
                    pos = enc.encode(obs4, opts)
                    dt = time.perf_counter() - t0
                    ex = enc.explain(pos) if (not open_mode or do_shuffle) else None
                    masked = enc.encode(obs4, opts, hide_names=True) if do_mask else None
                    sh = None
                    if do_shuffle:
                        o2, p2 = shuffle_position(obs4, opts, seed=seedlib.derive(seed, f"shuffle{k_shuffle}"))
                        sh = enc.explain(enc.encode(o2, p2))
                with lock:
                    t["encode_s"] += dt
                    t["previews" if obs4["preview"] else "turns"] += 1
                    t["facts_dropped_illusion"] += pos.meta.get("facts_dropped_illusion", 0)
                    shapes = tuple(sorted((k, tuple(v.shape)) for k, v in pos.items()))
                    t["shape_sets"].add(shapes)
                    if dict(shapes) != want_shapes:
                        t["bad_shape"] += 1
                    for name, r in tr.items():
                        arr = pos[name]
                        if r["mask"]:
                            arr = arr[pos[r["mask"]].astype(bool)]
                        arr = arr.reshape(-1, arr.shape[-1])
                        bad_nf = int((~np.isfinite(arr)).sum())
                        oor = int((((arr < r["lo"]) | (arr > r["hi"])) & r["num"]).sum())
                        badc = int(((arr < 0) & r["cat"]).sum())
                        unk = int(((arr == 1) & r["dict"]).sum()) if open_mode else 0
                        mk = int(((arr != 1) & r["marker"]).sum()) if open_mode else 0
                        t["nonfinite"] += bad_nf
                        t["out_of_range"] += oor
                        t["bad_category"] += badc
                        t["unknown_ids"] += unk
                        t["marker_unknown"] += mk
                        if (bad_nf or oor or badc or unk or mk) and len(t["examples"]) < 10:
                            t["examples"].append({"tensor": name, "nonfinite": bad_nf, "out_of_range": oor,
                                                  "bad_category": badc, "unknown_ids": unk, "marker_unknown": mk,
                                                  "turn": obs4["turn"]})
                    if ex is not None and ex.get("field.rules") != rules_mode:
                        t["rules_wrong"] += 1
                    if not open_mode and ex is not None:
                        for k2, v in ex.items():
                            if k2.startswith("opp:") and k2.endswith("_known") and v is False:
                                t["unknown_checked"] += 1
                                if ex.get(k2[: -len("_known")]) not in ("<unknown>", 0, 0.0, None):
                                    t["unknown_carrying"] += 1
                    if masked is not None:
                        for name, r in tr.items():
                            a, b = pos[name], masked[name]
                            ids = r["name_id"]
                            if ids.any():
                                ca, cb = a[..., ids], b[..., ids]
                                if not (((cb == 2) | (ca == 0)).all() and (cb[ca == 0] == 0).all()):
                                    t["mask_bad"] += 1
                            if (~ids).any() and not np.array_equal(a[..., ~ids], b[..., ~ids]):
                                t["mask_bad"] += 1
                    if sh is not None:
                        if sh != ex:
                            t["shuffle_differs"] += 1

            # rounds of shards until both the game and the decision counts are reached
            if self.formal:  # about 25 decisions a game (both seats)
                shard = SAMPLE_SHARD if open_mode else max(1, math.ceil(decisions / 25 / self.processes))
            else:
                shard = max(1, math.ceil(max(games, decisions / 25) / self.processes))
            i = 0
            while t["games_asked"] < games or t["decisions"] < decisions:
                calls = []
                for _ in range(self.processes):
                    s = seedlib.derive(seed, f"shard{i}")
                    calls.append(lambda s=s, i=i: self.stream(
                        ["sample", "--games", shard, "--seed", s, "--rules", rules_mode], one,
                        name=f"{key}[{i}]", check=f"{key}[{i}]", target=None))
                    t["games_asked"] += shard
                    i += 1
                self.run_parallel(calls)
                if i > 10_000:
                    raise RuntimeError(f"{key}: too many shards")
            t["shards"] = i
            t["shard_games"] = shard
            t["shape_sets"] = len(t["shape_sets"])
            t["encode_ms_mean"] = t["encode_s"] / t["decisions"] * 1000 if t["decisions"] else None
            t["target_games"], t["target_decisions"] = games, decisions
            return t

        return self.shared(key, go)

    def c_4_7b(self):
        s = self.sample("open")
        need = s["target_decisions"]
        ok = s["decisions"] >= need and s["shape_sets"] == T["4.7b"]["shape_sets"] and s["bad_shape"] == 0 and \
            s["previews"] > 0 and s["turns"] > 0
        return _res(ok, {k: s[k] for k in ("decisions", "previews", "turns", "shape_sets", "bad_shape",
                                           "encode_ms_mean")}, {"decisions": s["decisions"]})

    def c_4_9(self):
        s = self.sample("open")
        ok = s["games_asked"] >= s["target_games"] and s["nonfinite"] <= T["4.9"]["max_nonfinite"] and \
            s["out_of_range"] <= T["4.9"]["max_out_of_range"] and s["unknown_ids"] <= T["4.9"]["max_unknown_ids"] \
            and s["bad_category"] == 0 and s["decisions"] > 0
        return _res(ok, {k: s[k] for k in ("games_asked", "decisions", "nonfinite", "out_of_range", "bad_category",
                                           "unknown_ids", "examples", "facts_dropped_illusion")},
                    {"games": s["games_asked"], "decisions": s["decisions"]})

    def c_4_12(self):
        s = self.sample("open")
        ok = s["decisions"] >= s["target_decisions"] and s["marker_unknown"] == 0 and s["rules_wrong"] == 0
        return _res(ok, {k: s[k] for k in ("decisions", "marker_unknown", "rules_wrong")},
                    {"decisions": s["decisions"]})

    def c_4_14a(self):
        s = self.sample("closed")
        ok = s["decisions"] >= s["target_decisions"] and s["unknown_checked"] > 0 and s["unknown_carrying"] == 0 \
            and s["rules_wrong"] == 0
        return _res(ok, {k: s[k] for k in ("decisions", "unknown_checked", "unknown_carrying", "rules_wrong")},
                    {"decisions": s["decisions"]})

    def c_4_14c(self):
        s, o = self.sample("closed"), self.sample("open")
        ok = s["decisions"] > 0 and s["bad_shape"] == 0 and o["bad_shape"] == 0 and s["shape_sets"] == 1 \
            and o["shape_sets"] == 1
        return _res(ok, {"closed_decisions": s["decisions"], "closed_bad_shape": s["bad_shape"],
                         "open_bad_shape": o["bad_shape"], "shape_sets": [s["shape_sets"], o["shape_sets"]]},
                    {"decisions": s["decisions"]})

    def c_4_24b(self):
        s = self.sample("open")
        need = 2_000 if self.formal else self.n4("mask_decisions")
        tests = self.tests("4.24b", py=["tests/phase4/test_names.py"], k="mask_names or hides_every_name")
        ok = s["masked"] >= min(need, s["decisions"]) and s["masked"] > 0 and s["mask_bad"] == 0 and tests["ok"]
        return _res(ok, {"decisions_masked": s["masked"], "bad": s["mask_bad"], "tests": tests},
                    {"decisions": s["masked"]})

    def c_4_26b(self):
        s = self.sample("open")
        tests = self.tests("4.26b", py=["tests/phase4/test_schema.py"], k="carry_no_position")
        ok = tests["ok"] and s["shuffled"] > 0 and s["shuffle_differs"] == 0
        return _res(ok, {"schema_test": tests, "shuffled_positions": s["shuffled"],
                         "explain_differs": s["shuffle_differs"]}, {"positions": s["shuffled"]})

    # ---- pairs and mirrors: 4.10, 4.14b, 4.15a, 4.15b, 4.25b --------------------------------------------
    def _pairs(self, key: str, args: list, count: int, *, observed_only: bool = False) -> dict:
        E = self.encoder()
        enc, sch = E["enc"], E["schema"]
        observed = {(f["tensor"], f["column"]) for f in sch["fields"] if f["observed"]}
        t = {"pairs": 0, "differing": 0, "differing_outside_observed": 0, "with_any_difference": 0, "examples": []}
        lock = threading.Lock()

        def one(p):
            a_side, b_side = (p["a"], p["b"]) if "a" in p else (p["p1"], p["p2"])
            with E["lock"]:
                a = enc.encode(a_side["obs4"], a_side["opts"])
                b = enc.encode(b_side["obs4"], b_side["opts"])
            diff = [k for k in a if not np.array_equal(a[k], b[k])]
            outside, order = [], []
            if observed_only and diff:
                for f in sch["fields"]:
                    if (f["tensor"], f["column"]) in observed:
                        continue
                    if not np.array_equal(a[f["tensor"]][..., f["column"]], b[f["tensor"]][..., f["column"]]):
                        if order_only_lock(f["name"], a_side["obs4"], b_side["obs4"]):
                            order.append(f"{f['group']}.{f['name']}")
                        else:
                            outside.append(f"{f['group']}.{f['name']}")
            with lock:
                t["pairs"] += 1
                if diff:
                    t["with_any_difference"] += 1
                if order:
                    t["lock_turns_by_order"] = t.get("lock_turns_by_order", 0) + 1
                bad = outside if observed_only else diff
                if bad:
                    t["differing_outside_observed" if observed_only else "differing"] += 1
                    if len(t["examples"]) < 10:
                        t["examples"].append({"meta": p.get("meta"), "differs": bad[:10]})

        seed = self.seed_for(key)
        per = max(1, math.ceil(count / self.processes))
        calls = []
        for i in range(self.processes):
            n = min(per, count - i * per)
            if n <= 0:
                break
            s = seedlib.derive(seed, f"shard{i}")
            calls.append(lambda s=s, n=n, i=i: self.stream([*args, n, "--seed", s], one, name=f"{key}[{i}]",
                                                           check=f"{key}[{i}]", target=n))
        self.run_parallel(calls)
        t["asked"] = count
        return t

    def c_4_10(self):
        n = T["4.10"]["positions"] if self.formal else self.n4("mirror")
        r = self.shared("mirror", lambda: self._pairs("mirror", ["mirror", "--positions"], n))
        return _res(r["pairs"] >= n and r["differing"] == 0, r, {"positions": r["pairs"]})

    def c_4_14b(self):
        n = T["4.14b"]["pairs"] if self.formal else self.n4("pairs_detail")
        out, ok = {}, True
        for kind in ("item", "move", "ability"):
            r = self.shared(f"pairs:{kind}", lambda kind=kind: self._pairs(
                f"pairs:{kind}", ["pairs", "--kind", kind, "--rules", "closed", "--pairs"], n))
            out[kind] = r
            ok &= r["pairs"] >= n and r["differing"] == 0
        return _res(ok, out, {k: v["pairs"] for k, v in out.items()})

    def c_4_15a(self):
        if self.formal:
            per = {"preview": T["4.15a"]["min_preview"], "turn1": T["4.15a"]["min_turn1"],
                   "after5": T["4.15a"]["pairs"] - T["4.15a"]["min_preview"] - T["4.15a"]["min_turn1"]}
        else:
            per = dict(self.n4("spread_at"))
        out, ok = {}, True
        for mode in T["4.15a"]["modes"]:
            for at, n in per.items():
                key = f"pairs:spread:{mode}:{at}"
                r = self.shared(key, lambda mode=mode, at=at, n=n, key=key: self._pairs(
                    key, ["pairs", "--kind", "spread", "--rules", mode, "--at", at, "--pairs"], n))
                out[f"{mode}:{at}"] = r
                ok &= r["pairs"] >= n and r["differing"] == 0
        totals = {m: sum(out[f"{m}:{a}"]["pairs"] for a in per) for m in T["4.15a"]["modes"]}
        if self.formal:
            ok &= all(v >= T["4.15a"]["pairs"] for v in totals.values())
        return _res(ok, {"by_mode_and_moment": out, "pairs_per_mode": totals}, totals)

    def c_4_15b(self):
        n = T["4.15b"]["pairs"] if self.formal else self.n4("spread_observed")
        r = self.shared("pairs:spread-observed", lambda: self._pairs(
            "pairs:spread-observed", ["pairs", "--kind", "spread-observed", "--pairs"], n, observed_only=True))
        return _res(r["pairs"] >= n and r["differing_outside_observed"] == 0, r, {"pairs": r["pairs"]})

    def c_4_25b(self):
        n = T["4.25b"]["pairs"] if self.formal else self.n4("unobserved")
        r = self.shared("pairs:unobserved", lambda: self._pairs(
            "pairs:unobserved", ["pairs", "--kind", "unobserved", "--pairs"], n))
        return _res(r["pairs"] >= n and r["differing"] == 0, r, {"pairs": r["pairs"]})

    # ---- whole-file checks: the fast tests that define them ----------------------------------------------
    def c_4_7a(self):
        r = self.tests("4.7a", py=["tests/phase4/test_schema.py", "tests/phase4/test_history.py"],
                       k="committed_schema or every_field_has or every_board_group or every_column or "
                         "history_fields_are_declared or history_fields_follow")
        return _res(r["ok"], r, {"tests": r["pytest"]["tests"]})

    def c_4_8(self):
        r = self.tests("4.8", py=["tests/phase4/test_values.py"])
        return _res(r["ok"] and r["pytest"]["tests"] >= T["4.8"]["min_positions"] + 1, r,
                    {"tests": r["pytest"]["tests"]})

    def c_4_11a(self):
        r = self.tests("4.11a", py=["tests/phase4/test_schema.py"], k="opponent_detail_has_a_marker or sheet_details")
        return _res(r["ok"], r, {"tests": r["pytest"]["tests"]})

    def c_4_11b(self):
        r = self.tests("4.11b", py=["tests/phase4/test_schema.py"], k="no_field_for_the_opponents_spread")
        return _res(r["ok"], r, {"tests": r["pytest"]["tests"]})

    def c_4_13(self):
        r = self.tests("4.13", py=["tests/phase4/test_revealed.py"])
        return _res(r["ok"] and r["pytest"]["tests"] >= T["4.13"]["min_scenarios"] + 1, r,
                    {"tests": r["pytest"]["tests"]})

    def c_4_25a(self):
        r = self.tests("4.25a", py=["tests/phase4/test_history.py"], k="not unobserved_pairs")
        n = len(list((ROOT / "tests" / "phase4" / "positions" / "history").glob("*.json")))
        return _res(r["ok"] and n >= T["4.25a"]["min_positions"], {"scenarios": n, **r}, {"scenarios": n})

    def c_4_17(self):
        r = self.tests("4.17", node=["engine/test/archetypes.test.js"])
        return _res(r["ok"], r, {"tests": r["node"]["tests"]})

    def c_4_18(self):
        p = subprocess.run(["node", "engine/src/harness/teamgen_coverage.js"], cwd=ROOT, capture_output=True,
                           text=True)
        lines = [x for x in p.stdout.splitlines() if x.startswith("{")]
        if not lines:
            raise RuntimeError(f"teamgen_coverage.js failed: {p.stderr[-1500:]}")
        r = json.loads(lines[-1])
        ok = r["passed"] and not r["missing"]
        return _res(ok, {**r, "scenarios_added": 0, "calculator_changed": False,
                         "note": "no scenario was added and the calculator was not changed, so Phase 3's suites need "
                                 "no re-run for 4.18; Phase 3's 3.12 share (<= 1%) is Phase 3's own measurement"},
                    {"entries": r["entries"], "with_handler": r["withRow"]})

    def c_4_21(self):
        r = self.tests("4.21", node=["engine/test/dictionary.test.js"], pattern="4\\.21",
                       py=["tests/phase4/test_dictionary.py"])
        return _res(r["ok"], r, {"node": r["node"]["tests"], "pytest": r["pytest"]["tests"]})

    def c_4_22(self):
        r = self.tests("4.22", node=["engine/test/dictionary.test.js"], pattern="4\\.22")
        return _res(r["ok"], r, {"tests": r["node"]["tests"]})

    def c_4_23a(self):
        r = self.tests("4.23a", py=["tests/phase4/test_desc_vectors.py"], k="metadata_model_and_id_exact")
        return _res(r["ok"], r)

    def c_4_23b(self):
        r = self.tests("4.23b", py=["tests/phase4/test_desc_vectors.py"],
                       k="one_row_per_live or all_finite_none_zero or text_is_the_composed")
        return _res(r["ok"], r)

    def c_4_23c(self):
        r = self.tests("4.23c", py=["tests/phase4/test_desc_vectors.py"], k="choice_band_closer")
        return _res(r["ok"], r)

    def c_4_23d(self):
        r = self.tests("4.23d", py=["tests/phase4/test_desc_vectors.py"],
                       k="checksums_and_dictionary_link or tampered_table_refused or loading_twice")
        return _res(r["ok"], r)

    def c_4_23e(self):
        r = self.tests("4.23e", py=["tests/phase4/test_desc_vectors.py", "tests/phase4/test_names.py"],
                       k="never_calls_ollama or no_network_code or network_connection_refused or "
                         "builder_embeds_nothing")
        return _res(r["ok"], r)

    # ---- name hiding and the shuffle: 4.24a, 4.24c, 4.26a --------------------------------------------------
    def c_4_24a(self):
        from vespasian.encoder import names
        n = T["4.24a"]["games"]  # cheap: the formal count in every call
        seed = self.seed_for("names")
        seeds = [seedlib.derive(seed, f"game{i}") for i in range(n)]
        draws = [names.hides_names(s, "training") for s in seeds]
        pure = draws == [names.hides_names(s, "training") for s in seeds]
        share = sum(draws) / n
        ok = pure and abs(share - T["4.24a"]["share"]) <= T["4.24a"]["tolerance"]
        return _res(ok, {"games": n, "share": share, "pure": pure, "constant": names.NAME_HIDDEN_SHARE},
                    {"games": n})

    def c_4_24c(self):
        from vespasian.encoder import names
        n = T["4.24a"]["games"]
        seed = self.seed_for("names")
        hidden = sum(names.hides_names(seedlib.derive(seed, f"game{i}"), "evaluation") for i in range(n))
        try:
            names.check_purpose("evaluation", hide_names=True)
            refused = False
        except ValueError:
            refused = True
        return _res(hidden <= T["4.24c"]["max_evaluation_hidden"] and refused,
                    {"games": n, "evaluation_hidden": hidden, "request_refused": refused}, {"games": n})

    def c_4_26a(self):
        n = T["4.26a"]["games"]  # cheap: the formal count in every call
        seed = self.seed_for("shuffle")
        p = subprocess.run(["node", "engine/tools/shuffle_check.js", "--seed", str(seed), "--games", str(n)],
                           cwd=ROOT, capture_output=True, text=True)
        if p.returncode != 0:
            raise RuntimeError(f"shuffle_check.js failed: {p.stderr[-1500:]}")
        r = json.loads(p.stdout.strip().splitlines()[-1])
        tests = self.tests("4.26a", node=["engine/test/shuffle.test.js"], pattern="worker uses this shuffle")
        ok = r["teamOrders"] == T["4.26a"]["team_orders"] and all(m == T["4.26a"]["move_orders"]
                                                                   for m in r["moveOrders"]) \
            and r["permutationsOk"] and r["sameSeedSame"] and tests["ok"]
        return _res(ok, {**r, "worker_uses_it": tests}, {"games": n})

    # ---- 4.20 narrowing on the real generator ------------------------------------------------------------
    def c_4_20(self):
        """Phase 3's never-rule-out test on generator teams. The reference cross-check is off (--refCheck false) in
        both profiles: the verdict never reads it and 3.11 proved it formally (user decision 2026-12-20)."""
        n = T["4.20"]["min_games"] if self.formal else self.n4("narrow_games")
        seed = self.seed_for("narrow")
        shards = [(i, min(NARROW_SHARD, n - a)) for i, a in enumerate(range(0, n, NARROW_SHARD))]
        procs = min(self.processes, NARROW_PROCESSES)
        logs = self.out / "logs"
        logs.mkdir(parents=True, exist_ok=True)

        def one(i, g):
            s = seedlib.derive(seed, f"shard{i}")
            argv = ["node", "engine/src/harness/gen_narrow.js", "--games", str(g), "--seed", str(s),
                    "--refCheck", "false", "--progressPath", str(self.progress), "--check", f"4.20[{i}]", "--progressEveryS",
                    str(T["4.0c"]["progress_every_s"])]
            started = time.time()
            p = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True)
            ended = time.time()
            logf = logs / f"4.20_{i}.log"
            logf.write_text(f"$ {' '.join(argv)}\n--- exit {p.returncode}\n{p.stderr[-4000:]}\n")
            lines = [x for x in p.stdout.splitlines() if x.startswith("{")]
            r = json.loads(lines[-1]) if lines else None
            with self.lock:
                self.jobs.append({"name": f"narrow[{i}]", "job": "gen_narrow", "seed": s,
                                  "frozen": r.get("frozen") if r else None,
                                  "progress_check": f"4.20[{i}]", "progress_run_seed": s,
                                  "started": started, "ended": ended,
                                  "seconds": round(ended - started, 2), "returncode": p.returncode,
                                  "log": str(logf.relative_to(ROOT)) if logf.is_relative_to(ROOT) else str(logf)})
            if p.returncode not in (0, 1) or r is None:
                raise RuntimeError(f"gen_narrow.js shard {i} failed (exit {p.returncode}): {p.stderr[-1500:]}")
            return r

        parts = self.run_parallel([lambda i=i, g=g: one(i, g) for i, g in shards], max_workers=procs)
        if any(p.get("refCheck") is not False for p in parts):
            raise RuntimeError("gen_narrow.js ran with the reference cross-check on; 4.20 runs it off")
        tot = {k: sum(p[k] for p in parts) for k in ("games", "observations", "truthRuledOut", "errors")}
        tot["unusualNotContained"] = sum(p["unusual"]["notContained"] for p in parts)
        tot["unusualChecked"] = sum(p["unusual"].get("checked", 0) or p["unusual"].get("mons", 0) or 0 for p in parts)
        tot["phase3_passed_all_shards"] = all(p["phase3_passed"] for p in parts)
        # Phase 3's tallies beside the verdict: rangeChanged (3.11f) still runs; the reference cross-check's do not
        tot["phase3_tallies"] = {"rangeChanged": sum(p["rangeChanged"] for p in parts),
                                 "refMismatch": None}
        tot["ref_check"] = False
        # the calculator build every shard ran on: the approval of a new build reads it (vespasian/calc/focused.py)
        builds = sorted({str(p.get("build")) for p in parts})
        tot["build_hash"] = builds[0] if len(builds) == 1 and builds[0] != "None" else None
        tot["builds"] = builds
        tot["processes"] = procs
        # information only: hits not observed, by reason; hits of a disguised Illusion user, and of one the player identified
        for name, src in (("hit_skipped", "hitSkipped"), ("illusion_hits", "illusionHits")):
            tot[name] = {}
            for p in parts:
                for k, x in (p.get(src) or {}).items():
                    tot[name][k] = tot[name].get(k, 0) + x
        tot["teams"] = {"byPart": {}}
        for p in parts:
            for k, v in (p.get("teams", {}).get("byPart") or {}).items():
                tot["teams"]["byPart"][k] = tot["teams"]["byPart"].get(k, 0) + v
        ok = tot["games"] >= n and tot["observations"] > 0 and tot["truthRuledOut"] == 0 and \
            tot["unusualNotContained"] == 0 and tot["errors"] == 0 and all(p["passed"] for p in parts) and \
            tot["build_hash"] is not None
        return _res(ok, {**tot, "shards": len(parts),
                         "note": "reference cross-check off (3.11 proved it formally; the verdict does not read it): "
                                 "refMismatch not measured, phase3_passed_all_shards covers the rest of Phase 3's "
                                 "tallies only"}, {"games": tot["games"]})

    # ---- 4.27 exposure table ---------------------------------------------------------------------------
    def c_4_27(self):
        r = self.teams()
        need = self.count("4.27", "teams", self.n["teams"])
        counts = self.out / "exposure-counts.json"
        counts.write_text(json.dumps({"teams": r["teams"], "exposure": r["exposure"], "seed": self.seeds.get("teams")}))
        target = ROOT / "data" / "exposure-table.json" if self.formal else self.out / "exposure-table.json"
        p = subprocess.run(["node", "engine/tools/exposure_build.js", "--from", str(counts), "--out", str(target)],
                           cwd=ROOT, capture_output=True, text=True)
        if p.returncode != 0:
            raise RuntimeError(f"exposure_build.js failed: {p.stderr[-1500:]}")
        built = json.loads(p.stdout.strip().splitlines()[-1])
        chk = subprocess.run(["node", "-e", "const t=require('./engine/src/exposure').load(process.argv[1]);"
                              "process.stdout.write(JSON.stringify({teams:t.teams,slots:t.team_slots,"
                              "rare_below:t.rare_below}))", str(target)], cwd=ROOT, capture_output=True, text=True)
        loaded = json.loads(chk.stdout) if chk.returncode == 0 else {"error": chk.stderr[-500:]}
        table = json.loads(target.read_text())
        dic = json.loads((ROOT / "data" / "dictionary.json").read_text())
        bad = []
        for cat in ("species", "moves", "items", "abilities"):
            keys = sorted(e["key"] for e in dic["categories"][cat]["entries"] if not e.get("retired"))
            if sorted(table["categories"][cat]) != keys:
                bad.append(f"{cat}: entries differ from the dictionary")
            for k2, e in table["categories"][cat].items():
                if e["share"] != e["count"] / table["team_slots"] or e["never"] != (e["count"] == 0) or \
                        e["rare"] != (e["count"] > 0 and e["share"] < T["4.27"]["rare_below"]):
                    bad.append(f"{cat}.{k2}")
        tests = self.tests("4.27", node=["engine/test/exposure.test.js"])
        ok = r["teams"] >= need and table["teams"] == r["teams"] and table["rare_below"] == T["4.27"]["rare_below"] \
            and not bad and "error" not in loaded and tests["ok"]
        return _res(ok, {"teams": r["teams"], "file": str(target.relative_to(ROOT)) if target.is_relative_to(ROOT)
                         else str(target), "summary": built["summary"], "sha256": built["sha256"], "problems": bad[:20],
                         "load": loaded, "committed_table_test": tests,
                         "note": None if self.formal else "dev call: the table is written under the call's folder "
                                                          "from the dev teams; the formal call writes "
                                                          "data/exposure-table.json from the 100,000 formal teams"},
                    {"teams": r["teams"]})

    # ---- 4.28 the Rust encoder against the Python answer key ---------------------------------------------
    def c_4_28a(self):
        """Identity on real games (engine/tools/encoder_identity.js + vespasian/rsenc/peer.py), sharded; every shard's
        seed derived from the registered job seed. In a dev call the coverage minimums scale with the asked count."""
        marks = T["4.28a"]
        n = self.count("4.28a", "decisions", self.n4("rsenc_positions"))
        scale = n / marks["decisions"]
        seed = self.seed_for("rsenc")
        size = RSENC_SHARD if self.formal else max(1, -(-n // self.processes))
        shards = [(i, min(size, n - a)) for i, a in enumerate(range(0, n, size))]
        logs = self.out / "logs"
        logs.mkdir(parents=True, exist_ok=True)

        def one(i, k):
            s = seedlib.derive(seed, f"shard{i}")
            argv = ["node", "engine/tools/encoder_identity.js", "--positions", str(k), "--seed", str(s),
                    "--python", sys.executable, "--progressPath", str(self.progress), "--check", f"4.28a[{i}]",
                    "--progressEveryS", str(T["4.0c"]["progress_every_s"])]
            started = time.time()
            p = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True)
            ended = time.time()
            logf = logs / f"4.28a_{i}.log"
            logf.write_text(f"$ {' '.join(argv)}\n--- exit {p.returncode}\n{p.stderr[-4000:]}\n")
            lines = [x for x in p.stdout.splitlines() if x.startswith("{")]
            r = json.loads(lines[-1]) if lines else None
            with self.lock:
                self.jobs.append({"name": f"rsenc[{i}]", "job": "encoder_identity", "seed": s,
                                  "frozen": r.get("frozen") if r else None, "progress_check": f"4.28a[{i}]",
                                  "progress_run_seed": s, "started": started, "ended": ended,
                                  "seconds": round(ended - started, 2), "returncode": p.returncode,
                                  "log": str(logf.relative_to(ROOT)) if logf.is_relative_to(ROOT) else str(logf)})
            if p.returncode not in (0, 1) or r is None:
                raise RuntimeError(f"encoder_identity.js shard {i} failed (exit {p.returncode}): {p.stderr[-1500:]}")
            return r

        parts = self.run_parallel([lambda i=i, k=k: one(i, k) for i, k in shards])
        keys = ("positions", "forced", "variants", "games", "open", "closed", "hidden", "preview",
                "differing_positions", "differing_bytes", "header_mismatches", "dropped_illusion", "refusal_mismatches",
                "both_refused", "compared")
        tot = {k: sum(p[k] for p in parts) for k in keys}
        tot["first_diffs"] = [d for p in parts for d in p["first_diffs"]][:20]
        tot["rust_us_per_decision"] = sum(p["rust_us_per_decision"] * p["compared"] for p in parts) / max(1, tot["compared"])
        tot["python_us_per_decision"] = sum(p["python_us_per_decision"] * p["compared"] for p in parts) / max(1, tot["compared"])
        tot["encoder"] = parts[0]["encoder"] if parts else None
        need = {"per_rules": math.ceil(marks["min_per_rules"] * scale), "hidden": math.ceil(marks["min_hidden"] * scale),
                "preview": math.ceil(marks["min_preview"] * scale),
                "reshuffled": math.ceil(marks["min_reshuffled"] * scale)}
        ok = tot["positions"] >= n and tot["differing_positions"] <= marks["max_differing_positions"] and \
            tot["differing_bytes"] <= marks["max_differing_bytes"] and tot["header_mismatches"] == 0 and \
            tot["refusal_mismatches"] <= marks["max_refusal_mismatches"] and \
            all(tot[r] >= need["per_rules"] for r in marks["rules"]) and tot["hidden"] >= need["hidden"] and \
            tot["preview"] >= need["preview"] and tot["variants"] >= need["reshuffled"] and all(p["passed"] for p in parts)
        return _res(ok, {**tot, "needed": need, "shards": len(parts)}, {"decisions": tot["positions"]})

    def c_4_28b(self):
        """test_rsenc.py (pytest) and the encoder crate's own tests (cargo, encoder/core/tests). Cargo: CARGO_HOME from
        the environment when set (a worktree has no .cache/cargo of its own), target folder encoder/target or
        VESPASIAN_ENCODER_TARGET_DIR."""
        from vespasian.calc.hygiene import build_env
        r = self.tests("4.28b", py=["tests/phase4/test_rsenc.py"])
        env = build_env(ROOT)
        env["CARGO_TARGET_DIR"] = str(ROOT / "encoder" / "target")  # the encoder's own target folder, never calc/'s
        for k in ("CARGO_HOME", "VESPASIAN_ENCODER_TARGET_DIR"):
            if os.environ.get(k):
                env["CARGO_TARGET_DIR" if k.startswith("VESPASIAN") else k] = os.environ[k]
        argv = ["cargo", "test", "--manifest-path", "encoder/Cargo.toml", "--release", "--locked", "--offline",
                "-j", str(self.processes), "-p", "vespasian_encoder", "--no-fail-fast"]
        t = time.time()
        p = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True, env=env)
        (self.out / "tests").mkdir(parents=True, exist_ok=True)
        (self.out / "tests" / "4.28b.cargo.log").write_text(p.stdout + "\n" + p.stderr)
        passed = sum(int(x) for x in re.findall(r"test result: \w+\. (\d+) passed", p.stdout))
        failed = sum(int(x) for x in re.findall(r"(\d+) failed;", p.stdout))
        r["cargo"] = {"returncode": p.returncode, "passed": passed, "failed": failed, "seconds": round(time.time() - t, 1)}
        r["ok"] &= p.returncode == 0 and passed > 0 and failed == 0
        return _res(r["ok"], r)

    def c_4_28c(self):
        r = self.tests("4.28c", py=["tests/phase4/test_rsenc_bridge.py"], node=["engine/test/encoder4.test.js"])
        return _res(r["ok"], r)

    def c_4_28d(self):
        """The arrays Python receives from real match-mode workers (the self-play / training / evaluation path) with the
        per-game shuffle on equal Encoder4's (vespasian/rsenc/match_identity.py). Formal: the frozen 8 workers; dev: one
        worker (the call's other process is this one, which runs the answer key). Coverage minimums scale with the
        asked count in a dev call."""
        from vespasian.rsenc import match_identity
        marks = T["4.28d"]
        n = self.count("4.28d", "decisions", self.n4("rsenc_match_decisions"))
        scale = n / marks["decisions"]
        seed = self.seed_for("rsenc:match")
        workers = FROZEN["workers"] if self.formal else max(1, self.processes - 1)
        prog = ProgressWriter(self.progress, "4.28d", seed, n, None, every_s=T["4.0c"]["progress_every_s"])
        started = time.time()
        fast = self.tests("4.28d", py=["tests/phase4/test_rsenc_match.py"])
        r = match_identity.run(n, seed, workers=workers, progress=prog.update)
        prog.close(r["decisions"], r["differing_positions"])
        ended = time.time()
        with self.lock:
            self.jobs.append({"name": "rsenc-match", "job": "match_identity", "seed": seed, "progress_check": "4.28d",
                              "progress_run_seed": seed, "started": started, "ended": ended,
                              "seconds": round(ended - started, 2), "returncode": 0 if r["passed"] else 1,
                              "frozen": {"format_id": FROZEN["format_id"], "showdown_commit": FROZEN["showdown_commit"]},
                              "log": None})
        need = {"per_rules": math.ceil(marks["min_per_rules"] * scale),
                "evaluation": math.ceil(marks["min_evaluation"] * scale),
                "hidden": math.ceil(marks["min_hidden"] * scale), "preview": math.ceil(marks["min_preview"] * scale)}
        shuffled = r["preview_order_shuffled"] / r["preview_checked"] if r["preview_checked"] else 0.0
        ok = r["passed"] and r["decisions"] >= n and \
            r["differing_positions"] <= marks["max_differing_positions"] and \
            r["differing_bytes"] <= marks["max_differing_bytes"] and \
            r["header_mismatches"] <= marks["max_header_mismatches"] and \
            r["refusal_mismatches"] <= marks["max_refusal_mismatches"] and \
            all(r[x] >= need["per_rules"] for x in marks["rules"]) and r["evaluation"] >= need["evaluation"] and \
            r["hidden"] >= need["hidden"] and r["preview"] >= need["preview"] and \
            r["preview_order_mismatches"] == 0 and shuffled >= marks["min_preview_shuffled_fraction"] and fast["ok"]
        return _res(ok, {**r, "needed": need, "preview_shuffled_fraction": shuffled, "fast_tests": fast},
                    {"decisions": r["decisions"]})

    # ---- 4.16 the speed check (formal; refused without calc/manifest.json) -------------------------------
    def c_4_16(self):
        from vespasian.bench import throughput4
        seed = self.seed_for("bench")
        workers = FROZEN["workers"] if self.formal else self.processes
        r = throughput4.run(T["4.16"]["duration_s"], workers, seed, self.out / "bench", warmup_s=0,
                            progress_path=self.progress)
        with self.lock:
            self.jobs.append({"name": "bench", "job": "throughput4", "seed": seed, "progress_check": "4.16",
                              "frozen": {"format_id": r["settings"].get("format_id"),
                                         "showdown_commit": FROZEN["showdown_commit"]},
                              "started": time.time() - r["window_s"] - r["setup_s"], "ended": time.time(),
                              "seconds": round(r["window_s"] + r["setup_s"], 2), "returncode": 0, "log": r["out_dir"]})
        f = T["4.16"]["min_decisions_per_s"]
        ok = r["formal"] and r["decisions_per_s"] >= f and (r["last_window_per_s"] or 0) >= f and \
            r["start_thermal"] == T["4.16"]["start_thermal"] and r["fact_errors"] == 0 and r["deaths"] == 0 and \
            r["caching"] is False and r["window_s"] >= T["4.16"]["duration_s"] - 1
        keep = ("decisions_per_s", "last_window_per_s", "last_window_s", "all_decisions_per_s",
                "encode_us_per_decision", "facts_us_per_decision", "fact_cost_split_us", "workers", "formal",
                "caching", "start_thermal", "facts_mode", "fact_errors", "narrowing_errors", "deaths", "games",
                "window_s", "f", "out_dir")
        return _res(ok, {k: r[k] for k in keep}, {"seconds": r["window_s"]})
