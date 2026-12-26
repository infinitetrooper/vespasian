"""Check 7.5b: a code search that finds nothing keeping the Mac awake, sending a notification or making a backup
[A12, C26, A13].

    CATEGORIES   {"keep_awake": [regex, ...], "notification": [...], "backup": [...]} (case-sensitive, word boundaries)
    SCOPE        product code only (not tests, docs, node_modules, .venv, runs, caches, build output) and not this
                 file, which holds the patterns
    REVIEWED     {(path, exact stripped line): reason}: lines reviewed as not running a program the patterns name
                 (the patterns stay as they are; the same text on another path or line is still a hit)
    search(root, scope=SCOPE, reviewed=REVIEWED) -> [{"category", "path", "line", "text"}]   one hit per category
                 per line, sorted
    python -m vespasian.ops.codesearch [ROOT]   prints the hits, exits 1 if any
Reading power settings (`pmset -g`) and reading the thermal state (osascript) are not hits; neither is the word
"backup" in prose.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

_PROG = r"(?:(?<=['\"])|(?:^|[;&|]\s*))"      # a program name: right after a quote, or at the start of a command

CATEGORIES = {
    "keep_awake": [
        r"\bcaffeinate\b",
        r"\bpmset\b.*\b(?:disablesleep|noidle)\b",
        r"\bpmset\b.*\bsleep\s+0\b",
        r"\bIOPMAssertion\w*",
        r"\bpowerSaveBlocker\b",
        r"\bbeginActivity\b",
    ],
    "notification": [
        r"\bdisplay\s+(?:notification|alert|dialog)\b",
        r"\bterminal-notifier\b",
        r"\bNSUserNotification\w*",
        r"\bUNUserNotificationCenter\b",
        r"\bnode-notifier\b",
        _PROG + r"(?:say|afplay)(?=['\"\s,\]]|$)",
    ],
    "backup": [
        r"\btmutil\b",
        r"\b(?:rsync|rclone)\b",
        _PROG + r"ditto(?=['\"\s,\]]|$)",
        r"/Volumes/",
        r"\bcopytree\(.*[Bb]ackup",
        r"\bcp\s+-[rR]\w*\s.*[Bb]ackup",
    ],
}
_COMPILED = {c: [re.compile(p) for p in ps] for c, ps in CATEGORIES.items()}

# Reviewed 2026-12-20 (hunt finding on 7.5b): Showdown chat words in Phase 8's bot, not the macOS `say` program.
REVIEWED = {
    ("showdown-live/showdown_live/cli.py", 'st.add_argument("--chat-win-chance", action="store_true", help="say \'I think I win X%%\' (off by default)")'):
        "argparse help text (prose): the bot's opt-in Showdown chat line; nothing is spoken or shown on the Mac",
    ("showdown-live/showdown_live/leaks.py", 'CHAT_COMMANDS = {"msg", "pm", "w", "whisper", "tell", "r", "reply", "me", "mee", "say", "msgroom", "wall", "announce",'):
        "the names of Showdown chat commands the leak filter screens in the bot's outgoing messages (data)",
    # 2026-12-26: Showdown's team generator, copied (engine/src/teamgen/showdown_sets.js): the Pokemon, not macOS's program
    **{("engine/src/teamgen/random-sets-2026-12-10/champions_teams.js", line): "the Pokemon Ditto's id in a comparison" for line in (
        'if (species.id === "ditto" && !isDoubles) return "Choice Scarf";',
        'if (species.id === "ditto") return this.sample(["Choice Scarf", "Sitrus Berry"]);')},
}

SCOPE = ("vespasian", "engine/src", "engine/tools", "showdown-live", "calc/*/src", "encoder", "tools")
SKIP_DIRS = {"node_modules", ".venv", "venv", "runs", ".cache", "target", "__pycache__", ".git", "tests", "dist"}
EXTENSIONS = {".py", ".js", ".mjs", ".cjs", ".ts", ".rs", ".sh", ".zsh", ".bash", ".plist", ".toml"}
SELF = "vespasian/ops/codesearch.py"
MAX_BYTES = 2_000_000


def _files(root: Path, scope):
    seen = set()
    for pat in scope:
        for base in sorted(root.glob(pat)):
            if base.is_file():
                cands = [base]
            elif base.is_dir():
                cands = base.rglob("*")
            else:
                continue
            for p in cands:
                rel = p.relative_to(root)
                if p in seen or not p.is_file() or p.suffix not in EXTENSIONS:
                    continue
                if any(part in SKIP_DIRS for part in rel.parts[:-1]):
                    continue
                if rel.as_posix() == SELF:
                    continue
                seen.add(p)
                yield p, rel.as_posix()


def search(root, scope=SCOPE, reviewed=None) -> list:
    reviewed = REVIEWED if reviewed is None else reviewed
    root = Path(root)
    hits = []
    for p, rel in _files(root, scope):
        try:
            if p.stat().st_size > MAX_BYTES:
                continue
            lines = p.read_text(errors="replace").splitlines()
        except OSError:
            continue
        for n, text in enumerate(lines, 1):
            if (rel, text.strip()) in reviewed:
                continue
            for cat, pats in _COMPILED.items():
                if any(rx.search(text) for rx in pats):
                    hits.append({"category": cat, "path": rel, "line": n, "text": text.strip()})
    hits.sort(key=lambda h: (h["path"], h["line"], h["category"]))
    return hits


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    root = Path(argv[0]) if argv else Path(__file__).resolve().parents[2]
    hits = search(root)
    for h in hits:
        print(f"{h['path']}:{h['line']}: {h['category']}: {h['text'][:120]}")
    if hits:
        return 1
    print("no keep-awake, notification or backup code found")
    return 0


if __name__ == "__main__":
    sys.exit(main())
