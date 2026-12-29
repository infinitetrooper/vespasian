# The step trial

It tests two ideas for getting MD V2 past its plateau. Run it once V2 has stopped. It takes about 3 hours, which is a guess from V2's speed.

## What it tests

Every game has luck in it. Late in a run, V2 may be reacting to that luck more than to what it did right or wrong. The trial takes two copies of V2's newest save, trains each one a little further, and plays them against that save:

| Copy | What changes | Setting |
| --- | --- | --- |
| **A: the save** | Nothing, and it is not trained further | KL target 0.015, entropy bonus 0.01, 8,192 decisions per update |
| **B: smaller steps** | It may change less per update, and tries fewer random moves | KL target 0.005, entropy bonus 0.003 |
| **C: more games per step** | It looks at twice as many games before each correction | 16,384 decisions per update, 1,024 per optimizer step (was 512) |

The learning rate stays adaptive in both copies. Each learns from 1.8 million decisions, about 1.5 hours.

A is not trained because V2 will already have shown what today's settings give: it stops after 20 self-tests, about 4,000 updates, without a new best. Another 216 updates of the same would change next to nothing.

C needs both of its numbers. An update is made of 32 small steps. With only a bigger update there would be 64 steps, each as noisy as before. With both, there are still 32 steps, and each one averages twice as many decisions.

## How it is judged

B and C each play 2,000 games against A.

| Verdict | Rule |
| --- | --- |
| **BETTER** | At least 53%, and the 95% interval is above 50% |
| **WORSE** | The 95% interval is below 50% |
| **SAME** | Anything else |

B plays before C trains, so the first answer comes after about 1.5 hours.

## Run it on the Mac

V2 must be stopped. The Showdown bot may stay on.

```sh
.venv/bin/python -m vespasian.bench.step_trial runs/md-v2 --dry-run
.venv/bin/python -m vespasian.bench.step_trial runs/md-v2
```

- It only reads `runs/md-v2`. Everything it writes is in `.cache/step-trial`.
- To stop it, press Ctrl-C. The same command goes on from the last save, at most about 20 minutes back.
- It refuses to start while a training run is on, and stops if one starts.
- The result is in `.cache/step-trial/table.txt`.

When the table has been saved somewhere else, clean up with `rm -r .cache/step-trial`. If a copy won and you want to train on from it, keep its `save.pt` first.

## What it cannot tell you

- Each copy trains once. The interval covers luck in the games, not luck in the training.
- An hour and a half is short. A change that pays off more slowly would read as SAME. `--decisions 3538944` gives each copy twice as long.
- If V2 is stopped by hand while it is still getting better, some of a win could be plain extra training.
- B changes two things at once, so a win does not say which one did it.
- The learning rate moves only when the change per update is over twice or under half the target. So B may settle anywhere from 0.0025 to 0.010, not exactly at 0.005. The table shows where it ended.

## Afterwards

If B or C wins, its settings go into the model's settings file. If C loses, `accumulate` comes out of the code again. The trial itself is removed either way.
