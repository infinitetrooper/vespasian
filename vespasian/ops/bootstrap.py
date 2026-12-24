"""One setup path: from a fresh clone to a checkout that can play and be tested (docs/setup.md).

    python -m vespasian.ops.bootstrap [--with-page]          does what is missing, in the order of STEPS
    python -m vespasian.ops.bootstrap --check [--with-page]  changes nothing, prints JSON {"ok", "missing", "items"},
                                                             exits 0 only when everything needed is in place

    tools           (checked only, never installed) Python 3.15 with its packages, node, pnpm, cargo, rustc and git
    node_packages   pnpm install --frozen-lockfile; the installed Showdown is the pinned commit and its files match
                    the calculator's manifest
    crates          cargo fetch --locked for calc/ and encoder/, into .cache/cargo (the encoder's build is offline)
    calculator      vespasian.calc.build; the add-on loads and its build hash is the source tree's and the manifest's
    encoder         vespasian.rsenc.build; the add-on loads and its build hash is the source tree's
    web_client      Showdown's web client at vespasian.bot.webclient.CLIENT_COMMIT, in .cache/showdown-client. It is
                    AGPLv3 and is never committed here
    page            only with --with-page: the page built from it (`play` builds it on first use otherwise)

    CHECKS          {item: check(root) -> [problem, ...]}   an empty list means in place; a check writes nothing
    STEPS           {item: step(root, run)}                 SetupError when a command fails
    check(root=ROOT, with_page=False) -> the --check report
    setup(root=ROOT, with_page=False, run=run_command, log=print) -> exit code. An item in place is left alone; after
                    its step an item is checked again
    fetch_client(url=CLIENT_URL, run=run_command)   made beside its place and moved there once its commit is verified;
                    a folder that is already there is never changed or deleted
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

from vespasian.bot import webclient
from vespasian.calc.build import ADDON as CALC_ADDON
from vespasian.calc.buildhash import build_hash
from vespasian.calc.hygiene import build_env
from vespasian.rsenc.build import ADDON as ENCODER_ADDON

ROOT = Path(__file__).resolve().parents[2]
CLIENT_URL = "https://github.com/smogon/pokemon-showdown-client.git"
CLIENT_SINCE = "2026-11-26"        # just before the pinned commit: the fallback when a commit can't be asked for by id
MIN_NODE = (22, 18)
MIN_PYTHON = (3, 15)
TOOLS = ("node", "pnpm", "cargo", "rustc", "git")
WORKSPACES = ("calc", "encoder")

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


def _client_problems(folder: Path) -> list[str]:
    if not (folder / ".git").exists():
        return [f"{folder} is not a git checkout"]
    head, why = _output(["git", "-C", folder, "rev-parse", "HEAD"])
    if head != webclient.CLIENT_COMMIT:
        return [f"{folder} is at {head or f'no commit ({why})'}, not at {webclient.CLIENT_COMMIT}"]
    # --no-optional-locks: reading the status does not rewrite the checkout's index
    changed, why = _output(["git", "--no-optional-locks", "-C", folder, "status", "--porcelain"])
    if changed is None:
        return [f"{folder} could not be read: {why}"]
    return [f"{folder} has changed files: {', '.join(changed.splitlines()[:5])}"] if changed else []


def check_web_client(root) -> list[str]:
    if not webclient.SOURCE.exists():
        return [f"{webclient.SOURCE} is missing"]
    return _client_problems(webclient.SOURCE)


def check_page(root) -> list[str]:
    out = Path(root) / "runs" / "bot-client" / webclient.CLIENT_COMMIT
    try:
        current = json.loads((out / "BUILD.json").read_text()).get("builder") == webclient._builder_hash()
    except (OSError, ValueError):
        current = False
    return [] if current and (out / "site" / "index.html").is_file() else ["the page is not built, or is out of date"]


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


def fetch_client(url: str = CLIENT_URL, run=run_command) -> None:
    dest, commit = webclient.SOURCE, webclient.CLIENT_COMMIT
    if dest.exists():
        problems = _client_problems(dest)
        if problems:
            raise SetupError(f"{'; '.join(problems)}. It was left as it is: move it away and run this again")
        return
    tmp = dest.with_name(dest.name + ".fetching")
    shutil.rmtree(tmp, ignore_errors=True)            # what an interrupted fetch of this function left
    tmp.mkdir(parents=True)
    try:
        _do(run, ["git", "init", "-q"], tmp)
        _do(run, ["git", "remote", "add", "origin", url], tmp)
        if run(["git", "fetch", "--no-tags", "--depth", "1", "origin", commit], tmp) != 0:
            _do(run, ["git", "fetch", "--no-tags", f"--shallow-since={CLIENT_SINCE}", "origin", "master"], tmp)
        _do(run, ["git", "checkout", "-q", "--detach", commit], tmp)
        problems = _client_problems(tmp)
        if problems:
            raise SetupError(f"the fetched web client is refused: {'; '.join(problems)}")
        tmp.rename(dest)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def build_page(root, run) -> None:
    _do(run, [sys.executable, "-c", "from vespasian.bot import webclient; webclient.build()"], root)


CHECKS = {"tools": check_tools, "node_packages": check_node_packages, "crates": check_crates,
          "calculator": check_calculator, "encoder": check_encoder, "web_client": check_web_client,
          "page": check_page}
STEPS = {"node_packages": install_node_packages, "crates": fetch_crates, "calculator": build_calculator,
         "encoder": build_encoder, "web_client": lambda root, run: fetch_client(run=run), "page": build_page}


def check(root=ROOT, with_page: bool = False) -> dict:
    items = {}
    for name, fn in CHECKS.items():
        problems = fn(root)
        items[name] = {"ok": not problems, "needed": name != "page" or with_page, "problems": problems}
    missing = [name for name, it in items.items() if it["needed"] and not it["ok"]]
    return {"ok": not missing, "missing": missing, "items": items}


def setup(root=ROOT, with_page: bool = False, run=run_command, log=print) -> int:
    problems = CHECKS["tools"](root)
    if problems:
        log("Setup needs these first; nothing was changed:\n  - " + "\n  - ".join(problems))
        return 1
    for name, step in STEPS.items():
        if name == "page" and not with_page:
            continue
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
    ap.add_argument("--with-page", action="store_true", help="also build Showdown's page (or, with --check, need it)")
    a = ap.parse_args(argv)
    if a.check:
        rep = check(ROOT, a.with_page)
        print(json.dumps(rep, indent=1))
        return 0 if rep["ok"] else 1
    return setup(ROOT, a.with_page, log=lambda s: print(s, flush=True))


if __name__ == "__main__":
    sys.exit(main())
