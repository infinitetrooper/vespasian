# The test on a copy of V1: what was checked

2026-12-25, cloud container (4 cores, no GPU). The tool: `vespasian/bench/look_ahead_trial.py`. How to use it, and its rules: [look-ahead-mac-test.md](../../look-ahead-mac-test.md).
The rules were reviewed and simulated (20,000 trials a cell) before the tool was built. The checks below were run by another model than the one that built it.

| Check | Result |
|---|---|
| Preparing the second folder while a tiny pinned "V1" trains, launched from main's commit 7cd681c | works, 43 s; the test itself refuses until that run is stopped |
| The whole test in `--smoke` sizes | runs to its end, 6 minutes |
| Ctrl-C and `kill -9` in the middle of training | finished steps are kept; after `kill -9` it refuses and prints a line that ends what is left |
| `--hours 2`, then `--hours 4` | only the new blocks and matches run |
| V1's folder after all runs | 6,537 entries, 0 differences in size, time and checksum |
| Training goes on from block to block | update counts chain, optimiser steps add up, the learning rate carries over, both copies trained 79.7 s and 78.9 s |
| Known answer, learning: a trained model against an untrained one | 97.5%, LEARNS MORE; swapped 3.0%, LEARNS LESS |
| Known answer, playing: the 944k stand-in model, for which depth 1 scored 69.4% (66.7 to 72.1) before | 64.0% (59.7 to 68.3) after 200 pairs, stopped early as WORTH IT |

Not checked: anything on a Mac or its GPU, V1's real weights, and how long the matches take there.
