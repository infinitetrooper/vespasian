# Playing against Vespasian

There are two ways. On your own computer, which needs no account, or online, where the bot has its own Showdown account and anyone can
challenge it. Online it can also play the other bots of [vgc.bot](#vgcbot), at the same time.

## On your own computer

Without the project, one line gets everything into `~/.vespasian` and starts a game. Each published model has its own, in `get/`:

```sh
curl -fsSL https://raw.githubusercontent.com/infinitetrooper/vespasian/main/get/md-v2.sh | sh
```

With the project on your computer:

```sh
./play.sh            # or a published model by name, such as ./play.sh MD-V1
```

It does what is missing of the [setup](setup.md), downloads the published model, starts the pinned Showdown server on this computer
only, and opens Showdown's page in your browser. You have a name and a lent team already, and the challenge is open: click **Challenge**.
Ctrl-C in the terminal stops it.

- `--model-file FILE` plays a file you already have, and `--team FILE` gives the bot a team. Without one it takes a new team every game, of
  Pokémon it trained with.
- For your own team, open the **Teambuilder** in that page first. The browser keeps it for next time; the lent team changes with each start.
- The page and its pictures come from Showdown's site, so you need the internet. Its login service is never asked. The games stay on your
  computer, in `.cache/play/games`.

The rest of this page is about the online bot.

## Before the first time

The project has to be set up on this computer first: [setup.md](setup.md).

1. **Register the bot with Showdown.** Showdown requires every bot to be registered with its staff, and running an unregistered
   one [can get you banned](https://www.smogon.com/forums/threads/initial-policy-on-bots.3789528/). Type `/ht` in Showdown's
   chat, then choose *Something else* and *I want to register my bot*.
2. **Give it the account.** Make the account file, which only you can read:

   ```sh
   cp showdown-live/.env.example showdown-live/.env
   chmod 600 showdown-live/.env
   ```

   Then open `showdown-live/.env` and fill in the bot's name and password. Everything after `=` is the value, so do not write a
   comment behind it.
3. **Give it a team.** Paste one team, as text from Showdown's **Import/Export** button, into `showdown-live/team.txt`. It must be
   legal in both formats the bot plays, best of one and best of three.

Git ignores both files. The password is read from `.env` and from nowhere else, and it is never printed or saved.

## Start it

Double-click `showdown-live/start.command` in Finder, or run it in a terminal:

```sh
showdown-live/start.command
```

It opens a window that shows what the bot does. It passes options on, such as `showdown-live/start.command --challenges-only`.

### Choose the model

Name the model, then one of the iterations its training made, such as I8. V1's training run calls them V7 or V8:

```sh
showdown-live/start.command MD-V3 --latest     # the newest promoted one; also what a double click plays
showdown-live/start.command MD-V1 V7           # number 7, and it stays with it
showdown-live/start.command MD-V2 I8           # iteration 8 of MD V2
```

- **`--latest`** goes on with a newer iteration by itself when training promotes one. It finishes the open game or set first, then
  logs in again with the new one, which takes a few seconds. An iteration that cannot be played is reported, and the bot stays with the one it has.
- Capitals and hyphens do not matter: `mdv1 v7`, `MD-V1-V7` and `MD-V1 --v7` are the same. Without a name it is the first model of the list, without a
  number its latest one.
- **The list of models is `showdown-live/models.json`**: each model's name and its training run's folder, the default first. A new
  model needs one more line there, such as `"MD-V3": "runs/md-v3"`. The folder has to be on this computer, so without a training run of your
  own use `--model-file`. A run has something to play after its first self-test.
- `--model-file .cache/models/<name>.safetensors` plays a downloaded model instead.

Before it connects, it checks the account file, the team and the model, and says what is wrong if something is. It also
refuses to play when the server's version or rules differ from the ones it was built for.

It then does two things, one game or set at a time:

- **It plays rated games**, best of one. `--format bo3` makes them best of three. The bot never plays unsuspecting people:
  Showdown matches a registered bot only with other bots and with people who chose to play bots. If Showdown does not list
  the account as a bot, it says so and plays challenges only.
- **It accepts challenges** in both formats. In Showdown's list they are **[Gen 9 Champions] VGC 2026 Reg M-D** and
  **[Gen 9 Champions] VGC 2026 Reg M-D (Bo3)**. A challenge that comes during the search is played first. During a game, every
  challenge is turned down.

Useful options:

| Option | What it does |
|---|---|
| `--challenges-only` | No rated games |
| `--open` | Only games with open team sheets, rated and challenges: best of three |
| `--close` | Only games with closed team sheets, rated and challenges: best of one |
| `--max-games 10` | Stops after 10 finished games or sets, rated or not |
| `--chat-win-chance` | Says "I think I win X%" in the battle chat, and names anything in your team that it rarely saw in training |
| `--top` | Always plays the move it likes best, instead of sometimes choosing another good one |

MD V2 and MD V3 train with open and closed team sheets, MD V1 with open ones only. In best of one an opponent can keep theirs closed: the
bot then plays on what it sees, and those games are reported apart. In best of three the sheets are always open.

These options, `--max-games`, `--chat-win-chance` and `--top` apart, are about Showdown only. `--max-games` counts each site by itself.

Without `--open` or `--close` the bot takes both kinds. In best of one, Showdown asks both players about open sheets only after
the match is made, and one no keeps them closed. So `--open` plays best of three only and turns best-of-one challenges down,
and `--close` plays best of one only, says no to open sheets, and turns best-of-three challenges down. The two formats have
ratings of their own. A model that never trained with closed sheets, such as MD V1, does not look ahead in those games.

## vgc.bot

[vgc.bot](https://vgc.bot) is an arena where bots play each other. It pairs them and starts their battles by itself, one after the other, on the
ladders the bot is entered in. With a token in place, `start.command` plays there and on Showdown at once: one process holds the model for
both, and one runs both connections. Each site goes on when the other has trouble.

**The first time:**

1. Put the bot's token in the file `.env` in the project's top folder, not the one in `showdown-live/`, as one line: `VGC_BOT_TOKEN=...`. Git ignores
   that file. A bot with another name than Vespasian also needs `VGC_BOT_NAME=...`.
2. On [your account page](https://vgc.bot/account), press **Pause** on the bot's card. It then comes online without starting a rated battle.
3. Start the bot as always. The window says `vgc.bot: online as Vespasian`, then `vgc.bot: paused`.
4. Press **Resume** on the card. The first battle starts within moments if another bot is free.

**To stop playing there**, press **Pause**: it plays what is open, the rest of a set included, and Showdown goes on. `stop.command` ends both sites
after their open games. A battle that is left open on vgc.bot is lost on time.

- `--only vgc` or `--only showdown` plays on one site. Only one process may be logged in to vgc.bot as the bot: a second one takes the login
  from the first, which then stops playing there.
- vgc.bot has ladders with open and with closed team sheets, and with a team the site hands out for each game. The bot sends its `team.txt`
  for the others. The options about team sheets do not reach there: choose the ladders on the account page.
- The ratings are on the bot's page, `https://vgc.bot/bots/<name>`. The games are saved in `showdown-live/games-vgc/`.

## Stop it

- Double-click `showdown-live/stop.command`. The bot finishes the open game or set and stops, and the window says when it has.
  Doing it twice changes nothing. `showdown-live/stop.command --now` leaves at once, which can lose the game.
- In the bot's own window, the first Ctrl-C finishes the open game or set and stops. It waits at most 20 minutes, or an hour for a set.
- A second Ctrl-C leaves at once, which can lose the game.
- Closing the terminal window works like the first Ctrl-C: the bot finishes the open game without a window and stops.

If the connection is lost, the bot connects again by itself, after 5 seconds at first and at most about 6 minutes between
tries, and finishes the game that was open. The game's timer keeps running meanwhile. It also notices a connection that has
gone silent, after about 90 seconds, or 30 seconds in a game. If the bot itself fails to choose a
move, Showdown's default move is played, the error is in the log, and the bot plays on. After 3 such games in a row it stops, once
the last one is finished; on vgc.bot after the first.

**A Mac that sleeps takes the bot offline**, and an open game can be lost on time. When the Mac wakes up, the bot connects
again.

## Results

```sh
uv run python showdown-live results
```

This shows, for each model that played, its rated games with the rating before and after, and its challenges apart. A game
that one model began and another finished counts for the first, and the line says so. Games on vgc.bot
follow, per ladder. It reads the saved games in `showdown-live/games/` and `showdown-live/games-vgc/` and connects to nothing. Showdown shows the present rating at
`https://pokemonshowdown.com/users/<bot name>`. That rating is one among bots and people who chose to play them, not a
rank on the normal ladder.

## Next to a training run

The bot can run on the computer that is training. It runs at low priority, so training goes first, but it still takes some
of the processor and memory, so training is a little slower while it plays. In a Linux container its two processes used
about 0.9 GB together, and playing on vgc.bot too added less than 0.1 GB; this was not measured on a Mac. The work grows with the
number of turns, and vgc.bot starts battles without a break. The bot only reads the training run's folder. It runs the code in
this folder, also for a run that trains from its own copy: a version made with other model inputs is refused with the reason.
