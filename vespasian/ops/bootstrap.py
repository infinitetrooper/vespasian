"""One setup path: from a fresh clone to a checkout that can play and be tested (docs/setup.md).

    python -m vespasian.ops.bootstrap          does what is missing, in the order of STEPS
    python -m vespasian.ops.bootstrap --check  changes nothing, prints JSON {"ok", "missing", "items"}, exits 0 only
                                               when everything is in place

    tools           (checked only, never installed) Python 3.15 with its packages, node, pnpm, cargo, rustc and git
    node_packages   pnpm install --frozen-lockfile; the installed Showdown is the pinned commit and its files match
                    the calculator's manifest
    crates          cargo fetch --locked for calc/, encoder/ and battles/, into .cache/cargo (the other builds are offline)
    calculator      vespasian.calc.build; the add-on loads and its build hash is the source tree's and the manifest's
    encoder         vespasian.rsenc.build; the add-on loads and its build hash is the source tree's
    chooser, games  vespasian.rschooser.build, vespasian.rsbattles.build; the library loads, which checks its build hash

    CHECKS          {item: check(root) -> [problem, ...]}   an empty list means in place; a check writes nothing
    STEPS           {item: step(root, run)}                 SetupError when a command fails
    check(root=ROOT) -> the --check report
    setup(root=ROOT, run=run_command, log=print) -> exit code. An item in place is left alone; after its step an item
                    is checked again
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

from vespasian.calc.build import ADDON as CALC_ADDON
from vespasian.calc.buildhash import build_hash
from vespasian.calc.hygiene import build_env
from vespasian.rsenc.build import ADDON as ENCODER_ADDON

ROOT = Path(__file__).resolve().parents[2]
MIN_NODE = (22, 18)
MIN_PYTHON = (3, 15)
TOOLS = ("node", "pnpm", "cargo", "rustc", "git")
WORKSPACES = ("calc", "encoder", "battles")

_PACKAGES_JS = """
const root = process.argv[1];
require(root + '/engine/src/format.js').installedShowdownCommit(root);
const {checkManifest, MANIFEST_PATH} = require(root + '/engine/src/calc/manifest.js');
const manifest = JSON.parse(require('fs').readFileSync(MANIFEST_PATH, 'utf8'));
process.stdout.write(JSON.stringify(checkManifest({manifest}).reasons));
"""
_ADDON_JS = "process.stdout.write(require(process.argv[1]).buildHash())"
_ENCODER_HASH_JS = "process.stdout.write(require(process.argv[1]).buildHash(process.argv[2]))"


class SetupError(RuntimeError):
    """A step could not be done; the message says which command or file is the reason."""


def run_command(cmd, cwd, env=None) -> int:
    try:
        return subprocess.run([str(c) for c in cmd], cwd=cwd, env=env).returncode
    except OSError as e:
        raise SetupError(f"{cmd[0]} could not be started: {e}") from None


def _do(run, cmd, cwd, env=None) -> None:
    code = run(cmd, cwd, env)
    if code != 0:
        raise SetupError(f"`{' '.join(map(str, cmd))}` failed with exit code {code}")


def _output(cmd) -> tuple[str | None, str]:
    """(standard output, "") of a command, or (None, what went wrong)."""
    try:
        p = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as e:
        return None, str(e)
    if p.returncode == 0:
        return p.stdout.strip(), ""
    lines = [x.strip() for x in p.stderr.splitlines() if x.strip()]
    return None, next((x for x in lines if "Error:" in x), lines[-1] if lines else f"exit code {p.returncode}")


# ------------------------------------------------------------------------------------------------------ the checks
def node_ok(version: str) -> bool:
    m = re.match(r"v(\d+)\.(\d+)", version)
    return bool(m) and (int(m[1]), int(m[2])) >= MIN_NODE


def check_tools(root) -> list[str]:
    out = []
    if sys.version_info[:2] < MIN_PYTHON:
        out.append(f"Python is {sys.version.split()[0]}; {'.'.join(map(str, MIN_PYTHON))} or newer is needed")
    out += [f"the Python package {m} is missing: run `uv sync`" for m in ("torch", "numpy")
            if importlib.util.find_spec(m) is None]
    out += [f"{t} is not on the PATH (docs/setup.md)" for t in TOOLS if shutil.which(t) is None]
    if shutil.which("node"):
        version, why = _output(["node", "--version"])
        if version is None or not node_ok(version):
            out.append(f"node is {version or why}; {'.'.join(map(str, MIN_NODE))} or newer is needed")
    return out


def stale_packages(root) -> list[str]:
    """pnpm keeps a copy of the lock file it installed from. A package in it that pnpm-lock.yaml no longer names is
    from before an update (the other way round is fine: pnpm may skip packages for other systems)."""
    names = lambda p: set(re.findall(r"^  '?((?:@[^/\s]+/)?[^@\s']+@[^\s'(]+)[^\n]*:$", p.read_text(), re.M))
    try:
        have = names(Path(root) / "node_modules" / ".pnpm" / "lock.yaml")
    except OSError:
        return ["the packages of pnpm-lock.yaml have not been installed by pnpm"]
    old = sorted(have - names(Path(root) / "pnpm-lock.yaml"))
    return [f"packages from an older pnpm-lock.yaml are installed: {', '.join(old[:5])}"] if old else []


def check_node_packages(root) -> list[str]:
    if not (Path(root) / "node_modules" / "pokemon-showdown").is_dir():
        return ["node_modules/pokemon-showdown is missing"]
    got, why = _output(["node", "-e", _PACKAGES_JS, root])
    return [f"the installed Showdown could not be checked: {why}"] if got is None else json.loads(got) + stale_packages(root)


def check_crates(root) -> list[str]:
    """Every crate the two lock files name is in .cache/cargo with the lock file's checksum (cargo is not run: even
    its offline commands write to that folder)."""
    root, out, want = Path(root), [], {}
    for w in WORKSPACES:
        try:
            packages = tomllib.loads((root / w / "Cargo.lock").read_text())["package"]
        except (OSError, ValueError, KeyError) as e:
            out.append(f"{w}/Cargo.lock could not be read: {e}")
            continue
        want.update({f"{p['name']}-{p['version']}.crate": p["checksum"] for p in packages if "checksum" in p})
    have = {p.name: p for p in (root / ".cache" / "cargo" / "registry" / "cache").glob("*/*.crate")}
    for name, checksum in sorted(want.items()):
        if name not in have:
            out.append(f"{name} is not in .cache/cargo")
        elif hashlib.sha256(have[name].read_bytes()).hexdigest() != checksum:
            out.append(f"{name} in .cache/cargo does not match its checksum")
    return out


def _check_addon(addon: Path, want: str | None, why: str) -> list[str]:
    if not addon.is_file():
        return [f"{addon.name} is not built"]
    if want is None:
        return [f"the source tree's build hash could not be read: {why}"]
    got, why = _output(["node", "-e", _ADDON_JS, addon])
    if got is None:
        return [f"{addon.name} does not load: {why}"]
    return [] if got == want else [f"{addon.name} is build {got}, the source tree is {want}"]


def check_calculator(root) -> list[str]:
    root = Path(root)
    want = build_hash(root)
    out = _check_addon(root / CALC_ADDON, want, "")
    try:
        stated = json.loads((root / "calc" / "manifest.json").read_text())["build_hash"]
    except (OSError, ValueError, KeyError) as e:
        return out + [f"calc/manifest.json could not be read: {e}"]
    return out if stated == want else out + [f"calc/manifest.json is for build {stated}, the source tree is {want}"]


def check_encoder(root) -> list[str]:
    root = Path(root)
    want, why = _output(["node", "-e", _ENCODER_HASH_JS, root / "engine" / "src" / "encoder4" / "buildhash.js", root])
    return _check_addon(root / ENCODER_ADDON, want, why)


def _check_library(root, module: str) -> list[str]:
    if not (Path(root) / module.replace(".", "/")).with_suffix(".py").is_file():
        return [f"{module} is missing"]
    got, why = _output([sys.executable, "-B", "-c", f"import sys; sys.path.insert(0, sys.argv[1]); from {module} import library; library()", root])
    return [f"{module} does not load: {why}"] if got is None else []


def check_chooser(root) -> list[str]:
    return _check_library(root, "vespasian.rschooser.chooser")


def check_games(root) -> list[str]:
    return _check_library(root, "vespasian.rsbattles.pool")


# ------------------------------------------------------------------------------------------------------- the steps
def install_node_packages(root, run) -> None:
    _do(run, ["pnpm", "install", "--frozen-lockfile"], root)


def fetch_crates(root, run) -> None:
    for w in WORKSPACES:
        _do(run, ["cargo", "fetch", "--locked", "--manifest-path", Path(root) / w / "Cargo.toml"], root,
            build_env(root))


def build_calculator(root, run) -> None:
    _do(run, [sys.executable, "-m", "vespasian.calc.build"], root, build_env(root))


def build_encoder(root, run) -> None:
    _do(run, [sys.executable, "-m", "vespasian.rsenc.build"], root, build_env(root))


def build_chooser(root, run) -> None:
    _do(run, [sys.executable, "-m", "vespasian.rschooser.build"], root, build_env(root))


def build_games(root, run) -> None:
    _do(run, [sys.executable, "-m", "vespasian.rsbattles.build"], root, build_env(root))


CHECKS = {"tools": check_tools, "node_packages": check_node_packages, "crates": check_crates,
          "calculator": check_calculator, "encoder": check_encoder, "chooser": check_chooser, "games": check_games}
STEPS = {"node_packages": install_node_packages, "crates": fetch_crates, "calculator": build_calculator,
         "encoder": build_encoder, "chooser": build_chooser, "games": build_games}


def check(root=ROOT) -> dict:
    items = {}
    for name, fn in CHECKS.items():
        problems = fn(root)
        items[name] = {"ok": not problems, "problems": problems}
    missing = [name for name, it in items.items() if not it["ok"]]
    return {"ok": not missing, "missing": missing, "items": items}


def setup(root=ROOT, run=run_command, log=print) -> int:
    problems = CHECKS["tools"](root)
    if problems:
        log("Setup needs these first; nothing was changed:\n  - " + "\n  - ".join(problems))
        return 1
    for name, step in STEPS.items():
        if not CHECKS[name](root):
            log(f"{name}: already in place")
            continue
        log(f"{name}: working on it")
        try:
            step(root, run)
        except SetupError as e:
            log(f"{name}: failed: {e}")
            return 1
        problems = CHECKS[name](root)
        if problems:
            log(f"{name}: still not in place:\n  - " + "\n  - ".join(problems[:10]))
            return 1
        log(f"{name}: done")
    log("Everything is in place.")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m vespasian.ops.bootstrap", description=__doc__.split("\n\n")[0])
    ap.add_argument("--check", action="store_true", help="change nothing; print what is in place as JSON")
    a = ap.parse_args(argv)
    if a.check:
        rep = check(ROOT)
        print(json.dumps(rep, indent=1))
        return 0 if rep["ok"] else 1
    return setup(ROOT, log=lambda s: print(s, flush=True))


if __name__ == "__main__":
    sys.exit(main())
