# Decisions and boundaries

Everything we've agreed on so far, with the reason where it matters. All decisions were made on 2026-12-13 unless noted. Anything not listed here, or listed under **Open**, hasn't been decided yet.

## Game and format

| Decision | Choice | Notes |
|---|---|---|
| Battle type | VGC doubles | Not singles. |
| Regulation | Pokémon Champions, whichever Champions format on Showdown has the most data | If there's too little usage data (or none), **stop and ask**. No automatic fallback. |
| Pokémon pool | Top ~100 by usage | |
| Match format | Single games (Bo1) | Best-of-3 sets are out of scope for now. |
| Team preview | The model decides which 4 to bring and which 2 to lead | |

## Information each side sees

| Decision | Choice | Notes |
|---|---|---|
| Team sheets | **Open team sheets** for the first training run | Both sides see species, items, abilities, moves and the battle-mechanic choice (e.g. Tera type / Mega). Stat spreads stay hidden. |
| Closed team sheets | Possibly a later training run, once there's a good open-sheet model | It would continue from the open-sheet model, with a mix of open and closed games so it doesn't forget open-sheet play. |
| Input ready for closed sheets | **Yes, from day one** | Every opponent detail gets a known/unknown marker, plus a revealed-so-far record and a rules flag. During open-sheet training the markers are always "known". Why: adding inputs later works (OpenAI Five's "surgery"), but costs tooling, every stored past version has to be patched too, and a patched model plateaued below one built for the final setup. |

## Teams

| Decision | Choice | Notes |
|---|---|---|
| Team source | Built from Showdown usage stats | If the data isn't detailed enough, we build a generator that makes sensible teams from those stats. |
| Stat spreads | Mostly sampled from usage stats, plus a small share of unusual/random ones | So the model doesn't assume every opponent is standard. |

## Training

| Decision | Choice | Notes |
|---|---|---|
| Method | Reinforcement-learning self-play with PPO | Each move is graded by how much it changed the predicted win chance. Learning is continuous; versions are snapshots. |
| Starting point | **Pure zero**: random weights | No human replays and no copying of a scripted bot first. |
| Reward | **Win/loss only** (+1 win, 0 loss) | No in-game hints such as rewards for knockouts or HP lead. |
| Model inputs | Raw state **plus hand-computed facts** | Facts include damage ranges, likely speed order, type matchups and KO flags. They must be computed with **Showdown's own code** (items, abilities etc. change them) and **rigorously tested** for correctness. |
| Model size | Medium, **~5–10M parameters** | |
| Output names | Keep the standard names **policy** (what to do) and **value** (win chance) | |

## Evaluation and versioning

| Decision | Choice | Notes |
|---|---|---|
| Gate | A snapshot becomes V(n+1) if it wins **≥55%** against the current best **and** never drops **below 45%** against any older version | About **1,000 games per check** (roughly ±3% margin of error). |
| League | Past versions are kept as training opponents | Stops the model from cycling between strategies (rock-paper-scissors). |
| Yardsticks | A random bot and a max-damage bot | Win rates against them are logged for every snapshot. They aren't part of the gate. |
| Stopping point | When improvement **plateaus**: several consecutive gate checks produce no new version | The exact number of checks isn't set yet. |

## Compute

| Decision | Choice |
|---|---|
| Where | Locally only, on an Apple M1 (4P + 4E cores, 16 GB) |
| How much | The Mac is dedicated to this; use everything, around the clock |

## Using the model

| Decision | Choice |
|---|---|
| Look-ahead at decision time | None: answers come straight from the model |
| In-match tool | Deferred; not a goal of the initial training |
| Test page | Needed: save your own team and play against a random team controlled by the model |

## Tooling

| Decision | Choice |
|---|---|
| Default language | Python |
| Python packages / environments | `uv` (Homebrew Python 3.15; a uv-managed older Python if a library needs it) |
| Node | Only where recommended and approved: approved for the Showdown battle engine |
| Node packages | `pnpm` |
| Battle engine | Pokémon Showdown's simulator, run without a UI |

## Open

| Item | Status |
|---|---|
| ML framework: PyTorch vs MLX | Being benchmarked on the M1; you decide from the results |
| Plateau definition | How many failed gate checks in a row count as a plateau |
| Champions format | Confirm which format has the most data, whether it's enough, and which battle mechanic it uses |
| Opponent mix in self-play | Current self vs past versions; to tune during training |
| In-match tool design | Deferred |
