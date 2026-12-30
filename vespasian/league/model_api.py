"""The league's only door to the model (Phase 6; docs/verification/phase-6.md, "Integration with Phase 5").

Backed by Phase 5's full model (vespasian/model5/net.py FullNet), its Phase 4 inputs (the Rust encoder's wire blocks,
decoded by vespasian.rsenc.wire and padded by vespasian.model5.batch.collate5) and Phase 5's Frames5 actor encoder.
Until the integration step this module was a stand-in backed by Phase 2's thin model (KIND "thin-standin"); a formal
`verify phase-6` call still refuses that kind.

    KIND = "full5"
    standard_config()      the model's DEFAULT_ARCH (width 224, 4 layers: 5,014,791 parameters, about 5M [B6])
    tiny_config()          the smallest shape the model allows (width 32 = one attention head, 1 layer; 238,823
                           parameters): fast tests and development runs
    golden_config()        tiny_config() without the opponent-prediction head ("predict": False). The head never plays
                           [C9]; without it the golden fixture is under 1 MB at full precision (decisions.md, Phase 6
                           block, "golden fixture on Phase 5's model")
    build(config, seed)    fresh weights made only from the seed (vespasian.model5.net.make_model5), on the CPU, in eval
                           mode; the global random-number state is left exactly as it was. Any width and depth the
                           model accepts (the 4.5-5.5M size rule [B6] is the training run's, checked where it starts)
    config_of(model)       the configuration it was built from (JSON-able; includes "kind")
    forward(model, positions) -> (logits Float[B, N] with -inf where illegal, value Float[B])   (positions: a Batch5;
                           no gradient tape is switched off here: callers that only play wrap it in torch.no_grad())
    predict(model, encoder, positions, opp, keys) -> pred_logits Float[B, P]    the prediction head over the opponent's
                           options (the look-ahead's opp_model "predict"), without a gradient
    fixed_positions(n, seed) -> Batch5     n fixed, distinct real positions (each with more than one legal option)
    fixed_arrays(n, seed) -> [arrays]      the same positions before collation (decoded wire blocks with .n, .kind)
    weights_sha256(model_or_state) -> hex  over every tensor's name, dtype, shape and bytes
    schema_stamp() -> {"schema_version", "dictionary_sha256", "description_sha256"}
    play_encoder()         the encoder the league's games use (Frames5: reads the workers' Rust frames)
    bridge_options(purpose="evaluation")   BridgeServer keyword arguments for the league's games: the workers' Rust
                           encoder (open sheets, the purpose given: evaluation never hides names) and the facts
    play_device()          where the league's evaluation games run the model ("mps" when the Mac's GPU is there)

Fixed positions: one pool per process, sampled once from POOL_GAMES games of Phase 4's position tool (node engine/tools/
positions4.js sample, seed POOL_SEED, open sheets) and encoded by the Rust encoder (vespasian.model5.checks_a.sample),
so every process gets the same positions; fixed_positions(n, seed) picks n of the pool's decisions with more than one
option by a seeded draw (random.Random(seed).sample), in the drawn order.

The schema version names Phase 4's input layout: "phase4-schema<SCHEMA_VERSION>:<first 12 hex digits of the schema's
sha256>:wire<WIRE_VERSION>", so a change to the encoder's schema or wire format makes every stored version refuse to
load, except the stamps in encoder.schema.OPEN_COMPATIBLE, whose models play open sheets only (model.open_only, set by
versions.load_version; False on every model built here). The description-table checksum is the sha256 of data/desc-vectors.sha256 (it lists the checksums of both
desc-vectors.npy and desc-vectors.json); the dictionary's is the committed checksum in data/dictionary.json.sha256.
"""
from __future__ import annotations

import functools
import hashlib
import random
from pathlib import Path

import torch

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
KIND = "full5"
POOL_SEED = 60410
POOL_GAMES = 5

_KEYS = {"kind", "width", "layers", "predict", "win_bins"}


def standard_config() -> dict:
    from vespasian.model5.net import DEFAULT_ARCH

    return {"kind": KIND, "width": int(DEFAULT_ARCH["width"]), "layers": int(DEFAULT_ARCH["layers"])}


def tiny_config() -> dict:
    return {"kind": KIND, "width": 32, "layers": 1}


def golden_config() -> dict:
    return {**tiny_config(), "predict": False}


def _check_config(config: dict) -> dict:
    cfg = dict(config)
    if cfg.get("kind") != KIND:
        raise ValueError(f"model configuration of kind {cfg.get('kind')!r}; this build's model is {KIND!r}")
    for k in ("width", "layers"):
        if isinstance(cfg.get(k), bool) or not isinstance(cfg.get(k), int) or cfg[k] <= 0:
            raise ValueError(f"model configuration needs a positive integer {k!r}, got {cfg.get(k)!r}")
    if "win_bins" in cfg and (isinstance(cfg["win_bins"], bool) or not isinstance(cfg["win_bins"], int) or cfg["win_bins"] < 2):
        raise ValueError(f"'win_bins' is a whole number of bins, at least 2, or left out, got {cfg['win_bins']!r}")
    if "predict" in cfg and cfg["predict"] is not False:
        raise ValueError(f"'predict' is only ever False (a model without the prediction head), got {cfg['predict']!r}")
    extra = set(cfg) - _KEYS
    if extra:
        raise ValueError(f"unknown model configuration keys {sorted(extra)}")
    return cfg


def arch_of(config: dict) -> dict:
    cfg = _check_config(config)
    return {k: cfg[k] for k in ("width", "layers", "win_bins") if k in cfg}


def build(config: dict, seed: int):
    """Fresh weights from the seed alone (CPU, eval mode). The global random-number state is restored after."""
    from vespasian.model5.net import make_model5

    cfg = _check_config(config)
    with torch.random.fork_rng(devices=[]):
        m = make_model5(int(seed), arch_of(cfg), any_size=True)
        if cfg.get("predict") is False:
            m = m.drop_prediction_head()
    m._league_config = cfg
    m.open_only = False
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


def to_device(positions, device):
    """A Batch5 on `device`; its decision keys (batch["_keys"], read by 5.12's counter) are carried over as they are."""
    from vespasian.model5.batch import Batch5

    dev = torch.device(device)
    return Batch5({k: (v.to(dev) if torch.is_tensor(v) else v) for k, v in positions.items()})


def forward(model, positions):
    out = model(to_device(positions, _device_of(model)), predict=False)
    return out.logits, out.value


def predict(model, encoder, positions, opp, keys):
    batch = encoder.collate(positions, opp=opp)
    batch["_keys"] = keys
    with torch.no_grad():
        return model(to_device(batch, _device_of(model)), predict=True).pred_logits


@functools.lru_cache(maxsize=1)
def _pool() -> tuple:
    from vespasian.model5.checks_a import sample

    rows = sample(POOL_GAMES, POOL_SEED)
    return tuple(r["arrays"] for r in rows if int(r["n"]) > 1)


def fixed_arrays(n: int, seed: int) -> list:
    pool = _pool()
    n = int(n)
    if not 0 < n <= len(pool):
        raise ValueError(f"fixed positions: {n} asked, the pool holds {len(pool)} (1 to {len(pool)})")
    return [pool[i] for i in random.Random(int(seed)).sample(range(len(pool)), n)]


def fixed_positions(n: int, seed: int):
    """n fixed, distinct real positions as one Batch5 (collate5's padding: few distinct shapes)."""
    from vespasian.model5.batch import collate5

    return collate5(fixed_arrays(n, seed))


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


def schema_stamp() -> dict:
    from vespasian.encoder import schema
    from vespasian.rsenc import wire

    exp = wire.expected()
    dic = (DATA / "dictionary.json.sha256").read_text().split()[0]
    desc = hashlib.sha256((DATA / "desc-vectors.sha256").read_bytes()).hexdigest()
    return {"schema_version": f"phase4-schema{schema.SCHEMA_VERSION}:{exp['schema_sha256'][:12]}:"
                              f"wire{exp['wire_version']}",
            "dictionary_sha256": dic, "description_sha256": desc}


def play_encoder():
    from vespasian.model5.frames import Frames5

    return Frames5()


def facts_option() -> dict:
    """The workers' facts, as Phase 5's runs use them: production mode once Phase 3's manifest exists. For development
    only, VESPASIAN_CALC_VERIFY=1 asks for verify mode, so a build that is not approved yet can be tried (docs/v2-plan.md,
    1.12); ops/run.check_settings refuses a real run while the variable is set."""
    from vespasian.calc import mode

    return mode.facts_option(ROOT / "calc" / "manifest.json")


def bridge_options(purpose: str = "evaluation") -> dict:
    from vespasian.model5.frames import Frames5

    return {"encoder": Frames5.server_option("open", purpose), "facts": facts_option()}


def play_device() -> str:
    return "mps" if torch.backends.mps.is_available() else "cpu"


__all__ = ["KIND", "tiny_config", "standard_config", "golden_config", "arch_of", "build", "config_of", "forward",
           "fixed_positions", "fixed_arrays", "weights_sha256", "schema_stamp", "play_encoder", "bridge_options",
           "facts_option", "play_device"]
