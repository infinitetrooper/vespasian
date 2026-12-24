# showdown-live

The bot on Pokémon Showdown. It is the only way to play against Vespasian. How to use it: [docs/play.md](../docs/play.md).

```sh
uv run python showdown-live start
uv run python showdown-live results
```

## How it works

```
 python showdown-live start            the model, on the CPU; asks nobody and listens on 127.0.0.1 only
        |  127.0.0.1                   one decision in, one choice out
 node src/main.js                      Showdown's protocol: log in, search, take challenges, play
        |  wss, https
 sim3.psim.us, play.pokemonshowdown.com
```

1. `start` checks `.env`, `team.txt` and the model, and loads the model. Nothing is connected yet.
2. It asks the server for its version and rules and compares them with the pinned Showdown. A difference ends it.
3. It starts the Node client and gives it the password on standard input. The client sends it once, to Showdown's login
   server, which answers with a signed text that logs the bot in.
4. The client searches for a rated game and listens for challenges, one game at a time (`src/ladder.js`).
5. For each turn it rebuilds the model's inputs from Showdown's messages, asks the model, and sends the choice.
6. When the connection is lost, the client ends. `start` waits, checks the server again and starts a new client, which takes
   up the open game.

No Showdown server and no web page run on this computer.

## Files

| Path | What it is |
|---|---|
| `.env`, `team.txt` | The account and the team. Yours; git ignores them. |
| `games/` | Saved games, one folder each; `results.jsonl`, `ladder.jsonl` (rated games), `messages.jsonl` (everything the bot sent), `bot.log`, `session.lock` while it runs. Git ignores it. |
| `showdown_live/` | The Python side |
| `src/` | The Node side |
| `livetest/` | Test tools only: a local Showdown server, a login server for it and a scripted opponent |
| `tests/` | The tests. They connect to this computer only. |

The part that turns Showdown's messages into the model's inputs is `engine/src/bot/`, because training's own checks use it too.

## Left over from before

The bot used to have a local mode with its own server and page, and could keep its password in the macOS keychain.
Nothing uses these any more, and you can delete them: `.cache/showdown-client`, `runs/bot-client`, and the keychain item
`vespasian-showdown`. The `games/` folder at the project's root holds the games saved then.
