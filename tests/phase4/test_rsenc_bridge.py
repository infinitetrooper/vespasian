"""Check 4.28c: the arrays Python receives over the bridge equal Encoder4's (written before the code; design in
docs/verification/phase-4.md, "Rust encoder").

Contract (vespasian/bridge/server.py, engine/src/worker.js, vespasian/bridge/protocol.py, vespasian/rsenc/wire.py):
    BridgeServer(cfg, mode="play", ..., facts={...}, encoder={"rules": "open" | "closed", "purpose": "training" |
                 "evaluation", "echo": bool})
        play-mode workers draw teams from the Phase 4 generator, build each decision's observation (engine/src/obs4)
        and encode it in Rust (engine/src/encoder4) next to the facts; decide frames are binary ('VESB'): a small JSON
        head {t, w, g, s, q, f, kind, n, hidden} and the wire block, which the policy sees as m["enc"] (bytes).
        Names are hidden for a whole game when hidesNames(game seed, purpose) says so. With echo (tests and the
        identity run only) the head also carries gs (the game seed), obs4, opts4 and facts; without it no observation,
        option list, view, request or facts cross the bridge: Python does no encoding.
    The worker's hello frame carries encoder: {schemaSha256, schemaVersion, wireVersion, buildHash, dictionarySha256};
    the bridge refuses (EncoderMismatch, raised by wait_ready) a worker whose schema identity differs from
    vespasian.rsenc.wire.expected().
    vespasian.bridge.protocol.encode_with_block(head, block) / FrameDecoder: the same 'VESB' frames on the Python side.
    wire.decode refuses (WireError) a block of another magic, wire version, schema version, schema id or length.
"""
from __future__ import annotations

import pytest

from vespasian.config import run_config

N_DECISIONS = 60
# Fixed seeds (named so 4.0b's scan of the fast tests finds them)
SEED_OPEN_TRAINING = 42810
SEED_CLOSED_TRAINING = 42811
SEED_OPEN_EVALUATION = 42812
SEED_NO_ECHO = 42813
SEED_SCHEMA_REFUSED = 42814
SEED_FOREIGN_BLOCK = 42815


def _facts_mode():
    from vespasian.bench.throughput4 import MANIFEST

    return {"mode": "production" if MANIFEST.exists() else "verify"}


class _One:
    """Narrows the frozen bridge to one worker slot (like vespasian/bench/throughput4.py's development runs)."""

    @staticmethod
    def make(cfg, **kw):
        from vespasian.bridge.server import BridgeServer, _Slot

        srv = BridgeServer(cfg, **kw)
        srv.n_workers = 1
        srv.slots = [_Slot(0)]
        return srv


class _Collect:
    def __init__(self, keep: int):
        self.frames = []
        self.keep = keep

    def __call__(self, m: dict) -> int:
        if len(self.frames) < self.keep:
            self.frames.append(m)
        return 0


def _run(encoder_opt: dict, seed: int, keep: int = N_DECISIONS):
    pol = _Collect(keep)
    cfg = run_config(seed=seed)
    with _One.make(cfg, mode="play", policy=pol, games_per_worker=4, teams_per_worker=8, facts=_facts_mode(),
                   encoder=encoder_opt) as srv:
        srv.wait_ready(600)
        srv.go()
        assert srv.run_until(lambda: len(pol.frames) >= keep, 900), f"{len(pol.frames)} decide frames"
    return pol.frames


@pytest.mark.parametrize("rules,purpose,seed", [("open", "training", SEED_OPEN_TRAINING),
                                                ("closed", "training", SEED_CLOSED_TRAINING),
                                                ("open", "evaluation", SEED_OPEN_EVALUATION)])
def test_arrays_python_receives_equal_encoder4(rules, purpose, seed):
    from vespasian.encoder import Encoder4, names, schema
    from vespasian.rsenc import client, wire

    frames = _run({"rules": rules, "purpose": purpose, "echo": True}, seed)
    enc, sch = Encoder4(), schema.build()
    bad = []
    for m in frames:
        assert isinstance(m.get("enc"), (bytes, bytearray, memoryview)), "a decide frame without the wire block"
        assert m["hidden"] == names.hides_names(m["gs"], purpose)
        obs4 = m["obs4"]
        obs4["facts"] = m["facts"]
        py = enc.encode(obs4, m["opts4"], hide_names=m["hidden"])
        rs = wire.decode(bytes(m["enc"]))
        assert rs.hidden == m["hidden"]
        n, nh, diffs = client.compare_block(py, rs, sch, m["hidden"])  # header too: hidden flag, dropped Illusion
        if n or nh:
            bad.append((m["g"], m["q"], diffs))
    assert bad == []
    if purpose == "evaluation":
        assert not any(m["hidden"] for m in frames)


def test_without_echo_python_receives_only_the_arrays():
    from vespasian.encoder import Encoder4
    from vespasian.rsenc import wire

    frames = _run({"rules": "closed", "purpose": "training", "echo": False}, SEED_NO_ECHO, keep=20)
    shapes = Encoder4().shapes()
    for m in frames:
        for k in ("obs4", "opts4", "facts", "view", "request", "actions"):
            assert k not in m, f"{k} crossed the bridge"
        assert {"t", "w", "g", "s", "q", "kind", "n", "hidden", "enc"} <= set(m)
        rs = wire.decode(bytes(m["enc"]))
        assert {k: tuple(v.shape) for k, v in rs.items()} == {k: tuple(v) for k, v in shapes.items()}


def test_a_worker_with_another_schema_is_refused(monkeypatch):
    from vespasian.bridge import server
    from vespasian.rsenc import wire

    real = wire.expected()
    monkeypatch.setattr(wire, "expected", lambda: {**real, "schema_sha256": "0" * 64})
    cfg = run_config(seed=SEED_SCHEMA_REFUSED)
    with pytest.raises(server.EncoderMismatch):
        with _One.make(cfg, mode="play", policy=_Collect(1), games_per_worker=1, teams_per_worker=4,
                       facts=_facts_mode(), encoder={"rules": "open", "purpose": "training"}) as srv:
            srv.wait_ready(600)


def test_vesb_frames_round_trip_in_python():
    from vespasian.bridge import protocol

    block = bytes(range(256)) * 20
    head = {"t": "decide", "w": 0, "g": "0.1.1", "s": "p1", "q": 3, "kind": "move", "n": 9, "hidden": True}
    frame = protocol.encode_with_block(head, block)
    (m,) = protocol.FrameDecoder().feed(frame)
    assert bytes(m.pop("enc")) == block and m == head
    bad = bytearray(frame)
    bad[-1] ^= 1
    with pytest.raises(protocol.FrameError):
        protocol.FrameDecoder().feed(bytes(bad))


def test_decoder_refuses_a_foreign_block():
    from vespasian.rsenc import wire

    frames = _run({"rules": "open", "purpose": "training", "echo": False}, SEED_FOREIGN_BLOCK, keep=1)
    good = bytes(frames[0]["enc"])
    wire.decode(good)
    for name, bad in [("magic", b"XXXX" + good[4:]), ("wire version", good[:4] + b"\x02\x00" + good[6:]),
                      ("schema version", good[:6] + b"\x09\x00" + good[8:]),
                      ("schema id", good[:8] + bytes(8) + good[16:]), ("length", good[:-1])]:
        with pytest.raises(wire.WireError):
            wire.decode(bad)
