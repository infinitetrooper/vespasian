"""Check 7.5b: a code search finds nothing that keeps the Mac awake, sends a notification or makes a backup
[A12, C26, A13] (vespasian/ops/codesearch.py). Part C. Written before the code.

Interface:
    codesearch.CATEGORIES = {"keep_awake": [regex, ...], "notification": [...], "backup": [...]}
        Patterns name commands and APIs, case-sensitive, on word boundaries (so `readdirSync` is not rsync and the
        word "backup" in a comment or docstring is not a hit):
        keep_awake: caffeinate, `pmset ... disablesleep` / `pmset ... sleep 0` / `pmset noidle`, IOPMAssertion,
            powerSaveBlocker, beginActivity
        notification: `display notification` / `display alert` / `display dialog` (osascript itself is not a hit:
            vespasian/envlog.py uses it to read the thermal state), terminal-notifier, NSUserNotification,
            UNUserNotificationCenter, node-notifier, the `say` and `afplay` programs
        backup: tmutil, rsync, rclone, ditto (as programs), `/Volumes/`, copytree / `cp -R` into a name containing
            "backup"
        `pmset -g` (reading power settings, used by thermal sampling) is not a hit.
    codesearch.SCOPE = product code only: vespasian/, engine/src/, engine/tools/, calc/*/src/, encoder/, tools/
        (not tests/, docs/, node_modules/, .venv/, runs/, .cache/, target/ or __pycache__/; not
        vespasian/ops/codesearch.py itself, which holds the patterns)
    codesearch.search(root, scope=SCOPE) -> [{"category", "path", "line", "text"}], at most one hit per category
        per line, sorted by path then line
    python -m vespasian.ops.codesearch [ROOT]  prints the hits and exits 1 if there are any, else prints
        "no keep-awake, notification or backup code found" and exits 0
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def test_the_project_has_no_hits():
    from vespasian.ops import codesearch

    assert codesearch.search(ROOT) == []


@pytest.mark.parametrize("line, category", [
    ("subprocess.run(['caffeinate', '-i'])", "keep_awake"),
    ("os.system('sudo pmset -a disablesleep 1')", "keep_awake"),
    ("os.system('pmset noidle')", "keep_awake"),
    ("osascript -e 'display notification \"done\"'", "notification"),
    ("subprocess.run(['terminal-notifier', '-message', 'x'])", "notification"),
    ("require('node-notifier').notify('x')", "notification"),
    ("subprocess.run(['tmutil', 'startbackup'])", "backup"),
    ("subprocess.run(['rsync', '-a', 'runs/', '/Volumes/Ext/'])", "backup"),
    ("shutil.copytree(run_dir, backup_dir)", "backup"),
])
def test_planted_code_is_found(tmp_path, line, category):
    from vespasian.ops import codesearch

    p = tmp_path / "vespasian" / "ops" / "planted.py"
    p.parent.mkdir(parents=True)
    p.write_text("x = 1\n" + line + "\n")
    hits = codesearch.search(tmp_path)
    assert [(h["category"], h["path"], h["line"]) for h in hits] == [(category, "vespasian/ops/planted.py", 2)]


def test_reading_power_settings_and_prose_are_not_hits(tmp_path):
    from vespasian.ops import codesearch

    p = tmp_path / "vespasian" / "ops" / "thermal.py"
    p.parent.mkdir(parents=True)
    p.write_text("out = subprocess.run(['pmset', '-g', 'therm'], capture_output=True)\n"
                 "t = subprocess.run(['osascript', '-l', 'JavaScript', '-e', 'thermal()'])\n"
                 '"""standing rule "Power, alerts, backup": no backup is made"""\n'
                 "names = fs.readdirSync(dir)\n")
    assert codesearch.search(tmp_path) == []


def test_tests_and_docs_are_outside_the_scope(tmp_path):
    from vespasian.ops import codesearch

    for rel in ("tests/phase7/x.py", "docs/notes.md", "engine/node_modules/a/index.js", ".venv/lib/x.py",
                "runs/phase-7/x.py"):
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("caffeinate\n")
    assert codesearch.search(tmp_path) == []
    p = tmp_path / "engine" / "src" / "bad.js"
    p.parent.mkdir(parents=True)
    p.write_text("spawn('caffeinate')\n")
    assert [h["path"] for h in codesearch.search(tmp_path)] == ["engine/src/bad.js"]


def test_the_command_line():
    p = subprocess.run([sys.executable, "-m", "vespasian.ops.codesearch", str(ROOT)], cwd=ROOT, capture_output=True,
                       text=True, timeout=120)
    assert p.returncode == 0, p.stdout + p.stderr
    assert "no keep-awake, notification or backup code found" in p.stdout


def test_reviewed_non_calls_are_exempt_only_on_their_own_line(tmp_path):
    """Found by the 2026-12-20 hunt: Phase 8's bot code names Showdown chat commands (the set "say", ...) and has a
    --chat-win-chance help text starting "say '...'": the `say` pattern (a program name right after a quote) hits
    both, though neither runs the macOS `say` program. codesearch.REVIEWED lists such lines by path and exact text,
    each with a reason; the patterns are unchanged, the same text on another path or line is still a hit, and every
    entry must still match a line in the project (no stale exemptions)."""
    from vespasian.ops import codesearch

    assert codesearch.REVIEWED and all(isinstance(why, str) and why for why in codesearch.REVIEWED.values())
    raw = codesearch.search(ROOT, reviewed={})
    assert {(h["path"], h["text"]) for h in raw} == set(codesearch.REVIEWED)
    (path, text), = [k for k in codesearch.REVIEWED if k[0] == "showdown-live/showdown_live/leaks.py"]
    p = tmp_path / path
    p.parent.mkdir(parents=True)
    p.write_text(text + "\nsubprocess.run(['say', 'done'])\n")
    hits = codesearch.search(tmp_path)
    assert [(h["path"], h["line"]) for h in hits] == [(path, 2)]
    q = tmp_path / "showdown-live" / "showdown_live" / "other.py"
    q.write_text(text + "\n")
    assert [(h["path"], h["line"]) for h in codesearch.search(tmp_path)] == [(path, 2), ("showdown-live/showdown_live/other.py", 1)]
