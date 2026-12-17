"""Check 7.10: the reboot helper. A launchd agent file that would start the supervisor at login, written and checked
with `plutil -lint`, and NEVER installed or loaded [A11]. Nothing here calls launchctl: install_command() only
returns the text of one line for the user to run themselves.

    LABEL, PLIST                  com.vespasian.supervisor, tools/launchd/com.vespasian.supervisor.plist
    main_root()                   the main checkout (parent of the git common directory), not a worktree
    plist_dict(root, run_dir)     RunAtLoad true, KeepAlive false (the supervisor does the restarting)
    write(path, root) / lint(path) / install_command(path)
    python -m vespasian.ops.launchd [--check]

The file's contents always point at the main checkout (where the final run lives); the command line writes the file
into the checkout it is run from (so a worktree writes its own copy and never edits the main checkout).
"""
from __future__ import annotations

import plistlib
import subprocess
import sys
from pathlib import Path

LABEL = "com.vespasian.supervisor"
PLIST = f"tools/launchd/{LABEL}.plist"
_HERE = Path(__file__).resolve().parents[2]


def main_root() -> Path:
    out = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=_HERE,
                         capture_output=True, text=True, timeout=60, check=True).stdout.strip()
    return Path(out).parent


def plist_dict(root, run_dir: str = "runs/final") -> dict:
    root = Path(root)
    rd = root / run_dir
    return {"Label": LABEL,
            "ProgramArguments": [str(root / ".venv" / "bin" / "python"), "-m", "vespasian.ops.supervisor", str(rd)],
            "WorkingDirectory": str(root), "RunAtLoad": True, "KeepAlive": False,
            "StandardOutPath": str(rd / "launchd.out.log"), "StandardErrorPath": str(rd / "launchd.err.log"),
            "EnvironmentVariables": {"PYTHONUNBUFFERED": "1"}}


def write(path=None, root=None) -> Path:
    """Write the plist (XML) at `path` (default: this checkout's copy), pointing at `root` (default: the main
    checkout)."""
    root = Path(root) if root is not None else main_root()
    path = Path(path) if path is not None else _HERE / PLIST
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(plistlib.dumps(plist_dict(root), fmt=plistlib.FMT_XML))
    return path


def lint(path) -> tuple:
    p = subprocess.run(["plutil", "-lint", str(path)], capture_output=True, text=True, timeout=60)
    return p.returncode == 0, (p.stdout + p.stderr).strip()


def install_command(path) -> str:
    """One line of text for the user to run later. Returned, never run."""
    return (f"cp '{path}' ~/Library/LaunchAgents/ && launchctl bootstrap gui/$(id -u) "
            f"~/Library/LaunchAgents/{LABEL}.plist")


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    path = _HERE / PLIST
    if "--check" not in argv:
        write(path)
    ok, out = lint(path)
    print(("OK " if ok else "FAILED ") + out)
    print("To install later, run this one line yourself (it is not run here):")
    print(install_command(path))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
