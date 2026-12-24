# Playing against Vespasian

You play it on Pokémon Showdown: the bot goes online there with its own account, and you or anyone else challenges it.

## Before the first time

1. **Register the bot with Showdown.** Showdown requires every bot to be registered with its staff, and running an unregistered
   one [can get you banned](https://www.smogon.com/forums/threads/initial-policy-on-bots.3789528/). Type `/ht` in Showdown's
   chat, then choose *Something else* and *I want to register my bot*.
2. **Give it the account.** Copy `showdown-live/.env.example` to `showdown-live/.env` and fill in the bot's name and password.
   Then run `chmod 600 showdown-live/.env`, so that other users of the computer cannot read it.
3. **Give it a team.** Paste one team, as text from Showdown's **Import/Export** button, into `showdown-live/team.txt`.

Git ignores both files. The password is read from `.env` and from nowhere else, and it is never printed or saved.

## Start it

```sh
uv run python showdown-live start
```

This plays the best version of the training run in `runs/final`. Use `--league <run folder>` for another run, `--model 6` for its
version 6, or `--model-file .cache/models/<name>.safetensors` for a downloaded model. The model is chosen once, at the
start: to play a newer version, stop the bot and start it again.

Before it connects, it checks the account file, the team and the model, and says what is wrong if something is. It also
refuses to play when the server's version or rules differ from the ones it was built for.

It then does two things, one game or set at a time:

- **It plays rated games**, best of one. `--format bo3` makes them best of three. The bot never plays unsuspecting people:
  Showdown matches a registered bot only with other bots and with people who chose to play bots. If Showdown does not list
  the account as a bot, it says so and plays challenges only.
- **It accepts challenges** in both formats. A challenge that comes during the search is played first. During a game, every
  challenge is turned down.

Useful options:

| Option | What it does |
|---|---|
| `--challenges-only` | No rated games |
| `--max-games 10` | Stops after 10 finished games or sets, rated or not |
| `--chat-win-chance` | Says "I think I win X%" in the battle chat, and names anything in your team that it rarely saw in training |
| `--top` | Always plays the move it likes best, instead of sometimes choosing another good one |

It was trained with open team sheets only. In best of one an opponent can keep theirs closed: the bot then plays on what
it sees, and those games are reported apart. In best of three the sheets are always open.

## Stop it

- The first Ctrl-C finishes the open game or set and stops. It waits at most 20 minutes, or an hour for a set.
- A second Ctrl-C leaves at once, which can lose the game.

If the connection is lost, the bot connects again by itself, after 5 seconds at first and at most about 6 minutes between
tries, and finishes the game that was open. The game's timer keeps running meanwhile. If the bot itself fails to choose
a move, it finishes that game and stops.

## Results

```sh
uv run python showdown-live results
```

This shows, for each model that played, its rated games with the rating before and after, and its challenges apart. It reads
the saved games in `showdown-live/games/` and connects to nothing. Showdown shows the present rating at
`https://pokemonshowdown.com/users/<bot name>`. That rating is one among bots and people who chose to play them, not a
rank on the normal ladder.

## Next to a training run

The bot can run on the computer that is training. It runs at low priority, so training goes first, but it still takes some
of the processor and memory, so training is a little slower while it plays. In a Linux container its two processes used
about 0.6 GB together; this was not measured on a Mac. The bot only reads the training run's folder. It runs the code in
this folder, also for a run that trains from its own copy: a version made with other model inputs is refused with the reason.
