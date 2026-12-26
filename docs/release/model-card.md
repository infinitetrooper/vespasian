---
license: mit
tags:
  - reinforcement-learning
  - self-play
  - pokemon
  - vgc
---

# Vespasian MD V1

Vespasian MD V1 plays Pokémon VGC doubles under Regulation M-D of Pokémon Champions. It learned only by playing against
itself, starting from random moves, on one M1 MacBook Air. [How it learned](https://claude.ai/artifact/BEyfQvV4wyfru9cL1BhqDs)
explains this for beginners. The code is at [infinitetrooper/vespasian](https://github.com/infinitetrooper/vespasian).

## Use it

Set up the code as its README says, download `{{NAME}}.safetensors` from this page into `.cache/models/`, give the bot a Showdown account and a team (`docs/play.md`), then run:

```sh
uv run python showdown-live start --model-file .cache/models/{{NAME}}.safetensors
```

It needs this project's code. It does not load in `transformers`.

## Details

| | |
| --- | --- |
| Type | Transformer, about 5 million parameters |
| Input | The battle as one player sees it, with computed damage and speed facts |
| Output | A choice among the legal actions, and a win chance |
| Training | PPO self-play, 20% of games against past versions, win or loss as the only reward |
| Learned from | {{UPDATES}} updates of 8,192 decisions each |
| Training iteration | {{ITERATION}}, the last and best one of its training run. An iteration is a model that beat the one before it, not a release |
| Code | Git tag `MD-V1` |
| File checksum (sha256) | `{{SHA256}}` |

## Results

In the training run's own self-test:

| Against | Games | Result |
| --- | --- | --- |
| A bot that plays at random | {{RANDOM_GAMES}} | {{RANDOM_RATE}} |
| A bot that always picks the most damage | {{MAXDAMAGE_GAMES}} | {{MAXDAMAGE_RATE}} |

On Pokémon Showdown, in rated best-of-one games with one fixed team, without look-ahead:

| Games | Number | Result |
| --- | --- | --- |
| Open team sheets, as in training | {{SHOWDOWN_OPEN_GAMES}} | {{SHOWDOWN_OPEN}} |
| Closed team sheets, which it never trained with | {{SHOWDOWN_CLOSED_GAMES}} | {{SHOWDOWN_CLOSED}} |
| Ended early by a forfeit or the timer | {{SHOWDOWN_FORFEITS_GAMES}} | {{SHOWDOWN_FORFEITS}} |

Its rating after these games was {{SHOWDOWN_RATING}} Elo. Showdown matches bots only with other bots and with people who chose
to play bots, so this cannot be compared with ordinary players' ratings. Earlier models of the same training run played on the
same account, so the rating did not start fresh.

## Limits

- **It loses more games than it wins on Showdown.** It is an experiment in learning on one laptop, not a strong player.
- **It knows about a third of the legal Pokémon.** It trained with the 100 most used in Regulation M-C, the season before, while
  Regulation M-D allows 289. Teams often hold one it has never seen, and it plays those worse.
- **It never trained with closed team sheets,** and does clearly worse against them.
- It chooses from the current turn alone, and does not remember earlier games of a set. The bot can also play each good choice out one
  turn further before it picks (`--look-ahead`). Results with that will be added here once it has played a few hundred games.
- Do not use it for advice during tournament games. Showdown's staff [treat that as
  cheating](https://www.smogon.com/forums/threads/initial-policy-on-bots.3789528/).

## Credits

Built on [Pokémon Showdown](https://github.com/smogon/pokemon-showdown) and Smogon's usage statistics. Pokémon and
related names are trademarks of Nintendo, Creatures Inc. and GAME FREAK inc. This is an unofficial fan project,
not affiliated with or endorsed by them, The Pokémon Company, Smogon or Pokémon Showdown.
