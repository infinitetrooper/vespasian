# V3's inputs builder

`inputs/` turns what a player sees of a battle into the model's input rows, in one path of Rust. Today the same work is
four steps (observer, options, facts, encoder) that hand each other JSON. The rows are the same bytes, so the input format
(schema version 2) has not changed.

MD V3's games are made with it (`battles/`, [battles.md](battles.md)). MD V2's training and the Showdown bot keep today's path.

## What it needs from a battle engine

| What | How it is given |
| --- | --- |
| The battle's lines, as the player is shown them | Showdown's battle text (`Player::line`) |
| The player's request | `request::Request`: filled in directly, or read from Showdown's JSON (`Player::ask`) |

Everything else is worked out from those two, as a person could: the position for the calculator, the hits and move orders the player saw
and the spreads they rule out, and with closed sheets the likeliest hidden items, abilities, and moves. That is what
`engine/src/bot/protocol_state.js`, `protocol_narrowing.js`, `announced.js`, and `engine/src/belief` do for today's bot, and for MD V2's
closed-sheet games.

`inputs/core/src/lib.rs` is the Rust side, and `engine/src/inputs/index.js` the Node side (for the comparison only). Build it with
`python -m vespasian.rsinputs.build`. After a change of the Showdown version, first run `node engine/tools/inputs_gen.js`.

## How it is checked

`engine/src/harness/inputs_identity.js` plays games on Showdown and gives both paths the same lines and requests. After every line it
compares the calculator's input, and at every decision the legal choices, the spreads still possible, and the input rows, byte for byte.
The marks were written before the first run: `tests/battles/thresholds.json`.

Results (30 December 2026, one cloud machine), over four runs:

| What | Compared | Different |
| --- | --- | --- |
| Calculator's input, after every line | 3,219,253 | 0 |
| Input rows of a decision | 250,406 | 0 |
| Legal choices and spreads still possible | 250,629 decisions | 0 |

125,685 of the decisions were with open sheets, 124,944 with closed ones, and 65,629 with hidden names. In 223 more, today's encoder refused
to write rows (Court Change, below). Every rare event the comparison counts (Illusion, Transform, Ally Switch, Skill Swap, Cud Chew, Revival
Blessing, and so on) came up at least 200 times, except a Future Sight or Doom Desire landing (132) and a landing Wish (80), which are only
counted since the last run.

```
node engine/src/harness/inputs_identity.js --decisions 100000 --jobs 3 --seed 51
node engine/src/harness/inputs_identity.js --decisions 100000 --jobs 3 --seed 52 --teams rare
```

Faults put in on purpose (a lost line, another move, wrong rules, wrong names, a choice not told, a lost refusal, one changed bit, and
so on) are all noticed. `engine/test/inputs.test.js` repeats that on a few games.

### Open sheets: the bot's reading, not the trainer's

MD V2's open-sheet training reads Showdown's battle object; the bot reads the lines. This path does what the bot does. The two gave
different rows in 7 of 28,061 positions, in 3 games: two with an Illusion user, whose partner's time in play they count differently, and one
where they had ruled out different spreads.

### Court Change with closed sheets

Court Change can bring the opponent's Reflect, Light Screen, or Aurora Veil to the player's side while its length is not known yet
(5 or 8 turns). The input format can't say "not known" for the player's own side, so today's encoder refuses the decision. This path
writes the turns that are certain: it counts as a 5-turn screen until it has lasted longer. In MD V2's 105,567 teams, 54 have Court
Change. This is the one place where the two paths differ on purpose.
