# V3's inputs builder

`inputs/` turns what a player sees of a battle into the model's input rows, in one path of Rust. Today the same work is
four steps (observer, options, facts, encoder) that hand each other JSON. The rows are the same bytes, so the input format
(schema version 2) has not changed.

**Nothing uses it yet.** MD V2's training and the bot keep today's path. It is here for MD V3, whichever battle engine that gets.

## What it needs from a battle engine

| What | How it is given |
| --- | --- |
| The battle's lines, as the player is shown them | Showdown's battle text (`Seat::lines`) |
| The player's request | `request::Request`: filled in directly, or read from Showdown's JSON |
| The position, for damage and speed | the calculator's typed `Input` (`FactsIn`) |
| Hits and move orders the player saw | `Seat::narrowing`, `hit` and `order` |
| With closed sheets and guesses: what is known and guessed of the other team | `Believed` |

`inputs/core/src/lib.rs` is the Rust side, and `engine/src/inputs/index.js` the Node side. Build it with
`python -m vespasian.rsinputs.build`. After a change of the Showdown version, first run `node engine/tools/inputs_gen.js`.

Three things stay in JavaScript until the engine is chosen, because they read Showdown's own battle object: making the
calculator's `Input`, picking which hits and move orders a player could see, and keeping the guesses for closed sheets.

## How it is checked

`engine/src/harness/inputs_identity.js` plays games and gives every decision to both paths. The marks were written before the
first run: `tests/inputs/thresholds.json`.

Run on 2026-12-30:

| | All kinds of teams | Rare moves and abilities only |
| --- | --- | --- |
| Decisions | 130,087 | 140,218 |
| Same bytes | 130,001 | 139,990 |
| **Different bytes** | **0** | **0** |
| Refused by one path only | 0 | 0 |
| Refused by both (below) | 86 | 228 |
| Different legal choices | 0 | 0 |
| Open sheets | 42,390 | 46,659 |
| Closed sheets, hidden things left out | 44,220 | 46,752 |
| Closed sheets with guesses | 43,477 | 46,807 |
| Names hidden | 32,769 | 37,858 |

- Each of the 26 rare events that are counted (Illusion, Transform, Court Change, Cud Chew, and so on) happened in at least 200
  games of the two runs together. The least was Cud Chew, in 255.
- Faults put in on purpose (a lost line, wrong rules, wrong names, a lost observation, a guess kept too long, a changed chance, a
  lost refusal, one changed bit) are all noticed. `engine/test/inputs.test.js` repeats that on a few games.

```
node engine/src/harness/inputs_identity.js --decisions 130000 --jobs 4 --seed 100
node engine/src/harness/inputs_identity.js --decisions 140000 --jobs 4 --seed 200 --teams rare
```

### An error in today's encoder that this found

With closed sheets, Court Change can bring the opponent's Reflect or Light Screen (or Aurora Veil) to the player's side while its
length is not known yet. The input format has no way to say "not known" for the player's own side, so today's encoder refuses the
decision. The new path refuses it as well, because it must do the same. All 314 refusals are of this kind. In MD V2's
105,567 teams, 54 have Court Change. MD V3 needs a decision on what to write there.

## Time

Microseconds per decision with a choice, on one core of a cloud machine (Xeon, 2.8 GHz), over the same 6,009 decisions with the
generator's and MD V2's teams. Medians, except narrowing, which is a mean.

| Step | | Open | Closed | Closed with guesses |
| --- | --- | --- | --- | --- |
| Legal choices, observer, options, encoder | before | 1,755 | 1,583 | 1,712 |
| | after | 183 | 176 | 235 |
| Narrowing | before | 209 | 195 | 205 |
| | after | 126 | 123 | 141 |
| The calculator (the same code; before also writes JSON) | before | 1,137 | 1,099 | 1,157 |
| | after | 1,039 | 997 | 1,070 |

- Today's path runs beside the new one here, which slows it a little: alone, it took about 1,610 with open sheets.
- Left out on both sides: Showdown itself, reading its battle object, and packing that for the calculator.
- After this, the calculator is most of what is left.

```
taskset -c 1 node engine/src/harness/inputs_identity.js --decisions 6000 --seed 7 --teams generator,pack
```
