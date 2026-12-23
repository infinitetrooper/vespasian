# Playing against Vespasian

## On your own computer

```sh
uv run python -m vespasian.bot play --model-file .cache/models/<name>.safetensors
```

Open the address it prints, choose any name, build a team and challenge the bot. Press Ctrl-C to stop. The server only
accepts connections from your own computer. **Do not put it on the internet:** it runs with login checks turned off.

From a training run, use `--league <run folder>` instead of `--model-file` to play its best version.

## On the real Showdown server

Showdown requires every bot to be registered with its staff, and running an unregistered one [can get you
banned](https://www.smogon.com/forums/threads/initial-policy-on-bots.3789528/). Type `/ht` in Showdown's chat, then
choose *Something else* and *I want to register my bot*.

Give the password in the environment variable `VESPASIAN_BOT_PASSWORD`, or on a Mac in the keychain under the service name
`vespasian-showdown`. It is never saved or printed.

**Accept challenges** until you press Ctrl-C:

```sh
uv run python -m vespasian.bot live --confirm-live --account <bot name> --model-file .cache/models/<name>.safetensors
```

**Play rated games.** The bot never plays unsuspecting people: Showdown matches a registered bot only with other bots and with
people who chose to play bots, and the bot refuses to search if Showdown does not list its account as a bot. This changes the account's rating, so it needs its own confirmation, a number of games and a team:

```sh
uv run python -m vespasian.bot live --confirm-live --account <bot name> --model-file .cache/models/<name>.safetensors \
    --ladder bo3 --confirm-ladder --max-games 10 --team <team file>
```

- `bo3` is best of three, and counts sets. Its team sheets are always open, as in training. In `bo1` an opponent can hide theirs.
- The team file holds one team, as text from Showdown's **Import/Export** button. It is checked before the bot connects.
- It plays one game or set at a time, and turns down challenges meanwhile.
- The first Ctrl-C finishes the open game and stops. A second one leaves at once, which can lose the game.
- If the connection is lost, run the same command again quickly, with the same team: it finishes the open game first. The
  timer keeps running meanwhile.
- If the bot itself fails to choose a move, it finishes that game and stops.
- Few opponents are available, so finding a game can take long. The rating is one among bots and people who chose to play
  them, not a rank on the normal ladder.

The bot refuses to play if the server's version or rules differ from the ones it was built for.

See the results so far, with best of one and best of three apart, and open and closed team sheets apart:

```sh
uv run python -m vespasian.bot results
```
