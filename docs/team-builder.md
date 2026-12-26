# Team builder

## What it does

The team builder makes Regulation M-D teams. It is code, not a trained model. The player model is the judge.

1. It makes random legal teams from every legal Pokémon, item, ability, and move that the judge can fully account for (see below).
2. It asks the judge how likely each team is to beat other teams. This uses the team preview only, so no game is played.
3. It gives every team an Elo rating.
4. It keeps the best teams, makes small changes to them, and repeats.
5. It plays real games between the best 100 teams. The judge plays both sides.
6. It simulates thousands of tournaments shaped like the World Championships.
7. It writes a report and the 100 teams in Showdown's export format.

Teams that differ only in stat points or nature count as one team. Only the best of them stays.

## What is left out, and why

The judge reads a list of damage facts that a calculator works out. Some things leave holes in that list just by being on a team. The judge then plays partly blind, and the search finds that blind spot instead of a good team. V8's first search did exactly that: all of its top 100 teams had Zoroark-Hisui and Pidgeot.

So the builder never uses these:

| Kind | Left out |
|---|---|
| Pokémon | Every one with no row in the usage statistics (186 of 289 today), and Aegislash |
| Abilities | Illusion, Stance Change, Cloud Nine, Opportunist, and Trace |
| Items | Focus Band, Metronome, Mirror Herb, and Alakazite (Mega Alakazam has Trace) |
| Moves | Crush Grip, Dragon Energy, Electro Ball, Endeavor, Eruption, Fickle Beam, Final Gambit, Fissure, Flail, Guard Split, Guillotine, Gyro Ball, Hard Press, Horn Drill, Power Split, Reflect Type, Reversal, Round, Sheer Cold, Shell Side Arm, Speed Swap, Super Fang, and Water Spout |

The Pokémon come back by themselves when `data/stats-table.json.gz` has a row for them. A team also holds at most two Mega Stones, and Leek and Light Ball go only to Pokémon they work for.

The rest is `LEFT_OUT` in `vespasian/teambuilder/universe.py`, and a test checks the part that matters from the first turn on against the calculator, one legal thing at a time. `--uncounted` on `screen`, `search`, and `all` turns the rule off.

Rare moments inside a game can still leave a fact out, in under 1% of cases.

## Before you start

- Wait until the training run is finished, or stop it. These steps use every core and the GPU.
- Plug the Mac in and keep the lid open.
- Run everything from the project folder.

## The commands for V1, in order

**1. Choose the judge.** The training run keeps its versions in `runs/final/versions`. This prints the number of the best one:

```
.venv/bin/python -c "import json; print(json.load(open('runs/final/league.json'))['best'])"
```

Put that number in place of `N`, and give the run a name:

```
JUDGE=runs/final/versions/VN.pt
RUN=runs/teambuilder/v1
```

Keep the same terminal window open. If you open a new one, type these two lines again.

**2. Check that V1 loads and measure the speed.** This takes about 5 to 10 minutes.

```
.venv/bin/python -m vespasian.teambuilder verify --only C11,C12,C13,C17 --judge $JUDGE
```

Each line should say PASS. See "Known problems" for C13. The last line shows how many pairs and games the Mac does in a second.

**3. Check that the preview estimate can be trusted.**

```
.venv/bin/python -m vespasian.teambuilder calibrate --judge $JUDGE --out $RUN --shuffle-spread
```

This plays about 15,600 real games. It prints a verdict for two groups. `random` is teams of any Pokémon. `pool` is teams of the 100 Pokémon V1 trained on.

| Verdict for `random` | What to do in steps 4 and 5 |
|---|---|
| PASS | Use the commands as they are. |
| WEAK | Add `--finalists 600 --top 200` to step 5. |
| FAIL | Add `--matchups games` to steps 4 and 5. This is slower, but it does not need the preview estimate. |

If `random` fails and `pool` passes, you can also add `--pool judge` to steps 4 and 5. Then the teams use only V1's 100 Pokémon, and `pool` is the verdict that counts.

**4. Do a short trial.** It should finish without an error. In the last line, `new_against_old` should be above 0.55.

```
.venv/bin/python -m vespasian.teambuilder search --judge $JUDGE --run runs/teambuilder/v1-trial --generations 5
```

**5. Do the full run.**

```
.venv/bin/python -m vespasian.teambuilder all --judge $JUDGE --run $RUN --final-shuffles 1
```

The model gives the same estimate whatever the order of a team is. So one shuffle is enough. Step 3 prints this under "Team order". If it names more than 1 there, leave `--final-shuffles 1` out and add `--shuffles` with that number.

**6. Check the judge on the teams it chose, and write the report again.**

```
.venv/bin/python -m vespasian.teambuilder calibrate --judge $JUDGE --out $RUN --strata "" --finalists-of $RUN
.venv/bin/python -m vespasian.teambuilder games --run $RUN
.venv/bin/python -m vespasian.teambuilder tournament --run $RUN
.venv/bin/python -m vespasian.teambuilder report --run $RUN
```

The `games` command does not play its games again. It only uses the new verdict.

**7. Read the results.**

- `runs/teambuilder/v1/report.md` is the report. Read "Verdicts first" before anything else.
- `runs/teambuilder/v1/teams/` holds one file for each team, and `all-teams.txt` with all of them.
- Paste one team into the teambuilder of your local Showdown. It should be valid for `[Gen 9 Champions] VGC 2026 Reg M-D`.

## Going wide

To look at millions of teams, screen first, then run a few separate searches from different parts of the screen, and one more from their survivors:

```
python -m vespasian.teambuilder screen --judge V1.pt --run runs/teambuilder/screen
python -m vespasian.teambuilder search --judge V1.pt --run runs/teambuilder/a --seed 1 --start runs/teambuilder/screen/top.jsonl --part 0/2 \
    --survivors 800 --children 1200 --trialled 8000 --per-six 20
python -m vespasian.teambuilder search --judge V1.pt --run runs/teambuilder/b --seed 2 --start runs/teambuilder/screen/top.jsonl --part 1/2 \
    --survivors 800 --children 1200 --trialled 8000 --per-six 20
python -m vespasian.teambuilder search --judge V1.pt --run runs/teambuilder/final --seed 3 --start runs/teambuilder/a,runs/teambuilder/b
```

Then improve the best teams with real games. This helped V8's teams more than anything before it. It took about an hour in the cloud:

```
python -m vespasian.teambuilder finalists --run runs/teambuilder/final
python -m vespasian.teambuilder search --judge V1.pt --run runs/teambuilder/real --seed 4 --matchups games \
    --start runs/teambuilder/final/final/top.jsonl --survivors 80 --children 80 --trialled 240 --trial 4 --immigrants 0 \
    --opponents 10 --per-six 8 --generations 12
```

Then `finalists`, `games`, `tournament` and `report` on the last run as above. If separate searches end at the same teams, that is a good sign. `--slow` judges every matchup from scratch.

## If it stops

Run the same command again with `--resume`. A finished generation is never lost, and finished games are not played again.

If the search was already done, you can also go on with the single steps, in this order: `finalists`, `games`, `tournament`, and `report`. Each one needs only `--run $RUN`.

To search longer, use `--resume --generations 60`.

## Settings you may want to change

| Setting | What it does |
|---|---|
| `--dedup items` | Teams that differ only in items also count as one team. `moves` and `six` are tighter still. |
| `--pool judge` | Uses only the Pokémon the judge trained on. |
| `--generations 60` | Searches longer. The default is 40. |
| `--field-size 256` | Changes the size of the simulated tournaments. The default is 512. |
| `--seed 2` | Gives a different run. The same seed gives the same run. |

To see the final teams with tighter merging, you do not need a new search. Run `finalists --run $RUN --dedup six`, and then `games`, `tournament`, and `report` again.

## V2

**Making the teams that V2 trains with** is in the [V2 runbook](v2-runbook.md), steps 3 to 5. It uses two things that V1's commands above do not:

- `--settings models/md-v2.json` on `search` and `pack`: every value comes from the `builder` part of that file. The search then also keeps the best 8 teams of each of the 289 forms. Each
  form gets 32 new teams in every generation. They meet 4 opponents, and the best 8 of them are rated in full. The 8 kept teams of a form must differ in at least two of the other Pokémon. Without this a form that is never in a top team would be missing.
  At most 4 of the global best teams may have the same six Pokémon. All of this is off unless the settings or a flag asks for it.
- `pack --run $RUN --out data/packs/NAME`: writes the teams that the search kept, changed copies and random legal teams into one checked file, a tenth of them held out. It prints how varied each
  group is and refuses a pack that is too narrow, or in which one core of Pokémon is everywhere. The odds are made from it with `python -m vespasian.odds build`.

**Rating teams with V2 as the judge:** use the commands of this page with V2's file and a new run name. Add `--judge-settings models/md-v2.json` to `calibrate`, `search`, `verify` and `all`, because
V2 reads other inputs than V1, and `--judge-pool all` to `calibrate`, `search` and `all`, because it trained on every Pokémon. `--judge-sheets closed` rates the teams with hidden sheets.

## Things to keep in mind

- Elo compares a team only with the other finalists. It says nothing about teams outside this field.
- V1 trained on 100 Pokémon. The report shows how many Pokémon of each team it never trained on.
- The judge plays both sides. A team that is strong only in V1's hands will look strong here.
- The top 100 may be mostly one set of six Pokémon with small changes. The "Variety" part of the report shows this.
- The simulated tournaments use only the final teams, in equal numbers. A real field is different.

## Known problems

None at the moment. Two faults that stopped about 4 of every 1,000 games between random teams were fixed for V2: the engine misread Reflect Type, and it lost count of how many turns a Reflect
had left. Check C13 must now pass with 0 `unplayable` games.
