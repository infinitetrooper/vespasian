"""The Python side of the Rust encoder (decisions.md, "Phase 4 encoder in Rust, inside the game workers"; design in
docs/verification/phase-4.md, "Rust encoder"; check 4.28).

The encoder runs in Rust inside each Node game worker (encoder/, loaded by engine/src/encoder4) and Python receives
finished arrays. vespasian/encoder (Encoder4) stays unchanged as the answer key.

    wire     decode(block) -> the arrays (a dict of numpy arrays, Encoder4's names, dtypes and shapes); expected()
             -> the schema identity a worker's encoder must report (product code; interface only until built)
    client   test machinery: runs positions through the Rust path (engine/tools/encoder_rs.js) and compares the
             arrays with Encoder4's
    peer     test machinery: the Python half of engine/tools/encoder_identity.js (check 4.28a)
"""
