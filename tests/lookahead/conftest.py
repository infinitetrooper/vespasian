"""A match starts 8 simulator workers, and each needs about 3 seconds of one core before it can play. The tests here start
some twenty matches of a few games. With the full 8 workers that is eight minutes of start-up alone on one free core, which looks
like a hang. What they check does not depend on the number of workers, so they get 2; a test marked `all_workers` gets the 8 of a
real match."""
from __future__ import annotations

from types import MappingProxyType

import pytest


def pytest_configure(config):
    config.addinivalue_line("markers", "all_workers: start the 8 workers of a real match")


@pytest.fixture(autouse=True)
def few_workers(request, monkeypatch):
    if request.node.get_closest_marker("all_workers"):
        return
    from vespasian import config
    from vespasian.bridge import server
    from vespasian.league import trainer5

    few = MappingProxyType({**config.FROZEN, "workers": 2})
    for module in (config, server, trainer5):
        monkeypatch.setattr(module, "FROZEN", few)
