"""Phase 0, investigation 0.10 (throwaway measurement script, not product code): the synthetic ~5M
PyTorch model and PPO loss used in the combined-load test.

Copied from the framework benchmark's common.py and models_torch.py (read-only use of the untracked
bench/ folder; everything this script needs is in this file), unchanged except that the constants are inlined here
and only the 5M size is kept: d_model 320, 4 layers, 5 heads (docs/architecture.md, "Model and
framework settings"), 5,061,249 parameters.
"""
import torch
import torch.nn as nn
import torch.nn.functional as F

N_TOKENS = 16      # 12 Pokemon + field + fact tokens
N_FEATURES = 256   # float features per token
N_SLOTS = 2        # doubles: one action per active slot
N_ACTIONS = 64     # action logits per slot
FF_MULT = 4        # feed-forward width = 4 x d_model
SIZE_5M = dict(d_model=320, n_layers=4, n_heads=5)

CLIP_EPS = 0.2
VALUE_COEF = 0.5
ENTROPY_COEF = 0.01
LR = 3e-4


def expected_params(d_model: int, n_layers: int, n_heads: int) -> int:
    d = d_model
    per_layer = (2 * 2 * d + 3 * d * d + 3 * d + d * d + d + d * FF_MULT * d + FF_MULT * d + FF_MULT * d * d + d)
    return (N_FEATURES * d + d + N_TOKENS * d + n_layers * per_layer + 2 * d
            + d * N_SLOTS * N_ACTIONS + N_SLOTS * N_ACTIONS + d + 1)


class Block(nn.Module):
    """Pre-LayerNorm transformer encoder block: MHA + 4x GELU feed-forward."""

    def __init__(self, d: int, h: int):
        super().__init__()
        self.h = h
        self.ln1 = nn.LayerNorm(d)
        self.qkv = nn.Linear(d, 3 * d)
        self.proj = nn.Linear(d, d)
        self.ln2 = nn.LayerNorm(d)
        self.fc1 = nn.Linear(d, FF_MULT * d)
        self.fc2 = nn.Linear(FF_MULT * d, d)

    def forward(self, x):
        B, T, D = x.shape
        qkv = self.qkv(self.ln1(x)).view(B, T, 3, self.h, D // self.h)
        q, k, v = qkv.permute(2, 0, 3, 1, 4).unbind(0)
        a = F.scaled_dot_product_attention(q, k, v)
        x = x + self.proj(a.transpose(1, 2).reshape(B, T, D))
        x = x + self.fc2(F.gelu(self.fc1(self.ln2(x))))
        return x


class BattleNet(nn.Module):
    def __init__(self, d_model: int, n_layers: int, n_heads: int):
        super().__init__()
        self.inp = nn.Linear(N_FEATURES, d_model)
        self.pos = nn.Parameter(torch.randn(N_TOKENS, d_model) * 0.02)
        self.blocks = nn.ModuleList(Block(d_model, n_heads) for _ in range(n_layers))
        self.ln_f = nn.LayerNorm(d_model)
        self.policy = nn.Linear(d_model, N_SLOTS * N_ACTIONS)
        self.value = nn.Linear(d_model, 1)

    def forward(self, obs):
        x = self.inp(obs) + self.pos
        for blk in self.blocks:
            x = blk(x)
        pooled = self.ln_f(x).mean(dim=1)
        logits = self.policy(pooled).view(-1, N_SLOTS, N_ACTIONS)
        value = torch.sigmoid(self.value(pooled)).squeeze(-1)  # win probability
        return logits, value


def ppo_loss(model, obs, mask, actions, old_logp, adv, ret):
    """Clipped policy loss + value MSE - entropy bonus, with illegal-action masking."""
    logits, value = model(obs)
    logits = logits.float().masked_fill(~mask, -1e9)
    logp_all = F.log_softmax(logits, dim=-1)
    logp = logp_all.gather(-1, actions.unsqueeze(-1)).squeeze(-1).sum(-1)
    ratio = torch.exp(logp - old_logp)
    pg = -torch.minimum(ratio * adv, ratio.clamp(1 - CLIP_EPS, 1 + CLIP_EPS) * adv).mean()
    v_loss = (value.float() - ret).pow(2).mean()
    entropy = -(logp_all.exp() * logp_all).sum(-1).mean()
    return pg + VALUE_COEF * v_loss - ENTROPY_COEF * entropy


def count_params(model) -> int:
    return sum(p.numel() for p in model.parameters())
