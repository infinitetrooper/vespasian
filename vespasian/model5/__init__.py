"""Phase 5: the full model and its data path (docs/verification/phase-5.md, "Code layout").

Committed with the plan: this docstring and layout.py (the data contract). The modules below are written by the build
parts; until then importing them fails, which is what the tests written first show.

    layout.py   the data contract: tensor names, the legal-index rule, the opponent arrays, token keys (plan)
    batch.py    Batch5 and collate5: Phase 4 arrays -> padded torch batch with opt_mask; index/to (part A)
    net.py      FullNet (policy, value, opponent prediction) and make_model5 (part A)
    opp.py      opponent-prediction arrays [C9] from the opponent's Rust frame, in the learner's tokens (part B)
    pack.py     ring records for Rust-frame trajectories: pack5 / unpack5 (part B)
    frames.py   Frames5: the actor's arrays encoder for Phase 5 (decode, keys, opp_part, collate, pack) (part B)
    onepass.py  5.12's one-forward-pass monitor (reused by 6.1 and 8.4) and the no-search scan (part C)
    routing.py  5.2b's probe model and checker (part C)
"""
