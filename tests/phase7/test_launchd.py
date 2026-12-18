"""Check 7.10: the reboot helper - a launchd agent file that would start the supervisor at login - is written and
checked with `plutil -lint`, and NEVER installed or loaded [A11] (vespasian/ops/launchd.py and
tools/launchd/com.vespasian.supervisor.plist). Part C. Written before the code.

Interface:
    launchd.LABEL = "com.vespasian.supervisor"; launchd.PLIST = "tools/launchd/com.vespasian.supervisor.plist"
    launchd.main_root() -> Path   the main checkout (the parent of the git common directory), so the agent points at
        the project folder the final run uses, not a worktree
    launchd.plist_dict(root, run_dir="runs/final") -> {"Label": LABEL, "ProgramArguments": [<root>/.venv/bin/python,
        "-m", "vespasian.ops.supervisor", <root>/<run_dir>], "WorkingDirectory": str(root), "RunAtLoad": True,
        "KeepAlive": False, "StandardOutPath": <root>/<run_dir>/launchd.out.log, "StandardErrorPath":
        <root>/<run_dir>/launchd.err.log, "EnvironmentVariables": {"PYTHONUNBUFFERED": "1"}}
        (KeepAlive is False: the supervisor does the restarting and its 5-crashes stop must hold)
    launchd.write(path=root/PLIST, root=main_root()) -> Path   writes the plist (plistlib, XML)
    launchd.lint(path) -> (ok: bool, output: str)   runs `plutil -lint <path>`
    launchd.install_command(path) -> str   ONE line for the user to run themselves later (cp into
        ~/Library/LaunchAgents and `launchctl bootstrap gui/<uid> ...`); returned as text, never run
    python -m vespasian.ops.launchd [--check]  writes the file (or with --check only lints the committed one),
        prints the lint result and the one-line install command; never installs or loads anything
"""
from __future__ import annotations

import ast
import plistlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LABEL = "com.vespasian.supervisor"


def test_the_plist_contents(tmp_path):
    from vespasian.ops import launchd

    d = launchd.plist_dict(Path("/x/vespasian"))
    assert d["Label"] == LABEL
    assert d["ProgramArguments"] == ["/x/vespasian/.venv/bin/python", "-m", "vespasian.ops.supervisor",
                                     "/x/vespasian/runs/final"]
    assert d["RunAtLoad"] is True and d["KeepAlive"] is False and d["WorkingDirectory"] == "/x/vespasian"
    p = launchd.write(tmp_path / "agent.plist", root=Path("/x/vespasian"))
    assert plistlib.loads(p.read_bytes()) == d
    ok, out = launchd.lint(p)
    assert ok, out


def test_main_root_is_the_main_checkout():
    from vespasian.ops import launchd

    common = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=ROOT,
                            capture_output=True, text=True, timeout=60).stdout.strip()
    assert launchd.main_root() == Path(common).parent


def test_the_committed_file_lints_and_points_at_the_main_checkout():
    from vespasian.ops import launchd

    p = ROOT / "tools" / "launchd" / f"{LABEL}.plist"
    assert p.exists()
    ok, out = launchd.lint(p)
    assert ok, out
    assert plistlib.loads(p.read_bytes()) == launchd.plist_dict(launchd.main_root())


def test_the_install_command_is_one_line_and_only_text():
    from vespasian.ops import launchd

    cmd = launchd.install_command(ROOT / "tools" / "launchd" / f"{LABEL}.plist")
    assert "\n" not in cmd.strip() and "launchctl" in cmd and "LaunchAgents" in cmd


def _calls_launchctl(path: Path) -> list:
    """Any call in the file whose arguments mention launchctl (subprocess, os.system, os.exec*, Popen)."""
    tree = ast.parse(path.read_text())
    hits = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            f = node.func
            name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
            if name in {"run", "call", "check_call", "check_output", "Popen", "system", "execv", "execvp",
                        "spawnv", "popen"}:
                if "launchctl" in ast.unparse(node):
                    hits.append((str(path), node.lineno))
    return hits


def test_no_product_code_runs_launchctl():
    files = [p for p in (ROOT / "vespasian").rglob("*.py")] + [p for p in (ROOT / "tools").rglob("*.py")]
    hits = [h for p in files for h in _calls_launchctl(p)]
    assert hits == []
    js = [p for d in ("engine/src", "engine/tools") for p in (ROOT / d).rglob("*.js")]
    assert [str(p) for p in js if "launchctl" in p.read_text()] == []


def test_the_agent_is_not_installed():
    """An existence check only: the agent file must not be in the user's LaunchAgents folder."""
    assert not (Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist").exists()


def test_the_command_line_check_mode():
    p = subprocess.run([sys.executable, "-m", "vespasian.ops.launchd", "--check"], cwd=ROOT, capture_output=True,
                       text=True, timeout=120)
    assert p.returncode == 0, p.stdout + p.stderr
    assert "OK" in p.stdout and "launchctl" in p.stdout
