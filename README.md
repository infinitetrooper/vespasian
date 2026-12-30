# Vespasian

Vespasian is an AI that teaches itself to play Pokémon VGC doubles. It started from random moves and learns only by
playing against itself and its own past versions, on one MacBook Air. It is given the rules, teams to play with and exact
damage numbers, but no human games and no strategy.

### ▶ [How Vespasian teaches itself Pokémon](https://claude.ai/artifact/BEyfQvV4wyfru9cL1BhqDs)

**New here? Start with that presentation.** It explains the idea from the beginning, with no machine learning background needed.

**[Vespasian MD V2](https://huggingface.co/infinitetrooper/vespasian-md)** is the newest release.

## Models

The models are published on Hugging Face, not kept in this repository.

| Model | What it is | Games won against the max-damage bot | Highest Elo on Showdown | Download |
| --- | --- | --- | --- | --- |
| **Vespasian MD V2** | The newest release. Knows all 289 legal Pokémon, and plays both open and closed team sheets. | 74.6% | 1715 | [Hugging Face](https://huggingface.co/infinitetrooper/vespasian-md) |
| **Vespasian MD V1** | The first release. Knows 100 Pokémon and open team sheets. | 73.6% | 1446 | [Hugging Face](https://huggingface.co/infinitetrooper/vespasian-md/tree/MD-V1) |

All of them play Pokémon Champions doubles under VGC 2026 Regulation M-D. The max-damage bot always picks the move that does the most
damage. Each model met it in 1,000 games on its own kind of teams, so the two figures can't be compared closely. The Elo is the highest
reached with look-ahead, against other bots and people who chose to play one.

A model's name says what it plays, then its version: "MD" is Regulation M-D, and "V1" is the first release for it.

## What it does

You give it a team. It picks which four Pokémon to bring and which two to lead, then chooses both Pokémon's actions
every turn. It also says how likely it thinks it is to win.

| | |
| --- | --- |
| Format | Pokémon Champions, VGC 2026 Regulation M-D, doubles |
| Team sheets | Open and closed, half of its training games each |
| Pokémon it trained with | All 289 legal ones, on 100,000 teams built from public data |
| Model | A transformer with about 5 million parameters |
| Training | Self-play with PPO, scored only on winning or losing |
| Hardware | One Apple M1 MacBook Air with 16 GB of memory |
| Look-ahead | None in training. The online bot can try out one turn before it moves. |

## Set it up

You need [uv](https://docs.astral.sh/uv/), Node 22.18 or newer, [pnpm](https://pnpm.io/installation), Rust and git.

```sh
git clone https://github.com/infinitetrooper/vespasian.git
cd vespasian
uv sync
uv run python -m vespasian.ops.bootstrap
```

It has been tried on an M1 Mac and on x86-64 Linux only. [docs/setup.md](docs/setup.md) has versions, checks and fixes for common problems.

## Play against it

When the bot is online, challenge **Vespasianus** on [Pokémon Showdown](https://play.pokemonshowdown.com) in the format
`[Gen 9 Champions] VGC 2026 Reg M-D`, or its best-of-three version. It takes one game at a time, and it is not always online.

Or play a published model on your own computer. It needs no account, and gives you a team if you have none. One line gets everything it needs:

```sh
curl -fsSL https://raw.githubusercontent.com/infinitetrooper/vespasian/main/get/md-v2.sh | sh
```

With this repository already on your computer, `./play.sh` does the same. For MD V1, use `get/md-v1.sh` in that line, or `./play.sh MD-V1`.

[docs/play.md](docs/play.md) has more on both, and on running a bot of your own.

## How it learns

1. The first iteration plays at random.
2. It plays against itself in the real [Pokémon Showdown](https://github.com/smogon/pokemon-showdown) simulator. One game in five is against a past iteration.
3. Moves that raised its chance of winning become more likely.
4. About every two hours it plays 1,000 test games against its best iteration. It takes over if it wins about 55% and does not do badly against older ones.
5. Training ends after 20 tests in a row without a new best iteration (12 for MD V1).

The models that a training run makes on the way are called iterations: I0, I1, I2 and so on. A version is a release, such as Vespasian MD V2. So "MD V2, I8" is iteration 8 of the training of MD V2. (MD V1's run was started before this, and calls its iterations V0, V1, V2.)

## What is in this repository

| Folder | What it holds |
| --- | --- |
| `vespasian/` | The model, training, self-tests and the commands (Python) |
| `engine/` | Running Showdown games, and teams (JavaScript) |
| `showdown-live/` | The bot on Pokémon Showdown (Python and JavaScript) |
| `calc/` | The damage calculator, checked against Showdown's own (Rust) |
| `encoder/` | Turns a battle into the model's input (Rust) |
| `inputs/` | The same in one faster step, for the next model (Rust) |
| `battles/` | The next model's games: many battles at once, with their inputs. Not used yet (Rust) |
| `data/` | Usage statistics, teams and tables |
| `docs/` | Design, decisions and test reports. [Start here.](docs/README.md) |

Showdown is pinned to one version, because the calculator was checked against exactly that one.

## Limits

- It knows one format and one regulation. Anything else is untested.
- It has met rare Pokémon much less often than common ones.
- Do not use it for advice during tournament games. Showdown's staff [treat that as cheating](https://www.smogon.com/forums/threads/initial-policy-on-bots.3789528/).

## Licence and credits

The code is under the [MIT licence](LICENSE). Vespasian would not exist without Pokémon Showdown and Smogon's usage
statistics. [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) lists everything it builds on.

### Pokémon trademarks

Pokémon, Pokémon character names and related marks belong to Nintendo, Creatures Inc. and GAME FREAK inc. This is an
unofficial fan project for research and learning. It is not affiliated with or endorsed by them, The Pokémon
Company, Smogon or Pokémon Showdown. This repository contains no Pokémon artwork, music or game files, and the MIT licence
covers only this project's own code.
