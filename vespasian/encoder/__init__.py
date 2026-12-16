"""The Phase 4 observation encoder (closed-sheet ready). STUB: track E1 builds this module.

Contract (docs/verification/phase-4.md, "Code layout"):
    Encoder4(dictionary=None, schema=None)
        .encode(obs4, opts, *, hide_names=False) -> Position4 (dict of numpy arrays, names and shapes from the schema)
        .explain(pos) -> {name: value}      names as tests/phase4/scripted.py describes them
        .shapes() -> {tensor: shape}
    shuffle_position(obs4, opts, seed) -> (obs4, opts)   team order and move order shuffled, options rewritten
    EncodeError                                          raised rather than encode anything unfaithfully
Submodules: schema (E1), schema_history (E2), board, facts, options, markers (E1), history, names (E2).
"""
