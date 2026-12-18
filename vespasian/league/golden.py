"""Check 6.4d: the golden version, a tiny stored version committed as a test fixture (the plan's named exception to
cleanup, [C25]). It must load, reproduce its stored outputs and play a full game in every later phase.

    GOLDEN       tests/phase6/fixtures/golden-version.pt   model_api.golden_config() (Phase 5's full model at its
                 smallest shape, without the opponent-prediction head, which never plays) built from GOLDEN_SEED,
                 stored with versions.save_version (version 0, training step 0); must stay under 1 MB
    OUTPUTS      tests/phase6/fixtures/golden-outputs.pt   {"n", "seed", "logits", "value", "weights_sha256", "kind"}:
                 its outputs on model_api.fixed_positions(N_POSITIONS, GOLDEN_SEED)
    GOLDEN_SEED  60400

    python -m vespasian.league.golden --write    rebuilds both files (after the model behind model_api changes:
                                                 the integration step with Phase 5, done); refuses to write a
                                                 version of 1 MB or more
    python -m vespasian.league.golden            checks the committed files (loads, reproduces, size) and prints JSON
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import torch

from vespasian.league import guard, model_api, versions
from vespasian.verify.thresholds6 import THRESHOLDS

FIXTURES = Path(__file__).resolve().parents[2] / "tests" / "phase6" / "fixtures"
GOLDEN = FIXTURES / "golden-version.pt"
OUTPUTS = FIXTURES / "golden-outputs.pt"
GOLDEN_SEED = 60400
N_POSITIONS = 8
MAX_BYTES = THRESHOLDS["6.4"]["golden_max_bytes"]
MAX_DIFF = THRESHOLDS["6.4"]["max_diff"]


def _outputs(model, n: int, seed: int):
    with torch.no_grad():
        logits, value = model_api.forward(model, model_api.fixed_positions(n, seed))
    return logits.float().cpu(), value.float().cpu()


def write(fixtures: Path = FIXTURES) -> dict:
    fixtures = Path(fixtures)
    fixtures.mkdir(parents=True, exist_ok=True)
    golden, outputs = fixtures / GOLDEN.name, fixtures / OUTPUTS.name
    model = model_api.build(model_api.golden_config(), seed=GOLDEN_SEED)
    tmp = fixtures / (GOLDEN.name + ".candidate")
    meta = versions.save_version(tmp, model, version=0, training_step=0)
    size = tmp.stat().st_size
    if size >= MAX_BYTES:
        tmp.unlink()
        raise RuntimeError(f"the golden version would be {size:,} bytes, not under {MAX_BYTES:,}: reported, not "
                           f"worked around (docs/verification/phase-6.md, 'Integration with Phase 5')")
    tmp.replace(golden)
    logits, value = _outputs(model, N_POSITIONS, GOLDEN_SEED)
    guard.atomic_torch_save({"n": N_POSITIONS, "seed": GOLDEN_SEED, "logits": logits, "value": value,
                             "weights_sha256": meta["weights_sha256"], "kind": model_api.KIND}, outputs)
    return {"golden": str(golden), "bytes": size, "outputs": str(outputs), "outputs_bytes": outputs.stat().st_size,
            "kind": model_api.KIND, "params": sum(p.numel() for p in model.parameters()),
            "weights_sha256": meta["weights_sha256"]}


def _maxdiff(a, b) -> float:
    if not torch.equal(torch.isinf(a), torch.isinf(b)):
        return float("inf")
    fin = ~torch.isinf(a)
    return float((a[fin] - b[fin]).abs().max()) if bool(fin.any()) else 0.0


def check() -> dict:
    model, meta = versions.load_version(GOLDEN)
    exp = torch.load(OUTPUTS, map_location="cpu", weights_only=True)
    logits, value = _outputs(model, exp["n"], exp["seed"])
    d = max(_maxdiff(logits, exp["logits"]), _maxdiff(value, exp["value"]))
    size = GOLDEN.stat().st_size
    return {"bytes": size, "under_1mb": size < MAX_BYTES, "max_diff": d, "reproduces": d <= MAX_DIFF,
            "kind": meta["model_config"]["kind"], "version": meta["version"],
            "pass": size < MAX_BYTES and d <= MAX_DIFF}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m vespasian.league.golden")
    ap.add_argument("--write", action="store_true", help="rebuild the golden version and its expected outputs")
    a = ap.parse_args(argv)
    out = write() if a.write else check()
    print(json.dumps(out))
    return 0 if a.write or out["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())


def run_checks(seed: int, out_dir=None, dev: bool = True) -> list:
    """6.4d: the committed golden version loads, reproduces its stored outputs, is under 1 MB and plays one full
    game against the random bot on the engine (one game in flight). -> [{"id", "pass", "measured", "threshold"}]"""
    from vespasian.league import play

    c = check()
    g = play.play_one_game(GOLDEN, opponent="random", seed=seed,
                           log_dir=(Path(out_dir) / "golden-workers") if out_dir else None)
    ok = c["pass"] and g["finished"] and g["decisions"] >= 1 and g["one_pass_share"] == 1.0
    return [{"id": "6.4d", "pass": bool(ok), "measured": {**c, "game": g},
             "threshold": {"max_bytes": MAX_BYTES, "max_diff": MAX_DIFF, "finished": True, "one_pass_share": 1.0}}]
