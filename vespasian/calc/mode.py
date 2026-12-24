"""How a caller of the calculator picks its load mode, and the only Python that decides by VESPASIAN_CALC_VERIFY
(development only; docs/v2-plan.md 1.12; the JavaScript side is engine/src/calc/mode.js). With the variable at "1" a
calculator build that calc/manifest.json does not name yet can be tried: it is loaded in verify mode. Any other value
changes nothing here.

    facts_option(manifest=MANIFEST) -> {"mode": ...}   the workers' facts option: verify with the switch; else production
                                                       once the manifest exists, verify until then
    refusal(what) -> str | None    why a real run or a formal check must not start: the variable is set, to anything
                                   (it does not guess what was meant); None when it is unset or empty
"""
from __future__ import annotations

import os
from pathlib import Path

SWITCH = "VESPASIAN_CALC_VERIFY"
MANIFEST = Path(__file__).resolve().parents[2] / "calc" / "manifest.json"


def facts_option(manifest: Path = MANIFEST) -> dict:
    if os.environ.get(SWITCH) == "1":
        return {"mode": "verify"}
    return {"mode": "production" if Path(manifest).exists() else "verify"}


def refusal(what: str) -> str | None:
    if not os.environ.get(SWITCH):
        return None
    return (f"{SWITCH} is set: it lets development runs load a calculator build that is not approved; {what} never "
            f"does. Unset it")
