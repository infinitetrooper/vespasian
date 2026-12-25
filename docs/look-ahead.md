# Look-ahead: think before you move

Look-ahead is a setting. It is off unless you turn it on, and off means exactly the model as it was.

**What it does.** Without it, the model looks at the position once and picks. With it, the model takes its few best choices, plays each one out against the
opponent's few most likely answers in a simulated battle, asks itself how good each result looks, and then picks. What it cannot see (Stat Points, exact HP, Pokémon not shown yet,
and with closed sheets items, abilities and moves) is filled with likely guesses, never with the truth. The simulation is built only from what the player has been shown.

**Depth** is the number of turns played out: 0 (off), 1, 2 or 3.

**Does it help?** For a small test model, yes, at depth 1. For V1 or V2 nobody knows yet. The Mac list below decides.

| Small test model against itself | Score | 95% interval |
|---|---|---|
| open sheets, depth 1 against no look-ahead | 69.4% | 66.7 to 72.1 |
| open sheets, depth 2 against depth 1 | 48.0% | 45.3 to 50.7: no gain |
| open sheets, depth 3 against depth 1 | 45.8% | 42.3 to 49.4: **worse** |
| open sheets, depth 1 with one answer of the opponent (`opp_width` 1) against three | 50.9% | 48.1 to 53.7: no difference seen in 500 pairs, and about twice as fast |
| closed sheets, depth 1 against no look-ahead | 57.5% | 54.3 to 60.7 |

The closed result comes from a model that was never trained on closed sheets, on a small set of teams. It says little about V2.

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
| `opp_model` (play) | `seat` | `seat`, `predict` | who guesses the opponent's answers: the model in the opponent's seat, or its prediction |
| `budget_ms` (play) | 0 | 0 to 60000 | time limit; 0 is none. The bot uses 5000 when this is 0, and takes at most 30000 |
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
.venv/bin/python showdown-live start --look-ahead 1
```

- `--rules` is `open` or `closed`. Closed sheets with look-ahead need `--settings-a` and `--settings-b`, and a model that guesses what is hidden (V2, not V1).
- What you type after `--look-ahead-a` goes over the block in that side's settings file. `depth=0` turns it off.
- Training: put a `train` block into the model's settings file before `launch --finalize`. Nothing else changes.

## What to try on the Mac, in this order

1. V1 at depth 1 against V1 at depth 0, 500 pairs (first command). **Worth using only with at least 55% and the lower end of the interval above 50%.** If it fails, stop here and leave it off.
2. If it passes: `--look-ahead-a depth=1,opp_width=1` against `--look-ahead-b depth=1`, 500 pairs. If the interval still holds 50%, use `opp_width` 1: it takes about half the time.
3. Time per move: the first command with `--pairs 20 --in-flight 1` and the setting you chose, plugged in, and again after 30 minutes of load. If the slowest tenth takes more than 2 seconds, leave it off or use
   `opp_width` 1.
4. Depth 2 only if you are curious: `--look-ahead-a depth=2` against `--look-ahead-b depth=1`. The small model gained nothing from it. Use it only if the lower end is above 50%. Skip depth 3 unless depth 2 wins:
   it was the slowest and scored worse than depth 1.
5. Play five games against the bot by hand at the setting you chose.
6. When V2 exists: the second command with `--rules open` and with `--rules closed`. Then V2 at depth 0 against V1 at the chosen depth, for interest only.
7. A 30-minute training trial with `"train": {"depth": 1}` and one without. Compare decisions per second and heat.
8. Only if you want training with advice judged: two runs of at least 12 hours from the same seed, with and without, then their last versions against each other at depth 0. Same 55% rule.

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
