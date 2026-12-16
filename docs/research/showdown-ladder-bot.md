# Vespasian on the Pokémon Showdown ladder

Research note, 2026-12-14. **Nothing here is decided or built yet.** The plan ([implementation-plan.md](../implementation-plan.md)) and [decisions.md](../decisions.md) are unchanged. The user will come back to this at the end of the build.

## The idea

The user wants an outside measure of how strong Vespasian is: a **rating** (a number that goes up when you win and down when you lose) earned by playing real opponents on Pokémon Showdown's public **ladder** (Showdown's ranked matchmaking queue). Each new release should earn a higher rating than the last. This is separate from the plan's own evaluation and **never blocks or slows training**: it happens after training, and only when the user starts it.

### The user's direction (2026-12-14; recorded in decisions.md 2026-12-15 as "Phase 8 is a Showdown bot", with a one-command local mode)

- Ladder play is run **at the end**, after training, and again for each new release.
- **Don't build the local test page.** Replace Phase 8 with the **integration needed to play on Showdown**.
- The user already has a personal Showdown account and will ask Showdown's staff to register a separate bot account.

## How it works end to end

1. **Account.** A Showdown **account** is a username and password, registered free on the site. A "bot account" is an ordinary account that a program logs into instead of a person.
2. **Registration as a bot.** Since October 2026 every bot must be registered with Showdown's staff (see "Rules" below). Staff mark the account as a bot belonging to an owner account (the command they use is `/setbot [owner], [bot]`).
3. **Connecting.** The program opens a **websocket** to Showdown's server: a connection that stays open so either side can send a message at any time (the address is `wss://sim3.psim.us/showdown/websocket`).
4. **Logging in.**
   1. On connecting, the server sends a one-time code, the **challenge string** (`|challstr|…`).
   2. The program sends the username, the password and that code to Showdown's login website over ordinary HTTPS (`act=login`).
   3. The login site answers with a signed pass, the **assertion**.
   4. The program sends `/trn USERNAME,0,ASSERTION` over the websocket and is logged in.
   The full message format is in Showdown's `PROTOCOL.md` (also in our pinned copy under `node_modules/pokemon-showdown/`).
5. **Finding a game.** The program either joins the ladder queue for a format (`/search gen9championsvgc2026regmd`) or accepts a challenge from a named user.
6. **Playing.** Each turn the server sends a "request" listing the legal options. The program answers with a choice such as `/choose move 1 2, move 3 1`. These are the same battle messages our engine bridge already reads in training.
7. **The result.** After a rated game the server reports the new rating.

### Client libraries

- **poke-env** (Python, 3.10 or later) does steps 3–7: `AccountConfiguration` + `ShowdownServerConfiguration` to log in, `ladder(n)` to play n ladder games, `accept_challenges(...)`, `send_challenges(...)`. It supports doubles; team preview is handled by overriding one method. Its docs strongly recommend a **local server** for development because of the public server's speed and rate limits. ([connecting to Showdown](https://poke-env.readthedocs.io/en/stable/examples/connecting_to_showdown_and_challenging_humans.html), [README](https://github.com/hsahovic/poke-env))
- The VGC-Bench project extended poke-env for VGC doubles and notes the online ladder is useful mainly for measuring play against unfamiliar teams. ([paper](https://arxiv.org/html/2506.10326v2))
- Alternative: a small client of our own on top of the bridge, since it already speaks the battle protocol. Which to use is an open question for Phase 8.

### A local or private server

Showdown can run on the Mac itself (`node pokemon-showdown --no-security` turns off login and rate limits). This is what the build would test against; it gives no outside rating.

## Rules for bots (as of December 2026)

- **Registration is mandatory.** Smogon staff announced on 2026-10-09 that bots must be registered and that running an unregistered bot is a bannable offence; details are "to be confirmed". On 2026-10-12 staff confirmed the registry: type `/ht` in Showdown chat and choose *Something else → I want to register my bot*. On 2026-10-20 staff added an opt-in toggle for people who want to play bots, and said games against bots don't affect people's ratings. ([Initial policy on bots](https://www.smogon.com/forums/threads/initial-policy-on-bots.3789528/), [Bot Rules and Resources](https://www.smogon.com/forums/threads/bot-rules-and-resources.3790254/), [register link](https://play.pokemonshowdown.com/view-help-request--misc-registerbot))
- **Who a registered bot meets on the ladder** (from Showdown's own code, `server/ladders.ts` in our pinned copy):
  - only other bots and people who typed `/allowbots` to opt in;
  - never players on a suspect-test ladder;
  - never two players on the same internet connection. **The user can't meet their own bot through the ladder from home**, but can always challenge it directly.
  Ratings record whether a player was a bot (`server/room-battle.ts`).
- **No published naming rule, rate limit or games-per-day limit** was found. A name that includes "Bot" is clear but not required.
- **General rules** ([Showdown rules](https://www.smogon.com/sim/rules), [site rules](https://pokemonshowdown.com/rules)): don't battle yourself with a second account, don't stall the timer, don't exploit bugs.
- **AI help during tournament games counts as "ghosting" (cheating) and gets an immediate ban** (same policy thread). This limits where a future in-match tool could be used.
- Community context: before the registry, a self-play bot (mikumiku37) reached #1 on the Reg M-C Bo1 ladder on 2026-10-01 at 1857 Elo / 81.2% GXE, playing with open team sheets ([post](https://www.smogon.com/forums/posts/11151515/)). Reactions were mixed and some top players asked bot authors not to publish their code. Since the registry, a bot author reports they "can't really climb" because there are few opponents ([post](https://www.smogon.com/forums/posts/11171713/)).

**What this means:** a Vespasian ladder rating would be a rating **among bots and opted-in humans**. It can be compared between Vespasian releases, but not with the human ladder or with ratings from before October 2026.

## Does the ladder fit Vespasian?

### Format and team sheets

From our pinned Showdown (`config/formats.ts`, `data/rulesets.ts`):

| Ladder | Team sheets | Note |
|---|---|---|
| `[Gen 9 Champions] VGC 2026 Reg M-D` (Bo1) | **Open sheets are optional**: at team preview both players get *Accept* / *Deny* buttons; if either denies, the game is played with closed sheets | The format we train under |
| `[Gen 9 Champions] VGC 2026 Reg M-D (Bo3)` | **Always open** | Best-of-3 sets |
| Reg M-C Bo1 / Bo3 | Same as above | Also on the ladder in the pinned copy |

Champions open sheets show the nature; our model is trained with the opponent's nature removed (B2), so the client must remove it too.

**Impact of a closed sheet.** The model has only ever seen open sheets. Its inputs have "known/unknown" markers from day one, but they've always been "known" in training, and its damage facts need the opponent's moves and items. Its play with a closed sheet is untested and probably weaker. Options:

- **A. Bo3 only.** Open sheets guaranteed. The model plays each game of the set separately, without remembering the earlier games (it's trained on single games).
- **B. Bo1, count only games where both sides accepted open sheets.** Closed-sheet games still happen and still change the rating, so the rating itself is mixed; the open-sheet win rate is reported separately.
- **C. Bo1 with a stand-in sheet** built from usage stats when the opponent denies. Extra work, still untested inputs.
- **D. Wait for the closed-sheet training run** (planned as a possible later run in decisions.md).

### Turn timer

The VGC timer: 90 s for team preview, at most 55 s per turn (90 s on the first turn), 7 minutes in total; a timed-out player gets an automatic choice. The model needs about 3.5 ms per decision ([framework-recommendation.md](../framework-recommendation.md)); with facts and network time it's well under a second. **No concern.**

### Who picks the team

The user's choice. A ladder rating measures team and play together; the plan's gate cancels team strength by swapping teams, and the ladder can't. **One fixed, strong team, legal under Reg M-D and inside the training pool,** used for every release, gives the cleanest comparison between releases.

### Running it while training uses the Mac

A separate program loads a saved version and plays one game at a time. Its load is small but not zero (the GPU, heat, network). Since the user wants it only at the end, the simplest rule is: **run it only when training isn't running, or with training paused, and only when the user starts it.** Ladder games never enter training data.

### Bo1 versus Bo3

Training is Bo1 only. Bo3 gives guaranteed open sheets (option A) but the model doesn't adapt between games of a set; humans do.

### How Showdown's ratings work ([ladder help](https://pokemonshowdown.com/pages/ladderhelp), [Elo Hell-o](https://www.smogon.com/smog/issue43/elo-hello))

- **Elo** (the main ladder number): starts at 1000 and can't drop below 1000. Points per game are larger near 1000 (up to 80 for a win) and shrink to 40 from 1300 up. Above 1400 it decays each day the account plays fewer than 5 games.
- **Glicko-1**: starts at 1500 with an uncertainty of ±130 that shrinks as games are played.
- **GXE**: Glicko's estimate of the chance of beating an average player on that ladder; a percentage.
- **How many games:** Showdown gives no number. Roughly **150–200 games** per release before the number settles enough to compare releases; the plan's own gate uses 1,000 games for ±3%. With few opponents in the bot pool, getting games may be slow.

### Version differences

The live server runs the newest Showdown, not our pinned commit. If game data or rules change, the model's facts could be slightly off. The client should log the server's version and stop if the format's rules differ from the pinned ones.

## What a ladder rating would and wouldn't tell you

| | The plan's own evaluation (gate, yardsticks, C23 Elo) | Showdown ladder |
|---|---|---|
| Opponents | Its own past versions, a random bot, a max-damage bot | Other bots and opted-in humans, with their own teams |
| Precision | High: 1,000 team-swapped games per check | Low: noisy, a few hundred games at best |
| Team strength | Cancelled by swapping teams | Mixed into the number |
| What it shows | Whether each version beats the last | How it does against outside opponents and unfamiliar teams |
| Comparable with | Versions of the same run | Other Vespasian releases on the same ladder, same team, similar time |

## What it would change in the plan (proposals for the user to decide)

| Item | Proposal / options |
|---|---|
| **Phase 8 (test page)** | **User's direction:** replace it with a **Showdown bot client**: log in with a bot account, play the ladder and accept challenges, press *Accept* for open sheets, remove the opponent's nature, play within the timer, use the same encoder and trimmed sampling as everywhere else (C4), keep games out of training (like 8.9). The unattended build tests it **only against a local Showdown server** on the Mac and never connects to the real server. |
| **A15, C24, checks 8.1–8.11** | Replaced or rewritten with Phase 8. 8.11 "local only" becomes: during the build, connects only to the local server; the real server only when the user starts it. |
| **New decision: ladder evaluation** | Optional, after training and per release, started by the user; never part of the gate or the C23 rating; run while training is stopped or paused. Choose: Bo3 / Bo1-open-sheet-only / stand-in sheets (A–D above), the fixed team, games per release, one bot account per release or one shared account. |
| **goal.md "For you"** | "Play against the model on a test page" becomes "challenge it on Showdown, and see its ladder rating per release". |
| **A4 (pinned Showdown)** | Training stays pinned; the ladder client must cope with the live server's newer version (log it, stop on rule differences). |
| **In-match tool design** (deferred) | Would reuse the same client code. Using it to advise your own play in rated or tournament games is against Showdown's rules. |
| **Closed-sheet training run** | Becomes more useful if Bo1 ladder results with closed sheets matter. |
| **Gate, A7, C23, Phases 0–7, 9** | Unchanged. |

## What the user must do

1. **Choose the bot's name** and create the account on Showdown (separate from your personal account; a name including "Bot" is clear).
2. **Register it as a bot:** in Showdown chat type `/ht` → *Something else* → *I want to register my bot*. Give your personal account as the owner. Say it's a self-play VGC AI for Champions Reg M-D that plays one game at a time.
3. **Ask staff:**
   - Does a registered bot get a visible ladder rating?
   - May it send challenges, or only accept them?
   - Is there a limit on games per day?
   - May you use one bot account per release?
   - Bo1 or Bo3, any preference?
4. **Keep the password out of the repository.** Claude won't type it, log in, or connect to the live server.
5. **To play it yourself:** challenge it directly (the ladder won't match you from the same connection), or type `/allowbots` on your personal account to meet bots on the ladder.

## Open questions

- Whether registered bots appear on the visible ladder list (the staff posts don't say).
- Whether the staff's opt-in rules will change ("not set in stone").
- How many opponents the Reg M-D bot pool has, and so how fast a release can reach 150–200 games.
- poke-env or our own client on top of the bridge.
- Whether other bots accept open sheets in Bo1.
