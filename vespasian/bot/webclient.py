"""Showdown's own page, built from the pinned client copy and served on this Mac only (docs/verification/phase-8.md,
Part B, readings 3 and 4; checks 8.0a, 8.1a, 8.11).

    CLIENT_COMMIT, SOURCE
    build(out_dir=None) -> Path       the build folder (BUILD.json and site/); offline, from the files on disk
    serve(build_dir, server_port, *, host="127.0.0.1", port=0) -> PageServer (.host .port .url .close())

The build never touches the network: engine/tools/bot_pagebuild.js compiles the client's TypeScript with esbuild
(the client's own build uses Babel and downloads packages), runs the client's own data builders on the pinned server
copy, and writes the old client's page with every address turned into one on the page server. A few lines of the
client's own script are changed so that it works on a server that is not play.pokemonshowdown.com; each change is
listed in BUILD.json ("patches") and in docs/decisions.md.
"""
from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]
CLIENT_COMMIT = "568a884b42d6bda8da7952180afdf560aa51e162"
HOST = "127.0.0.1"
PAGEBUILD = ROOT / "engine" / "tools" / "bot_pagebuild.js"


class WebClientError(RuntimeError):
    pass


def _project_root() -> Path:
    """The main checkout of the project: .cache/showdown-client lives there, also when this is a git worktree."""
    try:
        common = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--path-format=absolute", "--git-common-dir"],
                                capture_output=True, text=True, timeout=30).stdout.strip()
        if common:
            return Path(common).parent
    except (OSError, subprocess.SubprocessError):
        pass
    return ROOT


SOURCE = _project_root() / ".cache" / "showdown-client"


def source_head() -> str:
    r = subprocess.run(["git", "-C", str(SOURCE), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=30)
    return r.stdout.strip()


def _builder_hash() -> str:
    return hashlib.sha256(PAGEBUILD.read_bytes() + Path(__file__).read_bytes()).hexdigest()[:16]


def build(out_dir=None) -> Path:
    out = Path(out_dir) if out_dir is not None else ROOT / "runs" / "bot-client" / CLIENT_COMMIT
    head = source_head()
    if head != CLIENT_COMMIT:
        raise WebClientError(f"the client source {SOURCE} is at {head or 'no commit'}, not at {CLIENT_COMMIT}")
    stamp = out / "BUILD.json"
    want = _builder_hash()
    if stamp.is_file() and (out / "site" / "index.html").is_file():
        try:
            if json.loads(stamp.read_text()).get("builder") == want:
                return out
        except ValueError:
            pass
    tmp = out.with_name(out.name + ".building")
    r = subprocess.run(["node", str(PAGEBUILD), "--client", str(SOURCE), "--server",
                        str(ROOT / "node_modules" / "pokemon-showdown"), "--out", str(tmp)],
                       cwd=ROOT, capture_output=True, text=True, timeout=1800)
    if r.returncode != 0:
        raise WebClientError(f"the page build failed: {(r.stderr or r.stdout)[-800:]}")
    res = json.loads(r.stdout.strip().splitlines()[-1])
    node = subprocess.run(["node", "--version"], capture_output=True, text=True).stdout.strip()
    (tmp / "BUILD.json").write_text(json.dumps({
        "client_commit": CLIENT_COMMIT, "built_with": f"esbuild {res['esbuild']}, node {node}",
        "builder": want, "patches": res["patches"], "skipped": res["skipped"]}, indent=1))
    # the working tree is only needed while building
    import shutil

    shutil.rmtree(tmp / "tree", ignore_errors=True)
    shutil.rmtree(out, ignore_errors=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp.rename(out)
    return out


def config_js(page_port: int, server_port: int) -> str:
    """The client's configuration for a page served on this Mac: every route is the page server, the one server it
    knows is the local Showdown. (A Config.routes entry names a host; no other host appears.)"""
    here = f"{HOST}:{page_port}"
    cfg = {
        "routes": {"root": here, "client": here, "dex": here, "replays": here, "users": here, "teams": here},
        "defaultserver": {"id": "local", "host": HOST, "port": server_port, "httpport": server_port,
                          "altport": server_port, "registered": False},
    }
    return ("/* generated for this session: the page and the server are both on this Mac */\n"
            "var Config = Config || {};\nConfig.version = 'local';\nConfig.bannedHosts = [];\nConfig.whitelist = [];\n"
            f"Config.routes = {json.dumps(cfg['routes'])};\n"
            f"Config.defaultserver = {json.dumps(cfg['defaultserver'])};\n"
            "Config.sockjsprefix = '/showdown';\nConfig.customcolors = {};\nConfig.roomsFirstOpenScript = function () {};\n")


class PageServer:
    def __init__(self, httpd: ThreadingHTTPServer, thread: threading.Thread):
        self._httpd, self._thread = httpd, thread
        self.host = HOST
        self.port = httpd.server_address[1]
        self.url = f"http://{HOST}:{self.port}/"
        self.logins_answered = 0

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=5)


def serve(build_dir, server_port: int, *, host: str = HOST, port: int = 0) -> PageServer:
    if host != HOST:
        raise WebClientError(f"the page is served on {HOST} only, not {host!r}")
    site = (Path(build_dir) / "site").resolve()
    if not (site / "index.html").is_file():
        raise WebClientError(f"{site} holds no built page; run build() first")
    holder: dict = {}

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):   # quiet
            pass

        def _send(self, status: int, body: bytes, ctype: str):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            path = urlsplit(self.path).path
            if path in ("/", "/index.html"):
                return self._send(200, (site / "index.html").read_bytes(), "text/html; charset=utf-8")
            if path == "/config/config.js":
                return self._send(200, config_js(holder["port"], server_port).encode(), "text/javascript; charset=utf-8")
            f = (site / path.lstrip("/")).resolve()
            if site in f.parents and f.is_file():
                ctype = mimetypes.guess_type(str(f))[0] or "application/octet-stream"
                if ctype in ("text/javascript", "application/javascript", "text/css", "text/html"):
                    ctype += "; charset=utf-8"
                return self._send(200, f.read_bytes(), ctype)
            return self._send(404, b"not found", "text/plain")

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(n).decode("utf-8", "replace") if n else ""
            if urlsplit(self.path).path.endswith("action.php"):
                # the login server of this Mac: nobody has an account here; the password a person types is not read
                act = dict(p.split("=", 1) for p in body.split("&") if "=" in p).get("act", "")
                out = {"loggedin": False} if act == "upkeep" else {
                    "actionsuccess": False, "error": "This server is on your own Mac; names need no password."}
                return self._send(200, ("]" + json.dumps(out)).encode(), "text/plain; charset=utf-8")
            return self._send(404, b"not found", "text/plain")

    httpd = ThreadingHTTPServer((HOST, port), Handler)
    httpd.daemon_threads = True
    holder["port"] = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, name="page-server", daemon=True)
    t.start()
    return PageServer(httpd, t)
