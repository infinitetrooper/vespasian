"""Phase 0 (throwaway): record tool versions and the pinned Showdown commit to runs/phase-0/env.json.

Usage (from the project root):
    .venv/bin/python tools/phase0/record_env.py runs/phase-0/env.json
"""

import json
import platform
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def run(*cmd: str) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, check=False, cwd=ROOT).stdout.strip()
    except FileNotFoundError:
        return ""


def node_pkg_version(name: str) -> str:
    return json.loads((ROOT / "node_modules" / name / "package.json").read_text())["version"]


def main(out: str) -> None:
    import numpy
    import torch

    pkg = json.loads((ROOT / "package.json").read_text())
    spec = pkg["dependencies"]["pokemon-showdown"]
    commit = re.search(r"#([0-9a-f]{40})$", spec).group(1)
    lock = (ROOT / "pnpm-lock.yaml").read_text()
    integrity = re.search(r"gitHosted: true, integrity: (\S+),", lock)
    formats = json.loads((ROOT / "runs/phase-0/results/champions-formats.json").read_text())

    env = {
        "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "machine": {
            "chip": run("sysctl", "-n", "machdep.cpu.brand_string"),
            "perf_cores": int(run("sysctl", "-n", "hw.perflevel0.physicalcpu") or 0),
            "eff_cores": int(run("sysctl", "-n", "hw.perflevel1.physicalcpu") or 0),
            "memory_bytes": int(run("sysctl", "-n", "hw.memsize") or 0),
            "macos": run("sw_vers", "-productVersion"),
            "macos_build": run("sw_vers", "-buildVersion"),
            "power": run("pmset", "-g", "batt"),
            "thermal": run("pmset", "-g", "therm"),
        },
        "showdown": {
            "repo": "https://github.com/smogon/pokemon-showdown",
            "commit": commit,
            "package_spec": spec,
            "package_version": node_pkg_version("pokemon-showdown"),
            "tarball_integrity": integrity.group(1) if integrity else None,
            "location": "node_modules/pokemon-showdown (built dist/ via root postinstall: node node_modules/pokemon-showdown/build)",
            "champions_formats": [f["id"] for f in formats],
        },
        "smogon_calc": {"version": node_pkg_version("@smogon/calc"), "location": "node_modules/@smogon/calc"},
        "node": run("node", "--version"),
        "pnpm": run("pnpm", "--version"),
        "uv": run("uv", "--version"),
        "python": platform.python_version(),
        "python_executable": sys.executable,
        "torch": torch.__version__,
        "numpy": numpy.__version__,
        "mps_built": torch.backends.mps.is_built(),
        "mps_available": torch.backends.mps.is_available(),
    }
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    Path(out).write_text(json.dumps(env, indent=1) + "\n")
    print(json.dumps(env, indent=1))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else str(ROOT / "runs/phase-0/env.json"))
