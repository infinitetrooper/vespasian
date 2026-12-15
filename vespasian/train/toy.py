"""A toy game with a known best strategy, trained through the real PPO trainer (check 2.2g).

The game (fixed before any code existed; decisions.md "Phase 2 trimmed-sampling boundary and toy budget"):
an episode has 3 rounds. Each round shows a target pair (a, b) of different symbols 0-3 and, for each of the
two slots, one blocked symbol (never that slot's target). The legal joint options are the ordered pairs
(x, y) with x != y and neither blocked (so the target pair is always legal; 5-7 options a round). A round is
won when (x, y) == (a, b). The episode's result is the only reward, given at the end: win 1 if 2 or 3 rounds
were won, draw 0.5 if 1, loss 0 if none [C2]. An opponent picks a symbol uniformly each round; it is the
opponent-prediction label (4 classes), so the prediction head is trained too [C9] (it can't beat 25%: the
opponent is random). Best possible score: 1.0 (always play the target pair).

The shape mirrors the real setup in small: every joint option gets a score from what it is (its two
symbols) and the position; one win-chance output (sigmoid); a separate prediction head [A5, C6, C8, C9].
The game is vectorised over episodes so the fast suite stays fast.

    ToyGame(episodes, generator)       a batch of episodes; obs(), step(actions), labels(), result()
    ToyGame.best_score() -> 1.0
    ToyGame.random_score(episodes, seed) -> mean score of uniform play over the legal options
    train_toy(seed=0, updates=300, decisions_per_update=1536, eval_episodes=2000, device="cpu")
        -> {"score", "best", "ratio", "updates", "random_score", ...}
        Trains ToyNet with PPOTrainer.update (attempt 1's lr, entropy bonus and advantage smoothing; the batch
        is the toy budget's 1,536 decisions = 512 episodes), learner sampling from its full distribution;
        then plays eval_episodes episodes with trimmed sampling [C4] and scores them.
"""
from __future__ import annotations

import dataclasses
import time

import torch
import torch.nn.functional as F
from torch import nn

from vespasian.model.net import NetOut
from vespasian.model.sampling import choose, full_probs, mode_for
from vespasian.verify.thresholds2 import THRESHOLDS

ROUNDS = 3
SYMBOLS = 4
PAIRS = torch.tensor([(x, y) for x in range(SYMBOLS) for y in range(SYMBOLS) if x != y])  # 12 joint options
N_OPT = PAIRS.shape[0]
OPT_FEATS = F.one_hot(PAIRS, SYMBOLS).reshape(N_OPT, 2 * SYMBOLS).float()   # [12, 8]
N_FEAT = 4 * SYMBOLS + ROUNDS + (ROUNDS + 1)                                # a, b, blocked x2, round, wins


@dataclasses.dataclass
class ToyBatch:
    state: torch.Tensor   # Float[B, N_FEAT]
    mask: torch.Tensor    # Bool[B, N_OPT] legal joint options

    def __len__(self) -> int:
        return int(self.state.shape[0])

    def index(self, idx) -> "ToyBatch":
        return ToyBatch(self.state[idx], self.mask[idx])

    def to(self, device) -> "ToyBatch":
        return ToyBatch(self.state.to(device), self.mask.to(device))


class ToyGame:
    def __init__(self, episodes: int, generator: torch.Generator):
        g = generator
        E = int(episodes)
        self.E = E
        self.target = torch.randint(0, N_OPT, (E, ROUNDS), generator=g)              # index into PAIRS
        a, b = PAIRS[self.target, 0], PAIRS[self.target, 1]
        # blocked symbol per slot, uniform over the 3 symbols that aren't that slot's target
        self.block_a = (a + torch.randint(1, SYMBOLS, (E, ROUNDS), generator=g)) % SYMBOLS
        self.block_b = (b + torch.randint(1, SYMBOLS, (E, ROUNDS), generator=g)) % SYMBOLS
        self.opp = torch.randint(0, SYMBOLS, (E, ROUNDS), generator=g)              # opponent's symbol
        self.a, self.b = a, b
        self.round = 0
        self.wins = torch.zeros(E, dtype=torch.long)

    @staticmethod
    def best_score() -> float:
        return 1.0

    def legal(self) -> torch.Tensor:
        r = self.round
        x, y = PAIRS[:, 0], PAIRS[:, 1]
        return (x[None] != self.block_a[:, r, None]) & (y[None] != self.block_b[:, r, None])

    def obs(self) -> ToyBatch:
        r = self.round
        oh = lambda t, n: F.one_hot(t, n).float()
        state = torch.cat([oh(self.a[:, r], SYMBOLS), oh(self.b[:, r], SYMBOLS), oh(self.block_a[:, r], SYMBOLS),
                           oh(self.block_b[:, r], SYMBOLS), oh(torch.full((self.E,), r), ROUNDS),
                           oh(self.wins, ROUNDS + 1)], dim=-1)
        return ToyBatch(state, self.legal())

    def label(self) -> torch.Tensor:
        return self.opp[:, self.round].clone()

    def step(self, actions: torch.Tensor) -> None:
        if self.round >= ROUNDS:
            raise RuntimeError("episode over")
        if not bool(self.legal().gather(1, actions[:, None]).all()):
            raise ValueError("illegal toy action")
        self.wins += (actions == self.target[:, self.round]).long()
        self.round += 1

    def result(self) -> torch.Tensor:
        if self.round != ROUNDS:
            raise RuntimeError("episode not over")
        w = self.wins
        return torch.where(w >= 2, 1.0, torch.where(w == 1, 0.5, 0.0)).double()

    @classmethod
    def random_score(cls, episodes: int, seed: int) -> float:
        g = torch.Generator().manual_seed(int(seed))
        game = cls(episodes, g)
        for _ in range(ROUNDS):
            p = game.legal().double()
            game.step(torch.multinomial(p / p.sum(-1, keepdim=True), 1, generator=g).squeeze(-1))
        return float(game.result().mean())


class ToyNet(nn.Module):
    """A small option-scoring model: score(option) = MLP(state code + option code); value = sigmoid(MLP(state));
    prediction = linear(state code) over the opponent's 4 symbols."""

    def __init__(self, hidden: int = 128):
        super().__init__()
        self.state = nn.Sequential(nn.Linear(N_FEAT, hidden), nn.ReLU(), nn.Linear(hidden, hidden), nn.ReLU())
        self.option = nn.Linear(2 * SYMBOLS, hidden)
        self.score = nn.Sequential(nn.ReLU(), nn.Linear(hidden, hidden), nn.ReLU(), nn.Linear(hidden, 1))
        self.value_head = nn.Linear(hidden, 1)
        self.pred = nn.Linear(hidden, SYMBOLS)
        self.register_buffer("opt_feats", OPT_FEATS.clone(), persistent=False)

    def forward(self, b: ToyBatch, predict: bool = True) -> NetOut:
        h = self.state(b.state)                                         # [B, H]
        o = self.option(self.opt_feats)                                 # [N, H]
        s = self.score(h[:, None, :] + o[None]).squeeze(-1).float()     # [B, N]
        logits = s.masked_fill(~b.mask, float("-inf"))
        value = torch.sigmoid(self.value_head(h).float().squeeze(-1))
        pred = self.pred(h).float() if predict else None
        return NetOut(logits, value, pred)

    def shared_parameters(self):
        return list(self.state.parameters())


def _play(model, game: ToyGame, mode: str, g: torch.Generator, device):
    """Plays every round of `game`; returns per-round lists (batch, action, logp, value, label)."""
    rec = []
    model.eval()
    with torch.no_grad():
        for _ in range(ROUNDS):
            ob = game.obs()
            out = model(ob.to(device), predict=False)
            probs = full_probs(out.logits)
            act = choose(probs, mode, g)
            logp = F.log_softmax(out.logits.float().cpu(), -1).gather(1, act[:, None]).squeeze(1)
            rec.append((ob, act, logp, out.value.float().cpu(), game.label()))
            game.step(act)
    model.train()
    return rec


def toy_eval(model, episodes: int, seed: int, device="cpu") -> float:
    """Mean score over `episodes` episodes played with trimmed sampling (evaluation [C4])."""
    g = torch.Generator().manual_seed(int(seed))
    game = ToyGame(episodes, g)
    _play(model, game, mode_for("learner", "eval"), g, device)
    return float(game.result().mean())


def train_toy(seed: int = 0, updates: int = 300, decisions_per_update: int = 1536, eval_episodes: int = 2000,
              device="cpu", curve_every: int = 50, curve_episodes: int = 500) -> dict:
    from vespasian.selfplay.attempt import ATTEMPT_1
    from vespasian.train import ppo

    if decisions_per_update % ROUNDS:
        raise ValueError(f"decisions_per_update must be a multiple of {ROUNDS}")
    t0 = time.time()
    episodes = decisions_per_update // ROUNDS
    torch.manual_seed(int(seed))
    model = ToyNet().to(device)
    cfg = dataclasses.replace(ATTEMPT_1.ppo_config(), batch_size=decisions_per_update)
    trainer = ppo.PPOTrainer(model, cfg, device=device, seed=seed)
    g = torch.Generator().manual_seed(int(seed) + 1)
    train_mode = mode_for("learner", "train")
    assert train_mode == "train"   # the learner samples its full distribution in training [C4]
    curve, n_updates, nonfinite, last = [], 0, 0, {}
    for u in range(updates):
        game = ToyGame(episodes, g)
        rec = _play(model, game, train_mode, g, device)
        values = torch.stack([r[3] for r in rec], dim=1)                       # [E, ROUNDS]
        adv, ret = ppo.gae_rows(values.double(), game.result(), cfg.gae_lambda)
        # flatten round-major per episode: index e * ROUNDS + r
        cat = lambda k: torch.stack([r[k] for r in rec], dim=1).reshape(-1)
        state = torch.stack([r[0].state for r in rec], dim=1).reshape(-1, N_FEAT)
        mask = torch.stack([r[0].mask for r in rec], dim=1).reshape(-1, N_OPT)
        rollout = ppo.Rollout(batch=ToyBatch(state, mask), actions=cat(1), old_logp=cat(2),
                              old_value=cat(3), advantages=adv.reshape(-1).float(), returns=ret.reshape(-1).float(),
                              opp_label=cat(4))
        last = trainer.update(rollout)
        n_updates += 1
        nonfinite += last["nonfinite"]
        if curve_every and (u + 1) % curve_every == 0:
            curve.append({"update": u + 1, "train_score": float(game.result().mean()),
                          "trimmed_score": toy_eval(model, curve_episodes, seed=10_000 + u, device=device),
                          "entropy": last["entropy"], "pred_acc": last["pred_acc"]})
    score = toy_eval(model, eval_episodes, seed=int(seed) + 2, device=device)
    best = ToyGame.best_score()
    return {"score": score, "best": best, "ratio": score / best, "updates": n_updates,
            "random_score": ToyGame.random_score(eval_episodes, seed=int(seed) + 2),
            "decisions_per_update": decisions_per_update, "eval_episodes": eval_episodes,
            "nonfinite": nonfinite, "final_entropy": last.get("entropy"), "final_pred_acc": last.get("pred_acc"),
            "curve": curve, "seconds": time.time() - t0,
            "budget": dict(THRESHOLDS["2.2g"])}
