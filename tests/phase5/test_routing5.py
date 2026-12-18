"""Check 5.2b at a small count: no reply ever goes to the wrong game. Written before the code; the formal count
(1,000,000 requests, 8 workers) is `verify phase-5 --only 5.2b`.

Contract (vespasian/model5/routing.py, part C):
    ProbeModel()    a stand-in model for the actor: its "logits" for a position are a function of that position's own
        arrays only (a hash of the decision's wire block), so the action a game receives tells which position it was
        computed from. probe_action(block, n) -> the action the probe gives that block.
    RoutingAudit()  wraps the actor's reply path: for every request (decide frame) it records (game id, side, q, the
        block's hash, the action sent back); the worker echoes the action it applied with its own (g, s, q) in the end
        frame's record. audit.report(ends) -> {"requests", "replies", "wrong", "crosswired", "duplicated", "lost",
        "passed"}: wrong = a reply whose action is not probe_action of that request's block; crosswired = an action
        applied in a game other than the one asked; duplicated = a request answered twice; lost = a request never
        answered.
    run_routing(requests, workers, seed, out_dir=None) -> the report, from a real bridge with real Rust frames and the
        probe in the actor's place (games are played to their end with the probe's actions).
"""
from __future__ import annotations

SEED_ROUTE = 52201


def test_probe_action_depends_only_on_the_block(real_rows):
    from vespasian.model5.routing import probe_action

    rows = [r for r in real_rows if r["n"] > 1][:50]
    acts = [probe_action(r["block"], r["n"]) for r in rows]
    assert acts == [probe_action(r["block"], r["n"]) for r in rows]
    assert all(0 <= a < r["n"] for a, r in zip(acts, rows))
    assert len(set(acts)) > 1


def test_audit_catches_each_kind_of_mistake():
    from vespasian.model5.routing import RoutingAudit

    a = RoutingAudit()
    reqs = [(f"g{i}", "p1", 1, f"h{i}", 2) for i in range(4)]
    for g, s, q, h, n in reqs:
        a.request(g, s, q, h, n, expected=1)
    a.reply("g0", "p1", 1, 1)
    a.reply("g1", "p1", 1, 0)   # wrong action
    a.reply("g2", "p1", 1, 1)
    a.reply("g2", "p1", 1, 1)   # duplicated
    # g3 never answered: lost
    applied = {("g0", "p1", 1): ("g0", 1), ("g1", "p1", 1): ("g1", 0), ("g2", "p1", 1): ("g9", 1)}  # g2 crosswired
    r = a.report(applied)
    assert (r["requests"], r["wrong"], r["duplicated"], r["lost"], r["crosswired"]) == (4, 1, 1, 1, 1)
    assert not r["passed"]


def test_small_real_routing_run_is_clean(tmp_path):
    """2 workers (the 2-process limit), a few thousand requests."""
    from vespasian.model5.routing import run_routing

    r = run_routing(requests=3000, workers=2, seed=SEED_ROUTE, out_dir=tmp_path)
    assert r["requests"] >= 3000 and r["passed"]
    assert r["wrong"] == r["crosswired"] == r["duplicated"] == r["lost"] == 0
