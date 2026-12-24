"""pytest plugin of tools/v2/regress.py: writes one JSON line per event to $VESPASIAN_REGRESS_OUT as it happens, so a
part that is stopped still shows which test was running. {"start": id} | {"id", "outcome", "why"} | {"collect", "why"}."""
import json
import os

_OUT = os.environ.get("VESPASIAN_REGRESS_OUT")


def _put(obj):
    if _OUT:
        with open(_OUT, "a", encoding="utf-8") as f:
            f.write(json.dumps(obj) + "\n")


def _why(rep):
    crash = getattr(getattr(rep, "longrepr", None), "reprcrash", None)
    return (crash.message if crash is not None else str(rep.longrepr or ""))[:2000]


def pytest_runtest_logstart(nodeid, location):
    _put({"start": nodeid})


def pytest_runtest_logreport(report):
    if report.failed:
        _put({"id": report.nodeid, "outcome": "failed" if report.when == "call" else "error", "why": _why(report)})
    elif report.when == "call" or report.skipped:
        _put({"id": report.nodeid, "outcome": report.outcome, "why": ""})


def pytest_collectreport(report):
    if report.failed:
        _put({"collect": report.nodeid, "why": _why(report)})
    elif report.skipped:
        _put({"id": report.nodeid, "outcome": "skipped", "why": ""})
