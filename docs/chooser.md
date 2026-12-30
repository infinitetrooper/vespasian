# The move chooser on the processor

`chooser/` is the model's forward pass for choosing moves, written by hand in Rust for one processor core. With it the GPU is free
to learn. **It is off by default**: MD V2 does not use it, and nothing is chosen for MD V3.

| Setting in `models/<name>.json`, beside `"actor_device": "cpu"` | What it does |
| --- | --- |
| `"speed": {"actor": {"rust": true}}` | The whole pass in Rust, in full precision: PyTorch's answers up to rounding |
| `"speed": {"actor": {"rust": true, "half": true}}` | The four transformer layers, and the feed-forwards for moves, options, and team preview, in half precision. Close to the same answers. The user's yes for real runs is tentative (below) |

Build it with `python -m vespasian.rschooser.build`. It needs Rust and clang, and downloads nothing. Build it again after
any change in `chooser/`: an old library is used as it is.

**Half precision in a real run.** The user said a tentative yes on 31 December 2026, for choosing moves only; the final word comes
after V3's full training. A real run uses it only when its settings file has `"half": true`. To turn it back, take that out: the
pass is then in full precision, and nothing else changes. Learning stays in full precision in a real run.

## Where the time goes

- The matrix products run on the M1's matrix unit: through Apple's Accelerate in full precision, and by its own instructions in
  half precision (`chooser/src/half.c`). Apple does not document those instructions, and an M4 or later does not have them.
- It reads the encoder's blocks directly. PyTorch's path first turns them into tensors.
- 64 positions go through together, and 320 of their tokens at a time in the half-precision layers, so the numbers stay in the
  processor's cache.
- A model with `skip_empty` (off by default) shows its layers only the live tokens: about 15 of 20 on MD V2's real choices.

**A change to the model goes into both** `vespasian/model5/net.py` and `chooser/src/`. The library refuses weights it does not
know, and the tests compare the two.

## Same answers?

Against PyTorch in full precision, on real choices of MD V2 I11:

| 8,192 choices | Full precision | Half precision |
| --- | --- | --- |
| Largest difference in a score | 0.00006 | 0.18 |
| Largest difference in a win chance | 0.000002 | 0.003 |
| Chance that moves to other options, on average | not measured | 0.21% |
| Choices whose favourite changes | not measured | 0.3% |
| KL, average | not measured | 0.00003 |
| KL, largest | 0.0000000006 | 0.0009 |

PyTorch's own half precision is about ten times closer (KL 0.000002 on 512 choices), because it adds up each product in full precision. The matrix
unit adds up in half.

## Speed on the user's M1 (30 December 2026)

Seconds to choose the moves of 1,000 games on one core. The learner learned from half of the decisions (`ppo.keep` 0.5) in half
precision on the GPU. The busy cores ran V2's damage calculator, not V3's game
maker. Half precision was timed before the feed-forwards for moves, options, and team preview moved to it.

| Beside it | PyTorch | Rust | Rust, half precision | The learner on the GPU |
| --- | --- | --- | --- | --- |
| Nothing | 9.9 | 4.6 | 2.6, 2.7 | |
| The learner | | | 3.2 | 5.0 |
| The learner and 1 busy core | | 8.3 | 4.2, 4.4 | 5.4 |
| The learner and 2 busy cores | | 10.7 | 5.5, 5.8 | 5.7 |

With the GPU doing both beside 2 busy cores, it needs 9.5. A busy GPU slows everything on the processor, the busy cores included: two
calculators took 7.0 alone, 7.9 beside the chooser, and 15 to 16 beside the learner and the chooser.

Tried and not kept: a higher priority for the choosing thread (no gain), a second thread (2.2 instead of 2.6, for a whole core), and
sharing the choices between GPU and processor (the GPU then needs 6.9 with a quarter of them, 8.7 with half).

## Tests

`tests/phase5/test_chooser5.py`: the same answers for turns, previews, and any batch size; new weights are noticed; whole self-play
games replayed with the same moves; half precision within its marks; a model with `skip_empty`, from 12 to 20 tokens (and fewer) mixed in one batch. Away from a Mac, plain C stands in for the matrix unit, so a
change of `half.c` also needs the tests run on the Mac.
