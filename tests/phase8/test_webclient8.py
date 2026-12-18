"""Showdown's own page, built from the pinned client copy and served on this Mac only (written before the code;
docs/verification/phase-8.md, Part B, reading 3 and 4; checks 8.0a, 8.1a, 8.11).

    vespasian/bot/webclient.py
        CLIENT_COMMIT = "568a884b42d6bda8da7952180afdf560aa51e162"; SOURCE = <project>/.cache/showdown-client
        build(out_dir=None) -> Path      offline build (esbuild from node_modules; data files from the pinned server
                                         copy), cached under runs/bot-client/<commit>/; writes BUILD.json
                                         {"client_commit", "built_with"}; WebClientError when the source checkout is
                                         not at CLIENT_COMMIT
        serve(build_dir, server_port, *, host="127.0.0.1", port=0) -> server with .host, .port, .url, .close()
            serves the page with its configuration pointing at ws://127.0.0.1:<server_port>, every resource address
            rewritten to this page server, and the login calls answered by a local stub (no password kept)
"""
from __future__ import annotations

import json
import re
import subprocess
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def built():
    from vespasian.bot import webclient

    return webclient.build()


def test_source_is_the_pinned_commit():
    from vespasian.bot import webclient

    assert webclient.CLIENT_COMMIT == "568a884b42d6bda8da7952180afdf560aa51e162"
    head = subprocess.run(["git", "-C", str(webclient.SOURCE), "rev-parse", "HEAD"], capture_output=True,
                          text=True).stdout.strip()
    assert head == webclient.CLIENT_COMMIT


def test_build_is_stamped(built):
    from vespasian.bot import webclient

    stamp = json.loads((built / "BUILD.json").read_text())
    assert stamp["client_commit"] == webclient.CLIENT_COMMIT
    assert "esbuild" in stamp["built_with"]


def _get(url):
    with urllib.request.urlopen(url, timeout=10) as r:
        return r.status, r.read().decode("utf-8", "replace")


def test_page_served_on_loopback_points_at_the_local_server(built):
    from vespasian.bot import webclient

    srv = webclient.serve(built, server_port=45678)
    try:
        assert srv.host == "127.0.0.1" and srv.url.startswith("http://127.0.0.1:")
        status, html = _get(srv.url)
        assert status == 200 and "<html" in html.lower()
        status, cfg = _get(srv.url + "config/config.js")
        assert status == 200 and "127.0.0.1" in cfg and "45678" in cfg
        assert "play.pokemonshowdown.com" not in cfg and "psim.us" not in cfg
    finally:
        srv.close()


def test_no_resource_address_points_off_this_mac(built):
    """What the page loads by itself: every src/href of the HTML is on the page server, every url() of its styles
    too, and the client's configuration (Config.routes, the resource prefix, the server entry) names no other host.
    (Links a person could click are not loads and are not checked.)"""
    from vespasian.bot import webclient

    srv = webclient.serve(built, server_port=45678)
    try:
        _, html = _get(srv.url)
        refs = re.findall(r'(?:src|href)="([^"]+)"', html)
        assert refs
        for ref in refs:
            assert not re.match(r"^(?:[a-z]+:)?//", ref) or ref.startswith(srv.url.rstrip("/")), ref
            if ref.endswith(".css"):
                _, css = _get(urllib.request.urljoin(srv.url, ref))
                for u in re.findall(r"url\(['\"]?([^'\")]+)", css):
                    assert not re.match(r"^(?:[a-z]+:)?//", u) or u.startswith(srv.url.rstrip("/")), u
        _, cfg = _get(srv.url + "config/config.js")
        hosts = set(re.findall(r"(?:https?:|wss?:)?//([A-Za-z0-9.-]+)", cfg))
        assert hosts <= {"127.0.0.1", "localhost"}, hosts
    finally:
        srv.close()


def test_login_stub_answers(built):
    from vespasian.bot import webclient

    srv = webclient.serve(built, server_port=45678)
    try:
        req = urllib.request.Request(srv.url + "action.php", data=b"act=upkeep&challstr=4%7Cabc", method="POST")
        with urllib.request.urlopen(req, timeout=10) as r:
            body = r.read().decode()
        assert body.startswith("]")
    finally:
        srv.close()
