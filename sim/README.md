# The battle engine

A Pokémon battle simulator in Rust that plays exactly like Pokémon Showdown: the same lines, the same requests, and the
same random draws in the same order. V3's games run on it.

It is the core of [pikapro-engine](https://github.com/spedr/pikapro-engine) by the pikapro contributors (MIT,
[LICENSE-pikapro](LICENSE-pikapro)), copied at commit `bd86e07` on 2026-12-30 and maintained here since. The crates keep
their names.

| Folder | What it is |
| --- | --- |
| `data/` (`pikapro-data`) | Species, moves, abilities, items, and types, generated from Showdown |
| `engine/` (`pikapro`) | The battle: state, choices, turn order, every rule. No text, no files, no unsafe code, no outside packages |
| `protocol/` (`pikapro-protocol`) | Showdown's text: a player's battle log, requests, choices, and teams |
| `check/` (`pikapro-check`) | Tests only: the recorded Showdown games and the tools that compare the two |
| `tools/` | Scripts that read the installed Showdown |

Upstream's team validator, team generator, player view, servers, and Python package were not copied. The rules for
singles, Terastallization, and Gen 9 formats stay, because most of the recorded games that prove the engine use them.

## Hidden information

`Battle::state`, `Battle::legal_actions`, and `Battle::events` know everything. What a player may see is
`Battle::request_data(side)` and a `Renderer` made for `Perspective::Player(side)`.

A choice as text goes through `Players::choose`. It answers what Showdown answers, and after a refusal
`Players::request` gives the request Showdown sends again. `Renderer::with_open_sheets` shows both teams at team preview,
as our training format does.

As in Showdown, a request can still give something away: a trapping ability, or an active Imprison, when the player has
another Pokémon left to choose for. `check/tests/hidden.rs` changes everything else the other side hides, and what the
player is sent stays the same.

## Starting in the middle, and guessing

`Battle::setup` and `Battle::from_setup` save a battle between two turns and start one there. `Battle::with_guesses` puts
guessed sets on one side for look-ahead. HP as shown, status, boosts, and used moves stay, and a guess without a used move or
a Mega Evolution's stone is refused. Don't guess what the player was told (an announced ability, an item shown or lost,
anything on an open team sheet): the battle can't know that.

A rule can't be missing without notice: an ability or item asked for a callback the engine has no code for stops the
battle with "no rule for", and tests ask for all of them, and for every move.

## Tests

```sh
cd sim && cargo test                       # every rule, and the recorded games in check/fixtures.tar.xz
node --test engine/test/sim_handlers.test.js   # from the top folder: is Showdown's code still what we ported?
```

A recorded game is a seed, two teams, and every choice, with the lines, draws, and requests Showdown gave. To add one, write
a file like the others without its `expect` lines, and run
`cargo run --release -p pikapro-check --bin rerecord FILE.txt`. It plays every game on both simulators and rewrites the
archive only if all of them agree.

`cargo run --profile checked -p pikapro-check --bin played -- FILE` compares games our own bot played, choice by choice,
through `engine/src/game.js`: every line, request, and refusal, and the winner. It fails on a game that wasn't played to its end.

## Moving to another Showdown

After `package.json` names the new commit and `pnpm install` has run:

1. `node sim/tools/handlers.mjs` lists every rule whose code changed, by name. Read each in Showdown, and write a recorded
   game that shows the change (it fails until the engine follows).
2. `node sim/tools/datagen.mjs` rewrites the tables in `data/`. IDs never move; new ones are added at the end. It stops when
   a regulation was added or dropped, or when Showdown has a field it doesn't know.
3. Change the engine, then run `rerecord` as above and `cargo test`.
4. `node sim/tools/handlers.mjs --write`.

Showdown's code stays the specification: copy its order of checks and draws, not only its result.
