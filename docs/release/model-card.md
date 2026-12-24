---
license: mit
tags:
  - reinforcement-learning
  - self-play
  - pokemon
  - vgc
---

<!-- Draft. Replace every TBD, and copy this file to the model's repository as README.md. -->

# Vespasian MD V1

Vespasian MD V1 plays Pokémon VGC doubles under Regulation M-D of Pokémon Champions. It learned only by playing against
itself, starting from random moves, on one M1 MacBook Air. [How it learned](https://claude.ai/artifact/BEyfQvV4wyfru9cL1BhqDs)
explains this for beginners. The code is at [infinitetrooper/vespasian](https://github.com/infinitetrooper/vespasian).

## Use it

Set up the code as its README says, put the file in `.cache/models/`, give the bot a Showdown account and a team (`docs/play.md`), then run:

```sh
uv run python showdown-live start --model-file .cache/models/TBD.safetensors
```

It needs this project's code. It does not load in `transformers`.

## Details

| | |
| --- | --- |
| Type | Transformer, about 5 million parameters |
| Input | The battle as one player sees it, with computed damage and speed facts |
| Output | A choice among the legal actions, and a win chance |
| Training | PPO self-play, 20% of games against past versions, win or loss as the only reward |
| Internal version | TBD |
| Games played in training | TBD |
| Code | Git tag TBD |
| File checksum (sha256) | TBD |

## Results

| Test | Games | Result |
| --- | --- | --- |
| Against a random bot | TBD | TBD |
| Against a bot that always picks the most damage | TBD | TBD |
| Showdown, rated, best of three | TBD | TBD |

Showdown matches bots only with other bots and people who chose to play bots. A rating from there cannot be compared with ordinary players' ratings.

## Limits

- It trained only with Regulation M-D, open team sheets, single games and the 100 most used Pokémon.
- It does not look ahead, and does not remember earlier games of a set.
- Do not use it for advice during tournament games.

## Credits

Built on [Pokémon Showdown](https://github.com/smogon/pokemon-showdown) and Smogon's usage statistics. Pokémon and
related names are trademarks of Nintendo, Creatures Inc. and GAME FREAK inc. This is an unofficial fan project,
not affiliated with or endorsed by them, The Pokémon Company, Smogon or Pokémon Showdown.
