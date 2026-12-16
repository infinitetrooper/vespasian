# Phase 4 question: Reg M-D's item clause against "species equally likely"

**Status: answered.** User decision 2026-12-16: "Yes, option C with the guard". Built in `engine/src/teamgen/items.js` (see decisions.md, rows "Phase 4 G: Reg M-D's item clause in the random part" and "Phase 4 G: the item-clause guard", and verification/phase-4.md, 4.3f). The text below is the question as it was asked.

Written 2026-12-16 by the Phase 4 build (track G, the team generator), branch `wip/phase-4-g`. Nothing else in Phase 4 waits on this: the rest of the generator, the verify entry point and the other tracks carry on. Only check 4.3(f) cannot pass until you choose.

## The short version

Showdown's random-doubles team builder was made for a format with no item clause, so it often gives two Pokémon the same item (Life Orb is on 25% of its Pokémon, Sitrus Berry on 21%). Reg M-D does have the item clause (at most one of each item per team), so Showdown's own validator rejects about **87%** of the teams the builder makes.

Decision C15 says three things that can't all hold together here:

1. the builder's sets (moves, items, abilities) are used **as written**;
2. anything the validator rejects is **dropped** [C13];
3. pool species are **equally likely** (check 4.3(f): no species below half or above twice its equal share of the random part's team slots).

If rejected teams are dropped and redrawn (rules 1 and 2), the teams that survive are mostly ones whose Pokémon carry unusual items, so species with signature items (Sirfetch'd's Leek, Grapploct, Maushold, Rillaboom, Araquanid) come up far too often and species with common items too rarely. Check 4.3(f) fails.

This is one of the plan's named stop-and-ask cases for Phase 4: "the generator can't be built as C15 describes". I have not picked a way round it.

## What was measured (development runs, small counts)

| Way of handling a rejected team | Species share, lowest to highest (pass band 0.5x to 2x) | Team draws per kept team | What changes from C15 as written |
|---|---|---|---|
| **A. Drop the whole team, draw again** (built now) | **0.48x to 2.40x: fails** (Zoroark-Hisui 0.48x; Sirfetch'd 2.40x, Grapploct 2.24x, Rillaboom 2.23x, Maushold 2.18x, Araquanid 2.06x, Grimmsnarl 2.04x). 5,000-team run, 3,533 random-part teams. | about 7.9 | Species not equally likely |
| **B. A, plus pick weights per species tuned so the kept teams come out equal** | after 2 tuning rounds 0.69x to 1.94x (passes, narrowly; more rounds would tighten it) | about 21 after round 1, about **40** after round 2, and rising | Nothing written changes; the species pick is no longer one equal pick each but a tuned table that must be kept and re-tuned if Showdown changes. Costs about 80 ms per team, which could slow games noticeably (2 teams per game) unless teams are made ahead of time |
| **C. Keep the team; give the second holder of a repeated item a different item**, drawn from that Pokémon's own items in the pinned usage stats (never an item already on the team, never a Mega Stone) | **0.79x to 1.28x: passes** (the same as the builder's raw output) | 1 | About **26%** of Pokémon carry an item from the usage stats instead of the builder's. Moves and abilities stay as written |
| D. Re-roll only the clashing Pokémon's set from the builder until its item is unique | 0.44x to 1.96x: fails | many: 14,356 sets still clashed after 30 re-rolls in 3,000 teams | Doesn't work: many of the builder's sets have a fixed item (Life Orb, Sitrus Berry) |

Everything else about the generator passes in development: every team legal, 0 Pokémon outside the pool, every usage spread listed, archetype teams exactly as written, 70/30 split, 10% unusual spreads in each part, Mega rule ("at most one", the unmodified builder's own rule) obeyed, 100% of random-part teams distinct, same seed same team.

## Options

- **A. Keep dropping rejected teams and accept that species are not equally likely.** This changes C15's "equally likely" (and check 4.3(f) would need a different pass mark, which only you can set). Teams stay exactly as Showdown builds them; the model would see some species about 5 times as often as others.
- **B. Keep the sets exactly as written and tune the species pick until the kept teams come out equal.** Keeps all three rules, but is slow (about 40 draws for every kept team), needs a stored weight table, and the tuning is noisy.
- **C. Replace only the repeated item, from that Pokémon's real usage items.** Keeps species equally likely and teams legal, and costs nothing extra. About one Pokémon in four gets a different item than the builder chose, but always one real players use on that Pokémon. To avoid odd combinations, the replacement would also skip items that clash with the set's moves (a Choice item or Assault Vest on a set with a status move or Protect).

## Recommendation

**C.** It keeps the two things C15 cares most about (only pool species, equally likely; real-looking sets) and every team legal under Reg M-D, at no speed cost. The item it swaps in comes from the same pinned usage data the spreads already use. B is the most literal reading, but at about 40 draws per kept team it would cost a lot of game speed (the 4.16 floor is 800 decisions per second) unless teams are made ahead of time, and the tuned weights add a fragile moving part. A gives up "equally likely", which C15 states outright.

If you choose C, the change is small (about 30 lines in `engine/src/teamgen/index.js`, plus checks that every replaced item is one of that Pokémon's usage items and is counted in the report). If you choose B, the build needs a tuning step and a committed weight table.
