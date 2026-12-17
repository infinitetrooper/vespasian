"""The league's only door to the model (Phase 6; docs/verification/phase-6.md, "Stand-in model").

STAND-IN until Phase 5 is merged: backed by Phase 2's thin model (vespasian/model/net.py ThinNet), Phase 2's encoder
(vespasian/model/encoder.py) and Phase 2's synthetic positions (vespasian/model/batch.py synthetic_batch). The
integration step re-points every function here to Phase 5's model (its configuration, forward, its Phase 4 positions,
Phase 4's SCHEMA_VERSION and the Rust encoder in the workers), changes KIND, rebuilds the golden fixture
(`python -m vespasian.league.golden --write`) and switches play.py's counter to 5.12's. Nothing else in the league
knows what the model is. A formal `verify phase-6` call refuses to run while KIND is the stand-in's.

    KIND = "thin-standin"
    tiny_config()          ThinNet width 32, 1 layer (the golden fixture and the fast tests; well under 1 MB)
    standard_config()      Phase 2's size (width 128, 3 layers)
    build(config, seed)    fresh weights made only from the seed, on the CPU, in eval mode; the global random-number
                           state is left exactly as it was
    config_of(model)       the configuration it was built from (JSON-able; includes "kind")
    forward(model, positions) -> (logits Float[B, N] with -inf where illegal, value Float[B])   (no gradient tape is
                           switched off here: callers that only play wrap it in torch.no_grad())
    fixed_positions(n, seed) -> positions   n fixed, distinct positions (synthetic_batch with its own generator)
    weights_sha256(model_or_state) -> hex   over every tensor's name, dtype, shape and bytes
    schema_stamp() -> {"schema_version", "dictionary_sha256", "description_sha256"}
    play_encoder()         the encoder the league's games use to turn a decide frame into a position
    bridge_options()       extra BridgeServer keyword arguments for the league's games ({} for the stand-in: the
                           workers send observation frames that the Phase 2 encoder reads)

The stand-in's schema version names Phase 2's input layout: "phase2-thin:" + the first 12 hex digits of a sha256 over
the layout constants of vespasian/model/batch.py, so a change to that layout makes every stored stand-in version
refuse to load. The description-table checksum is the sha256 of data/desc-vectors.sha256 (it lists the checksums of
both desc-vectors.npy and desc-vectors.json, so a change to either is caught); the dictionary's is the committed
checksum in data/dictionary.json.sha256.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import torch

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
KIND = "thin-standin"

_TINY = {"kind": KIND, "width": 32, "layers": 1, "rank": 16}
_STANDARD = {"kind": KIND, "width": 128, "layers": 3, "rank": 16}


def tiny_config() -> dict:
    return dict(_TINY)


def standard_config() -> dict:
    return dict(_STANDARD)


def _check_config(config: dict) -> dict:
    cfg = dict(config)
    if cfg.get("kind") != KIND:
        raise ValueError(f"model configuration of kind {cfg.get('kind')!r}; this build's model is {KIND!r}")
    for k in ("width", "layers", "rank"):
        if isinstance(cfg.get(k), bool) or not isinstance(cfg.get(k), int) or cfg[k] <= 0:
            raise ValueError(f"model configuration needs a positive integer {k!r}, got {cfg.get(k)!r}")
    extra = set(cfg) - {"kind", "width", "layers", "rank"}
    if extra:
        raise ValueError(f"unknown model configuration keys {sorted(extra)}")
    return cfg


def build(config: dict, seed: int):
    """Fresh weights from the seed alone (CPU, eval mode). The global random-number state is restored after."""
    from vespasian.model.net import ThinNet

    cfg = _check_config(config)
    with torch.random.fork_rng(devices=[]):
        torch.manual_seed(int(seed))
        m = ThinNet(width=cfg["width"], layers=cfg["layers"], rank=cfg["rank"])
    m._league_config = cfg
    m.eval()
    return m


def config_of(model) -> dict:
    cfg = getattr(model, "_league_config", None)
    if cfg is None:
        raise ValueError("this model was not built through vespasian.league.model_api.build")
    return dict(cfg)


def _device_of(model) -> torch.device:
    for p in model.parameters():
        return p.device
    return torch.device("cpu")


def forward(model, positions):
    out = model(positions.to(_device_of(model)), predict=False)
    return out.logits, out.value


def fixed_positions(n: int, seed: int):
    """n fixed, distinct positions: Phase 2's synthetic_batch, which draws only from its own seeded generator."""
    from vespasian.model.batch import synthetic_batch

    return synthetic_batch(int(n), int(seed))[0]


def weights_sha256(model_or_state) -> str:
    sd = model_or_state.state_dict() if hasattr(model_or_state, "state_dict") else model_or_state
    h = hashlib.sha256()
    for k in sorted(sd):
        t = sd[k].detach().cpu().contiguous()
        h.update(k.encode())
        h.update(str(t.dtype).encode())
        h.update(str(tuple(t.shape)).encode())
        h.update(t.numpy().tobytes() if t.dtype != torch.bfloat16 else t.view(torch.int16).numpy().tobytes())
    return h.hexdigest()


def _layout_id() -> str:
    from vespasian.model import batch as B

    layout = {k: getattr(B, k) for k in ("N_TOKENS", "N_MONS", "N_MOVES", "TOK_CAT_COLUMNS", "TOK_CAT_SIZES",
                                         "FIELD_CAT_COLUMNS", "FIELD_CAT_SIZES", "F_TOK", "F_FIELD",
                                         "MV_CAT_COLUMNS", "MV_CAT_SIZES", "F_MV", "OPT_FIELDS", "N_KINDS",
                                         "TCODE_SIZE")}
    return hashlib.sha256(json.dumps(layout, sort_keys=True).encode()).hexdigest()[:12]


def schema_stamp() -> dict:
    dic = (DATA / "dictionary.json.sha256").read_text().split()[0]
    desc = hashlib.sha256((DATA / "desc-vectors.sha256").read_bytes()).hexdigest()
    return {"schema_version": f"phase2-thin:{_layout_id()}", "dictionary_sha256": dic, "description_sha256": desc}


def play_encoder():
    from vespasian.model.encoder import Encoder

    return Encoder()


def bridge_options() -> dict:
    return {}


__all__ = ["KIND", "tiny_config", "standard_config", "build", "config_of", "forward", "fixed_positions",
           "weights_sha256", "schema_stamp", "play_encoder", "bridge_options"]
