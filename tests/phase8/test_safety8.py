"""Local-and-safe checks (written before the code; docs/verification/phase-8.md, Part C; check 8.11).

    vespasian/bot/safety.py
        listening(pids) -> [{"pid", "address", "port", "family"}]   TCP listening sockets of those processes only (lsof)
        loopback_only(entries) -> (ok, offenders)                     every address 127.0.0.1 or ::1
        lan_address() -> str | None                                   the Mac's own network address (none offline)
        refused(address, port, timeout=2) -> bool                     a TCP connection there is refused (or not routed)
        ConnectionCounter(pids, every_s=1.0, reader=None): .start(), .stop() -> {"samples", "seen", "outside"}
            samples the TCP connections of those processes (reader(pids) -> [{"pid", "remote"}], default from lsof);
            "seen" = every distinct connection, "outside" = those whose remote address is not 127.0.0.1/::1
        find_secret(secret, roots) -> [path]                          every file under roots containing the secret
    Each test looks only at processes it started itself.
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import time

import pytest

LISTEN = ("import socket, sys, time; s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); "
          "s.bind((sys.argv[1], 0)); s.listen(); print(s.getsockname()[1], flush=True); time.sleep(60)")


def _listener(addr):
    p = subprocess.Popen([sys.executable, "-c", LISTEN, addr], stdout=subprocess.PIPE, text=True)
    port = int(p.stdout.readline())
    return p, port


def _stop(p):
    p.kill()
    p.wait(timeout=10)


def test_loopback_listener_is_read_and_passes():
    from vespasian.bot import safety

    lo, lo_port = _listener("127.0.0.1")
    try:
        ents = safety.listening([lo.pid])
        assert any(e["port"] == lo_port and e["address"] == "127.0.0.1" for e in ents), ents
        assert all(e["pid"] == lo.pid for e in ents)          # scoped to the pids asked about
        assert safety.loopback_only(ents) == (True, [])
    finally:
        _stop(lo)


def test_any_other_listening_address_fails():
    """Negative control on read entries (no test ever opens a port beyond loopback)."""
    from vespasian.bot import safety

    for addr in ("0.0.0.0", "*", "::", "192.168.1.20", "10.0.0.5"):
        ok, offenders = safety.loopback_only([{"pid": 1, "address": "127.0.0.1", "port": 1, "family": "IPv4"},
                                              {"pid": 1, "address": addr, "port": 2, "family": "IPv4"}])
        assert not ok and [o["address"] for o in offenders] == [addr]
    assert safety.loopback_only([{"pid": 1, "address": "::1", "port": 3, "family": "IPv6"}])[0]


def test_connection_to_the_lan_address_is_refused_for_a_loopback_listener():
    from vespasian.bot import safety

    lan = safety.lan_address()
    if lan is None:
        pytest.skip("no network address on this Mac right now")
    lo, port = _listener("127.0.0.1")
    try:
        assert safety.refused(lan, port)
    finally:
        _stop(lo)


def test_counter_reads_real_loopback_connections():
    from vespasian.bot import safety

    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen()
    port = srv.getsockname()[1]
    code = ("import socket, sys, time; a = socket.create_connection(('127.0.0.1', int(sys.argv[1]))); "
            "print('up', flush=True); time.sleep(5)")
    p = subprocess.Popen([sys.executable, "-c", code, str(port)], stdout=subprocess.PIPE, text=True)
    try:
        c = safety.ConnectionCounter([p.pid], every_s=0.2)
        c.start()
        assert p.stdout.readline().strip() == "up"
        time.sleep(1.0)
        rep = c.stop()
        assert rep["samples"] >= 2
        assert any(x["remote"] == f"127.0.0.1:{port}" for x in rep["seen"]), rep
        assert rep["outside"] == []
    finally:
        _stop(p)
        srv.close()


def test_counter_counts_a_planted_outside_connection():
    """Negative control: the counter's reader is given one sample holding a connection to an outside address."""
    from vespasian.bot import safety

    samples = iter([[{"pid": 7, "remote": "127.0.0.1:8000"}],
                    [{"pid": 7, "remote": "127.0.0.1:8000"}, {"pid": 7, "remote": "203.0.113.9:443"}]])
    c = safety.ConnectionCounter([7], every_s=0.05, reader=lambda pids: next(samples, []))
    c.start()
    time.sleep(0.5)
    rep = c.stop()
    assert rep["outside"] == [{"pid": 7, "remote": "203.0.113.9:443"}]


def test_planted_password_is_found_and_a_clean_folder_passes(tmp_path):
    from vespasian.bot import safety

    secret = "planted-test-password-" + os.urandom(6).hex()
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "log.txt").write_text("nothing here\n")
    assert safety.find_secret(secret, [tmp_path]) == []
    (tmp_path / "a" / "deep.jsonl").write_text('{"x": "' + secret + '"}\n')
    assert safety.find_secret(secret, [tmp_path]) == [tmp_path / "a" / "deep.jsonl"]
