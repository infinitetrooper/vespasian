# The learning trial

One command for one night on the Mac. It helps you choose the settings for the next long training run.

## What it answers

V1 learned from about 8,000 decisions at a time. We call that a pile. Its learning rate fell early, and its progress went flat. One idea is that the pile was too small, so each lesson was noisy and the training rule slowed the learning down.

The trial tests that idea. It trains the same model a few times from nothing, for the same time each, with different piles. Then the results play each other.

It decides nothing. You choose the next run's settings after you read the table.

## The arms

Each arm is one training. All arms start from the same weights, with the same seed, the same teams, and V1's settings. Only this differs:

| Arm | Pile per update | KL target |
| --- | --- | --- |
| A | 8,192 (V1) | 0.015 (V1) |
| B | 32,768 | 0.015 |
| C | 32,768 | 0.03 |
| D | 65,536 | 0.015 |

The KL target says how much the model may change in one update. A higher one allows bigger steps.

One game in five is against an older copy of the same arm. A new copy is kept every 15 minutes.

## The verdict rules

After training, each arm plays 1,000 games against the simple max-damage bot. Arms B, C, and D also play 1,000 games against arm A. Every arm gets the same teams and seeds.

The verdict comes from the games against arm A. The rules were fixed before any result:

| Verdict | Rule |
| --- | --- |
| LEARNS MORE | It scores at least 53%, and its 95% interval is above 50% |
| SAME | Its 95% interval contains 50% |
| LEARNS LESS | Its 95% interval is below 50% |

If you ask for many more games, you can also see `MORE, UNDER 53%`. That is a real gain, but too small to count here.

## Steps on the Mac

1. Stop the training. The trial refuses to start while a run is live, and it never stops one for you.
2. Open Terminal, and go to the project folder: `cd ~/Developer/vespasian`
3. Look at the plan first: `tools/learn/mac-trial.sh --dry-run`
4. Start it: `tools/learn/mac-trial.sh`
5. Leave the Mac alone until it ends. Do not start a run or another trial meanwhile.

To stop it early, press Ctrl-C once and wait. It prints the table so far, and the command to go on later. That command looks like this:

`tools/learn/mac-trial.sh --resume .cache/learn-trial/DATE-TIME`

It skips every arm and every match that finished. An arm that was only half trained starts over.

## How long it takes

All four arms take about 8 and a half hours. That is an estimate, not a measurement. Most of it is 2 hours of training per arm.

| You want | Command |
| --- | --- |
| Fewer arms | `tools/learn/mac-trial.sh --arms AB` |
| Another length per arm | `tools/learn/mac-trial.sh --hours 3` |
| To see how much luck matters | `tools/learn/mac-trial.sh --arms ABA` |

## Memory

A bigger pile needs more memory. These are estimates for the whole system:

| Pile | Memory |
| --- | --- |
| 8,192 | about 7 GB |
| 32,768 | about 13 GB |
| 65,536 | about 22 GB |

The Mac has 16 GB. Arm D probably does not fit. Arms B and C are tight. An arm that does not fit is slowed down by the Mac, or it fails. Then its result says nothing about its settings. The table warns you when that happens. If an arm fails, the others still run.

## How to read the table

It is in `table.txt`, in the folder the trial names when it starts.

| Column | Meaning |
| --- | --- |
| updates | How many times the model learned from a pile |
| decisions | How many decisions it learned from |
| last lr | The learning rate at the end. V1's fell from 3.00e-04 to 3.95e-05 |
| value loss | How wrong it was about who would win. Lower is better |
| foe guess | How often it guessed the opponent's move. Higher is better |
| dec/s | Decisions per second. A much lower number means the Mac was slowed down |
| mem GB | The most memory it used |
| vs max-damage | Its score against the simple bot, with the 95% interval in brackets |
| vs arm A | Its score against V1's settings, with the 95% interval in brackets |
| verdict | The result of the rules above |

Read the verdict first. Then check the lines that start with `!`. They name anything that went wrong.

## What it cannot tell you

- Each arm trains once. Luck in one training can also move the score. The interval only covers luck in the games. `--arms ABA` trains arm A twice, and shows how far two equal arms differ.
- Two hours is short. Arm A makes about 200 updates in that time, arm B about 50, and arm D about 25. V1's learning rate settled after about 300 updates. A bigger pile may need longer before it pays off.
- A bigger pile also means more small steps inside each update, because each step still uses 512 decisions. So the trial compares whole settings. It does not prove why one is better.
