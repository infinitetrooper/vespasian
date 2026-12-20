"""The manifest may be written from the combined Phase 3 result only when every required row is accounted for."""
from vespasian.calc import manifest as manifestlib
from vespasian.verify import phase3


def _combined(**over):
    checks = {c: {"status": "pass", "formal": True, "build_hash": "a" * 64, "run_seed": 7} for c in manifestlib.REQUIRED_CHECKS}
    req = list(manifestlib.REQUIRED_CHECKS)
    checks[req[0]] = {**checks[req[0]], "run_seed": 1, "carried": {"differences": 0}}
    checks[req[1]] = {**checks[req[1]], "run_seed": 7, "judged_from": {"how": "saved"}}
    v = {"formal": True, "run_seed": 7, "checks": checks,
         "combined": {"carried": [req[0]], "judged_here": [req[1]]}}
    for k, f in over.items():
        f(v, req)
    return v


def test_clean_combined_result_is_accepted():
    assert phase3.combined_refusal(_combined()) is None


def test_carried_row_with_differences_is_refused():
    v = _combined(x=lambda v, r: v["checks"][r[0]]["carried"].update(differences=1))
    assert "carried" in phase3.combined_refusal(v)


def test_row_from_another_run_neither_carried_nor_judged_is_refused():
    v = _combined(x=lambda v, r: v["checks"][r[2]].update(run_seed=99))
    assert "neither" in phase3.combined_refusal(v)


def test_judged_row_without_record_is_refused():
    v = _combined(x=lambda v, r: v["checks"][r[1]].pop("judged_from"))
    assert "judged" in phase3.combined_refusal(v)
