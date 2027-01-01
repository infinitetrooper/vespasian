# Architecture

How Vespasian is built. For what we're building and why, see [goal.md](goal.md). Every setting here comes from [decisions.md](decisions.md); IDs in square brackets (like **[C6]**) point to the decision. The build order and every check are in [implementation-plan.md](implementation-plan.md). B5 and B8 are settled by rules the user fixed on 2026-12-14; B7 was replaced on the same day, after Phase 0 measured both existing code paths, by **B7 amended**: facts come from our own Rust calculator, ported from Showdown's damage code. The build applies the two rules to Phase 0's measurements by itself and carries on into Phase 1 without waiting for sign-off (see "Settings chosen by rule from Phase 0's measurements" below).

The page describes MD V1 first, as it was built. [What MD V2 changes](#what-md-v2-changes-user-decisions-2026-12-24) and [What MD V3 changes](#what-md-v3-changes) come after it, and win where they differ. The code on `main` trains MD V3 (2027-01-01) and can still train MD V2.

## The training loop

```mermaid
flowchart LR
    TG[Team generator<br/>70% Showdown random-doubles<br/>30% archetype teams] -->|teams| EN
    subgraph Node [Node workers - pnpm]
        EN[Showdown battle engine<br/>many games per worker]
        FC[Fact calculator<br/>our own, in Rust,<br/>ported from Showdown's damage code]
        EN --- FC
    end
    EN -->|player's view + facts| ENC[Encoder]
    ENC -->|inputs + legal actions| INF
    INF[Batched inference<br/>Python, PyTorch] -->|actions| EN
    INF --- M[(Model ~5M<br/>policy + value<br/>+ opponent prediction)]
    EN -->|every decision + result| BUF[Experience buffer]
    BUF -->|batches| PPO[PPO trainer]
    PPO -->|updated weights| M
    PPO -->|snapshot every K updates| GATE{Gate<br/>1,000 games per opponent}
    GATE -->|pass: I n+1| LG[(League<br/>I0 … In)]
    GATE -->|fail| PPO
    GATE -->|below 45% twice| RB[Roll back to best]
    RB --> PPO
    LG -->|20% of training opponents| EN
    YS[Yardsticks<br/>random + max-damage v1] -.->|logged| GATE
    LG -.->|rating games| RT[Strength rating]
```

Everything runs on one M1 Mac (4 performance + 4 efficiency cores, 16 GB). The Node side plays games; the Python side decides moves and learns.

## The game being played

| Item | Setting |
|---|---|
| Format | Pokémon Champions VGC doubles, single games (Bo1) **[B1]** |
| Rules | Reg M-D rules for every game (same mechanics as Reg M-C, with the M-C item bans lifted): Showdown format `gen9championsvgc2026regmd`. The build checks that this format id is what actually runs, in the engine and in the team validator. The pool and all usage data are Reg M-C's **[B1, C15]** |
| Mechanic | Mega Evolution only: once per side per battle, at most one per turn across both slots |
| Pool | The top 100 Pokémon by usage. A Mega counts with its base species; forms that battle differently (Rotom-Wash vs Rotom-Heat) are separate entries **[B4, C13]**. The list is built and tested for enough data in Phase 0, then frozen **[A3]** |
| Team sheets | Open: both sides see species, items, abilities and moves. Spreads (Stat Points and nature) stay hidden; a filter in the bridge removes the opponent's nature, which Showdown would otherwise show **[B2]** |
| End of game | 150-turn cap. A capped game or a tie is a draw worth 0.5 to both sides **[C2]** |
| Pinned | Showdown commit `54ec6f0868122a11932f820f89494ad6acb0f733` (V1 was built and trained on `24c80eefdadc02bbcac1d3a3e69c9f89dad244f7`, whose Reg M-D rules are the same; see the decision of 2026-12-26); usage stats at rating cutoff 1500, Sep–Nov 2026 blend **[A4, B3]** |

## Settings chosen by rule from Phase 0's measurements

Three settings depend on how this Mac actually performs. For two of them the user fixed a rule; the build applies the rule when Phase 0 finishes, records the result, and uses it unchanged in every later phase and in the final run. The third, the fact code path, began as a rule and was decided directly once Phase 0 had measured it.

| Setting | Rule | Decision |
|---|---|---|
| Operating point | Run either on all cores or on the performance cores only: whichever kept the higher throughput over the last minutes of its 30-minute test run. Applied first, so the next setting is measured at the operating point that will be used. | **B8** |
| Worker count and transport | The combination measured fastest, sustained, with the simulator, inference and training all running at once. "Fastest" is read as the highest rate at which new decisions are both made and learned from (the build's reading, listed for the user). PPO makes 2 passes over each batch. | **B5** |
| Fact code path | Phase 0 measured the two existing paths: Showdown's own damage function takes 4 to 7 seconds of one core for a single decision; Smogon's standalone calculator takes 0.03 to 0.18 seconds and was wrong on 2.6% of attacks. Neither can keep the learner supplied with games, so the facts come from **our own damage calculator, written in Rust and ported from Showdown's own damage code**. Showdown's own function is the reference it is tested against; Smogon's is only a guide. | **B7 amended** |

## Model and framework settings [B6]

Decided by the user on 2026-12-13, after a PyTorch-against-MLX benchmark on this Mac. The benchmark scripts were throwaway and are not part of the project; the settings and the measured facts behind them are kept here.

| Setting | Choice |
|---|---|
| Framework | **PyTorch** on the Mac's GPU (the MPS backend). Not MLX. |
| Model size | **About 5M parameters** (check 5.1 reads 4.5–5.5M), the low end of the agreed 5–10M. The benchmark model, also used by Phase 0's combined-load test: a transformer with **d_model 320, 4 layers, 5 heads**, feed-forward width 4 × d_model, 16 input tokens of 256 numbers each, a 2 × 64 per-slot policy head: 5,061,249 parameters (the code is in `tools/phase0/inv10_model.py`). |
| Training precision | **fp16 mixed precision** (`torch.autocast`; PyTorch keeps a full-precision copy of the weights) **plus `torch.compile`**. |
| Inference precision | fp32 or fp16 (about the same speed). Not bf16: the M1 has no native bf16 and it ran about 30% slower. |
| Inference batch | About **256–512 positions per model call** (that many games in flight). |
| PPO minibatch | **512–1024.** Not 4096: slower, and out of memory at larger model sizes. Phase 0's combined-load test used 512, which measured faster there. |
| PPO passes per batch | **2 [B5]**, unless a model's settings say 1 (`ppo.passes`, for V3). |
| Versions | Benchmark: Python 3.15.2, torch 2.15.0, mlx 0.32.5, macOS 27.2.1, M1 with a 7-core GPU, 16 GB. Project: Python 3.15.3 and torch 2.15.0 in the project `.venv` (decisions.md, "Phase 0 setup: package settings"). |

**Why (benchmark figures; it ran on battery and the Mac heated up, so treat them as ±20%):**
- **Training, not the simulator, sets the pace.** Each decision costs one forward pass in self-play plus one training pass per PPO pass, and training costs about 4–6× more per sample than inference. What the real system reached is under [Throughput](#throughput).
- **5M over 10M:** about 2.4× the games per hour, plenty of memory headroom, and still inside the agreed size range. A 10M model is one of the next steps the plateau summary lists if 5M clearly plateaus.
- **PyTorch over MLX:** the two are close; PyTorch wins on safety and flexibility rather than raw speed.
  - Training speed at 5M, batch 2048: PyTorch fp16 + compile about 1.9k samples/s against MLX's fastest about 2.0k (within 5–25% across sizes, inside the benchmark's noise).
  - Numerical safety: PyTorch keeps a full-precision copy of the weights during fp16 training; MLX's speed came from running everything in fp16, which can be unstable and was untested on real training.
  - fp32 fallback: PyTorch about 1.6× faster for 10M training, and uses less memory.
  - CPU fallback: PyTorch on the CPU 1.7–3× faster than MLX on the CPU.
  - More mature tools and RL code to borrow.
  - Against PyTorch: about 1.5× slower per call at very small batches (about 5.5 ms against 3.5 ms at batch 1), which doesn't matter for batched self-play.
- **Inference at 5M** (positions/s, batch 256–1024): PyTorch 7.1–8.2k, MLX 6.4–8.6k. Either is far above what the simulator produces.

**Caveats.** Heat matters more than the framework: the fanless MacBook Air lost about 40% of its speed over the benchmark's 2-hour run (on battery), and Phase 0 saw the GPU slow down after 8–14 minutes in every combined-load run. The joint action head **[A5, C6]** is bigger than the benchmark's 2 × 64 head but adds well under 2% compute. MLX got its second look on 2026-12-30, with V2's real model and our own Metal kernels in both: about even overall, slower at learning and faster at choosing moves ([decisions.md](decisions.md), "B6 checked again for V3"). Changing the framework is the user's decision.

## Components

### 1. Battle engine (Node)
- Pokémon Showdown's simulator, run without a UI in several Node worker processes, each running many battles at once. The worker count is the one measured fastest under combined load **[B5]**, and the workers run at the operating point chosen by the B8 rule (all cores, or performance cores only).
- Enforces the rules, including open team sheets, and gives each player only what that player is allowed to see.
- Hosts the fact calculator (our Rust code, loaded into each worker as a native addon or WebAssembly, so battle state never crosses to another process) and the two yardstick bots. Showdown still runs every battle; the calculator only computes the facts the model sees.
- Every game can be replayed from its logged seed, teams and each player's choices **[A14]**. Gate, yardstick and rating games take their seeds and team pairs from fixed schedules worked out from the run seed: gate checks get fresh team pairs each time, yardstick and rating games use one fixed set for the whole run.

### 2. Legal actions
- Each turn the model makes **one joint choice** over every legal pair of actions for its two active Pokémon **[A5]**. Pair rules: both can't switch to the same Pokémon; only one may Mega Evolve; a slot with nothing to choose contributes its single forced option. Any target Showdown accepts is allowed, the partner included **[C6]**.
- Team preview is one choice among the 90 ways to bring 4 and lead 2 **[A5]**.
- The list is built **only from what the player is shown**. Showdown sometimes hides why an option is unavailable (for example a trap that hasn't been revealed) and refuses it only when picked. That refusal is treated as new information and the model chooses again, as a human would **[C1]**.

### 3. Python ↔ Node bridge
- Carries the player's view, facts and legal actions from Node to Python, and actions back.
- Holds the nature filter **[B2]**.
- The transport is the one measured fastest under combined load **[B5]**. If a worker dies, its games are thrown away and replaced.

### 4. Fact calculator

**Where the facts come from [B7 amended].**
- **Our own damage calculator, written in Rust.** It is a port of **Pokémon Showdown's own damage code** at the pinned commit **[A4]**: the core damage formula in the simulator's battle actions, plus every damage-affecting item, ability, move and field handler (weather, terrain, screens, status, ally effects), plus the speed and move-order code. Showdown's integer arithmetic is reproduced step for step. Smogon's calculator is only a guide for reading; it is never a source of answers.
- **Why not Showdown's code directly.** Phase 0 measured it: Showdown's own damage function on a copied battle takes 4 to 7 seconds of one core for a single decision, and Smogon's calculator 0.03 to 0.18 seconds with 2.6% of attacks wrong. The games must come at least 1.5× as fast as the learner uses them **[C18]**, and neither gets near that.
- **Where it runs.** Inside each Node simulator worker (a napi-rs native addon or WebAssembly; the build picks and records which). A small state reader copies what the player can see from the battle object into the calculator. Showdown still runs the battle; the calculator only reads.
- **Built for speed.** Modifiers are worked out once per matchup (attacker + move + one specific target). The 10–20 spread guesses × 16 damage rolls are computed as one batch. Moves that depend on stats (Foul Play, Body Press, Gyro Ball and the like) are worked out per guess.
- **Caching only if needed, and only if identical.** It is built uncached first and measured against the floor. A cache is added only if the uncached speed misses the floor, and only if cached answers are identical to uncached ones over at least 2,000,000 decisions in real games. During training 1 in 1,000 decisions is then recomputed uncached, and any difference stops the run. If caching can't be made exact it is dropped and the build stops and asks. If the exact calculator still misses the floor, the build stops and asks; facts are never cut and checks never weakened.
- **Rust.** Installed laptop-wide by the user (Homebrew). The project uses that installation, pins nothing it can't build, keeps its crates and build output inside the project, and never removes or changes Rust.

**How it is proven right.** Verification is the top priority of the whole build and takes all the time it needs. The reference is Showdown's own damage function run on a copied battle. Every check is 100%, 0 mismatches, on every computed fact:
- **Exact equality** of all 16 damage values, and the 16 critical-hit values, with Showdown's. "The range contains the damage dealt" is not enough.
- **Random differential testing:** at least 2,000,000 generated situations (user decision 2026-12-16; was 5,000,000) (attacker, defender, move, item, ability, weather, terrain, screens, boosts, Mega, spread targeting, ally effects), weighted towards rare effects.
- **Real games:** at least 20,000 attacks from simulated games with known spreads, exact, and the damage actually dealt is among the values.
- **A scenario suite and a coverage check:** every damage- or speed-affecting handler the pool can carry, and everything else legal in Reg M-D, is in a scenario or on the 'not computed' list.
- **Speed order, the usage-weighted probabilities and the narrowing** are checked against Showdown in the same exact way.
- **Reading the battle state** into the calculator is checked exact by a round trip against Showdown's battle object.
- **Any Showdown upgrade re-runs all of it.** The calculator records the Showdown commit and source files it was ported from and refuses to run against any other.

**What the facts are.**
- **What it covers each turn [C10]:**
  - my 2 actives' moves against their 2 actives, and theirs against mine;
  - their actives' moves against each of my benched Pokémon;
  - my actives' moves against each of their Pokémon that isn't on the field, with its status: seen, known to be brought, or not yet seen;
  - a 6-against-6 table, once, at team preview;
  - while my Mega is unused, my stone holder as its Mega form (attacking, being attacked, speed); the same for their stone holder while their Mega is unused.
- **For each attacker and target:** damage range, sure-KO and possible-KO flags, accuracy, type multiplier, and who is faster.
- **The opponent's spread is hidden, so each fact has two parts [C11]:**
  1. a **guaranteed range** over every legal spread and nature (never wrong);
  2. a **probability** ("KO chance 70%", "you outspeed 46%") over the spreads people actually run on that Pokémon, weighted by usage and grouped into about 10–20 buckets per Pokémon.
- **Narrowing during the game [C11]:** what the player observes (who moved first, damage dealt and taken) rules out buckets that couldn't have produced it, with every speed and damage modifier and every damage roll accounted for. The true spread must never be ruled out. If observations contradict every remaining bucket (an unusual spread), the odds reset to the usage prior.
- Usage stats enter the inputs only as this prior about spreads, never as advice on how to play.
- **'Not computed' marker [C12]:** every fact carries one. An interaction that can't be made exact, or a target that may be disguised (Illusion), is marked 'not computed' so the model is never told something false. At most 1% of sampled attacks may be affected.

### 5. Observation encoder
The model's input is a fixed "form" filled in every decision, built only from the player's view:
- **12 Pokémon tokens** (6 per side): HP, status, stat boosts, item, ability, moves, Mega state, and whether it's active, benched, fainted, brought or not yet seen. Own stats are exact; the opponent's are ranges. A Mega Stone holder also carries its Mega form's types, stats and ability.
- **Field token:** weather, terrain, Trick Room, Tailwind, screens, turn count, and how many turns each has left.
- **Counters and the last 2 turns [C7]:** Protect streak, first turn on the field, last move used, locks and timers; and for each of the last 2 turns, each side's actions and targets, who moved first, and damage dealt as % of HP.
- **Fact tokens** from the fact calculator.
- **How things are described [C5]:**
  - Pokémon: types, base stats and other Showdown data.
  - Moves: properties (type, power, accuracy, category, priority, target…) plus a description vector.
  - Items and abilities: a description vector. A Mega Stone is also described by the form it gives.
  - Description vectors are made **once**, in Phase 4, from Showdown's text descriptions by the local Ollama model `qwen3-embedding:8b` (id `64b933495768`; its 4,096 numbers cut to the first 1,024 and rescaled to length 1, through Ollama's `dimensions` option), and saved as a table in the project. The user chose the 8B model on 2026-12-16 (decisions.md, "Description vectors: Qwen3-Embedding 8B at 1,024 numbers"); it replaced `qwen3-embedding:0.6b`. Nothing calls Ollama during training or play.
  - Names (learned IDs) are kept too, but hidden in a share of training games so the model can't lean on them.
- **Dictionary with room for the future [C14]:** IDs for everything in the pinned Showdown's Champions data (all of Reg M-D), about 20% spare slots per category, a regulation marker and a generic mechanic field whose only live value is Mega. Training uses only the 100-Pokémon pool.
- **Ready for closed team sheets:** a known/unknown marker on every opponent detail, a revealed-so-far record, and a game-level rules flag (open/closed). During open-sheet training every marker reads "known". The opponent's nature and Stat Points are not among these details: a spread is hidden under open and closed sheets alike, so it has no input field at all and reaches the model only through the fact ranges and odds **[B2, C11]**. Closed-sheet training can later continue on the same model without changing its shape.
- Team order and move order are shuffled every game, so nothing is tied to list position.

### 6. Model
- A small **transformer**, **about 5M parameters**, in **PyTorch** on the Mac's GPU (MPS) with fp16 mixed precision and `torch.compile` **[B6]**.
- **Compact input:** 12 Pokémon tokens + field + a few fact tokens.
- **Policy** (what to do), scored **by what each action is [C6]**: every legal option gets a score from its Pokémon, its move's description, its target and that option's facts. A pair's score is the two option scores plus a small interaction term. Illegal pairs get probability 0. Team preview scores the 90 options from the 6 own Pokémon. Because of this, what the model learns about a move carries over to any slot and any Pokémon.
- **Value** (win chance): one number between 0 and 1 for the position. There is no separate win chance per option in the first run **[C8]**.
- **Opponent-action prediction [C9]:** the model also predicts the opponent's joint action each turn and is graded against what the opponent actually did. It is extra training signal only: small weight, never used to pick moves, not shown on the test page. There are no other side tasks.
- Description vectors are squeezed by a small learned layer inside the model **[C5]**.
- Look-ahead is a setting. Depth 0 is the default for training, gates, yardsticks, rating and the benchmark, and at depth 0 every action comes straight from one forward pass and no battle is copied or stepped, checked as before. Depth 1 to 3 is the look-ahead of [think-ahead-plan.md](think-ahead-plan.md), for the bot, for comparison matches and as advice in training. *(Amended 2026-12-24; before: no look-ahead at all.)*

### 7. Batched inference
- One Python process answers move requests from all running games in batches, so one model call serves many games at once.
- A decision with only one legal option is answered without calling the model.

### 8. How a move is picked [C4]
- **In training** the learner samples from its full probabilities.
- **Everywhere else** (gate checks, learning proofs, yardstick games, rating games, the test page, and frozen past versions used as training opponents): **trimmed sampling**. Options under 5% of the favourite's probability are dropped, the rest rescaled, then one is sampled.
- The win rate when always playing the top choice is logged against the two bots, as information only.

### 9. PPO trainer
- **Starting point:** random weights. No human replays, no copying a scripted bot.
- **Reward:** win 1, loss 0, draw 0.5. No in-game hints. The discount is fixed at 1, so the value is a true win chance **[C2]**.
- Collects every decision: inputs, action, the value estimate, and the final result.
- **Value** is trained toward real game results. **Policy** is pushed toward moves whose outcome beat the value estimate and away from moves that fell short. PPO caps how far each update can move the policy.
- Data is used for 2 passes **[B5]**, then discarded.
- **Opponents in training games [A10]:** 80% the current self, 20% past versions, weighted toward the ones it struggles against. The mix is fixed for V1 and MD V2 (a later model's settings may change it: `opponent_mix`): the real-setup learning proofs in Phase 5 are passed on this same mix. Against itself, both seats' experience is used; against a past version, only the learner's seat.
- **Not-a-number guard [C22]:** a bad update is skipped and the last checkpoint reloaded; an alert after 3 in a day.
- The learner, not the simulator, is expected to be the bottleneck on this Mac. That is an estimate from the framework benchmark; Phase 0 measures it. Whatever it finds, the simulator, facts and encoder together must produce games at least 1.5× as fast as the learner uses them **[C18]**.

### 10. League and gate
- **Every K updates** (about 2 hours) a snapshot is tested. K is fixed once, at the end of Phase 5, from the real system's measured speed when hot, then frozen **[A8, C20]**.
- **Promotion [A7]:** ≥ 55% over 1,000 games against the current best; then, only if that passes, 1,000 games against each of up to 10 older versions (5 newest + 5 spread through history), never below 45%. Draws count half. Training pauses during a check.
- **Team-swapped pairs:** every evaluation plays each pair of teams twice with the teams swapped, so team strength cancels and only piloting is measured.
- Promoted models are called **iterations** (I0, I1, I2), and join the **league** as training opponents. All are kept. V1's run was started before this name and calls them V0, V1, V2; a run goes on as it began (`vespasian/league/names.py`). "Version" below means the same.
- **Yardsticks:** every snapshot's win rate against a random bot and the max-damage bot is logged. They aren't part of the gate and their games never enter training.
  - Random bot: uniform over the legal list.
  - Max-damage bot (yardstick v1) **[C3]**: each Pokémon picks the move and target with the highest expected damage as % of remaining HP (× accuracy; a spread move counts damage to its own partner against), prefers certain KOs, avoids both Pokémon overkilling one target, picks its 4 by type matchup, Mega Evolves as soon as it can, never switches by choice, and uses only what a player can see.
- **Strength rating [C23]:** an Elo-style number per version, from gate games plus 1,000 games against each of 3 fixed reference versions at every promotion (V0, V5 and V15: the build's choice, listed for the user). All versions are fitted together and refreshed at each promotion, so they share one scale. The rating is shown in `status`, the weekly report and the plateau summary. This is the progress measure once both bots are beaten nearly every game.
- **Learning rate (user decision 2026-12-22, replaces C21's step-down):** the KL-adaptive rule is the only thing that changes it, once per update. Failed checks change neither the learning rate nor the exploration bonus. A resume continues from the adapted rate; a rollback restores the rate saved with the best version. The first update after either may lower the rate but not raise it: its KL reads low, because no sample in its batch was played by older weights.
- **Rollback [C22]:** if the learner scores below 45% against the current best at two checks in a row, the best version (weights and optimiser state) is reloaded and training continues from it. These still count as failed checks.
- **Stop [A9]:** 12 failed checks in a row. The run halts cleanly, deletes nothing and can be resumed. A promotion resets the count. There is no time limit; a weekly progress report is written.

### 11. Team generator [C15]
- **70% of teams: Showdown's Champions random-doubles generator.** Its sets (moves, items, abilities) are used as written; species are limited to the pool and equally likely; one Mega per team, as the generator does it. Each Pokémon's spread is replaced by a real one for that Pokémon from the usage stats.
- **30% of teams: 100 archetype teams** written once, in Phase 4, by Sonnet agents given the pool, the rules and the usage data. Pool Pokémon only; each passes Showdown's validator; saved as a file in the project. Spreads are re-drawn every time a team is used; moves and items stay as written.
- The split is drawn per team, each team independently. C15 words it as a share of games; drawing per team is the build's reading, logged for the user. It gives about 49% of games random against random, 42% mixed and 9% archetype against archetype.
- **Unusual spreads [C17]:** 10% of Pokémon in every team get a plausible unusual spread (66 Stat Points at random across HP, Defense, Sp. Def, Speed and the attacking stat its moves use; the nature never lowers that stat), so the model doesn't assume every opponent is standard.
- The same generator supplies training, gate, yardstick and test-page teams.
- **Check 4.5 on team variety, settled by the user on 2026-12-14** ([decisions.md](decisions.md), row C15a): at least 99% of 100,000 teams distinct applies to the random generator's teams only, and teammates going together is reported, not judged.

### 12. Operations
- **Recovery [A11]:** a safe checkpoint every 10 minutes; a supervisor restarts crashed processes and stops with an alert after 5 crashes in 10 minutes. GPU work that macOS drops in the move chooser is computed again without a restart (`vespasian/selfplay/gpufault.py`).
- **Disk [A13]:** every promoted version, the last 3 rolling checkpoints, the best version's optimiser state, all results and metrics, and a sample of game logs are kept; failed snapshots are deleted. The run pauses cleanly at 50 GB of project disk use, or if the Mac's free disk falls under 10 GB.
- **Monitoring:** a one-screen `status` command shows the current version and rating, the last gate result, counts, throughput, the weekly report and any alert.
- **Sleep, alerts, backup [A12, C26]:** nothing is built. The user keeps the Mac awake and charging; stops and alerts are files shown in `status`; there is no backup.

### 13. Showdown bot [user decisions 2026-12-15 and 2026-12-24; replaces the A15 test page]
- A bot client that plays on Pokémon Showdown as an ordinary user, over Showdown's own protocol (`showdown-live/`). It uses the same encoder, facts and single forward pass as training, with trimmed sampling and a "top choice only" switch **[C4]**.
- **One way to play it:** `python showdown-live start` logs the bot's registered account in on the real server. It plays rated games and takes challenges, one game or set at a time, with one team. It is started only by you. The password is read from a `.env` file git ignores. There is no local mode: a local server, a login stub and a scripted opponent exist as test tools only, and no test or build step connects to the real server.
- **Two processes:** Python holds the model on the CPU; a Node client holds the connection. When the connection is lost the client ends, and a new one is started after a pause and takes up the open game. Both run at low priority, so a training run beside them goes first.
- An opponent's team can be **any legal team**. At team preview the bot can warn about anything outside the training pool or rarely or never seen in training, and post "I think I win X%" each turn (both off unless asked for). Its odds for its own options go only to the game's log. Facts that can't be computed are 'not computed'.
- **Results** are kept per model, rated games (`ladder.jsonl`) apart from challenges, and open team sheets apart from closed.
- **Any version, or a model file:** the bot plays the training run's best version, another one by number, or one safetensors file written by `vespasian/league/export.py`. It only reads the run's folder, and always runs the project folder's code.

## What MD V2 changes [user decisions 2026-12-24]

Everything above describes V1. V2 keeps the engine, the calculator, the network's size, PPO and the win/loss reward. The plan is [v2-plan.md](v2-plan.md), the commands are in
[v2-runbook.md](v2-runbook.md), and what was tested is in [verification/v2/report.md](verification/v2/report.md).

- **Settings (`models/<name>.json`, `vespasian/models/`):** one file says what a model is: pool, teams, odds, inputs, training, gate and benchmark, with the sha256 of every file it uses. A run is
  configured from it, and refuses a file that has changed. A setting that the code would ignore is refused too. V1 has a file as well, which gives V1's configuration.
- **Pool:** all 289 legal forms of the team builder's list, not 100 Pokémon.
- **Teams (`engine/src/teamgen/pack.js`):** drawn from a frozen team pack made by the team builder with V1 as judge: 70% builder teams, 20% changed ones, 10% random legal ones. A tenth of the
  teams is held out. Checks and ratings use only those, chosen by bit 31 of the seed.
- **Added teams (`vespasian/league/teampool.py`):** more teams can be given to a run while it trains. They lie in the run's folder, are read from the disk one by one, and join at a batch of games that is written down.
- **Odds (`vespasian/odds/`):** the likely spreads and the likely items, abilities and moves of each form, counted from the same pack.
- **Both kinds of team sheets:** half of the training games are closed. In a closed game the model's inputs are built from the player's own lines and requests by the code the Showdown bot uses
  (`engine/src/bot/`), and what the opponent has not shown is filled in with the most likely set (`engine/src/belief/`). Each guess carries its probability, which the encoder puts in the
  "known" columns. This is input schema version 2. Open sheets give the same bytes as version 1.
- **Stop and self-tests [user decisions 2026-12-26]:** 20 failed checks in a row stop the run, not 12. Every check also plays 500 games against the final V1, for the record only.
- **Input profiles:** each model gets the odds and inputs it was trained with, also when V1 and V2 play each other in one game.
- **Gate:** the rules above, and at least 50% in the open and in the closed games of the check.
- **Benchmark (`vespasian/league/benchmark.py`):** one match of 1,000 team-swapped games against the model before it, with a seed worked out from the two models. The verdict is PASS, FAIL or NOT VALID, and only a
  PASS is published.
- **A later model** is a new settings file and data: "Making V3" in the [runbook](v2-runbook.md#making-v3).

## What MD V3 changes

MD V3 keeps MD V2's network, inputs, teams, odds, kinds of team sheets and gate. Its settings are in `models/md-v3.json`, each with its reason in
[decisions.md](decisions.md#v3s-settings-file-2027-01-01). What is new is how games are played and learned from: three jobs run side by side, and none waits for a worker process.

```mermaid
flowchart LR
    subgraph G [Playing: 2 threads, Rust]
        SIM[Battle engine<br/>sim/] --> INP[Each player's view<br/>to input rows<br/>inputs/]
        CALC[Damage calculator<br/>calc/] --> INP
    end
    INP -->|half of the games wait| CH[Choosing moves<br/>processor, Rust and C<br/>chooser/]
    CH -->|the other half play on| SIM
    G -->|finished games| RING[Records]
    RING --> L[Learning<br/>GPU, PyTorch and<br/>our Metal kernels]
    L -->|new weights| CH
```

- **Battle engine (`sim/`, [README](../sim/README.md)):** a Rust copy of pikapro-engine's core, maintained here. It gives the same lines, requests and random draws as the pinned Showdown:
  0 of 100,000 games played by MD V2 differ ([engine.md](verification/v3/engine.md)). An ability or item with no rule stops the battle instead of being skipped.
- **Games (`battles/`, [battles.md](battles.md)):** 2,048 training games at once, played by two threads inside the trainer's process. Half of them play on while the moves of the other half are chosen.
- **Inputs (`inputs/`, [inputs.md](inputs.md)):** one path in Rust from the lines and requests a player is shown to the same input format as MD V2's, with open and with closed sheets.
- **Choosing moves (`chooser/`, [chooser.md](chooser.md)):** the network's forward pass by hand in Rust and C on one processor core, mostly in half precision. The GPU is left to the learner.
- **Learning (`vespasian/train/`, `vespasian/model5/metal.py`):** still PPO in PyTorch, with Metal kernels of our own where PyTorch is slow, in half precision. Each batch of 8,192 decisions is learned from
  once, not twice, and only from a share of it (`ppo.keep`), picked by how much a decision teaches. The learning rate is steady, and the exploration bonus is twice MD V2's.
- **Two stages:** the run started with three in four decisions and a rate of 0.0003. From 1,000,000 games on it learns from half, at 0.0001. From 10,000,000 games on, decided games may end early.
  Settings like these are changed at a restart with `vespasian.ops.switch`, which keeps the training and can be undone: [the runbook](v2-runbook.md#other-settings-while-it-trains).
- **Self-tests:** after a number of updates, not hours: five early ones, then one every 2,000 updates, about 1.2 million games. Games between two models with these inputs run on the Rust engine too. One test in three also plays
  the two bots, MD V2 and MD V1, for the record.
- **Stop:** 10 failed checks in a row, or a rating that rose by less than 20 points in each of two doublings of the training games, read from 5 million games on.
- **Still on Showdown in Node:** games against the two bots and against MD V1, the bot on Showdown and vgc.bot, and local play. Look-ahead runs there too, unless its `engine` setting says `rust` ([look-ahead.md](look-ahead.md)).
- **Scoring trial models:** one command gives every trial the same scores ([scoring.md](scoring.md)).

## Key architectural decisions

| # | Decision | Why |
|---|---|---|
| 1 | Use Showdown's simulator rather than writing our own engine *(amended 2026-12-30: MD V3 trains on `sim/`, our copy of a Rust port)* | It's the most accurate engine available. Writing our own would take months and still have bugs. The port was accepted only because it plays exactly as Showdown does. |
| 2 | Node only for the engine; Rust only for the fact calculator; Python for everything else *(amended: the encoder is in Rust too, and so are MD V3's games, inputs and move choices)* | Showdown is JavaScript. The ML ecosystem is Python. The facts need more speed than JavaScript paths gave, with exact integer arithmetic **[B7 amended]**. |
| 3 | Central batched inference *(MD V3: on the processor, in the trainer's process)* | Per-game model calls would waste the M1; batching serves hundreds of games per call. |
| 4 | One network with policy + value | Standard for PPO-style self-play. One shared understanding of the board serves both outputs. |
| 5 | Transformer over per-Pokémon tokens, compact input | It handles 12 Pokémon plus field naturally and keeps the speed the ~5M model was measured at. |
| 6 | One joint choice per turn, scored by what each action is | The two Pokémon's actions depend on each other; scoring by content lets knowledge about a move transfer across slots and Pokémon. |
| 7 | Things described by properties and description vectors, with names sometimes hidden | Rare moves, items and abilities aren't blanks, and new ones can be understood without changing the network. |
| 8 | Facts from our own Rust calculator, ported from Showdown's damage code and proven equal to it, each exact or marked 'not computed' **[B7 amended]** | Facts make learning faster and let a smaller model work. A false fact is worse than a missing one. Showdown's own function was about 1,000 times too slow, and Smogon's calculator was wrong on 2.6% of attacks. |
| 9 | Guaranteed range plus usage-weighted odds, narrowed by what's observed | A bound that is never wrong, and a sharper best guess the way a good player reasons about hidden spreads. |
| 10 | Input ready for closed sheets and new data from day one | Avoids network "surgery" later (OpenAI Five: it works but is costly and plateaued lower). |
| 11 | PPO from random weights, win/loss reward, no discount | Pure self-play as chosen; the value stays a true win chance. |
| 12 | League + two-part gate + yardsticks + rating | Stops strategy cycling (AlphaStar), gives a promotion rule (AlphaGo Zero used 55%), and tracks progress in plain numbers that keep moving. |
| 13 | Adaptive learning rate and rollback *(MD V3: a steady rate, changed once by hand)* | Keeps each update's policy change near its target and recovers from drift without anyone watching. |
| 14 | Look-ahead at decision time is a setting, off by default *(amended 2026-12-24; before: none)* | Off: instant answers; DeepNash also played without search. On (1 to 3 turns): a small test model scored 72% against itself; V1 and V2 are to be measured ([look-ahead.md](look-ahead.md)). |

## Throughput

Speed is given as **average games learned per second**: the training games the learner was given, divided by the time the system ran. The games can be made at one speed and learned from at another, and this figure is what gets through both. It is counted from each run's own records, never converted from decisions.

| System on the M1 | Average games learned per second | Counted over |
|---|---|---|
| First full system (21 December 2026) | 8.4 | 18 minutes |
| Fixed tensor shapes | 9.4 | 13 minutes |
| MD V1 as it started, teams built ahead of time | 12.3 | 46 hours, 2.04 million games |
| MD V1 with less work per decision (PR 3) | 16.4 | 11 hours, 0.68 million games |
| MD V1 with fewer GPU waits in the move chooser (PR 11) | 18.2 | 16 hours, 1.04 million games |
| **MD V1, the whole run** | **14.3** | 79 hours, 4.06 million games |
| **MD V2, the whole run**, moves chosen on the processor | **19.6** | 78 hours, 5.51 million games |

The first two are short tests with an untrained model, without their first two minutes. The MD V1 stages are whole self-test periods on one version of the code. From MD V1 on, the time of the self-tests is included and the time a run stood still is not. Games get shorter once a model has learned something, so part of the step from 9.4 to 12.3 is shorter games. MD V2 plays other teams and Pokémon than MD V1, so the two are not a like-for-like test of the code.

The game side alone, with random moves and nothing learning (games played per second, 8 workers):

| Game side | Games played per second |
|---|---|
| Showdown's simulator, no facts | 238 |
| With the first Rust calculator | 18.8 |
| With the whole job of a decision in one Rust call | 41.8 |

The first estimates, and the pass marks set from them, are in [phase-0-decision-report.md](phase-0-decision-report.md), in decisions per second.

## Build phases

The phases, their checks and their pass marks are in [implementation-plan.md](implementation-plan.md). In short:

| Phase | What |
|---|---|
| 0 | Measurements; the pool list built by the C13 rule and tested for enough data; then the B5 and B8 rules are applied, B7 amended is recorded, and the build continues without waiting for sign-off |
| 1 | Engine, bridge, legal actions, yardstick bots (the max-damage bot on Smogon's calculator for now); the pool list re-verified |
| 2 | First learning proof on a thin slice |
| 3 | Our own fact calculator in Rust, ported from Showdown's damage code, built and verified exact against Showdown **[B7 amended]**; the max-damage bot switched to it and frozen |
| 4 | Team generator, dictionary, description vectors, full encoder |
| 5 | Full model and PPO; second learning proof; 3-hour full-pool check; K fixed |
| 6 | League, gate, yardsticks, rating, plateau, rollback |
| 7 | Around-the-clock robustness |
| 8 | Showdown bot |
| 9 | 8-hour soak test and launch readiness |

The build ends with a verified, ready-to-launch configuration. Every model trained during the build is deleted; the final run starts from random weights on the full 100-Pokémon pool, and launching it is the user's step **[C19, C25]**.

## Prior work this draws on
- **TD-Gammon** (backgammon): self-play in a game with dice; hand-crafted features made it much stronger.
- **AlphaGo Zero / AlphaZero:** learning from zero; promoting a new network only at 55% against the best.
- **OpenAI Five** (Dota 2): PPO at scale; pre-processed inputs; "surgery" to change inputs mid-training, and the lesson to design inputs for the final setup. [Paper](https://arxiv.org/abs/1912.06680)
- **AlphaStar** (StarCraft II): a league of past agents to prevent strategy cycling.
- **DeepNash** (Stratego): hidden information handled with explicit "unknown" inputs; no search at play time. [Paper](https://arxiv.org/abs/2206.15378)
- **VGC-Bench** (VGC doubles): per-Pokémon observation layout; trains on open team sheets. [Paper](https://arxiv.org/abs/2506.10326)
- **Metamon** (Showdown singles): transformer agents reaching strong ladder play. [Paper](https://arxiv.org/abs/2504.04395)
