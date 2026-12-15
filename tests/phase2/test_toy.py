"""The toy game with a known best strategy, run through the same trainer (check 2.2g).

Toy game (vespasian/train/toy.py), fixed before any code exists (decisions.md, "Phase 2 trimmed-sampling
boundary and toy budget"): an episode has 3 rounds. Each round shows a target pair (a, b) of different
symbols 0-3 and, for each slot, one blocked symbol (never the target); the legal joint options are the
pairs (x, y) with x != y and neither blocked (the target pair is always legal). A round is won when
(x, y) == (a, b). The episode's result is the only reward: win 1 if 2 or 3 rounds were won, draw 0.5 if 1,
loss 0 if none. An opponent picks a symbol uniformly each round; it is the prediction label, so the
prediction head is trained too. Best possible score: 1.0 (always play the target pair).

Contract:
  ToyGame.best_score() -> 1.0 ; ToyGame.random_score(episodes, seed) -> mean score of uniform play
  train_toy(seed=0, updates=300, decisions_per_update=1536, eval_episodes=2000)
      -> {"score", "best", "ratio", "updates", "random_score"}; trains a small option-scoring model with
      vespasian.train.ppo.PPOTrainer and the attempt-1 trainer settings, then plays eval_episodes episodes
      with trimmed sampling [C4]. The environment is vectorised so the fast suite stays fast.
"""
from __future__ import annotations


def test_toy_best_score_is_known():
    from vespasian.train.toy import ToyGame

    assert ToyGame.best_score() == 1.0
    r = ToyGame.random_score(episodes=4000, seed=1)
    assert 0.0 < r < 0.5  # random play is far from the best


def test_toy_reaches_95_percent_of_best_within_budget(monkeypatch):
    """Check 2.2g: >= 95% of the best possible score within 300 PPO updates, through the same trainer."""
    import vespasian.train.ppo as ppo
    from vespasian.train.toy import train_toy

    calls = {"n": 0}
    real = ppo.PPOTrainer.update

    def counted(self, *a, **k):
        calls["n"] += 1
        return real(self, *a, **k)

    monkeypatch.setattr(ppo.PPOTrainer, "update", counted)
    r = train_toy(seed=0)
    assert r["best"] == 1.0
    assert r["updates"] <= 300 and calls["n"] == r["updates"]
    assert r["ratio"] == r["score"] / r["best"]
    assert r["ratio"] >= 0.95, r
