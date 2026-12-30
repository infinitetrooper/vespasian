# Scoring trial models

One command gives every trial model of MD V3 the same scores, so that settings tried in different runs can be compared. It needs no GPU, and
the length of everything is set in games. Nothing here trains.

```
python -m vespasian.score run TRIAL --panel PANEL --out OUT                      # scores.md, scores.json
python -m vespasian.score compare OUT --plus a/final,b/final --minus c/final,d/final     # one setting on against off
```

Build the add-ons first: `tools/v2/cloud_env.sh`, then `python -m vespasian.rsbattles.build`. A stopped command goes on where it was when it
is started again.

## What a trial leaves

A folder for each run:

| File | What |
| --- | --- |
| `final.pt` | The model, from `versions.save_version` |
| `part25.pt`, `part50.pt`, ... | The model part of the way (any name that starts with `part`) |
| `done.json` | Anything the trial wants to keep, copied into the scores. `past_opponents`, a list of `weights_sha256`: a member of the panel that is in it is left out for the whole trial |

## The scores

**Rating.** The model plays every member of a fixed panel, on MD V2's held-out teams, half of the games with closed sheets. Each pair of teams is
played twice, with the teams swapped, and every model gets the same teams and dice. The members' strengths come once from their games against
each other and stay fixed. The rating is the one number that explains the model's points against them, on V2's own scale (I10 = 948). The table
also shows the points against each member beside what the rating expects.

**Against each other.** Every two final models play too, and those games alone give a second rating (their mean is 0). It doesn't lean on the
V2 family: if a setting looks good in one and not in the other, don't trust either.

**Guessing the opponent.** In every round in which the opponent chose too:
- how often the likeliest guess was its choice, for the whole turn and for each Pokémon that had more than one option;
- how far the guess is from a perfect reader's: its loss less that of someone who knows the member's own chances. This is the fairest
  number in the panel games, because it doesn't depend on how predictable the opponent was.

**Judge.** The squared miss of the win estimate (0 is perfect, 0.25 a coin flip):
- `Judge's miss less the reference's`: I10 judges the very same positions of the model's own games. Below 0 is better than I10;
- `Judge error without luck`: on 794 positions of I10's games that were each finished 16 times with fresh dice;
- `Said less won`: how much too hopeful it is.

**Fixed.** The guess and the judge again, on positions of I2's and I10's games that are the same for every model. All models differ by their
answers alone here, but a model that plays unlike V2 is a little worse off. Look at both.

**Max-damage.** Shown on its own. V2 beat it 59% of the time after 0.1M games and 75% after 5M, so it says little, but a trained model far below
that has a fault.

## Ranges

The brackets are 95% ranges from luck in the games. They don't hold luck in training: the same settings with another seed give another model.
`compare` shows both: the range from the games, and the range from how far the models on each side lie apart, which holds both kinds of luck
(and the other settings of a crossed trial). A difference is only shown when it is larger than the second.

## The panel

A folder with the members' files, `panel.json`, and what is made from them:

```
python -m vespasian.score panel --panel PANEL --out OUT                          # strengths.json
python -m vespasian.score positions I10.pt I10 --seed 7 --panel PANEL            # positions-I10-*.npz
```

`finished.npz` was made once with the method of 30 December 2026 (a patched copy of the old Node engine that replays a game to a turn and draws
new dice). The positions hold input rows, so a new input layout needs new ones, and the command says so.
