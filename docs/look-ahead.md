# Look-ahead: think before you move

Look-ahead is a setting. It is off unless you turn it on, and off means exactly the model as it was.

**What it does.** Without it, the model looks at the position once and picks. With it, the model takes its few best choices, plays each one out against the
opponent's few most likely answers in a simulated battle, asks itself how good each result looks, and then picks. What it cannot see (Stat Points, exact HP, Pokémon not shown yet,
and with closed sheets items, abilities and moves) is filled with likely guesses, never with the truth. The simulation is built only from what the player has been shown.

**Depth** is the number of turns played out: 0 (off), 1, 2 or 3.

**Does it help?** Yes, at depth 1: for the small test model below, and for V2 with the [best settings for play](#best-settings-for-play).

| Small test model against itself | Score | 95% interval |
|---|---|---|
| open sheets, depth 1 against no look-ahead | 69.4% | 66.7 to 72.1 |
| open sheets, depth 2 against depth 1 | 48.0% | 45.3 to 50.7: no gain |
| open sheets, depth 3 against depth 1 | 45.8% | 42.3 to 49.4: **worse** |
| open sheets, depth 1 with one answer of the opponent (`opp_width` 1) against three | 50.9% | 48.1 to 53.7: no difference seen in 500 pairs, and about twice as fast |
| closed sheets, depth 1 against no look-ahead | 57.5% | 54.3 to 60.7 |

The closed result comes from a model that was never trained on closed sheets, on a small set of teams. It says little about V2.

## Team preview

Which four to bring, and who leads, can be looked ahead too. It is off unless `preview` is above 0, and it needs open sheets.

The model takes its 6 best choices of four and the opponent's 3 most likely ones. For each pair a fresh battle is started from both sheets, with the opponent's Stat Points
guessed, and both choices are entered. With `preview` 1 the model judges the position as soon as the leads are in. With 2 or 3, one or two turns are then played on by the
model's own choices before it judges. `preview_worlds` repeats all of this with other guesses and other luck, and the results are averaged.

| V2 I8 against itself with look-ahead at depth 1, open sheets, V2's teams | Score | 95% interval |
|---|---|---|
| Stop when the leads are in (`preview` 1) | 51.5% | 48.8 to 54.2: no gain shown (500 pairs) |
| One turn played on (`preview` 2), 4 worlds | 54.2% | 50.8 to 57.6 (300 pairs) |
| Two turns played on (`preview` 3), 4 worlds | 56.8% | 53.1 to 60.6 (300 pairs) |
| The same again on new games | **53.8%** | 50.9 to 56.7 (500 pairs). The mark, set beforehand: 53% and an interval above 50% |

Measured in the cloud on 2026-12-28. Both sides look ahead at depth 1 on their turns; only side A looks ahead at team preview. Against people the gain is likely smaller, because the
model's guess of the opponent's four fits itself best.

```json
"look_ahead": {"play": {"depth": 1, "preview": 3, "preview_worlds": 4, "max_leaves": 400}}
```

With these settings one team-preview decision asks the model about 364 positions and plays 216 simulated turns. `max_leaves` must be raised to 400 for it: at 150 only one world fits.
With closed sheets the model plays its first idea at team preview, and the reason is counted as `unsupported:preview-closed`.

Looking ahead at the replacement after a faint was built and tested the same day: 48.7% (45.2 to 52.1, 300 pairs). No gain, so it was taken out again.

## Best settings for play

```json
"look_ahead": {"play": {"depth": 1, "worlds": 3, "temperature": 0.01, "opp_looks": 0.5, "opp_width": 4, "max_leaves": 400}}
```

Three changes to plain depth 1: average over 3 guesses of what is hidden, trust the simulated results more, and expect the opponent to look ahead half of the time.

| V2 I10 with it, against `depth` 1 with `worlds` 3 | Result | 95% interval |
|---|---|---|
| playing each other, open sheets | 59.9% | 58.0 to 61.7 (2,000 games) |
| playing each other, closed sheets | 56.8% | 54.0 to 59.6 (1,000 games) |
| both against five opponents that do not look ahead | 1.7 points more wins | 0.5 to 2.8 (5,000 games) |

`"preview": 3, "preview_worlds": 3` can be added with open sheets. Alone it won 2.4 points more against those five opponents (0.5 to 4.3); both together won 2.2 more (0.2 to 4.2),
so the two gains do not add up. A turn takes about 0.4 s on a cloud computer, team preview 1.6 s. The Mac and people were not tested.

**Test a new idea against opponents that do not look ahead, too.** `opp_looks` 1 won 62.5% against a copy of itself and lost 3.7 points against those opponents.
All numbers: [LA8.md](verification/look-ahead/LA8.md).

**On the Rust engine.** `"engine": "rust"` gives the same moves in 0.15 s a turn, in matches between models. The Showdown bot ignores it and simulates on Showdown. Two sides
that both use it in one match must play with the same team data.

## Two ways to use it

| | `play` | `train` |
|---|---|---|
| What | the model plays the move it found by looking ahead | the model plays as always; on some decisions it is also told what looking ahead would have chosen |
| Where | the Showdown bot, and the `compare` command | training runs |
| Does it help | yes, with the small model | **no gain found.** 49.8% over 2,000 games against the same training without it ([test](verification/look-ahead/training-test.md)) |

Gate checks, yardsticks, ratings and the V1 against V2 benchmark never look ahead, whatever the settings say. "V2 beats V1" stays a statement about the plain models. Every result file says at
which depth each side played.

## Settings

An optional block in `models/<name>.json`. Leave out what you do not want to change.

```json
"look_ahead": {"play": {"depth": 1}, "train": {"depth": 0}}
```

| Setting | Default | Allowed | Meaning |
|---|---|---|---|
| `depth` | 0 | 0 to 3 | turns played out |
| `my_width` | 6 | 2 to 12 | how many of my choices are tried |
| `opp_width` | 3 (train: 1) | 1 to 6 | how many answers of the opponent |
| `worlds` | 1 | 1 to 4 | how many different guesses about what is hidden |
| `temperature` | 0.03 (train: 0.2) | 0.005 to 1 | lower trusts the simulated results more, higher trusts the model's first idea more |
| `skip_top_prob` | 1.0 | 0.5 to 1 | no look-ahead when the first idea is already this sure; 1.0 never skips |
| `max_leaves` | 150 | 1 to 400 | most positions judged for one decision |
| `rule` (play) | `reweight` | `reweight`, `best_reply`, `equilibrium` | how the results become a move |
| `opp_looks` (play) | 0.0 | 0 to 1 | how much of the opponent is assumed to look ahead at my likely move too, instead of playing its first idea; not for `equilibrium` |
| `opp_model` (play) | `seat` | `seat`, `predict` | who guesses the opponent's answers: the model in the opponent's seat, or its prediction |
| `budget_ms` (play) | 0 | 0 to 60000 | time limit; 0 is none. The bot uses 5000 when this is 0, and takes at most 30000 |
| `preview` (play) | 0 | 0 to 3 | look-ahead at team preview, with open sheets: 0 is off; 1 stops when the leads are in; 2 and 3 play one or two turns on |
| `preview_worlds` (play) | 0 | 0 to 16 | how many different guesses at team preview; 0 takes `worlds` |
| `engine` (play) | `js` | `js`, `rust` | where the simulated turns run: Showdown, or our Rust engine, with the same results in less time. For `rust`, build it once: `.venv/bin/python -m vespasian.rsbattles.build` |
| `share` (train) | 0.05 | 0 to 1 | part of the turn decisions that get advice |
| `weight` (train) | 0.3 | 0 to 10 | how strongly the advice pulls |

## Commands

Run them from the project folder. `V1.pt` and `V2.pt` stand for version files such as `runs/final/versions/VN.pt`. Choose a new seed for each question and a new `--out` folder.

```sh
# the same model with look-ahead against without
.venv/bin/python -m vespasian.league.compare --a V1.pt --b V1.pt --look-ahead-a depth=1 --pairs 500 --seed 1001 --out runs/look/v1-d1

# V2 on its own teams, once with each kind of sheets
.venv/bin/python -m vespasian.league.compare --a V2.pt --b V2.pt --settings-a models/md-v2.json --settings-b models/md-v2.json \
  --look-ahead-a depth=1 --look-ahead-b depth=0 --rules closed --teams pack --pairs 500 --seed 1002 --out runs/look/v2-d1-closed

# the Showdown bot
.venv/bin/python showdown-live start --look-ahead

# the Showdown bot, also looking ahead at team preview (open sheets)
.venv/bin/python showdown-live start --open --look-ahead depth=1,preview=3,preview_worlds=4,max_leaves=400

# the Showdown bot with the best settings for play (add preview=3,preview_worlds=3 with --open)
.venv/bin/python showdown-live start --look-ahead depth=1,worlds=3,temperature=0.01,opp_looks=0.5,opp_width=4,max_leaves=400
```

- `--rules` is `open` or `closed`. Closed sheets with look-ahead need `--settings-a` and `--settings-b`, and a model that guesses what is hidden (V2, not V1).
- What you type after `--look-ahead-a` goes over the block in that side's settings file. `depth=0` turns it off.
- Training: put a `train` block into the model's settings file before `launch --finalize`. Nothing else changes.

## What to try on the Mac, in this order

1. V1: the Showdown bot with look-ahead on. Steps and rule: [look-ahead-bot.md](look-ahead-bot.md).
2. V2: the second command with `--rules open` and with `--rules closed`. Then V2 at depth 0 against V1 at the chosen depth, for interest only.

## What it costs

Measured on a cloud computer with a small model, one game at a time. The full model will be slower, and the Mac's numbers are not known.

| Setting | Open sheets, average | Slowest tenth from | Closed sheets, average | Slowest tenth from |
|---|---|---|---|---|
| depth 1, `opp_width` 1 | 0.08 s | 0.11 s | 0.08 s | 0.10 s |
| depth 1 | 0.18 s | 0.23 s | 0.18 s | 0.24 s |
| depth 2 | 0.33 s | 0.49 s | 0.40 s | 0.54 s |
| depth 3 | 0.47 s | 0.72 s | 0.55 s | 0.79 s |

- Training with 5% advice ran 1.3 times slower there, with 25% it ran 2.8 times slower. On the Mac the graphics chip does the learning, so 5% may cost less. Not measured.
- With depth 0 nothing of this is loaded and nothing is slower.

## When it does not look ahead

Some positions cannot be rebuilt safely, for example with an Illusion user on a team, a transformed Pokémon, Future Sight on its way, or stats mixed by Power Split. Then the model plays its first idea, as at depth 0,
and the reason is counted in the result. On the small test pack the test model looked ahead on 85% of its closed decisions, and most of the rest had an Illusion user. V2's real pack must be counted.

The design is in [think-ahead-plan.md](think-ahead-plan.md), the checks are in [verification/look-ahead](verification/look-ahead/final.md).
