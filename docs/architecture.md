# Architecture

How Vespasian is built. For what we're building and why, see [goal.md](goal.md). For the settings, see [decisions.md](decisions.md). Items marked **TBD** are open and get settled in the phase named.

## The training loop

```mermaid
flowchart LR
    TG[Team generator<br/>usage stats] -->|teams| EN
    subgraph Node [Node workers - pnpm]
        EN[Showdown battle engine<br/>many games per worker]
        FC[Fact calculator<br/>Showdown code]
        EN --- FC
    end
    EN -->|observations + facts| INF
    INF[Batched inference<br/>Python] -->|actions| EN
    INF --- M[(Model<br/>policy + value)]
    EN -->|every decision + result| BUF[Experience buffer]
    BUF -->|batches| PPO[PPO trainer]
    PPO -->|updated weights| M
    PPO -->|snapshot every K updates| GATE{Gate<br/>1,000 games}
    GATE -->|pass: V n+1| LG[(League<br/>V0 … Vn)]
    GATE -->|fail| PPO
    LG -->|opponents| EN
    YS[Yardsticks<br/>random + max-damage] -.->|logged| GATE
```

Everything runs on one M1 Mac. The Node side plays games; the Python side decides moves and learns.

## Components

### 1. Battle engine (Node)
- Pokémon Showdown's simulator, run without a UI in several Node worker processes, each running many battles at once. The worker count gets tuned to the M1's cores in Phase 0.
- Enforces the format's rules, including open team sheets, and gives each player only what that player is allowed to see.
- Hosts the **fact calculator** (below). The random and max-damage yardstick bots likely live here too, since the max-damage bot needs the damage calculation. **TBD (Phase 0).**

### 2. Python ↔ Node bridge
- Carries observations and facts from Node to Python, and actions back.
- Protocol and transport: **TBD (Phase 0)**, picked for throughput.

### 3. Fact calculator
- Computes, each turn, damage ranges for every move against every target, likely speed order, type matchups and KO flags.
- **Uses Showdown's own code** so items, abilities, weather, terrain, spread-move reduction, screens and so on are applied correctly. Which code path gives the most accurate numbers (the simulator's internal damage function or Smogon's standalone damage calculator) is **TBD (Phase 1)**.
- Opponent stat spreads are hidden, so facts about the opponent are **ranges** over plausible spreads.
- **Rigorously tested:** a suite of scenario tests (items, abilities, weather, spread moves, Tera/mechanic, crits excluded or included, etc.), checked against Showdown's own results. A wrong fact teaches the model something wrong.

### 4. Observation encoder
The model's input is a fixed "form" filled in every turn:
- **12 Pokémon tokens** (6 per side): species, types, HP, stats (exact for your own, ranges for theirs), item, ability, moves, status, stat boosts, mechanic, and whether it's active, benched or fainted.
- **Field token:** weather, terrain, Trick Room, Tailwind, screens, turn count.
- **Facts** attached to the relevant Pokémon and pairs.
- **Ready for closed team sheets:** a known/unknown marker on every opponent detail, a revealed-so-far record, and a game-level **rules flag** (open/closed). During open-sheet training the markers are always "known". The point is that closed-sheet training can later continue on the same model without changing the network's shape.

### 5. Model
- A small **transformer** over the tokens, **~5–10M parameters**.
- **Policy head:** probabilities over legal actions for each active slot: move + target, using the mechanic, or switching. Illegal actions are masked out. Team preview (bring 4, lead 2) is also a set of policy decisions.
- **Value head:** one number, the chance of winning from this position.
- How slot B's choice takes slot A's into account (one joint choice vs two linked choices) is **TBD (Phase 1)**.
- Framework: **PyTorch or MLX, decided from the M1 benchmark.**

### 6. Batched inference
- One Python process answers move requests from all running games in batches, so one model call serves many games at once. This is what makes ~5–10M parameters practical on the M1.

### 7. PPO trainer
- Collects every decision: observation, action, the value estimate before and after, and the final result.
- **Value** is trained toward real game results (win = 1, loss = 0). **Policy** is pushed toward moves whose outcome beat the value estimate (credit) and away from moves that fell short (blame).
- PPO caps how far each update can move the policy.
- Data is used for a few passes, then discarded, because it describes an older version of the model.
- **Reward:** win/loss only.
- **Starting point:** random weights.

### 8. League and gate
- Every K updates, a snapshot is tested. **K is TBD (Phase 3).**
- **Promotion:** ≥55% against the current best and never below 45% against any older version, over ~1,000 games per check.
- Promoted versions join the **league** and are used as future training opponents. All versions are stored.
- **Yardsticks:** every snapshot's win rate against the random and max-damage bots is logged.
- **Stop:** after several consecutive failed gate checks. **The number is TBD.**
- Opponent mix during training (current self vs league): **TBD (Phase 3)**.

### 9. Team generator
- Built from Showdown usage stats for the chosen Champions format, limited to the top ~100 Pokémon.
- Spreads are mostly sampled from usage stats, plus a small share of unusual ones.
- The rules that make a team "sensible" (item clause, roles, speed control, etc.) are **TBD (Phase 1)**, depending on how detailed the data is.

### 10. Test page
- Save your own team, then play against a random generated team controlled by the model.
- Its shape (local web page or otherwise) is **TBD (Phase 4)**.

### 11. Monitoring
- Logs and charts for gate results, yardstick win rates, losses and throughput. The tooling is **TBD**.

## Key architectural decisions

| # | Decision | Why |
|---|---|---|
| A1 | Use Showdown's simulator rather than writing our own engine | It's the most accurate engine available. Writing our own would take months and still have bugs. |
| A2 | Node only for the engine; Python for everything else | Showdown is JavaScript. The ML ecosystem is Python. |
| A3 | Central batched inference | Per-game model calls would waste the M1; batching serves hundreds of games per call. |
| A4 | One network with policy + value heads | Standard for PPO-style self-play (actor-critic). One shared understanding of the board serves both outputs. |
| A5 | Transformer over per-Pokémon tokens | It handles a fixed set of 12 Pokémon plus field naturally. VGC-Bench uses a similar per-Pokémon layout. |
| A6 | Facts from Showdown's code, heavily tested | Facts make learning faster and let a smaller model work. Correctness matters more than speed. |
| A7 | Input ready for closed sheets from day one | Avoids network "surgery" later (OpenAI Five's experience: it works but is costly and plateaued lower). |
| A8 | PPO from random weights, win/loss reward | Pure self-play as chosen; each move gets credit or blame from the value estimate. |
| A9 | League + two-part gate + yardsticks | Stops strategy cycling (AlphaStar), gives a promotion rule (AlphaGo Zero used 55%), and tracks progress in plain numbers. |
| A10 | No look-ahead at decision time | Instant answers. DeepNash also played without search. |

## Throughput budget (estimates, measured in Phase 0)

| Piece | Rough expectation on the M1 |
|---|---|
| Simulator | ~3,000–5,000 decisions/sec across all cores |
| Model at ~5–10M parameters | Close to the simulator's speed. May become the bottleneck; benchmark running. |
| Games per day | Very roughly 1–3 million with the model playing |

## Build phases

| Phase | What | Done when |
|---|---|---|
| 0 | Engine | Showdown running in Node workers via pnpm; random and max-damage bots; bridge to Python; real decisions/sec measured on the M1 |
| 1 | Data and inputs | Champions format confirmed (or stop and ask); usage-based team generator; observation encoder (ready for closed sheets); fact calculator with its test suite passing |
| 2 | Framework | PyTorch vs MLX chosen from the benchmark; model built at ~5–10M parameters |
| 3 | Self-play | PPO loop, league, gate and yardsticks running around the clock; trains until it plateaus |
| 4 | Test page | Save a team and play against the model |

## Prior work this draws on
- **TD-Gammon** (backgammon): self-play in a game with dice; hand-crafted features made it much stronger.
- **AlphaGo Zero / AlphaZero:** learning from zero; promoting a new network only at 55% against the best.
- **OpenAI Five** (Dota 2): PPO at scale; pre-processed inputs; "surgery" to change inputs mid-training, and the lesson to design inputs for the final setup. [Paper](https://arxiv.org/abs/1912.06680)
- **AlphaStar** (StarCraft II): a league of past agents to prevent strategy cycling.
- **DeepNash** (Stratego): hidden information handled with explicit "unknown" inputs; no search at play time. [Paper](https://arxiv.org/abs/2206.15378)
- **VGC-Bench** (VGC doubles): per-Pokémon observation layout; trains on open team sheets. [Paper](https://arxiv.org/abs/2506.10326)
- **Metamon** (Showdown singles): transformer agents reaching strong ladder play. [Paper](https://arxiv.org/abs/2504.04395)
