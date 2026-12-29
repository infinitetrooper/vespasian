# showdown-live

The bot on Pokémon Showdown and vgc.bot, and `play`, which starts a downloaded model on your own computer. How to use both: [docs/play.md](../docs/play.md).

```sh
cp showdown-live/.env.example showdown-live/.env      # once: then fill in the name and the password
chmod 600 showdown-live/.env
showdown-live/start.command      # or double-click it in Finder: the first model in models.json, its latest version
showdown-live/start.command MD-V1 V7                  # or a model and one of its iterations (MD-V2 I8; V1's run says V8)
showdown-live/stop.command       # finishes the open game first
uv run python showdown-live results

./play.sh                        # a downloaded model against you, on this computer only: no account
```

The project has to be set up first ([docs/setup.md](../docs/setup.md)). `showdown-live/team.txt` holds the bot's team, which must
be legal in best of one and best of three.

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
5. For each turn it rebuilds the model's inputs from Showdown's messages, asks the model, and sends the choice (with a
   look-ahead it first plays the best choices out, `src/look_ahead.js`).
6. When the connection is lost, the client ends. `start` waits, checks the server again and starts a new client, which takes
   up the open game. A connection can die without being closed (Wi-Fi gone, a Mac that slept): after 60 seconds without a word
   the client asks the server for its own user details, and 30 seconds later without an answer it is lost. In a game that is
   20 and 10 seconds.
7. With `latest`, `start` looks for a newer promoted version after each game, and every 30 seconds while none is open. For one, the client
   ends between games as in step 6, and the next one plays with the new version. An open game always keeps its version.
8. With `VGC_BOT_TOKEN` in the project's `.env`, the bot also plays on vgc.bot (`src/vgc.js`). The two connections then share one Node process
   (`src/main.js --host`) and one copy of the model. Each is made again, stopped and moved to a newer version by itself. Steps 2 and 4
   do not apply there: the site starts the battles, and says nothing about its version.
9. `stop.command`, the first Ctrl-C, or closing the terminal finishes the open game and stops. A second Ctrl-C leaves at once.

## Looking ahead

`start --look-ahead 2` plays each good choice out two turns deep before choosing (1 to 3; `off` for none). Settings go in the same
way: `--look-ahead depth=2,worlds=2,budget_ms=3000`; the names are those of `look_ahead.play` in
[docs/think-ahead-plan.md](../docs/think-ahead-plan.md), section 4.1. Without the flag the bot does what the model's own settings
say, and nothing for a model that says nothing.

A move is sent within `budget_ms` (5000 when it is not given), counted from the server's request. When the time is short, or the
position is one the simulation does not support, the bot plays the move it had without looking ahead. The win chance it says and
saves is always the model's own, from before looking ahead. Each turn's table is in the game's `odds.jsonl`. With closed team
sheets only a model that plays them by guesses can look ahead.

Chat, names and private messages come from strangers. What they write is never sent back or run: the client builds every
command itself, from checked room ids and plain user ids, and reads the server's sentences only where the server writes them.

No Showdown server and no web page run on this computer with `start`. `play` runs the pinned Showdown server on 127.0.0.1
(`showdown_live/local.py`) and serves Showdown's own page from this computer (`src/play_page.js`).

## Files

| Path | What it is |
|---|---|
| `start.command`, `stop.command` | Start and stop the bot. macOS runs a `.command` file on a double click; a `.sh` file would open in an editor. |
| `.env`, `team.txt` | The account and the team. Yours; git ignores them. |
| `models.json` | The models `start` knows by name, and their training runs' folders. The first is the default. |
| `games/` | Saved games, one folder each; `results.jsonl`, `ladder.jsonl` (rated games), `messages.jsonl` (everything the bot sent), `bot.log`, `session.lock` while it runs. Git ignores it. |
| `games-vgc/` | The same for vgc.bot; its `ladder.jsonl` names each battle's ladder and has no ratings, which are on the site. |
| `showdown_live/` | The Python side |
| `src/` | The Node side |
| `livetest/` | Test tools, never loaded by the product: a login server and a scripted opponent for a local Showdown server, and a stand-in for vgc.bot (`arena.js`) |
| `tests/` | The tests. They connect to this computer only. |

The part that turns Showdown's messages into the model's inputs is `engine/src/bot/`, because training's own checks use it too.

## Left over from before

The bot used to have a local mode with its own server and page, and could keep its password in the macOS keychain.
Nothing uses these any more, and you can delete them: `.cache/showdown-client`, `runs/bot-client`, and the keychain item
`vespasian-showdown`. The `games/` folder at the project's root holds the games saved then.
