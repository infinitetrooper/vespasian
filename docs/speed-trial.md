# The speed trial

One command for the Mac, to run once while no training runs. It finds out whether training gets faster when the GPU and the processor share the learning work.

## What it answers

Training has two sides. One side plays games and picks moves. The other side, the learner, turns those games into a better model. In MD V2's run the learner was busy 97% of the time, and the move picking waited for it. So the learner sets the pace.

The learner spends most of its time multiplying large tables of numbers, and it does all of that on the GPU. The M1's processor also has a unit made for exactly this work, and the learner does not use it.

There is now a learner that uses both. It cuts every training step in two: the GPU works on some of the rows while the processor works on the rest, and then the two results are added up. It learns the same thing. Only the order of adding differs, so the last digits of the numbers do too.

On paper the processor could add a good part of the GPU's power. Nobody has measured it on this Mac. The processor also has to play the games and pick the moves, partly on that same unit, and the Mac has no fan, so the real gain could be small or nothing. That is what the trial measures.

## How to run it

1. Make sure no training runs: `./status.sh runs/md-v2`. The trial refuses to start beside a run, and it never stops one for you.
2. In Terminal, go to the project folder and look at the plan: `tools/speed/mac-trial.sh --dry-run`
3. Check the split learner on this Mac's GPU, which no cloud machine could do (about a minute): `.venv/bin/python -m pytest tests/phase5/test_split5.py -q`. If it fails, stop here and report it.
4. Start it: `tools/speed/mac-trial.sh`
5. Leave the Mac alone until it ends.

It takes about 75 minutes. `tools/speed/mac-trial.sh --quick` takes about 45, with shakier numbers. Both are estimates; the arms that turn out slow take longer.

The Showdown bot may go on. Keep it on for the whole trial or off for the whole trial, because it uses the same processor.

To stop early, press Ctrl-C once. The trial closes what it started, which can take a minute, and prints the table so far.

## What it does

**Part 1, the engines (2 minutes).** How fast the GPU and the processor multiply, each alone and both at once. If the processor turns out slow here, the idea cannot work.

**Part 2, the learner alone (about 20 minutes).** The real learner on real MD V2 games, from the same start, on the same data:

| Arm | Who does the learning work |
| --- | --- |
| `gpu` | The GPU, as today. It runs first and last |
| `cpu2`, `cpu4` | The processor alone, with 2 or 4 threads |
| `split50-2`, `split50-4` | Half each, the processor with 2 or 4 threads |
| `split67-4` | Two thirds on the GPU, one third on the processor with 4 threads |

**Part 3, the whole system (about 10 minutes per arm).** Games and learning together, with MD V2's own settings:

| Arm | What it is |
| --- | --- |
| A | Today's settings. It runs first and last |
| S | The best split from part 2 |
| C | The whole learner on the processor. Left out unless part 2 found it faster than the GPU |
| P | Games only, no learning: the most decisions the game side can make |

## How to read the table

Look at `decisions/s` in part 3: how many decisions per second were trained on. MD V2 made about 330.

The rules were fixed before any number was seen. S or C **wins** only if it beats both runs of A, by more than 3% and by more than the two runs of A differ from each other. If the two A runs are far apart, heat or something else on the Mac got in the way, and the trial is worth repeating.

`learner busy` and `chooser waited` show who holds up whom. P shows how much room is left: if S comes close to P, a faster learner no longer helps, and the games are the next thing to speed up.

The trial changes no setting. If S wins, you decide whether the run uses it: a `split` line in the `speed` block of `models/md-v2.json`. That line changes the run configuration's hash, so the configuration is made final again and the stopped run is moved to the new commit (merge, pull, tag, pin, as for every change to a run) before it goes on. If it does not win, the split learner and this trial are taken out again.

## What it never touches

- It never starts, stops or changes a training run. If one starts meanwhile, the trial stops itself.
- It reads the newest saved models in `runs/md-v2` and writes nothing there. Without that folder it starts from an untrained model.
- It downloads, installs and builds nothing.
- Everything it writes goes into a new folder under `.cache/speed-trial/`. At the end only `table.txt` and `summary.json` are left there.
