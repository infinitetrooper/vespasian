"""`python showdown-live play`: a published model against a person, on this computer only. For whoever downloads a model:
no bot account, no password, no team of their own. The bot that goes online on Showdown is `start` (run.py).

    published(name=None, file=PUBLISHED) -> (name, repo, revision)      a model of published.json, the first without a name
    fetch(repo, revision, folder, log=print, token=None) -> Path      the model file of that revision (a tag, or main) of the
        Hugging Face repository, downloaded once. config.json there names it: {"file", "sha256", ...}. A file already here with that checksum is kept, and when Hugging Face cannot be
        reached the last one is used. Refused when the bytes are not the ones config.json names
    lend_team(seed) -> packed team                          a legal team, from Pokémon the model knows
    guide(port) -> text                                     what the person does next
    play(model_file, *, team=None, browser=True, seed=0, log=print) -> exit code
        the pinned Showdown server on 127.0.0.1, a free port, and the bot "Vespasian" on it, until Ctrl-C or a closed
        terminal. The person plays in Showdown's own page, served from this computer (src/play_page.js) so that every
        browser lets it reach the server. Its scripts and pictures come from Showdown's site

Games are saved in .cache/play/games. The server and the session are the ones the tests use (livetest/).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import signal
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

from showdown_live import Refused
from showdown_live.run import FORMAT_IDS, NODE, ROOT, SRC, alive, json_lines, terminate

HUB = os.environ.get("HF_ENDPOINT", "https://huggingface.co").rstrip("/")
PUBLISHED = ROOT / "showdown-live" / "published.json"
MODELS = ROOT / ".cache" / "models"
GAMES = ROOT / ".cache" / "play" / "games"
PAGE_PORT = 8642                      # when it is free: a browser keeps a visitor's teams per address
FILE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.safetensors")


def published(name: str | None = None, file=PUBLISHED) -> tuple[str, str, str]:
    models = json.loads(Path(file).read_text())
    plain = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())
    found = next((k for k in models if name is None or plain(k) == plain(name)), None)
    if found is None:
        raise Refused(f"no published model {name!r}. There is: {', '.join(models)}")
    return found, models[found]["repo"], models[found]["revision"]


def _open(repo: str, revision: str, name: str, token: str | None):
    req = urllib.request.Request(f"{HUB}/{repo}/resolve/{revision}/{name}", headers={"User-Agent": "vespasian"})
    if token:
        req.add_unredirected_header("Authorization", f"Bearer {token}")     # not for the storage it redirects to
    return urllib.request.urlopen(req, timeout=60)


def _sha256(file: Path) -> str:
    with file.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _named(text: bytes, repo: str) -> tuple[str, str]:
    try:
        d = json.loads(text)
        name, sha = d["file"], d["sha256"]
        if FILE.fullmatch(name) and re.fullmatch(r"[0-9a-f]{64}", sha):
            return name, sha
    except (ValueError, KeyError, TypeError):
        pass
    raise Refused(f"config.json of {repo} does not name a model file and its checksum")


def fetch(repo: str, revision: str = "main", folder=MODELS, log=print, token: str | None = None) -> Path:
    folder = Path(folder)
    known = folder / (f"{repo}/{revision}".replace("/", "--") + ".json")
    try:
        with _open(repo, revision, "config.json", token) as r:
            text = r.read(1_000_000)
    except OSError as e:                                    # URLError and HTTPError are OSErrors
        if not known.is_file():
            why = "it is not there, or it is private" if getattr(e, "code", None) in (401, 403, 404) else e
            raise Refused(f"could not download {HUB}/{repo}: {why}") from None
        log("Hugging Face cannot be reached: using the model that is already here.")
        text = known.read_bytes()
    name, sha = _named(text, repo)
    file = folder / name
    if not (file.is_file() and _sha256(file) == sha):
        log(f"Downloading {name} from {HUB}/{repo}")
        folder.mkdir(parents=True, exist_ok=True)
        part = folder / f"{name}.{os.getpid()}.partial"
        try:
            with _open(repo, revision, name, token) as r, part.open("wb") as f:
                while block := r.read(1 << 20):
                    f.write(block)
            if _sha256(part) != sha:
                raise Refused(f"{name} came down damaged (its checksum is not the published one): try again")
            part.replace(file)
        except OSError as e:
            raise Refused(f"the download of {name} stopped: {e}") from None
        finally:
            part.unlink(missing_ok=True)
    known.write_bytes(text)
    return file


def lend_team(seed: int) -> str:
    r = subprocess.run([NODE, str(SRC / "lend_team.js"), "--seed", str(seed)], cwd=ROOT, capture_output=True, text=True,
                       timeout=120)
    if r.returncode:
        raise Refused(f"no team could be made: {r.stderr[-500:]}")
    return r.stdout.strip()


def guide(port: int) -> str:
    return f"""
Vespasian is ready:  http://localhost:{port}

  1. Open that address in your browser. It is Showdown's page, connected to this computer, and a team is lent to you.
  2. Click Challenge in the box named Vespasian. Your own teams go into the Teambuilder first.
  3. When Showdown offers open team sheets, accept: the model learned with them.

Ctrl-C here stops it."""


def play(model_file, *, team=None, browser: bool = True, seed: int = 0, log=print) -> int:
    from livetest.session import BOT_NAME, LocalSession

    def closed(*_):
        for x in signals:                   # `uv run` passes a Ctrl-C on, so it can come twice: once is enough
            signal.signal(x, signal.SIG_IGN)
        raise KeyboardInterrupt

    lent = lend_team(seed)
    signals = (signal.SIGINT, signal.SIGHUP, signal.SIGTERM)
    for x in signals:
        signal.signal(x, closed)
    with tempfile.TemporaryDirectory(prefix="vespasian-play-") as runtime:
        page = None
        s = LocalSession(runtime, model_file=model_file, team=team, games_dir=GAMES, seed=seed)
        try:
            log("Starting Showdown on this computer. The first time takes up to a minute.")
            info = s.start(timeout=180)
            page = subprocess.Popen(
                [NODE, str(SRC / "play_page.js"), "--server-port", str(info["server_port"]), "--bot", BOT_NAME, "--format",
                 FORMAT_IDS[0], "--team", lent, "--port", str(PAGE_PORT), "--parent", str(os.getpid())], cwd=ROOT,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, start_new_session=True,
                env={**os.environ, "NODE_USE_ENV_PROXY": "1"})
            port = json_lines(page, lambda o: o.get("ready") is True, 30)[0]["port"]
            log(guide(port))
            if browser:
                webbrowser.open(f"http://localhost:{port}")
            while all(alive(p) for p in (*s.pids(), page.pid)):
                time.sleep(1)
            log("The bot or its server stopped by itself: start it again.")
            return 1
        except KeyboardInterrupt:
            log("Stopped.")
            return 0
        except RuntimeError as e:
            raise Refused(f"the game server or the bot did not start: {e}") from None
        finally:
            if page is not None:
                terminate(page)
            s.stop()
