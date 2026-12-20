"""`verify phase-8`: every Phase 8 check, written to one machine-readable file (docs/verification/phase-8.md, "Every
check" and "Verify entry point").

    run(only=None, out_dir=None, dev=False, run_seed=None) -> (verify, exit_code)
        FORMAL (dev=False): the formal counts (thresholds8.py), a fresh run seed -> runs/phase-8/verify.json.
        DEV: development counts, a registered development seed -> runs/phase-8/dev/verify.json ("formal": false).
        `only`: just those ids, merged into DIR/verify.json. With no `only`, 8.7a, 8.7b (timed) and exit are left out.
        Refused (Refused, exit 2, nothing run), in this order:
          - a formal call while the model source is the stand-in (vespasian.bot.models.SOURCE == "standin"; Phase 6's
            version store not joined yet);
          - a formal call without calc/manifest.json (Phase 3's formal pass writes it; the play command's production
            fact path needs it);
          - a formal seed already used in development (Phase 8's register, the main checkout's, Phases 3-5's,
            VESPASIAN_DEV_SEED_REGISTER's) or by a fast test (8.0b);
          - a formal check whose 3 attempts are used up [A1] (stop and ask);
          - any call running 8.7a (the idle-machine reply time) while a runs/QUIET-* file exists or a benchmark runs.
    CHECK_IDS      the ids of the report's "Every check" table, in order (read from docs/verification/phase-8.md)
    check_seeds(run_seed, names)    register_dev_seed(run_seed, purpose)    require_quiet()
    formal_guard(*, source, manifest, run_seed, names, todo, quiet_glob)   the refusals above, as one function (8.0c
                   runs it on planted inputs)
    exit_check() -> (result, exit_code)   `exit`: runs/phase-8/ is gone and `git status` is clean

How the checks reach the other parts (their documented interfaces; docs/verification/phase-8.md "Code layout"):
    part B   vespasian.bot.session (LocalSession, probe_online, start_server, reply_time_report), vespasian.bot.live,
             `python -m vespasian.bot play|stop`, `node engine/tools/bot_standin.js` (games and `validate`)
    part A   `node engine/tools/bot_inputs.js server --log L --game DIR` (8.4a) and
             `node engine/tools/bot_inputs.js engine --positions N --seed S --rules open|closed` (8.4c), each printing
             a last JSON line {"positions", "identical", "differences"}
    part C   vespasian.bot.brain, models, chat, leaks, safety (this part)
A check whose part is not there yet is recorded as an error marked "not_built" (they become runnable when the parts
are joined).

What a saved game folder must hold for the judging checks (reading 8): battle.log (the lines the bot received, one per
line), odds.jsonl (the brain's), decisions.jsonl (one JSON line per decision the bot made: "q", "kind", "n", and from
the pipeline "natureFiltered" (true | null before a sheet), "unmarked_facts" (facts neither computed nor marked 'not
computed', expected 0) and "reply_s" (request in -> choice out, seconds)), sent.jsonl (every message the bot sent: a
JSON string "<room>|<text>" or {"msg": ...}), result.json ({"room", "format", "winner", "ended", "sheets", "counted",
and "team": the bot's packed team}).

Progress: a line in DIR/progress.jsonl at least every 60 s. Power and heat: every check runs inside an EnvLogger.
"""
from __future__ import annotations

import glob
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from vespasian.calc import seeds as seedlib
from vespasian.config import FROZEN
from vespasian.envlog import EnvLogger, snapshot
from vespasian.verify.thresholds8 import THRESHOLDS

T = THRESHOLDS
ROOT = Path(__file__).resolve().parents[2]
REPORT = ROOT / "docs" / "verification" / "phase-8.md"
RUNS_DIR = ROOT / "runs" / "phase-8"
DEV_DIR = RUNS_DIR / "dev"
DEV_REGISTER = RUNS_DIR / "seeds-dev.jsonl"
ATTEMPTS = RUNS_DIR / "attempts.json"
MANIFEST = ROOT / "calc" / "manifest.json"
QUIET_GLOB = str(ROOT / "runs" / "QUIET-*")
FIXTURES = ROOT / "engine" / "test" / "fixtures" / "bot-teams"
MAX_ATTEMPTS = 3
ENV_EVERY_S = 30
BOT = "Vespasian"


def _main_checkout() -> Path:
    """The main checkout's root (a worktree's shared .git folder's parent), else this checkout's root."""
    try:
        p = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=ROOT,
                           capture_output=True, text=True, timeout=10)
        if p.returncode == 0 and p.stdout.strip():
            return Path(p.stdout.strip()).parent
    except (OSError, subprocess.SubprocessError):
        pass
    return ROOT


MAIN = _main_checkout()
MAIN_REGISTER = MAIN / "runs" / "phase-8" / "seeds-dev.jsonl"
DEV_REGISTERS = tuple(dict.fromkeys(
    [DEV_REGISTER, MAIN_REGISTER]
    + [base / "runs" / f"phase-{k}" / "seeds-dev.jsonl" for k in (3, 4, 5, 6, 7) for base in (ROOT, MAIN)]))


def _report_ids() -> tuple:
    text = REPORT.read_text()
    section = text.split("## Every check", 1)[1].split("\n## ", 1)[0]
    return tuple(re.findall(r"^\| (8\.\d+[a-z]?|reg|exit) \|", section, flags=re.M))


def _report_titles() -> dict:
    text = REPORT.read_text()
    section = text.split("## Every check", 1)[1].split("\n## ", 1)[0]
    out = {}
    for m in re.finditer(r"^\| (8\.\d+[a-z]?|reg|exit) \| [^|]* \| ([^|]*) \|", section, flags=re.M):
        out[m.group(1)] = m.group(2).strip()
    return out


CHECK_IDS = _report_ids()
TITLES = _report_titles()
TIMED = ("8.7a", "8.7b")
LAST = ("8.0a", "8.0b", "8.0c", "8.11a", "8.11b", "8.11c", "reg", "exit")
SEED_NAMES = tuple(dict.fromkeys(
    [*CHECK_IDS, "model", "positions:8.6b", "8.7b:load", "8.4c:open-generator", "8.4c:open-illusion",
     "standin:main", "standin:common", "standin:forfeit", "standin:leave", "standin:closed"]
    + [f"session:{n}" for n in ("main", "aux", "validate", "idle", "loaded", "safety", "model-latest", "model-v0",
                                "model-golden")]
    + [f"standin:model:{s}" for s in ("latest", "v0", "golden")]
    + [f"standin:offpool:{k}" for k in range(5)] + [f"standin:bo3:{k}" for k in range(3)]
    + [f"8.1:{k}" for k in range(10)]))     # every name a call derives a seed for (8.0b checks them all again)
FORMAL = {"starts": T["8.1a"]["starts"], "stops": T["8.1b"]["stops_ctrl_c"], "sources": T["8.1c"]["sources"],
          "games": T["8.2a"]["games"], "offpool": T["8.2c"]["games"], "legal": T["8.3a"]["legal"],
          "illegal": T["8.3a"]["illegal"], "engine_positions": T["8.4c"]["positions"],
          "top_decisions": T["8.6b"]["decisions"], "bo3_sets": T["8.10a"]["sets"], "closed": T["8.10b"]["games"]}
# games: 12 in development (decisions.md "Hunt 2026-12-20 follow-ups ... 8.2b's development count raised after the leak
# fix": 2 games missed Mega about 0.61 of the time)
DEV = {"starts": 1, "stops": 1, "sources": T["8.1c"]["sources"], "games": 12, "offpool": 1, "legal": 2, "illegal": 2,
       "engine_positions": 200, "top_decisions": 20, "bo3_sets": 1, "closed": 1}
CAUSES = ("illusion", "unshown-queued-move", "both", "other")   # bot_inputs.js trackCauses (8.4a, 8.4c)
# the accepted Illusion residue, left out of 8.4a's and 8.4c's count (bot_inputs.js trackResidue / residueDifference;
# user decision 2026-12-20, decisions.md "The leak fix: leftover Illusion cases accepted ...")
RESIDUE_EVENTS = ("left-disguised", "shown-then-disguised", "imitates-partner")
GAME_FILES = ("battle.log", "odds.jsonl", "decisions.jsonl", "sent.jsonl", "result.json")
FORBIDDEN_MODULES = ("vespasian.selfplay.learner", "vespasian.selfplay.ring", "vespasian.selfplay.run",
                     "vespasian.selfplay.run5", "vespasian.selfplay.actor", "vespasian.selfplay.trajectory",
                     "vespasian.train", "vespasian.selfplay.snapshots")
BOT_MODULES = ("vespasian.bot.__main__", "vespasian.bot.session", "vespasian.bot.brain", "vespasian.bot.models",
               "vespasian.bot.chat", "vespasian.bot.leaks", "vespasian.bot.safety", "vespasian.bot.live",
               "vespasian.bot.webclient")


class Refused(RuntimeError):
    """The command refuses to start (exit 2)."""


class UnknownCheck(ValueError):
    pass


class NotBuilt(RuntimeError):
    """A check needs a part (A or B) that is not in this build yet."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _log(msg: str) -> None:
    print(f"[verify phase-8 {datetime.now().strftime('%H:%M:%S')}] {msg}", file=sys.stderr, flush=True)


def _jsonable(x):
    return json.loads(json.dumps(x, default=lambda o: list(o) if isinstance(o, (tuple, set, frozenset)) else str(o)))


def _res(ok: bool, measured, counts=None, note: str | None = None) -> dict:
    out = {"ok": bool(ok), "measured": measured, "counts": counts or {}}
    if note:
        out["note"] = note
    return out


# ------------------------------------------------------------------------------------------------- seeds
def fixed_test_seeds() -> set[int]:
    from vespasian.verify.phase5 import fixed_test_seeds as f5
    return f5()


def _registers(registers=None) -> list[Path]:
    regs = [Path(p) for p in (DEV_REGISTERS if registers is None else registers)]
    ext = os.environ.get("VESPASIAN_DEV_SEED_REGISTER")
    if ext and Path(ext).resolve() not in {p.resolve() for p in regs}:
        regs.append(Path(ext))
    return regs


def taken_seeds(registers=None) -> set[int]:
    out = set(fixed_test_seeds())
    for p in _registers(registers):
        out |= seedlib.SeedRegister(p).used_all()
    return out


def check_seeds(run_seed: int, names=(), registers=None) -> None:
    """8.0b: refuses a run seed, or a seed derived from it for any of `names`, that is in a development register
    (Phase 8's here and in the main checkout, Phases 3-5's, VESPASIAN_DEV_SEED_REGISTER's) or a fast test's seed."""
    taken = taken_seeds(registers)
    if int(run_seed) in taken:
        raise Refused(f"8.0b: run seed {run_seed} was already used in development or by a fast test")
    for name in names:
        s = seedlib.derive(run_seed, name)
        if s in taken:
            raise Refused(f"8.0b: seed {s} derived for {name!r} from run seed {run_seed} was already used")


def register_dev_seed(run_seed: int, purpose: str, derived: dict | None = None) -> None:
    """Appends {run_seed, purpose, time} to this checkout's runs/phase-8/seeds-dev.jsonl and to the main checkout's
    register (VESPASIAN_DEV_SEED_REGISTER when set, else <main checkout>/runs/phase-8/seeds-dev.jsonl); append only."""
    paths = [Path(DEV_REGISTER)]
    ext = os.environ.get("VESPASIAN_DEV_SEED_REGISTER")
    other = Path(ext) if ext else MAIN_REGISTER
    if other.resolve() != Path(DEV_REGISTER).resolve():
        paths.append(other)
    for p in paths:
        seedlib.SeedRegister(p).add(int(run_seed), purpose, derived=derived)


# ------------------------------------------------------------------------------------------------- refusals
def busy_benches() -> list[str]:
    from vespasian.verify.phase5 import busy_benches as b5
    return b5()


def require_quiet(quiet_glob: str | None = None) -> None:
    """8.7a runs only on a quiet machine: no runs/QUIET-* file and no benchmark running."""
    files = sorted(glob.glob(quiet_glob or QUIET_GLOB))
    if files:
        raise Refused(f"the machine is not quiet: {', '.join(Path(f).name for f in files)} exists (another timed "
                      f"check is running); 8.7a waits for a quiet machine")
    b = busy_benches()
    if b:
        raise Refused(f"the machine is not quiet: a benchmark is running ({b[0]}); 8.7a waits")


def formal_guard(*, source: str, manifest: Path, run_seed: int | None, names=(), todo=(),
                 quiet_glob: str | None = None, registers=None) -> None:
    if source == "standin":
        raise Refused("the model source is the stand-in (vespasian/bot/models.py SOURCE = 'standin'): Phase 6's "
                      "version store is not joined yet, so a formal Phase 8 call waits for it")
    if not Path(manifest).exists():
        raise Refused(f"calc/manifest.json does not exist ({manifest}): Phase 3's formal suite has not passed and "
                      "committed yet. A formal Phase 8 call waits for it")
    if run_seed is not None:
        check_seeds(run_seed, names=names, registers=registers)
    if "8.7a" in todo:
        require_quiet(quiet_glob)


# ---------------------------------------------------------------------------------------------- attempts
def load_attempts(path: Path = ATTEMPTS) -> dict:
    if Path(path).exists():
        try:
            return json.loads(Path(path).read_text())
        except ValueError:
            pass
    return {"checks": {}, "note": "formal results per check; a fail or error is an attempt until the independent "
                                  "reviewer classifies it flaky or invalid_test [A1]"}


def attempts_used(att: dict, cid: str) -> int:
    return sum(1 for a in att.get("checks", {}).get(cid, [])
               if a.get("status") in ("fail", "error") and a.get("classification") in (None, "real"))


def record_attempt(cid: str, rec: dict, path: Path = ATTEMPTS) -> None:
    att = load_attempts(path)
    att.setdefault("checks", {}).setdefault(cid, []).append(
        {"run_seed": rec.get("run_seed"), "status": rec.get("status"), "started": rec.get("started"),
         "finished": rec.get("finished"), "classification": None, "reviewer": None})
    att["updated"] = _now()
    att["used"] = {c: attempts_used(att, c) for c in att["checks"]}
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(path).with_name(Path(path).name + ".tmp")
    tmp.write_text(json.dumps(att, indent=1))
    tmp.replace(path)


# ------------------------------------------------------------------------------------------------- saved games
def _jsonl(path: Path) -> list:
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()]


def _sent_text(x) -> str:
    if isinstance(x, str):
        return x
    for k in ("msg", "message", "text", "raw", "line"):
        if isinstance(x, dict) and isinstance(x.get(k), str):
            return x[k]
    return json.dumps(x)


def read_game(d: Path) -> dict:
    """A saved game folder (reading 8) -> its parts; missing files are listed in "missing"."""
    d = Path(d)
    g = {"dir": str(d), "room": d.name, "missing": [f for f in GAME_FILES if not (d / f).is_file()]}
    g["odds"] = _jsonl(d / "odds.jsonl")
    g["decisions"] = _jsonl(d / "decisions.jsonl")
    g["sent"] = [_sent_text(x) for x in _jsonl(d / "sent.jsonl")]
    g["result"] = json.loads((d / "result.json").read_text()) if (d / "result.json").is_file() else {}
    g["log"] = (d / "battle.log").read_text().splitlines() if (d / "battle.log").is_file() else []
    team = g["result"].get("team")
    for name in ("team.txt", "team.packed"):
        if team is None and (d / name).is_file():
            team = (d / name).read_text().strip()
    if team is None and (d / "team.json").is_file():
        t = json.loads((d / "team.json").read_text())
        team = t.get("packed") or t.get("team") if isinstance(t, dict) else t
    g["team"] = team
    return g


def chat_lines(sent, room: str | None = None) -> list[str]:
    from vespasian.bot.leaks import chat_text
    out = []
    for raw in sent:
        r, _, text = raw.partition("|") if "|" in raw else ("", "", raw)
        if room is not None and r and r != room:
            continue
        for line in text.split("\n"):
            c = chat_text(line)
            if c is not None and not line.startswith("/utm"):
                out.append(c)
    return out


def expected_win_lines(odds) -> list[str]:
    """The win-chance lines the brain's rule gives for a game's odds (preview + the first model decision of each
    turn; never a forced decision)."""
    from vespasian.bot.chat import win_chance_text
    seen, out = set(), []
    for o in odds:
        if int(o.get("n", 0)) <= 1 or o.get("value") is None:
            continue
        key = ("preview", 0) if o.get("kind") == "preview" else ("turn", int(o.get("turn") or 0))
        if key in seen:
            continue
        seen.add(key)
        out.append(win_chance_text(o["value"]))
    return out


def drawable(o: dict) -> bool:
    """The played index can come from the recorded pass's probabilities in its mode (5.12's rule)."""
    import torch

    from vespasian.model.sampling import trimmed
    probs = torch.tensor([float(p) for p in o.get("probs") or []], dtype=torch.float64)
    i = int(o.get("i", -1))
    if not 0 <= i < len(probs):
        return False
    if o.get("mode") == "top":
        return bool(probs[i] > 0 and probs[i] == probs.max())
    if o.get("mode") == "trimmed":
        return bool(trimmed(probs)[i] > 0)
    return False


def one_pass_from_odds(games) -> dict:
    multi = [o for g in games for o in g["odds"] if int(o.get("n", 0)) > 1]
    single = [o for g in games for o in g["odds"] if int(o.get("n", 0)) <= 1]
    bad_pass = [o.get("q") for o in multi if int(o.get("passes", -1)) != 1]
    bad_draw = [o.get("q") for o in multi if not drawable(o)]
    single_pass = [o.get("q") for o in single if int(o.get("passes", 0)) != 0]
    asked = sum(1 for g in games for x in g["decisions"] if int(x.get("n", 0)) > 1)
    return {"decisions": len(multi) + len(single), "multi_option": len(multi), "not_one_pass": len(bad_pass),
            "not_drawable": len(bad_draw), "single_with_pass": len(single_pass),
            "bot_multi_decisions": asked, "answered_all": asked == len(multi),
            "passes": dict(Counter(int(o.get("passes", -1)) for o in multi)),
            "passed": bool(multi) and not bad_pass and not bad_draw and not single_pass and asked == len(multi)}


CALL_MARKER = "phase8-call.json"  # written into a Phase 8 call's output folder when the call starts


def bot_output_dirs(roots) -> list[Path]:
    """Folders under roots that are Phase 8 calls' own output (saved bot games, not training stores): those with a
    Phase 8 verify.json, or the start marker of a call stopped before writing one. Local room ids restart at 1 for
    every server, so these folders hold the same ids as this call's games without being training data."""
    out = []
    for root in roots:
        for f in Path(root).rglob("*"):
            if f.name == CALL_MARKER:
                out.append(f.parent)
            elif f.name == "verify.json":
                try:
                    if json.loads(f.read_text()).get("phase") in (8, "8", "phase-8"):
                        out.append(f.parent)
                except (OSError, ValueError, AttributeError):
                    continue
    return sorted(set(out))


def find_rooms(rooms, roots, exclude=()) -> list[str]:
    """Files under roots (training stores) that hold any of these room ids (a whole id, not a prefix of another).
    Files under an exclude folder (the call's own output, where its saved games are) are left out."""
    rx = re.compile(("(?:" + "|".join(re.escape(r) for r in sorted(set(rooms), key=len, reverse=True))
                     + r")(?![0-9A-Za-z])").encode())
    skip = [Path(e).resolve() for e in exclude]
    hits = []
    for root in roots:
        for f in sorted(Path(root).rglob("*")):
            if any(f.resolve().is_relative_to(e) for e in skip):
                continue
            try:
                if f.is_file() and not f.is_symlink() and rx.search(f.read_bytes()):
                    hits.append(str(f))
            except OSError:
                continue
    return hits


# ------------------------------------------------------------------------------------------------- processes
def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
        return bool(out) and not out.startswith("Z")
    except OSError:
        return True


def _wait_gone(pids, timeout=30) -> list[int]:
    end = time.time() + timeout
    while time.time() < end and any(_alive(p) for p in pids):
        time.sleep(0.2)
    return [p for p in pids if _alive(p)]


def _kill_own(pids) -> None:
    """Only ever processes this call started (their pids came from the sessions it started)."""
    for p in pids:
        if _alive(p):
            try:
                os.kill(p, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass


def _node(args, timeout=3600) -> list[dict]:
    tool = ROOT / args[0]
    if not tool.exists():
        raise NotBuilt(f"{args[0]} does not exist yet")
    p = subprocess.run(["node", *map(str, args)], cwd=ROOT, capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0:
        raise RuntimeError(f"node {args[0]} {args[1] if len(args) > 1 else ''} failed (rc {p.returncode}): "
                           f"{p.stderr[-2000:]}")
    return [json.loads(x) for x in p.stdout.splitlines() if x.strip().startswith("{")]


def _bot_import(name: str):
    import importlib
    try:
        return importlib.import_module(name)
    except ModuleNotFoundError as e:
        if e.name and e.name.startswith("vespasian.bot"):
            raise NotBuilt(f"{e.name} is not built yet (part B)") from None
        raise


# --------------------------------------------------------------------------------------------- the checks
class Phase8:
    """One verify call's check functions (c_<id>) and shared state."""

    def __init__(self, out: Path, run_seed: int, formal: bool):
        self.out = Path(out)
        self.out.mkdir(parents=True, exist_ok=True)
        (self.out / CALL_MARKER).write_text(json.dumps({"phase": 8, "run_seed": int(run_seed), "formal": bool(formal)}))
        self.run_seed = int(run_seed)
        self.formal = formal
        self.n = dict(FORMAL if formal else DEV)
        self.calc_mode = "production" if formal else "verify"
        self.seeds: dict[str, int] = {}
        self.progress = self.out / "progress.jsonl"
        self._cache: dict = {}
        self.sessions: list[dict] = []      # every session this call started, with its safety readings
        self.started = time.time()

    def seed(self, name: str) -> int:
        s = seedlib.derive(self.run_seed, name)
        self.seeds[name] = s
        return s

    def shared(self, key, fn):
        if key not in self._cache:
            self._cache[key] = fn()
        return self._cache[key]

    def fn_for(self, cid: str):
        return getattr(self, "c_" + cid.replace(".", "_"))

    # ---- sessions (part B's LocalSession) with the 8.11 readings taken while each is up
    def _league(self) -> Path | None:
        """The league folder the sessions load "latest" from: the real one in a formal call; in development a
        league holding one version (V1, Phase 5 weights from a seed, written by Phase 6's own
        versions.save_version) under the call's folder."""
        from vespasian.bot import models
        if self.formal:
            return Path(models.DEFAULT_LEAGUE)

        def fn():
            from vespasian.league import versions
            d = self.out / "league"
            if not (d / "versions" / "V1.pt").exists():
                m, _ = models.v0(self.seed("model"))
                versions.save_version(d / "versions" / "V1.pt", m, version=1, training_step=0)
            return d
        return self.shared("league", fn)

    @contextmanager
    def session(self, name: str, *, model: str | None = None, page: bool = False, top: bool = False):
        from vespasian.bot import safety
        sess = _bot_import("vespasian.bot.session")
        model = model or ("latest" if self.formal else "v0")
        rt = self.out / "sessions" / name
        games = self.out / "games" / name
        s = sess.LocalSession(rt, model=model, seed=self.seed(f"session:{name}"), league=self._league(), team=None,
                              games_dir=games, calc_mode=self.calc_mode, page=page, chat=True,
                              mode="top" if top else "trimmed",
                              # development calls: the main games also keep each decision's full inputs, so 8.4a can
                              # name a differing field (local files only; formal calls compare the hashes alone)
                              record_inputs=(not self.formal and name == "main"))
        rec = {"name": name, "model": model, "page": page, "started": _now()}
        counter = None
        t0 = time.monotonic()
        try:
            info = s.start(timeout=T["8.1a"]["online_within_s"])
            rec["start_s"] = round(time.monotonic() - t0, 2)
            rec["info"] = _jsonable(info)
            pids = list(s.pids())
            rec["pids"] = pids
            counter = safety.ConnectionCounter(pids, every_s=T["8.11c"]["sample_every_s"]).start()
            rec["listening"] = safety.listening(pids)
            yield s
            pids2 = list(s.pids())
            counter.add_pids(pids2)
            rec["listening"] += [e for e in safety.listening(pids2) if e not in rec["listening"]]
            lan = safety.lan_address()
            rec["lan"] = lan
            rec["lan_refused"] = {str(e["port"]): (safety.refused(lan, e["port"]) if lan else None)
                                  for e in rec["listening"] if e.get("port")}
        finally:
            if counter is not None:
                rec["connections"] = counter.stop()
            try:
                rec["stop"] = _jsonable(s.stop())
            except Exception as e:  # noqa: BLE001 - recorded; the processes are checked below
                rec["stop_error"] = f"{type(e).__name__}: {e}"
            left = _wait_gone(rec.get("pids", []), timeout=30)
            rec["left"] = left
            _kill_own(left)
            rec["finished"] = _now()
            self.sessions.append(rec)

    def standin(self, s, seed_name: str, *extra, games: int = 1, teams: Path | None = None) -> list[dict]:
        port = s.info["server_port"]
        args = ["engine/tools/bot_standin.js", "--port", port, "--bot", s.info.get("bot", BOT), "--games", games,
                "--seed", self.seed(seed_name), "--teams", teams or (FIXTURES / "legal.json"), *extra]
        lines = _node(args, timeout=max(600, 300 * int(games)))
        if not lines or lines[-1].get("done") is not True:
            raise RuntimeError(f"the stand-in did not finish ({lines[-1:] if lines else 'no output'})")
        # the stand-in can see a game's end a moment before the bot has saved it (the bot may be inside a decision
        # when the last lines arrive): wait for every game's result.json before the session can be stopped
        end = time.time() + 60
        for g in lines[:-1]:
            f = Path(s.games_dir) / str(g.get("room")) / "result.json"
            while not f.is_file() and time.time() < end:
                time.sleep(0.2)
        return lines[:-1]

    def _teams_file(self, name: str, teams: list[dict]) -> Path:
        p = self.out / "teams" / f"{name}.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(teams, indent=1))
        return p

    def games_dir(self, name: str) -> Path:
        return self.out / "games" / name

    def main_games(self) -> dict:
        """The games of 8.2 (and 8.3b, 8.4, 8.5, 8.6a, 8.7c, 8.8a, 8.9): one session, N games against the stand-in
        with the turn timer on, then one game per off-pool team and one with the common team."""
        def fn():
            offpool = json.loads((FIXTURES / "offpool.json").read_text())[: self.n["offpool"]]
            common = json.loads((FIXTURES / "common.json").read_text())
            out = {"games": [], "offpool": [], "common": None}
            with self.session("main") as s:
                out["games"] = self.standin(s, "standin:main", "--timer", games=self.n["games"])
                for k, t in enumerate(offpool):
                    (g,) = self.standin(s, f"standin:offpool:{k}", games=1,
                                        teams=self._teams_file(f"offpool-{k}", [t]))
                    out["offpool"].append(dict(g, fixture=t))
                (g,) = self.standin(s, "standin:common", games=1, teams=self._teams_file("common", [common]))
                out["common"] = dict(g, fixture=common)
                out["server_logs"] = {}
                for g in out["games"]:
                    try:
                        out["server_logs"][g["room"]] = str(s.server_log(g["room"]))
                    except Exception as e:  # noqa: BLE001 - 8.4a reports it
                        out["server_logs"][g["room"]] = f"error: {type(e).__name__}: {e}"
                out["games_dir"] = str(s.games_dir)
            base = Path(out["games_dir"])
            out["saved"] = {g["room"]: read_game(base / g["room"]) for g in out["games"]}
            out["saved_offpool"] = {g["room"]: read_game(base / g["room"]) for g in out["offpool"]}
            out["saved_common"] = read_game(base / out["common"]["room"])
            return out
        return self.shared("main", fn)

    def aux_games(self) -> dict:
        """8.8c (forfeit, leave), 8.10a (Bo3 sets), 8.10b (sheets denied), in one more session."""
        def fn():
            out = {}
            with self.session("aux") as s:
                out["forfeit"] = self.standin(s, "standin:forfeit", "--forfeit-at", 2)
                out["leave"] = self.standin(s, "standin:leave", "--leave-at", 2)
                out["bo3"] = [self.standin(s, f"standin:bo3:{k}", "--format", T["8.0a"]["bo3_format"])
                              for k in range(self.n["bo3_sets"])]
                out["closed"] = self.standin(s, "standin:closed", "--deny-sheets", games=self.n["closed"])
                out["games_dir"] = str(s.games_dir)
            return out
        return self.shared("aux", fn)

    def all_main(self) -> list[dict]:
        m = self.main_games()
        return [*m["saved"].values(), *m["saved_offpool"].values(), m["saved_common"]]

    # ---- 8.0
    def c_8_0a(self):
        m = self.main_games()
        want = T["8.0a"]
        infos = [r.get("info") or {} for r in self.sessions]
        fmts = Counter(g.get("format") for g in m["games"] + m["offpool"] + [m["common"]])
        bo3 = Counter(g.get("format") for s in self.aux_games()["bo3"] for g in s)
        model_dev = {str((i.get("model") or {}).get("device", "?")) for i in infos}
        ok = (infos and all(i.get("server_commit") == want["showdown_commit"] for i in infos)
              and all(i.get("client_commit") == want["client_commit"] for i in infos)
              and set(fmts) == {want["bo1_format"]} and set(bo3) == {want["bo3_format"]}
              and model_dev == {want["model_device"]})
        return _res(ok, {"server_commits": sorted({str(i.get("server_commit")) for i in infos}),
                         "client_commits": sorted({str(i.get("client_commit")) for i in infos}),
                         "bo1_formats": dict(fmts), "bo3_formats": dict(bo3), "model_devices": sorted(model_dev)})

    def c_8_0b(self):
        if not self.formal:
            return _res(True, {"run_seed": self.run_seed, "formal": False,
                               "note": "development call: its seed is registered, never formal"})
        taken = taken_seeds()
        used = {self.run_seed, *self.seeds.values()}
        clash = sorted(used & taken)
        return _res(not clash, {"run_seed": self.run_seed, "derived": dict(self.seeds), "clashes": clash,
                                "registers": [str(p) for p in _registers()]})

    def c_8_0c(self):
        """Each refusal on planted inputs: the stand-in source, a missing manifest, a reused seed, a busy machine;
        and the real formal command refused with exit 2 while the source is the stand-in."""
        from vespasian.bot import models
        cases = {}
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            man = td / "manifest.json"
            man.write_text("{}")
            reg = seedlib.SeedRegister(td / "reg.jsonl")
            reg.add(777000777, "8.0c planted")
            (td / "QUIET-8.0c").write_text("")

            def refused(**kw):
                try:
                    formal_guard(**kw)
                    return None
                except Refused as e:
                    return str(e)
            regs = (reg.path,)
            cases["standin"] = refused(source="standin", manifest=man, run_seed=None)
            cases["manifest"] = refused(source="league", manifest=td / "none.json", run_seed=None)
            cases["seed"] = refused(source="league", manifest=man, run_seed=777000777, registers=regs)
            cases["quiet"] = refused(source="league", manifest=man, run_seed=None, todo=("8.7a",),
                                     quiet_glob=str(td / "QUIET-*"))
            cases["control_passes"] = refused(source="league", manifest=man, run_seed=None, todo=("8.6b",),
                                              quiet_glob=str(td / "none-*"), registers=regs)
        cli = None
        if models.SOURCE == "standin":   # only then can the real formal command not start anything
            p = subprocess.run([sys.executable, "-m", "vespasian.verify", "phase-8", "--only", "8.6b"], cwd=ROOT,
                               capture_output=True, text=True, timeout=300)
            cli = {"returncode": p.returncode, "stderr": p.stderr.strip()[-300:]}
        ok = (all(cases[k] for k in ("standin", "manifest", "seed", "quiet")) and cases["control_passes"] is None
              and (cli is None or cli["returncode"] == T["8.0c"]["exit_code"]))
        return _res(ok, {"refusals": cases, "formal_command_while_standin": cli, "source": models.SOURCE})

    # ---- 8.1
    def _play(self, rt: Path, k: int):
        return subprocess.Popen([sys.executable, "-m", "vespasian.bot", "play", "--model",
                                 "latest" if self.formal else "v0", "--seed", str(self.seed(f"8.1:{k}")),
                                 "--runtime", str(rt), "--calc-mode", self.calc_mode,
                                 *(["--league", str(self._league())] if self._league() else [])],
                                cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                start_new_session=True)

    def _starts(self):
        """8.1a and 8.1b: N starts stopped with Ctrl-C and N stopped with the `stop` command."""
        def fn():
            import urllib.request
            _bot_import("vespasian.bot.__main__")
            sess = _bot_import("vespasian.bot.session")
            rows = []
            for how in ("ctrl_c", "command"):
                for k in range(self.n["starts"] if how == "ctrl_c" else self.n["stops"]):
                    rt = self.out / "starts" / f"{how}-{k}"
                    t0 = time.time()
                    proc = self._play(rt, len(rows))
                    row = {"how": how, "online": False, "page": False, "pids": []}
                    try:
                        f = rt / "session.json"
                        while time.time() - t0 < T["8.1a"]["online_within_s"] and not f.exists():
                            if proc.poll() is not None:
                                row["error"] = (proc.stderr.read() or "")[-1000:]
                                break
                            time.sleep(0.2)
                        info = json.loads(f.read_text()) if f.exists() else {}
                        row["pids"] = info.get("pids", [])
                        while info and time.time() - t0 < T["8.1a"]["online_within_s"]:
                            if sess.probe_online(info["server_port"], info.get("bot", BOT)):
                                row["online"] = True
                                break
                            time.sleep(0.5)
                        if info:
                            try:
                                with urllib.request.urlopen(info["url"], timeout=10) as r:
                                    row["page"] = r.status == 200 and b"<html" in r.read().lower()
                            except OSError as e:
                                row["page_error"] = str(e)
                        row["up_s"] = round(time.time() - t0, 2)
                        row["in_time"] = row["online"] and row["page"] and row["up_s"] <= T["8.1a"]["online_within_s"]
                        if how == "ctrl_c":
                            os.killpg(proc.pid, signal.SIGINT)
                        else:
                            r = subprocess.run([sys.executable, "-m", "vespasian.bot", "stop", "--runtime", str(rt)],
                                               cwd=ROOT, capture_output=True, text=True, timeout=60)
                            row["stop_rc"] = r.returncode
                        try:
                            proc.wait(timeout=30)
                        except subprocess.TimeoutExpired:
                            pass
                        row["left"] = _wait_gone([proc.pid, *row["pids"]])
                    finally:
                        _kill_own([proc.pid, *row["pids"]])
                    rows.append(row)
            return rows
        return self.shared("starts", fn)

    def c_8_1a(self):
        rows = self._starts()
        good = sum(1 for r in rows if r.get("in_time"))
        need = T["8.1a"]["required"] if self.formal else self.n["starts"]
        return _res(good >= need and good == len(rows), {"starts": rows, "in_time": good}, {"starts": len(rows)})

    def c_8_1b(self):
        rows = self._starts()
        by = {h: [r for r in rows if r["how"] == h] for h in ("ctrl_c", "command")}
        left = sum(len(r.get("left", [])) for r in rows)
        ok = (len(by["ctrl_c"]) >= self.n["starts"] and len(by["command"]) >= self.n["stops"]
              and left <= T["8.1b"]["max_processes_left"] and all(r.get("stop_rc", 0) == 0 for r in by["command"]))
        return _res(ok, {"left": left, "stops": {h: len(v) for h, v in by.items()},
                         "stop_return_codes": [r.get("stop_rc") for r in by["command"]]})

    def c_8_1c(self):
        from vespasian.bot import models
        cli = _bot_import("vespasian.bot.__main__")
        default = cli.parser().parse_args(["play"]).model
        rows = {}
        for src in self.n["sources"]:
            row = {}
            try:
                with self.session(f"model-{src}", model=src) as s:
                    row["model"] = _jsonable(s.info.get("model"))
                    (g,) = self.standin(s, f"standin:model:{src}")
                    row["game"] = {k: g.get(k) for k in ("room", "ended", "errors", "invalid")}
                    row["ok"] = g.get("ended") in ("win", "tie") and g.get("errors") == 0 and g.get("invalid") == 0
                if src == "latest":
                    _, meta = models.latest(self._league())
                    row["latest_version"] = meta["version"]
                    row["ok"] = row["ok"] and (row["model"] or {}).get("version") == meta["version"]
            except models.ModelSourceError as e:
                row = {"ok": False, "error": str(e)}
            rows[src] = row
        ok = default == T["8.1c"]["default"] and all(r.get("ok") for r in rows.values()) \
            and set(rows) == set(T["8.1c"]["sources"])
        from vespasian.league import golden as golden_mod
        return _res(ok, {"default": default, "sources": rows, "model_source": models.SOURCE, "store": models.STORE,
                         "league": str(self._league()), "golden_file": str(golden_mod.GOLDEN)})

    # ---- 8.2
    def c_8_2a(self):
        gs = self.main_games()["games"]
        bad = [g for g in gs if g.get("ended") not in ("win", "tie")]
        errs = sum(int(g.get("errors", 0)) for g in gs)
        inv = sum(int(g.get("invalid", 0)) for g in gs)
        ok = (len(gs) >= self.n["games"] and not bad and errs <= T["8.2a"]["max_errors"]
              and inv <= T["8.2a"]["max_invalid"])
        return _res(ok, {"games": len(gs), "unfinished": [g.get("room") for g in bad], "errors": errs,
                         "invalid": inv, "refused_handled": sum(int(g.get("refused", 0)) for g in gs)},
                    {"games": len(gs)})

    def c_8_2b(self):
        kinds = Counter()
        for g in self.main_games()["games"]:
            kinds.update({k: int(v) for k, v in (g.get("kinds") or {}).items()})
        miss = [k for k in T["8.2b"]["kinds"] if kinds.get(k, 0) < T["8.2b"]["min_each"]]
        return _res(not miss, {"kinds": dict(kinds), "missing": miss},
                    note=None if self.formal else f"development: {self.n['games']} games may not reach every kind")

    def c_8_2c(self):
        m = self.main_games()
        gs = m["offpool"]
        errs = sum(int(g.get("errors", 0)) for g in gs)
        saved = list(m["saved_offpool"].values())
        lines = [x for g in saved for x in g["decisions"]]
        missing = sum(1 for x in lines if "unmarked_facts" not in x)
        unmarked = sum(int(x.get("unmarked_facts") or 0) for x in lines)
        ok = (len(gs) >= self.n["offpool"] and errs <= T["8.2c"]["max_errors"]
              and all(g.get("ended") in ("win", "tie") for g in gs) and not missing
              and unmarked <= T["8.2c"]["max_unmarked_facts"])
        return _res(ok, {"games": len(gs), "errors": errs, "decisions": len(lines), "unmarked_facts": unmarked,
                         "decisions_without_the_count": missing})

    # ---- 8.3
    def c_8_3a(self):
        rows = {}
        with self.session("validate") as s:
            for name, key, expect in (("legal.json", "legal", True), ("illegal.json", "illegal", False)):
                fx = json.loads((FIXTURES / name).read_text())[: self.n[key]]
                got = _node(["engine/tools/bot_standin.js", "validate", "--port", s.info["server_port"], "--teams",
                             self._teams_file(f"validate-{key}", fx)], timeout=600)
                rows[key] = [{"name": f["name"], "accepted": r.get("accepted"),
                              "ok": r.get("name") == f["name"] and r.get("accepted") is expect
                              and (expect or f["message"] in str(r.get("message")))} for f, r in zip(fx, got)]
                if len(got) != len(fx):
                    rows[key].append({"ok": False, "why": f"{len(got)} answers for {len(fx)} teams"})
        good = sum(1 for v in rows.values() for r in v if r["ok"])
        need = self.n["legal"] + self.n["illegal"]
        return _res(good >= need and all(r["ok"] for v in rows.values() for r in v), {"teams": rows, "right": good},
                    {"teams": need})

    def c_8_3b(self):
        from vespasian.bot.chat import warning_entries
        m = self.main_games()
        rows = []
        for g in m["offpool"]:
            saved = m["saved_offpool"][g["room"]]
            warns = [e for line in chat_lines(saved["sent"]) if (e := warning_entries(line)) is not None]
            rows.append({"team": g["fixture"]["name"], "lines": len(warns), "listed": warns,
                         "expected": g["fixture"]["entries"],
                         "ok": len(warns) == T["8.3b"]["lines_each"] and warns[0] == g["fixture"]["entries"]})
        cw = [e for line in chat_lines(m["saved_common"]["sent"]) if (e := warning_entries(line)) is not None]
        ok = len(rows) >= self.n["offpool"] and all(r["ok"] for r in rows) and len(cw) == T["8.3b"]["common_team_lines"]
        return _res(ok, {"offpool": rows, "common_team_lines": len(cw)})

    # ---- 8.4
    def c_8_4a(self):
        """Open-sheet server games only (user decision 2026-12-18: identity is judged on open sheets; a closed-sheet
        game is listed as skipped). The accepted Illusion residue (user decision 2026-12-20) is left out of the count and
        reported (left_out_residue, by event); every other position must be identical. Each other differing position is
        counted by its hidden-information cause."""
        m = self.main_games()
        reps, skipped = [], []
        by_cause = {c: 0 for c in CAUSES}
        by_event = {e: 0 for e in RESIDUE_EVENTS}
        for g in m["games"]:
            gdir = Path(m["games_dir"]) / g["room"]
            if (m["saved"].get(g["room"]) or {}).get("result", {}).get("sheets") == "closed":
                skipped.append({"room": g["room"], "why": "closed sheets (judged by 8.10b, not here)"})
                continue
            log = m["server_logs"].get(g["room"], "")
            if log.startswith("error:"):
                reps.append({"room": g["room"], "error": log})
                continue
            lines = _node(["engine/tools/bot_inputs.js", "server", "--log", log, "--game", gdir], timeout=1800)
            last = lines[-1] if lines else {}
            if last.get("error"):
                reps.append({"room": g["room"], "error": last["error"]})
                continue
            if last.get("rules") == "closed":
                skipped.append({"room": g["room"], "why": "closed sheets (judged by 8.10b, not here)"})
                continue
            for c in CAUSES:
                by_cause[c] += int((last.get("byCause") or {}).get(c, 0))
            for e in RESIDUE_EVENTS:
                by_event[e] += int((last.get("residueByEvent") or {}).get(e, 0))
            reps.append({"room": g["room"], **{k: last.get(k) for k in ("positions", "identical", "residue",
                                                                          "replayErrors", "recordsLeft", "byCause")},
                         "differences": (last.get("differences") or [])[:4]})
        pos = sum(int(r.get("positions") or 0) for r in reps)
        same = sum(int(r.get("identical") or 0) for r in reps)
        left = sum(int(r.get("residue") or 0) for r in reps)
        judged = pos - left
        need = T["8.4a"]["positions"] if self.formal else 1
        broken = [r["room"] for r in reps if "error" in r or r.get("replayErrors") or r.get("recordsLeft")]
        ok = judged >= need and same == judged and not broken
        return _res(ok, {"positions": pos, "judged": judged, "identical": same, "left_out_residue": left,
                         "left_out_by_event": by_event, "different_by_cause": by_cause,
                         "games_not_replayed_whole": broken, "skipped_closed": skipped, "games": reps},
                    {"positions": judged})

    def c_8_4b(self):
        r = one_pass_from_odds(self.all_main())
        return _res(r["passed"] and r["passes"] == {T["8.4b"]["passes_per_decision"]: r["multi_option"]}, r,
                    {"decisions": r["multi_option"]})

    def c_8_4c(self):
        """Open sheets only (user decision 2026-12-18): engine games fed to the bot as Showdown sends them (non-view
        lines mixed in), three quarters from generator teams and a quarter from teams with an Illusion user. Passes only
        when every position is identical. Each differing position is counted by cause: 'illusion' (an opponent's
        disguised Illusion user), 'unshown-queued-move' (a speed-order observation from a queued move never shown),
        'both', 'other'. The leak fix removed training's own leaks; the residue the battle object cannot show (user
        decision 2026-12-20: accepted) is left out of the count by bot_inputs.js's precise rule and reported
        (left_out_residue, by event). positions - residue are judged; every one must be identical."""
        n = self.n["engine_positions"]
        parts = {"open-generator": ("generator", n - n // 4), "open-illusion": ("illusion", n // 4)}
        reps = {}
        by_cause = {c: 0 for c in CAUSES}
        by_event = {e: 0 for e in RESIDUE_EVENTS}
        others = []
        for name, (teams, want) in parts.items():
            lines = _node(["engine/tools/bot_inputs.js", "engine", "--games", want, "--max-positions", want, "--seed",
                           self.seed(f"8.4c:{name}"), "--rules", "open", "--noise", "--teams", teams,
                           "--differences", 5], timeout=3 * 3600)
            last = lines[-1] if lines else {}
            if last.get("error"):
                raise RuntimeError(f"bot_inputs.js engine ({name}): {last['error']}")
            reps[name] = {k: last.get(k) for k in ("games", "positions", "identical", "residue", "residueByEvent",
                                                     "byCause", "illusionPositions", "narrowingErrors", "ordersUnknown")}
            reps[name]["differences"] = (last.get("differences") or [])[:3]
            reps[name]["residue_examples"] = (last.get("residueExamples") or [])[:3]
            for c in CAUSES:
                by_cause[c] += int((last.get("byCause") or {}).get(c, 0))
            for e in RESIDUE_EVENTS:
                by_event[e] += int((last.get("residueByEvent") or {}).get(e, 0))
            others += [dict(o, part=name) for o in (last.get("otherDifferences") or [])[:5]]
        pos = sum(int(r["positions"] or 0) for r in reps.values())
        same = sum(int(r["identical"] or 0) for r in reps.values())
        left = sum(int(r.get("residue") or 0) for r in reps.values())
        judged = pos - left
        return _res(judged >= n and same == judged,
                    {"positions": pos, "judged": judged, "identical": same, "left_out_residue": left,
                     "left_out_by_event": by_event, "different_by_cause": by_cause, "other_differences": others[:5],
                     "rules": "open (closed-sheet games: 8.10b)", "by_part": reps},
                    {"positions": judged})

    # ---- 8.5
    def c_8_5a(self):
        from vespasian.bot.chat import is_win_chance
        rows = []
        for g in self.all_main():
            want = expected_win_lines(g["odds"])
            got = [c for c in chat_lines(g["sent"]) if is_win_chance(c)]
            pre = next((o for o in g["odds"] if o.get("kind") == "preview" and int(o.get("n", 0)) > 1), None)
            rows.append({"room": g["room"], "expected": len(want), "sent": len(got), "same": want == got,
                         "at_preview": bool(pre) and bool(got) and got[0] == want[0]})
        ok = bool(rows) and all(r["same"] and r["at_preview"] for r in rows)
        return _res(ok, {"games": rows, "lines": sum(r["sent"] for r in rows)}, {"games": len(rows)})

    def c_8_5b(self):
        from vespasian.bot import leaks
        rows, bad = [], 0
        for g in self.all_main():
            rep = leaks.scan(g["sent"], team=g["team"] or "", odds=g["odds"])
            odds_leaks = [x for x in rep["leaks"] if x["what"].startswith("odds")]
            n = len(rep["template_violations"]) + len(odds_leaks)
            bad += n
            rows.append({"room": g["room"], "chat_lines": rep["chat_lines"], "violations": rep["template_violations"],
                         "odds_in_messages": odds_leaks[:5]})
        # the odds' only file is the game's own odds.jsonl
        stray = []
        for f in self.out.rglob("*"):
            if f.is_file() and f.name == "odds.jsonl" and not f.parent.parent.parent.name == "games":
                stray.append(str(f))
        ok = bool(rows) and bad <= T["8.5b"]["max_violations"] and not stray
        return _res(ok, {"violations": bad, "games": rows, "odds_files_elsewhere": stray}, {"games": len(rows)})

    def c_8_5c(self):
        live = _bot_import("vespasian.bot.live")
        ws, login = "ws://127.0.0.1:1/showdown/websocket", "http://127.0.0.1:2/action.php"
        off = live.bot_args(live.LiveConfig(ws, login, "vbot"))
        on = live.bot_args(live.LiveConfig(ws, login, "vbot", chat_win_chance=True))
        h = subprocess.run([sys.executable, "-m", "vespasian.bot", "live", "--help"], cwd=ROOT, capture_output=True,
                           text=True, timeout=60)
        ok = "--no-chat" in off and "--no-chat" not in on and T["8.5c"]["flag"] in h.stdout
        return _res(ok, {"default_args_have_no_chat": "--no-chat" in off, "flag_args_have_no_chat": "--no-chat" in on,
                         "flag_in_help": T["8.5c"]["flag"] in h.stdout})

    # ---- 8.6
    def c_8_6a(self):
        import torch

        from vespasian.bot.brain import Brain
        from vespasian.model import sampling
        b = Brain(torch.nn.Identity(), games_dir=self.games_dir("inproc-8.6a"))
        modes = Counter(o.get("mode") for g in self.all_main() for o in g["odds"] if int(o.get("n", 0)) > 1)
        ok = (b.choose is sampling.choose and b.mode == T["8.6a"]["mode"] and sampling.TRIM_RATIO ==
              T["8.6a"]["trim_ratio"] and set(modes) == {"trimmed"})
        return _res(ok, {"chooser": f"{b.choose.__module__}.{b.choose.__name__}", "default_mode": b.mode,
                         "trim_ratio": sampling.TRIM_RATIO, "game_modes": dict(modes)})

    def _rows(self, n: int, seed_name: str) -> list[dict]:
        from vespasian.verify.phase5 import sample_rows
        return sample_rows(n, self.seed(seed_name))

    def c_8_6b(self):
        from vespasian.bot import models
        from vespasian.bot.brain import Brain
        n = self.n["top_decisions"]
        model, meta = models.latest(self._league()) if self.formal else models.v0(self.seed("model"))
        rows = self._rows(n, "positions:8.6b")
        games = self.games_dir("inproc-8.6b")
        b = Brain(model, mode="top", games_dir=games, seed=self.seed("8.6b"))
        hits = 0
        for q, r in enumerate(rows[:n]):
            head = {"t": "decide", "g": "battle-top-1", "q": q, "n": r["n"],
                    "kind": "preview" if r["obs4"].get("preview") else "turn", "turn": q}
            rep = b.decide(head, r["block"])
            line = json.loads((games / "battle-top-1" / "odds.jsonl").read_text().splitlines()[-1])
            hits += int(line["probs"][rep["i"]] == max(line["probs"]) and line["mode"] == "top")
        need = T["8.6b"]["required"] if self.formal else n
        return _res(hits >= need and len(rows) >= n, {"decisions": min(len(rows), n), "favourite": hits,
                                                      "model_version": meta.get("version")}, {"decisions": n})

    # ---- 8.7
    def _reply_times(self, games) -> list[float]:
        return [float(x["reply_s"]) for g in games for x in g["decisions"] if x.get("reply_s") is not None]

    def c_8_7a(self):
        require_quiet()
        sess = _bot_import("vespasian.bot.session")
        with self.session("idle") as s:
            gs = self.standin(s, "8.7a", games=self.n["games"])
            saved = [read_game(Path(s.games_dir) / g["room"]) for g in gs]
        rep = sess.reply_time_report(self._reply_times(saved), limit_s=T["8.7a"]["p95_s"])
        return _res(rep["passed"], rep, {"replies": rep["count"]})

    def c_8_7b(self):
        sess = _bot_import("vespasian.bot.session")
        load = _TrainingLoad(self.out / "load-8.7b", self.seed("8.7b:load"), formal=self.formal)
        with load:
            with self.session("loaded") as s:
                gs = self.standin(s, "8.7b", games=self.n["games"])
                saved = [read_game(Path(s.games_dir) / g["room"]) for g in gs]
        rep = sess.reply_time_report(self._reply_times(saved), limit_s=T["8.7b"]["p95_s"])
        rep["load"] = load.report()
        return _res(rep["passed"] and load.ran, rep, {"replies": rep["count"]},
                    note=None if self.formal else "information only (the machine is shared)")

    def c_8_7c(self):
        gs = self.main_games()["games"]
        t = sum(int(g.get("timeouts", 0)) for g in gs)
        return _res(len(gs) >= self.n["games"] and t <= T["8.7c"]["max_timeouts"], {"games": len(gs), "timeouts": t})

    # ---- 8.8
    def c_8_8a(self):
        m = self.main_games()
        rows = [{"room": g["room"], "missing": g["missing"]} for g in m["saved"].values()]
        saved = sum(1 for r in rows if not r["missing"])
        frac = saved / len(rows) if rows else 0.0
        return _res(len(rows) >= self.n["games"] and frac >= T["8.8a"]["saved_fraction"],
                    {"games": len(rows), "saved": saved, "incomplete": [r for r in rows if r["missing"]]})

    def c_8_8b(self):
        present = [m for m in BOT_MODULES if (ROOT / (m.replace(".", "/") + ".py")).exists()]
        code = ("import sys, importlib\n"
                f"for m in {present!r}: importlib.import_module(m)\n"
                "print('\\n'.join(sorted(m for m in sys.modules if m.startswith('vespasian.'))))")
        p = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=300)
        loaded = set(p.stdout.split()) if p.returncode == 0 else set()
        bad = sorted(loaded & set(FORBIDDEN_MODULES))
        rooms = [g["room"] for g in self.all_main()] if "main" in self._cache else []
        stores = [d for d in (ROOT / "runs").glob("*") if d.is_dir() and d.name != "phase-8"]
        hits = find_rooms(rooms, stores, exclude=[self.out, *bot_output_dirs(stores)]) if rooms else []
        ok = p.returncode == 0 and not bad and not hits and len(hits) <= T["8.8b"]["max_in_training"]
        return _res(ok, {"bot_modules": present, "forbidden_loaded": bad, "import_error": p.stderr[-500:] or None,
                         "rooms_searched": len(rooms), "stores": [str(s) for s in stores], "in_training": hits})

    def c_8_8c(self):
        a = self.aux_games()
        base = Path(a["games_dir"])
        counted = (base / "results.jsonl").read_text() if (base / "results.jsonl").exists() else ""
        rows = []
        for case in ("forfeit", "leave"):
            for g in a[case]:
                res = read_game(base / g["room"])["result"]
                rows.append({"case": case, "room": g["room"], "ended": g.get("ended"), "saved": bool(res),
                             "counted": res.get("counted"), "in_results": g["room"] in counted})
        recorded = sum(1 for r in rows if r["counted"] or r["in_results"])
        ok = len(rows) >= T["8.8c"]["cases"] and all(r["saved"] for r in rows) \
            and recorded <= T["8.8c"]["max_recorded_results"]
        return _res(ok, {"cases": rows, "recorded_results": recorded})

    # ---- 8.9
    def c_8_9a(self):
        from vespasian.bot import leaks
        rows, total = [], 0
        for g in self.all_main():
            if not g["team"]:
                rows.append({"room": g["room"], "error": "no team in the game folder (result.json 'team')"})
                total += 1
                continue
            stats = leaks.stats_from_requests(g["log"])
            rep = leaks.scan(g["sent"], team=g["team"], odds=g["odds"], stats=stats)
            total += len(rep["leaks"])
            rows.append({"room": g["room"], "messages": rep["messages"], "leaks": rep["leaks"][:5],
                         "tokens": rep["tokens"]})
        # negative control: a planted nature, Stat Point and odds line is found
        g0 = next((g for g in self.all_main() if g["team"]), None)
        control = None
        if g0:
            mons = leaks.unpack(g0["team"])
            mon = next((m for m in mons if any(v > 0 for v in m["evs"].values())), mons[0])
            sp = next(((k, v) for k, v in mon["evs"].items() if v > 0), ("hp", 0))
            p = max((o for o in g0["odds"] if o.get("probs")), key=lambda o: len(o["probs"]), default=None)
            planted = [f"{g0['room']}|my {mon['species']} is {mon['nature']}",
                       f"{g0['room']}|{sp[1]} {leaks.STAT_NAMES[sp[0]]}",
                       *([f"{g0['room']}|{100 * max(p['probs']):.0f}%"] if p else [])]
            found = []
            for line in planted:
                rep = leaks.scan(g0["sent"] + [line], team=g0["team"], odds=g0["odds"])
                found.append(any(x["message"] == line for x in rep["leaks"]))
            control = {"planted": len(planted), "found": sum(found)}
        ok = bool(rows) and total <= T["8.9a"]["max_leaks"] and control is not None \
            and control["found"] == control["planted"]
        return _res(ok, {"leaks": total, "games": rows, "negative_control": control}, {"games": len(rows)})

    def c_8_9b(self):
        rows = []
        for g in self.all_main():
            withsheet = [x for x in g["decisions"] if x.get("natureFiltered") is not None]
            rows.append({"room": g["room"], "decisions": len(g["decisions"]), "with_sheet": len(withsheet),
                         "filtered": sum(1 for x in withsheet if x.get("natureFiltered") is True),
                         "sheets": g["result"].get("sheets")})
        tot = sum(r["with_sheet"] for r in rows)
        filt = sum(r["filtered"] for r in rows)
        open_games = [r for r in rows if r["sheets"] == "open"]
        frac = filt / tot if tot else 0.0
        ok = tot > 0 and frac >= T["8.9b"]["filtered_fraction"] and all(r["with_sheet"] > 0 for r in open_games)
        return _res(ok, {"decisions_with_sheet": tot, "filtered": filt, "fraction": frac, "games": rows})

    # ---- 8.10
    def c_8_10a(self):
        a = self.aux_games()
        base = Path(a["games_dir"])
        sets = []
        for games in a["bo3"]:
            fresh = all((read_game(base / g["room"])["decisions"] or [{}])[0].get("kind") == "preview" for g in games)
            sets.append({"games": len(games), "errors": sum(int(g.get("errors", 0)) for g in games),
                         "rooms": len({g["room"] for g in games}), "fresh_each": fresh})
        ok = len(sets) >= self.n["bo3_sets"] and all(2 <= s["games"] <= 3 and s["rooms"] == s["games"]
                                                     and s["errors"] <= T["8.10a"]["max_errors"] and s["fresh_each"]
                                                     for s in sets)
        return _res(ok, {"sets": sets})

    def c_8_10b(self):
        """Sheets denied (user decision 2026-12-18): each game (a) played to its end, (b) flagged closed-sheet and
        off-training in its result, every decision and odds line, the results file and the bot's log, (c) reported
        apart from the open-sheet games (its own win rate), (d) never given the hidden sheet (no opponent |showteam|
        line in what the bot was sent, and no decision read a filtered sheet)."""
        a = self.aux_games()
        base = Path(a["games_dir"])
        results = _bot_import("vespasian.bot.results")
        summary = results.summarize(base)
        results_lines = []
        rf = base / "results.jsonl"
        if rf.is_file():
            results_lines = [json.loads(x) for x in rf.read_text().splitlines() if x.strip()]
        rows = []
        for g in a["closed"]:
            d = base / g["room"]
            saved = read_game(d)
            res = saved["result"] or {}
            decs = saved["decisions"] or []
            odds = saved["odds"] or []
            opp = "p1" if (decs[0].get("side") if decs else None) == "p2" else "p2"
            log = (d / "battle.log").read_text() if (d / "battle.log").is_file() else ""
            line = next((x for x in results_lines if x.get("room") == g["room"]), None)
            rows.append({
                "room": g["room"], "errors": g.get("errors"), "invalid": g.get("invalid"), "ended": g.get("ended"),
                "sheets": res.get("sheets"),
                "flagged": (res.get("sheets") == "closed" and res.get("off_training") is True and bool(decs)
                            and all(x.get("rules") == "closed" and x.get("off_training") is True for x in decs)
                            and all(x.get("rules") == "closed" and x.get("off_training") is True for x in odds)
                            and bool(line) and line.get("sheets") == "closed" and line.get("off_training") is True),
                "apart": g["room"] in summary["closed"]["rooms"] and g["room"] not in summary["open"]["rooms"],
                "sheet_never_given": (f"|showteam|{opp}|" not in log
                                      and all(x.get("natureFiltered") is None for x in decs)),
            })
        played = sum(1 for r in rows if r["ended"] in ("win", "tie"))
        flagged = sum(1 for r in rows if r["sheets"] == "closed" and r["flagged"])
        ok = (len(rows) >= self.n["closed"] and played == len(rows)
              and flagged / max(1, len(rows)) >= T["8.10b"]["flagged_fraction"]
              and all(r["apart"] and r["sheet_never_given"] for r in rows)
              and sum(int(r["errors"] or 0) for r in rows) <= T["8.10b"]["max_errors"])
        return _res(ok, {"games": rows, "played_to_end": played, "flagged": flagged,
                         "reported_apart": {"open": {k: summary["open"][k] for k in ("games", "won", "win_rate")},
                                            "closed": {k: summary["closed"][k] for k in ("games", "won", "win_rate")}}})

    # ---- 8.11
    def _ensure_session(self):
        if not self.sessions:
            with self.session("safety", page=True):
                time.sleep(3)

    def c_8_11a(self):
        from vespasian.bot import safety
        self._ensure_session()
        rows = []
        for r in self.sessions:
            ok, off = safety.loopback_only(r.get("listening", []))
            rows.append({"session": r["name"], "listening": r.get("listening", []), "offenders": off,
                         "has_listeners": bool(r.get("listening"))})
        other = sum(len(r["offenders"]) for r in rows)
        allowed = set(T["8.11a"]["allowed_listen"]) == set(safety.LOOPBACK)
        ok = allowed and other <= T["8.11a"]["max_other"] and all(r["has_listeners"] for r in rows)
        return _res(ok, {"sessions": rows, "other_addresses": other})

    def c_8_11b(self):
        self._ensure_session()
        rows = [{"session": r["name"], "lan": r.get("lan"), "refused": r.get("lan_refused", {})} for r in self.sessions]
        lan = next((r["lan"] for r in rows if r["lan"]), None)
        tried = [v for r in rows for v in r["refused"].values() if v is not None]
        ok = all(v is T["8.11b"]["refused"] for v in tried) and (bool(tried) or lan is None)
        note = "this Mac has no network address right now: nothing to connect to" if lan is None else None
        return _res(ok, {"sessions": rows, "connections_tried": len(tried)}, note=note)

    def c_8_11c(self):
        from vespasian.bot import safety
        self._ensure_session()
        rows = [{"session": r["name"], **(r.get("connections") or {})} for r in self.sessions]
        outside = sum(len(r.get("outside", [])) for r in rows)
        samples = iter([[{"pid": 1, "remote": "127.0.0.1:9"}], [{"pid": 1, "remote": "203.0.113.9:443"}]])
        c = safety.ConnectionCounter([1], every_s=0.05, reader=lambda pids: next(samples, [])).start()
        time.sleep(0.4)
        control = c.stop()
        ok = (outside <= T["8.11c"]["max_outside_connections"] and all(r.get("samples", 0) > 0 for r in rows)
              and control["outside"] == [{"pid": 1, "remote": "203.0.113.9:443"}])
        return _res(ok, {"outside": outside, "sessions": [{k: r.get(k) for k in ("session", "samples", "outside",
                                                                                   "read_errors")} | {
            "seen": len(r.get("seen", []))} for r in rows], "negative_control": control["outside"]})

    def c_8_11d(self):
        live = _bot_import("vespasian.bot.live")
        cases = {}
        with tempfile.TemporaryDirectory() as td:
            fail = Path(td) / "security-fail"
            fail.write_text("#!/bin/sh\nexit 44\n")
            fail.chmod(0o755)
            ok_kc = Path(td) / "security-ok"
            ok_kc.write_text("#!/bin/sh\necho from-keychain\n")
            ok_kc.chmod(0o755)

            def refused(**kw):
                try:
                    live.preflight(**kw)
                    return False
                except live.LiveRefused:
                    return True
            cases["no_flag_refused"] = refused(confirm=False, account="vbot", env={live.PASSWORD_ENV: "x"},
                                               keychain_cmd=[str(fail)])
            cases["no_password_refused"] = refused(confirm=True, account="vbot", env={}, keychain_cmd=[str(fail)])
            cases["environment"] = live.preflight(confirm=True, account="vbot", env={live.PASSWORD_ENV: "e"},
                                                  keychain_cmd=[str(fail)]) == "e"
            cases["keychain"] = live.preflight(confirm=True, account="vbot", env={},
                                               keychain_cmd=[str(ok_kc)]) == "from-keychain"
        p = subprocess.run([sys.executable, "-m", "vespasian.bot", "live", "--account", "vbot"], cwd=ROOT,
                           capture_output=True, text=True, timeout=60,
                           env={**os.environ, live.PASSWORD_ENV: "never-used-8.11d"})
        cases["cli_without_flag_exit_2"] = p.returncode == 2 and "never-used-8.11d" not in p.stdout + p.stderr
        refusals = sum(cases[k] for k in ("no_flag_refused", "no_password_refused", "cli_without_flag_exit_2"))
        ok = refusals >= T["8.11d"]["cases"] and cases["environment"] and cases["keychain"]
        return _res(ok, cases)

    def c_8_11e(self):
        from vespasian.bot import safety
        live = _bot_import("vespasian.bot.live")
        sess = _bot_import("vespasian.bot.session")
        secret = "planted-test-password-" + os.urandom(8).hex()
        rt = self.out / "stub-login"
        stub = live.LoginStub()
        srv = sess.start_server(rt, login_stub=stub)
        try:
            cfg = live.LiveConfig(f"ws://127.0.0.1:{srv.port}/showdown/websocket", stub.url, "vbottest")
            out = live.login_only(cfg, password=secret, runtime=rt, timeout=60)
        finally:
            srv.stop()
            stub.close()
        roots = [r for r in (rt, self.out, ROOT / "runs", ROOT / "games") if r.exists()]
        hits = safety.find_secret(secret, roots)
        in_output = secret in repr(out)
        with tempfile.TemporaryDirectory() as td:   # negative control: a planted copy is found
            (Path(td) / "deep").mkdir()
            (Path(td) / "deep" / "log.jsonl").write_text(json.dumps({"x": secret}) + "\n")
            control = len(safety.find_secret(secret, [td])) == 1
        ok = out.get("logged_in") is True and not hits and not in_output and control \
            and len(hits) <= T["8.11e"]["max_hits"]
        return _res(ok, {"logged_in": out.get("logged_in"), "hits": [str(h) for h in hits],
                         "in_output": in_output, "roots": [str(r) for r in roots], "negative_control_found": control})

    # ---- 8.12
    def _expected_facts(self):
        live = _bot_import("vespasian.bot.live")
        return live, live.local_facts()

    def c_8_12a(self):
        live, exp = self._expected_facts()
        fid = FROZEN["format_id"]
        other = json.loads(json.dumps(exp))
        other["version"] = "0" * 40
        other["formats"][fid]["rules"] = list(other["formats"][fid]["rules"]) + ["Item Clause = 2"]
        rep = live.guard(other, exp)
        text = " ".join(rep["differences"])
        ok = rep["ok"] is False and "Item Clause = 2" in text and "0000000" in text
        return _res(ok == T["8.12a"]["must_refuse"], rep)

    def c_8_12b(self):
        live, exp = self._expected_facts()
        sess = _bot_import("vespasian.bot.session")
        srv = sess.start_server(self.out / "guard-server")
        try:
            facts = live.server_facts(f"ws://127.0.0.1:{srv.port}/showdown/websocket")
        finally:
            srv.stop()
        rep = live.guard(facts, exp)
        return _res(rep == {"ok": True, "differences": []} and not T["8.12b"]["must_refuse"], rep)

    # ---- standing rows
    def c_reg(self):
        from vespasian.verify import fast as fast_suite
        r = fast_suite.run(out_path=self.out / "fast.json") if self.formal else self._fast_dev(fast_suite)
        return _res(r["passed"], {"passed": r["passed"], "seconds": r["seconds"],
                                  "target_s": T["reg"]["fast_suite_target_s"],
                                  "within_target": r["seconds"] <= T["reg"]["fast_suite_target_s"],
                                  "deselected": r.get("deselected", []),
                                  "suites": [{k: x.get(k) for k in ("name", "passed", "seconds", "summary", "tail")}
                                             for x in r["suites"]]})

    def _fast_dev(self, fast_suite) -> dict:
        """The fast suite at 2 processes (Phase 5's development deselects)."""
        from vespasian.calc.hygiene import build_env
        from vespasian.verify.phase5 import DEV_DESELECT
        n = "2"
        t0 = time.monotonic()
        suites = []
        for name, _cmd, argv in fast_suite.SUITES:
            if name == "node":
                argv = [argv[0], "--test", f"--test-concurrency={n}", *argv[2:]]
            elif name == "cargo":
                argv = [*argv, "-j", n, "--offline"]
            elif name == "pytest":
                argv = [*argv, "-p", "no:cacheprovider", *[f"--deselect={d}" for d in DEV_DESELECT]]
            env = None
            if name == "cargo":
                env = build_env(ROOT)
                for k in ("CARGO_HOME", "CARGO_TARGET_DIR"):
                    if os.environ.get(k):
                        env[k] = os.environ[k]
            t = time.monotonic()
            p = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True, env=env)
            out = (p.stdout or "") + (p.stderr or "")
            (self.out / f"fast-{name}.log").write_text(out)
            suites.append({"name": name, "passed": p.returncode == 0, "seconds": round(time.monotonic() - t, 2),
                           "summary": fast_suite._summary(name, out), "tail": out[-3000:] if p.returncode else ""})
        return {"suites": suites, "passed": all(x["passed"] for x in suites), "deselected": list(DEV_DESELECT),
                "seconds": round(time.monotonic() - t0, 2)}

    def c_exit(self):
        r, code = exit_check()
        return _res(code == 0, r["measured"])


class _TrainingLoad:
    """8.7b's "training runs beside it": the Phase 5 learner's sustained run (vespasian.bench.throughput5, the 5.3
    harness) in a thread of this process while the bot plays. Development calls keep it to the shared machine's
    2 processes."""

    def __init__(self, out: Path, seed: int, formal: bool):
        self.out, self.seed, self.formal = Path(out), int(seed), formal
        self.result = None
        self.error = None
        self.ran = False
        self._t = None

    def _run(self):
        try:
            from vespasian.bench.throughput5 import run
            workers = FROZEN["workers"] if self.formal else 2
            self.result = run(3600 if self.formal else 300, workers, self.seed, self.out, dev=not self.formal)
            self.ran = True
        except Exception as e:  # noqa: BLE001 - reported with the check
            self.error = f"{type(e).__name__}: {e}"

    def __enter__(self):
        self._t = threading.Thread(target=self._run, name="training-load", daemon=True)
        self._t.start()
        time.sleep(30)    # let the learner start before the bot is measured
        self.ran = self.error is None and self._t.is_alive()
        return self

    def __exit__(self, *exc):
        return False

    def report(self) -> dict:
        return {"running_when_measured": self.ran, "error": self.error}


# ------------------------------------------------------------------------------------- verify.json helpers
def exit_check() -> tuple[dict, int]:
    status = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True)
    lines = status.stdout.splitlines() if status.returncode == 0 else None
    runs_absent = not Path(RUNS_DIR).exists()
    ok = runs_absent and lines == []
    res = {"title": TITLES.get("exit", "exit"), "status": "pass" if ok else "fail",
           "measured": {"runs_phase_8_absent": runs_absent, "git_status_clean": lines == [],
                        "git_status": (lines or [])[:50]},
           "threshold": dict(T["exit"]), "at": _now(), "env": snapshot()}
    return res, 0 if ok else 1


def _blank(cid: str) -> dict:
    return _jsonable({"title": TITLES.get(cid, cid), "status": "not_run", "measured": None, "threshold": dict(T[cid]),
                      "counts": {}, "seeds": {}, "run_seed": None, "formal": None, "env": None, "started": None,
                      "finished": None, "seconds": None})


def _summary(checks: dict) -> dict:
    by = {s: [c for c, x in checks.items() if x["status"] == s] for s in ("pass", "fail", "error", "not_run")}
    return {"pass": len(by["pass"]), "fail": len(by["fail"]), "error": len(by["error"]), "not_run": len(by["not_run"]),
            "failed": by["fail"], "errors": by["error"], "not_run_ids": by["not_run"],
            "not_built": [c for c, x in checks.items() if x.get("not_built")]}


def _load(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        v = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return v if v.get("phase") == 8 else None


def _write(v: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(v, indent=1, default=str, ensure_ascii=False))
    tmp.replace(path)


def parse_only(only) -> list[str] | None:
    if only is None:
        return None
    ids = [x.strip() for part in (only if isinstance(only, (list, tuple)) else [only]) for x in part.split(",")
           if x.strip()]
    for x in ids:
        if x not in CHECK_IDS:
            raise UnknownCheck(x)
    return ids


def _order(todo: list[str]) -> list[str]:
    timed = [c for c in TIMED if c in todo]    # 8.7a first, on a quiet, cool machine
    last = [c for c in LAST if c in todo]      # the readings over every session of the call, then reg and exit
    return timed + [c for c in todo if c not in timed and c not in last] + last


# ---------------------------------------------------------------------------------------------------- run
def run(only=None, out_dir=None, dev: bool = False, run_seed: int | None = None) -> tuple[dict, int]:
    from vespasian.bot import models
    ids = parse_only(only)
    formal = not dev
    todo = [c for c in CHECK_IDS if c not in TIMED and c != "exit"] if ids is None else list(ids)
    if formal:
        formal_guard(source=models.SOURCE, manifest=Path(MANIFEST), run_seed=None)
        att = load_attempts()
        done_for = [c for c in todo if attempts_used(att, c) >= MAX_ATTEMPTS]
        if done_for:
            raise Refused(f"attempts used up for {', '.join(done_for)} ({MAX_ATTEMPTS} real failures each) [A1]: stop "
                          "and ask")
        if run_seed is None:
            run_seed = seedlib.fresh_run_seed()
        formal_guard(source=models.SOURCE, manifest=Path(MANIFEST), run_seed=run_seed, names=SEED_NAMES, todo=todo)
    else:
        if "8.7a" in todo:
            require_quiet()
        if run_seed is None:
            run_seed = seedlib.fresh_run_seed() % 2**31
        register_dev_seed(run_seed, f"verify phase-8 --dev ({','.join(ids) if ids else 'all'})")
    out = Path(out_dir) if out_dir else (RUNS_DIR if formal else DEV_DIR)
    out.mkdir(parents=True, exist_ok=True)
    path = out / "verify.json"
    p8 = Phase8(out, run_seed, formal)
    prev = _load(path)
    v = {"phase": 8, "started": _now(), "finished": None, "formal": formal, "full_call": formal and ids is None,
         "run_seed": run_seed, "seeds": {}, "git": _git_info(), "frozen": dict(FROZEN), "counts": _jsonable(p8.n),
         "model_source": models.SOURCE, "calc_mode": p8.calc_mode,
         "command": " ".join(["python -m vespasian.verify", *sys.argv[1:]]), "env": {"start": snapshot()},
         "checks": {cid: _blank(cid) for cid in CHECK_IDS}, "summary": None, "history": []}
    if prev:
        for cid in CHECK_IDS:
            if cid in prev.get("checks", {}) and ids is not None:
                v["checks"][cid] = prev["checks"][cid]
        v["history"] = prev.get("history", []) + [{k: prev.get(k) for k in ("started", "finished", "run_seed", "formal",
                                                                             "full_call", "command")}]
    order = _order(todo)
    ran: list[str] = []

    def save():
        v["seeds"] = dict(p8.seeds)
        v["sessions"] = _jsonable(p8.sessions)
        v["summary"] = _summary(v["checks"])
        v["summary"]["this_call"] = {"ran": ran, "passed": [c for c in ran if v["checks"][c]["status"] == "pass"]}
        _write(v, path)

    from vespasian.verify.phase5 import Heartbeat, env_summary
    _log(f"{'FORMAL' if formal else 'development'} call, run seed {run_seed}, {len(order)} checks -> {path}")
    save()
    with Heartbeat(p8.progress, "verify phase-8", run_seed, len(order), done_fn=lambda: len(ran)):
        for cid in order:
            rec = _blank(cid)
            rec.update(started=_now(), formal=formal, run_seed=run_seed)
            _log(f"{cid} {TITLES.get(cid, '')[:100]}")
            t0 = time.monotonic()
            log = out / "env" / f"{cid}.jsonl"
            log.parent.mkdir(parents=True, exist_ok=True)
            log.unlink(missing_ok=True)
            before = set(p8.seeds)
            env = EnvLogger(log, every_s=ENV_EVERY_S)
            try:
                with env:
                    r = p8.fn_for(cid)()
                rec.update(status="pass" if r["ok"] else "fail", measured=_jsonable(r["measured"]),
                           counts=_jsonable(r["counts"]))
                if r.get("note"):
                    rec["note"] = r["note"]
            except NotBuilt as e:
                rec.update(status="error", not_built=True, error=f"not built yet: {e}")
            except Exception as e:  # recorded as an error; the other checks still run
                rec.update(status="error", error=f"{type(e).__name__}: {e}", traceback=traceback.format_exc()[-4000:])
            rec["seeds"] = {"run_seed": run_seed, **{k: p8.seeds[k] for k in p8.seeds if k not in before}}
            rec["env"] = env_summary(env.records)
            rec["finished"] = _now()
            rec["seconds"] = round(time.monotonic() - t0, 2)
            v["checks"][cid] = rec
            ran.append(cid)
            if formal:
                record_attempt(cid, rec)
            _log(f"{cid}: {rec['status'].upper()} ({rec['seconds']} s)" +
                 (f" [{rec['error'][:200]}]" if rec.get("error") else ""))
            save()
    v["finished"] = _now()
    v["env"]["end"] = snapshot()
    save()
    code = 0 if ran and all(v["checks"][c]["status"] == "pass" for c in ran) else 1
    return v, code


def _git_info() -> dict:
    from vespasian.verify.phase5 import git_info
    return git_info()


__all__ = ["run", "exit_check", "check_seeds", "register_dev_seed", "require_quiet", "formal_guard", "CHECK_IDS",
           "TITLES", "Refused", "UnknownCheck", "NotBuilt", "read_game", "one_pass_from_odds", "expected_win_lines"]
