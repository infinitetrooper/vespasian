"""Check 5.12, no look-ahead: one forward pass per decision, the action drawn from that pass alone, and no search
module in our code (docs/verification/phase-5.md, reading 8). The wrapper is reused by 6.1 and 8.4.

    PassCounter(model)     an nn.Module the actor uses in place of a model. Every call is one forward pass: it records,
        for each row of the batch, the decision key the actor put in the batch (batch["_keys"], or the attribute
        batch._keys: (game id, side, q) per real row, padding rows after them) and that row's policy output.
        A call whose batch has no keys counts as "unkeyed rows" (a pass not tied to a decision the actor answered,
        which one_pass_report fails).
        .passes_for(key) -> how many passes included that decision; .policy_for(key) -> the logits it gave (the legal
        part only: the positions where opt_mask is set, else where the logit is finite); .reset()
        .model is the wrapped model; attribute access falls through to it (eval, to, state_dict work as before).
    one_pass_report(counter, played) -> {"decisions", "multi_option", "max_passes", "min_passes", "drawn_from_pass",
        "single_with_pass", "unplayed_passes", "unkeyed_rows", "failures", "passed"}
        played: [{"key", "n", "action", "mode"}] for every decision the actor answered. A decision with n > 1 must have
        exactly 1 pass, and the played action must be one vespasian.model.sampling.choose can give from that pass's
        logits in the recorded mode: the favourite for "top" (any option tied with it), inside the trimmed
        distribution's support for "trimmed", inside the full distribution's support for "train". A decision with
        n == 1 is forced (no model call): 0 passes. A pass over a key no decision was played for, or over rows with no
        key, also fails.
        Look-ahead (check 5.12f, docs/think-ahead-plan.md 4.7): a decision a look-ahead was asked for has "look" in its
        entry: {"max_leaves", "mode", "cand", "status": "looked" | "raw" | "lost" | "open"} (vespasian.lookahead.driver). Its one
        pass is counted as any other's; a move from the table ("looked") must be one of the candidates, the raw policy's
        move ("raw", or mode "advice") one its pass can give, and a decision whose game ended first ("lost") played none.
        The look-ahead's own rows carry the key (game id, side, q, "la", id). Each must belong to such a decision, and a
        decision may have at most max_leaves of them. With any of these the report has "look_ahead": the counts.
    lookahead_loaded() -> [module names]    the look-ahead modules this process has loaded (5.12e: none at depth 0)
    scan_for_search(roots=None, extra=()) -> [hit]   hit = {"path", "line", "pattern", "text"}
        The automated search of our own code for a search module (5.12d). Two pattern groups:
          SEARCH_PATTERNS  tree search, Monte Carlo search, minimax, expectimax, alpha-beta, UCB/PUCT selection, a
                           search module import: looked for in every file of our code;
          COPY_PATTERNS    a battle copied (fromJSON, toJSON(), (de)serializeBattle, structuredClone, a second
                           new Battle) or stepped forward (makeChoices, commitChoices, BattleStream): looked for in the
                           decision path, i.e. the Node worker (engine/src/worker.js) and every file it requires,
                           found by following its require() calls. Phase 3's verification harnesses (engine/src/
                           harness, engine/src/reference, engine/src/calc/gen, engine/tools) copy battles on purpose to
                           check the calculator; they are outside the worker's require graph, which the scan proves
                           each time by building the graph.
        Default roots: vespasian/, engine/src, engine/tools, showdown-live/, calc/, encoder/ (Python, JavaScript
        and Rust files; never node_modules, target, tests, docs or data). With roots given, every file under them is treated as
        decision path (the planted negative control uses this). `extra`: more (name, regex) search patterns.
        The look-ahead (docs/think-ahead-plan.md) is a setting, not hidden: its own folders (LOOKAHEAD_DIRS) copy and step
        simulated battles and are named in the report instead of scanned. Everything else is scanned as before, with the
        worker's require graph cut at one place: LOOKAHEAD_DOOR, the only file of the decision path that may require
        them. Another file that does is a hit ("lookahead_door"), and so is a worker that requires the door outside
        the branch for a game frame with `la`.
        ALLOWED lists the expected hits (the game's own `new Battle` in engine/src/game.js) with the reason; an
        allowed pattern found more often than allowed is a hit. This module's own pattern list is not scanned.
    scan_report(roots=None) -> {"hits", "allowed", "files", "decision_path", "patterns"} (what the check records).
"""
from __future__ import annotations

import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

import torch

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ROOTS = ("vespasian", "engine/src", "engine/tools", "showdown-live", "calc", "encoder")
WORKER = "engine/src/worker.js"
EXTS = {".py", ".js", ".rs", ".mjs", ".cjs"}
SKIP_DIRS = {"node_modules", "target", "tests", "test", "docs", "data", "__pycache__", ".venv", "fixtures",
             "scenarios"}

SEARCH_PATTERNS = (
    ("mcts", r"(?i)mcts"),
    ("monte_carlo_search", r"(?i)monte[\s_-]*carlo[\s_-]*(?:tree[\s_-]*)?search"),
    ("minimax", r"(?i)minimax|negamax"),
    ("expectimax", r"(?i)expecti[\s_-]?max"),
    ("alpha_beta", r"(?i)alpha[\s_-]?beta"),
    ("tree_search", r"(?i)tree[\s_-]?search|search[\s_-]?tree|\bpuct\b|\bucb1?\b|\buct\b"),
    ("search_import", r"(?i)^\s*(?:from\s+[\w.]*search\w*\s+import|import\s+[\w.]*search\w*)|require\(\s*['\"][^'\"]*search[^'\"]*['\"]\s*\)"),
)
COPY_PATTERNS = (
    ("battle_from_json", r"\bfromJSON\s*\("),
    ("battle_to_json", r"\.toJSON\s*\(\s*\)"),
    ("serialize_battle", r"(?i)(?:de)?serializeBattle\s*\("),
    ("structured_clone", r"structuredClone\s*\(|(?i:clone_?battle)|cloneDeep\s*\("),
    ("new_battle", r"\bnew\s+(?:\w+\.)*Battle\s*\("),
    ("battle_stream", r"\bBattleStream\b"),
    ("step_forward", r"\.(?:makeChoices|commitChoices)\s*\("),
)
# (path, pattern) -> (count allowed, why)
ALLOWED = {
    ("engine/src/game.js", "new_battle"): (1, "the game's own battle (one per game; Game's constructor)"),
}
SELF = Path(__file__).resolve()
LOOKAHEAD_DIRS = ("engine/src/lookahead", "vespasian/lookahead")
LOOKAHEAD_DOOR = "engine/src/lookahead_seam.js"
_DOOR_BRANCH = re.compile(r"\n\tif \(m\.la\) \{[^\n]*\n\t\tif \(!LA\) LA = require\('\./lookahead_seam'\)")


# ------------------------------------------------------------------------------------------------- the counter
def _keys_of(batch):
    if isinstance(batch, dict) or hasattr(batch, "get"):
        try:
            k = batch.get("_keys")
        except Exception:  # pragma: no cover - a mapping that refuses get
            k = None
        if k is not None:
            return list(k)
    k = getattr(batch, "_keys", None)
    return list(k) if k is not None else None


def _mask_of(batch):
    for name in ("opt_mask",):
        try:
            m = batch[name]
        except (KeyError, TypeError, IndexError):
            m = getattr(batch, name, None)
        if m is not None:
            return m
    return None


class PassCounter(torch.nn.Module):
    def __init__(self, model):
        super().__init__()
        self.model = model
        self.passes: Counter = Counter()
        self.policy: dict = {}
        self.calls = 0
        self.unkeyed_rows = 0

    def reset(self) -> None:
        self.passes = Counter()
        self.policy = {}
        self.calls = 0
        self.unkeyed_rows = 0

    def forward(self, batch, *args, **kwargs):
        out = self.model(batch, *args, **kwargs)
        self.calls += 1
        keys = _keys_of(batch)
        logits = out.logits.detach()
        if keys is None:
            self.unkeyed_rows += int(logits.shape[0])
            return out
        lg = logits[: len(keys)].float().cpu()
        mask = _mask_of(batch)
        mask = None if mask is None else mask.detach()[: len(keys), : lg.shape[1]].cpu()
        for r, key in enumerate(keys):
            key = tuple(key)
            self.passes[key] += 1
            if _is_look(key):
                continue
            row = lg[r]
            keep = mask[r] if mask is not None else torch.isfinite(row)
            self.policy[key] = row[keep].clone()
        return out

    def passes_for(self, key) -> int:
        return int(self.passes.get(tuple(key), 0))

    def policy_for(self, key):
        return self.policy.get(tuple(key))


def _is_look(key) -> bool:
    return len(key) == 5 and key[3] == "la"


def _look_counts(counter, looks: dict) -> tuple[dict, list]:
    """5.12f: the look-ahead's rows by decision, and what is wrong with them."""
    rows = Counter()
    failures = []
    for key, k in counter.passes.items():
        if not _is_look(key):
            continue
        rows[key[:3]] += k
        if k != 1:
            failures.append({"key": list(key), "why": f"a look-ahead row with {k} passes"})
    for key, n in rows.items():
        if key not in looks:
            failures.append({"key": list(key), "why": f"{n} look-ahead rows for a decision that asked for none"})
        elif n > looks[key]["max_leaves"]:
            failures.append({"key": list(key), "why": f"{n} look-ahead rows, over {looks[key]['max_leaves']}"})
    by = Counter(x["status"] for x in looks.values())
    failures += [{"key": list(k), "why": "its look-ahead never ended"} for k, x in looks.items()
                 if x["status"] == "open" and x["mode"] == "play"]
    return {"asked": len(looks), "looked": by["looked"], "raw": by["raw"], "lost": by["lost"],
            "rows": sum(rows.values()), "most_rows": max(rows.values(), default=0)}, failures


def _allowed(p: dict, logits) -> bool:
    look = p.get("look")
    if look and look["status"] == "lost":
        return True
    if look and look["status"] == "looked":
        return int(p["action"]) in look["cand"]
    return _drawable(logits, int(p["action"]), str(p["mode"]))


def _drawable(logits, action: int, mode: str) -> bool:
    from vespasian.model.sampling import full_probs, trimmed

    if logits is None or not 0 <= action < logits.shape[-1]:
        return False
    p = full_probs(logits)
    if mode == "top":
        return bool(p[action] > 0) and bool(p[action] == p.max())
    if mode == "trimmed":
        return bool(trimmed(p)[action] > 0)
    if mode == "train":
        return bool(p[action] > 0)
    raise ValueError(f"unknown sampling mode {mode!r}")


def one_pass_report(counter: PassCounter, played) -> dict:
    played = list(played)
    multi = [p for p in played if int(p["n"]) > 1]
    single = [p for p in played if int(p["n"]) <= 1]
    passes = [counter.passes_for(p["key"]) for p in multi]
    drawn = 0
    failures = []
    for p, k in zip(multi, passes):
        key = tuple(p["key"])
        if k != 1:
            failures.append({"key": list(key), "why": f"{k} forward passes"})
            continue
        if _allowed(p, counter.policy_for(key)):
            drawn += 1
        else:
            failures.append({"key": list(key), "why": f"action {p['action']} cannot be drawn in mode {p['mode']} "
                                                       f"from its pass"})
    single_with = [list(p["key"]) for p in single if counter.passes_for(p["key"]) != 0]
    played_keys = {tuple(p["key"]) for p in played}
    unplayed = [list(k) for k in counter.passes if k not in played_keys and not _is_look(k)]
    looks = {tuple(p["key"]): p["look"] for p in multi if "look" in p}
    look, look_bad = _look_counts(counter, looks) if looks or any(map(_is_look, counter.passes)) else (None, [])
    failures = look_bad + failures
    ok = (drawn == len(multi) and not single_with and not unplayed and counter.unkeyed_rows == 0
          and all(k == 1 for k in passes) and not look_bad)
    return {"decisions": len(played), "multi_option": len(multi),
            "max_passes": max(passes) if passes else 0, "min_passes": min(passes) if passes else 0,
            "drawn_from_pass": drawn, "single_with_pass": len(single_with), "unplayed_passes": len(unplayed),
            "unkeyed_rows": counter.unkeyed_rows, "forward_calls": counter.calls,
            "modes": dict(Counter(str(p["mode"]) for p in multi)),
            "failures": failures[:20] + [{"single_with_pass": single_with[:5]}] * bool(single_with)
            + [{"unplayed": unplayed[:5]}] * bool(unplayed), "passed": bool(ok and multi),
            **({"look_ahead": look} if look is not None else {})}


def lookahead_loaded() -> list[str]:
    return sorted(m for m in sys.modules if m == "vespasian.lookahead" or m.startswith("vespasian.lookahead."))


# ------------------------------------------------------------------------------------------------- the scan
def _files(root: Path):
    if root.is_file():
        if root.suffix in EXTS:
            yield root
        return
    for p in sorted(root.rglob("*")):
        if p.is_file() and p.suffix in EXTS and not (set(p.relative_to(root).parts[:-1]) & SKIP_DIRS):
            yield p


def _is_lookahead(p: Path) -> bool:
    return any((ROOT / d) in p.resolve().parents for d in LOOKAHEAD_DIRS)


def worker_closure(entry: str = WORKER, doors: list | None = None) -> set[Path]:
    """Every JavaScript file the worker loads, by following its require('./...') calls (lazy ones included), but for the
    look-ahead's own folder; doors: gets every file that requires something in it."""
    seen: set[Path] = set()
    todo = [(ROOT / entry).resolve()]
    rx = re.compile(r"require\(\s*['\"](\.{1,2}/[^'\"]+)['\"]\s*\)")
    while todo:
        f = todo.pop()
        if f in seen or not f.exists():
            continue
        seen.add(f)
        for m in rx.finditer(f.read_text(errors="replace")):
            p = (f.parent / m.group(1)).resolve()
            if p.is_dir():
                p = p / "index.js"
            elif p.suffix not in (".js", ".json"):
                p = p.with_name(p.name + ".js")
            if p.suffix == ".js" and p.exists():
                if _is_lookahead(p):
                    if doors is not None and f not in doors:
                        doors.append(f)
                    continue
                todo.append(p)
    return seen


def _door_hits(doors: list) -> list[dict]:
    """The look-ahead's one way into the decision path: LOOKAHEAD_DOOR, required by the worker in one guarded place."""
    door = (ROOT / LOOKAHEAD_DOOR).resolve()
    hits = [{"path": _rel(f), "line": 0, "pattern": "lookahead_door", "text": "requires the look-ahead"}
            for f in doors if f != door]
    if door in doors:
        rx = re.compile(r"require\([^)]*lookahead_seam")
        text = (ROOT / WORKER).read_text()
        users = [_rel(f) for f in worker_closure() if rx.search(f.read_text(errors="replace"))]
        if users != [WORKER] or len(rx.findall(text)) != 1 or not _DOOR_BRANCH.search(text):
            hits.append({"path": WORKER, "line": 0, "pattern": "lookahead_door",
                         "text": f"{LOOKAHEAD_DOOR} must be required once, in the branch for a game frame with la"})
    return hits


def _rel(p: Path) -> str:
    try:
        return str(p.resolve().relative_to(ROOT))
    except ValueError:
        return str(p)


def scan_report(roots=None, extra=()) -> dict:
    explicit = roots is not None
    roots = [Path(r) for r in roots] if explicit else [ROOT / r for r in DEFAULT_ROOTS]
    search = [(n, re.compile(rx)) for n, rx in (*SEARCH_PATTERNS, *extra)]
    copy = [(n, re.compile(rx)) for n, rx in COPY_PATTERNS]
    doors: list = []
    closure = set() if explicit else worker_closure(doors=doors)
    raw, files, look = [], [], []
    for root in roots:
        for f in _files(root):
            if f.resolve() == SELF:
                continue
            if not explicit and _is_lookahead(f):
                look.append(_rel(f))
                continue
            files.append(f)
            in_path = explicit or f.resolve() in closure
            for i, line in enumerate(f.read_text(errors="replace").splitlines(), 1):
                for name, rx in search + (copy if in_path else []):
                    if rx.search(line):
                        raw.append({"path": str(f) if explicit else _rel(f), "line": i, "pattern": name,
                                    "text": line.strip()[:160]})
    by = defaultdict(list)
    for h in raw:
        by[(h["path"], h["pattern"])].append(h)
    hits, allowed = [], []
    for key, hs in by.items():
        lim = ALLOWED.get(key) if not explicit else None
        if lim is not None and len(hs) <= lim[0]:
            allowed += [dict(h, why=lim[1]) for h in hs]
        else:
            hits += hs
    hits += _door_hits(doors)
    hits.sort(key=lambda h: (h["path"], h["line"]))
    return {"hits": hits, "lookahead": {"files": look, "door": [_rel(f) for f in doors]}, "allowed": allowed, "files": len(files),
            "decision_path": sorted(_rel(p) for p in closure),
            "patterns": {"search": dict(SEARCH_PATTERNS), "copy": dict(COPY_PATTERNS), "extra": dict(extra)},
            "roots": [str(r) for r in roots]}


def scan_for_search(roots=None, extra=()) -> list[dict]:
    return scan_report(roots, extra)["hits"]


__all__ = ["PassCounter", "one_pass_report", "lookahead_loaded", "scan_for_search", "scan_report", "worker_closure", "SEARCH_PATTERNS",
           "COPY_PATTERNS", "ALLOWED"]
