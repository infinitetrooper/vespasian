# Look-ahead in training, second loop: does it make the raw network stronger?

2026-12-24, cloud container, 4 cores shared with another builder (who used about 2 of them most of the evening; load 11 to 22).
Stand-in model (944k parameters, top-25 pool, open sheets). Scratch: `/home/user/ta/loop2`. Code: `/home/user/ta/exp` (commit 569a468).
Marks were written before results: `marks.md` (every change of plan is logged there with its time).

## 1. The answer

**No. Training with look-ahead advice does not make the raw network stronger at an equal number of updates, and at equal time it
makes it slightly weaker.** This holds for the best version of the target I could find, with five times the default share.

| Question | Result |
|---|---|
| Best variant (temperature 0.2, weight 0.3, opp_width 1, share 0.25), 48 updates, against the control, both raw | **49.8% (47.9 to 51.7)**, 1,000 pairs |
| The same against a second, independent control run | 51.0% (49.0 to 52.9), 1,000 pairs |
| Two control runs against each other (how much two identical runs differ) | 51.2% (49.3 to 53.1), 1,000 pairs |
| Did 48 updates teach anything at all? Control against the start snapshot | 53.1% (51.2 to 54.9), 1,000 pairs. Advised arm against the start: 52.8% (50.9 to 54.6) |
| Equal time: the advised arm after 24 updates against the controls after 48 (it is about 2 times slower) | **48.2% (46.2 to 50.2)** and 48.6% (46.7 to 50.5), 1,000 pairs each |
| The product's present target (temperature 0.03, weight 0.1), share 0.25, stopped at 24 updates | 51.3% (47.8 to 54.9), 300 pairs. Its policy got much softer and no better by the look-ahead's own measure |

By the marks: the advised arms DO NOT HELP (upper ends below 55%). They do not hurt at equal updates either. The size of this test
is small (48 updates is about 14 minutes of the Mac's training at 240 decisions a second), so what it rules out is a large, fast effect: anything worth a
2 times slowdown would have had to show as several points here, and the interval's upper end is +1.7 points. A slow gain over
thousands of updates is not ruled out. Section 7 says what a run that could see it would need.

Recommendation in one line: keep `look_ahead.train` as a setting, off by default, do not use it for V2, and change three of its
defaults so that whoever does try it gets the cheaper and less harmful target (`product.patch`).

## 2. Why the present target could fail: the reasoning

The target for an advised decision is `policy x exp(q / temperature)` over the 6 candidates, where q is the looked-ahead win chance
from ONE sampled world and ONE roll of the dice per cell, read off the network's own value output. Temperature is 0.03.

1. **Noise in the exponent.** A difference of 0.03 in win chance multiplies an option's probability by e (2.7). If one look-ahead's
   q is off by 0.07, that is a factor of 10. A softmax is not linear, so this noise does not simply average out, and it gets worse the
   flatter the policy is, because a flat prior restrains the target less. That is a feedback loop: softer policy, more noise-led
   target, softer policy.
2. **What would fix noise, in order of cost.** More worlds (cost grows in step, noise falls with the square root). A higher
   temperature with a higher weight (free: the target becomes nearly linear in q, and a linear target's noise averages out over
   positions; the price is a smaller step per target). A gate (advise only when the gain is clear) cannot work on one sample: the
   gate reads the same noisy numbers, so it keeps exactly the lucky ones. Subtracting a baseline from q changes nothing: the softmax
   already ignores a constant added to every option, so the part of the noise shared by all candidates cancels by itself.
   Sharpening or a completed-Q target (best reply on the top value) locks in the winner of a noisy race, which is the opposite of
   what is needed while one world is this noisy.
3. **Entropy bonus.** PPO's entropy bonus (0.01) and the advice both push the same way when targets disagree, as the builder saw.
   Nothing in PPO pushes back quickly, because the advice gradient arrives on every advised row and PPO's sharpening only arrives
   through won and lost games.
4. **Weight and share.** With `weight` 0.1 and `share` 0.05 the pull is small (about 200 rows of 4,096). If advice works, a larger
   share must show it sooner at equal data, so the training test used share 0.25.
5. **What advice can teach at all.** A look-ahead answers "in THIS position, with THIS speed order and THESE hit points, option B
   wins the exchange". The network can only keep what generalises. Play with look-ahead (72%) measures the first; training measures
   only the second. There is no reason they should be close.
6. **Distilling the value.** The looked-ahead value at the root (the policy's own mix of the q's) is a one-turn-deeper estimate of
   the same quantity the value output predicts. It could serve as a second value target. It must be the policy-weighted mean: the
   target-weighted mean or the best candidate's value is biased upwards (it picks lucky numbers).

What held up and what did not. Points 2, 4, 5 and 6 held. Point 1 was half wrong: noise at a single position does NOT flatten the
target on average (the mean of 8 independent targets of one position is still sharper than the policy, by 0.09 in entropy, and by
more when the policy is made flatter; `diag-flat.txt`). The softening is real, but its cause is the one in section 4.

### Acting with the looked-ahead move: is the opponent-seat idea sound?

**Yes, it is sound, and it is the only cheap correct way to act with look-ahead.** If a whole opponent seat looks ahead, the
learner's own seat still acts with the raw network, its stored probabilities are its own, and the opponent is part of the
environment, exactly as a past-version opponent is today. PPO stays on-policy without any correction. What it changes:

- The learner meets an opponent that punishes one-turn tactical mistakes (at this strength the look-ahead seat wins about 72%).
  That is a harder curriculum, not a teacher: the learner still only learns from who won. Per game it gets no more information
  than from any other game.
- The value output then means "win chance against the training mix", which includes the harder seat. That is already true for
  past versions. It makes the look-ahead's own leaf values slightly pessimistic. Harmless.
- Cost: every decision of that seat pays a look-ahead. With the present 20% of games against a past version, giving those seats
  depth 1 costs about 0.11 look-aheads per learner decision, like advice at share 0.11.
- Code: today a game has one look-ahead mode ("advice" for training games, "play" otherwise). A training game with an advised or
  plain learner seat and a playing opponent seat needs the mode per seat (`Driver.open` and `_Game.mode`, about 15 lines and tests).
  Not built, not tested here.

The variant "the learner itself acts with the looked-ahead move in a share of its games" is only correct if those games are kept
out of PPO and used as plain targets (policy towards the looked-ahead policy, value towards the result). That is a different
training method (the one chess engines use), it replaces PPO rather than adding to it, and every decision costs a look-ahead. Not
for V2.

## 3. Offline diagnosis (cheap, done first)

273 turn decisions from 84 self-play games of the start snapshot (snap-006, 105 minutes of training). Each was looked ahead 21
times with independent seeds: 8 times with one world (the product's default), 8 more worlds as a reference the targets never saw,
and 4 worlds at depth 2 (`diag_collect.py`, `diag_analyse.py`, outputs `diag-out.txt`, `diag-width.txt`, `diag-extra.txt`,
`diag-rank.txt`). "Worth" below is the looked-ahead win chance of the target minus the policy's, scored on the reference worlds.
Intervals treat positions as independent, although several come from one game.

| Measurement | Result |
|---|---|
| Noise of one world: SD of one candidate's win chance between two look-aheads | 0.098. After taking off the part shared by all candidates (which the softmax ignores): 0.067 |
| True spread between the 6 candidates | 0.093 |
| So in the exponent at temperature 0.03 | noise of about 2.2, signal of about 3.1 |
| Worth of the default target | **+0.042 a decision (95% +0.033 to +0.051)**. The target's own numbers claim +0.073, so 43% of the claim is luck |
| Two independent default targets of one position name the same favourite | in 71% of pairs. Their favourite differs from the policy's in 38% |
| Squared distance, mean target to policy against one target to its mean (signal against noise) | 0.17 against 0.14: ratio 1.25. Mark O1 ("noise-dominated" if below 1): not met, but close to half of every pull is noise |
| The one-world favourite is also the reference's favourite | 59% (4 worlds: 69%). Playing it loses 0.022 against the reference's best, the policy's own favourite loses 0.069 |
| Depth 2 as a reference | Noisier, not better: SD 0.16 for one world, and it correlates only 0.53 with depth 1 over the candidates. The default target is worth +0.031 by it |

Variants, all from the same records:

| Variant | Worth (held out) | Signal to noise | Cost of one target | Verdict by mark O2 |
|---|---|---|---|---|
| Default: 1 world, temperature 0.03, 6 x 3 | +0.042 | 1.25 | 1 | |
| 2 worlds | +0.045 | 1.74 | 2 | Fails: half the worth for the cost |
| 4 worlds | +0.048 | 3.04 | 4 | Fails: 15% more for 4 times the cost. The network averages noise over positions by itself; 4 positions teach more than 1 position 4 times |
| Temperature 0.1 / 0.2 / 0.5 | +0.024 / +0.014 / +0.006 | 1.15 / 1.15 / 1.07 | 1 | A smaller step of the same quality: worth for each unit of pull is the same within 15%. Not a fix for noise. (It matters for another reason, section 4) |
| Gate: advise only if the target's own gain is at least 0.02 / 0.05 | +0.040 / +0.038 on 51% / 36% of the positions | 1.21 / 1.18 | 1 (the look-ahead is paid before the gate) | Fails: it keeps the lucky ones |
| q minus a baseline | identical | | | Nothing to gain: the softmax already ignores a constant |
| Best reply (all weight on the top value) | +0.051 | | 1 | More worth and more luck in the same proportion; it is temperature going to 0 |
| **opp_width 1** (only the opponent's favourite reply) | **+0.040** (paired difference to the default -0.0013, 95% -0.0026 to 0.0000) | 1.14 | **about 0.37** (6 simulated turns and 7 model rows instead of 18 and 19) | **Passes on worth for cost** (2.6 times the default's). The opponent's favourite holds 68% of its mix on average |
| opp_width 2 | +0.042 | 1.24 | 0.68 | |
| my_width 4, opp_width 1 | +0.032 (difference -0.009, 95% -0.014 to -0.005) | 1.07 | 0.26 | Loses 22%: the gain is often on options 5 and 6 |

**The looked-ahead value as a value target.** Predicting the game's real result (Brier score, lower is better, 273 positions of 79
games): the network's value output 0.154; the looked-ahead value under the policy, one world, 0.143 (better by 0.012, 95% -0.008 to
+0.031, not clear); with 8 worlds 0.136 (better by 0.018, 95% +0.003 to +0.033); a half-and-half blend of one world and the output
0.141. Under the target's mix or as the best candidate's value it is biased upwards (means 0.62 and 0.64; real results 0.535) and
worse than the output (0.158). So there is a modest signal, only in the policy-weighted form. PPO's value target already contains
the real result, so I expect a small gain in speed of value learning at most. Not built: it needs a new field in the ring record.

Chosen for training by these numbers, before any comparison (logged in `marks.md`): opp_width 1.

## 4. What advice does to the network (the surprise)

The first advised arm used the product's target (temperature 0.03, weight 0.1) with opp_width 1 at share 0.25. Its policy entropy
rose from 1.09 to 1.39 in 13 updates and kept rising (control: 1.06 to 1.11). I stopped it at its 24-update checkpoint.

Why, since each target is sharper than the policy? `diag-rank.txt` answers it. Ordered by the policy's own ranking:

| Mean probability of the policy's 1st to 6th candidate | 1st | 2nd | 3rd | 4th | 5th | 6th |
|---|---|---|---|---|---|---|
| The policy | 0.636 | 0.186 | 0.085 | 0.049 | 0.027 | 0.017 |
| Default target, temperature 0.03 | 0.512 | 0.198 | 0.120 | 0.085 | 0.049 | 0.037 |
| The same from the 8-world mean (almost no noise) | 0.524 | 0.215 | 0.113 | 0.076 | 0.044 | 0.029 |
| Target at temperature 0.2 | 0.628 | 0.188 | 0.090 | 0.050 | 0.026 | 0.018 |
| Looked-ahead win chance of that candidate minus the policy's mix | +0.003 | -0.015 | -0.017 | -0.028 | -0.039 | -0.045 |

The policy's ranking is right on average (last row), but in many single positions the look-ahead prefers a lower-ranked option, and
`exp(q / 0.03)` rewards each such case with a large share. The network cannot see what makes those positions special (this roll,
this speed order), so what it can learn is the average: "favourites deserve less, the rest more". That is a softer policy, and it
is NOT a noise effect: the nearly noise-free 8-world target does the same. At temperature 0.2 the target is nearly linear in the win
chances, cases for and against an option cancel, and the rank averages stay where the policy has them.

From that reading I added a second arm before any advised arm was measured: temperature 0.2 with weight 0.3 (the same size of
gradient by the offline numbers), otherwise equal.

A more sensitive reading than win rate ("absorption", mark A1, `absorb.py`): 1,565 fresh positions from the start snapshot's
self-play, each with a 4-world target. For a network, the looked-ahead value of its policy minus that of the start policy. The
whole target is worth 0.058 on this scale (in-sample).

| Network | Value of its policy over the start's (95%) | Share of the whole target | Entropy (start 1.14) | Probability on the 6 candidates (start 0.955) |
|---|---|---|---|---|
| Control, 24 updates | +0.0012 (+0.0002 to +0.0021) | 2.0% | 1.02 | 0.958 |
| Control, 48 updates | +0.0022 (+0.0009 to +0.0035) | 3.8% | 1.03 | 0.951 |
| Second control, 48 updates | +0.0024 (+0.0014 to +0.0035) | 4.2% | 0.93 | 0.965 |
| Temperature 0.03, 24 updates | -0.0004 (-0.0017 to +0.0009) | -0.7% | **1.52** | 0.903 |
| Temperature 0.2, 24 updates | +0.0018 (+0.0008 to +0.0027) | 3.0% | 1.25 | 0.936 |
| Temperature 0.2, 48 updates | +0.0034 (+0.0020 to +0.0048) | 5.8% | **1.31** | 0.919 |

Paired differences: temperature 0.03 against the control at 24 updates -0.0016 (-0.0031 to -0.0002): worse. Temperature 0.2
against the control at 48: +0.0012 (-0.0003 to +0.0027), against the second control +0.0009 (-0.0005 to +0.0024): not clear of 0
(mark A1 not met). Temperature 0.2 against 0.03 at 24: +0.0022 (+0.0010 to +0.0034): clearly better. Two controls against each
other: +0.0002 (-0.0013 to +0.0018).

Reading:
- The product's present target teaches the network nothing it can use on new positions and makes it much softer (entropy +0.5
  against the control in 24 updates). Its distance to the targets falls (0.67 to 0.59) only because a flat policy is closer to
  sharp targets that disagree with each other.
- Temperature 0.2 softens about half as much (+0.28 against the control at 48 updates; mark H1, "within 0.05", **failed**; two
  controls differ by 0.10) and is the only one whose policy moved the right way. But it absorbed at most a few percent of what the
  look-ahead knows: +2.0% of the target more than the control, with an upper end of +4.6%.
- Plain PPO moves the same way by itself: +3.8% of the target in 48 updates without any advice.
- Probability leaks to options outside the 6 candidates (0.955 to 0.919): the loss says nothing about them, and the "favourites
  deserve less" lesson reaches them through the shared layers.
- Softer policies did not lose games here because play uses trimmed sampling, which drops the weak tail.

## 5. Training A/B at an equal number of updates

All arms: start snap-006, fresh optimiser, seed 7710321, 3 workers of 48 games, batch 4,096, 48 updates = 196,608 decisions,
20% of games against the start snapshot (the only past version in every arm, so the opponents are the same), the learner always
acts with the raw policy (`train_la2.py`; `learner.set_until` stops at the exact update). Compared: raw weights, depth 0 both
sides, team-swapped pairs, top-25 pool, seed 52611 (`cmp.sh`, results in `cmp/`).

| A | B | Pairs | A scores (95%) | Mark |
|---|---|---|---|---|
| Control c0, 48 updates | start snapshot | 300 | 53.0% (49.5 to 56.5) | T5 at 300 pairs: interval includes 50%, so 300 pairs cannot judge a small effect. All later key comparisons use 1,000 |
| Control c0, 48 | start | 1,000 | 53.1% (51.2 to 54.9) | T5 passes: training moves |
| Control c1, 48 | start | 1,000 | 52.5% (50.6 to 54.4) | |
| Control c1, 48 | control c0, 48 | 1,000 | 51.2% (49.3 to 53.1) | T4: inside 45 to 55, run-to-run noise is small enough |
| Arm b (temperature 0.03, weight 0.1, opp_width 1), 24 | c0 at 24 | 300 | 51.3% (47.8 to 54.9) | T2: does not help (upper end 54.9, just under the mark; a weak reading) |
| Arm b2 (temperature 0.2, weight 0.3, opp_width 1), 24 | c0 at 24 | 300 | 50.7% (47.2 to 54.1) | T2: does not help |
| **Arm b2, 48** | **c0, 48** | **1,000** | **49.8% (47.9 to 51.7)** | **T2: does not help. Not T1. Not "hurts" (upper end above 50)** |
| Arm b2, 48 | c1, 48 | 1,000 | 51.0% (49.0 to 52.9) | T2: does not help |
| Arm b2, 48 | start | 1,000 | 52.8% (50.9 to 54.6) | the same gain over the start as the controls |

Counts: arm b2 looked ahead 37,257 of 37,530 picked decisions (24.8% of 151,240 turn decisions), 0 lost, 0 errors; about 760
advised rows in each update of 4,096 (the rest of the rows are not turn decisions). Arm b: 18,802 of 19,045.

One weak point: the first control's 24-update weights were saved when its counter first read 24, not by an exact stop (updates took over a
minute then, so they are very likely the 24-update weights); every other checkpoint is exact.

What was not done, against the plan in `marks.md`: the arm with the product's exact defaults (opp_width 3) at share 0.25 was started
twice and stopped after 1 and 2 updates when three jobs starved each other; arm b (same target, opp_width 1) stands in for it and
ran only to 24 updates. Each arm is one run with one seed.

## 6. Equal time

Measured in the stretches when the machine was quiet: control 17.1 s an update (65 CPU-seconds), arm b2 36.6 s (132 CPU-seconds).
**Share 0.25 with opp_width 1 is about 2 times slower here** (1.9 to 2.1 by three ways of counting). LA6 measured 2.8 times for
share 0.25 with opp_width 3 and 1.3 times for share 0.05; by proportion share 0.05 with opp_width 1 would be about 1.2 times. On the
Mac the learner is on the GPU and the plan expects less; that is not measured.

Direct test at a slowdown of 2 (mark E2, done with the checkpoints at hand): arm b2 after 24 updates against the controls after 48:
**48.2% (46.2 to 50.2)** and **48.6% (46.7 to 50.5)**, 1,000 pairs each. So at equal time on this machine the advised run is about
1.6 points behind, and both intervals only just reach 50%. That is simply the updates it did not make: the advice itself added nothing.
For share 0.05 the estimate (not measured) is a loss of about 0.5 points in the same stretch of training.

## 7. What stays unknown, and what a run that could settle it needs

- **A slow gain.** 48 updates cannot show an effect that needs thousands. To see a 3-point difference between arms with two
  seeds each: about 300 updates an arm (control 85 minutes, advised about 3 hours on a quiet 4-core machine), 1,000 pairs a
  comparison, about 9 hours in all. On the Mac that is rule T as planned (12 hours an arm). My expectation from section 4 is that it
  fails: the network absorbed 2% of the target more than plain PPO did, not clear of 0.
- **Bigger models.** A 5M network may tell more positions apart and absorb more. Not tested.
- **Share 0.05**, depth 2 and 3 in training, closed sheets, the full pool: not run. Depth 2's values are noisier offline (SD 0.16
  against 0.10 for one world), so there is no reason to expect better targets from it, at 2 to 3 times the cost.
- **Whether the softening at temperature 0.2 keeps growing** in a long run (it was still rising at 48 updates: 1.25, then 1.31).
- **The two ideas not built**: opponent seats that look ahead, and the policy-weighted looked-ahead value as a value target.

## 8. Recommendation

**Product options.** Keep what the owner asked for: `look_ahead.train.depth` 0, 1, 2 or 3, with `share`. Default 0 (off). No new
settings. Three defaults of the train block change (`product.patch`, 4 files, settings test updated, record in
`docs/verification/look-ahead/LA6b.md`):

| Setting (train block only) | Was | Now | Why |
|---|---|---|---|
| `opp_width` | 3 | 1 | 97% of the advice's worth for about a third of the cost |
| `temperature` | 0.03 | 0.2 | 0.03 only makes the policy softer; 0.2 softens half as much and moves the policy the right way |
| `weight` | 0.1 | 0.3 | Keeps the size of the gradient that 0.03 had at 0.1 |

Play settings are untouched (play at depth 1 is where look-ahead earns its 72%).

**For V2: train without look-ahead.** Use look-ahead in play only.

**On the Mac, in this order, and only if there is time after the play tests (rules P and D):**
1. Nothing for training is needed to ship. Rule T can be recorded as "tried in the cloud at small size: no gain at equal updates,
   a loss at equal time".
2. If one training trial is wanted anyway: rule T as written, with the new defaults (depth 1, share 0.05). Watch `entropy` in
   `metrics.jsonl` against the control; if it runs more than 0.2 above it, stop.
3. Better candidates for a future loop, both cheap to build: past-version opponent seats that look ahead (sound, section 2; about
   15 lines in `Driver` plus tests), and the looked-ahead value as a second value target.

## 9. Files

`marks.md` (marks and log), `train_la2.py` (trainer with an exact update count), `diag_collect.py`, `diag_analyse.py`,
`diag_width.py`, `held_collect.py`, `absorb.py`, `cmp.sh`, `convert.py`; outputs `diag-*.txt`, `absorb-*.txt`, `cmp/*/result.json`,
`arm-c0`, `arm-c1`, `arm-b`, `arm-b2` (metrics, look-ahead counts, weights), `cpu.log`. `diag-hook.diff` is the scratch hook in the worker that made repeated look-aheads of one position possible; it is not part of
the patch. The clone `/home/user/ta/exp` is back at its commit with no changes; `product.patch` applies to it (`git apply`).

Tests of the patch, run in the clone with the patch applied: `tests/lookahead/test_settings.py`, `test_advice.py`, `test_loss_la.py`,
`test_select.py`, `test_driver.py`, `test_advice_games.py`, `test_actor_la.py`: 111 run, 0 failed (`patch-tests.log`). The whole suite
was not run. The one sentence of `LA6b.md` changed after that run is documentation only.
