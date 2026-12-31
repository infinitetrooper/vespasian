# V3's games

`battles/` plays the games MD V3 learns from, all in Rust: the battle engine (`sim/`), both players' reading of the battle and the
model's input rows (`inputs/`), and the damage calculator (`calc/`). One call plays many games on and hands back every decision the model
has to make, with its input rows, in one piece of memory.

A development run can train on it ([below](#in-a-training-run)); a real run can't yet. MD V2 and the Showdown bot keep their Node workers.

## Using it

```
python -m vespasian.rsbattles.build
```

```python
from vespasian.rsbattles.pool import Pool

pool = Pool(threads=4)
batch = pool.step((), games)                # start games: {id, seed, teams, closed, ...}
while len(batch):
    answers = [...]                         # (game, q, choice) for any of the decisions that wait
    batch = pool.step(answers, new_games)   # batch.rows, batch.block(i), batch.places(i), batch.ends
```

`vespasian/rsbattles/pool.py` says what each field is. `Server`, in the same file, puts a pool behind the match mode of
`BridgeServer`; its policy answers a whole batch at once.

- Python's lock is free during a step, so the model can run on one batch while the next is made.
- A decision with one choice only is made inside.
- A refused choice comes back as a new decision of the same round.
- A game past turn 150 is a draw, as today.
- The number of threads changes nothing in what comes back.
- A game that fails (the engine stops loudly when it has no rule for something) ends with reason `crash` and its error. The others play on.

Every player here is the model's. Games against the two simple bots, look-ahead, and the bot on Showdown stay on the Node workers.

## In a training run

`"speed": {"rust_game_threads": 2}` in `models/<name>.json` has the training games played here by two threads, in the trainer's own
process. Left out, the Node workers play them and nothing changes. It needs believed closed sheets and has no look-ahead. A real run
refuses it for now.

Self-test games between two models with these inputs are played here too, by four threads, because training is paused then
(`play_games(rust_threads=)`). They are the same games: 400 of 400 between V2's I10 and I8, open and closed, logs included. Games
against the bots, or against a model with other inputs such as V1, stay on the Node workers.

Three jobs run side by side:

| Job | Where |
| --- | --- |
| Play half of the games on, and write the learner's records of those that end | the pool's threads |
| Choose the moves of the other half (`vespasian/rsbattles/actor.py`) | the trainer's main thread, or the GPU |
| Learn | the learner's process, on the GPU |

When both halves are done they swap. A game keeps its own decisions, answers, and win estimates, so Python copies nothing per decision: at a
game's end Rust writes its record (`battles/core/src/record.rs`), and Python only puts it into the ring. Seconds per 1,000 games on one
cloud core, for what that thread does besides the model: 0.12, where the same work in Python took about 2.5 (games of 25 decisions, a
stand-in for the model). The learner reads the records in 0.25 instead of 0.56.

**Ending decided games early.** `"end_decided": 0.95` beside it, absent by default, ends a training game at the start of a turn when one side gives
itself at least 95% and the other gives itself at most 5%. The turn is not played. Each side's record ends with its own estimate as the result, so the
choices before it are judged by the position they led to. The leader counts as the winner in the win rates against past versions. One game in
5, by its seed, is played out all the same, so endings stay in the training data and the estimates stay tested. Self-test games are always played out, and so are
games that keep a full log. It changes what is learned, so a real run refuses it until its learning test has passed; if it fails, it goes.
MD V2 I11 against itself, 700 games each way (31 December 2026): 58% of the games ended early, moves chosen for the model 18.2 to 16.0 a game, moves learned
from 18.2 to 14.8. In 900 games played to the end, the side ahead at such a moment lost 5 of 615 (I2: 8 of 589).

**Starting games in the middle of others.** `"mid_battle_share": 0.15`, a key of its own in the settings file, absent by default, starts that
share of the training games (0.5 at most) from a turn of an earlier training game: any turn of it with the same chance, but not the first, and not one both
players give the same side 95% in (or `end_decided`, if that is less). The teams, the sheets, and what each player knows are that game's; the luck is new. In half of these games one
thing both players see is changed first: Trick Room or a Tailwind on one side, for its full length from this turn on, or half of the HP of everyone on the
field (nothing answers to that: a Sitrus Berry waits for the next hit). They are learned from like any other game and count as games, but not in the win rates against past versions. The turns wait in the pool's
memory, so after a pause the first such games start once new ones have ended.

**A smoothing of its own for the win estimate.** `ppo.value_lambda`, absent by default, smooths what the win estimate is trained towards;
`ppo.gae_lambda` then only smooths the advantages the moves are learned from. With `ppo.keep`, how wrong the win estimate was helps
to pick the decisions, and that is measured against its own target.

Both change what is learned, so a real run refuses them until their learning test has passed; what fails goes. `tests/v2/test_learning_settings.py`.

**Seeing who waits.** Every learner update adds a line to `trainer/waits.jsonl`: how long each job worked, and how long it waited for
the others. `python -m vespasian.league.waits RUN_DIR` gives the run's seconds per 1,000 games. A development run started with
`vespasian.ops.run` plays and learns in turn, so its times are not those of a real run.

**How it is checked** (`tests/v2/test_rust_games.py`):

- The learner reads the same samples whichever side plays the same games: 0 of the test's 60 games differ.
- 3,000 games against the Node path: 32 of 76,711 decisions differ, in 15 games, all with open sheets and of the two kinds in
  [inputs.md](inputs.md). The Node path also gave up one game that is played to its end here.
- The records against today's way of making them (`fastend.py`, `pack5`) on the same answers: 20,100 games, 331,539 decisions learned
  from, 0 different.
- The draw of a move follows `sampling.py`'s chances, on the 20 distributions of check 2.8. The random numbers are others.

## Hidden information

A player is given its own request and its own battle lines (the engine's `Renderer` for that side), nothing else. The opponent's
natures are cut out of an open team sheet, and a closed game's player never reads the sheet. `tests/battles/test_battles.py` changes what
a player can't see and checks that its rows stay the same to the end of the game, and that nothing in `battles/core` asks the engine for
the battle's full state.

## How it is checked

The marks were written before the code: `tests/battles/thresholds.json`.

`python -m vespasian.rsbattles.identity --games 20000 --seed 1 --jobs 4` plays whole games on today's path (Showdown, the bot's reader, the
calculator, the encoder), then the same games here. It compares every decision, every input row, every choice with forced ones and
refusals, the result, and the replay record. Where today's encoder refuses to write rows ([inputs.md](inputs.md), Court Change), there are
none to compare.

Results (30 December 2026, `--games 5000` with four seeds each time):

| Run | Games | Decisions | Different |
| --- | --- | --- | --- |
| First, seeds 1 to 4 | 20,000 | 797,010 | the rows of 19 decisions, all in one game |
| After the fix, seeds 11 to 14 | 20,000 | 795,255 | 0 |

The one game was a fault of the engine, now fixed: Symbiosis handed Leftovers over at the end of a turn, and the engine left out the last heal
of the old holder. That game is in `sim/check/played.tsv.xz`. In the second run, 1,611 choices were refused, 193 games ended at the turn cap,
4,968 were evaluation games, and 427 decisions had no rows from today's encoder. In the first run, today's reader (`protocol_state.js`) crashed in
3 games in which a Future Sight landed after two Pokémon had been shown under one name. The comparison plays another
game instead.

## Speed

`python -m vespasian.rsbattles.bench [--threads N]`: games between MD V2's teams, half open and half closed, moves drawn at random, no
model. Counted are decisions the model would be asked. Median (and range) of 5 runs each on a shared cloud machine with 4 cores, 30 December
2026. 1,000 games are 18,900 decisions, V2's count:

| Threads | Microseconds for a decision, per thread | Seconds for 1,000 games | Before the speed work |
| --- | --- | --- | --- |
| 1 | 392 (380 to 572) | 7.4 | 14.5 |
| 2 | 416 (412 to 421) | 3.9 | not measured |
| 4 | 445 (444 to 469) | 2.1 | 4.7 |

The mark, 700 on one core, is met. Old and new taking turns on one core, 8 times: 712 and 364. Not measured on the Mac.

What the speed work changed, with the seconds each saves for 1,000 games on one core (the 7.1 saved, split by instructions counted):

| Change | Saves |
| --- | --- |
| Small blocks of memory are kept by the thread that frees them (`battles/c/src/memory.rs`) | 1.8 |
| Knockout odds once for each different stat; a move powered by HP once for each power | 1.7 |
| The guaranteed range answers for every bucket's knockout when it can (`hidden.rs` `one_ko`) | 1.5 |
| One context for each hit, nothing copied; fixed tables and what an input gives looked up once | 1.1 |
| A usage row's spreads as stats once for each process (`hidden.rs` `RowStats`) | 0.5 |
| Rows written array by array; names by id; team sheets shared | 0.4 |

The rows are the same bytes as before it: 536,139 decisions of 16,000 games, by the hash of all rows. The whole-game comparison above ran again
on the final code with seeds 910 to 940: 20,000 games, 789,773 decisions, 0 different.

A second round (31 December 2026) was about the calculator alone: it does a fifth less work (1,018 to 813 million instructions for
the same 24 games). Old and new taking turns on the same machine, busier that day than for the first table:

| Threads | Turns | Microseconds for a decision, per thread, before | After |
| --- | --- | --- | --- |
| 1 | 9 | 534 (489 to 598) | 449 (415 to 554) |
| 2 | 5 | 501 (484 to 559) | 405 (387 to 511) |
| 4 | 5 | 528 (494 to 692) | 423 (409 to 548) |

What it changed:

- A hidden Pokémon's damage range comes from its lowest and highest legal stats, not from every guess (`Formula::span`, `Template::range`).
- Narrowing rules out a guess whose lowest and highest damage miss what was seen, without its rolls (`Hit::out_of_reach`).
- One table of guesses for each hidden Pokémon, with its HPs looked at once (`Guesses`); Speeds and HP bounds from both ends first.
- The weather, an ally's ability, and a formula's values are worked out only when something asks.
- A usage row's stats are kept for its last 6 species only (`SPECIES_KEPT`): a check that asks for every species ran out of memory.

The rows are the same bytes: 604,296 decisions of 18,000 games, by the hash of all rows. Against today's path, 1,900 more whole games
(75,296 decisions): 0 different.

Tried and dropped: keeping hits from one decision to the next (about 1 in 100 comes back unchanged). mimalloc crashes in a library
that Python loads.

A game stays with one thread, and about 128 games for each thread are enough: more of them only cost cache.
