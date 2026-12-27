# The speed trial

One command for the Mac, to run once while no training runs. It finds out what slows the learner down while games are played.

## What was found, and what this asks

Training has two sides. One side plays games and picks moves, on the processor. The other side, the learner, turns those games into a better model, on the GPU. The first trial, on 27 December 2026, measured both on this Mac, for 8,192 decisions:

| | Seconds |
| --- | --- |
| Playing them, nothing else running | 11.1 |
| Learning from them, nothing else running | 14.7 |
| Both at once, as in training | 23.6 to 25.0 |

If the two sides really worked side by side, both at once would take about 15 seconds. It takes almost as long as one after the other. So they share something, and nobody knows what yet. If we find it, training could get faster, at the very most about 1.6 times.

There are three suspects:

1. **Heat and energy.** The Mac has no fan. When the processor works hard, the chip may slow the GPU down to stay cool.
2. **The fast cores.** The processor has four fast cores and four slow ones. The learner needs one to keep the GPU fed, and the games may push it off.
3. **Memory.** The GPU and the processor read from the same memory.

That trial also tried sharing the learner's work between the GPU and the processor. It made training slower and was taken out ([decisions.md](decisions.md)).

## What each arm asks

Every arm trains for 6 minutes with MD V2's own settings, after two updates of warm-up, and changes one thing.

| Arm | What is different | What it asks |
| --- | --- | --- |
| L | Only the learner runs, on the same real games again and again | How fast is the learner alone, and does it get slower as the Mac warms up? |
| A | Nothing: today's settings. It runs before and after the others | What do we have now? |
| Q | The learner's threads go first in line for the fast cores | Is the learner losing its core? |
| U | The game workers are asked to leave the fast cores to others where possible | The same, more gently |
| B | The game workers may use only the slow cores | If the games use little energy and no fast core, is the learner fast again? |
| W | 4 game workers in place of 8, with as many games going | Do fewer workers get in the way less? |

B will probably play too slowly to be useful by itself. It is there for what it tells us.

## How to run it

This trial is on its own branch, not on main. Nothing is merged unless an arm wins.

1. Make sure no training runs: `./status.sh runs/md-v2`. The trial refuses to start beside a run, and it never stops one for you.
2. In Terminal, go to the project folder and switch to the trial's branch.
3. Look at the plan: `tools/speed/mac-trial.sh --dry-run`. This also checks that macOS accepts what Q, U and B ask of it.
4. Start it: `tools/speed/mac-trial.sh`
5. Leave the Mac alone until it ends.

It takes about 55 minutes. `tools/speed/mac-trial.sh --quick` takes about 40, with shakier numbers. Both are estimates; a slow arm takes longer.

The Showdown bot may go on. Keep it on for the whole trial or off for the whole trial, because it uses the same processor.

To stop early, press Ctrl-C once. The trial closes what it started, which can take a minute, and prints the table so far.

## How to read the table

The last part, "What it says", reads the numbers for you. Its rules were fixed before any number was seen:

- **Heat alone.** If L's last three updates take over 15% longer than its first three (the middle one of each three), heat slows the learner even with nothing else running.
- **What the games take from the learner.** This compares A with L, by the learner's own seconds per update and by the processor time it used.
  - Processor time up by more than 25%: the learner's threads ran on slower or slowed cores.
  - Processor time within 10%, but the update over 25% longer: the GPU answered later. That points to heat and energy, or memory. It can also mean that the learner stood in line for a core, because waiting uses no processor time. Q tells these apart.
  - Anything between: not settled.
- **Winning.** An arm wins only if it trains on more decisions per second than both runs of A, by more than 3% and by more than the two runs of A differ. If the two are far apart, something else got in the way, and the trial is worth repeating.
- **Learner and games, separately.** For Q, U, B and W it says how much of the lost time the learner got back, and how fast the games were played. An arm that gives back at least half of it, but plays fewer games and does not win, frees the learner and starves the games.
- **B.** If the learner is within 10% of its time alone, what the two sides share is heat and energy, or the fast cores. If not, there is more to it.

In the second table, "prio" is the priority macOS shows for the processes. For U and B the workers' number should be lower than in A. If it is not, macOS did not do what the arm asked.

The trial changes no setting. If an arm wins, making it the way training runs is a change of its own, and yours to decide. If none wins, the trial is taken out again.

## What it never touches

- It never starts, stops or changes a training run. If one starts meanwhile, the trial stops itself.
- It reads the newest saved models in `runs/md-v2` and writes nothing there. Without that folder it starts from an untrained model.
- It downloads, installs and builds nothing, and needs no password.
- Everything it writes goes into a new folder under `.cache/speed-trial/`. At the end only `table.txt` and `summary.json` are left there.
