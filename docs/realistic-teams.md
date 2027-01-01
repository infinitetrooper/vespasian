# Realistic teams from public team data

MD V2 and MD V3 train on realistic Regulation M-D teams instead of teams picked by V1 (decided 2026-12-27, see
[decisions.md](decisions.md)), both on the same pack, `data/packs/md-v2/`. `vespasian/realteams` makes them in batches. Public data decides which teams are played.
The model still learns only from its own games.

## What it reads

| Source | What is taken from it |
|---|---|
| Public replays of Regulation M-D on Pokémon Showdown, best-of-three with open team sheets | Whole real teams: six Pokémon with item, ability, moves and nature. A sheet does not show stat points. |
| The same replays' team previews, also without a sheet | Which six Pokémon are played together |
| Standings of Regulation M-D tournaments on [Limitless](https://play.limitlesstcg.com/) | Whole real teams with their result: wins, losses and place. A team that did well is drawn more often. |
| [Smogon usage statistics](https://www.smogon.com/stats/) for the Champions formats | Stat spreads, and for Pokémon with few sheets: items, moves, abilities and teammates. Regulation M-C doubles at the 1760 cutoff counts most; the other Champions formats are read only for a Pokémon the doubles files hardly know. |

The downloads stay in a scratch folder outside the repository. Smogon states no licence for its statistics, and the
replays and tournament entries are other people's games, so this repository holds the method and not the files.

## Commands

```
python -m vespasian.realteams fetch DATA --months 2026-11 2026-10 2026-09 --since 2026-12-01
python -m vespasian.realteams knowledge DATA
python -m vespasian.realteams batch DATA OUT/teams-0002.jsonl --count 10000 --floor 20 --known OUT/teams-0001.jsonl
python -m vespasian.realteams check DATA OUT/teams-0002.jsonl --floor 20
```

`batch` writes one `{"packed", "weight", "source"}` a line, the format that `python -m vespasian.league.teampool add`
takes, and beside it `teams-0002.jsonl.detail`, which a later batch reads through `--known` so that it holds only new
teams. `--floor` is the least number of teams every one of the 289 Pokémon is in.

## How a batch is made

1. **Real teams** (`replay-sheet`, `tournament-sheet`): teams from open sheets and tournament team lists, the best
   results, highest ratings and most players first, up to 60% of the batch. Stat points are drawn from the usage spreads of that Pokémon with that nature.
2. **The floor** (`stats-floor`): for every Pokémon in fewer than `--floor` teams, teams are built around it. Each
   teammate is drawn by how often it is played with the Pokémon already chosen. A set is a whole set from an open
   sheet where there are enough, otherwise drawn from usage odds, and by a simple rule for a Pokémon no source knows.
3. **Real sixes** (`replay-six`) and **more built teams** (`stats`) fill the rest.

Every team goes through Showdown's validator; a refused team is dropped. So is a team that is not complete: the
validator accepts a Pokémon with no item or with no stat points, so each Pokémon must also have an item, an ability,
four moves, a nature and its stat points spent. `check` reads the finished file back through the validator and holds
the batch to its marks: every team complete, no team twice, the floor, every Pokémon in at least 4 different sixes, no Pokémon in more than half of the draws, and two
drawn teams sharing four or more Pokémon in at most a fifth of draws.

## Known limits

- Stat points on real teams are drawn from usage, not the players' own.
- A team built around a rare Pokémon is plausible, not proven good. Nothing here is rated by playing.
- Usage statistics for Regulation M-D itself were not published yet when the first batch was made (2026-12-27), so
  usage comes from Regulation M-C and the replays carry what is new in M-D.
