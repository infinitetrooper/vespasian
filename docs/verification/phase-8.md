# Phase 8 verification: Showdown bot, with a one-command local mode

Branch `wip/phase-8` (made from `wip/phase-5` at cfe7509), worktree `.cache/worktrees/p8`. This document is the plan for Phase 8 (loop steps 1-3: goals, how each is verified, the tests written first) and, later, its report.

> **2026-12-24: this page is the record of Phase 8 as it was built.** The bot has since moved to `showdown-live/`, where `python showdown-live start` is the only way to play it: the local mode (`play`, `stop`, the page) and the keychain are gone, and the local server, the login stub and the stand-in stay as test tools (decisions.md, "The bot plays on Showdown only"). `verify phase-8` checks the bot as it is now: only the rows 8.0a, 8.1a, 8.1b, 8.1c, 8.5c, 8.11d and 8.11e of "Every check" changed, and each says so. File names further down (`vespasian/bot/`, `engine/src/bot/client.js`, ...) are the old ones.

## How this phase is being built (read this first)

- **It is built ahead, alongside Phase 3's clean formal run.** The user decided on 2026-12-18 ("yes, start both tracks"): track 1 builds Phase 5 and then Phase 8; track 2 builds Phase 6 and then Phase 7. Code and unit tests are written now; the formal checks run later, one after another.
- **The machine is shared.** Phase 3's formal run uses all 8 cores (it may take until about 19 December). So every test or run here uses **at most 2 processes** (pytest in one process, `node --test --test-concurrency=2` or 1, `cargo -j 2`), and at most 1 for anything that runs over a minute. Before any command that uses more than a few seconds of CPU, the build waits while a `runs/QUIET-*` file exists in the main checkout or a throughput benchmark is running (`pgrep -fl "throughput|vespasian.bench"`), until both are clear for 2 polls in a row.
- **No formal check, no timed pass/fail check and no proof run is run now.** In Phase 8 the timed check is 8.7's reply time with the Mac otherwise idle; it is built and run for information only now. Every formal check runs later, after Phase 3 commits (its formal pass writes `calc/manifest.json`, which the production fact path needs), after Phases 4 and 5 pass, and after Phase 6's version store is merged in (see "Built ahead: the stand-in model source").
- **Development runs** use small counts and registered development seeds: each run seed is appended as `{"run_seed": N, "purpose": "...", "time": <unix>}` to the main checkout's `runs/phase-8/seeds-dev.jsonl` (append only; the folder is created if missing) and to this worktree's own `runs/phase-8/seeds-dev.jsonl`, so the formal run never reuses one.
- **Nothing in this phase ever connects to the real Showdown server**, or to any address other than 127.0.0.1 / localhost. Live mode is built and tested only against the local server and a login stub. Every server, page and bot listens on 127.0.0.1 only, on free ports chosen when it starts (Phase 3's formal run also uses loopback TCP ports; Phase 8 never picks a fixed port and never connects to a port it did not open).
- **Who builds what** (user decision, "Sonnet/Opus split"): most of the build is Sonnet work. **8.4** (same inputs as training), **8.5** (win chance shown), **8.9** (no private information leaks) and **8.11** (local and safe) are Opus work.

## What this phase is for (in plain English)

This phase lets you play against the model yourself. One command starts, on this Mac only:

1. a copy of the Pokémon Showdown server, at exactly the version training uses;
2. Showdown's own web page (the "browser client", with its team builder and battle screen), served from a pinned copy of its source;
3. the bot: a program that logs into that server like a person, accepts your challenge and plays with the model.

You open the address it prints, pick any name, build or paste a team, and challenge the bot. The bot tells you in the battle chat how likely it thinks it is to win ("I think I win 63%"). Later, the same bot can play on the real Showdown ladder, but only when you start it yourself with your bot account.

The risk here is small: nothing in training depends on it. The one part that must be exactly right is that the bot sees each position exactly as training did. In training the game runs inside our own process, so the fact calculator reads the battle directly. On a server the bot only gets Showdown's messages, so it has to rebuild everything the calculator and the encoder need from those messages, and the result must be **identical**, number for number, to what training would have given the model for the same position (check 8.4). Otherwise the model would be playing on inputs it was never trained on.

## Goals (copied from implementation-plan.md, Phase 8)

**Decided by the user 2026-12-15** (decisions.md, "Phase 8 is a Showdown bot"). This replaces the local test page of **[A15]**. Wherever the plan, architecture.md or goal.md still says "test page", read "the Phase 8 bot in local mode".

**Risk retired:** little. It's ordinary application work, and nothing in training depends on it. It sits here so it can't delay the risky phases. It's still required, so it's built before the plan ends.

**Depends on:** Phases 4, 5 and 6 (the encoder, inference, loading a version). **[A4]** (pinned Showdown), **[B2]**, **[C1]**, **[C4]**, **[C8]**, **[C9]**, **[C12]**, **[C24]**.

### What is built (plan text)

- **A Showdown bot client.** It connects to a Showdown server over Showdown's normal client protocol and plays as an ordinary user. It uses the same parts as everywhere else:
  - the encoder (Phase 4) and the fact calculator (Phase 3);
  - one forward pass per decision with no look-ahead (5.12's counter);
  - trimmed sampling by default, with a "top choice only" switch **[C4]**.
- **Local mode: one command to play the model yourself.**
  - One command (named in the report, for example `uv run vespasian play`) starts three things:
    - the pinned Showdown server on the Mac, listening on the loopback address only, with login security off;
    - Showdown's browser client, served from the pinned copy, pointed at that server;
    - the bot, logged in under a fixed name.
  - The bot plays the **latest promoted version** by default. A flag picks any stored version.
  - The command prints the address to open in the browser. You pick any name there, build or paste a team in Showdown's own team builder, and challenge the bot.
  - The bot's team is a fresh team from the generator each game by default. A flag gives it a fixed team file instead.
  - Stopping the command (Ctrl-C, or a `stop` command) stops all of it and leaves no processes behind.
  - It can run while training runs: the bot's model runs on the CPU.
- **Live mode: the real server, started only by the user.**
  - The same client, pointed at the real Showdown server and logged in with the bot account the user registered.
  - The password is read at run time from the environment or the macOS keychain. It is never stored in the project or written to a log.
  - **The build never connects to the real server.** Live mode is tested against the local server, and its login step against a stub.
  - Before playing, live mode logs the server's version and the format's rules. It refuses to play if the rules differ from the pinned Showdown's.
- **Formats the client handles.**
  - Bo1 and Bo3 of `gen9championsvgc2026regmd`.
  - In Bo1 it presses *Accept* for open sheets. If the opponent denies, it plays with closed-sheet inputs (unrevealed details marked unknown) and flags the game as closed-sheet.
  - In Bo3 each game is played on its own, as in training.
- **The opponent's nature is removed** from an open sheet before encoding **[B2]**.
- **Not decided yet; the user decides before the first ladder session:** which ladder (Bo1 or Bo3, and how closed-sheet games are counted), the bot's fixed ladder team, games per release, one account per release or one shared account, and whether training is paused while it plays. Until then the client supports every option and live mode is never started by the workflow.

| Goal | Verification (pass/fail) |
|---|---|
| 8.1 One command up, one command down | `play` starts the local server, the browser client and the bot. Within 60 s the bot shows as online on the local server and the client page loads (5 of 5). Stopping it leaves 0 processes from it (`pgrep`, 5 of 5). Works with the latest promoted version, with V0 (random weights) and with the golden fixture from Phase 6. The latest promoted version is the default. |
| 8.2 Full games through Showdown | A scripted stand-in player challenges the bot on the local server through Showdown's own protocol. 20 complete games are played to a result: preview, both slots, targets, switches, Mega Evolution, forced switches. 0 errors and 0 invalid choices. Unavailable refusals are handled and counted **[C1]**. 5 further games with off-pool teams also finish with 0 errors. Any fact that can't be computed is treated as 'not computed' **[C12]**. |
| 8.3 Any legal team is accepted, with a warning **[C24]** | The local server's own validator decides legality: 10 legal teams accepted and 10 illegal teams rejected with the validator's message, 20 of 20. 5 more legal teams contain something outside the training pool or rarely or never seen in training. For each, the bot posts one chat line at team preview listing exactly those entries, read from the training-exposure table (4.27). An all-pool, commonly seen team gets no such line. |
| 8.4 Same inputs as training | For 200 positions, the inputs the bot builds from Showdown's protocol messages are identical to what the training encoder produces for the same position from the engine's player view. Each action comes from one forward pass with no look-ahead (5.12's counter, asserted over the 20 games of 8.2). |
| 8.5 Win chance is shown **[C8]** | In local mode the bot posts "I think I win X%" in the battle chat each turn, including at preview. X equals the value output for that position (checked in the 20 games). It shows one number for the position only: no per-option chances, no predicted opponent action **[C9]**, and nothing that reveals the bot's choice before the human has chosen. The bot's odds for its own options go only to the saved game's log. In live mode this chat line is off by default and turned on by a flag (a workflow reading, listed for the user). |
| 8.6 The model plays as it's measured **[C4]** | Trimmed sampling by default (the same function as 2.8, asserted). With the "top choice only" switch on, the played action is the highest-probability option in 200 of 200 decisions. |
| 8.7 Responsive | The bot's reply comes within 1 s at the 95th percentile, measured with the Mac otherwise idle and again while training runs. Every reply is inside the VGC turn timer (0 timeouts over the games of 8.2). |
| 8.8 Games stay out of training | Every finished game is saved in its own folder: Showdown's battle log plus the bot's odds. 0 of them in training data (asserted). A game the human leaves or forfeits early is not recorded as a result. |
| 8.9 No private information leaks | The bot's natures, Stat Points, its odds and anything else from its private view appear in 0 chat lines and 0 messages it sends (checked over the 20 games). The opponent's nature on an open sheet is removed before encoding in 100% of decisions **[B2]**. |
| 8.10 Bo3 and closed sheets | In local Bo3, 3 complete sets are played with 0 errors, each game on its own. In local Bo1 with sheets denied, 5 games are played in closed-sheet mode, each flagged, with 0 errors. |
| 8.11 Local and safe | The local server and client listen on the loopback address only (read from the listening sockets and asserted). A connection to the Mac's network address on those ports is refused (tested). During the build the bot and the page make 0 connections to any address other than `localhost` (counted). Live mode starts only with an explicit flag and a password from the environment or keychain. A planted test password appears in 0 files and 0 logs after a stub login (searched). |
| 8.12 Server version guard | Fed a server that reports a different version with different format rules, live mode refuses to play and names the difference. With matching rules it proceeds (stub tests, 2 of 2). |

**Tests to write first (plan):** the one-command up/down test; the scripted stand-in player and its 20-game test; team fixtures (legal, illegal, off-pool); the input-equality test; the chat-line test; the sampling-switch test; the leak search; the loopback and connection-count test; the planted-password search; the version-guard stub tests.

**Proof-of-concept runs (plan):** none.

**Exit criteria (plan):** all rows pass. The report names the play command and how to use it in a few plain steps, and what the user must do before live mode (register the bot account, store the password, decide the open ladder choices).

**Cleanup (plan):** saved test games, test teams, stand-in player logs, and any downloaded browser or client files outside the project.

**If it can't pass (plan):** **skippable [A1]**. Write `phase-8-FAILED.md`, park the work on `wip/phase-8`, continue to Phase 9, and list it as an open item in the launch-readiness report.

## Every check

Each plan check is split into parts that `verify` runs and records separately (one row per part in `runs/phase-8/verify.json`). The wording of every part is the plan's; rows marked **Added** are this phase's additions (the plan allows adding checks, never removing or loosening them). Every row records its run seed and the seeds derived from it, its counts, its pass mark, the power and heat readings, and its start and end times. Pass marks live in `vespasian/verify/thresholds8.py`, pinned by `tests/phase8/test_thresholds8.py`. "Session" means one local-mode session (server, page and bot) started by the same code as the `play` command.

| ID | Source | What is checked (pass mark) | Formal count | Tests (fast) | Part | Measured | Result |
|---|---|---|---|---|---|---|---|
| 8.0a | Added | Pinned and frozen: the local server's reported commit is the pinned Showdown `24c80ee…`; the Bo1 format id is `gen9championsvgc2026regmd` (read back from every battle) and the Bo3 id `gen9championsvgc2026regmdbo3`; the bot's model runs on the CPU. (2026-12-24: no page any more, so no client commit.) | every session | test_session8 | B | | |
| 8.0b | Added | Fresh seeds: every formal call's seeds come from a fresh run seed recorded in verify.json; none is in Phase 8's development register (or any earlier phase's) or among the fast tests' fixed seeds. | every formal call | test_verify_cli8 | C | | |
| 8.0c | Added | A formal call is refused (exit 2) while the model source is the stand-in (before Phase 6's version store is joined), without `calc/manifest.json`, on a reused seed, or (8.7a) while the machine is not quiet. | every formal call | test_verify_cli8 | C | | |
| 8.1a | 8.1 | `python showdown-live start` on the pinned local server with the login stub: within 60 s the bot shows as online there (5 of 5). (2026-12-24: was `play`, which also started a server and a page.) | 5 starts | test_session8 | B | | |
| 8.1b | 8.1 | Stopping leaves 0 processes from it, counted over every process it started, and ends with exit code 0 (5 of 5 with Ctrl-C (SIGINT) and, **added**, 5 of 5 with SIGTERM). (2026-12-24: the `stop` command is gone; SIGTERM is what it sent.) | 5 + 5 stops | test_session8 | B | | |
| 8.1c | 8.1 | Works with the latest promoted version (the default of `start`), with V0 (random weights) and with Phase 6's golden fixture: online and one full game each against the stand-in. | 3 sessions | test_models8 | B, C | | |
| 8.2a | 8.2 | 20 complete games against the scripted stand-in through Showdown's own protocol, each to a result; 0 errors, 0 invalid choices; unavailable refusals handled and counted [C1]. | 20 games | test_standin8 | B | | |
| 8.2b | 8.2 | Over those 20 games the bot made at least one decision of each kind: team preview, both slots acting, a targeted move, a switch, Mega Evolution, a forced switch. | 20 games | test_standin8 | B | | |
| 8.2c | 8.2 | 5 further games with off-pool teams finish with 0 errors; every fact that cannot be computed is marked 'not computed' [C12] (counted; 0 facts dropped or invented). | 5 games | test_standin8 | B | | |
| 8.3a | 8.3 | The local server's validator decides: 10 legal teams accepted and 10 illegal teams rejected with the validator's message, 20 of 20. | 20 teams | bot_standin.test | B | | |
| 8.3b | 8.3 | 5 legal teams with entries outside the pool or rarely / never seen in training: one chat line at team preview listing exactly those entries (from the exposure table, 4.27, and the frozen pool list), 5 of 5; an all-pool, commonly seen team gets no such line. | 6 games | bot_warning.test | B | | |
| 8.4a | 8.4 | 200 positions from the server games of 8.2: the inputs the bot built from Showdown's messages (legal list, observation, facts and the encoded arrays, byte for byte) are identical to what the training path produces for the same position from the engine's player view (the same game replayed in the engine from the server's logged seed, teams and choices). The accepted Illusion residue (user decision 2026-12-20) is left out of the count by the same rule as 8.4c (hashes only: facts and arrays differ, nothing else) and reported. | 200 positions | bot_pipeline.test | A | | |
| 8.4b | 8.4 | One forward pass per decision with more than one option, the action drawn from that pass alone (5.12's counter), over the 20 games of 8.2. | 20 games | test_brain8 | C | | |
| 8.4c | Added | The same identity on games played inside the engine and fed to the bot as Showdown would send them: open sheets (user decision 2026-12-18: judged on open-sheet games; closed-sheet games are 8.10b's), names never hidden, Illusion users included; 100% identical. After the leak fix, the residue Showdown's battle object cannot show (user decision 2026-12-20, "Accept the rest": an opponent's Illusion user that left the field still disguised, one shown as itself and disguised again, one imitating its own active partner) is left out of the count by a precise rule (`bot_inputs.js` `trackResidue` / `residueDifference`: a residue event earlier in the game for that viewer, only facts and arrays differ, and every differing calculator input is about the opponent's Pokémon or who hit the viewer's) and reported (`left_out_residue`, by event); every other position must be identical, and any other differing position is reported counted by cause (illusion / unshown-queued-move / both / other). | 2,000 judged positions | bot_pipeline.test | A | | |
| 8.5a | 8.5 | "I think I win X%" posted at team preview and at every turn the model is asked; X equals the value output for that position (X = 100 × value rounded half up), in the 20 games. | 20 games | test_brain8 | C | | |
| 8.5b | 8.5 | One number for the position only: every chat line the bot sends matches one of its allowed templates; no per-option chance, no predicted opponent action, nothing about its choice; its odds appear only in the saved game's log. | 20 games | test_leaks8 | C | | |
| 8.5c | 8.5 | `start`: the win-chance line is off by default and on with `--chat-win-chance` (stub server). | 2 sessions | test_live8 | B | | |
| 8.6a | 8.6 | Trimmed sampling by default: the brain's chooser is `vespasian.model.sampling.choose` (identity asserted) and every decision of 8.2 was made in mode `trimmed`. | 20 games | test_brain8 | C | | |
| 8.6b | 8.6 | With "top choice only" on, the played action is the highest-probability option in 200 of 200 decisions. | 200 decisions | test_brain8 | C | | |
| 8.7a | 8.7 | Reply within 1 s at the 95th percentile, the Mac otherwise idle (quiet machine only; a formal call refuses to run it otherwise). | 20 games' decisions | test_session8 | B | | |
| 8.7b | 8.7 | Reply within 1 s at the 95th percentile while training runs (the Phase 5 learner running beside it). | the same count | test_session8 | B | | |
| 8.7c | 8.7 | Every reply inside the VGC turn timer: 0 timeouts over the games of 8.2 (the stand-in turns the timer on). | 20 games | test_standin8 | B | | |
| 8.8a | 8.8 | Every finished game saved in its own folder: Showdown's battle log plus the bot's odds (20 of 20). | 20 games | test_brain8, test_standin8 | B, C | | |
| 8.8b | 8.8 | 0 saved games in training data (asserted: the bot's process tree loads no trainer or training store; no training store holds a bot game's id). | 20 games | test_brain8 | C | | |
| 8.8c | 8.8 | A game the human leaves or forfeits is saved but not recorded as a result (stand-in forfeits and leaves, 2 of 2). | 2 games | test_standin8 | B | | |
| 8.9a | 8.9 | The bot's natures, Stat Points, its odds and anything else from its private view appear in 0 chat lines and 0 messages it sends (every message it sent in the 20 games, searched; its own team upload to the server excepted); a planted leak is found (negative control). | 20 games | test_leaks8 | C | | |
| 8.9b | 8.9 | The opponent's nature on an open sheet is removed before encoding in 100% of decisions [B2]. | 20 games | bot_pipeline.test, test_leaks8 | A, C | | |
| 8.10a | 8.10 | Local Bo3: 3 complete sets, 0 errors, each game on its own (a fresh observer and narrowing per game). | 3 sets | test_standin8 | B | | |
| 8.10b | 8.10 | Local Bo1 with sheets denied: 5 games in closed-sheet mode, each flagged in its saved folder, 0 errors. Per the user decision of 2026-12-18 each such game is also (a) played to its end, (b) flagged closed-sheet / off-training in its decisions, odds, result, the results file and the bot's log, (c) reported apart from open-sheet games with its own win rate, (d) never given the hidden sheet. | 5 games | test_standin8 | B | | |
| 8.11a | 8.11 | Server and page listen on the loopback address only (read from the listening sockets of every process the session started). | every session | test_safety8 | C | | |
| 8.11b | 8.11 | A connection to the Mac's network address on those ports is refused. | every session | test_safety8 | C | | |
| 8.11c | 8.11 | 0 connections to any address other than localhost by the bot, the server and the page's server during the build's sessions (counted every second over each session); a planted outside connection is counted (negative control). | every session | test_safety8 | C | | |
| 8.11d | 8.11 | `start` runs only with the account's password from `.env` (refused without the file, with an empty password, and with a password only in the environment, 3 of 3 cases; read from the file otherwise). (2026-12-24: was an explicit flag and a password from the environment or the keychain.) | 3 cases | test_live8, test_env | B | | |
| 8.11e | 8.11 | A planted test password appears in 0 files and 0 logs after a stub login (the project's `runs/` and `showdown-live/games/`, the session's folder and logs searched; read from a `.env`, handed over on standard input, and found in that `.env` alone); a planted copy is found (negative control). | 1 stub login | test_safety8 | C | | |
| 8.12a | 8.12 | A stub server reporting a different version with different format rules: live mode refuses to play and names the difference. | 1 stub | test_live8 | B | | |
| 8.12b | 8.12 | A stub server with matching rules: live mode proceeds. | 1 stub | test_live8 | B | | |
| reg | Standing rule | The fast suite (all phases) passes and runs in about 5 minutes or less. | the suite | | C | | |
| exit | Plan (cleanup) | `runs/phase-8/` removed, the client build and server runtime folders removed, git status clean at the end. | once | test_verify_cli8 | C | | |

## Readings (small decisions; logged in decisions.md under "Made during build", block "Phase 8 (built ahead, alongside Phase 3's formal run)")

1. **The commands.** `uv run python -m vespasian.bot play` starts local mode; `uv run python -m vespasian.bot stop` stops a running session from another terminal (Ctrl-C in the first terminal does the same); `uv run python -m vespasian.bot live --i-am-starting-live-mode ...` is live mode. The project is not an installed package (`pyproject.toml`: `package = false`), so a `vespasian` console command would need packaging changes; `python -m` needs none.
2. **The bot's name** in local mode is `Vespasian`. In live mode it is the account name the user gives.
3. **The browser client** is Showdown's own client at commit `568a884b42d6bda8da7952180afdf560aa51e162` (2026-12-10 00:57 -07:00, "Update client for Champions OMs"), the last client commit before the pinned server commit (2026-12-10 20:33 UTC). It was fetched once, by a shallow git fetch of the client's `master` since 2026-11-26 (16 commits, 64 MB checked out), into `/Users/akhilvarma/Developer/vespasian/.cache/showdown-client` (inside the project, git-ignored). That is the one download this phase is allowed. Its build needs Babel, which is not in the project and may not be downloaded; the plan is to compile its TypeScript with **esbuild** instead (already in the project as Showdown's own build tool, 0.25.12) and to build its data files from our pinned Showdown copy, all offline. If that cannot be made to work, the page step is reported as a question with options and everything else is built.
4. **No sprites.** Pokémon pictures, sounds and some images are not part of the client's source; Showdown's page normally loads them from `play.pokemonshowdown.com`. Downloading them is not allowed, and 8.11 forbids the page connecting anywhere but this Mac, so the page is served with every resource address pointing at the local page server; missing pictures show as empty boxes. Battles, the team builder and chat work without them. (For the user: a sprite pack could be added later if you approve that download.)
5. **Open team sheets in Bo1.** At team preview the bot sends `/acceptopenteamsheets`, then waits up to 60 s for the opponent's answer before choosing its 4 (Showdown's preview timer is 90 s). If the sheets are shown it plays with open-sheet inputs. If the opponent denies, or has not answered after 60 s, it plays the game with closed-sheet inputs (rules flag "closed", unrevealed details unknown) and flags the game as closed-sheet in its saved folder.
6. **Win-chance line.** The text is exactly `I think I win X%`, X = 100 × value rounded half up to a whole number. It is posted at team preview and at the first decision of each turn at which the model is asked. A decision with only one legal option is answered without the model (agreed default), so a turn where the bot has nothing to choose gets no line. Forced switches inside a turn get no second line.
7. **What "messages it sends" covers (8.9a).** Every message the bot sends to the server, in the battle room and outside it (login, challenge replies, chat, `/choose` commands), is searched, except its own team upload (`/utm`), which the server needs to start a battle and never shows the opponent. Chat lines must match one of the bot's two allowed templates exactly: `I think I win X%` and the off-pool warning `Outside my training or rarely seen in it: <entries>`; a chat line that matches neither fails the check. The bot sends no greeting or other chat.
8. **Saved games (8.8).** By default the user's games are saved under `games/` at the project root (git-ignored), one folder per battle named by Showdown's room id, holding Showdown's battle log as the bot received it, the bot's odds for each decision, its decisions, every message it sent, and `result.json`. Test games go under `runs/phase-8/`. A game ended by the human forfeiting or leaving is saved but is not added to `games/results.jsonl` (the default "a test-page game the user quits isn't recorded as a result" applies to any forfeit or departure, at any point).
9. **8.4's 200 positions come from real server games.** The local server is started with Showdown's `logchallenges` setting on, so it writes each finished challenge battle's seed, teams and choices (its input log) to its runtime folder. The harness replays that battle in our engine and compares, at every decision of the bot, the inputs the bot built from Showdown's messages with the training path's for the same position. An added check, 8.4c, does the same on 2,000 positions from games played inside the engine (open and closed sheets).
10. **Brain link.** The bot (Node, which has a built-in WebSocket client) talks to the model (Python, PyTorch on the CPU, fp32) over a TCP loopback connection with the bridge's existing frames: a `VESB` frame (the Rust encoder's block plus a small JSON head) for each decision, a `VESP` JSON frame back with the chosen index, the value and the chat text. The model runs in the `play` command's own process.
11. **The bot's team.** A fresh team from the Phase 4 generator (full pool, 70/30) for each game, from a seed derived from the session seed and the game number, logged in the game's folder. `--team FILE` gives a fixed team.
12. **"Shows as online" (8.1a)** = a probe connection's `/cmd userdetails vespasian` answer lists the bot as online on the local server.
13. **The facts' calculator mode.** The `play` command uses the production fact path, which refuses to start without `calc/manifest.json` (written by Phase 3's formal pass). Development runs and tests use the calculator's `verify` mode, as Phases 4 and 5 do; `verify phase-8` formal calls are refused without the manifest.
14. **Stand-in model source until Phase 6 joins** (see below).
15. **The local server's settings** (written by our launcher into the server's runtime folder for each start; the pinned Showdown itself is not edited): bind address 127.0.0.1, a free port, `--no-security` (no login security, no throttling), the login server pointed at a closed loopback port so the server never calls out, no replay uploads, `logchallenges` on.

## Built ahead: the stand-in model source

**Replaced at integration step 3 (2026-12-18): the bot now loads its model from Phase 6's version store. See "Integration step 3" at the end of this report.** What follows is the stand-in as it was built.

Phase 8 needs "load the latest promoted version / load version N" (Phase 6). Phase 6 is being built at the same time on `wip/phase-6` (worktree `.cache/worktrees/p6`), which this phase does not edit. Until the two are joined, the bot loads its model through a small interface this phase owns, `vespasian/bot/models.py`:

- `latest(league_dir)`, `version(league_dir, n)`, `v0(seed)`, `golden()`: each returns `(model, meta)` with the model on the CPU in eval mode.
- The stand-in reads files in Phase 6's own version format (`{"format": "vespasian-version/1", "meta": {...}, "weights": {...}}`, files `V<n>.pt` in the league's versions folder, "latest" = the highest n), with `meta.model_config = {"kind": "full5", "width", "layers"}` for Phase 5's model, and refuses any other format or kind with a message naming the file and the field. V0 is a fresh Phase 5 model from a seed.
- `SOURCE = "standin"`. The integration step re-points these four functions to Phase 6's `vespasian/league/versions.py` (`load_version`, which also checks the schema, dictionary and description checksums and the Showdown commit), uses Phase 6's golden fixture for 8.1c, and sets `SOURCE = "league"`. A formal `verify phase-8` call refuses to run while `SOURCE` is the stand-in's.

## Code layout (design)

Three parts, each owning separate files, built side by side; then an "after" step that joins them.

### Part A: the bot's inputs from Showdown's messages (Opus; checks 8.4a, 8.4c, 8.9b)

The training path for one decision is: the engine's player view lines into `Observer4` (engine/src/obs4), the request into the legal list (engine/src/actions.js, minus refused options), the fact path (`FactSession.decide`: the state reader `readState(battle, side)` on the Battle object plus each player's in-game narrowing, which hooks the battle's move actions), and the Rust encoder (names never hidden outside training). The bot has no Battle object, so this part rebuilds, from the messages alone, the fact calculator's input and the narrowing's observations.

- `engine/src/bot/protocol_state.js`: `ProtocolState(side, ownTeam)` reads a player's battle lines and requests and gives `input()`: the calculator's input (engine/src/calc/state.js `SCHEMA`), equal field by field to `readState(battle, side)` at the same moment. It also gives the input at the start of each move action, for narrowing.
- `engine/src/bot/protocol_narrowing.js`: the viewer's narrowing (engine/src/calc/narrow.js `Narrowing`, unchanged) fed with the same hit and order observations `InGameNarrowing` makes, found from the lines.
- `engine/src/bot/pipeline.js`: the one door the client uses.

```
const {BotPlayer} = require('./pipeline');
const p = new BotPlayer({team: packedOwnTeam, rules: 'open', calc, encoder, table});
p.feed(lines)       // the battle room's lines in arrival order (room prefix removed). Lines that are not part of the
                    // player's view are ignored: |t:|, |j|, |J|, |l|, |L|, |n|, |c|, |c:|, |raw|, |html|, |uhtml|,
                    // |uhtmlchange|, |inactive|, |inactiveoff|, |error|, |request|, |title|, |init|, |deinit|,
                    // |notify|, |sentchoice|, |timestamp|, |badge|, |bigerror|, |askreg|. The opponent's
                    // |showteam| line has its nature removed before anything reads it [B2].
p.setRules('closed')
p.decide(request, {refused = []}) -> {kind, legal, n, block: Buffer | null (n === 1), facts: text | null,
                                      obs4, opts4, tk, natureFiltered: true | null (no sheet yet)}
p.stats -> {decisions, natureFiltered, notComputedFacts, narrowingErrors}
```

- `engine/src/harness/bot_inputs.js` and `engine/tools/bot_inputs.js`: `compareEngineGames({games, seed, rules, teams})` (8.4c) and `compareServerGame({log, record})` (8.4a), each returning `{positions, identical, differences: [...]}` with the first differing field named.
- **Stop-and-ask case.** If a difference turns out to come from the fact path itself (for example the training path's state reader or narrowing reading something the player is not shown, such as the true identity behind an Illusion or the opponent's queued action), it is a Phase 3 matter: this phase does not edit `calc/` or `engine/src/calc/` (a change would make Phase 3's formal results stale) and returns a question with the measurements instead.

### Part B: the Showdown side (Sonnet; checks 8.0a, 8.1, 8.2, 8.3, 8.5c, 8.7, 8.8a/c, 8.10, 8.11d, 8.12)

- `engine/src/bot/server.js`, `engine/tools/bot_server.js`: starts the pinned Showdown server on 127.0.0.1 with a free port and its own runtime folder (settings in reading 15); prints one JSON line `{"ready": true, "port", "pid", "runtime", "commit"}` when it accepts connections.
- `engine/src/bot/client.js`, `engine/tools/bot_client.js`: the bot. Connects with Node's built-in `WebSocket` to `ws://127.0.0.1:<port>/showdown/websocket`, logs in (local: no password; live: the challenge string signed by the login server), accepts challenges in `gen9championsvgc2026regmd` and `...bo3` only, uploads its team, accepts open sheets (reading 5), buffers each request until the battle lines it belongs to have arrived, asks Part A's pipeline for the arrays and the brain for the action, sends `/choose`, handles `[Unavailable choice]` by adding the refused choice and asking again [C1], posts the brain's chat text when enabled, posts the off-pool warning at preview, and saves the game (reading 8). One `BotPlayer` per game (Bo3: per game of the set).
- `engine/src/bot/warning.js`: the off-pool / rare / never-seen warning line from the exposure table (4.27) and the frozen pool list.
- `engine/src/bot/standin.js`, `engine/tools/bot_standin.js`: the scripted stand-in player: a second Showdown user that uploads a fixture team, challenges the bot, picks uniformly among the legal choices of its own request (seeded), can turn the timer on, deny sheets, forfeit or leave, play Bo3, and records every game's outcome, errors and refusals.
- `engine/test/fixtures/bot-teams/`: `legal.txt` (10), `illegal.txt` (10, each with the validator's expected message), `offpool.json` (5, each with the exact entries its warning must list), `common.txt` (1 all-pool, commonly seen team).
- `vespasian/bot/__main__.py` (`play`, `stop`, `live`), `vespasian/bot/session.py` (`LocalSession`: starts and stops the server, the page server, the brain and the bot; records every process it starts; a state file under its runtime folder lets `stop` find it), `vespasian/bot/webclient.py` (builds the pinned client offline into `runs/bot-client/<commit>/`, serves it on 127.0.0.1 with its configuration pointing at the local server, and answers the client's login calls with a local stub), `vespasian/bot/live.py` (password from `VESPASIAN_BOT_PASSWORD` or the macOS keychain via `security find-generic-password`, the login step, the version and rules guard).

### Part C: the brain, the model source, and the checks that judge (Opus; checks 8.0b/c, 8.4b, 8.5a/b, 8.6, 8.8b, 8.9, 8.11a/b/c/e, verify)

- `vespasian/bot/models.py`: the model source: the stand-in (above) until integration step 3, Phase 6's version store since.
- `vespasian/bot/brain.py`: `Brain(model, mode='trimmed' | 'top', games_dir, chat=True)`: the model wrapped in 5.12's `PassCounter`; one forward pass per decision; `choose = vespasian.model.sampling.choose`; replies `{"t": "act", "g", "q", "i", "value", "chat"}` and nothing else; writes each decision's odds (the policy's probabilities over the legal options), the value, the mode and the pass count to `<games_dir>/<room id>/odds.jsonl`. `serve(host='127.0.0.1', port=0)` answers the bot's frames.
- `vespasian/bot/chat.py`: the allowed chat templates and `win_chance_text(value)`.
- `vespasian/bot/leaks.py`: the private-view search of 8.9a (a game's private tokens: its own natures, Stat Points and IVs as Showdown writes them, its exact stats, its odds as printed numbers; matched against every message the bot sent and every chat line, which must also fit a template) and 8.5b.
- `vespasian/bot/safety.py`: listening sockets of a set of process ids (from `lsof`), the connection counter (sampled every second over a session), the refused connection to the Mac's network address, and the planted-password search over files and logs.
- `vespasian/verify/phase8.py`, `vespasian/verify/thresholds8.py`, and the `phase-8` command in `vespasian/verify/__main__.py`.

### Verify entry point

`python -m vespasian.verify phase-8 [--list | --dev | --only ids | --out DIR | --seed N | --exit-check]`, like phase-4 and phase-5:

- formal: every check at its formal count on fresh seeds → `runs/phase-8/verify.json`; progress lines at least every 60 s; refused (exit 2) while the model source is the stand-in, without `calc/manifest.json`, on a reused seed, when a check's attempts are used up, or (8.7a only) while a `runs/QUIET-*` file exists or a benchmark runs;
- `--dev`: development counts on registered development seeds → `runs/phase-8/dev/verify.json` (never formal); 8.7a and 8.7b only with `--only` and reported as information;
- `--list`: the ids of the table above, in order; `--only a,b`: those checks, an unknown id exits 2; `--exit-check`: `runs/phase-8/` gone and git status clean.

Development counts: 8.1a/b 1 start and 1 stop of each kind; 8.1c latest, V0 and the golden fixture (V0 only before integration step 3); 8.2 12 games (raised from 2 after the leak fix; decisions.md) + 1 off-pool game; 8.3 2 legal, 2 illegal, 1 off-pool team, the common team; 8.4a every position of the dev games; 8.4c 200 positions; 8.6b 20 decisions; 8.10 1 Bo3 set and 1 denied-sheets game; 8.11 and 8.12 as formal (they are cheap).

## Tests written before the code (loop step 3)

| File | What it pins | Part |
|---|---|---|
| `engine/test/bot_client.test.js` | the client against a fake server inside the test: local login, challenge accepted only in the two regmd formats with the team uploaded first, a request answered only after its battle lines arrive, `[Unavailable choice]` refused and asked again [C1], open sheets accepted and the closed fallback when denied, the win-chance line only with chat on, a fresh pipeline per Bo3 game | B |
| `engine/test/bot_pipeline.test.js` | `BotPlayer` fed with the engine's view lines (plus the server's non-view lines mixed in) gives byte-identical arrays, the same facts text, the same observation and legal list as the worker's training path, at every decision of open-sheet games; the opponent's nature is gone from what the observer reads in 100% of decisions; a planted one-field difference is caught by the harness. At the join (user decision 2026-12-18) the test "closed sheets: identical as well" was replaced by: every decision of a closed-sheet game is made on training's legal list; the bot is never given the hidden sheet; every open-sheet difference has a hidden-information cause (0 'other'); two local-server games played again in the engine (an own Pokémon encored before it moves; a charging move's second turn) | A |
| `engine/test/bot_warning.test.js` | the warning lists exactly the off-pool, rare and never-seen entries of a team and nothing for a common all-pool team | B |
| `engine/test/fixtures/bot-teams/` | the team fixtures themselves (`make.js` writes them: 10 legal generator teams, 10 illegal each breaking one rule with the validator's message, 5 off-pool with their expected warning entries, 1 common team) | B |
| `engine/test/bot_standin.test.js` | team fixtures: 10 legal teams pass the Reg M-D validator, 10 illegal ones fail with their recorded message, 5 off-pool ones are legal; the stand-in's choices are always on its request's legal list | B |
| `tests/phase8/test_thresholds8.py` | every pass mark equals the plan's | C |
| `tests/phase8/test_verify_cli8.py` | `--list` equals this report's ids, unknown id exit 2, options exist, `--dev` registers its seed, formal refused while the model source is the stand-in | C |
| `tests/phase8/test_models8.py` | the stand-in source: latest = highest version, version n, V0 from a seed is random and repeatable, wrong format or kind refused naming the field, model on the CPU in eval mode | C |
| `tests/phase8/test_brain8.py` | one pass per decision (5.12's counter), trimmed by default with the 2.8 function (identity), top choice = favourite 200 of 200, replies carry only the index, value and chat text, odds only in the game's log, the win-chance text and its rounding, no training store touched | C |
| `tests/phase8/test_leaks8.py` | the private-view search finds planted natures, Stat Points and odds in a chat line and in a sent message; a clean transcript passes; a chat line outside the templates fails | C |
| `tests/phase8/test_safety8.py` | the listening-socket reader flags a planted all-interfaces listener and passes a loopback one; a planted connection to the Mac's own network address is counted; the planted-password search finds a planted copy and passes a clean folder | C |
| `tests/phase8/test_session8.py` | one `play` session up (bot online, page served) and down (Ctrl-C and `stop`), 0 processes left from it; a full game through the real local server against the stand-in, saved in its folder | B |
| `tests/phase8/test_standin8.py` | through the real local server against the stand-in: a full game saved in its folder and counted, a forfeit saved but not counted, denied sheets played closed and flagged, a Bo3 set with each game on its own, the server's validator accepting the 10 legal and rejecting the 10 illegal fixture teams with their messages, and one server game's inputs identical to training (8.4a) | B (8.4a part: after) |
| `tests/phase8/test_live8.py` | live mode refused without the flag and without a password; password read from the environment or a stand-in keychain command, never written to a file or log; the login step against a stub login server; the version guard refuses a stub with different rules and names the difference, proceeds with matching rules; the win-chance line off by default in live mode | B |
| `tests/phase8/test_webclient8.py` | the client is built from the pinned commit offline; its served configuration points at the local server; no resource address in the served boot files points off this Mac; the login stub answers | B |

## Build parts (loop step 4)

Parts A, B and C own separate files (lists above). Until the after step, B's bot client is tested with a stand-in pipeline and a stand-in brain (uniform random choice), C's brain with blocks from Phase 4's tools, and A's pipeline with engine games only.

**After the parts, in order:**
1. Merge A, B and C into `wip/phase-8` (decisions.md blocks kept from every side).
2. Join them: the client uses A's `BotPlayer` and C's brain; the session starts C's brain in the `play` process; verify's checks call B's session and stand-in and A's harness.
3. Run the whole fast suite (2 processes) and the after-merge tests: `test_session8`'s full game with the real pipeline and brain, `bot_pipeline.test`'s server-game comparison.
4. `verify phase-8 --dev` on registered development seeds (8.7 information only).
5. When Phase 6 is merged: re-point `vespasian/bot/models.py` to Phase 6's version store and golden fixture (`SOURCE = "league"`), re-run 8.1c and the fast suite.
6. Later, on `main` after Phases 3-6 have passed: the formal `verify phase-8`, then 8.7a on a quiet machine, then the report.

## Risks found while planning

- **Rebuilding the calculator's input from messages (8.4) is the real work of this phase.** The state reader reads about 60 fields per Pokémon from the Battle object, some of them Showdown's internal counters (for example how many times a Pokémon was hit, its last move's result, ability counters, the turn's queue for a decision in the middle of a turn), and the narrowing reads the battle at the start of every move action. Each must be rebuilt from the lines the player is shown, exactly. Part A builds this test-first against the real state reader, field by field. If a field cannot be rebuilt because the training path reads something the player is never shown, that is a leak in the Phase 3 fact path and is brought to the user as a question.
- **The page build without Babel.** See reading 3. If esbuild cannot replace Babel for the client's build, the page step becomes a question with options (for example: approve downloading the client's own build tools, or serve Showdown's prebuilt files); the server, bot, stand-in and every other check are built regardless.
- **Optional open sheets on the server.** In training the sheets are shown by a custom rule before the preview choice. On the server they are shown only after both players press *Accept*, so the bot waits for the opponent's answer before choosing its 4 (reading 5). 8.4a checks the preview position after the sheets arrive is still identical to training's.

## Downloads

| What | Where | Size | Kept |
|---|---|---|---|
| Showdown browser client source, commit `568a884b42d6bda8da7952180afdf560aa51e162` (shallow fetch of `master` since 2026-11-26, 16 commits; `git fetch --no-tags --shallow-since=2026-11-26 origin master`, then `git checkout 568a884b…`) | `.cache/showdown-client` (project folder, git-ignored) | 64 MB checked out | until Phase 8 ends; deleted at cleanup unless the user keeps local mode (it is needed to serve the page) |

## Run before the code (loop step 3 results)

Setup on 2026-12-18 (built ahead; shared machine, load from Phase 3's formal run):

- `pnpm install --offline --frozen-lockfile` with the project store (177 packages reused, 0 downloaded); `uv sync --offline` (torch 2.15.0; the Mac's GPU available).
- Calculator add-on built with `cargo build --release --locked --offline -j 2` into `.cache/cargo-target-p8` (56 s) and copied to `calc/target/release/vespasian_calc.node`; its embedded build hash equals the source's (`2bbb0621e1411597…`); the calculator's source untouched. Encoder add-on built with `python -m vespasian.rsenc.build -j 2` (20.6 s), hash checked.
- **Green start** (the existing fast suite on this branch, one process at a time, Phase 5's development deselects; the machine loaded by Phase 3's formal run, so the times are long):
  - pytest: rc 0, every test passed (1,398 s). Started before `tests/phase8/` existed.
  - Node (`node --test --test-concurrency=1 engine/test`): 408 tests, 382 pass, 25 fail, 1 skipped (1,578 s). Of the 25: 19 are this phase's new tests (expected, below); 6 are Phase 3's own unfinished checks (3.1c, 3.13b x2, 3.8 x3), the same 6 red on `wip/phase-5`. **They are not ours** and wait on Phase 3's formal pass.
  - `tools/phase0/verify_phase0.py`: pass. `cargo test` in `calc/` (`--offline -j 1`): every test passed (99 s).
- **The tests written first fail now, as they should** (2026-12-18, one process):
  - `tests/phase8/`: 87 tests; 86 fail (the modules `vespasian.bot.*`, `vespasian.verify.phase8` and `thresholds8` do not exist yet, and `verify` has no `phase-8` command). The 1 that passes, `test_report_lists_every_plan_check`, checks this document only: every plan check 8.1-8.12 has a row in "Every check", with no repeated id.
  - `engine/test/bot_*.test.js`: 20 tests; 19 fail (`engine/src/bot/` and `engine/src/harness/bot_inputs.js` do not exist yet). The 1 that passes checks the team fixtures themselves against Showdown's validator (10 legal accepted, 10 illegal rejected with their recorded messages, 5 off-pool legal).
  - `tests/phase8/test_standin8.py::test_server_game_inputs_identical_to_training` and the real-model parts of `test_session8.py` can only pass after the parts are joined (the after step); each part's own tests use stand-ins until then.

## The join (after step 1-4, 2026-12-18)

Parts A (`wip/phase-8-inputs`), B (`wip/phase-8-showdown`) and C (`wip/phase-8-brain`) were merged into `wip/phase-8` (decisions.md rows kept from every side) and joined: the bot client now builds the real `BotPlayer` (part A) through one module, `engine/src/bot/factpath.js`, which hands it the fact path, the calculator and the encoder exactly as 8.4's harness does; it asks part C's brain for each decision; it tells the bot its own choice once Showdown has accepted it; and it switches the bot to closed-sheet inputs when the opponent denies sheets. `verify phase-8` calls part B's session and stand-in and part A's harness. The stand-in brain and pipeline are now test helpers only: `play` and `live` always run the real ones. Every Phase 8 check is wired into `python -m vespasian.verify phase-8` (formal and `--dev`); none says "not built yet". The one stand-in left is the model source (`vespasian/bot/models.py`, `SOURCE = "standin"`, until Phase 6 is merged); 8.1c names it in its result.

### The user's two decisions of 2026-12-18, as applied

1. **8.4c and training's hidden-information leaks (fixed later, before training).** The two leaks the inputs part found (an opponent's disguised Illusion user; an order observation made from a first mover's queued move the player never saw) are not fixed on this branch: they belong to Phase 3's code (`engine/src/calc/state.js`, `ingame.js`), which this branch does not touch. 8.4c therefore stays failing on exactly those positions. It now reports every differing position counted by cause: `illusion`, `unshown-queued-move`, `both` (the player was exposed to both), or `other` (neither). The cause is told by watching the training path's own narrowing inside the test harness (decisions.md, "how a difference's cause is told"). Any `other` difference is a bug in this phase, fixed now: one was found and fixed at the join (below). Nothing is excluded, skipped or hidden, and the pass mark is unchanged (2,000 positions, 100% identical).
2. **Closed-sheet games on the server.** The bot plays both open-sheet and closed-sheet games. A closed-sheet game is played from what team preview and the battle showed. It is marked closed-sheet / off-training in every decision line, every odds line, `result.json`, `meta.json`, the results file and the bot's log, and reported apart, with its own win rate (`python -m vespasian.bot results`, also printed when `play` ends). 8.4c (identical inputs) is judged on open-sheet games only, and 8.4a skips closed-sheet games. The test "closed sheets: identical as well" was replaced by tests that a closed-sheet game is (a) played to the end, (b) flagged off-training everywhere, (c) reported apart, (d) never given the hidden sheet:
   - `engine/test/bot_pipeline.test.js`: "closed sheets: every decision of a closed-sheet game is made, on the same legal list as training" (a); "closed sheets: the bot is never given the hidden sheet" (d: no opponent `|showteam|` reaches it, and every opponent item, ability and move in its observation and its calculator input was shown in a line about that Pokémon).
   - `engine/test/bot_client.test.js`: "closed sheets: the game is flagged off-training in its decisions, result, meta and the results file" (b).
   - `tests/phase8/test_standin8.py::test_denied_sheets_play_closed_and_flagged`: through the real local server, (a) the game ends in a win or a tie, (b) the flags in `result.json`, `decisions.jsonl`, `odds.jsonl`, `results.jsonl` and the bot's log, (c) the game is in the closed group of `results.summarize()` and not in the open one, (d) the bot's saved battle log has no opponent `|showteam|` line and no decision read a sheet.
   - `tests/phase8/test_results8.py`: open and closed counted apart; a result that cannot be read counts as unknown, never as a draw.
   - Verify: 8.10b now checks the four points on its denied-sheet games.

### Bugs found and fixed at the join

| What | How it was found | Fix |
|---|---|---|
| The client read `.choice` from the real pipeline's legal list, which holds plain strings: every choice was sent as "undefined" and the game hung until the turn timer | the first real-pipeline game through the local server | the client accepts strings and `{choice}`; test "the real pipeline's legal list (choice strings) is answered with the chosen string" |
| Closed sheets: the opponent's stand-in sheet got the species' first ability from Showdown's unpacker (Rillaboom showed "Overgrow"; its real ability, Grassy Surge, was revealed later) | the new "never given the hidden sheet" test | the ability field stays empty until shown |
| Closed sheets: abilities revealed in `[from] ability: X\|[of] p2a: ...` tags on another Pokémon's line were missed | the same test | every line is read for reveals |
| The bot's own Pokémon encored by its partner before it moved: the bot compared the move it used with the move it had chosen; training compares it with the queued move, which Champions' Encore changes. One speed-order observation was missed (the only `other` difference in 25 local-server games) | 8.4a by hand on 25 local-server games (seed 81502) | after an Encore on its own Pokémon that has not moved, the bot's queued move is the encored one (unless it holds a Mental Herb); test "server games played again in the engine: the bot's own Pokémon encored before it moves" on that game's input log (26 of 26 identical; 25 of 26 without the fix) |
| 8.4a replay: Showdown logs a locked charging move's second turn as `move electroshot`, which is refused when replayed; 2 of 25 games lost the rest of the game and showed false differences | the same 25 games | the replay retries that choice in the index form the player sent (`move 1`) and counts it; replay errors and records left over now fail 8.4a; test "a logged charging move (second turn) replays in the index form the player sent" |
| A game's `result.json` can be written a moment after the stand-in sees the game end (the bot may be inside a decision) | `test_standin8` failed once on the loaded machine | the test and verify wait (up to 60 s) for every game's `result.json` before stopping the session |
| A game result that cannot be read was counted as a draw | self-review | counted as "unknown", left out of the win rate, and shown |
| After a stand-in run that left a battle with `/leave` (the server keeps that battle open), the next stand-in run under the same name was put back into it by the server and reported it as one of its own games (ended "error"); 8.10b then saw an open-sheet game among its denied-sheet games | the development `verify phase-8 --dev` call (seed 815207) | the stand-in ignores a battle that was already under way when its game began; test `test_a_game_left_earlier_is_not_reported_by_the_next_standin_run` |

### 8.4 by hand at the join (development seeds; information, not a check result)

- **Local-server games (8.4a's way).** 25 games through the real local server against the stand-in (session and stand-in seed 81502), each replayed in the engine from the server's own log and compared decision by decision, after the fixes above: 306 positions with more than one option, 293 identical, 13 different: 6 `illusion`, 7 `both`, 0 `unshown-queued-move`, **0 `other`**. Every game replayed to its end (0 replay errors, 0 records left over).
- **Engine games (8.4c's way, formal size).** 2,000 open-sheet positions with non-view lines mixed in (1,500 from generator teams, seed 81510; 500 from Illusion teams, seed 81511): 1,924 identical, 76 different: 66 `illusion`, 4 `unshown-queued-move`, 6 `both`, **0 `other`**; 0 narrowing errors. As the user decided, 8.4c stays failing on these 76 until Phase 3's fix.

### The fast suite and the development verify call (2026-12-18, shared machine)

- **Fast suite, 2 processes, one suite at a time** (Phase 5's development deselects; load average 40-140 from the other worktrees' runs):
  - pytest: every test passed (2,182 s).
  - Node (`--test-concurrency=2`): 420 tests, 413 pass, 1 skipped, 6 fail (1,130 s). The 6 are Phase 3's own unfinished checks (3.1c, 3.13b x2, 3.8 x3), the same 6 as at the start. **Every Phase 8 test passes.**
  - Phase 0's script: pass. `cargo test` in `calc/`: every test passed (already built).
  - Total 3,313 s against the 5-minute target: the time is information only on a loaded machine; `reg` judges it at the formal run.
- **`python -m vespasian.verify phase-8 --dev`, run seed 815207** (registered in both `seeds-dev.jsonl` files; the model is V0 from the stand-in source; 8.7a and 8.7b are not run in a development call): **30 pass, 5 fail, 0 error, 0 "not built yet"**. The five:
  - **8.4a**: 20 positions from 2 local-server games, 18 identical; the 2 different are both cause `illusion`, 0 `other`. Expected: the user's decision 1, until Phase 3's fix.
  - **8.4c**: 200 open-sheet positions (150 generator, 50 Illusion teams), 194 identical; the 6 different are all cause `illusion`, 0 `other`. Expected, as above.
  - **8.2b**: the 2 development games had no Mega Evolution decision (every other kind was seen). This can only be judged at the formal count (20 games).
  - **reg**: only the 6 known Phase 3 Node reds (as above); pytest 719 passed in that run.
  - **8.10b**: one bug of ours. The stand-in reported an earlier game it had left as a denied-sheet game (see "Bugs found and fixed at the join"). After the fix, a second development call (run seed 815208, `--only 8.8c,8.10b,8.10a`) passed all three. The denied-sheet game was played to its end (a loss), flagged closed-sheet and off-training everywhere, counted apart (open-sheet: 3 games, 2 won; closed-sheet: 1 game, 0 won), and never given the hidden sheet.
  - The fast suite inside that call took 2,831 s (information only, as above).

### Self-review of the places where a bug would be silent

What was checked, and what was fixed:

- **Wrong numbers.**
  - The cause counts always add up to the differing positions (asserted in `bot_pipeline.test`).
  - 8.4c's two parts add up to its count (three quarters generator, one quarter Illusion), and `--max-positions` stops each part exactly there.
  - 8.4a now fails on replay errors and on records left over, so a game cut short can no longer look clean (fixed).
  - `unmarked_facts` is counted from the fact text the model was given; new test: 0 on real facts, and a planted unmarked fact is counted.
  - Win rates: open and closed games are counted apart. A result that cannot be read was counted as a draw and is now "unknown" (fixed; `test_results8.py`).
  - The decision record's hashes are `decisionRecord()`'s (test).
  - The win-chance number and its rounding are part C's tests, unchanged.
- **The hidden sheet.**
  - Closed sheets: no opponent `|showteam|` reaches the bot, and every opponent item, ability and move it holds was shown in a line. Two leaks of guessed information were found and fixed (the default ability; tags read from other Pokémon's lines).
  - Open sheets: the opponent's nature is removed before anything reads it (8.9b's test, unchanged), and `natureFiltered` is checked per decision.
  - The `--record-inputs` file (the bot's own view, for naming a difference) is written only in a development verify call's main session, into its own local folder. It is never sent, and the product commands never set it.
- **Passwords and login tokens.**
  - The password is read from the environment or the keychain, given to the client through its environment only, and deleted from it at start-up. It goes into one POST to the login server the client was given (a local stub in every test).
  - The login server's signed assertion is now replaced by `<assertion not recorded>` in every file the client writes (fixed; test).
- **Local-only networking.**
  - The brain refuses any address but 127.0.0.1 / ::1.
  - The client connects to the brain on 127.0.0.1.
  - The server, the page and the login stub bind 127.0.0.1 on ports chosen at start.
  - The server refuses outgoing HTTP to any other host.
  - Every run in this step was a `LocalSession` or an engine-only harness. Nothing connected to the real Showdown server, and nothing used a port it did not open.
  - 8.11a-c measure all of this in every verify call.

### What is left for later steps (not this one)

- ~~When Phase 6 is merged: re-point `vespasian/bot/models.py` to Phase 6's version store and golden fixture (`SOURCE = "league"`), then re-run 8.1c and the fast suite.~~ Done at integration step 3 (below).
- After Phase 3's fix of the two hidden-information leaks (user decision 1): 8.4a and 8.4c should then show 0 differences of any cause. Integrated 2026-12-20 (wip/leak-fix merged): the residue the user accepted (decision 2026-12-20) is left out of both counts by a precise rule and reported; every other position must be identical.
- The formal `verify phase-8` on `main` after Phases 3-6 have passed, then 8.7a on a quiet machine, then the report's results columns.
