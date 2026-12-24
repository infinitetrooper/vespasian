# Think ahead (look-ahead): measurements, design and build plan

Written 2026-12-24 on branch `claude/project-thread-tisvbn` (equal to the V2 branch at its plan commit). Audience: the Opus builders, the Sonnet testers and Akhil.
This feature sits on top of V2 and changes nothing in V2. With the setting at depth 0, which is the default everywhere, the program behaves byte for byte as it does
today.

Rules for every builder: tests first, then code. Never loosen a check or a mark in this file. Do not edit `docs/decisions.md`: write decision rows into
`docs/verification/look-ahead/<package>.md` and package LA7 merges them. Do not edit anything under `calc/`. Plain English, no em dashes. Never touch `main`, the live
run or the M1.

Words used here:

- **Turn**: both sides choose once and Showdown resolves it. "Depth 2" means looking two turns ahead.
- **World**: one simulated battle that agrees with everything the player has been shown, with every hidden detail filled in by a sample.
- **Cell**: one pair (one of my options, one of the opponent's options). **Table**: the win chances of all cells of one decision.
- **Leaf**: a simulated position whose win chance comes from the model's value output.
- **Raw model**: the model at depth 0, as it plays today.

## 0. Summary

1. **It works in play, on the evidence we can get here.** Against the same model at depth 0, in team-swapped pairs, depth 1 scored 68 to 72% on snapshots of a small
   stand-in model after 30 to 60 minutes of training, and **66.3% (interval 63.1 to 69.6, 300 pairs)** on the 105-minute snapshot, in the test whose pass mark was
   written down beforehand (section 3.6). The gain is getting smaller as the model gets better; where it ends for a strong model is the main unknown. Always choosing
   the raw model's favourite instead of sampling scored 51.5% (inside the noise), so the gain comes from looking ahead and not from playing greedily.
2. **Depth 2 and 3 add nothing we could measure over depth 1.** On the final test depth 2 scored 66.8% against depth 0 (62.8 to 70.7), the same as depth 1, and
   in a direct match depth 2 against depth 1 scored 49.8% (46.3 to 53.2, 200 pairs), at 1.9 times the cost. Earlier, smaller tests had pointed up by 5 points; the
   direct match did not confirm it. Depth 1 is the depth to use. Depths 2 and 3 are still built as settings, because they were asked for, cost little extra code,
   and may behave differently with a strong model.
3. **How the move is picked from the table hardly matters.** Best reply, equilibrium and "the policy reweighted by looked-ahead value" all landed within 2 points of
   each other, well inside the noise. The plan picks the reweighted policy because the same formula is also the training target.
4. **Hiding the truth costs nothing measurable.** Simulated battles with the opponent's spreads and unseen back Pokémon replaced by samples scored the same as battles
   copied from the truth (72% against 70%).
5. **Training is not proven.** One "learn towards the looked-ahead policy" step on about 6,000 positions did not make the raw model stronger (49.2%, interval 45.9 to 52.4;
   a harder-fitted second try 52.5%, interval 49.1 to 55.9). That test is small, but the honest reading is "not shown". The training mode is built because it was asked
   for and is cheap once play works, it stays off by default, and section 9 says what result on the Mac would turn it on.
6. **Speed.** One leaf costs about 6.9 ms of simulator work on the cloud CPU, about 3.5 ms estimated on an M1 performance core. A depth 1 decision is about 0.13 s
   here and about 0.08 s estimated on the M1; depth 3 about 0.26 s estimated. That is far inside Showdown's move timer. In training, looking ahead at about 5 to 10% of
   decisions at depth 1 should fit in the simulator time that is idle today (the learner is the bottleneck); looking ahead at every decision would make training about 7
   times slower.
7. **What was not tested here:** the real V1 or V2 weights (a 5M model trained for days may gain less, or more), the M1's real speed and heat, closed sheets, and the
   product's simulated-battle builder (the prototype copied the true battle and replaced the hidden parts; the product rebuilds from the view, which is provably
   leak-free but has to be shown faithful).

## 1. What was asked, and the fixed readings

- A setting for how many turns to look ahead: 0, 1, 2 or 3. 0 is off and is exactly today's behaviour. It must work in play (gate checks, yardsticks, rating games,
  the benchmark match, the Showdown bot) and in training.
- Self-play only, win or loss reward, no human data. The model stays about 5M. It runs on the M1 MacBook Air.
- The look-ahead never reads hidden information: the opponent's spreads and natures, which four it brought until they are seen, in closed sheets its unrevealed items,
  abilities and moves, and the real battle's future random numbers.
- V2 is not changed by this. New code goes in new files with small seams.

## 2. How it works, in one page

At a decision of a player whose look-ahead depth is above 0 (a normal turn decision; team preview, forced switches and one-option decisions are never looked ahead):

1. The raw model runs as today and gives the policy over the legal list and the win chance. This is the one normal forward pass.
2. My **candidates** are the `my_width` options the policy likes most.
3. A **world** is built from the player's view only (section 5): a fresh Showdown battle with my real team and the opponent's sheet, hidden details sampled, a fresh
   random seed.
4. The **opponent's candidates** come from the model itself, run from the opponent's seat in that world ("seat" model): its `opp_width` favourite options and their
   probabilities.
5. For every cell the world is copied, both choices are entered and Showdown runs one turn. All cells of a world use the same random seed, so luck differences between
   cells cancel as far as they can.
6. For depth 2 or 3, each cell then plays on: both seats sample one move from the model's own policy and Showdown runs the next turn ("rollout"). No further
   branching.
7. The position reached is a leaf: a finished game counts 1, 0 or 0.5, anything else gets the model's win chance from my seat.
8. The table goes to Python, which turns it into the **looked-ahead policy** over my candidates and samples the move from it.

All leaves of all games in flight are evaluated in the same batched model calls as ordinary decisions.

```mermaid
flowchart LR
    D[Decision: view + request] --> P[Raw model: policy, win chance]
    P -->|depth 0| A[Sample move as today]
    P -->|depth > 0| C[My top options]
    D --> W[World built from the view only<br/>hidden details sampled, fresh seed]
    W --> O[Model from the opponent's seat:<br/>their top options]
    C --> T[One simulated turn per cell]
    O --> T
    T -->|depth 2-3| R[Both seats sample from the model,<br/>simulate again]
    T --> L[Leaf: model's win chance]
    R --> L
    L --> Q[Table of win chances]
    Q --> S[Looked-ahead policy<br/>policy x exp of value / temperature]
    S --> A2[Sample move]
    S -.->|training only| X[Extra loss: learn towards it]
```

An example at depth 1: the policy's top options are "Fake Out + Protect" 41%, "double attack" 35%, "switch + attack" 9%. From the opponent's seat the model expects
"double into my left" 60%, "Protect + attack" 25%, "switch" 15%. Nine cells are simulated. "Fake Out + Protect" averages a 0.58 win chance over their three replies,
"double attack" 0.66, "switch + attack" 0.49. With temperature 0.03 the looked-ahead policy puts about 92% on "double attack", and that is sampled.

## 3. Measurements

Everything in this section was measured on 2026-12-24 in the cloud container (4 cores, Intel Xeon 2.1 GHz, no GPU) with prototypes kept in a scratch folder that is
not part of the repository. The model was a stand-in: 944,455 parameters (width 96, 2 layers), trained from zero by the project's own self-play loop on the 22-species
training part of the top-25 pool, open sheets. The real V1 weights were not available. Its strength when tested: 98.5% against the random bot and 55.5% against the
max-damage bot after 45 minutes, 99% and 67% after 90 minutes. Treat every strength number as "true for a weak, small model" until the Mac tests in section 10 are
run.

How strength was measured: team-swapped pairs (two teams, two games, seats swapped, same battle seed), the looking-ahead model against the same snapshot at depth 0
with trimmed sampling. The score of a pair is the mean of its two games; the interval is 95%, from the spread of pair scores. With 100 pairs the interval is about
plus or minus 5.5 points, so two results closer than about 8 points are not told apart.

### 3.1 Cost of the parts

Timed on real mid-game positions with the training run paused (a quiet machine), one process.

| Part | Count | Mean | Median | 90th percentile |
|---|---|---|---|---|
| Serialise the battle (`toJSON` + `JSON.stringify`), once per world | 150 | 0.74 ms | 0.63 ms | 0.95 ms |
| Copy for one cell (`Battle.fromJSON` from text; text is 36 KB on average) | 600 | 1.07 ms | 0.96 ms | 1.29 ms |
| Same from an already parsed object | 600 | 0.86 ms | 0.74 ms | 1.08 ms |
| Enter both choices and run one turn in Showdown (forced switches included) | 600 | 3.38 ms | 3.27 ms | 5.28 ms |
| Copy the observer and feed it the simulated turn's lines | 541 | 0.39 ms | 0.33 ms | 0.52 ms |
| Facts of the leaf (state read + Rust calculator) | 541 | 0.97 ms | 0.91 ms | 1.58 ms |
| Observation of the leaf (JSON) | 541 | 0.43 ms | 0.38 ms | 0.51 ms |
| Rust encoder for the leaf | 541 | 0.69 ms | 0.68 ms | 0.99 ms |
| **One leaf, simulator side, total** | | **6.9 ms** | | |
| A fresh battle from two teams up to turn 1 (what the rebuild-from-view route pays once per world) | 150 | 2.10 ms | 1.86 ms | 2.92 ms |
| Model, stand-in 944k, one CPU thread, batch 24 / 96 | | 0.69 / 0.64 ms per position | | |
| Model, 5M (random weights), one CPU thread, batch 24 / 96 | | 1.62 / 1.47 ms per position | | |

Showdown's own turn is half of a leaf. Copying is 15%. The model is a small part on this CPU and a smaller one on the M1's GPU (architecture.md: 7,100 to 8,200
positions per second at batch 256 and above for the 5M model).

Model rows and simulator work per looked-ahead decision, measured in the strength runs (my_width 6, opp_width 3, one world):

| Setting | Model rows per decision | Simulator work, relative to depth 1 | Wall time per decision, one game at a time, quiet cloud CPU |
|---|---|---|---|
| Depth 1 | 15.3 | 1.0 | 0.130 s (77 decisions) |
| Depth 2, rollout | 43.0 | 1.9 | 0.321 s (54 decisions) |
| Depth 3, rollout | 64.1 | 2.8 | 0.476 s (50 decisions) |
| Depth 2, full tree with 2 x 2 inner options | 80.6 | 5.2 | not timed alone (about 0.7 s by the ratio) |
| Depth 1, two worlds | 30.4 | 2.0 | not timed alone |

Depth 1 has 15.3 leaves and not 18 because some decisions have fewer than 6 options, some opponents have no choice that turn, and finished games need no model row.

### 3.2 Seconds per move and decisions per second, with the M1 estimate

The M1 numbers are **estimates**, not measurements. Basis: Phase 0 measured the bare simulator on the M1 at 4,603 decisions per second on the 4 performance cores,
about 0.87 ms per decision per core; the same work costs about 1.7 ms here, so one M1 performance core is taken as twice this cloud core. Model calls on the M1's GPU
are taken as 10 ms per small batch (the benchmark's 5.5 ms at batch 1, with margin). Heat can take 20 to 40% off (architecture.md).

| Depth (widths 6 x 3, one world) | Cloud, measured: seconds per move | Cloud: looked-ahead decisions per second per process | M1 estimate: seconds per move | M1 estimate: decisions per second per core |
|---|---|---|---|---|
| 0 | about 0.005 | about 220 | about 0.003 | about 440 |
| 1 | 0.13 | 7.7 | about 0.08 | about 12 |
| 2 (rollout) | 0.32 | 3.1 | about 0.18 | about 5.5 |
| 3 (rollout) | 0.48 | 2.1 | about 0.26 | about 3.8 |

For the Showdown bot this is nothing: the timer allows tens of seconds per move. For a gate check (1,000 games, about 6 looked-ahead decisions per side per game,
both sides looking ahead): about 12,000 decisions x 0.08 s = 16 core-minutes at depth 1, spread over 8 workers; at depth 3 about 52 core-minutes. Acceptable.

Widths. More of my own options helped while the policy was still spread out (30-minute snapshot, 100 pairs each): 2 x 2 options 65.5%, 4 x 1 65.0%, 4 x 3 69.0%,
6 x 3 74.0% (best-reply rule), 8 x 4 74.5%. At the 60-minute snapshot the top 6 options held 92% of the policy's probability and the opponent's top 3 held 81%. 6 x 3 is the default.
A wider table no longer paid at the 75-minute snapshot: 10 x 4 (33.6 rows per decision, 2.2 times the cost) scored 69.5% (63.8 to 75.2, 100 pairs), the same
as 6 x 3.

### 3.3 Building a simulated battle without hidden truth

Two routes were considered.

**A. Copy the true battle and overwrite every hidden field.** Perfectly faithful to the visible state and cheap (1.1 ms). But leak-freedom rests on a list of
fields to scrub, and anything not on the list leaks silently: the sets' Stat Points and natures, stored stats, exact HP and max HP, the random generator, sleep and
confusion counters, the unbrought Pokémon, a choice the opponent has already entered, damage numbers kept in `attackedBy`, item and ability state. It also cannot
exist on Showdown at all, where there is no true battle, so the bot would need route B anyway and training would then differ from play.

**B. Rebuild from the view.** The look-ahead receives a text: the calculator input of the player's view (`engine/src/calc/state.js` SCHEMA, the same thing
`engine/src/bot/protocol_state.js` rebuilds from Showdown's lines with no battle at all), the player's own request, its own team, its observer and its remaining
spread buckets. From that it makes a fresh `Battle`, sets the visible state, and fills the hidden parts with samples. Cost: 2.1 ms once per world plus the patching.

**Decision: route B, one code path for training, gates and the bot.** It is leak-free by construction (the function has no access to the battle, only to a text
that the bot's battle-free code can also produce), and V2's closed sheets already send seats through that battle-free path. Its risk is faithfulness, which route A
does not have; the plan measures it with route A as the reference (check LA1.3) and falls back to depth 0 for any decision whose state it cannot build.

What is sampled, and from what:

| Hidden thing | Sample |
|---|---|
| Opponent's spread and nature, each sheet entry | A bucket from the player's own remaining buckets (the narrowing), by usage weight, then one member spread of it uniformly. No row: a neutral spread |
| Which unseen Pokémon were brought | Uniformly among the sheet entries not yet seen, to fill the four |
| Exact HP of an opponent's Pokémon | Uniformly among the HP values that show the same percentage for the sampled max HP |
| Sleep, confusion and similar hidden counters | Uniformly among the values still possible given the turns seen so far |
| Future random numbers | A fresh seed made from the look-ahead's own seed, the decision and the world number. Never the battle's generator |
| Closed sheets (V2): unrevealed item, ability, moves | World 1: V2's believed set (section 2.5 of v2-plan.md). Further worlds: a set drawn from the set odds among those that agree with what was shown |

Measured with a prototype of the *information* in route B (true battle copied, then spreads resampled from the player's remaining buckets, unseen back Pokémon
redrawn, HP re-derived from the shown percentage, fresh seed): 72.0% (interval 67.1 to 76.9, 100 pairs) against 70.0% (64.6 to 75.4) for the copy that kept the true
spreads and back Pokémon. At the 15-minute snapshot: 76.0% against 77.0%. So sampling the hidden parts costs nothing we can see. Two worlds instead of one: 68.0%
(62.0 to 74.0), no gain at twice the cost. One world is the default.

Not covered by the prototype and therefore unproven: the faithfulness of a battle that is rebuilt rather than copied (hidden counters, unusual volatiles, effects
that live in Showdown's internal state). Check LA1.3 exists for exactly this.

### 3.4 Ways to choose the move from the table (depth 1)

60-minute snapshot, widths 6 x 3, 100 pairs each, same team pairs and seeds for every row:

| Rule | Score | 95% interval |
|---|---|---|
| Best reply against the predicted opponent mix (take the highest average) | 72.0% | 66.5 to 77.5 |
| Equilibrium of the 6 x 3 table (regret matching, sample my mix) | 71.5% | 66.2 to 76.8 |
| Policy reweighted by looked-ahead value, temperature 0.03 | 70.0% | 64.6 to 75.4 |
| Same, opponent mix from the prediction head instead of the seat model | 68.0% | 62.7 to 73.3 |
| Same, hidden details sampled (the row in 3.3) | 72.0% | 67.1 to 76.9 |
| Control: depth 0, always the favourite, 300 pairs | 51.5% | 47.9 to 55.1 |

Earlier snapshots, 100 pairs each: at 15 minutes best reply 77.0, equilibrium 76.0, reweighted 74.5; at 45 minutes reweighted 70.5, equilibrium 68.5, and reweighted
with a softer temperature of 0.10 only 65.0.

**Frank reading: the three rules are inside the noise of each other.** None won. The plan takes the **reweighted policy, temperature 0.03**, for reasons that are
not strength: it keeps the policy's own opinion when the values are noisy, it is not a fixed move an opponent can learn to exploit, and it is exactly the target the
training mode needs, so play and training share one formula. Best reply and equilibrium stay selectable because they are a few lines each.

The opponent model. From the opponent's seat the model named the move actually played within its top 3 in 86% of 1,181 decisions (mean log-likelihood -1.21);
the prediction head in 76% (-1.70); a uniform guess would be at -3.84. The strength difference (70.0 against 68.0) is inside the noise. The plan takes the seat
model: it is the better predictor, it is needed anyway for depth 2 and 3, and it works for models exported without the prediction head.

### 3.5 Ways to go deeper

60-minute snapshot, widths 6 x 3, reweighted rule:

| Setting | Pairs | Score | 95% interval | Cost relative to depth 1 |
|---|---|---|---|---|
| Depth 1 | 100 | 70.0% | 64.6 to 75.4 | 1.0 |
| Depth 2, rollout (one full turn, then both sides sample from the model) | 100 | 75.0% | 70.1 to 79.9 | 1.9 |
| Depth 2, full tree (every cell opens a 2 x 2 table, best reply inside) | 60 | 71.7% | 64.9 to 78.4 | 5.2 |
| Depth 3, rollout | 60 | 74.2% | 67.4 to 81.0 | 2.8 |

At the 15-minute snapshot (60 pairs each): rollout 85.0%, tree 84.2%, against 77.0% for depth 1.

**Reading.** The rollout is at least as good as the tree at well under half the cost, so the rollout is the way to go deeper and the tree is not built. Depth 2
points up by 5 points over depth 1 here, which is inside the noise of 100 pairs. The direct match in 3.6 was run to settle it and did not confirm it: depth 2
against depth 1 scored 49.8%. Depth 3 shows nothing over depth 2. A likely reason: one sampled continuation per cell adds about as much noise as the extra turn
adds information.

Things known and not tried, noted for later: spending extra samples on the two best candidates only (sequential halving), averaging my seat's value with one minus
the opponent seat's value at the leaf, and choosing forced switch-ins inside a simulated turn by the model instead of at random.

### 3.6 The final test, with marks set beforehand

The marks below were written to a file at 09:17 UTC, before the snapshot they were run on existed. Snapshot: 105 minutes of training (67% against the max-damage bot at 90 minutes, 68.5% at 135). Fresh seed, never used before. Depth
1 and 2 with the plan's defaults (reweighted, temperature 0.03, 6 x 3, seat model, one world with hidden details sampled).

| Mark | Test | Pass rule | Result |
|---|---|---|---|
| F1 | Depth 1 against depth 0, 300 pairs | score at least 55% and interval's lower end above 50% | **Pass.** 66.3% (63.1 to 69.6), 600 games, 0 failed games |
| F2 | Depth 2 rollout against depth 0, 200 pairs | same | **Pass.** 66.8% (62.8 to 70.7), 400 games |
| F3 | Depth 2 rollout against depth 1 directly, 200 pairs | "deeper is worth it" only if the interval's lower end is above 50% | **Not worth it.** 49.8% (46.3 to 53.2), 400 games |
| F4 | One learn-towards-look-ahead step: the fine-tuned snapshot at depth 0 against the untouched snapshot, 300 pairs | "the extra loss teaches the raw policy" only if the interval's lower end is above 50% | **Not shown.** 49.2% (45.9 to 52.4) |

The gain across the stand-in's training, depth 1, reweighted, 100 pairs each unless said:

| Snapshot age | vs max-damage bot at that age | Depth 1 against depth 0 |
|---|---|---|
| 15 minutes | not measured | 74.5% (68.8 to 80.2), widths 4 x 3 |
| 30 minutes | not measured | 69.0% (63.6 to 74.4), widths 4 x 3 |
| 45 minutes | 55.5% | 70.5% (65.1 to 75.9), widths 6 x 3 |
| 60 minutes | not measured | 70.0% (64.6 to 75.4), widths 6 x 3 |
| 105 minutes | 67% at 90 minutes, 68.5% at 135 | 66.3% (63.1 to 69.6), 300 pairs, widths 6 x 3, hidden details sampled |

The gain fell from the first snapshot to the second, held at about 70% up to 60 minutes (72.0% with hidden details sampled, the like-for-like figure for the last
row), and was 66.3% at 105 minutes. So it is shrinking slowly while the model improves. It is still large at the end of what could be trained here, but this is a
small model in its first two hours, and nothing here says where the gain settles for a 5M model after days. It could be well under the 55% mark of rule P.

Other things the final runs showed: the policy sharpens (the favourite had at least 90% in 18.5% of 3,813 decisions, against 9.6% at 60 minutes; the top 6 options
held 95% of the probability), and the seat model named the opponent's actual move within its top 3 in 91% of decisions (prediction head 83%).

### 3.7 Training: what was compared

PPO needs the probability with which the acting policy chose the move. Three ways to bring look-ahead into training:

| Way | What it does to correctness | What it does to speed |
|---|---|---|
| **A. Act with the looked-ahead move and correct the ratio** | The acting policy is no longer the network. The stored probability is the looked-ahead policy's, so PPO's ratio starts away from 1, its clip cuts the gradient for exactly the decisions where look-ahead disagreed, and the advantages belong to a different policy. It needs an off-policy correction (V-trace style) that this code base does not have. With a near-greedy rule the ratios are extreme. **Not correct as is.** | Every acting decision pays for a look-ahead: about 7 times slower at depth 1 on the M1 estimate |
| **B. Advice only (chosen).** The network acts exactly as today. On a share of decisions a look-ahead also runs, and its looked-ahead policy is stored as a target. The loss gets one more term: the distance from that target to the policy, on those decisions only | PPO is untouched: same acting policy, same stored probabilities, same advantages. The extra term is a plain supervised loss, as the opponent-prediction term already is. The games played are the same games as without it | Pays only for the share. The look-ahead runs beside the game and does not hold it up |
| **C. Act with the looked-ahead move on a share of decisions and leave those decisions out of the policy loss** | Decisions after such a move are still on-policy, but advantages of earlier decisions in the same game now include a move the network did not choose. A small bias that grows with the share | As B, plus the game waits for each look-ahead |

**Chosen: B**, with a "share of decisions" knob. It is the only one of the three that leaves PPO exactly right, and it is the only one where a broken or slow
look-ahead cannot damage a training run (the worst case is a useless extra loss).

The small experiment (mark F4). 5,984 depth-1 targets from the 60-minute snapshot's games (5,386 to fit, 598 held out) were used to fine-tune that snapshot with only
the extra loss (6 passes, Adam, learning rate 0.0002; the distance to the targets on the held-out positions fell from 0.602 to 0.526). Played at depth 0 against the untouched snapshot, 300
pairs: **49.2% (45.9 to 52.4). No gain.** A second try decided after seeing that result (15 passes, learning rate 0.0005, held-out distance 0.482): 52.5% (49.1 to
55.9), still inside the noise. This contradicted the planner's expectation that a clear play gain would distil at least partly in one step.

What it does and does not say. 6,000 positions is about 25 seconds of the Mac's training throughput and the fit moved the policy only a little, so the test could
not have seen a slow gain. But there is no evidence here that the training mode helps, and a plausible reason it might not: much of what look-ahead adds may be
exact, position-specific tactics (this roll, this speed order, this remaining HP) that a 1M or 5M policy cannot simply memorise. Only a real A/B on training can
answer it (section 9, rule T).

Training slowdown, **estimated** for the M1. Basis: the learner is the bottleneck at about 240 decisions per second while the workers were measured able to supply
at least 978 (Phase 0, F), so about three quarters of the simulator time is idle; one leaf costs about 1.5 ordinary decisions of simulator work (6.9 ms against 4.5
ms here); leaves also use the GPU for inference (about 15 rows per looked-ahead decision at depth 1).

| Share of learner decisions looked ahead | Depth 1 | Depth 2 | Depth 3 |
|---|---|---|---|
| 2% | no slowdown | no slowdown | no slowdown |
| 5% | no slowdown | no slowdown (at the edge) | 1.4 times slower |
| 10% | no slowdown (at the edge) | 1.7 times slower | 2.5 times slower |
| 25% | 1.9 times slower | 3.9 times slower | 5.9 times slower |
| 100% | 6.9 times slower | 15 times slower | 23 times slower |

"No slowdown" still costs a few percent of GPU time for the leaves (about 6% at 10% share, depth 1) and more heat. These are sums, not measurements; check LA6.4
measures them in the cloud and the Mac list measures them where it matters.

### 3.8 Reusing what exists

- **The Rust calculator's facts** are computed for every leaf anyway (the model needs them), with the player's remaining buckets frozen at the real decision.
- **Batching across games** is in the design: leaves are ordinary rows in the actor's batches. In the prototype 8 games in flight gave batches of 50 to 150 rows.
- **Skipping when the policy is sure.** At the 60-minute snapshot the top option had at least 90% in 9.6% of decisions, at least 75% in 21%, at least 60% in 37% (at 105 minutes: 18.5%, 35% and 52%, so
  the saving grows as the model sharpens).
  Measured at the 75-minute snapshot with the skip mark at 75%: 25% of decisions skipped (336 of 1,328), score 67.0% (61.4 to 72.6, 100 pairs),
  which is inside the noise of the unskipped 70 to 72% but points slightly down. It saves a quarter of the cost at most, so it is a knob, not a default. The setting exists (`skip_top_prob`), default off (1.0).
- **Idle simulator time in training** pays for the advice mode (3.7).

## 4. The chosen design

### 4.1 Settings

A new optional block in `models/<name>.json` (V2's settings file). Absent, or both depths 0, means the feature is off and nothing new is loaded.

```json
"look_ahead": {
  "play":  {"depth": 0, "my_width": 6, "opp_width": 3, "worlds": 1, "rule": "reweight", "temperature": 0.03,
            "opp_model": "seat", "skip_top_prob": 1.0, "max_leaves": 150, "budget_ms": 0},
  "train": {"depth": 0, "share": 0.05, "weight": 1.0, "my_width": 6, "opp_width": 3, "worlds": 1,
            "temperature": 0.03, "skip_top_prob": 1.0, "max_leaves": 150}
}
```

| Key | Default | Limits | Meaning |
|---|---|---|---|
| `depth` | 0 | 0, 1, 2, 3 | Turns looked ahead. 0 = off. Turn 1 is a full table; turns 2 and 3 are rollouts |
| `my_width` | 6 | 2 to 12 | How many of my options are looked at |
| `opp_width` | 3 | 1 to 6 | How many of the opponent's options |
| `worlds` | 1 | 1 to 4 | Sampled worlds per decision; tables are averaged |
| `rule` | `reweight` | `reweight`, `best_reply`, `equilibrium` | How the table becomes a policy (play only; training always uses `reweight`) |
| `temperature` | 0.03 | 0.005 to 1 | In win-chance units. Lower trusts the looked-ahead values more |
| `opp_model` | `seat` | `seat`, `predict` | Where the opponent's mix comes from. `predict` needs a model with the prediction head |
| `skip_top_prob` | 1.0 | 0.5 to 1.0 | No look-ahead when the policy's favourite has at least this probability. 1.0 = never skip |
| `max_leaves` | 150 | 1 to 400 | Hard cap on model rows for one decision; cells beyond it are not opened and the table is used as far as it got |
| `budget_ms` | 0 | 0 to 60000 | Play only. 0 = no time limit. Otherwise, when the time is up the move comes from what is there, or from the raw policy if no row of the table is complete |
| `share` | 0.05 | 0 to 1 | Training only: share of the learner's turn decisions that get advice |
| `weight` | 1.0 | 0 to 10 | Training only: weight of the extra loss |

`python -m vespasian.models render` copies the block into the run configuration under `settings.look_ahead` and its hash covers it. A settings file with no block
renders exactly as before (same hash). `models/md-v1.json` and `models/md-v2.json` get no block from this work.

Where each sub-block applies:

- `train` applies to the learner's seats in training games. Frozen past versions inside training games never look ahead.
- `play` applies wherever a stored version plays outside training: gate, yardstick, rating and benchmark games and the bot. It is **per seat**: every game names the
  block of each seat, in the same way V2 names each seat's input profile, so "V2 at depth 2 against V2 at depth 0" and "V2 at depth 1 against V1 at depth 0" are
  ordinary matches.
- By default the gate, yardsticks, rating and the benchmark stay at depth 0 even when the file sets `play.depth`, because promotion and the publish rule are defined
  on the raw model (question 1 in section 12). `play.depth` is used by the bot and by the new comparison command (LA4) unless a caller passes it explicitly.

### 4.2 The looked-ahead policy (Python, `vespasian/lookahead/select.py`)

Pure functions, no state, no model:

```python
improved(policy, cand, sigma, table, *, rule="reweight", temperature=0.03) -> probs
#   policy: float[n] over the legal list (the raw model's);  cand: int[K] legal indices, my candidates
#   sigma: float[M] opponent mix (sums to 1);  table: float[K][M] win chances for me, each in [0, 1]
#   returns float[K] over cand, summing to 1
#   q[a] = sum_j sigma[j] * table[a][j]
#   reweight:    probs[a] proportional to policy[cand[a]] * exp(q[a] / temperature)
#   best_reply:  1 on the highest q (ties: the higher policy), 0 elsewhere
#   equilibrium: my mix at the equilibrium of the zero-sum table (regret matching+, 600 rounds, fixed start: uniform)
choose(policy, cand, probs, mode, rng) -> legal index
#   mode as vespasian.model.sampling: "trimmed" drops candidates under 5% of the favourite of probs, "top" takes the favourite,
#   "train" samples probs as they are. Options outside cand are never played.
average_worlds(tables, sigmas) -> (q float[K])      # mean over worlds of each world's q
target(cand, probs) -> (idx int16[K], p float32[K])  # what training stores
```

The training loss on a row with a target (in `vespasian/train/ppo.py`): the policy's probabilities are renormalised over the candidate indices, and the loss is the
KL distance from the target to that renormalised policy, times `weight`, averaged over the rows that have a target. Rows without a target add nothing. Options
outside the candidates are not pushed either way.

### 4.3 The look-ahead engine (Node, `engine/src/lookahead/`)

It never receives a `Game` or a `Battle` of the real game. Its only door:

```js
const la = require('./lookahead').open({calc, encoder, tables, evaluate});
//   evaluate(rows) -> Promise<[{v, top: [[legalIndex, logp], ...]}]>   rows: [{block: Buffer, n, want: 'value' | 'policy' | 'both', m: width}]
//   (the worker implements it with bridge frames, the bot with brain frames; tests with a fake)
la.run(rootText, cfg) -> Promise<result>
//   rootText: JSON text, section 4.4.   cfg: {depth, cand: [legal index], opp_width, worlds, opp_model, max_leaves, budget_ms, seed}
//   result: {cand, worlds: [{opp: [choice string], sigma: [number], table: [[number]]}], rows, steps, ms,
//            skipped: null | 'unsupported:<what>' | 'budget' | 'no-candidates'}
```

Inside, for each world: `sampleHidden` (world.js), `buildWorld` (build.js), the opponent's block from the opponent-seat observer (shadow.js), then the cells
(expand.js). Rules the prototype settled:

- All cells of one world use one seed, `sha256("vespasian/la|" + cfg.seed + "|" + world)`. The rollout's own sampling uses a second stream from the same hash.
- A forced switch that comes up inside a simulated turn is answered by a seeded uniform choice among the legal ones, repeatedly, until both sides owe a move or the
  game is over. (The prototype had a bug here worth knowing: after the last forced switch the loop must stop at once, or it enters a random move for the side that
  now has a move request.)
- A choice the simulated battle refuses gives that cell the root's win chance and is counted.
- A leaf's facts use the player's remaining buckets as they were at the real decision. Nothing learned inside a simulation narrows anything.
- The opponent-seat policy at the root uses the usage prior for its own narrowing of my spreads (what the opponent has really ruled out about me is not tracked in
  version 1).
- A decision in a game where either sheet holds an Illusion user is not looked ahead in version 1 (`unsupported:illusion`): the state reader has known,
  recorded limits there and the facts are 'not computed' anyway.
- Leaves are sent for evaluation as they are ready and awaited together, so one decision needs 2 model round trips at depth 1, 3 at depth 2, 4 at depth 3.

### 4.4 The root text and its two producers

```js
root = {v: 1, side, rules, profile,            // 'p1' | 'p2', 'open' | 'closed', V2 input profile name or null
        team,                                    // my own packed team, sheet order
        input,                                   // calculator input of my view: engine/src/calc/state.js SCHEMA, trueSpreads never set
        request,                                 // my request at this decision
        remaining,                               // {sheetIndex: [bucket index]} my narrowing's snapshot
        observer, shadow,                        // snapshots of my Observer4 and of the opponent-seat Observer4 (new: Observer4.snapshot() / Observer4.restore())
        timers,                                  // what the view fixes about hidden counters: {sheetIndex: {sleepTurnsSeen, confusionTurnsSeen, ...}}
        beliefs}                                 // closed sheets with V2: the believed sets and the set-odds rows; else null
```

- **Producer 1, the battle-free one** (`engine/src/lookahead/root.js`, `fromPlayer(botPlayer)`): from a `BotPlayer` (`engine/src/bot/pipeline.js`), which holds only
  view lines and requests. Used by the Showdown bot, and by V2's closed "believed" seats, which already are `BotPlayer`s.
- **Producer 2, the fast one** (`fromGame(game, side, observer, shadow, narrowing)`, in `engine/src/lookahead_seam.js`): from the worker's open-sheet path, using
  `Game.factInput(side)`, the seat's `Observer4` and its `Narrowing`. This is the only place a real battle is near the look-ahead, and it hands over text.

The opponent-seat observer ("shadow") is an `Observer4` for the other side that is fed **my** view lines, with my own exact-HP lines rewritten to the public
percentage form by Showdown's own rule. It never sees a line I was not shown. In a world, its own Pokémon's exact numbers come from the world's request for that
seat, as an observer's always do.

### 4.5 Bridge frames (only when a seat's depth is above 0)

| Direction | Frame | Meaning |
|---|---|---|
| Python to worker | game frame gains `la: {p1: cfg or null, p2: cfg or null}` | Per-seat play or train block for this game. Absent = today |
| Python to worker | `{t:'la', w, g, s, q, cand, seed, mode: 'play' or 'advice'}` | Look ahead at decision q. In `advice` mode the normal `act` for q follows in the same write and the game goes on at once |
| Worker to Python | VESB frame, head `{t:'la_eval', w, g, s, q, id, n, want, m}` + block | One row to evaluate. Never recorded as a decision, never written to the ring |
| Python to worker | `{t:'la_val', w, q, id, v, top}` | Its win chance and, if asked, its top m options with log-probabilities |
| Worker to Python | `{t:'la_done', w, g, s, q, cand, worlds, rows, steps, ms, skipped}` | The tables. In `play` mode Python then answers `act`; in `advice` mode it stores the target with the step |

The worker makes the root text the moment the `la` frame arrives, before it applies the `act` that follows it, so the look-ahead sees the position the decision was
made in. The worker holds a game's `end` frame until that game's advice look-aheads have reported. A worker that dies loses its games as today. The actor uses its existing
"hold" answer (`None`) for a decide frame that waits for a play-mode look-ahead.

Python side (`vespasian/lookahead/driver.py`), used by the actor and by the bot's brain:

```python
class Driver:
    def __init__(self, seed): ...
    def wants(self, key, cfg, kind, policy) -> bool
    #   key = (game, side, q); cfg = the seat's block or None. True only for kind "turn", depth > 0, a favourite below skip_top_prob,
    #   and in advice mode when advice.picked(run_seed, game, side, round, share)
    def start(self, key, cfg, policy, value, mode) -> dict          # the `la` frame; cand = the top my_width legal indices of policy
    def rows(self) -> list                                           # evaluation rows waiting: (key, id, position, want, m); the actor adds them to its next batch
    def answer(self, key, id, value, logits) -> dict                 # the `la_val` frame
    def done(self, msg) -> tuple
    #   ("act", legal_index, info)        play mode: select.improved + select.choose in the seat's sampling mode
    #   ("target", idx, p, info)          advice mode: select.target of the reweighted policy
    #   ("fallback", reason)              skipped or unsupported: play mode answers from the raw policy as at depth 0, advice mode stores nothing
```

Every batch row keeps a key for check 5.12's counter: a decision's row as today, a look-ahead row as `(game, side, q, "la", id)`.

### 4.6 How it plugs into V2

- **Settings file**: the `look_ahead` block of 4.1 in `models/<name>.json`, validated by `vespasian.lookahead.settings` and called from V2's
  `vespasian.models.load`. `render` puts it under `settings.look_ahead`.
- **Per-seat profiles**: V2's game frame names an input profile per seat (`inputs`). The look-ahead adds `la` per seat beside it. A world built for seat X uses
  seat X's profile: its bucket table for sampling spreads and for the leaf's facts, and its closed mode. The opponent-seat observer in X's world also uses X's
  profile (X imagines the opponent thinking with X's own model and tables).
- **Beliefs (closed sheets)**: the root text carries V2's beliefs for the opponent's Pokémon. World 1 uses the believed set (`believe`'s output), so the look-ahead
  sees the same opponent the facts already describe; further worlds draw a set from the set odds. When a simulated turn reveals nothing new there is nothing to
  update; beliefs are frozen at the real decision, like the buckets.
- **Open-only models (V1 in the benchmark)**: look-ahead works for them in open games like for any model. A V1 seat simply has no `la` block unless a caller gives
  one.

### 4.7 What "no look-ahead" becomes (decision row and check 5.12)

The decision row "Look-ahead at decision time: None" (decisions.md line 61, architecture.md section 6 and row 14, implementation-plan.md line 53) is amended, not
deleted: "Look-ahead is a setting. Depth 0 is the default for training, gates, yardsticks, rating and the benchmark, and at depth 0 every action comes straight from
one forward pass and no battle is copied or stepped, checked as before. Depth 1 to 3 is the look-ahead of docs/think-ahead-plan.md."

Check 5.12 keeps every part at depth 0 and gains two:

- 5.12a to c unchanged: one forward pass per decision, steps equal to the replay's, zero copies, in games whose seats are all at depth 0.
- 5.12d (source scan) changes honestly: the folders `engine/src/lookahead/` and `vespasian/lookahead/` are named as the look-ahead and are exempt from the pattern
  lists; everything else is scanned as today. The worker's require graph may reach `engine/src/lookahead/` only through `engine/src/lookahead_seam.js`, and that file's
  `require` sits inside a branch taken only when a game frame carries a depth above 0. The scan proves that with that one edge removed the graph has zero copy hits.
- 5.12e (new, at run time): a worker and a Python process that have played only depth 0 games have never loaded the look-ahead modules (`require.cache` and
  `sys.modules` are read back at the end of the 5.12 run and through check 9.11's readback).
- 5.12f (new, depth above 0): every model row is either a decision's one pass or a look-ahead row tied to a decision that asked for one; a decision has at most
  `max_leaves` such rows; the real battle of a game is never serialised and its step count still equals the replay's (the copies counted belong to battles the
  look-ahead constructed itself).

## 5. Why the look-ahead cannot see hidden information, and how that is proven

The argument:

1. `la.run` takes a JSON text and a callback. A text cannot carry a reference to the battle. So the look-ahead knows only what is written in the root text.
2. Producer 1 of the root text has no battle at all: it is the bot's pipeline, built from the lines and requests a player is sent.
3. Producer 2 reads the battle through the existing view-limited readers. It is proven equal to producer 1 on real games, byte for byte (check LA2.2). Whatever
   producer 2 writes, a battle-free program writes too, so it holds nothing hidden.
4. Random numbers: world seeds are a hash of the look-ahead seed, never read from the battle. The real battle object is not touched, which is also checked directly.

The checks (Sonnet runs them; all are "0 differences" checks):

| Check | What | Pass |
|---|---|---|
| LA2.1 Door | `engine/src/lookahead/**` requires neither `game.js` nor the bot client, and exports nothing that accepts an object with a `battle` or `sides` property (a runtime guard throws on one). `la.run` given a non-string throws | static scan + unit tests |
| LA2.2 Producer equality | 500 engine games (open sheets, pack teams once V2 is in, else the generator's), every turn decision of both seats: `fromGame(...)` text equals `fromPlayer(...)` text. Games with an Illusion user are left out and counted (they are never looked ahead) | 0 differences in at least 10,000 decisions |
| LA2.3 Twin worlds | Pairs of real games built to differ only in hidden things: same teams and leads, different opponent spreads, different unbrought two, different battle seed. Wherever the two games' view lines and requests are identical up to a decision (at least turn 1, later while they stay identical), the root text and the complete `la.run` result (tables, opponent options, mix) must be identical | 0 differences over at least 2,000 twin decisions; pairs whose views differ are counted and left out |
| LA2.4 Planted leak | A test-only build option makes producer 2 write the true spreads into `input` (the reader's `trueSpreads`). LA2.2 and LA2.3 must both fail on it | both report differences |
| LA2.5 Real battle untouched | Around 1,000 look-aheads in the worker: the real battle's `toJSON` text and its generator's seed are identical before and after; stepcount shows no `toJSON` or `fromJSON` call on the game's own battle | 0 differences |
| LA2.6 Closed sheets (after V2's belief package) | As LA2.2 and LA2.3 in closed games: the root text holds no unrevealed item, ability or move of the opponent's true sheet (compared field by field against the sheet), and twins that differ in unrevealed details give identical results | 0 leaks, 0 differences |

## 6. Files

New, owned by this work:

| Path | Package | What |
|---|---|---|
| `vespasian/lookahead/__init__.py`, `settings.py` | LA0 | The settings block: defaults, limits, validation, per-seat resolution |
| `vespasian/lookahead/select.py` | LA0 | Section 4.2 |
| `engine/src/lookahead/world.js` | LA1 | `sampleHidden(root, rng) -> hidden` |
| `engine/src/lookahead/build.js` | LA1 | `buildWorld(root, hidden, seed) -> {battle} or {unsupported: [..]}` |
| `engine/src/harness/lookahead_fidelity.js`, `engine/tools/lookahead_fidelity.js` | LA1 | The faithfulness harness (outside the worker's require graph) |
| `engine/src/lookahead/shadow.js`, `root.js` | LA2 | Opponent-seat observer; root text producer 1 |
| `engine/src/harness/lookahead_leak.js`, `engine/tools/lookahead_leak.js` | LA2 | Checks LA2.2 to LA2.6 |
| `engine/src/lookahead/expand.js`, `index.js` | LA3 | Cells, rollouts, `open` / `run` |
| `engine/src/lookahead_seam.js` | LA4 | Producer 2 and the worker's one guarded `require` |
| `vespasian/lookahead/driver.py` | LA4 | Actor-side bookkeeping: pending look-aheads, evaluation rows, `la_done` handling |
| `vespasian/league/compare.py` | LA4 | `python -m vespasian.league.compare`: model X at depth d against model Y at depth e, team-swapped pairs, interval |
| `vespasian/lookahead/advice.py` | LA6 | Which decisions get advice; target records |
| `vespasian/lookahead/checks.py`, `vespasian/verify/thresholds_la.py` | LA7 | The checks of section 8 and their marks |
| `engine/test/lookahead_*.test.js`, `tests/lookahead/` | each | Tests, written first |
| `docs/verification/look-ahead/*.md`, `docs/look-ahead.md` | LA7 | Records and the user page |

Seams in existing files (each a few lines, each a no-op without a look-ahead block):

| File | Package | Change |
|---|---|---|
| `engine/src/obs4/index.js` | LA2 | `Observer4.snapshot()` and `Observer4.restore(snapshot)` (plain JSON; nothing else changes) |
| `engine/src/worker.js` | LA4 | On a game frame with `la`: load the seam, keep a shadow observer per look-ahead seat, route `la` and `la_val` frames to it, hold `end` for outstanding advice |
| `vespasian/bridge/server.py` | LA4 | Pass `la_eval` and `la_done` frames to the actor; send `la` and `la_val` |
| `vespasian/selfplay/actor.py` | LA4, LA6 | After the forward pass, hand decisions of look-ahead seats to the driver; evaluation rows join the next batch with their own key kind |
| `vespasian/league/play.py` | LA4 | `play_games(..., look_ahead={"A": cfg or None, "B": cfg or None})` |
| `vespasian/models/__init__.py` (V2) | LA0 | Accept and render the `look_ahead` block |
| `engine/src/bot/client.js`, `vespasian/bot/brain.py` | LA5 | The bot's evaluate callback and the brain's `la` handling |
| `vespasian/model5/pack.py`, `layout.py`, `vespasian/train/ppo.py`, `vespasian/selfplay/learner.py` | LA6 | Optional target arrays in ring records; the extra loss |
| `vespasian/model5/onepass.py`, `engine/src/stepcount.js` | LA4 | Section 4.7 |

Merging with V2: LA0, LA1 and LA3 touch no file V2 touches. LA2 needs V2's belief package only for the closed-sheet parts (LA2.6 and the `beliefs` field), which are
written behind "if the profile has beliefs". LA4 is written against V2's worker seam (`inputs` per seat, `profiles`), so it starts after V2's wave 3 is merged into
this branch. Until then LA0 to LA3 proceed on V1's paths.

## 7. Work packages for Opus

Order: LA0, LA1 and LA2 in parallel; LA3 when LA1 and LA2 are in; LA4; then LA5 and LA6 in parallel; LA7 last. Each package writes its tests first and its record
in `docs/verification/look-ahead/`.

### LA0 Settings and the looked-ahead policy

Tests first: defaults and every limit (one value inside, one outside each); a file with no block renders with an unchanged hash; `improved` on hand-made tables
(dominant row gets nearly all the weight at low temperature; equal rows return the renormalised policy; `best_reply` tie rule; `equilibrium` on rock-paper-scissors
gives thirds within 0.01 and on a table with a dominant row gives that row); `choose` never returns an option outside the candidates; `target` round trip.
Done when: all pass, and `select.py` imports nothing but numpy.

### LA1 Worlds: sampling and building (the hardest package)

`sampleHidden(root, rng)` and `buildWorld(root, hidden, seed)` as in 3.3 and 4.3. The builder makes a fresh battle from my team and the opponent's sheet with the
sampled spreads, enters the team choices that put the right Pokémon in the right places, then sets the visible state from `root.input` and the observers: species
and form (Mega), HP, status, boosts, items and their used-up state, abilities, moves and PP (my own from the request; the opponent's as full PP minus the uses the view has shown), every volatile in the calculator's schema with its counters, turns on
the field, the field and both sides' conditions with their turns left, Mega used, fainted Pokémon, the turn number. Anything in the view that it has no rule for
(a volatile, a side or slot condition, an ability state) makes it return `unsupported` with the name; it never guesses.

Tests first:
- LA1.1 View round trip: for every world built, `readState(world, me)` equals `root.input` on every field, and the legal list of the world's request for me equals
  the real legal list. 0 differences over 20,000 decisions of 500 games; unsupported decisions counted apart.
- LA1.2 Sampling: spreads come only from the remaining buckets and with the right weights (chi-square over 100,000 draws on 5 fixed positions); the brought four
  always include every seen Pokémon; sampled HP always shows the root's percentage; with the same seed the same world, byte for byte.
- LA1.3 Faithfulness, with the copied true battle as the reference (harness only): hidden := the truth, world seed := the real battle's generator state. Entering
  the choices really made must reproduce the real game's next view lines for both seats.
Done when: LA1.1 has 0 differences; unsupported decisions are at most 5% of turn decisions, listed by cause; LA1.3 reproduces at least 97% of turns exactly on
supported decisions, every mismatch class listed with one example. If LA1.3 or the 5% is missed, stop and report; do not lower the marks.

### LA2 Shadow observer, root text, leak checks

Tests first: LA2.1 to LA2.5 of section 5 (LA2.6 when V2's belief package is merged); shadow equality: with the truth given as the world, the shadow's block for
the opponent's seat equals the true opponent's block computed with the prior narrowing, in at least 99% of 10,000 turn decisions, differences listed by cause;
`Observer4.restore(o.snapshot())` then the same lines gives the same observations as `o` (0 differences over 200 games).
Done when: all of the above pass, including the planted leak being caught.

### LA3 The engine

`open` and `run` as in 4.3, depth 1 to 3, worlds, `max_leaves`, `budget_ms`, the skip reasons. Tests first, with a fake `evaluate` (values from a seeded hash of
the block): same root text, seed and settings give the same result, byte for byte; row counts match the formulas (depth 1: at most K x M per world plus 1 for the
opponent's seat; each further depth at most 2 more per cell); common seed across cells (two cells with the same choices give the same leaf); the forced-switch loop
stops at the first move request (the prototype's bug, as a scripted scenario); a refused choice takes the root value; `max_leaves` and `budget_ms` stop cleanly; a
finished game needs no row. Then one integration test with the real encoder and calculator on 50 positions.
Done when: all pass and a 200-decision run with the real model matches a pure reference written in the test (a plain loop over cells, no batching) on every table.

### LA4 Play: worker, bridge, actor, league

The frames of 4.5, per-seat blocks, `play_games(look_ahead=...)`, `compare.py`, the 5.12 changes of 4.7. Tests first:
- Depth 0 identity (section 8, V1).
- A 20-pair match, depth 1 against depth 0, runs to the end with 0 crashed or lost games; every look-ahead decision's played option is among its candidates; the
  recorded tables replay to the same looked-ahead policy.
- Restart reproducibility: the same schedule and seed give the same game records at depth 1 (evaluation games are reproducible today, A14; they stay so).
- Worker killed mid look-ahead: its games are replayed as today, nothing hangs.
Done when: these pass and section 8's V1, V3 and V4 pass.

### LA5 The bot

The bot's pipeline already is producer 1. `client.js` gives the engine an `evaluate` over the brain connection; `brain.py` answers evaluation rows and makes the
final choice with `select`. `budget_ms` defaults to 5000 for the bot. The chat line keeps reporting the raw model's win chance; `odds.jsonl` gains the table.
Tests first: against the local server and the scripted stand-in player, 20 games at depth 2 with 0 errors, 0 timeouts and every move sent inside the budget; with
the budget set to 1 ms every move still arrives and comes from the raw policy; check 8.4's "same inputs as training" still passes for the decision's own block.
Done when: these pass.

### LA6 Training: advice mode

`advice.py`: a learner's turn decision gets advice when `sha256("vespasian/la/advice|run seed|game id|side|round")` as a fraction is below `share`, so the choice
does not use the acting random stream. The actor sends `la` in `advice` mode with the `act`; the target is stored with the step when `la_done` arrives; ring records
gain the optional arrays; the learner adds the loss of 4.2. With `train.depth` 0 the ring layout, the loss and every byte written are today's.
Tests first:
- The acting path is untouched: the function that samples the learner's action gets the same policy, the same mode and the same random state with share 0.2 as
  with share 0 (unit test on recorded decisions). If the actor's draws are reproducible per game today (the builder checks and records which), also: a fixed
  schedule played with "train" sampling gives the same game records with share 0.2 as with share 0.
- Unit test of the loss on hand-made logits; rows without a target contribute exactly 0; a batch with no targets gives a loss bit-equal to today's.
- `pack5` / `unpack5` round trip with and without targets; an old-layout record still reads.
- LA6.4 Training smoke in the cloud (tiny model, top-25 pool, 20 minutes each, same seed): depth 0; depth 1 share 0.05; depth 1 share 0.25. No crash, no
  not-a-number, target rows arrive for the expected share within 1 percentage point, the extra loss falls over the run, decisions per second recorded for the
  slowdown table.
Done when: all pass. Strength is not a done-when here; rule T in section 9 decides whether the mode is used.

### LA7 Verification, records, user page

Sonnet runs section 8 from a clean checkout and writes the records. Opus (or Fable) merges decision rows into `docs/decisions.md`, amends architecture.md section 6
and row 14 and implementation-plan.md's row as in 4.7, and writes `docs/look-ahead.md` (one page: what it is, the settings, the commands, the Mac list).

## 8. Sonnet's verification checks

Marks are fixed here. A check that misses its mark is reported as failed; nobody adjusts the mark.

| Check | What | Mark |
|---|---|---|
| V1 Depth 0 identity | (a) With no `look_ahead` block and with both depths 0, compared with the V2 commit this branch started from: the golden game fixture; the records of 200 scheduled evaluation games; the ring record bytes (`pack5`) of 100 fixed trajectories; the weights after one PPO update on a fixed rollout with a fixed seed on the CPU; every frame of a recorded 20-game bridge session. (b) 5.12a to e pass. (c) No frame gains a field | every sha256 equal; 0 look-ahead modules loaded |
| V2 Leak proof | LA2.1 to LA2.5 (and LA2.6 once V2's beliefs are in), run from a clean checkout, with the planted leak caught | as in section 5 |
| V3 Faithfulness | LA1.1 and LA1.3 | 0 differences; at least 97% of turns; unsupported at most 5% |
| V4 Strength in the cloud | Train the 944k stand-in for 2 hours as in this plan's scratch run (width 96, 2 layers, top-25 pool, seed 7710321). With the product code, 300 team-swapped pairs each, fresh seed: depth 1 against depth 0; depth 2 against depth 0; depth 2 against depth 1 | Depth 1: at least 58% with the interval's lower end above 53% (the prototype gave 66.3%, interval 63.1 to 69.6, at 105 minutes; a product build far below it has lost something, most likely faithfulness). Depth 2 against depth 0: at least 58%. Depth 2 against depth 1: reported, no mark |
| V5 Speed table | The table of 3.1 and the per-decision wall times of 3.2 with the product code, quiet machine | Depth 1 at most 0.20 s per decision one game at a time (prototype 0.13 s); depth 3 at most 0.75 s. Reported beside the prototype's numbers |
| V6 Training smoke | LA6.4 | as written there |
| V7 Bot | LA5's tests against the local server | 0 errors, 0 timeouts |
| V8 Determinism | The same look-ahead decision (root text, seed, settings, weights) run 3 times in separate processes gives identical tables | identical |

## 9. Stop rules: when look-ahead is not worth shipping

Decided now, before the Mac results exist.

- **Rule P (play), per depth.** On the M1, with the final V1 weights (and again with V2's when they exist): `compare` at depth d against the same weights at depth
  0, 500 team-swapped pairs, open sheets, held-out teams. Depth d is worth shipping in play only if it scores **at least 55% with the interval's lower end above
  50%**. That is the project's own promotion mark. If depth 1 fails, look-ahead is not shipped for play at all and the default stays 0 everywhere.
- **Rule D (deeper).** Depth d + 1 becomes the recommended play depth over depth d only if it beats depth d **directly** with the lower end above 50% over 500
  pairs. Otherwise the shallower depth is the recommendation and the deeper one stays a setting nobody is told to use. On the evidence here that is the likely fate of
  depth 3 and of depth 2 as well (mark F3).
- **Rule T (training).** Two training runs from the same seed and for the same wall-clock time on the M1 (at least 12 hours each), one with `train.depth` 0 and one
  with `train.depth` 1, share 0.05. The advised run's final snapshot, **played at depth 0**, must score at least 55% with the lower end above 50% against the
  unadvised run's final snapshot over 500 pairs. If not, the training mode stays off and is recorded as tried and not helpful. A cheaper first look that can be done
  in the cloud is in section 10; it cannot replace this.
- **Rule C (cost).** If a look-ahead decision at the chosen depth takes more than 2 seconds on the M1 at the 90th percentile, the depth is lowered until it does
  not.
- **Rule L (leak).** Any difference in V2's checks stops everything until it is explained. There is no "small leak".

## 10. What cannot be proven without V1's weights and the M1, and the Mac test list

Cannot be known from the cloud:

1. Whether a strong 5M model gains as much as the weak 944k stand-in did. A sharper policy and a better value leave less to find, or make the leaves more
   trustworthy; both are plausible.
2. Real seconds per move and the training slowdown on the M1, heat included. Section 3.2 and 3.7 are estimates.
3. Whether advice in training helps (rule T).
4. Closed-sheet strength: V2's beliefs did not exist when this was written.

Mac list, in order, each a single command from `docs/look-ahead.md`:

1. `compare` V1 at depth 1 against V1 at depth 0, 500 pairs. About 1,000 games with about 6,000 look-ahead decisions: roughly 10 to 15 minutes. Apply rule P.
2. If it passes: depth 2 against depth 0 and depth 2 against depth 1, 500 pairs each. Apply rules P and D. Depth 3 only if depth 2 passed rule D.
3. The speed table (check V5's command) on mains power, and again after 30 minutes of load. Apply rule C.
4. The bot in local mode at the recommended depth: play five games by hand, read `odds.jsonl`.
5. V1 at the recommended depth against the max-damage bot and, when V2 exists, V2 at depth 0 against V1 at the recommended depth (report only: it shows how much of
   V2's edge a look-ahead on V1 would cancel).
6. A 30-minute training run with `train.depth` 1, share 0.05, and one with share 0: compare decisions per second and temperature behaviour with the table in 3.7.
7. Rule T's two 12-hour runs, only if Akhil wants the training mode judged.

A cheaper cloud look at rule T's question, if wanted before spending Mac days: two stand-in runs of 3 hours each with the product code, advice off and on, three
seeds each, final snapshots compared at depth 0 over 300 pairs per seed. It would cost about 20 container hours and still only speak for the small model.

## 11. Risks

| Risk | What limits it |
|---|---|
| The rebuilt world is not faithful enough and the strength seen with copied battles does not carry over | LA1.3 measures it against the copy before anything is built on it; V4 repeats the strength test with the product code; unsupported states fall back to depth 0 |
| A leak through a new field someone adds to the root text later | LA2.2 and LA2.3 run in the ordinary test suite on a small sample, and in full in `verify` |
| The gain is a small-model effect | Rule P on the real weights decides, not this plan's numbers |
| Advice in training does nothing or hurts | It is off by default, cannot change the acting path, and rule T decides |
| Depth above 0 slips into a gate or the benchmark and changes what "V2 beats V1" means | Gate, yardstick, rating and benchmark ignore `play.depth` unless a caller passes it; the result files record each seat's depth |
| Heat and memory on the M1 when many worlds are alive | `max_leaves`, one world by default, worlds are dropped as soon as their cells are evaluated; the Mac list's step 3 |
| The opponent really does not play like the model's own policy from its seat (a human on Showdown) | `opp_width` and the `equilibrium` rule are settings; the bot's games are logged with their tables so this can be studied |
| Merge conflicts with V2 | New files except the listed seams; LA4 starts after V2's wave 3 |
| The stand-in comparison used the true opponent's own block for the opponent's mix (the product computes it in the sampled world) | The prediction-head variant, which does not use it, scored within the noise of it (68.0 against 70.0); V4 re-measures with the product code |

## 12. Questions for Akhil (only where the goal would change)

1. **Does look-ahead count for the publish rule?** Today the plan keeps "V2 scores at least 550 of 1,000 against V1" as raw model against raw model, and treats
   look-ahead as an extra on top for the bot. If you would accept "V2 with look-ahead against V1 without", say so, because it makes the benchmark much easier to
   pass and changes what V2's number means. The plan's default is no.
2. **Is it worth Mac days to judge the training mode (rule T)?** The play mode can be judged in under an hour on the Mac. The training mode needs two 12-hour runs,
   and the small test here did not show a gain.

## 13. Prototype notes for the builders

The prototypes are scratch code and are not in the repository. What they did, so that the product can be compared with them:

- Worlds: `Battle.fromJSON(JSON.stringify(real.toJSON()))`, then for the opponent's side: seen Pokémon got a spread sampled from the viewer's remaining buckets
  (bucket by weight, member uniformly), stats recomputed with `battle.spreadModify`, HP set to the middle of the values showing the same percentage; unseen
  positions got a new `Pokemon` made from a randomly chosen unseen sheet entry. The seed was replaced with `new PRNG(...)`. Hidden counters were left as they were
  (a known gap of the prototype, covered by the product's builder).
- Leaf observation: a deep copy of the seat's `Observer4` (prototype: a generic object copy; product: `snapshot` / `restore`), fed `viewLines` of the lines the
  simulated turn added to the log; facts from `readState(world, side)` and `factsText` with the seat's real narrowing; the Rust encoder as in the worker.
- Opponent mix: the real opponent's policy at the same decision (possible in self-play; replaced by the shadow observer in the product).
- Batching: every evaluation was a promise; all promises pending at the end of an event-loop turn went to the model in one batch.
- Regret matching+ for the equilibrium: 600 rounds, linear averaging, uniform start.
- Per-decision counts at the 60-minute snapshot, for sanity checks: 80 legal options on average, 5.9 look-ahead decisions per seat per game, 15.3 rows at depth 1.
