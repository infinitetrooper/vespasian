# V3's games

`battles/` plays the games MD V3 learns from, all in Rust: the battle engine (`sim/`), both players' reading of the battle and the
model's input rows (`inputs/`), and the damage calculator (`calc/`). One call plays many games on and hands back every decision the model
has to make, with its input rows, in one piece of memory.

**Nothing trains on it yet.** MD V2 and the Showdown bot keep their Node workers.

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
`BridgeServer`, so the self-play actor's scheduler and batch policy work with it unchanged.

- Python's lock is free during a step, so the model can run on one batch while the next is made.
- A decision with one choice only is made inside.
- A refused choice comes back as a new decision of the same round.
- A game past turn 150 is a draw, as today.
- The number of threads changes nothing in what comes back.
- A game that fails (the engine stops loudly when it has no rule for something) ends with reason `crash` and its error. The others play on.

Every player here is the model's. Games against the two simple bots, look-ahead, and the bot on Showdown stay on the Node workers.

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
2026:

| Threads | Decisions a second | Microseconds for a decision, per thread |
| --- | --- | --- |
| 1 | 1,307 (1,116 to 1,445) | 765 (692 to 896) |
| 4 | 3,980 (3,476 to 5,023) | 1,005 (796 to 1,151) |

**The mark, 700 on one core, was not met** in this set of runs. The machine's speed swings: earlier that day, a build with the same work
on one core took 609 to 702. Today's Node worker took 3,054 on another cloud machine (the V3 speed design), so this is about 4 times faster. The calculator is
about 60% of what is left, reading the battle's lines about 17%.

A game stays with one thread, and about 128 games for each thread are enough: more of them only cost cache.
