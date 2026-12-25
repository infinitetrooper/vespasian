"""The workers' eventShortcut option (engine/src/eventshortcut.js; docs/decisions.md, "Showdown event lookup speed work").

BridgeServer passes it to every play- and match-mode worker: event_shortcut=..., else the environment variable
VESPASIAN_EVENT_SHORTCUT, else server.EVENT_SHORTCUT ("on"). That the handlers are the same is tested in
engine/test/eventshortcut.test.js.
"""
import json
from types import SimpleNamespace

import pytest

from vespasian.bridge import server
from vespasian.bridge.policy import DoNothingPolicy
from vespasian.config import run_config


def _worker_config(monkeypatch, mode="play", **kw) -> dict:
    """What the first worker would be started with; no process is started."""
    seen = []
    monkeypatch.setattr(server.subprocess, "Popen", lambda argv, **_: seen.append(argv) or SimpleNamespace(pid=1))
    if mode == "match":
        kw |= {"batch_policy": lambda msgs: [], "scheduler": SimpleNamespace()}
    srv = server.BridgeServer(run_config(seed=1), mode=mode, policy=DoNothingPolicy(1), **kw)
    srv._spawn(srv.slots[0])
    assert seen[0][1] == str(server.WORKER_JS)
    return json.loads(seen[0][2])


@pytest.mark.parametrize("mode", ["play", "match"])
def test_on_by_default_and_switched_by_argument_or_environment(monkeypatch, mode):
    monkeypatch.delenv("VESPASIAN_EVENT_SHORTCUT", raising=False)
    assert _worker_config(monkeypatch, mode)["eventShortcut"] == "on"
    assert _worker_config(monkeypatch, mode, event_shortcut="off")["eventShortcut"] == "off"
    monkeypatch.setenv("VESPASIAN_EVENT_SHORTCUT", "off")
    assert _worker_config(monkeypatch, mode)["eventShortcut"] == "off"
    assert _worker_config(monkeypatch, mode, event_shortcut="check")["eventShortcut"] == "check"


def test_echo_workers_play_nothing_and_get_no_option(monkeypatch):
    assert "eventShortcut" not in _worker_config(monkeypatch, "echo")


def test_an_unknown_mode_is_refused_before_any_worker_starts(monkeypatch):
    with pytest.raises(ValueError, match="event shortcut"):
        _worker_config(monkeypatch, event_shortcut="maybe")
    monkeypatch.setenv("VESPASIAN_EVENT_SHORTCUT", "yes")
    with pytest.raises(ValueError, match="event shortcut"):
        _worker_config(monkeypatch)
