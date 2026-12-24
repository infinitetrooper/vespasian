# LA6: look-ahead in training (advice mode)

2026-12-24, cloud container, 4 cores shared with another builder's tests. Plan: `docs/think-ahead-plan.md` 3.7, 4, 7 (LA6), 9 (rule T). Status: **it works from the
model settings file to the updates, and depth 0 is bit-equal to the commit before. One of LA6.4's marks fails: the extra loss rises over the run instead of falling**
(explained below). Nothing here shows that advice makes a model stronger. The mode stays off by default.

## What was built

| File | What |
|---|---|
| `vespasian/lookahead/advice.py` | Which decisions (`picked`), the targets of games under way, counts, `look-ahead.jsonl` |
| `vespasian/lookahead/driver.py` | Counts, "favourite differs" and gain for each target |
| `vespasian/model5/pack.py`, `layout.py` | Optional targets in a ring record; a record without any has today's bytes |
| `vespasian/train/ppo.py`, `ppo5.py` | The extra loss in both trainers |
| `vespasian/selfplay/actor.py`, `learner.py` | `TrainProgram(advice=)`; targets to the rollout; `la_*` in `metrics.jsonl` |
| `vespasian/league/trainer5.py`, `vespasian/ops/run.py` | `settings.look_ahead.train` to `Trainer5(look_ahead=)`; `loop.py` needed no change |
| `vespasian/selfplay/run5.py` | `cfg5["look_ahead"]`, for experiments |

To use it, in `models/<name>.json`: `"look_ahead": {"train": {"depth": 1}}` (0 to 3; `share` 0.05 and the rest have defaults. Since LA6b.md: `weight` 0.3, `temperature` 0.2 and `opp_width` 1; the measurements
below were made with 0.1, 0.03 and 3).

## Results

| Check | Mark | Result |
|---|---|---|
| Depth 0 identity against commit 15c285a, without a block and with both depths 0 | every hash equal | Equal: 100 ring records, 220 evaluation games, all frames of a 20-game session, weights and every statistic after two updates with the reference trainer and with the fast one (switches on, off, and flat Adam). 0 look-ahead modules loaded. The old commit gives the same hashes twice |
| The acting path with share 0.2 | same policy, mode and random state | Same mode, random state and moves in all 49 draws. The policy agrees to 2e-6, not to the bit: advice rows share the passes (LA4, open 3) |
| Loss by hand; rows without a target | exactly 0 | Met, gradient too. An update with no targets is bit-equal, statistics included |
| `pack5` / `unpack5` with and without targets, old records | round trip | Met. Bad targets are refused |
| LA6.4: no crash, no not-a-number | 0 | 0 crashes, 0 non-finite in 67 updates (and 53 of the quiet runs) |
| LA6.4: share of turn decisions | within 1 point | 4.94% for 5% (3,663 of 74,125); 24.87% for 25% (9,597 of 38,596) |
| LA6.4: the extra loss falls over the run | falls | **Fails.** Share 0.05: 0.26 in the first quarter, 0.65 in the last. Share 0.25: also rising |
| Games that end before their advice | nothing lost, no stall | 13,260 look-aheads in the two runs, 0 lost. With a worker killed: its games are dropped, the rest finish, no target is left behind |
| Settings file to `ops.run`, tiny model, 2 checks with a stop and a resume | runs | Runs; targets in all 4 updates |

**Why the loss rises.** The target is made anew at every decision from the present policy and the present value output. A fresh model gives every option about the same win
chance, so the target is close to the policy. As the values learn, the options come apart and the target moves away faster than 5% of the rows can pull. The mark
would hold for fixed targets. What can be said: within an update the second pass has a lower loss than the first (28 of 30 updates), and on fixed records with a target
in every turn row, 8 updates bring targets of positions never trained on closer (0.764 to 0.717; without the extra loss 0.779).

## Slowdown

944k model, 3 workers of 48 games, batch 4,096, model and learner on the CPU, one run after another.

**Quiet machine** (other jobs under 0.2 cores; 0.6 in the first run's beginning), 6 minutes each, starting from snapshot 17:

| Run | Decisions/s | Against depth 0 | Updates | Seconds an update |
|---|---|---|---|---|
| Depth 0, first and last | 198 and 202 | 1 | 17 and 17 | 18.2 and 18.7 |
| Depth 1, share 0.05 | 155 | 1.3 times slower | 13 | 20.9 |
| Depth 1, share 0.25 | 71 | 2.8 times slower | 6 | 17.5 |

**LA6.4's runs**, 20 minutes each from a fresh model, **all three contended** by the other builder's tests:

| Run | Decisions/s | Against depth 0 | Updates | Other jobs used |
|---|---|---|---|---|
| Depth 0 | 128.5 | 1 | 37 | 1.6 cores |
| Depth 1, share 0.05 | 71.4 | 1.8 times slower | 20 | 1.4 cores |
| Depth 1, share 0.25 | 35.6 | 3.6 times slower | 10 | 1.6 cores |

- The plan expects no slowdown at 5% on the M1. This cannot confirm it: here the learner competes with the simulators for the same 4 cores. On the Mac the learner is
  on the GPU. Step 6 of the Mac list decides.
- The learner had almost no idle time left at share 0.05 on the quiet machine: the simulators had become the limit.
- A look-ahead's answer took 13 s on average at share 0.05 and 21 s at 0.25 (quiet; 30 and 54 s contended), almost all of it waiting. Games are not held up, but a
  finished game keeps its place until its last advice is in.
- At the end of LA6.4's 20 minutes the runs scored 29%, 13% and 7% against the max-damage bot (100 games each). The advised runs had trained on far fewer decisions, so
  this says what the lost speed costs here and nothing about advice at equal training.

## Is the loss right?

Yes in form, with a much smaller weight than the plan's 1.0. The measurements use 2,048 real decisions of self-play for each snapshot (`analyse.py`, scratch).

- **KL direction.** KL(target || policy) is right. Its gradient on a candidate's logit is policy minus target: bounded, and not vanishing where the policy gives
  a good option almost nothing. The other direction would. The price: where targets of similar positions disagree, the policy spreads out. That is visible: one update
  at weight 1, share 0.25 raises the entropy on unseen positions from 1.00 to 1.15 (snapshot 17), though the targets themselves are sharper than the policy.
- **Options outside the candidates.** Their logits get a gradient of exactly 0. Their probabilities can still shift a little, through the shared softmax and the shared
  layers.
- **The target is a sound step.** policy x exp(value / temperature) is the best policy that pays temperature x KL for leaving the old one. With equal values it is the
  acting policy, so there is no pull towards anything new, only a small hold on where the policy was.
- **Noise in the values flattens.** Averaged over luck, noise does not cancel in the exponent. With truly equal options, noise of 0.04 in win chance and temperature
  0.03, a 90/10 policy has a mean target of 80/20 (simulated). More worlds or a higher temperature would lessen it. Not tried.
- **Entropy bonus.** I expected the two to fight. They add up: both spread the policy. It shows even at weight 0.1: in the
  quiet runs from snapshot 17 the entropy rose from 1.00 to 1.16 over 13 updates at share 0.05, and stayed at 0.92 to 0.96 without advice. **This is my main doubt about
  the mode.** A softer policy costs little in games played with trimmed sampling, but it changes what is trained. If the A/B fails, a higher `worlds` or a lower entropy bonus is
  the first thing to try.
- **Learning rate.** The rule reads `approx_kl`. Taken over all rows it would count the pull that is wanted. It is now taken over the rows without a target
  (with more than half the rows advised: over all). The pull still reaches those rows through the shared layers, and there the rule should react. All three figures are logged.
- **Gradient clipping.** This is the strongest reason for a small weight. The clip is on the whole gradient at 0.5. For snapshot 17 at share 0.05 the norm is 0.84
  without advice, 1.0 at weight 0.1 and 4.1 at weight 1. At weight 1 the clip then cuts PPO's own part to about an eighth, against 0.6 without advice.
- **Few rows.** Averaging over each minibatch's own advised rows, as the plan says, makes a row count more where it has few companions. The sum is divided by the update's mean
  number of advised rows a minibatch instead, and by no less than 1% of the minibatch, so a handful of rows cannot carry the full weight.

Share of the shared layers' gradient, first minibatch:

| Weight | Snapshot 2, share 0.05 | Snapshot 2, 0.25 | Snapshot 17, 0.05 | Snapshot 17, 0.25 |
|---|---|---|---|---|
| 0.1 | 27% | 19% | 38% | 18% |
| 0.3 | 53% | 41% | 65% | 40% |
| 1 | 79% | 70% | 86% | 69% |
| 3 | 92% | 88% | 95% | 87% |

**Default weight: 0.1.** At 1 the extra loss drowns PPO: for snapshot 2 at share 0.05 one update takes `approx_kl` of the unadvised rows from 0.007 to 0.044 (target
0.015) and PPO's own loss from -0.007 to +0.031. At 0.1 both stay where they were. The choice rests on the gradient, not on strength.

**A small share memorises.** 8 updates on the same records with share 0.05 (71 targets) take those targets from 0.61 to 0.22 and leave unseen ones no closer than no
advice does. Real training sees each row twice, so this is a warning and not a result.

Two more facts for the A/B. The direction of the extra gradient against PPO's changes with the model: cosine +0.8 at the start, -0.3 at snapshot 2, +0.3 at snapshot 17. And the
favourite of the target differs from the policy's in 32% (snapshot 17) to 63% (share 0.05 run) of look-aheads, with a mean looked-ahead gain of about 0.06 in win chance in both.

## What is logged

- `metrics.jsonl`, each update: `la_rows`, `la_loss` (pass 1), `la_loss_second`, `la_differs` (against the present policy), `la_grad_share` (every 10 updates),
  `la_approx_kl_all`, `la_approx_kl_advised`. The league's losses carry them too.
- `look-ahead.jsonl` (beside `metrics.jsonl`), each minute: turns, picked, looked, skipped by reason, lost, differs, gain, rows, time (mean and 90th percentile), errors.
  Counts are of the session, not of the whole run after a resume.

## Deviations from the plan

- Default `weight` 0.1 instead of 1.0, and the normalisation above.
- The choice of decisions hashes the battle's seed instead of the game id: the actor's ids start again after every pause.
- `ppo5.py`, `run5.py` and `settings.py` were not on the package's list.
- LA6.4 ran the 944k stand-in, not the tiny model, so that the speed can be compared with the plan's other figures.

## The A/B with the small model

`/home/user/ta/la6/train_la.py` (scratch): the plan's stand-in run with `--depth`, `--share`, `--weight`, `--init SNAPSHOT`. Both runs, one after the other, 3 hours each:

    for d in 0 1; do VESPASIAN_CALC_VERIFY=1 OMP_NUM_THREADS=1 /home/user/venv/bin/python /home/user/ta/la6/train_la.py \
      /home/user/ta/la6/ab-d$d --hours 3 --depth $d --share 0.05; done

## Regression

Run on a copy of commit 15c285a with this package's Python files, because the engine was being changed in the shared tree. Not the whole suite: 28 test files that touch the
changed code, and `tests/phase2`, in two runs (three files in both): 703 passes, 2 skipped, 4 failed: 2 in `test_integration7.py`, both in
`baseline-failing.txt`, and one each in `test_w0.py` and `test_w0b.py`, which fail the same way on the commit before (they name files the bot's move took away). The advice tests
(38) were run again in the shared tree with the engine as it is now: all pass.

## Decision rows for LA7

| Decision | Why |
|---|---|
| Advice weight 0.1 | At 1 the extra loss is 70 to 86% of the gradient and the clip starves PPO |
| `approx_kl` over the rows without a target | The learning-rate rule should not react to a pull that is wanted |
| Every advised row of an update weighs the same | A minibatch with few targets would shout |

## Open

1. **The full pool skips many decisions.** In the settings-file run (tiny pack, random play) 46% of the picked decisions could not be looked ahead in the first session and 32% in
   the second, more than half of them for Illusion. The top-25 pool has none. Real pools must be measured before a long run: a skipped decision is not replaced.
2. Depths 2 and 3 were run in tests (depth 3) but not timed in training.
3. The Mac's GPU was not tried.
4. `temperature`, `worlds` and the weight were not tuned for training.
