# The speed trial

One command for the Mac, to run once while no training runs. It finds out which mix of game workers makes training fastest.

## What was found today

Training has two sides. One side plays games, in 8 separate programs, the game workers. The other side, the learner, turns those games into a better model, on the GPU. They get in each other's way: together they take almost as long as one after the other.

The Mac's processor has four fast cores and four slow ones. The trial of 27 December 2026 changed who may use which:

| What was tried | Decisions trained per second |
| --- | --- |
| Today's settings, first and last run | 361.2 and 362.0 |
| All 8 workers asked to leave the fast cores to others where possible | **389.4 (7.6% more)** |
| 4 workers in place of 8 | 382.6 |
| All 8 workers on the slow cores only | 164.7 |
| The learner first in line for the fast cores | no gain |

- **Heat alone is not the cause.** The learner by itself hardly slowed down as the Mac warmed up.
- **Where the workers run matters.** With all of them on the slow cores, an update took the learner 15.9 seconds, against 18.6 with today's settings and 14.9 with no games at all. But far too few games were played.

So the best setup may lie in between: some workers kept off the fast cores, some free. That is what this trial tries.

## What each arm asks

Every arm trains for 5 minutes with MD V2's own settings, after two updates of warm-up. Only the workers differ. There are always 256 games going, shared out evenly.

"Utility" means that macOS is asked to leave the fast cores to others where possible. "Background" means the slow cores only. "Free" means as today.

| Arm | Workers | What it asks |
| --- | --- | --- |
| A | 8 free: today's settings. It runs first and last | What do we have now? |
| U | 8 utility | Does today's 7.6% come back? The others are compared with it |
| V | 6 utility | Is it better still with fewer workers? |
| X | 4 background and 3 free | Can four workers fill the slow cores, while three play fast and leave a fast core to the learner? |
| Y | 4 utility and 3 free | The same, with a gentler rule for the four |
| Z | 4 background and 2 free | The same as X, with one more fast core left alone |

## How to run it

This trial is on its own branch, not on main, and runs from there. Nothing is merged unless an arm wins. Then the winner is built into training as one change.

1. Make sure no training runs: `./status.sh runs/md-v2`. The trial refuses to start beside a run, and it never stops one for you.
2. In Terminal, go to the project folder and switch to the trial's branch.
3. Look at the plan: `tools/speed/mac-trial.sh --dry-run`. This also checks that macOS accepts what the arms ask of it.
4. Start it: `tools/speed/mac-trial.sh`
5. Leave the Mac alone until it ends.

It takes about 45 minutes. `tools/speed/mac-trial.sh --quick` takes about 30, with shakier numbers. Both are estimates; a slow arm takes longer.

The Showdown bot may go on. Keep it on for the whole trial or off for the whole trial, because it uses the same processor.

To stop early, press Ctrl-C once. The trial closes what it started, which can take a minute, and prints the table so far.

## How to read the table

The last part, "What it says", reads the numbers for you. Its rules were fixed before any number was seen:

- **Winning.** An arm wins only if it trains on more decisions per second than both runs of A, by more than 3% and by more than the two runs of A differ. If the two are far apart, something else got in the way, and the trial is worth repeating.
- **The best arm.** One line names it and says how far it is above U. If it wins but is less than 3% above U, U is the simpler choice, because all its workers are treated alike.
- **Learner and games, separately.** For each arm it says how long an update took the learner and how fast the games were played. "This is all they can play this way" means that the games were the slower side. "The learner held them back" means that the learner was.

The first table has the speeds: decisions trained and played per second. The second one has the processor time per update, for the clamped workers (utility or background) and the free ones apart.

It also has the priority ("prio") that macOS shows, for the workers as clamped / free. The clamped workers' number should be lower than the free workers' number, or, for U and V, lower than the workers' number in A. If it is not, the table cannot confirm that macOS did what the arm asked; the speeds still count.

The trial changes no setting. If an arm wins, making it the way training runs is a change of its own, and yours to decide. If none wins, the trial is taken out again.

## What it never touches

- It never starts, stops or changes a training run. If one starts meanwhile, the trial stops itself.
- It reads the newest saved models in `runs/md-v2` and writes nothing there. Without that folder it starts from an untrained model.
- It downloads, installs and builds nothing, and needs no password.
- Everything it writes goes into a new folder under `.cache/speed-trial/`. At the end only `table.txt` and `summary.json` are left there.
