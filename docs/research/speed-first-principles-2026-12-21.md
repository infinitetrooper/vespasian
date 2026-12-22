# Making self-play training faster: a first-principles review

Date: 2026-12-21. Written by an outside reviewer brought in fresh. Not committed.

**What this is.** A proposal for how to make Vespasian's training loop faster, written as if none of the project's rules existed. Every idea says which existing rule it would break, so the rules can be added back afterwards.

**The short version.**

1. The machine is short of **CPU**, not just GPU. With the learner running, the Mac delivers the work of only about **3 quiet performance cores**. Each decision costs about **8.5 ms** of such a core. That caps the system near 365 decisions/s even with perfect scheduling. It reaches about 300. The busy CPU also slows the learner itself, from 17.6 s per update to 25–29 s. The target of 456 is out of reach until the work per decision falls.
2. **More than half of that CPU work is the fact calculator** (about 3.6 ms of the 6.5 ms a worker spends per decision, and it drives the narrowing cost too). It spends about 12,000 processor cycles per damage computation. That is slow for integer arithmetic. A profile shows why: memory allocation, a slow hash, clock reads, and a per-roll loop. **Making the calculator's inner loop faster, with identical outputs, is the biggest lever on the CPU side.** I estimate 2.5–3× on facts.
3. **A fact cache is a weaker lever than it looks.** I measured it. In games played with random moves, at most about 55% of facts repeat an earlier answer, and a simple exact cache key hits only 2–4%. A cache alone would not reach 456.
4. **The four efficiency cores add only 10%.** Eight workers produce 1,235 fact-decisions/s; four produce 1,119. Five workers beat eight in a system trial (315 against 298). But re-arranging cores and priorities alone gains only about 5%: I tried two layouts and the learner stayed at 25–26 s per update in both.
5. **The learner is the real limit: 506 decisions/s on a quiet machine** (453 samples/s), and only 280–345 inside the busy system. Two cheap changes lift it: fixed tensor shapes (up to +16%, same maths) and minibatch 1,024 (+19% quiet, more under load; changes the maths slightly). Together they are worth as much as the faster calculator.
6. **Heat costs about 18% of CPU speed within six minutes**, before the GPU adds its own heat. A fan under the laptop is the cheapest speed-up on the list.
7. **The target itself is questionable.** E₀ = 651.6 was measured with a stand-in model and no fact work. The real learner cannot exceed 506 even alone. "Decisions per second" is a proxy. The thing that matters is how fast the agent gets stronger per hour.

**Expected result of the recommended plan:** about **420–450 decisions/s** with no change to what the model sees or how it learns (a faster calculator, fixed learner shapes, better core layout; re-verification only). That is just short of 456. About **500–540** with minibatch 1,024 as well. About **540–600** with cooling on top. The faster calculator **alone** reaches only about 360–400. All figures are estimates with roughly ±15% uncertainty; the biggest unknown is how much the learner speeds up once the CPU is less busy.

---

## Terms used

- **Decision**: one move choice by one player (a turn or a team preview) that had more than one legal option.
- **Worker**: one Node.js process running many Showdown games.
- **Facts**: the damage ranges, knock-out chances and speed comparisons computed for the model at each decision by the Rust calculator.
- **Computation**: one full damage calculation for one attacker, move, target and one guess at the hidden stats. Each produces 16 damage values and 16 critical-hit values.
- **Narrowing**: ruling out guesses about the opponent's hidden stats from what was observed in the game.
- **Actor**: the Python code that runs the model to pick moves for the games.
- **Learner**: the Python process that trains the model with PPO.
- **Update**: one round of training on 8,192 decisions. Today that is 2 passes, each cut into 16 minibatches of 512, so 32 optimizer steps.
- **Performance core / efficiency core (P-core / E-core)**: the M1 has 4 fast cores and 4 slow, low-power cores.
- **QoS**: macOS's priority label for a thread. It decides which threads get the fast cores.
- **Quiet**: measured alone on an otherwise idle, cool machine.

---

## (a) Where the time goes

I re-derived these from the raw files, not from the earlier summaries. Sources are named in each table. New measurements made for this review are in `runs/phase-5/speed-proposal-2026-12-21/`.

### Table 1. CPU cost of one decision

"Quiet P-core" is the cost on one fast core with nothing else running. "In the system" is what the same work costs while everything runs at once. The system cost is higher because threads are pushed onto slow cores and the chip slows itself down when hot.

| Step | Quiet P-core (ms) | In the system, learner training (ms) | Share of quiet cost |
|---|---|---|---|
| Facts: the Rust calculator, one call per decision | ~3.6 | 7.9–13.1 | 42% |
| Narrowing, between decisions | ~0.9 | 2.7–4.8 | 11% |
| Encoder (Rust) | ~0.45 | 1.0–1.6 | 5% |
| Showdown simulator | ~0.7 | (in "rest": 2.4–2.6) | 8% |
| Observer, framing, sockets, other worker code | ~0.9 | (in "rest") | 11% |
| **Worker total** | **~6.5** | **14–21** | **76%** |
| Actor forward pass on the CPU (one thread) | 0.52 | 1.45–1.87 | 6% |
| Learner's own CPU thread (it feeds the GPU) | ~1.5 | ~1.5 | 18% |
| **All CPU work per decision** | **~8.5** | | 100% |

Sources and how I got them:
- In-system worker costs: `worker_stats.json` of trials t6–t10 and of my trial s1. For example t6 (GPU actor, learner training): facts 9.5 ms, narrowing 3.2, encoder 1.16. Trial t8: 13.1, 4.4, 1.6.
- Each decision needs about **733 computations** and yields about 54 facts (same files).
- Quiet cost per computation: **3.7–4.0 µs** (`corescale-burst.txt`, 1–4 processes). In the system it is 8.6–17.8 µs. So 733 × 3.9 µs ≈ 2.9 ms, plus about 0.7 ms of assembly and odds.
- Quiet narrowing and encoder: scaled from trial t5 (the least loaded trial) by the same ratio as facts. These two are estimates.
- Actor: `infer_alone.json` (CPU, 1 thread: 0.52 ms per row at 32–512 rows) against `calls.jsonl` of t2 (1.77 ms per row) and s1 (1.45).
- Learner thread: 0.70–0.78 of a core in every trial (`monitor.jsonl`), spread over the decisions of one update.

**Check of the headline numbers I was given.** They hold: 271 (baseline), 298 (CPU actor), 410 and 476 (no training), 17.6 s per update alone and 28–29 s in the system, about 15–21 ms of Node CPU per decision. One addition: the actor's forward pass costs **3.4× more per row inside the system** than alone (1.77 ms against 0.52), because its thread is fighting the workers for fast cores.

### Table 2. What the CPU can deliver

Measured with the project's own fact benchmark (`calc_bench.js`: simulator + facts + narrowing, one process each).

| Setup | Fact-decisions/s | Reading |
|---|---|---|
| 1 process | 314 | one fast core |
| 2 processes | 597 | |
| 4 processes | 1,119 | the four fast cores |
| 6 processes | 1,196 | |
| 8 processes | 1,235 | **the four slow cores add 10%** |
| 4 processes, minute 1 → minute 6 | 997 → 920 | **heat: −18% from the burst figure, CPU only** |

Files: `corescale-burst.txt`, `corescale-soak4.txt`.

So the Mac is worth about 4.4 fast cores in a short burst, about 3.6 after six minutes of CPU-only load, and about **3.0–3.1 when the GPU is training as well**. That last figure comes from trials t2 and s1: add up the quiet cost of everything they got done per second and you get about 3 cores' worth.

### Table 3. One learner step (minibatch of 512), quiet machine

| Measurement | ms per step | Reading |
|---|---|---|
| A normal step (new minibatch each time) | 540 | 32 of these = 17.3 s per update, matching the 17.5 s benchmark |
| The same minibatch repeated (tensor shapes never change) | 454 | **changing shapes cost 16%** |
| Forward pass only | 186 | 34% of the step; backward pass, clipping and Adam are the other 66% |
| Without the opponent-prediction head | 468 | that head costs 13% |
| Full precision (fp32) instead of fp16 | 585 | fp16 only saves 8% |
| Minibatch 1,024 | 897 | **19% more samples per second** than 512 |
| Minibatch 2,048 | 2,655 | slower per sample than 512; do not use |

File: `learner_steps.json`.

Two more facts about the learner:
- Its ceiling alone is **453 samples/s** (`bench-learner-2026-12-21`). Decisions ≈ 1.117 × samples, so the learner can never take more than about **506 decisions/s** as it is built today.
- On the GPU the model's forward pass costs 0.33–0.40 ms per position. On four CPU threads it costs 0.37 ms. **The GPU is barely faster than the CPU for this model.** The model is made of many small lookups and index operations, which Apple's GPU backend handles poorly. A rough count of the arithmetic says the GPU should manage a step in 150–250 ms, not 540.

### Table 4. Why the system gets 300 and not 456

| Limit | Decisions/s | Why |
|---|---|---|
| Learner alone, quiet | 506 | Table 3 |
| Games alone, no training, CPU actor (t4) | 476 | all CPU used by the games |
| CPU budget with the learner running, perfect scheduling | ~365 | 3.1 cores ÷ 8.5 ms |
| Learner inside the system (25–29 s per update) | 280–345 | the busy CPU slows the learner |
| Measured | 271–315 | |

The target of 456 sits above the CPU budget. No amount of re-arranging gets there: my two re-arranged trials gave 315 and 301. The work per decision has to fall.

**Why the learner slows down inside the system.** The learner needs one CPU thread to feed the GPU. Earlier contention tests showed its update time growing with the number of other busy cores: 17.6 s alone, 22.1 s with 4 busy cores, 24.0 s with 8 (files `contend/c0`, `c4`, `c1`). That is about 1.1 s per busy core. In my trials the learner had the highest priority and at most four other threads wanting fast cores, and it still took 25–26 s. So the cause is mostly **not** scheduling. The likely cause is heat and power: the four fast cores share one clock speed, and the chip lowers it when the package is hot. The fact work in those same trials ran at 2.2× its quiet cost even on fast cores, which fits. I could not measure clock speed directly (it needs admin rights). The practical reading is the same either way: **every millisecond of CPU work removed per decision also makes the learner faster.**

---

## (b) What is essential and what is just how it is done today

### Essential for training to produce a strong agent

| What | Why it cannot go |
|---|---|
| Games played by the real Showdown engine under the real rules | Strength only transfers to real play if the game is the real game. |
| The model sees only what a player is allowed to see | Otherwise it learns to use information it will not have. |
| The facts' **values** are exact, or marked "not computed" | The model leans on them. A false fact teaches a false lesson. |
| The same observation content in training and in play | The model can only use at play time what it was trained on. |
| Data that comes from the current policy, or one or two versions back | PPO's maths assumes the data was produced by (nearly) the policy being improved. |
| The probability of each chosen move, recorded when it was chosen | PPO's update is built on it. |
| Win/loss rewards and both seats' experience | This is the learning signal. |
| A mix of opponents (itself and past versions) | Stops the agent chasing its own tail. |
| A model with enough capacity, scoring moves by what they are | This is what lets a small model generalise across Pokémon and moves. |
| Honest evaluation (the gate, swapped teams, the yardstick bots) | Without it you cannot tell whether training is working. |
| Enough fresh decisions **and** enough gradient steps per hour | Learning needs both. Either one alone can be the bottleneck. |

### Not essential (it is how things are done now)

| What | Why it is incidental |
|---|---|
| Facts recomputed from nothing at every decision ("uncached") | Only the values matter, not how they were reached. |
| How the calculator is written inside | Any code that gives identical outputs is as good. |
| The calculator timing itself with clock reads during training | Bookkeeping. About 4% of worker CPU. |
| Eight workers, all at default priority | A Phase 0 choice made before workers carried fact work. The slow cores add 10%. |
| The actor running on the GPU, inside the bridge's main thread | A layout choice. The GPU is the learner's scarce resource. |
| Minibatch of exactly 512 | A tuning value. The decided range was 512–1,024. |
| Exactly 2 passes | A tuning value that trades fresh data against re-use. |
| Tensor shapes that change every minibatch | A side effect of an optimisation. Costs 16%. |
| fp16 | Saves 8%. Fine to keep, not important. |
| The opponent-prediction head | A learning aid, not part of the agent's play. Costs 13% of the learner. Whether it pays for itself is an empirical question. |
| "Decisions per second ≥ 0.70 × E₀" as the goal | A proxy for learning speed, tied to a baseline from a different system. See proposal 14. |

---

## (c) Proposals, ranked

Fields: **Gain** (with the reasoning), **Effort**, **Risk to learning**, **Changes the maths?**, **Breaks**.

"Breaks" cites the project's own IDs: B5 (8 workers, TCP, 2 passes), B6 (PyTorch on the GPU, ~5M model, fp16, minibatch 512–1,024), B7 amended (our Rust calculator; caching only if needed and proven identical), B8 (all cores, default priority), C9 (opponent prediction), C10/C11 (which facts), C18 and checks 3.7, 3.18, 5.3, 5.14, 9.2.

### Group 1: same observations, same learning maths

**1. Make the fact calculator's inner loop faster, outputs identical.**
- *Gain:* the largest on the CPU side. Facts are 42% of all CPU work and narrowing (which uses the same calculator) another 11%. A 12-second profile of the fact benchmark (`calc_bench_sample.txt`) shows: the per-roll function `after_roll` alone is 15% of the whole process; memory allocation and freeing is another 15%; reading the clock is 4%; Rust's default (slow, attack-resistant) hash and per-guess copies of Pokémon state also show up. One computation costs about 12,000 cycles. Removing allocation from the hot loop, computing the 16 rolls together, using a fast hash, and sharing the work that does not depend on the guessed stat should give **2.5–3× on facts** (3.6 → ~1.3 ms) and about 2× on narrowing. Worker cost falls from 6.5 to about 3.5 ms. System effect: the CPU budget rises from ~365 to ~560 decisions/s. The learner then sets the pace. It speeds up too, because the CPU is less busy: to about 22–24 s per update by the rule in section (d). That gives **about 360–400 decisions/s** from this change alone. It is necessary but not sufficient: the learner changes (proposals 4 and 7) are needed beside it.
- *Effort:* medium to high. A few days of careful Rust work, then the full Phase 3 verification again.
- *Risk to learning:* none if the verification passes, because outputs are identical.
- *Changes the maths?* No.
- *Breaks:* no decision. It does reopen Phase 3, which main records as verified (75 of 75): the build hash and manifest change, and every exactness check (the 2,000,000-case differential test, real-game attacks, narrowing, 3.7) must be run again. It also breaks this review's own rule not to touch `calc/`.

**2. Switch the calculator's clock counters off during training.**
- *Gain:* about 3–4% of worker CPU (`mach_absolute_time` is 3.8% of samples in the profile). About +10 decisions/s.
- *Effort:* trivial. One flag (`costCounters`).
- *Risk / maths:* none. The code's own comment says the counters change no value.
- *Breaks:* nothing. Check 3.7's report needs the cost split, so keep the counters on for benchmarks only.

**3. Put the right work on the right cores.**
Three parts:
  - (a) Run the actor on the CPU, so the GPU belongs to the learner. *Measured:* +10% (271 → 298, t1 vs t2). The learner alone slows from 17.6 s to 30 s when GPU inference runs beside it (c3).
  - (b) Use 4–5 workers, not 8. *Measured:* 5 workers gave **315** against 298 for 8 (trial s1 vs t2), because the slow cores add little and the extra workers steal fast cores from the learner and actor.
  - (c) Give the learner's thread and the actor the highest priority. *Measured:* little effect by itself. In trial s1 (5 workers) and s2 (3 normal workers + 3 confined to the slow cores: 301) the learner stayed at 25–26 s and the actor at 1.5 ms per row. Heat, not priority, seems to be the limit (section a).
- *Gain overall:* **about +5% today (315 measured).** It matters more later: after proposal 1 the workers need only about 2 cores, and running 4–5 workers instead of 8 then keeps the slow cores idle and the chip cooler.
- *Effort:* low to medium.
- *Risk / maths:* none. Game results and training data are the same kind as before.
- *Breaks:* B5 (8 workers), B8 (default priority, no `taskpolicy`), B6 and architecture §7 (actor on the GPU, batches of 256–512), the Phase 2 runner layout (actor in the main process), and the asserts in 5.3 and 9.2 that the settings equal Phase 0's.

**4. Keep the learner's tensor shapes fixed.**
- *What:* inside the model, only the rows that matter are computed, so their count differs in every minibatch. Apple's GPU backend rebuilds its internal program for every new shape. Rounding those counts up to a few fixed sizes, with the extra rows masked out, removes that.
- *Gain:* up to **+16% learner speed** (540 → 454 ms per step, measured by repeating one minibatch). Padding costs a little, so expect +10–14%. The learner ceiling moves from 506 to about 560–580. It should also stop the GPU memory growth that needed the cache-release fix.
- *Effort:* low to medium.
- *Risk:* none. Masked rows change no output.
- *Changes the maths?* No. Results match to rounding. The identity proof (5.14) is run again.
- *Breaks:* nothing.

**5. Build the next batch while the current one trains (prefetch).**
- *Gain:* small: +2.5% (305 vs 298, t8 vs t2). It hides the 0.7–1.7 s of batch preparation.
- *Effort:* done already behind a flag.
- *Risk:* very low. Training data may be one model version older.
- *Changes the maths?* Slightly (data age).
- *Breaks:* the decision "Phase 5 B: prefetching the next batch not adopted".

**6. A fact cache across decisions (memoisation).**
- *What:* keep each matchup's answer and reuse it while nothing it depends on has changed.
- *Gain:* **smaller than expected.** I measured it on 119 games played with random moves (`factcache_hitrate.js`, `peek3.js`):
  - 68% of facts are for a matchup already computed earlier in the same game.
  - For those, the damage range was unchanged 80% of the time. So at most **about 55% of all facts** could come from a cache.
  - Simple exact cache keys hit only **2–4%**, because boosts, items, the other active Pokémon, remaining guesses and Mega state change constantly under random play.
  - A cache keyed on exactly what each computation read (the calculator already tracks this for stats) would land in between. My estimate is 30–45% early in training, when play is close to random, and more later.
  - Team preview facts are 27% of all facts and never repeat.
  So a cache gives at most about **1.4–1.8× on facts**, against 2.5–3× for proposal 1. On its own it would bring the system to roughly 330–350. That is not enough for 456.
- *Effort:* high. The cache key must provably contain everything the answer depends on, and check 3.18 demands bit-for-bit equality over 2,000,000 decisions plus a permanent audit during training.
- *Risk:* a wrong cache entry is a false fact. The audit exists to catch that.
- *Changes the maths?* No, if exact.
- *Breaks:* nothing in principle: B7 amended allows a cache when the uncached speed misses the floor. It does overturn the recorded state "caching off; not built" (3.18, 5.0a, 7.11, the run configuration's `assert_no_cache`).
- *Verdict:* do it only after proposal 1, and only if facts are still a large share.

### Group 2: small changes to the learning maths

**7. Minibatch 1,024.**
- *Gain:* **+19% learner speed** quiet (956 → 1,141 samples per second per pass, `learner_steps.json`). Under load the earlier trial t9 showed more: 27.8 s → 20.5 s per update (26% less), because the learner's CPU thread has half as many steps to feed. With proposal 4 as well, the learner's quiet ceiling reaches about 650–700 decisions/s.
- *Effort:* trivial.
- *Risk:* low to moderate. Each update makes 16 optimizer steps instead of 32, each from a less noisy gradient. That usually wants a somewhat higher learning rate. It has to be confirmed by a learning proof.
- *Changes the maths?* Yes.
- *Breaks:* B6 names 512–1,024 as the range, so it is inside the decision. But 512 was then fixed ("Phase 2 attempt knobs", check 0.10's settings), and the learning proofs 5.5 and 5.10 were passed at 512, so they would be run again.

**8. Choose the number of passes by measurement, not by rule.**
- *What:* passes trade fresh data against re-use. If the learner is the bottleneck and games are cheap, 1 pass lets it learn from twice as many fresh decisions. If games are the bottleneck, 3 passes squeeze more from each.
- *Gain:* unknown in learning terms. After proposals 1 and 4 the CPU could supply about 560 decisions/s but the learner would take only about 420–450. So the learner is the limit, and that is the case where 1 pass helps: the same model gives about 520–560 with 1 pass, about the same as minibatch 1,024 gives with 2. Minibatch 1,024 is the smaller change to the maths, so I would try it first.
- *Risk:* moderate either way.
- *Changes the maths?* Yes.
- *Breaks:* B5 ("2 passes, not a tunable"), the frozen `ppo_passes`, check 5.12.

**9. Make the opponent-prediction head cheaper.**
- *Gain:* up to +13% learner speed if removed; about +6% if computed on half the minibatches.
- *Risk:* it is there to speed up learning. Removing it could cost more than it saves.
- *Changes the maths?* Yes.
- *Breaks:* C9.
- *Verdict:* not recommended unless a learning-per-hour test says so.

**10. Rebuild the model's layout for the GPU, or port the learner to MLX.**
- *What:* replace the many small lookups and data-dependent index steps with a few dense operations; or move to Apple's own MLX framework, which has less overhead per operation.
- *Gain:* potentially 1.5–2.5× on the learner, because the GPU is running far below what its arithmetic speed allows (Table 3). **Uncertain**: this estimate comes from counting arithmetic, not from a measurement.
- *Effort:* high (a rewrite of the model internals or the trainer, plus proofs).
- *Risk:* low for a same-maths restructure; higher for MLX (pure fp16 stability was never tested).
- *Breaks:* B6 for MLX. Nothing for a same-maths restructure, but 5.14 again.
- *Verdict:* the next big step once the CPU side is fixed and the learner is the only limit. Measure first (section e).

**11. Compute fewer facts.**
- *What:* for example, compute the bench and Mega groups only when something relevant changed, or drop rarely useful groups.
- *Gain:* up to 30–40% of fact cost.
- *Risk:* real. It changes what the model sees.
- *Breaks:* C10, C11, and B7 amended's rule that "facts are never cut".
- *Verdict:* not recommended. Proposal 1 gets more without touching the observations.

### Group 3: the machine and the target

**12. Cool the laptop.**
- *Gain:* the fact benchmark lost **18% in six minutes** on CPU alone. The project's earlier notes saw up to 40% over two hours with the GPU. An external fan or a cooling stand should recover a good part: **+10–20% on everything**, sustained. If heat is also what slows the learner inside the system (section a), the gain could be larger. It also makes speed steadier, which helps the 9.2 check.
- *Effort:* a purchase and a placement. Keep the charge-limit setting so the battery is not charging (charging makes heat).
- *Risk:* none to learning.
- *Breaks:* nothing. A12/C26 say nothing is *built* for the Mac's environment; this is hardware.

**13. Things I checked and would not do.**
- *Bigger GPU inference batches or an asynchronous GPU actor:* the GPU is the learner's. Every GPU inference call slows training (c3).
- *Shared memory instead of TCP:* the whole bridge thread uses about 0.2 of a core outside inference. Under 3%.
- *Simulator shortcuts:* the simulator is 8% of CPU, and exact rules are essential.
- *`torch.compile`:* measured twice as slow on this GPU.
- *Minibatch 2,048 or larger:* slower per sample.
- *More than 5 workers, or pushing workers onto the slow cores:* the slow cores are worth about a tenth of a fast one here (t3 fell to 233).
- *The Neural Engine (Core ML) for the actor:* the actor costs only 6% of CPU once it has a fast core. Not worth a port.
- *Larger batches per update:* no speed effect. It only changes the gate interval.

**14. Change what is measured.**
- "Decisions/s ≥ 0.70 × E₀" compares the real system with a Phase 0 rig that had a stand-in model (its learner ran at 1,304 sample-passes/s; the real one runs at 906) and workers that did no fact work. The real learner tops out at 506 alone. So 456 asks for 90% of the learner's own ceiling, with the games running beside it.
- Decisions/s also treats every setting as fixed. It cannot tell you whether 1,024-minibatches or a different number of passes learn faster.
- **Better:** keep decisions/s as a health check, with the floor set from the real system's own measured ceiling. Add a **learning-speed measure**: for example, hours to reach a fixed win rate against the max-damage bot from a fresh start, or rating gained per hour in a fixed short run. Use it to judge proposals 7, 8 and 9.
- *What 300 instead of 456 means in practice:* the final run would need about 1.5× as many hours to see the same number of decisions. Nothing else is harmed. The gate interval K is set from the measured speed (C20), so it adapts.
- *Breaks:* checks 5.3 and 9.2, and C18's confirmation of those marks. E₀ is a frozen Phase 0 value.

---

## (d) Recommended plan and what it reaches

**How I estimate.** Two limits apply, and the system runs at the lower one.

- **CPU limit:** with the learner training, the Mac delivers about 3.1 quiet-core-equivalents. Divide by the CPU cost per decision.
- **Learner limit:** one update handles 8,192 samples, which is about 8,700–9,150 decisions. Its time is: the quiet training time (17.6 s today), plus a penalty for every other busy core, plus about 2.3 s of batch preparation and waiting. I fit the penalty to my trial s1: 5.65 other busy cores made training 7.65 s slower, so **1.35 s per busy core**. Busy cores are counted at the in-system cost of the work: 2.5× the quiet cost today, and I assume 1.65–2.5× once there is less of it.

This rule is rough. It is fitted to one trial and checked against a second (s2: it predicts about 26 s, measured 25.7). It treats all other CPU work alike. The earlier contention test showed that work confined to the slow cores does not slow the learner at all (c6), while work on the fast cores does. So the rule may be too pessimistic at low load.

| Stage | What is added | Worker + actor CPU per decision (quiet) | CPU limit | Learner limit | **Expected decisions/s** |
|---|---|---|---|---|---|
| Today | | 7.0 ms | ~365 | 280–345 | **271–300** (measured) |
| A | Proposal 3 (CPU actor, 5 workers) and 2 (counters off) | 6.8 ms | ~375 | ~315–335 | **~315–330** (315 measured for 3 alone) |
| B | Proposal 1: faster calculator, identical outputs | ~4.0 ms | ~560 | ~360–400 | **~360–400** |
| C | Proposal 4 (fixed shapes) and 5 (prefetch) | ~4.0 ms | ~575 | ~420–450 | **~420–450** |
| D | Proposal 7: minibatch 1,024 | ~4.0 ms | ~590 | ~500–540 | **~500–540** |
| E | Proposal 12: cooling | | ~650 | ~540–600 | **~540–600** |

What the table says:
- **The learner is the limit at every stage.** Its quiet ceiling is 506 decisions/s, and the busy CPU pulls it down to 280–345 today. Cutting CPU work helps mainly because it lets the learner run closer to its quiet speed. Making the learner itself faster (proposals 4 and 7) is worth as much as the faster calculator.
- Stages A–C change **no observation and no learning maths**. They need re-verification (Phase 3 for the calculator, 5.14 for the learner), not new learning proofs. By my estimate they stop **just short of 456**.
- **456 is crossed at stage D**, which changes the maths slightly (minibatch 1,024) and needs a learning proof again. Stage C plus cooling might also cross it (about 450–490).
- If the learner's slowdown turns out to be milder at low load than my rule says, stage B alone could reach about 430–460 and stage C about 480–500. Measurement 4 in section (e) settles this in half an hour.
- From stage D on, the CPU limit comes back into view. More speed then needs both sides: a GPU-friendlier model or MLX (proposal 10) for the learner, and a fact cache (proposal 6) or less worker overhead for the CPU.

**Order I would do it in:** 2 and 3 first (cheap, and they make every later measurement cleaner). Then 4 (cheap, same maths). Then 1 (the big one, with its verification). Then decide on 7 with a learning-speed test. Put a fan under the laptop at any point.

**If the rule against touching the calculator stays:** stages A and C without B reach about 340–370. Adding minibatch 1,024 and cooling might reach 420–470. So there is a possible path to 456 without the calculator, but it leans on the two least certain gains.

---

## (e) What I would measure next

1. **A calculator prototype.** In a scratch copy, apply the cheap fixes (no allocation in the roll loop, fast hash, counters off) and run the fact benchmark. This turns my 2.5–3× estimate into a number before any verification time is spent. One day.
2. **A proper cache hit rate.** Add a read-only counter to that prototype: for each computation, hash everything it read; count repeats within a game. This replaces my 2–55% bracket with one number, on games from a trained snapshot as well as random play.
3. **The learner with padded shapes**, for the real gain after padding costs (my 16% is the upper bound).
4. **The learner's slowdown curve.** Run the learner with 1, 2, 3 and 4 real workers on the fast cores (not spinners) and record seconds per update, once with and once without a fan. This is the biggest unknown in section (d): it says how much speed comes back when the workers do less. Half an hour. Then a 30-minute trial of stage A with the actor in its own process.
5. **Heat.** Run the 4-process fact benchmark for 30 minutes with and without a fan under the laptop. Ask the user to run `sudo powermetrics` once during training to see the real clock speeds and power draw; I could not (it needs admin rights).
6. **Learning per hour.** A short fixed-length training run from fresh weights, scored against the max-damage bot, at: (512, 2 passes), (1,024, 2 passes), (1,024, 1 pass). This decides proposals 7 and 8 on the measure that matters.
7. **Where the learner's 540 ms goes, operation by operation,** on the GPU: a per-operation timing of one step. This says whether proposal 10 is worth its cost.

---

## Appendix: benchmarks run for this review

All under `runs/phase-5/speed-proposal-2026-12-21/`. Nothing in `calc/`, main or `wip/phase-8` was changed. No worktree or branch was created; the system trials ran the existing probe code from `wip/throughput-probe` with two in-process overrides.

| File | What it is |
|---|---|
| `corescale.sh`, `corescale-burst.txt`, `corescale-burst/` | fact benchmark at 1, 2, 4, 6, 8 processes, 25 s each |
| `corescale-soak4.txt`, `corescale-soak4/` | 4 processes for six consecutive minutes (heat) |
| `calc_bench_quiet.json`, `calc_bench_sample.txt` | one quiet fact-benchmark run and a 12 s sampling profile of it |
| `factcache_hitrate.js`, `factcache_hitrate.json` | cache-key hit rates per fact (random-play games, 40 s, 231 games, seed 1): 0–4% within a game for the exact keys tried |
| `peek3.js`, `matchup_repeat_changes.txt` | which inputs and outputs change between repeats of the same matchup (40 games): 68% of facts are repeats, and the damage range is unchanged in 80% of those, so about 55% is the upper bound for a cache |
| `learner_steps.py`, `learner_steps.json` | learner step timings (Table 3) |
| `sys_trial.py`, `summarize_trial.py` | runner and summary for the system trials |
| `s1-cpu-actor-5workers-qos/` | 7-minute system trial: CPU actor, 5 workers, high priority for learner and actor: **314.6 decisions/s**, learner 25.3 s per update |
| `s2-cpu-actor-3P-3E-workers-qos/` | 7-minute system trial: CPU actor, 3 normal workers + 3 confined to the slow cores: **301.1 decisions/s**, learner 25.7 s per update; the confined workers ran at 43 decisions/s each against 70 for the normal ones |

Caveats on my own numbers:
- The cache measurements used **random play**, the project's Phase 1 team source and short runs. Real training games differ. Random play is close to what the model does early in training.
- "Quiet P-core" costs for narrowing, the encoder and "other worker code" are scaled estimates, not direct measurements.
- The 3.1-core budget is fitted to two trials. It will move with room temperature.
- The learner probe ran on a machine still warm from the heat test.
