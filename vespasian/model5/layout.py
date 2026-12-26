"""The Phase 5 data contract (committed with the plan; every build part reads it, none edits it alone).

docs/verification/phase-5.md, "Code layout" and "The Rust-frame path", explains each name. In short:

A Phase 5 batch (vespasian.model5.batch.Batch5) is a dict of torch tensors, batch dimension first:
  - every tensor of the Phase 4 schema (vespasian/encoder/schema.json), exactly as vespasian.rsenc.wire.decode gives it
    (PHASE4_TENSORS below; masks included), possibly trimmed to fewer padded rows (ROW_BUCKETS);
  - the legal list: N_LEGAL "n" Long[B] (the decide frame's n) and OPT_MASK "opt_mask" Bool[B, N] (i < n_b);
  - the opponent-prediction arrays [C9], in the *learner's* token space (OPP_TENSORS), present only in training
    batches; at acting time they are absent and the model never reads them.

Legal index i of a decision (the index Python answers, the trace's `a`) is row i of `joint` at a turn and row i of
`preview_opt` at team preview (LEGAL_ROWS). The Phase 4 encoder writes option rows in the order of the worker's legal
list (options4(legal) maps legal.actions one to one), so n == joint_mask.sum() at a turn and n == preview_mask.sum() at
team preview (check 5.1i).

The opponent's decide frame of the same round is in the opponent's own token space. The worker's decide head carries
TOKEN_KEYS ("tk"): 12 strings, the key of each token in the deciding player's order ("own:<base species id>" for tokens
0-5, "opp:<base species id>" for 6-11, "" for an empty token). Mapping the opponent's token "own:X" to the learner's
"opp:X" (and "opp:Y" to "own:Y") puts the opponent's options in the learner's token space (vespasian.model5.opp).

Ring records (vespasian.model5.pack) carry RING_VERSION. With look-ahead in training (docs/think-ahead-plan.md 3.7) some
steps also carry a target, (option indices, probabilities); a record without any is byte for byte what it was before
targets existed. In a batch the targets are Long[B, LA_WIDTH] (-1 past the last option) and Float[B, LA_WIDTH].
"""
from __future__ import annotations

# The Phase 4 encoder's tensors, by name (vespasian/encoder/schema.json, schema version 1 at Phase 4's end).
PHASE4_TENSORS = (
    "fact_cat", "fact_mask", "fact_num", "field_cat", "field_num",
    "hist_act_cat", "hist_act_num", "hist_field_num", "hist_mon_cat", "hist_mon_num", "hist_turn_cat",
    "hist_turn_num", "joint", "joint_mask", "mon_cat", "mon_num", "move_cat", "move_mask", "move_num",
    "preview_mask", "preview_opt", "sopt_cat", "sopt_mask", "sopt_num",
)

N_LEGAL = "n"
OPT_MASK = "opt_mask"
LEGAL_ROWS = {"turn": ("joint", "joint_mask"), "preview": ("preview_opt", "preview_mask")}

# Opponent-prediction arrays [C9], learner's token space. Shapes per position (P = padded opponent options):
#   o_sopt_cat  Long[2, 26, 9]   the opponent's slot options, columns as sopt_cat; actor / target / switch_in are
#                                learner token references (0 none, t + 1); fact_link1/2 are 0 (the opponent's fact rows
#                                are not the learner's); move, move_vec, kind, target_code unchanged
#   o_sopt_num  Float[2, 26, 1]  as sopt_num (mega)
#   o_sopt_mask Bool[2, 26]
#   o_joint     Long[P, 2]       as joint (indices into o_sopt per field slot)
#   o_preview_opt Long[P, 4]     as preview_opt, learner token references of the opponent's Pokémon (7-12)
#   o_n         Long[]           the opponent's legal count (0 = no label: forced, a bot side, or no frame)
#   o_opt_mask  Bool[P]          i < o_n
OPP_TENSORS = ("o_sopt_cat", "o_sopt_num", "o_sopt_mask", "o_joint", "o_preview_opt", "o_n", "o_opt_mask")

# The decide head's token keys (added to match-mode encoder frames by engine/src/worker.js in Phase 5).
TOKEN_KEYS = "tk"
N_TOKENS = 12

# sopt_cat columns that hold token references and fact links (schema order).
SOPT_TOKEN_COLUMNS = ("actor", "target", "switch_in")
SOPT_FACT_COLUMNS = ("fact_link1", "fact_link2")

# Padding buckets (rows), so torch.compile and the MPS kernels see few distinct shapes. A padded row is masked out.
ROW_BUCKETS = {"legal": 64, "facts": 32, "opp_legal": 64}

RING_VERSION = 5
LA_WIDTH = 12          # options a look-ahead's target can name (the largest look_ahead.train.my_width)

__all__ = ["PHASE4_TENSORS", "N_LEGAL", "OPT_MASK", "LEGAL_ROWS", "OPP_TENSORS", "TOKEN_KEYS", "N_TOKENS",
           "SOPT_TOKEN_COLUMNS", "SOPT_FACT_COLUMNS", "ROW_BUCKETS", "RING_VERSION",
           "LA_WIDTH"]
