# LA6b: does advice in training make the raw network stronger? (second loop)

2026-12-24, cloud container, 4 cores shared with another builder. Stand-in model (944k parameters, top-25 pool, open sheets), all runs from
the 105-minute snapshot of the stand-in run, same seed, 3 workers, batch 4,096. Plan: `docs/think-ahead-plan.md` 3.7 and 9 (rule T). Status:
**no. At an equal number of updates the advised network is as strong as the unadvised one, and at equal time it is behind.** The mode stays
off by default. Three of its defaults change (below); nothing else in the product changes.

## Offline: 273 positions, each looked ahead 21 times

| What | Result |
|---|---|
| Noise of one world: SD of a candidate's win chance between two look-aheads | 0.098; 0.067 once the part common to all candidates is taken off. True spread between the 6 candidates: 0.093 |
| Worth of the default target (temperature 0.03, one world), scored on 8 worlds it did not see | +0.042 in win chance a decision (95% +0.033 to +0.051). The target's own numbers say +0.073: 43% of that is luck |
| Two targets of the same position name the same favourite | 71% of pairs |
| More worlds | 2 worlds +0.045, 4 worlds +0.048: 15% more for 4 times the cost |
| Higher temperature | A smaller step of the same quality (signal to noise 1.15 to 1.25 at every temperature) |
| A gate on the target's own gain | Keeps the lucky ones; signal to noise does not improve |
| `opp_width` 1 instead of 3 | +0.040 against +0.042 (paired difference -0.0013, 95% -0.0026 to 0.0000) for a third of the simulated turns |
| `my_width` 4 instead of 6 | Loses 22% (-0.009, 95% -0.014 to -0.005) |
| By the policy's own ranking, mean probability of the favourite | Policy 0.636; default target 0.512; target at temperature 0.2: 0.628 |
| Looked-ahead value under the policy as a predictor of the game's result | Brier 0.143 (one world) and 0.136 (8 worlds) against 0.154 for the value output (8 worlds: better by 0.018, 95% 0.003 to 0.033). Under the target or the best candidate it is biased upwards (mean 0.62 and 0.64, results 0.535) |

## Training: 48 updates (196,608 decisions) from the same start, share 0.25, compared raw (depth 0), team-swapped pairs, seed 52611

| Arm | Against | Pairs | Score (95%) |
|---|---|---|---|
| Control, 48 updates | start snapshot | 1,000 | 53.1% (51.2 to 54.9) |
| Second control, 48 updates | first control | 1,000 | 51.2% (49.3 to 53.1) |
| Temperature 0.03, weight 0.1, `opp_width` 1, stopped at 24 updates | control at 24 | 300 | 51.3% (47.8 to 54.9) |
| Temperature 0.2, weight 0.3, `opp_width` 1, 48 updates | first control | 1,000 | 49.8% (47.9 to 51.7) |
| the same | second control | 1,000 | 51.0% (49.0 to 52.9) |
| the same at 24 updates (about equal time: it is about 2 times slower) | first and second control at 48 | 1,000 each | 48.2% (46.2 to 50.2) and 48.6% (46.7 to 50.5) |

On 1,565 fresh positions (4-world targets): temperature 0.03 left the policy's looked-ahead value where it started (-0.0004, the control
gained +0.0012 in the same 24 updates) and raised its entropy from 1.14 to 1.52 (control 1.02). Temperature 0.2 gained +0.0034 in 48 updates
against the controls' +0.0022 and +0.0024 (difference not clear of 0: +0.0012, 95% -0.0003 to +0.0027; the whole target is worth 0.058) and
raised entropy to 1.31 (controls 1.03 and 0.93).

## Decision rows

| Decision | Why |
|---|---|
| `look_ahead.train.opp_width` default 1 | 97% of the advice's worth for a third of the simulated turns |
| `look_ahead.train.temperature` default 0.2 and `weight` 0.3 | 0.03 takes probability off the favourite wherever one look-ahead likes another option; the network cannot tell those positions apart and only gets softer. 0.2 with weight 0.3 has the same size of gradient, softens half as much and is the only one of the two whose policy moved towards better looked-ahead values |
| `look_ahead.train.depth` stays 0 | No strength at equal updates, a loss at equal time |
| More worlds, a gate, a baseline: not built | They fail offline |

## Open

1. A long run (rule T) was not made. What it would need is in the loop's report: about 300 updates an arm and two seeds.
2. Not built: opponent seats that look ahead (sound for PPO: the opponent is part of the environment; needs the look-ahead mode per seat in
   `Driver`), and the looked-ahead value as a second value target (policy-weighted only).
3. Play settings are untouched. `opp_width` 1 in play was not tested.
