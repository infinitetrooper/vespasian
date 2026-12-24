"""Version files with random weights, for tests and rehearsals that need a model but not a good one (docs/v2-plan.md, W1).

    make(path, seed, config="tiny", schema=None) -> the file's meta
        config: "tiny", "standard" or "golden" (vespasian.league.model_api), or a configuration dict
        schema: None (this build's input schema) or "v1": the file carries the schema stamp V1's own version files carry,
        so that reading a V1 file can be tried without V1. The file is otherwise the same.

    python -m vespasian.v2.standin --out FILE --seed N [--config tiny] [--schema v1]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from vespasian.league import guard, model_api, versions

# what model_api.schema_stamp() gives for V1's inputs; it stays as it is when this build's schema moves on
V1_SCHEMA = "phase4-schema1:83a519130095:wire1"
CONFIGS = {"tiny": model_api.tiny_config, "standard": model_api.standard_config, "golden": model_api.golden_config}
SCHEMAS = (None, "v1")


def make(path, seed: int, config="tiny", schema: str | None = None) -> dict:
    if schema not in SCHEMAS:
        raise ValueError(f"schema must be v1 or left out, got {schema!r}")
    if isinstance(config, str):
        if config not in CONFIGS:
            raise ValueError(f"config must be one of {', '.join(CONFIGS)}, got {config!r}")
        config = CONFIGS[config]()
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    meta = versions.save_version(path, model_api.build(config, seed), version=0, training_step=0)
    if schema == "v1" and meta["schema_version"] != V1_SCHEMA:
        raw = versions._raw(path)
        raw["meta"]["schema_version"] = V1_SCHEMA
        guard.atomic_torch_save(raw, path)
        meta = raw["meta"]
    return meta


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="vespasian.v2.standin", description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--config", choices=sorted(CONFIGS), default="tiny")
    ap.add_argument("--schema", choices=[s for s in SCHEMAS if s])
    a = ap.parse_args(argv)
    meta = make(a.out, a.seed, a.config, a.schema)
    print(json.dumps({"out": str(a.out), **{k: meta[k] for k in ("schema_version", "model_config", "weights_sha256")}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
