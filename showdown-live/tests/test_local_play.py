"""`play`: a downloaded model against a person on this computer (showdown_live/local.py). Hugging Face is a small server on
127.0.0.1 here."""
from __future__ import annotations

import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from showdown_live import Refused, local

ROOT = Path(__file__).resolve().parents[2]
TEAMS = ROOT / "engine" / "test" / "fixtures" / "bot-teams" / "legal.txt"
REPO = "someone/model"


class Hub:
    """Serves {name: bytes} the way Hugging Face does: a model file is a redirect to a storage address."""

    def __init__(self):
        hub = self
        self.files, self.seen = {}, []

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                hub.seen.append((self.path, self.headers.get("Authorization")))
                name = self.path.rsplit("/", 1)[1]
                if name not in hub.files:
                    self.send_response(404)
                    self.end_headers()
                elif name.endswith(".safetensors") and not self.path.startswith("/storage/"):
                    self.send_response(302)
                    self.send_header("Location", f"http://127.0.0.1:{hub.port}/storage/{name}")
                    self.end_headers()
                else:
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(hub.files[name])

            def log_message(self, *a):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), H)
        self.port = self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def publish(self, body: bytes, name="m.safetensors", sha=None):
        self.files = {name: body, "config.json": json.dumps(
            {"file": name, "sha256": sha or hashlib.sha256(body).hexdigest()}).encode()}

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture()
def hub(monkeypatch):
    h = Hub()
    monkeypatch.setattr(local, "HUB", f"http://127.0.0.1:{h.port}")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    yield h
    h.close()


def test_the_model_is_downloaded_once_and_again_when_it_changed(hub, tmp_path):
    hub.publish(b"one")
    say = []
    file = local.fetch(REPO, "V9", tmp_path, say.append)
    assert file == tmp_path / "m.safetensors" and file.read_bytes() == b"one" and "Downloading" in say[0]
    hub.seen.clear()
    assert local.fetch(REPO, "V9", tmp_path, say.append) == file and [p for p, _ in hub.seen] == [f"/{REPO}/resolve/V9/config.json"]
    hub.publish(b"two")
    assert local.fetch(REPO, "V9", tmp_path, say.append).read_bytes() == b"two"
    assert not list(tmp_path.glob("*.partial"))


def test_without_a_connection_the_last_model_is_used(hub, tmp_path):
    hub.publish(b"one")
    file = local.fetch(REPO, "V9", tmp_path, print)
    hub.files = {}
    say = []
    assert local.fetch(REPO, "V9", tmp_path, say.append) == file and "cannot be reached" in say[0]
    with pytest.raises(Refused, match="private"):
        local.fetch(REPO, "V9", tmp_path / "new", print)


@pytest.mark.parametrize("name, sha, why", [("m.safetensors", "0" * 64, "damaged"), ("../m.safetensors", None, "does not name"),
                                            ("m.pt", None, "does not name"), ("m.safetensors", "abc", "does not name")])
def test_a_file_that_is_not_the_named_one_is_not_kept(hub, tmp_path, name, sha, why):
    hub.publish(b"one", name, sha)
    with pytest.raises(Refused, match=why):
        local.fetch(REPO, "V9", tmp_path / "models", print)
    assert not list((tmp_path / "models").glob("*"))


def test_the_token_goes_to_hugging_face_and_not_to_its_storage(hub, tmp_path):
    hub.publish(b"one")
    local.fetch(REPO, "V9", tmp_path, print, token="hf_x")
    assert [(p.split("/")[1], a) for p, a in hub.seen] == [("someone", "Bearer hf_x")] * 2 + [("storage", None)]


def test_a_lent_team_is_legal_in_both_formats(tmp_path):
    from showdown_live import run

    for seed in (1, 2, 3):
        f = tmp_path / f"{seed}.txt"
        f.write_text(local.lend_team(seed))
        run.check_team(f)


@pytest.mark.parametrize("args, why", [(["--model-file", "none.safetensors"], "no such file"),
                                       (["MD-V1", "--model-file", "a"], "goes without"), (["MD-V77"], "no published model")])
def test_wrong_options_are_refused(args, why, capsys):
    from showdown_live import cli

    assert cli.main(["play", *args]) == 2 and why in capsys.readouterr().err


@pytest.mark.parametrize("sig", [signal.SIGINT, signal.SIGHUP])
def test_the_command_starts_a_game_server_and_stops_all_of_it(golden_file, sig):
    """The real command. A scripted opponent plays one game against it; then Ctrl-C, or a closed terminal."""
    from livetest.session import descendants

    p = subprocess.Popen([sys.executable, "showdown-live", "play", "--no-browser", "--model-file", str(golden_file)], cwd=ROOT,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env={**os.environ, "PYTHONUNBUFFERED": "1"})
    try:
        out = ""
        for line in p.stdout:
            out += line
            if "Ctrl-C here" in line:
                break
        assert re.search(r"http://localhost:\d+", out), out
        kids = descendants(p.pid)
        assert len(kids) >= 3
        args = [subprocess.run(["ps", "-ww", "-o", "args=", "-p", str(k)], capture_output=True, text=True).stdout for k in kids]
        port = re.search(r"play_page\.js --server-port (\d+)", "\n".join(args))      # the page serves, and to the right server
        assert port, args
        if sig == signal.SIGINT:
            r = subprocess.run(["node", "showdown-live/livetest/bot_standin.js", "--port", port[1], "--bot", "Vespasian",
                                "--games", "1", "--seed", "7", "--teams", str(TEAMS)], cwd=ROOT, capture_output=True,
                               text=True, timeout=600)
            assert r.returncode == 0, r.stderr[-3000:]
            game = json.loads(r.stdout.splitlines()[0])
            assert game["ended"] in ("win", "tie") and game["errors"] == game["invalid"] == 0
        p.send_signal(sig)
        time.sleep(0.05)
        p.send_signal(sig)                 # `uv run` passes it on as well
        assert p.wait(60) == 0
        time.sleep(0.5)
        assert not [k for k in kids if local.alive(k)]
    finally:
        if p.poll() is None:
            p.kill()


def test_play_sh_is_the_same_command():
    r = subprocess.run([str(ROOT / "play.sh"), "--help"], cwd="/", capture_output=True, text=True)
    assert r.returncode == 0 and "--model-file" in r.stdout and "--team" in r.stdout
    for page in ("README.md", "docs/play.md", "docs/release/model-card.md"):
        used = set(re.findall(r"\./play\.sh (--[a-z-]+)", (ROOT / page).read_text()))
        assert "./play.sh" in (ROOT / page).read_text() and all(f in r.stdout for f in used)


def test_a_model_is_found_by_its_name():
    first = local.published()
    assert first[0] == "MD-V2" and first == local.published("md-v2") == local.published("mdv2")     # the newest comes first
    assert first[1:] == ("infinitetrooper/vespasian-md", "MD-V2")
    assert local.published("mdv1") == ("MD-V1", "infinitetrooper/vespasian-md", "MD-V1")


def test_every_published_model_has_its_own_one_line_start():
    models = json.loads((ROOT / "showdown-live" / "published.json").read_text())
    for name in models:
        f = ROOT / "get" / f"{name.lower()}.sh"
        text = f.read_text()
        assert os.access(f, os.X_OK) and f"\nMODEL={name}\n" in text and f"get/{f.name} | sh" in text
        assert re.search(r"^REF=(main|[0-9a-f]{40})\b", text, re.M) and text.rstrip().splitlines()[-1].startswith('main "$@"')
        assert subprocess.run(["sh", "-n", str(f)]).returncode == 0


def test_the_one_line_start_refuses_a_computer_it_cannot_run_on(tmp_path):
    (tmp_path / "uname").write_text("#!/bin/sh\n[ \"$1\" = -s ] && echo Darwin || echo x86_64\n")
    (tmp_path / "uname").chmod(0o755)
    r = subprocess.run(["sh", str(ROOT / "get" / "md-v1.sh")], capture_output=True, text=True,
                       env={"PATH": f"{tmp_path}:/usr/bin:/bin", "HOME": str(tmp_path)})
    assert r.returncode == 1 and "Darwin x86_64" in r.stderr and not (tmp_path / ".vespasian").exists()
