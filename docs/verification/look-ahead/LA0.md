# LA0: settings and the looked-ahead policy

Built: `vespasian/lookahead/settings.py` (the `look_ahead` block: defaults, limits, what each seat uses), `vespasian/lookahead/select.py` (table to policy, move and
training target) and the seam in `vespasian/models/__init__.py` (accept, check, render). `vespasian/ops/runcfg.py` needed no change: it already calls
`models.check_run_block`. Tests, written first: `tests/lookahead/test_settings.py`, `tests/lookahead/test_select.py`.

## Results (cloud machine, 2026-12-24)

| What | Result |
|---|---|
| `tests/lookahead/test_settings.py`, `test_select.py` | 31 and 22 passed |
| `tests/v2/test_models.py`, `tests/phase7/test_runcfg.py` | 89 passed, 0 failed, as before the change (none is in `baseline-failing.txt`) |
| `tests/phase5/test_onepass5.py` (the source scan of 5.12d reads the new folder) | 1 failed, the one in `baseline-failing.txt` (the calculator's build) |
| `md-v1.json` and `md-v2.json` rendered before and after the change: settings hash, configuration hash, configuration text | byte-identical |
| Modules loaded by a render without a block; by `select.py` | no `vespasian.lookahead`; numpy and no torch |

## Readings of the plan

| Point | What was built | Why |
|---|---|---|
| Keys left out | A block may name only some keys. The settings hash is over the file as written; the run configuration gets the block with every default filled in. | The run configuration then says what the run uses, even if a default changes later. |
| Layout v1 | `run_config_layout` "v1" refuses a `look_ahead` block, naming it. | That layout has no `settings` key, so the block would be dropped silently. |
| Equal averages | `best_reply` and `top` treat values within 1e-12 as equal. | The same average summed in another order can differ in the last digit, and the tie rule (the higher policy) would then not apply. |
| Equilibrium | Regret matching+ with alternating updates (the opponent answers my new mix). | With both sides updated at once, 600 rounds missed the known 4/9, 5/9 mix of a 2 x 2 table by 0.013; alternating misses it by 0.0004. |
| Training with share 0 | `settings.train` says off. | No decision would get advice. |

## Open for later packages

- **`equilibrium` with more than one world.** `average_worlds` gives one average per candidate, which fits `reweight` and `best_reply`; the equilibrium of that single
  column is just the best reply. LA4 has to choose a meaning, for example the mean of each world's equilibrium.
- **`train.depth` above 0 is accepted and has no effect until LA6 is in.** A run started before then would train without advice.
- `equilibrium` takes about 7 ms for a 6 x 3 table here.
