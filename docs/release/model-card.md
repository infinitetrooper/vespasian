---
license: mit
library_name: vespasian
pipeline_tag: reinforcement-learning
tags:
  - reinforcement-learning
  - deep-reinforcement-learning
  - self-play
  - ppo
  - game-ai
  - pokemon
  - pokemon-showdown
  - vgc
model-index:
  - name: Vespasian MD V1
    results:
      - task:
          type: reinforcement-learning
          name: Pokémon VGC doubles, Regulation M-D
        dataset:
          name: Self-test, 1,000 games against a bot that always picks the most damage
          type: vespasian-maxdamage
        metrics:
          - type: win_rate
            name: Games won (%)
            value: {{MAXDAMAGE_VALUE}}
      - task:
          type: reinforcement-learning
          name: Pokémon VGC doubles, Regulation M-D
        dataset:
          name: Self-test, 1,000 games against a bot that plays at random
          type: vespasian-random
        metrics:
          - type: win_rate
            name: Games won (%)
            value: {{RANDOM_VALUE}}
---

# Vespasian MD V1

A small model that plays Pokémon VGC doubles (Pokémon Champions, Regulation M-D). It started from random moves and learned only by
playing against itself, on one M1 MacBook Air.

**It is an early model: it loses more games than it wins on Pokémon Showdown.** [What comes next](#what-comes-next) says what the
next ones are built to fix.

- **Play it:** one line, below
- **How it learned, for beginners:** [the presentation](https://claude.ai/artifact/BEyfQvV4wyfru9cL1BhqDs)
- **Code:** [infinitetrooper/vespasian](https://github.com/infinitetrooper/vespasian)

## Play against it

Paste this into a terminal, on a Mac with an M chip or on 64-bit Intel or AMD Linux:

```sh
curl -fsSL https://raw.githubusercontent.com/infinitetrooper/vespasian/main/get/md-v1.sh | sh
```

It gets everything it needs, downloads this model, starts a private Pokémon Showdown server on your computer, and opens Showdown's
page in your browser. Challenge **Vespasian** there. You need no account, and it gives you a team to paste if you have none.

- **The first time takes several minutes** and, on Linux, about 7 GB of disk. After that the same line starts it in seconds.
- **Everything goes into one folder,** `~/.vespasian`. It never uses `sudo`. Delete the folder to remove it all. You can
  [read the script](https://github.com/infinitetrooper/vespasian/blob/main/get/md-v1.sh) first.
- **Use Chrome if you can.** Ctrl-C in the terminal stops the game. It needs no graphics card.

With your own copy of the [code](https://github.com/infinitetrooper/vespasian), it is `./play.sh MD-V1`:

| You want to | Do this |
| --- | --- |
| Give the bot a team | `./play.sh --team my-team.txt`, with a team from Showdown's Import/Export |
| Use a file you downloaded yourself | `./play.sh --model-file {{NAME}}.safetensors` |
| Put it online as a Showdown bot | [docs/play.md](https://github.com/infinitetrooper/vespasian/blob/main/docs/play.md). Showdown wants every bot registered first |

This is not a language model, so Ollama, LM Studio and `transformers` cannot run it. It needs this project's code, which turns a
battle into the numbers the model reads.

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

## What comes next

Later models are being built to fix what this one gets wrong:

| Where V1 falls short | What is being done |
| --- | --- |
| **It knows about a third of the legal Pokémon.** It trained with the 100 most used in Regulation M-C, the season before; Regulation M-D allows 289. It plays worse with and against the others. | MD V2 is built to train with every legal Pokémon, item, ability and move. |
| **It never trained with closed team sheets,** and does clearly worse against them. | MD V2 trains with open and closed sheets. |
| **By itself it does not look ahead.** | The bot can play each good choice out one turn further before it picks. Results with that will be added here. |
| **It stopped improving early.** | New training settings are being tested before MD V2 starts its long run. |

MD V2 is not trained yet, so none of this is a result. It will be released only if it beats this model.

## Limits

- It is an experiment in learning on one laptop, not a strong player.
- It plays Regulation M-D doubles only, and does not remember earlier games of a set.
- Do not use it for advice during rated or tournament games. Showdown's staff [treat that as
  cheating](https://www.smogon.com/forums/threads/initial-policy-on-bots.3789528/).

## Details

| | |
| --- | --- |
| Type | Transformer, about 5 million parameters |
| Input | The battle as one player sees it, with computed damage and speed facts |
| Output | A choice among the legal actions, and a win chance |
| Training | PPO self-play, 20% of games against past versions, win or loss as the only reward |
| Learned from | {{UPDATES}} updates of 8,192 decisions each |
| Training iteration | {{ITERATION}}, the last and best one of its training run. An iteration is a model that beat the one before it, not a release |
| Code it was trained with | Git tag `MD-V1` |
| Files | `{{NAME}}.safetensors`, the model; `config.json`, its name and checksum |
| Checksum (sha256) | `{{SHA256}}` |

## Citation

```bibtex
@misc{vespasian-md-v1,
  title = {Vespasian MD V1: a Pokémon VGC model trained by self-play on one laptop},
  author = {infinitetrooper},
  year = {2026},
  url = {https://huggingface.co/infinitetrooper/vespasian-md}
}
```

## Credits

Built on [Pokémon Showdown](https://github.com/smogon/pokemon-showdown) and Smogon's usage statistics. Pokémon and
related names are trademarks of Nintendo, Creatures Inc. and GAME FREAK inc. This is an unofficial fan project,
not affiliated with or endorsed by them, The Pokémon Company, Smogon or Pokémon Showdown.
