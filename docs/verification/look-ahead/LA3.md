# LA3: the look-ahead engine

2026-12-24, cloud container, 4 shared cores. Plan: `docs/think-ahead-plan.md` 3.1, 4.2 to 4.6, 5, 7 (LA3). Status: **every identity mark holds. The speed target
(0.11 s of simulator work a decision at depth 1) is borderline, not firmly met.** Nothing is wired into the worker, the bridge or the actor yet (LA4).

## What was built

| File | What |
|---|---|
| `engine/src/lookahead/index.js` | `open({calc, encoder, evaluate, tables, hideNames, timing}) -> {run}`; `run(rootText, cfg)` gives a promise with `.abort()` |
| `engine/src/lookahead/expand.js` | Copy of a battle, one simulated turn, the position after it as rows for the model |
| `engine/src/harness/lookahead_leak.js`, `engine/tools/lookahead_leak.js` | `run-twins`, `run-inplace`, `run-plants`, `leaves`, and the plain `reference` loop |
| `engine/test/lookahead_engine.test.js` | 23 tests |

`cfg`: `{depth: 1-3, cand, value, opp_width: 3, worlds: 1, opp_model: 'seat'|'predict', max_leaves: 150, budget_ms: 0, seed}`. `value` is required: the raw
model's win chance at the root.

Rows given to `evaluate`: `{want: 'value'|'policy'|'both'|'predict', block, n, m}`; `predict` also has `{tk, opp: {block, n, tk}}`. Answers: `{v}`,
`{top: [[index, logp], ...] best first}`, or `{v, top}`. It is called once a cell and the cells of a wave are awaited together: depth + 1 round trips.

Result: `{cand, worlds: [{opp, sigma, table}], rows, steps, finished, refused, cut, skipped, ms}`. A cell not looked at is null in `table`. `cut` is null,
'max_leaves' or 'budget'. `skipped` is null, 'unsupported:<x>', 'budget', 'no-candidates' or 'aborted'. Only `ms` varies between equal runs. A failure of the
model or the engine rejects the promise.

## Results

Leak checks: `VESPASIAN_CALC_VERIFY=1 node engine/tools/lookahead_leak.js --check <name> --decisions N --seed S`.

| Check | Mark | Result |
|---|---|---|
| Twin games, complete result | 0 differences in 2,000 | 0 in 2,002 (569 pairs, deepest at turn 25, seed 301). 4,004 runs: depth 1/2/3 = 2,406/1,174/424, 0 skipped |
| Battle changed in place, complete result | 0 differences in 1,000 | 0 in 1,000, and the battle was left untouched each time (50 games, 900 past turn 1, seed 302). 2,000 runs: depth 1/2/3 = 1,166/596/238 |
| Planted leaks through the full run | all reported | All 3 reported (seed 303). True remaining spreads: twins 49 of 123, in place 60 of 60. True spreads in the opponent seat: twins 6 of 123 (not possible in place). Seed from the real generator: twins 6 of 123, in place 60 of 60 |
| Real encoder and calculator, against the reference loop | 50 positions equal | Equal: tables, rows and steps, depths 1 to 3, 1 and 2 worlds (in the tests; fake model) |
| Real model (`snap-014.pt`), against the reference loop | 200 decisions, every table equal | 0 different tables in 200 decisions on seed 901 (3,549 cells, 6,269 rows, 14 games) and 0 in 200 on seed 902 (3,564 cells, 6,942 rows, 12 games). Depth 1/2/3: 120/40/40. 0 refused, 0 skipped. Seed 902 is the final code |
| Tests | all pass | 62 of 62 in `test/lookahead_*.test.js`, 23 of them new |

Exact equality with the real model needs equal batches: both sides asked one row at a time. With 8 runs at once in shared batches the tables moved by at most
4.8e-7 at depth 1, and the opponent's options were all equal.

Extra checks:

- **`leaves`: 10 of 5,000 positions differ (seed 304), so this check reports a failure.** All 10 are in one game: the `disabled` flag on a move of my own fainted Pokémon that
  still stands in its slot (Kangaskhan with Last Resort). The cause is in LA1's `build.js`, not edited here. The legal choices are equal and no hidden information is involved.
- Exact HP for the shadow, from the sampled world: 8,046 HP lines in 1,500 decisions, none without a value; 2,876 of 2,876 last lines right. 4 of 6,030 lines had another max HP.
- The faster search for event handlers gave the same battle as Showdown's own over 900 worlds.

## Cost

CPU ms, not wall time, because the training job was not paused. One core, 100 decisions, 17.9 cells and 17.4 rows a decision, depth 1 with 6 candidates and 3 replies.

| Part | A decision | A cell |
|---|---|---|
| Build the world | 2.5 | 0.14 |
| Opponent seat | 1.4 | 0.08 |
| Copy the battle | 6.3 | 0.35 |
| Play the turn | 46.4 | 2.59 |
| Observe | 13.1 | 0.73 |
| Calculator facts | 21.8 | 1.22 |
| Encode | 14.9 | 0.83 |
| **Total** (this run; the rest is not split) | **117** | **6.6** |

Three runs of the final code: 109.5, 112.0 and 117.5 ms. Runs with another job beside them took up to 150 ms. The first working version took 130 ms and the plain reference
loop 260 ms. Depth 2 is 264 ms and depth 3 is 359 ms (60 decisions each).

Before and after, `proto/timing.js` and this engine run in turn on the same machine within minutes:

| Part, ms | Prototype | Now |
|---|---|---|
| Copy the battle | 1.18 to 1.21, after 0.8 once to write it | 0.33 |
| Copy the observer | 0.17 | 0.14 |
| Play the turn | 3.46 to 3.57 | 2.59 |

The turn itself is Showdown's code and is 40% of the cost. The next large part is the calculator.

## Deviations from the plan

- `cfg.value` was added. A finished or missing comparison needs the raw value and the engine does not ask for it again.
- `max_leaves` reserves 1 + 2(depth - 1) rows a cell before the run, so the cut does not depend on timing.
- Extra result fields: `finished`, `refused`, `cut`.
- Battles are copied in memory, not through text. `Battle.fromJSON` drops the sheet from six to four after team preview, and the copy avoids it. An unknown class in the
  battle throws, so a Showdown update cannot be half copied without notice.
- `findPokemonEventHandlers` is replaced on simulated battles only. The real battle is never touched.
- The reference loop is in the harness, not in the test file, so the tool can use it too.
- The training job was not paused for timing. CPU time was used instead.

## Decision rows for LA7

| Decision | Why |
|---|---|
| Copy battles in memory with a list of named classes | 0.33 ms against 1.2 ms, and the full sheet stays |
| Replace one Showdown method on simulated battles | 10 to 24% less turn time, same battle over 900 worlds |
| One `evaluate` call a cell, batching left to the bridge | Several runs can share a batch |

## Open

1. LA4: send `value` in the `la` frame; call `abort()` when a game ends; on rejection play as at depth 0.
2. LA4: Python must drop rows of the table that hold a null before `select.improved`.
3. LA4: the bridge must batch, because `evaluate` gets one call a cell. `predict` rows need both blocks and both token keys. `hideNames` must match the game.
4. LA4: one `open` for each calculator and bucket table. Several different tables on one calculator throw at `open`.
5. LA2.5 (real battle untouched, in the real worker) still has to be run.
6. Closed sheets are not covered with `la.run`: LA1 refuses them until beliefs exist.
7. The `disabled` flag of a fainted Pokémon in `build.js` (see `leaves`).
8. Speed at 0.11 s should be measured again on the training machine.
