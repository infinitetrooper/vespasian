# Vespasian MD V2: build plan

Written 2026-12-24 for branch `claude/project-thread-3jftk5` (main + PR 1 release + PR 2 team builder + PR 3 speed). Audience: the Opus builders and Sonnet testers. Read
section 1 to 3 fully, then your own work package.

Rules for every builder: tests first, then code. Never loosen a check. Do not edit anything under `calc/` (the calculator build on this branch is not approved; see 1.9). Do
not edit `docs/decisions.md`: write your decision rows into `docs/verification/v2/<package>.md` and package W11 merges them. Plain English, no em dashes. Never touch
`main`, the live run, or the M1.

## 0. What the user decided (binding, do not reopen)

- V2 is Regulation M-D only, one model, every legal Pokémon with all its legal items, moves and abilities.
- One model plays open and closed team sheets.
- Trains from random weights. V1 is only the benchmark: V2 is published only if it scores at least 550 of 1,000 team-swapped games against the final V1, open sheets, V1's
  own 100-Pokémon generator, teams not used in training.
- Training teams come from the team builder judged by V1. No Showdown random-doubles sets and no written archetype teams in V2's training.
- Spread odds come from the builder's teams, not Showdown usage statistics (those only in a comparison report).
- A later model (V3) should be a new settings file with very few code changes.
- Method, win/loss reward, about 5M parameters and the pinned Showdown stay.

## 1. Design decisions

Each has the reason and the option not taken. File and line references were read on this branch.

### 1.1 One definition of "every legal Pokémon": the builder's universe, 289 forms

`engine/src/teambuilder/legality.js` already builds the legal list from the pinned Showdown (295 forms by the rules, 6 battle-identical ones merged,
`docs/team-builder-decisions.md:22`). V2 uses that file (`universe.json`, with its sha256) everywhere. The figure 287 came from an earlier probe and is dropped. Not taken:
a second list by another rule. Two lists would drift.

The dictionary needs no change: `data/dictionary.json` already holds every Champions form, move, item and ability (400 species, 525 moves, 178 items, 229 abilities). W1
adds a test that every universe entry has its own ID.

### 1.2 Team builder: one run with a niche for every form, not 289 locked runs

Proposal 1 was one smaller run per form with seeding between runs. Changed, for three reasons:
- Elo from separate runs is not comparable, and the pack and the spread odds both need one Elo scale.
- "Share good teams between locked runs" taken to its end is one population.
- Cost: 289 runs of even 75,000 judge calls is about 21 million calls. One run with niches is about 2.2 million.

Design: `evolve.select` (`vespasian/teambuilder/evolve.py:147`) keeps the global best `survivors` as today, then also keeps, for every form in the universe, its best
`niche_keep` teams. Each generation every form also gets `niche_children` children made from its niche teams with that species locked, and forms with too few teams get
random teams that contain them. Defaults `niche_keep = 0`, `niche_children = 0` leave today's runs byte-identical.

### 1.3 The team pack is a frozen file that already holds the mutated and the random teams

Proposal 2 mutated and drew random teams at draw time. Changed: the pack file has three sections, all made once by the builder's own Python code and all validated: `top`
(builder teams), `mutant` (one mutation of a train team) and `legal` (random legal teams). The generator in Node only draws from the file. Reason: one source of truth for
legality and mutation (no second mutation engine in JavaScript), every team is checked before training starts, and the draw is about 60 lines. Not taken: mutation in
JavaScript at draw time. More code, a second legality path, and unvalidated teams in training.

### 1.4 A team is still a pure function of a 32-bit seed, and bit 31 picks the split

`teamFromSeed(seed)` (`engine/src/teamgen/index.js:128`) is the contract used by the gate, yardsticks, rating and replays. V2 keeps it: `teamFromSeed(seed, {source})`.
Every schedule seed has bit 31 set and every training seed has it clear (`vespasian/league/schedule.py`, `_BIT31`). So: bit 31 clear draws from the pack's `train` split,
bit 31 set from its `heldout` split. Every gate, yardstick and rating game is then on teams never trained on, with no new plumbing. Not taken: a separate split argument
carried through every caller.

### 1.5 Spreads: mostly the team's own, and the odds table is built from the same pack

For each Pokémon of a drawn team: 70% its own evolved spread, 20% a spread drawn from its species' odds row, 10% an unusual spread (the existing `spreads.unusual`, [C17]).
All three shares are settings. The odds table is the weighted distribution of own spreads over the pack's `top` and `mutant` train teams, using the same team weights the
generator draws with. So in training the odds are the true prior of what the opponent runs, by construction, and W5 tests it. Not taken: drawing every spread from the
species row as V1 does. That detaches a spread from its team (a Trick Room team's slow spread on a fast team), which is exactly what the user wanted to avoid.

### 1.6 Closed sheets: best-guess ("believed") sets, through the bot's line-reading path

Today in closed mode the calculator still reads the true open sheet and the encoder hides what depends on unrevealed details (`vespasian/encoder/facts.py:125-140`,
decisions.md rows "Phase 4 closed-mode facts" and "rows left out"). The battle itself always runs with open sheets (`engine/src/config.js:8`); closed is a filter on the
view.

V2 closed games use the path the Showdown bot already has: `engine/src/bot/pipeline.js` (`BotPlayer`) rebuilds the calculator input from the player's view lines and
requests only (`protocol_state.js`, `protocol_narrowing.js`), with a stand-in opponent sheet from team preview that fills in as details are revealed (`pipeline.js:191`). It
never holds a Battle object. V2 adds one step: unrevealed item, ability and moves are completed from "set odds" before the calculator and the observer see the sheet.

Reasons:
- Leak-free by construction: the code that builds closed inputs is never given the opponent's sheet.
- No change to the Rust calculator: it is simply fed a believed sheet (proposal 4's cheapest option).
- The live bot and training use the same code in closed games, so "identical to training" holds there too. Not taken: masking the Battle-read state
  (`engine/src/calc/state.js`). About 20 fields of each Pokémon depend on hidden details (item, lastItem, ateBerry, ability, canMega, proteanUsed, abilityCounter,
  berryWeaken, timer turns); every one would need its own proof. Not taken: a new calculator mode that ranges over items and abilities (changes `calc/`, multiplies cost).

Open games keep today's fast Battle-read path unchanged.

### 1.7 Belief is the single most likely set, with a confidence, not a mixture

For each opponent Pokémon: the highest-weight known set of its species that agrees with everything revealed; if none agrees, revealed details plus the most likely remaining
ones. One calculator call per decision, as in open games. Each guessed detail carries its probability. Not taken: a mixture of K sets (K calculator calls per decision;
closed games must not be much slower). Recorded as the first thing to try in V3 if closed play is weak.

### 1.8 Narrowing in closed games runs under the belief and resets when the belief changes

Narrowing rules out spread buckets from seen damage and move order. With a guessed item it cannot be sound in the old sense. Rule: narrow under the believed sheet; when a
reveal changes the belief of a Pokémon, reset that Pokémon's buckets to the prior; if every bucket is contradicted, reset (existing rule). The facts are marked as guesses,
so the model can learn how far to trust them. Not taken: narrow only when item and ability are both revealed. Sound, but then closed games almost never narrow. The old
check "the truth is never ruled out" is kept for closed games restricted to observations where the belief equalled the truth (W6).

### 1.9 No new input columns: the "known" markers become confidences (schema version 2)

The schema already has `item_known`, `ability_known`, `move_known` on tokens and `known`, `move_known` on facts. In V2 closed games these hold the confidence of the guess:
1 = shown or certain, a value strictly between 0 and 1 = a guess with that probability, 0 = unknown with no guess. The item, ability and move columns hold the guessed
value. Fact rows are computed from the believed sheet and carry `known` = the lowest confidence of anything they used. Shapes do not change, so V1's weights fit the same
network, and open-sheet inputs are byte-identical to V1's. This is a change of meaning, so `SCHEMA_VERSION` becomes 2 (the schema's own rule,
`vespasian/encoder/schema.py`). Not taken: appended probability columns. They change tensor shapes, so V1 would need a second encoder layout or slicing in the benchmark
match.

The old closed behaviour stays in the code: an observation without a `belief` block encodes exactly as today, so every existing closed-sheet test keeps passing.

### 1.10 V1 and V2 in one process pair for the benchmark

What differs per model, and how one worker and one Python process serve both:

| Thing | V1 | V2 | How both live together |
|---|---|---|---|
| Network shape | full5, 5M | same | nothing to do |
| Dictionary, description vectors | same files | same files | nothing to do |
| Input schema | version 1 | version 2 | Open-sheet bytes are identical (proved on a frozen fixture, W7). `versions.load_version` accepts a stamp listed in `OPEN_COMPATIBLE` and marks the model open-only; a closed game for an open-only model is refused. |
| Spread odds (bucket table) | `data/bucket-table.json.gz` | pack odds | Per seat. The Rust calculator holds one table (`calc/core/src/hidden.rs:186`), so the worker loads one combined table whose row names carry a prefix per profile; JavaScript gives each seat its view (W8). No `calc/` change. |
| Set odds (closed) | none | pack set odds | V1 never plays closed in the benchmark. |
| Teams | V1 generator | pack | The benchmark uses V1's generator (`teams: "full"`), schedule seeds (bit 31 set). |

The per-model data is called an **input profile**: `{name, buckets file, sets file or none, closed mode}`. A game frame names the profile of each seat. No profile named
means today's behaviour.

### 1.11 One settings file per model

`models/<name>.json` holds everything that makes a model (section 2.1). `python -m vespasian.models render` turns it into the run configuration that `ops/launch` and
`ops/run` already use, and hashes it. `models/md-v1.json` must render to exactly `config/final-run-config.json`'s `config` block (same hash as
`final-run-config.hash.json`). V3 = copy `md-v2.json`, change judge, pack and benchmark opponent, run the same commands. Not taken: a plug-in system. The settings choose
between code paths that exist; they do not load code.

### 1.12 The calculator build

`calc/manifest.json` names build `731bab52...`; this branch's sources hash to `609b198a...` (PR 3). Production loading refuses that build, and `model_api.facts_option`
picks production whenever the manifest exists (`vespasian/league/model_api.py:186`). V2 changes nothing under `calc/`. For cloud work W0 adds a dev-only switch to load the
calculator in verify mode; a real (non-dev) run refuses it. Approval of the PR 3 build stays the user's step on the M1 and is in the runbook before training starts.

### 1.13 Things kept as they are

- The max-damage yardstick keeps its own spread guess from the Showdown stats table. It is a fixed reference bot, not a V2 input. Changing it would make V2's yardstick
  numbers incomparable with V1's.
- Timers that an unrevealed item can lengthen stay "unknown until revealed" (`engine/src/obs4/history.js`).
- Name hiding (25% of training games), the opponent mix (20% past versions), PPO values, K rule, the size check.

## 2. Interfaces

### 2.1 Model settings: `models/<name>.json`

```json
{
  "format": "vespasian-model-settings/1",
  "name": "md-v2",
  "release": "Vespasian MD V2",
  "run_config_layout": "v2",
  "regulation": {"format_id": "gen9championsvgc2026regmd",
                 "showdown_commit": "24c80eefdadc02bbcac1d3a3e69c9f89dad244f7"},
  "pool": {"rule": "all-legal", "universe": "data/packs/md-v2/universe.json", "universe_sha256": null},
  "teams": {"source": "pack", "pack": "data/packs/md-v2/pack.json.gz", "pack_sha256": null,
            "mix": {"top": 0.7, "mutant": 0.2, "legal": 0.1},
            "spreads": {"own": 0.7, "species": 0.2, "unusual": 0.1}},
  "sheets": {"closed_share": 0.5, "closed_facts": "believed"},
  "odds": {"buckets": "data/packs/md-v2/buckets.json.gz", "buckets_sha256": null,
           "sets": "data/packs/md-v2/sets.json.gz", "sets_sha256": null},
  "inputs": {"schema_version": 2, "names_hidden_share": 0.25},
  "model": {"config": "standard", "kind": "full5", "params_min": 4500000, "params_max": 5500000},
  "ppo": {"lr": 0.0003, "clip": 0.2, "discount": 1, "entropy_coef": 0.01, "gae_lambda": 0.95,
          "batch_size": 8192, "lr_schedule": "adaptive", "target_kl": 0.015, "lr_min": 1e-05, "lr_max": 0.001,
          "opp_pred_weight": 0.1},
  "opponent_mix": {"past_share": 0.2, "weighting": "struggle", "max_loaded": 4},
  "start_from": null,
  "gate": {"pairs": 500, "eval_pairs": 500, "rating_pairs": 500, "references": [0, 5, 15],
           "slice_floor": {"open": 0.5, "closed": 0.5}},
  "benchmark": {"opponent": "md-v1", "pairs": 500, "min_rate": 0.55, "teams": "full", "sheets": "open"},
  "builder": {"judge": "md-v1", "seed": 1, "niche_keep": 3, "niche_children": 2, "generations": 40,
              "pack": {"top": 2000, "coverage": 8, "mutants": 16000, "legal": 8000, "heldout_share": 0.1}}
}
```

- A `null` sha256 is filled by `python -m vespasian.models stamp models/md-v2.json` once the files exist. `render` refuses a non-dev render while any is null or does not
  match the file.
- `models/md-v1.json` has `"run_config_layout": "v1"`, `teams: {"source": "generator", "random_share": 0.7, "archetype_share": 0.3}`, `pool: {"rule": "top100", "species":
  100}`, `sheets.closed_share: 0`, `odds.buckets: "data/bucket-table.json.gz"`, `odds.sets: null`, `inputs.schema_version: 1`. Layout `v1` renders only the keys the live
  run's configuration has.

Functions (`vespasian/models/__init__.py`, new):

```python
load(path) -> dict                       # validates; raises SettingsError naming the first problem
render(settings, *, run_seed, k_updates, dev=False, root=ROOT) -> dict   # a vespasian-run-config/1
profile(settings) -> dict                # {"name", "buckets", "sets", "closed"} with paths and sha256
team_source(settings) -> str             # "full" for md-v1, "pack:data/packs/md-v2/pack.json.gz" for md-v2
stamp(path) -> dict                      # fills the sha256 fields from the files
```

Rendered run configuration, layout `v2`: today's keys, with `pool = {"name": team_source, "species": 289, "names_hidden_share": 0.25}`, plus one new optional top-level key:

```json
"settings": {"name": "md-v2", "sha256": "<of the settings file>", "profile": {...}, "sheets": {...},
             "teams": {...}, "start_from": null, "slice_floor": {"open": 0.5, "closed": 0.5}}
```

`runcfg.validate` accepts the key and checks its shape. A configuration without it behaves exactly as today.

### 2.2 Team pack: `data/packs/<name>/pack.json.gz` and `pack.json.gz.sha256`

Gzip JSON, sorted keys, mtime 0 (as `vespasian/calc/buckets.py` writes its table).

```json
{
  "format": "vespasian-team-pack/1",
  "name": "md-v2",
  "format_id": "gen9championsvgc2026regmd",
  "showdown_commit": "24c80eef...",
  "universe_sha256": "...",
  "judge": {"spec": "runs/final/versions/V37.pt", "weights_sha256": "..."},
  "builder": {"run_config_sha256": "...", "seed": 1, "settings": {...}, "matchups": "preview"},
  "counts": {"top": {"train": 0, "heldout": 0}, "mutant": {"train": 0}, "legal": {"train": 0, "heldout": 0}},
  "teams": [
    {"id": "16 hex (team.team_id)", "section": "top", "split": "train", "packed": "<Showdown packed team>",
     "forms": ["<universe id>", "x6"], "elo": 1612.4, "weight": 0.00031, "niche": "<form id or null>",
     "tier": "common", "parent": null}
  ]
}
```

Rules, all checked by `pack.check(pack, universe) -> list[str]` (empty = good):
- Every team passes the Reg M-D validator; `packed` is the validator's output.
- `split`: a `top` team is `heldout` when `int(merge_key(team, "six"), 16) % 10 == 0`, except that a form keeps at least 2 `train` teams (the lowest-hash teams are moved
  back). No held-out six appears in any train team, mutants included (a mutant that lands on a held-out six is dropped).
- `mutant` teams come from train `top` teams only, one mutation each (`mutate.mutate`), `parent` = the source id, `elo` null. `legal` teams come from
  `generate.random_team`, `elo` null.
- `weight`: inside each (section, split) the weights sum to 1. For `top`: half the mass by Elo over the global best `top` teams (`2 ** ((elo - best) / 100)`, normalised),
  half spread evenly over the forms, each form's share split evenly over its `coverage` best teams. `mutant` and `legal`: uniform.
- Every universe form appears in at least 2 train `top` teams and 1 held-out team of any section.
- `tier`: `rare` when the team holds a form whose weighted share of the train `top` section is below the median form's, else `common`. Used only for reporting.

CLI: `python -m vespasian.teambuilder pack --run RUN --out DIR [--top N --coverage N --mutants N --legal N --seed S]`. It also copies `universe.json` into DIR.

### 2.3 Odds files

**Spread odds** `buckets.json.gz`: the format of `data/bucket-table.json.gz`, so `engine/src/calc/odds.js` and the calculator read it unchanged: `{"stats_table_sha256":
"pack:<pack sha256>", "method": {...}, "pool": [289 names], "megas": {megaName: baseName}, "rows": {name: [{"members": [...], "weight": w, "rep": spread}]}}`.
- Row of a form = own spreads of that form over train `top` and `mutant` teams, each weighted by `mix share x team weight`, grouped by the existing `buckets.make_buckets`
  (10 to 20 buckets).
- A row with fewer than 10 distinct spreads is topped up with up to 8 generic spreads sharing 1% of the weight (5% until W13) (best attacking stat and Speed maxed with each of the two
  matching natures; HP and best attacking stat maxed; HP and each defence maxed). `method` records the rule and which rows were topped up.
- `megas` maps every Mega form to its listed base form (Tatsugiri's forms each to their own).

**Set odds** `sets.json.gz`:

```json
{"format": "vespasian-set-odds/1", "pack_sha256": "...", "smoothing": 1.0,
 "species": {"<universe id>": {
   "total": 12.5,
   "items": [["sitrusberry", 0.41], ["...", 0.2]],
   "abilities": [["intimidate", 0.93]],
   "moves": [["fakeout", 0.97], ["...", 0.6]],
   "sets": [{"item": "sitrusberry", "ability": "intimidate", "moves": ["a", "b", "c", "d"], "w": 0.22}]}}}
```

- Same teams and weights as the spread odds. `p = mass / (total + smoothing x number of legal options)`, so no listed option reaches 1. An ability is given `p = 1` only
  when the form has one legal ability.
- `sets`: the 8 heaviest whole sets. Lists are sorted by weight, then by id.

CLI: `python -m vespasian.odds build --pack P --out DIR`, `python -m vespasian.odds check --pack P --dir DIR`, `python -m vespasian.odds report --dir DIR --stats
data/stats-table.json.gz --out report.md` (the only place Showdown usage is read: per shared Pokémon, the overlap of the top spreads and of the top items).

### 2.4 Team generator seam (Node)

```js
// engine/src/teamgen/index.js
teamFromSeed(seed, {pool = null, source = null} = {})   // source null: today's generator, byte-identical
// engine/src/teamgen/pack.js (new)
loadSource('pack:<path>', {mix, spreads, buckets}) -> source        // checks the .sha256 files, cached by path
teamFromPack(seed, source) -> {team, source: 'top'|'mutant'|'legal', seed, packId, split,
    mons: [{species, pool, row, spread: 'own'|'species'|'unusual', spreadText, attack, itemFrom: null}], draws}
```

Draw order (fixed, part of the contract): `rng = new Rng(seed)`; `split = seed >>> 31 ? 'heldout' : 'train'`; `u = rng.float()` picks the section by `mix` (held-out has no
mutants: their share goes to `top`); `rng.float()` picks the team by cumulative weight (binary search); then for each Pokémon in sheet order one `rng.float()` picks own,
species or unusual, and that branch draws from a child `Rng(rng.u32())`. The team then goes through the validator as in `build()` today: a rejected spread is redrawn
(counted, at most 50), a rejected team is redrawn whole (counted). Nothing is changed silently.

Python: `play.teams_for_seeds(seeds, pool=None)` keeps its signature; a `pool` string starting `pack:` is passed to `engine/src/harness/teamseeds.js --source`, with
`--settings <settings file>` for the mix. The JSON line gains `meta: {seed: {section, split, tier, packId}}`. `engine/tools/teams5.js stream` gets the same `--source`.

### 2.5 Belief (Node, new folder `engine/src/belief/`)

```js
loadSetOdds(file) -> odds                               // checks the .sha256, cached
believe(odds, speciesId, shown, {teamShown = [], wasActive = false, gasSeen = false}) -> belief
//   shown  = {item: id | '' (shown to hold none) | null, ability: id | null, moves: [id]}   from the view only
//   belief = {item, itemP, ability, abilityP, moves: [{id, p}], set: index | -1}
//            itemP / abilityP / p are 1 for shown details
believeInput(input, viewer, beliefs) -> input           // the calculator input with the opponent's hidden
//            details filled in: sheetItem, item, sheetAbility, ability, baseAbility, moves, canMega
```

Rules of `believe`, in order:
1. Candidates = the species' `sets` that contain every shown detail. If any: the heaviest; each guessed detail's probability = weight of candidates having it / weight of
   all candidates.
2. Else: shown details, then the heaviest listed item, ability and moves not yet used, with their listed `p`.
   (Changed twice, see `verification/v2/w6.md` and `w13.md`: a set that is not listed is always one of the cases, and its details have the chance that the lists hold
   beyond the listed sets.)
3. Item Clause: an item shown on a teammate (`teamShown`) is never believed; two teammates never share a believed item (the later sheet entry takes its next option).
4. An ability that always announces itself on entry (list `ANNOUNCED`, each entry proved by a scripted test) is dropped for a Pokémon that has been on the field without
   that line, unless Neutralizing Gas was seen.
5. A species with no row: item '' with `p` 0, first legal ability with `p` 1 / number of legal abilities, moves [].
6. Every guessed probability is clamped to [0.01, 0.99]. The function reads nothing but its arguments.

`BotPlayer` (`engine/src/bot/pipeline.js`) gains the option `beliefs: {odds}`. With it and `rules: 'closed'`: `ProtocolState.input()` output passes through `believeInput`;
`obs4.opp[k].belief` is set to the belief (shown details left out of it); when a Pokémon's belief changes, `ProtocolNarrowing.reset(sheetIndex)` puts its buckets back to
the prior. Without the option nothing changes (the bot's present closed behaviour and tests stay).

### 2.6 Observation and encoder (schema version 2)

- `obs4.opp[k].belief = {item, itemP, ability, abilityP, moves: [{id, p}]} | undefined`. Present only in closed games with beliefs.
- Encoder, when `belief` is present: token `item`, `item_vec` and the Mega columns come from the believed item and `item_known = itemP`; the same for ability; unrevealed
  move slots hold the believed moves with `move_known = p` (shown moves first, then by `p`). Fact rows: none left out; `fact.move_known` = the move's confidence;
  `fact.known` = the minimum of the confidences of the item and ability of every opponent Pokémon in the row or on the field, and of the move. Values are written whenever
  `known > 0`.
- Schema: the five marker fields change `kind` from `flag` to `num` with range [0, 1]; `SCHEMA_VERSION = 2`; `schema.json` regenerated. No column added, removed or moved.
  The wire format version stays 1.
- `vespasian/encoder/schema.py`: `OPEN_COMPATIBLE = {"phase4-schema1:<12 hex of V1's schema sha256>:wire1"}`. `versions.load_version` accepts a stored stamp that equals
  this build's or is in `OPEN_COMPATIBLE`; the returned model has `model.open_only = True` in the second case. Every other stamp is refused as today (check 6.4c).
- Python encoder (`vespasian/encoder/`) is the answer key; the Rust encoder (`encoder/core/src/enc.rs`) must equal it byte for byte (check 4.28 extended).

### 2.7 Worker, bridge and league seams

Worker config (`engine/src/worker.js`), all optional:
```json
"profiles": {"md-v1": {"buckets": "data/bucket-table.json.gz", "sets": null, "closed": "neutral"},
             "md-v2": {"buckets": "...", "sets": "...", "closed": "believed"}},
"defaultProfile": "md-v2"
```
Game frame (match mode), all optional: `"rules": "open" | "closed"` (exists, `worker.js:554`), `"inputs": {"p1": "<profile>", "p2": "<profile>"}`. Behaviour:
- No `profiles`: today's behaviour, byte-identical.
- Open game: today's path, each seat's facts and narrowing with its own profile's bucket view.
- Closed game, seat profile `believed`: that seat is served by a `BotPlayer` fed the seat's view lines (the opponent's `|showteam|` line removed before it is fed) and its
  requests. Closed and `neutral`: today's path.

Calculator JavaScript (`engine/src/calc/`): `odds.loadTables([{name, file}]) -> {name: view}`. One file: the plain table. Several: one combined text whose rows are named
`<name>/<row>`, loaded into the calculator once; each view has `prefix`, its own `pool`, `megas` and `rows`, and shares `text`. `rowOf` returns the prefixed row name;
`attach` keys on the shared text, so switching views never reloads. `FactSession.startGame(game, {tables: {p1, p2}})` and `InGameNarrowing(game, {calc, tables})` take a
table per viewer; one table given means both.

Bridge (`vespasian/bridge/server.py`): `BridgeServer(..., profiles=None, default_profile=None)` passes them to the workers. League:

```python
play.play_games(a, b, schedule, *, ..., pool=None, rules="open", inputs=None)
#   rules: "open" | "closed" | a function (game dict) -> "open" | "closed";  inputs: {"A": profile, "B": profile}
#   a model with open_only=True in a closed game raises ValueError before any game starts
mix_rules.training_rules(run_seed, game_no, closed_share) -> "open" | "closed"
#   closed iff int.from_bytes(sha256(f"vespasian/v2/sheets|{run_seed}|{game_no}")[:4], "big") / 2**32 < closed_share
mix_rules.schedule_rules(game, closed_share) -> "open" | "closed"
#   by the game's pair number k: closed iff floor((k // 2 + 1) * share) > floor((k // 2) * share)
#   (both games of a pair share the rule; each rule gets both seatings; share 0.5 gives exact halves)
gate.judge_slices(results, floor) -> {"open": {"games", "score", "rate", "pass"}, "closed": {...}}
benchmark.run(model_path, opponent_path, settings, opponent_settings, *, seed, out) -> dict   # section 2.8
```

`Trainer5(..., sheets={"closed_share": 0.5}, profile=None)` and `LoopConfig(..., closed_share=0.0, slice_floor=None, profile=None, start_from=None)`. Defaults reproduce V1.
Promotion in V2: the existing rule (at least 55% against the best over the check, then never below 45% against the chosen older versions) and also each sheet slice of the
game against the best at or above its floor. Yardstick and rating records gain per-slice rates (open, closed, common, rare); the totals and their rules do not change.

`start_from`: a version file. The run's V0 is that file's weights instead of fresh ones; the optimiser starts fresh. `null` for V2.

### 2.8 Benchmark match

`python -m vespasian.league.benchmark --model A.pt --settings models/md-v2.json --opponent B.pt --opponent-settings models/md-v1.json --seed S --out DIR [--pairs 500]`

- Schedule: `schedule.schedule(S, "final", 0, pairs)`: 500 team-swapped pairs, seeds with bit 31 set.
- Teams: the benchmark block's `teams` ("full" = V1's generator and 100-Pokémon pool). Rules: its `sheets`.
- Inputs: seat A uses A's profile, seat B uses B's. Both sample trimmed. Names never hidden.
- Result file `benchmark.json`: score, games, rate as an exact fraction, pass = rate >= `min_rate` (550 of 1,000 passes, 549.5 fails, as `gate.py` compares), tainted and
  replayed games, both weights sha256, both settings sha256, the schedule fingerprint, per-seat profile names, the commit.
- A second, report-only match in the same command with `--also pack`: the opponent's inputs unchanged, teams from A's pack held-out split, half the pairs open and half
  closed when the opponent is not open-only (else all open).

## 3. Work packages

Tests live in `tests/v2/` (pytest) and `engine/test/v2_*.test.js` (node --test). "PY" below is the scratch environment's Python (see W0). Every package ends by running its
own tests plus the regression command `PY -m pytest tests -q` and `node --test engine/test/`, and comparing the failing test names with
`docs/verification/v2/baseline-failing.txt`: the same names, none added (`tools/v2/regress.sh`, written by W0, does this). No two packages in the same wave own the same
file. A package may read any file.

### Wave 0 (one builder, first)

**W0. Baseline, dev switch, frozen V1 fixture.** Owns: `docs/verification/v2/baseline.md`, `docs/verification/v2/baseline-failing.txt`, `tools/v2/cloud_env.sh`,
`tools/v2/regress.sh`, `vespasian/league/model_api.py` (only `facts_option`), `vespasian/selfplay/run5.py` (only its facts option), `vespasian/ops/run.py` (only the
refusal), `tests/v2/__init__.py`, `tests/v2/fixtures/v1-open-blocks.json.gz`, `tests/v2/make_v1_fixture.py`, `tests/v2/test_w0.py`.
- Environment: Python 3.15 cannot be installed here, so `tools/v2/cloud_env.sh` makes a scratch venv outside the repo (Python 3.13, CPU torch, numpy, pytest), runs `pnpm
  install`, `PY -m vespasian.calc.build`, `PY -m vespasian.rsenc.build`.
- Baseline: run the full pytest and node suites once; record every failing or erroring test with its cause (expected: tests that need production loading of the unapproved
  calculator build, MPS, or Python 3.15).
- Dev switch: with `VESPASIAN_CALC_VERIFY=1` the facts option is `{"mode": "verify"}`, and the workers' max-damage bot gets the verify-mode calculator the way
  `engine/src/harness/bot_calc.js` does it. `ops/run.check_settings` refuses a configuration with `dev: false` while the variable is set.
- Fixture, made BEFORE anyone edits the encoder: 5,000 open-sheet decisions with more than one option from fixed seeds (`engine/tools/positions4.js` or
  `encoder_identity.js`, facts on, V1's bucket table), stored as `{seed info, positions: [sha256 of the block's bytes after the header]}`. Tests first: the switch is
  refused for a real configuration; without the variable the option is what it was; the fixture script gives the same file twice.
- Done when: `PY -m pytest tests/v2/test_w0.py -q` passes; baseline files committed; fixture has 5,000 entries.

### Wave 1 (three builders in parallel)

**W1. Engine fixes and the legal-teams soak.** Owns: `engine/src/tracker.js`, `engine/src/obs4/history.js`, `engine/src/bot/protocol_state.js`, `vespasian/v2/__init__.py`,
`vespasian/v2/soak.py`, `vespasian/v2/standin.py`, `engine/test/v2_tracker.test.js`, `tests/v2/test_soak.py`, `tests/v2/test_universe_dictionary.py`.
- Reflect Type: `tracker.js:385` takes the `[from] move: Reflect Type` text for a type list. Showdown sends `-start|POKEMON|typechange|[from] move: Reflect Type|[of]
  TARGET` with no types; the user takes the target's current types. Fix it there and wherever `history.js` and `protocol_state.js` read the same line.
- Reflect turn count: `history: own_reflect_turns_left has no known/unknown marker but is unknown`, about 1 game in 6,000 (`docs/team-builder-decisions.md:51`). Reproduce
  with the soak, trace, fix, keep the replay as a test.
- `standin.py`: `make(path, seed, config="tiny")` writes a version file with random weights (stand-in judge, V1 and V2). `soak.py`: `run(games, seed, rules,
  team_source="legal")` plays random legal teams (the builder's `generate.random_team`, validated) with a stand-in model on both sides and reports finished, crashed and
  causes.
- Tests first: a scripted Reflect Type game (Latias) encodes and the user's types equal the target's; the Reflect replay; every universe species, move, item and ability has
  its own dictionary ID (not 1).
- Done when: `node --test engine/test/v2_tracker.test.js` passes; `PY -m vespasian.v2.soak --games 6000 --rules open --seed 1` finishes 6,000 of 6,000 with 0 unplayable
  games (if any other cause appears: fix it or stop and report it with its replay; never skip it); team builder check C13 now reads PASS (`PY -m vespasian.teambuilder
  verify --only C13 --fast`).

**W2. Model settings.** Owns: `vespasian/models/__init__.py`, `vespasian/models/__main__.py`, `models/md-v1.json`, `models/md-v2.json`, `vespasian/ops/runcfg.py`,
`vespasian/ops/launch.py`, `tests/v2/test_models.py`.
- Section 2.1. `launch --model models/md-v2.json` renders, then goes on as `--config` does today.
- Tests first: `render(load("models/md-v1.json"), run_seed=8695908059507238781, k_updates=196)` with the build hashes of the committed file equals
  `config/final-run-config.json`'s `config` exactly, and its `config_hash` equals `config/final-run-config.hash.json`; a missing or wrong sha256 is refused for a real
  render and allowed with `dev=True`; shares that do not sum to 1, an unknown key, `closed_share` outside [0, 1] are each refused naming the key; `validate` accepts a
  configuration with and without `settings`; changing any settings value changes the hash.
- Done when: `PY -m pytest tests/v2/test_models.py tests/phase7 tests/phase9 -q` passes (baseline failures aside).

**W3. Team builder niches and the pack.** Owns: `vespasian/teambuilder/evolve.py`, `mutate.py`, `generate.py`, `__main__.py`, `pack.py` (new), `thresholds.py`,
`tests/teambuilder/test_niches.py`, `tests/v2/test_pack.py`, `tests/v2/fixtures/tiny-pack/`.
- Section 1.2: `Settings.niche_keep`, `Settings.niche_children`; `mutate(..., lock=None)` never replaces the locked species; `random_team(..., must_include=None)`; CLI
  `--niche-keep`, `--niche-children`.
- Section 2.2: `pack.build(run, universe, validate, *, top, coverage, mutants, legal, heldout_share, seed)`, `pack.check`, `pack.write`, `pack.load`, the `pack` subcommand.
- Also writes `tests/v2/fixtures/tiny-pack/` (a real, validated pack of about 60 top, 60 mutant, 40 legal teams from the synthetic judge on the real universe) for W4, W5
  and W6.
- Tests first: with both niche settings 0 a seeded search gives byte-identical generation files to today's (use check C7's hashes); with `niche_keep = 2` on the synthetic
  universe every species has at least 2 survivors after 5 generations and the global top is unchanged as a set; a locked child always holds the locked species (1,000
  draws); `pack.check` catches each planted fault (an invalid team, a held-out six in train, weights not summing to 1, a form with no train team, a mutant of a held-out
  team); the pack is byte-identical on a second build.
- Done when: `PY -m pytest tests/teambuilder tests/v2/test_pack.py -q` passes and `PY -m vespasian.teambuilder verify --fast` shows no check worse than the baseline.

### Wave 2 (three builders in parallel; needs wave 1 merged)

**W4. Pack team generator.** Owns: `engine/src/teamgen/index.js`, `engine/src/teamgen/pack.js` (new), `engine/src/harness/teamseeds.js`, `engine/tools/teams5.js`,
`vespasian/teams5.py`, `vespasian/league/teamsupply.py`, `engine/test/v2_teamgen.test.js`, `tests/v2/test_teamsource.py`. (It does not edit `play.py`; W9 passes the source
string through.)
- Section 2.4, on the tiny pack and its odds (until W5 lands, a hand-made bucket file in the test fixture).
- Tests first: source null gives the same teams as before for 2,000 seeds (compare with a list made before the change); the same seed gives the same team in two processes;
  bit 31 clear never gives a held-out team and set never a train team (20,000 seeds each); over 50,000 train seeds the section shares are within 0.01 of the mix, each
  team's draw frequency within 5 standard errors of its weight, and the spread kinds within 0.01 of 0.7 / 0.2 / 0.1; every team passes the validator; redraw counters are
  reported.
- Done when: `node --test engine/test/v2_teamgen.test.js` and `PY -m pytest tests/v2/test_teamsource.py -q` pass.

**W5. Odds from the pack.** Owns: `vespasian/odds/__init__.py`, `spreads.py`, `sets.py`, `report.py`, `__main__.py` (all new), `tests/v2/test_odds.py`.
- Section 2.3. Reuses `vespasian.calc.buckets.make_buckets` (do not edit that file).
- Tests first: every form has a row with 10 to 20 buckets (or all its spreads when the top-up cannot reach 10) whose weights sum to 1 within 1e-6 and whose rep is a member;
  `megas` covers every Mega form in the pinned dex; the calculator loads the file (`calc.loadBuckets`) and `odds.rowOf` finds a row for every universe form and every Mega;
  set-odds probabilities are in (0, 1], lists sorted, no option at 1 except a single legal ability; a planted pack whose teams all give one species one item yields `p < 1`
  for it; both files are byte-identical on a second build; calibration: over 50,000 generator draws (after W4 merges; until then from the pack's weights directly) the share
  of `own` and `species` spreads of each of the 30 most drawn forms that falls in each bucket is within 0.02 of the bucket's weight.
- Done when: `PY -m pytest tests/v2/test_odds.py -q` passes and `PY -m vespasian.odds report` writes a report for the tiny pack.

**W6. Belief and the closed path.** Owns: `engine/src/belief/index.js`, `engine/src/belief/announced.js` (new), `engine/src/bot/pipeline.js`,
`engine/src/bot/protocol_state.js`, `engine/src/bot/protocol_narrowing.js`, `engine/src/harness/leak.js`, `engine/src/harness/closed_soak.js` (new),
`engine/test/v2_belief.test.js`, `engine/test/v2_closed_path.test.js`.
- Section 2.5. Needs only the set-odds format (a hand-made fixture until W5 lands).
- Tests first:
  - `believe`: each rule of 2.5 by example; determinism; never returns a shown detail changed; Item Clause.
  - Each `ANNOUNCED` ability: a scripted switch-in shows a line naming it.
  - Leak, by construction: a `BotPlayer` in closed mode is fed a view in which the opponent's `|showteam|` line was replaced by a different legal sheet; its blocks are
    identical.
  - Leak, by pairs: 2,000 pairs of closed games that differ in exactly one unrevealed opponent detail (500 each: item, ability, one move, spread), same battle seed; every
    block of the viewer is byte-identical up to the first view line that differs (0 differing blocks). Negative control: with the true sheet planted into the stand-in, the
    harness reports differences.
  - Reveal: after a line shows an item, the next decision's belief and calculator input hold it with confidence 1, and that Pokémon's buckets are back at the prior if the
    belief changed.
  - Narrowing: over 500 closed games, for observations where the belief of every opponent Pokémon on the field equalled the truth, the true spread's bucket is never ruled
    out (0 cases).
  - Old behaviour: without `beliefs` every existing `engine/test/bot_*.test.js` passes unchanged.
- Done when: both test files pass, and `node engine/src/harness/closed_soak.js --games 2000 --seed 1` (random legal teams, both seats through the closed path, random legal
  choices) ends with 0 crashes and prints decisions per second for the closed path and for the open path on the same seeds; the closed figure is at least 0.8 of the open
  one. If it is lower, profile and speed up the JavaScript in `engine/src/bot/`; do not touch `calc/`.

### Wave 3 (two builders in parallel; needs wave 2 merged)

**W7. Encoder schema version 2.** Owns: `vespasian/encoder/*.py`, `vespasian/encoder/schema.json`, `encoder/core/src/*`, `encoder/node/src/*`, `encoder/fixtures/*`,
`engine/src/encoder4/index.js`, `engine/tools/encoder_identity.js`, `vespasian/rsenc/*`, `vespasian/league/versions.py`, `vespasian/league/model_api.py`,
`vespasian/model5/net.py` (only if a range constant needs it), `tests/v2/test_schema2.py`, `tests/v2/test_open_identity.py`.
- Section 2.6.
- Tests first:
  - Open identity: the 5,000 fixture positions of W0, encoded by the new Python encoder and the new Rust encoder, give the fixture's hashes (0 of 5,000 differ).
  - Old closed mode: an observation without `belief` encodes as before (the existing 4.14 and 4.15 tests pass unchanged).
  - Believed mode by example: a guessed item fills `item`, `item_vec`, the Mega columns and `item_known = itemP`; a guessed move slot; a fact row's `known` is the stated
    minimum; no row is left out.
  - Leak at encoder level: two observations that differ only in details outside the view encode identically (reuse W6's pairs through the encoder, 0 differ).
  - Rust equals Python: at least 20,000 decisions with coverage open at least 8,000, closed believed at least 8,000, old closed at least 2,000: 0 differing bytes, 0
    one-sided refusals.
  - Versions: a version file stamped with V1's schema loads with `open_only = True`; a stamp of "999" is still refused (6.4c unchanged); the golden fixture
    (`vespasian/league/golden.py`) still loads and plays its game with the same result; the parameter count of the standard model is unchanged (5,014,343).
- Done when: `PY -m pytest tests/v2/test_schema2.py tests/v2/test_open_identity.py tests/phase4 tests/phase6 -q` and `cargo test` in `encoder/` pass (baseline failures
  aside). The encoder build hash changes; record the new one.

**W8. Worker and bridge: profiles, per-seat tables, the closed path in games.** Owns: `engine/src/worker.js`, `engine/src/calc/odds.js`, `session.js`, `ingame.js`,
`narrow.js`, `index.js`, `engine/src/bots/maxdamage.js` (only if the verify-mode hand-over of W0 needs a seam), `vespasian/bridge/server.py`,
`vespasian/bridge/protocol.py`, `engine/test/v2_worker_profiles.test.js`, `tests/v2/test_bridge_profiles.py`.
- Section 2.7, Node side. Uses W6's `BotPlayer` and W7's observation key as given.
- Tests first:
  - No profiles: a seeded match-mode run of 20 games gives byte-identical frames to before the change (record the frame hashes first).
  - Combined table: for 500 open positions, facts text computed with the combined table and the V1 view equals the text computed with the plain V1 table (0 differ); the
    same for the second profile; switching views 10,000 times never calls `calc.loadBuckets` again.
  - Per-seat inputs: in a game with `inputs {p1: md-v1, p2: tiny}` each seat's facts equal those of a game where both seats use that seat's profile, decision by decision,
    while the games' choices are the same.
  - Closed game through the worker: blocks equal `BotPlayer`'s own on the same lines; the opponent's `|showteam|` line never reaches it (planted canary item never appears
    in any frame); a closed game for a `neutral` profile takes the old path.
  - 200 mixed games (half closed) from the tiny pack end with 0 crashes, 0 fact errors, 0 encode errors.
- Done when: both test files pass, plus `node --test engine/test/` and `PY -m pytest tests/phase1 tests/phase4 tests/phase5 -q` (baseline failures aside).

### Wave 4 (two builders in parallel; needs wave 3 merged)

**W9. League: sheet mix, team source, slices, start_from.** Owns: `vespasian/league/play.py`, `trainer5.py`, `loop.py`, `gate.py`, `mix_rules.py` (new), `summary.py`,
`report.py`, `vespasian/ops/run.py`, `vespasian/ops/status.py`, `vespasian/selfplay/actor.py` (only if a game's rules must be carried to the record),
`tests/v2/test_league_mix.py`.
- Section 2.7, Python side. `run.py` reads the `settings` block: profile, closed share, slice floors, start_from, and passes `pool_of(cfg)` on as the team source.
- Tests first: `training_rules` over 100,000 game numbers is within 0.005 of the share and shows no pattern with the 1-in-5 past-version games (the closed share among them
  within 0.01); `schedule_rules` gives exact halves at 0.5 and the same rule to both games of a pair; `judge_slices` on made-up results (pass, fail by the open floor, fail
  by the closed floor, exact boundary); a configuration without `settings` gives exactly today's game specs (compare the spec dicts of 50 games); an open-only model in a
  closed game is refused before any game starts; `start_from` makes V0's weights sha256 equal the file's; a 2-update dev run on the tiny pack with closed share 0.5 counts
  both open and closed training games, finite losses, and one gate check whose record has both slices.
- Done when: `PY -m pytest tests/v2/test_league_mix.py tests/phase6 tests/phase7 -q` passes (baseline aside).

**W10. Benchmark and export.** Owns: `vespasian/league/benchmark.py` (new), `vespasian/league/export.py`, `vespasian/bot/models.py`, `vespasian/bot/brain.py`,
`engine/src/bot/client.js`, `tests/v2/test_benchmark.py`, `tests/phase10/test_export10.py`.
- Section 2.8, written against the `play_games` signature of 2.7 (a stub player in unit tests).
- Export: the model file's metadata gains `input_profile` (name and the sha256 of its bucket and set-odds files) and `settings_sha256`; loading for play checks the files
  are present and match. The Showdown bot passes `beliefs` to its `BotPlayer` in closed games when the loaded model's profile is `believed`, and loads that model's bucket
  table.
- Tests first: 550 of 1,000 passes and 549.5 fails; the result names both profiles and both weights; a tainted or missing game makes the verdict "not valid", never a pass;
  a model file without the new metadata (V1's) still loads as profile `md-v1`; a model whose odds file is missing or changed is refused naming the file.
- Done when: `PY -m pytest tests/v2/test_benchmark.py tests/phase10 -q` passes.

### Wave 5 (one builder, then one Sonnet tester)

**W11. End-to-end smoke, runbook, documents.** Owns: `tools/v2/smoke.sh`, `docs/v2-runbook.md`, `docs/architecture.md`, `docs/decisions.md`, `docs/team-builder.md`,
`docs/verification/v2/report.md`, `tests/v2/test_docs.py`.
- Runs section 4, writes the runbook of section 6 with every command tested on stand-ins, merges every package's decision rows into `docs/decisions.md`, updates the
  architecture page.
- Done when: section 4 passes from a clean checkout, and the whole regression (pytest and node) shows the baseline's failures and no other.

## 4. End-to-end smoke check in the cloud

`tools/v2/smoke.sh`, CPU only, `VESPASIAN_CALC_VERIFY=1`, everything under a scratch folder `$S`. Each step must exit 0 and the script checks the stated facts.

1. `PY -m vespasian.teambuilder universe --out $S/universe.json`: 289 forms.
2. `PY -m vespasian.v2.standin --out $S/judge.pt --seed 1` and `--out $S/v1-standin.pt --seed 2 --schema v1` (a random-weight file stamped as V1's schema, to exercise the
   compatible loading).
3. `PY -m vespasian.teambuilder search --judge $S/judge.pt --judge-pool all --run $S/tb --generations 3 --survivors 60 --children 120 --immigrants 20 --niche-keep 1
   --niche-children 1`.
4. `PY -m vespasian.teambuilder pack --run $S/tb --out $S/pack --top 200 --coverage 1 --mutants 300 --legal 200`: `pack.check` is empty; every form is in a train team.
5. `PY -m vespasian.odds build --pack $S/pack/pack.json.gz --out $S/pack`, then `check` and `report`.
6. `PY -m vespasian.models render models/md-v2.json --dev --paths $S/pack --model tiny --k 2 --gate-pairs 4 --out $S/run/run-config.json`.
7. One gate check of training on that configuration through the existing dev entry point of `vespasian/ops/run.py` (W11 names the exact command): at least 3 learner
   updates, open and closed training games both above 0, finite losses, one gate check recorded with both slices and both yardsticks.
8. `PY -m vespasian.league.export $S/run/iterations/I0.pt $S/export/md-v2-smoke.safetensors`: loads back, metadata holds the profile.
9. `PY -m vespasian.league.benchmark --model $S/run/iterations/I0.pt --settings $S/run/settings.json --opponent $S/v1-standin.pt --opponent-settings models/md-v1.json --pairs
   4 --seed 7 --out $S/bench --also pack`: 8 + 8 games finished, 0 tainted, seat profiles differ, a verdict line is printed (its value is not judged).
10. `PY -m vespasian.v2.soak --games 500 --rules closed --seed 3 --team-source pack:$S/pack/pack.json.gz`: 500 of 500.

Target: under 40 minutes on the 4-core cloud machine. Random weights prove the plumbing only.

## 5. What cannot be verified until V1's weights and the M1 exist

- Whether V1's team-preview win chance can be trusted on the 189 forms it never saw (`calibrate` verdict). If it fails, the builder runs with `--matchups games`, which is
  slower.
- The real pack: team quality, variety, whether every form's niche holds sensible teams, the real file sizes.
- The spread and set odds on real teams, and the comparison report against Showdown usage.
- Judge speed, pack build time, and V2's training speed on the M1 (closed path on Apple hardware, MPS, heat).
- K for V2 (measured as V1's was) and whether V1's PPO values suit the larger pool.
- The benchmark itself, and any real learning.
- Production loading of the calculator: the PR 3 build must be approved on the M1 first.
- Python 3.15 and torch 2.15 behaviour (the cloud uses 3.13).

## 6. Mac runbook outline (W11 writes it in full as `docs/v2-runbook.md`)

Before: V1's run has finished; PRs 1, 2, 3 and this one are merged in order and pulled; the Mac is plugged in.

1. Approve the calculator build (PR 3's steps, `python -m vespasian.verify.phase3_focused`), then `.venv/bin/python -m vespasian.calc.build` and `-m vespasian.rsenc.build`.
2. Pick V1's best version: `JUDGE=runs/final/versions/V<best>.pt`. Export it: `.venv/bin/python -m vespasian.league.export $JUDGE release/md-v1.safetensors`.
3. Team builder checks with V1: `teambuilder verify --only C11,C12,C13,C17 --judge $JUDGE`, then `teambuilder calibrate --judge $JUDGE --out runs/teambuilder/v2-pack
   --shuffle-spread`. Read the verdict for `random`: PASS or WEAK, go on; FAIL, add `--matchups games` to step 4.
4. Trial, then the pack run: `teambuilder search --judge $JUDGE --run runs/teambuilder/v2-trial --generations 5 --niche-keep 3 --niche-children 2`, then the same with
   `--run runs/teambuilder/v2-pack` and 40 generations (`--resume` if it stops).
5. `teambuilder pack --run runs/teambuilder/v2-pack --out data/packs/md-v2`, then `python -m vespasian.odds build --pack data/packs/md-v2/pack.json.gz --out
   data/packs/md-v2`, `odds check`, `odds report`. Read the report. The user looks at 20 sample teams.
6. `python -m vespasian.models stamp models/md-v2.json`; commit the pack, the odds files and the settings.
7. Short checks on the Mac: `python -m vespasian.v2.soak --games 2000 --rules closed --team-source pack:data/packs/md-v2/pack.json.gz`; a 10-minute dev training run from
   the real pack; measure K.
8. `python -m vespasian.ops.launch --model models/md-v2.json --finalize --k <K>`, `--dry-run`, then launch with `--run-dir runs/md-v2`. Restart after a stop: the supervisor
   command, as for V1, with `runs/md-v2`.
9. When V2's run ends: `python -m vespasian.league.benchmark --model runs/md-v2/iterations/I<best>.pt --settings models/md-v2.json --opponent $JUDGE --opponent-settings
   models/md-v1.json --seed <fresh> --out runs/benchmark/md-v2-vs-md-v1 --also pack`. Publish only if `benchmark.json` says pass.

## 7. Risks and open questions for the user

Only what could change his goals. Each has the default the build uses, so nothing waits.

1. **The bar is on V1's home ground.** V2 trains on builder teams with builder spreads; the benchmark uses V1's random-doubles sets, written teams and Showdown-usage
   spreads, which V2 never sees in training. V2 could be the better player and still miss 55% there. Default: keep the bar as decided, and always print the second match on
   V2's held-out pack teams beside it, so a miss can be understood.
2. **One builder run with a niche per form, instead of one run per form** (section 1.2). Default: niches.
3. **V1 judges 189 forms it never trained on.** The pack may favour teams V1 misjudges. Default: go on; the calibrate step decides preview or real games; V3 can rebuild the
   pack with V2 as judge from a settings file.
4. **Odds from the builder are not what people run.** Against humans on Showdown the "likely spread" and "likely item" inputs will be off where people's habits differ from
   the builder's teams. This follows from the decision; the comparison report shows how far apart they are. Default: as decided.
5. **Closed play guesses one set.** A wrong guess gives confident wrong facts until the reveal; the model sees a confidence and should learn to discount, but closed play
   may trail open play. Default: one guess for V2, a small mixture as the first V3 experiment.
6. **A fixed pack is a finite set of teams** (under 30,000 with the defaults). The spread redraw and the per-game shuffle add variety, but V2 sees fewer distinct teams than
   V1 did. Default: these sizes; the held-out gate shows overfitting if it happens (training win rate up, held-out gate flat).
7. **Sheet mix 50/50 and a gate floor of 50% per sheet type.** Default as stated; both are settings.
8. **The pack and odds files (a few MB) are committed to the repository** under `data/packs/md-v2/`, and the odds files also ship with the model, because anyone who runs V2
   needs them. Default: commit.
9. **The closed path reuses the bot's line reader in training.** It has only met V1's sets so far; rare protocol lines from the wider move list can crash a game (as Reflect
   Type did). The soaks in W1, W6 and step 10 are there to find them in the cloud. Default: every crash cause found is fixed or reported, none is skipped.

