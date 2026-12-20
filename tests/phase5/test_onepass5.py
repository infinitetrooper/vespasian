"""Check 5.12, no look-ahead (decisions.md): one forward pass per decision, the action drawn from that pass alone, no
battle copied or stepped forward, no search module. Written before the code; the wrapper is reused in 6.1 and 8.4.

Contract (vespasian/model5/onepass.py, part C):
    PassCounter(model)   an nn.Module wrapper the actor uses in place of a model. Each call records one pass: the
        decision keys of its rows (batch["_keys"]: (game id, side, q) per row, set by the actor) and its policy output.
        .passes_for(key) -> how many passes included that decision; .policy_for(key) -> the logits row it gave
        (legal part only); .reset()
    one_pass_report(counter, played) -> {"decisions", "multi_option", "max_passes", "min_passes", "drawn_from_pass",
        "passed"}. played: [{"key", "n", "action", "mode"}] for every decision the actor answered. Every decision
        with n > 1 must have exactly 1 pass, and the played action must be one that vespasian.model.sampling.choose can
        give from that pass's logits in the recorded mode: the favourite for "top", inside the trimmed distribution's
        support for "trimmed", inside the full distribution's support for "train" ("drawn_from_pass" counts these).
        Decisions with n == 1 have 0 passes (forced, no model call).
    scan_for_search(roots=None, extra=()) -> [hits]   automated search of our own code (vespasian/, engine/src,
        engine/tools, calc/src, encoder/src; never node_modules, tests or docs) for a search module: tree search,
        minimax, expectimax, alpha-beta, Monte Carlo search, battle copies or forward simulation in the decision path
        (the patterns are listed in the module and in docs/verification/phase-5.md). hit = {"path", "line", "pattern"}.
  engine/tools/steps5.js (part C): reads game records (JSON lines, as the worker's end frame `record`) on stdin and
    writes {gameId, steps, copies, outcomesMatch} per record, counting Battle.prototype.makeChoices calls and battle
    copies the same way as the worker.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
import torch

ROOT = Path(__file__).resolve().parents[2]
SEED_ONEPASS = 51201


class _Toy(torch.nn.Module):
    def __init__(self):
        super().__init__()
        self.w = torch.nn.Parameter(torch.zeros(1))

    def forward(self, b, predict=False):
        x = b["x"]
        logits = x + self.w
        return SimpleNamespace(logits=logits.masked_fill(~b["opt_mask"], float("-inf")), value=torch.full(
            (x.shape[0],), 0.5), pred_logits=None)


def _batch(keys, n, seed):
    g = torch.Generator().manual_seed(seed)
    N = max(n)
    x = torch.randn(len(keys), N, generator=g)
    return {"x": x, "opt_mask": torch.arange(N)[None, :] < torch.tensor(n)[:, None], "_keys": keys}


def test_counter_counts_passes_per_decision():
    from vespasian.model.sampling import choose, full_probs
    from vespasian.model5.onepass import PassCounter, one_pass_report

    c = PassCounter(_Toy())
    keys = [("g1", "p1", 1), ("g1", "p2", 1), ("g2", "p1", 4)]
    n = [3, 5, 2]
    out = c(_batch(keys, n, SEED_ONEPASS))
    played = []
    g = torch.Generator().manual_seed(SEED_ONEPASS)
    for i, k in enumerate(keys):
        a = int(choose(full_probs(out.logits[i, : n[i]]), "trimmed", generator=g))
        played.append({"key": k, "n": n[i], "action": a, "mode": "trimmed"})
    played.append({"key": ("g3", "p1", 2), "n": 1, "action": 0, "mode": "trimmed"})
    r = one_pass_report(c, played)
    assert r["passed"] and r["decisions"] == 4 and r["multi_option"] == 3
    assert r["max_passes"] == r["min_passes"] == 1 and r["drawn_from_pass"] == 3
    assert c.passes_for(("g3", "p1", 2)) == 0


def test_a_second_pass_or_a_foreign_action_fails():
    from vespasian.model5.onepass import PassCounter, one_pass_report

    c = PassCounter(_Toy())
    keys = [("g1", "p1", 1), ("g2", "p1", 1)]
    c(_batch(keys, [3, 3], SEED_ONEPASS))
    c(_batch(keys[:1], [3], SEED_ONEPASS + 1))  # a look-ahead style second pass for g1
    logits = c.policy_for(keys[1])
    worst = int(torch.argmin(logits))
    played = [{"key": keys[0], "n": 3, "action": 0, "mode": "train"},
              {"key": keys[1], "n": 3, "action": worst, "mode": "top"}]  # not the favourite: not from the pass
    r = one_pass_report(c, played)
    assert not r["passed"] and r["max_passes"] == 2 and r["drawn_from_pass"] < 2


def test_no_search_module_in_our_code():
    from vespasian.model5.onepass import scan_for_search

    assert scan_for_search() == []


def test_the_scan_finds_a_planted_search(tmp_path):
    """Negative control: each planted pattern is found (the scan is not blind)."""
    from vespasian.model5.onepass import scan_for_search

    (tmp_path / "a.py").write_text("def mcts_search(root):\n    return root\n")
    (tmp_path / "b.js").write_text("const copy = Battle.fromJSON(battle.toJSON());\n")
    (tmp_path / "c.py").write_text("def minimax(node, depth):\n    pass\n")
    (tmp_path / "d.rs").write_text("fn expectimax(s: &State) -> f32 { 0.0 }\n")
    hits = scan_for_search(roots=[tmp_path])
    assert {Path(h["path"]).name for h in hits} == {"a.py", "b.js", "c.py", "d.rs"}


def test_replayed_games_take_the_same_number_of_engine_steps():
    """5.12b at a small count, after the merge (needs part B's worker counter and part C's steps5.js): games played
    with a model choosing take exactly as many engine steps as the same choices replayed from the record."""
    from tests.phase5.test_frames5_bridge import SEED_STEPS, _facts_mode, _one_worker, _Sched
    from vespasian.bridge.server import BridgeServer
    from vespasian.config import run_config
    from vespasian.rsenc import match_identity

    sch = _Sched(match_identity.gen_teams(6, SEED_STEPS + 1), SEED_STEPS + 1, games=2)
    srv = _one_worker(BridgeServer(run_config(seed=SEED_STEPS + 1), mode="match", batch_policy=sch, scheduler=sch,
                                   games_per_worker=1, facts=_facts_mode(), count_steps=True,
                                   encoder={"rules": "open", "purpose": "training", "echo": False}))
    with srv:
        srv.wait_ready(600)
        srv.go()
        srv.run_until(lambda: len(sch.ends) >= 2, 1800)
    stdin = "".join(json.dumps(e["record"]) + "\n" for e in sch.ends)
    r = subprocess.run(["node", str(ROOT / "engine/tools/steps5.js")], input=stdin, capture_output=True, text=True,
                       cwd=ROOT, timeout=600)
    assert r.returncode == 0, r.stderr
    rep = [json.loads(x) for x in r.stdout.splitlines() if x.strip()]
    assert len(rep) == len(sch.ends)
    for e, x in zip(sch.ends, rep):
        assert x["outcomesMatch"] and x["copies"] == 0
        assert x["steps"] == e["steps"], (e["g"], x["steps"], e["steps"])


def test_5_12a_evaluation_rounds_continue_until_the_count_is_reached():
    """Found by the 2026-12-20 hunt (5.12a failed on seeds 8317015, 8317055, 8317075 with 59, 53 and 53 evaluation
    decisions against 60): onepass_run played one fixed round of 2 * ceil(n / 20) evaluation games, about 9 to 10
    multi-option decisions a game, so the evaluation kind could end below n (formal too: 100 games for 1,000).
    phase5.eval_rounds plays rounds, each asking for the games still needed, until the count reaches n."""
    import time

    from vespasian.verify import phase5

    got, asked = [0], []

    def play(r, games):
        asked.append((r, games))
        got[0] += 9 * games

    assert phase5.eval_rounds(60, lambda: got[0], play, time.monotonic() + 60) == 2
    assert asked == [(0, 6), (1, 2)] and got[0] >= 60
    got[0], asked[:] = 0, []
    assert phase5.eval_rounds(1000, lambda: got[0], lambda r, g: got.__setitem__(0, got[0] + 11 * g),
                              time.monotonic() + 60) == 1


def test_5_12a_evaluation_rounds_stop_when_a_round_adds_nothing():
    import time

    import pytest

    from vespasian.verify import phase5

    with pytest.raises(RuntimeError, match="no evaluation decisions"):
        phase5.eval_rounds(60, lambda: 0, lambda r, g: None, time.monotonic() + 60)
