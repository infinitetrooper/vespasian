"""Check 4.28d (test machinery, not product code): the arrays Python receives from real match-mode workers, the path
self-play, training and evaluation games use, with the per-game shuffle on, are byte-identical to Encoder4's on the
same (shuffled) observation, and the shuffle ran before the encoder saw the game.

    run(decisions, seed, *, workers=1, games_per_worker=8, n_teams=200, facts=None, timeout_s=7200,
        progress=None) -> summary dict
    progress(done, mismatches), if given, is called at the start and on every pass of the bridge loop (a
    vespasian.calc.progress.ProgressWriter's update keeps its own 60 s pace).

How (docs/verification/phase-4.md, "Rust encoder", "Match mode"):
  - BridgeServer(mode="match", encoder={"rules": "open", "purpose": "training", "echo": True}, facts=...) narrowed to
    `workers` worker slots; every game spec has shuffle: True (as vespasian/selfplay/actor.py's programs) and its own
    rules and purpose: rules alternate open / closed by game, purpose is 'evaluation' for every 4th game and
    'training' otherwise; one game in 5 is a Python side against the random bot (bot sides are never encoded),
    the others Python against Python. Teams: packed teams from the Phase 4 generator (engine/tools/encoder_rs.js
    teams, seed derived from `seed`), two different ones per game.
  - Every decide frame: the head's echo (obs4, opts4, facts) is encoded with vespasian.encoder.Encoder4 (facts put
    back into obs4, hide_names = the head's hidden) and compared with the decoded wire block (vespasian.rsenc.wire)
    tensor by tensor, byte for byte, plus the header (names-hidden flag, dropped-Illusion count:
    vespasian.rsenc.client.compare_block). The hidden flag must equal vespasian.encoder.names.hides_names(game
    seed, the game's purpose) (evaluation never hides), n must equal the number of options, and the head must carry
    no view, request, actions, obs or opts (Phase 2's fields). The answer is a random legal index (seeded).
  - The shuffle: for every team-preview frame the deciding side's own Pokémon and move order in obs4 must equal
    engine/src/shuffle.js gameShuffle(spec teams, game seed) for that side (engine/tools/encoder_rs.js shuffled); how
    many of those differ from the unshuffled spec order is reported (with shuffle on nearly all do).
  - A position the Rust encoder refuses discards its game in the worker (encodeErrors); a position Encoder4 refuses
    and Rust encoded is a one-sided refusal. Both count as differences; the workers' encodeErrors and factErrors must
    be 0 and no game may end as a crash.

Summary: {decisions, games_started, games_finished, games_crashed, py_vs_bot_games, open, closed, training,
evaluation, hidden, preview, differing_positions, differing_bytes, header_mismatches, refusal_mismatches,
hidden_draw_mismatches, n_mismatches, phase2_fields, preview_checked, preview_order_mismatches,
preview_order_shuffled, encode_errors, fact_errors, first_diffs, python_us_per_decision, workers, seed, passed}.
"""
from __future__ import annotations

import json
import random
import subprocess
import time

from vespasian.calc import seeds as seedlib

ROOT = __import__("pathlib").Path(__file__).resolve().parents[2]
TOOL = ROOT / "engine" / "tools" / "encoder_rs.js"
PHASE2_FIELDS = ("view", "request", "actions", "obs", "opts")


def gen_teams(n: int, seed: int) -> list[str]:
    p = subprocess.run(["node", str(TOOL), "teams", "--count", str(n), "--seed", str(seed)], cwd=ROOT,
                       capture_output=True, text=True, timeout=1800)
    if p.returncode != 0:
        raise RuntimeError(f"encoder_rs.js teams failed: {p.stderr[-2000:]}")
    teams = [x for x in p.stdout.splitlines() if x.strip()]
    if len(teams) != n:
        raise RuntimeError(f"encoder_rs.js teams gave {len(teams)} teams, not {n}")
    return teams


def shuffled_moves(specs: list[dict]) -> list[dict]:
    """[{teams: {p1, p2}, seed}] -> [{p1: [[move id, ...] per Pokémon], p2: ...}] after gameShuffle."""
    if not specs:
        return []
    text = "".join(json.dumps({"teams": s["teams"], "seed": s["seed"]}) + "\n" for s in specs)
    p = subprocess.run(["node", str(TOOL), "shuffled"], cwd=ROOT, input=text, capture_output=True, text=True,
                       timeout=1800)
    if p.returncode != 0:
        raise RuntimeError(f"encoder_rs.js shuffled failed: {p.stderr[-2000:]}")
    return [json.loads(x) for x in p.stdout.splitlines() if x.strip()]


def _unshuffled_moves(packed: str) -> list[list[str]]:
    """Each set's move ids (Showdown's toID) in the packed team's own order."""
    def toid(x: str) -> str:
        return "".join(c for c in x.lower() if c.isalnum())
    return [[toid(m) for m in mon.split("|")[4].split(",")] if mon else [] for mon in packed.split("]")]


class _Run:
    def __init__(self, decisions: int, seed: int, teams: list[str]):
        from vespasian.encoder import Encoder4, schema

        self.want = int(decisions)
        self.teams = teams
        self.sched = random.Random(seedlib.derive(seed, "games"))
        self.pick = random.Random(seedlib.derive(seed, "answers"))
        self.enc = Encoder4()
        self.schema = schema.build()
        self.specs: dict[str, dict] = {}
        self.previews: list[tuple] = []  # (g, side, own move ids in obs4 order)
        self.issued = 0
        self.py_ns = 0
        self.r = {"decisions": 0, "games_started": 0, "games_finished": 0, "games_crashed": 0, "py_vs_bot_games": 0,
                  "open": 0, "closed": 0, "training": 0, "evaluation": 0, "hidden": 0, "preview": 0,
                  "differing_positions": 0, "differing_bytes": 0, "header_mismatches": 0, "refusal_mismatches": 0,
                  "hidden_draw_mismatches": 0, "n_mismatches": 0, "phase2_fields": 0, "dropped_illusion": 0,
                  "first_diffs": []}

    # scheduler
    def next_game(self, worker):
        if self.r["decisions"] >= self.want:
            return None
        k = self.issued
        self.issued += 1
        i, j = self.sched.sample(range(len(self.teams)), 2)
        rules = "open" if k % 2 == 0 else "closed"
        purpose = "evaluation" if k % 4 == 3 else "training"
        if k % 5 == 4:
            py = self.sched.choice(("p1", "p2"))
            players = {py: "py", ("p2" if py == "p1" else "p1"): "random"}
        else:
            players = {"p1": "py", "p2": "py"}
        spec = {"g": f"md{k}", "seed": self.sched.getrandbits(32), "teams": {"p1": self.teams[i], "p2": self.teams[j]},
                "players": players, "botSeeds": {"p1": self.sched.getrandbits(32), "p2": self.sched.getrandbits(32)},
                "shuffle": True, "rules": rules, "purpose": purpose}
        self.specs[spec["g"]] = spec
        return spec

    def on_begin(self, msg):
        self.r["games_started"] += 1
        spec = self.specs[str(msg["g"])]
        if "random" in spec["players"].values():
            self.r["py_vs_bot_games"] += 1

    def on_end(self, msg):
        if msg.get("reason") in ("win", "tie", "turncap"):
            self.r["games_finished"] += 1
        elif msg.get("reason") == "crash":
            self.r["games_crashed"] += 1

    # batch policy
    def __call__(self, msgs):
        return [self.one(m) for m in msgs]

    def _diff(self, m, what: dict) -> None:
        self.r["differing_positions"] += 1
        if len(self.r["first_diffs"]) < 20:
            self.r["first_diffs"].append({"g": m.get("g"), "s": m.get("s"), "q": m.get("q"), **what})

    def one(self, m) -> int:
        from vespasian.encoder import names
        from vespasian.rsenc import client, wire

        r = self.r
        spec = self.specs[str(m["g"])]
        n = int(m["n"])
        if self.r["decisions"] >= self.want:  # past the count: answered, not compared
            return self.pick.randrange(n)
        r["decisions"] += 1
        r[spec["rules"]] += 1
        r[spec["purpose"]] += 1
        r["hidden"] += bool(m["hidden"])
        bad = [k for k in PHASE2_FIELDS if k in m]
        if bad:
            r["phase2_fields"] += 1
            self._diff(m, {"phase2_fields": bad})
        if m["gs"] != spec["seed"] or names.hides_names(int(m["gs"]), spec["purpose"]) != bool(m["hidden"]):
            r["hidden_draw_mismatches"] += 1
            self._diff(m, {"hidden": m["hidden"], "gs": m["gs"], "purpose": spec["purpose"]})
        if n != len(m["opts4"]):
            r["n_mismatches"] += 1
            self._diff(m, {"n": n, "opts4": len(m["opts4"])})
        obs4 = m["obs4"]
        if obs4.get("preview"):
            r["preview"] += 1
            self.previews.append((str(m["g"]), m["s"], [[mv["id"] for mv in mon["moves"]] for mon in obs4["own"]]))
        obs4["facts"] = m.get("facts")
        py = py_err = None
        t = time.perf_counter_ns()
        try:
            py = self.enc.encode(obs4, m["opts4"], hide_names=bool(m["hidden"]))
        except Exception as e:  # the answer key refused what Rust encoded: a one-sided refusal
            py_err = f"{type(e).__name__}: {e}"
        self.py_ns += time.perf_counter_ns() - t
        rs = wire.decode(bytes(m["enc"]))
        r["dropped_illusion"] += int(rs.dropped_illusion)
        if py_err is not None:
            r["refusal_mismatches"] += 1
            self._diff(m, {"py_error": py_err})
        else:
            nb, nh, diffs = client.compare_block(py, rs, self.schema, bool(m["hidden"]))
            if nb or nh:
                r["differing_bytes"] += nb
                r["header_mismatches"] += nh
                self._diff(m, {"diffs": diffs})
        return self.pick.randrange(n)

    def shuffle_check(self) -> dict:
        games = sorted({g for g, _, _ in self.previews})
        want = dict(zip(games, shuffled_moves([self.specs[g] for g in games])))
        out = {"preview_checked": 0, "preview_order_mismatches": 0, "preview_order_shuffled": 0, "examples": []}
        for g, side, got in self.previews:
            out["preview_checked"] += 1
            exp = want[g][side]
            if got != exp:
                out["preview_order_mismatches"] += 1
                if len(out["examples"]) < 5:
                    out["examples"].append({"g": g, "side": side, "obs4": got, "shuffled": exp})
            if got != _unshuffled_moves(self.specs[g]["teams"][side]):
                out["preview_order_shuffled"] += 1
        return out


def run(decisions: int, seed: int, *, workers: int = 1, games_per_worker: int = 8, n_teams: int = 200,
        facts: dict | None = None, timeout_s: float = 7200.0, progress=None) -> dict:
    from vespasian.bridge.server import BridgeServer, _Slot
    from vespasian.config import FROZEN, run_config

    if progress:
        progress(0, 0)
    if facts is None:
        manifest = ROOT / "calc" / "manifest.json"
        facts = {"mode": "production" if manifest.exists() else "verify"}
    teams = gen_teams(n_teams, seedlib.derive(seed, "teams"))
    st = _Run(decisions, seed, teams)
    cfg = run_config(seed=seedlib.derive(seed, "bridge") % 2**31)
    srv = BridgeServer(cfg, mode="match", batch_policy=st, scheduler=st, games_per_worker=games_per_worker,
                       facts=facts, encoder={"rules": "open", "purpose": "training", "echo": True})
    if workers != FROZEN["workers"]:  # a development run on fewer workers (as throughput4's dev runs)
        srv.n_workers = workers
        srv.slots = [_Slot(i) for i in range(workers)]
    t0 = time.time()

    def done(_srv):
        if progress:  # called on every pass; the caller's progress writer keeps its own pace (every 60 s)
            progress(st.r["decisions"], st.r["differing_positions"])
        return st.r["decisions"] >= st.want

    with srv:
        srv.wait_ready(600)
        srv.go()
        srv.run_until(done, timeout_s)
        stats = [s.last_stats or {} for s in srv.slots]
        deaths = srv.c["deaths"]
        enc_info = srv.slots[0].encoder_info
    counters = [x.get("c") or {} for x in stats]
    out = dict(st.r)
    out.update(st.shuffle_check())
    out["encode_errors"] = sum(c.get("encodeErrors", 0) for c in counters)
    out["fact_errors"] = sum(c.get("factErrors", 0) for c in counters)
    out["worker_deaths"] = deaths
    out["python_us_per_decision"] = st.py_ns / max(1, out["decisions"]) / 1000
    out["seconds"] = round(time.time() - t0, 1)
    out.update(workers=workers, seed=int(seed), facts=facts, encoder=enc_info)
    out["passed"] = (out["decisions"] >= decisions and out["differing_positions"] == 0 and out["differing_bytes"] == 0
                     and out["header_mismatches"] == 0 and out["refusal_mismatches"] == 0
                     and out["hidden_draw_mismatches"] == 0 and out["n_mismatches"] == 0 and out["phase2_fields"] == 0
                     and out["encode_errors"] == 0 and out["fact_errors"] == 0 and out["games_crashed"] == 0
                     and out["worker_deaths"] == 0 and out["preview_checked"] > 0
                     and out["preview_order_mismatches"] == 0)
    return out


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--decisions", type=int, required=True)
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--workers", type=int, default=1)
    a = ap.parse_args()
    res = run(a.decisions, a.seed, workers=a.workers)
    print(json.dumps(res, default=str))
    raise SystemExit(0 if res["passed"] else 1)
