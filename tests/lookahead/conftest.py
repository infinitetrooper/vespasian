"""A match starts 8 simulator workers, and each needs about 3 seconds of one core before it can play. The tests here start
some twenty matches of a few games. With the full 8 workers that is eight minutes of start-up alone on one free core, which looks
like a hang. What they check does not depend on the number of workers, so they get 2 with four times the games each; a test
marked `all_workers` gets the 8 of a real match.

Only the server that starts the workers is told. `vespasian.config` stays as it is: a module that is first imported during a
test (ops/runcfg.py, say) would copy a changed FROZEN and keep it for the rest of the process."""
from __future__ import annotations

from types import MappingProxyType

import pytest

WORKERS = 2


def pytest_configure(config):
    config.addinivalue_line("markers", "all_workers: start the 8 workers of a real match")


@pytest.fixture(autouse=True)
def few_workers(request, monkeypatch):
    if request.node.get_closest_marker("all_workers"):
        return
    from vespasian.bridge import server

    start = server.BridgeServer.__init__

    def fewer(self, cfg, *args, games_per_worker=32, **kw):
        if not kw.get("count_steps"):                        # (counts one game at a time)
            games_per_worker *= cfg["workers"] // WORKERS
        start(self, {**cfg, "workers": WORKERS}, *args, games_per_worker=games_per_worker, **kw)

    monkeypatch.setattr(server, "FROZEN", MappingProxyType({**server.FROZEN, "workers": WORKERS}))
    monkeypatch.setattr(server.BridgeServer, "__init__", fewer)
