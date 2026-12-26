---
license: mit
library_name: vespasian
pipeline_tag: reinforcement-learning
tags:
  - reinforcement-learning
  - deep-reinforcement-learning
  - self-play
  - game-ai
  - pokemon
  - pokemon-showdown
  - vgc
model-index:
  - name: Vespasian MD
    results:
      - task:
          type: reinforcement-learning
          name: Pokémon VGC doubles, Regulation M-D
        dataset:
          name: 1,000 games against a bot that always picks the most damage
          type: vespasian-maxdamage
        metrics:
          - type: win_rate
            name: Games won (%)
            value: {{MAXDAMAGE_VALUE}}
      - task:
          type: reinforcement-learning
          name: Pokémon VGC doubles, Regulation M-D
        dataset:
          name: 1,000 games against a bot that plays at random
          type: vespasian-random
        metrics:
          - type: win_rate
            name: Games won (%)
            value: {{RANDOM_VALUE}}
---

# Vespasian: Pokémon Champions Regulation M-D

A small model that plays Pokémon VGC doubles. It has {{PARAMETERS}} million
parameters, is a {{SIZE}} MB file, and runs on a laptop without a graphics card. It learned by self-play:
[the code](https://github.com/infinitetrooper/vespasian) shows how.

## Play against it

Paste this into a terminal, on a Mac with an M chip or on 64-bit Intel or AMD Linux:

```sh
curl -fsSL https://raw.githubusercontent.com/infinitetrooper/vespasian/main/get/md-v1.sh | sh
```

It gets everything it needs, downloads this model, starts a private Pokémon Showdown server on your computer, and opens Showdown's
page in your browser. Click **Challenge** there. You need no account, and it lends you a team.

- **The first time takes several minutes** and, on Linux, about 7 GB of disk. After that the same line starts it in seconds.
- **Everything goes into one folder,** `~/.vespasian`. It never uses `sudo`. Delete the folder to remove it all. You can
  [read the script](https://github.com/infinitetrooper/vespasian/blob/main/get/md-v1.sh) first.
- Ctrl-C in the terminal stops the game.

With your own copy of the [code](https://github.com/infinitetrooper/vespasian), it is `./play.sh`:

| You want to | Do this |
| --- | --- |
| Give the bot a team | `./play.sh --team my-team.txt`, with a team from Showdown's Import/Export |
| Use a file you downloaded yourself | `./play.sh --model-file {{NAME}}.safetensors` |
| Put it online as a Showdown bot | [docs/play.md](https://github.com/infinitetrooper/vespasian/blob/main/docs/play.md). Showdown wants every bot registered first |

This is not a language model, so Ollama, LM Studio and `transformers` cannot run it. It needs this project's code, which turns a
battle into the numbers the model reads.

## Results

Against simple bots:

| Against | Games | Result |
| --- | --- | --- |
| A bot that plays at random | {{RANDOM_GAMES}} | {{RANDOM_RATE}} |
| A bot that always picks the most damage | {{MAXDAMAGE_GAMES}} | {{MAXDAMAGE_RATE}} |

On Pokémon Showdown, in rated best-of-one games. With look-ahead, the bot tries out one turn before it moves:

| | With look-ahead | Without |
| --- | --- | --- |
| **Highest Elo reached** | **{{LOOKAHEAD_PEAK}}** | {{SHOWDOWN_PEAK}} |
| Elo after the last game | {{LOOKAHEAD_RATING}} | {{SHOWDOWN_RATING}} |
| All games | {{LOOKAHEAD_ALL}} | {{SHOWDOWN_ALL}} |
| Open team sheets | {{LOOKAHEAD_OPEN}} | {{SHOWDOWN_OPEN}} |
| Closed team sheets | {{LOOKAHEAD_CLOSED}} | {{SHOWDOWN_CLOSED}} |
| Ended early by a forfeit or the timer | {{LOOKAHEAD_FORFEITS}} | {{SHOWDOWN_FORFEITS}} |

Look-ahead works with open team sheets only, so with closed ones the bot played without it. The highest Elo came right after a game
with {{LOOKAHEAD_PEAK_SHEETS}} sheets.

It played three teams with look-ahead and one without, all on the same account. Showdown matches bots only with other bots and with
people who chose to play bots, so these ratings cannot be compared with ordinary players' ratings.

## Limits

- **It loses more games than it wins on Showdown.**
- **It knows about a third of the legal Pokémon:** the 100 most used in Regulation M-C, the season before. Regulation M-D allows 289, and it
  plays worse with and against the others.
- **It is made for open team sheets,** and does clearly worse against closed ones.
- Look-ahead is an option of the online bot. The play command above runs without it.
- It does not remember earlier games of a set.
- Do not use it for advice during rated or tournament games. Showdown's staff [treat that as
  cheating](https://www.smogon.com/forums/threads/initial-policy-on-bots.3789528/).

## Details

| | |
| --- | --- |
| Type | Transformer, trained by self-play |
| Size | {{PARAMETERS}} million parameters, {{SIZE}} MB |
| Input | The battle as one player sees it, with computed damage and speed facts |
| Output | A choice among the legal actions, and a win chance |
| Files | `{{NAME}}.safetensors`, the model; `config.json`, its name and checksum |
| Versions | The newest release is on this page. Each release keeps its own tag, listed under *Files and versions* |
| Checksum (sha256) | `{{SHA256}}` |

## Citation

```bibtex
@misc{vespasian-md,
  title = {Vespasian: a self-play model for Pokémon Champions Regulation M-D},
  author = {infinitetrooper},
  year = {2026},
  url = {https://huggingface.co/infinitetrooper/vespasian-md}
}
```

## Credits

Built on [Pokémon Showdown](https://github.com/smogon/pokemon-showdown) and Smogon's usage statistics. Pokémon and
related names are trademarks of Nintendo, Creatures Inc. and GAME FREAK inc. This is an unofficial fan project,
not affiliated with or endorsed by them, The Pokémon Company, Smogon or Pokémon Showdown.
