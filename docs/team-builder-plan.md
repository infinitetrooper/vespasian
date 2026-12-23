# Regulation M-D team builder: implementation plan

Status: plan only. Nothing here is built yet. Written 2026-12-23 for the engineer who builds it. The engineer has not seen the conversation behind it, so everything needed is in this file.

Branch: `claude/project-thread-tmsxit`. One PR. It is merged only after V1 has finished training and the local checks in section 2.2 pass.

---

## 1. Overview (for the owner)

The team builder is code, not a trained model. The player model is the judge.

1. It makes thousands of random legal Regulation M-D teams. Every legal Pokémon, item, ability, and move can appear. No human teams, no usage lists, and no archetype teams are used.
2. For any two teams, it asks the judge for its win chance at team preview. This takes about 25 milliseconds and plays no game.
3. It turns those win chances into an Elo rating for every team.
4. It keeps the best teams, makes small changes to them, rates the new teams, and repeats.
5. Teams that differ only in stat points or nature count as one team. Only the best of them stays. A different item, move, ability, or Pokémon is a different team. Tighter merging is a setting for later.
6. At the end it takes the top 100 and plays real games between them with the judge playing both sides.
7. It then runs thousands of simulated tournaments shaped like the 2026 World Championships. This shows which teams reach the top cut, which teams win, and each team's worst matchup.
8. It writes a report and the 100 teams in Showdown export format.

The judge is named by a file path. V1 is used first. When V2 exists, the same commands run with V2's path. No code changes.

Three things to know before you read the results:

- **The preview win chance is unproven.** A command measures it against real games and gives a clear pass, weak, or fail. If it fails, the builder ranks by real games only. That is slower, but it still works.
- **V1 trained on 100 Pokémon.** Every team in the results shows how many of its Pokémon V1 never trained on. A filter can limit the search to V1's 100. It is off by default, as you asked.
- **Loose merging may give a top 100 that is mostly one six.** In a rehearsal on a made-up judge, the top 100 shrank to between one and ten different sets of six Pokémon. The report shows how varied your real top 100 is, so you can decide whether to tighten. See question 1 in section 9.

Nothing in the existing engine, calculator, encoder, or lock files changes. The live training run is not touched.

---

## 2. Verification first

House rule: define the check, write the test, then write the code. Every pass mark below lives in one file, `vespasian/teambuilder/thresholds.py`, as `THRESHOLDS = {"C1": {...}, ...}`. Tests and the `verify` command read marks from there, never from literals.

`python -m vespasian.teambuilder verify` runs every cloud check and writes `runs/teambuilder/verify.json` as `[{"id", "pass", "measured", "threshold"}]`. It exits 0 only if all pass. `--list`, `--only a,b`, and `--fast` (small counts, a smoke test, never a formal result) work as in `vespasian/verify`.

### 2.1 Cloud now (no trained model needed)

"Golden" is `tests/phase6/fixtures/golden-version.pt`: version 0, width 32, 1 layer, 219,268 parameters, random weights. "Fresh" is `model_api.build(model_api.standard_config(), seed)`: the full-size 5.0M model with random weights. Both run the real model code. Neither can judge teams, so search quality is proven on the synthetic judge (section 4.8).

| Id | What it proves | How it is run | Pass mark |
|---|---|---|---|
| C1 | The legal list is complete and stable | `node engine/src/teambuilder/legality.js` twice | Same sha256 both times. Battle forms between 280 and 295. All 100 entries of the stats table's `pool` present. The 24 newcomers listed in 3.3 present. 178 items, of which 85 are Mega Stones. Every species, move, item, and ability id is a live dictionary entry |
| C2 | Random teams are legal and cover everything | 10,000 random teams, seed fixed, through Showdown's validator for `gen9championsvgc2026regmd` | 100% valid after redraws. Redraw rate at most 1%. Every battle form appears at least 50 times (expected about 200). Every non-stone item appears at least once |
| C3 | Each mutation makes only its own small change | 10,000 children, at least 1,000 per operator | 100% valid after redraws. For each operator, the child differs from the parent only in the fields that operator may change (0 violations). A stats mutation never changes the stats-level key |
| C4 | Exports are real Showdown teams | 1,000 teams: export text, `Teams.import`, validate, pack, compare | 1,000 of 1,000 validate and match the original canonical team |
| C5 | Team identity and merge keys are right | Property tests on 2,000 teams | Team id unchanged by team order and move order (0 failures). Teams differing only in nature or stat points share the `stats` key and differ in id. One changed item changes the `stats` key and keeps the `items` key. One changed Pokémon changes every key |
| C6 | The Elo fit recovers known strengths | 200 teams with known strengths | Full round robin of exact probabilities: largest error at most 5 Elo after centring. Sparse (16 opponents each), exact probabilities: at most 10 Elo. Sparse, 8 sampled games per pairing: Spearman at least 0.90. Same input twice: bit-identical output |
| C7 | The search finds a known best team | Synthetic judge, small universe (24 species), 3 seeds, 200 survivors, 600 children, 30 generations | Best team's true strength reaches at least 80% of the gap from the random-team mean to the exact optimum's upper bound, on all 3 seeds (the prototype measured 89% to 91%) |
| C8 | The search works at real scale and with a noisy judge | Synthetic judge, 295 species, 60 moves each, logit noise SD 1.0, 500 survivors, 1,500 children, 10 generations | The mean true strength of the top 100 exceeds the best of 20,000 random teams (the prototype reached this by generation 5). The "new top against old top" measure (4.6) is above 0.60 at generation 5 |
| C9 | Merging does what was decided, and variety is reported correctly | The C7 run's finalists at each `--dedup` level, plus a hand-built fixture of 12 teams | 0 pairs of finalists share a key at the chosen level. The variety numbers for the fixture equal the hand-computed ones exactly |
| C10 | Runs are reproducible and resumable | Synthetic judge, tiny run, three ways: once, again, and killed after generation 2 then resumed | All population, rating, and finalist files have identical sha256 across the three |
| C11 | The preview estimate is wired correctly to the real model | Golden and fresh judges, 200 pairs of teams, at least half holding Pokémon outside V1's 100, and one team of 6 newcomers | 0 errors. Every value finite and in [0, 1]. A's block is byte-identical when only B's spread changes. A's block is identical whether A sits as p1 or p2, and for two different battle seeds. p(A,B) + p(B,A) = 1 within 1e-6. The value equals a direct `model_api.forward` on the same block within 1e-6 |
| C12 | The judge sees at preview exactly what it sees when it plays | 20 real games through the bridge with a wrapping batch policy that records each side's preview block; the service builds the same 40 blocks from the same packed teams and battle seed | 40 of 40 blocks byte-identical |
| C13 | Real games run on any legal team | 200 games, golden judge on both sides, teams as in C11 | 200 finish with reason `win`, `tie`, or `turncap`. `teams_ok` true for all. 0 tainted games. 0 discarded games. One-pass share 1.0 |
| C14 | The calibration verdict means what it says | Synthetic judge: estimates equal to truth plus logit noise SD 0.3, then estimates shuffled across pairs. Then one end-to-end run with the golden judge | First reads PASS. Second reads FAIL. The golden run finishes and writes `calibration.json` and `calibration.md` (its verdict is not judged) |
| C15 | The tournament simulator is right | Known-answer cases, section 5.6 | Every case in 5.6 within its mark |
| C16 | The whole pipeline runs end to end on real model code | `all` with the golden judge and tiny settings: 60 teams, 3 generations, 20 finalists, top 10, 2 games per pair, 200 tournaments, field 32 | Finishes in under 20 minutes on the cloud machine. Every output file in section 6 exists. All 10 exported teams pass C4's round trip. The report has every section |
| C17 | Speed is as planned | Preview pipeline with the fresh judge for 3 minutes; 200 real games with the fresh judge | At least 60 pairs per second and at least 3 games per second on the 4-core cloud machine. Measured values go into `verify.json` and the PR text |
| C18 | Nothing existing changed | `git diff --name-status <merge-base>..HEAD`; calculator and encoder build hashes before and after; the existing `pytest` and `node --test engine/test` suites | Only added files, all under the paths in 3.2. Both build hashes unchanged. No existing test that passed before now fails |
| C19 | The untrained-Pokémon flags and the pool filter are right | 500 random teams, default settings and `--pool judge` | Each team's `outside_judge_pool` count equals an independent count through `engine/src/teamgen/spreads.js` `poolEntry` (500 of 500). With `--pool judge` the count is 0 for all 500 |
| C20 | The judge is swappable with no code change | The same tiny `search` command with `--judge golden`, `--judge fresh:1`, `--judge synthetic:1`, and `--judge <path to a version file saved in the test>` | All four finish. `config.json` records the judge spec and, for model judges, the weights sha256 and stored meta |

### 2.2 Local, after V1 (on the M1)

Run only when the training run is finished or the owner has stopped it. These commands start 8 engine workers and use the GPU.

| Id | What it proves | How it is run | Pass mark or reading |
|---|---|---|---|
| L1 | V1 loads and the M1 is fast enough | `verify --only C11,C12,C13,C17 --judge <V1 path>` | C11 to C13 pass with V1. Speeds recorded; the plan's time estimates are rewritten from them |
| L2 | **The preview estimate can be trusted** | `calibrate --judge <V1 path>` (section 4.9), strata `random`, `pool`, and later `finalists` | Verdict per stratum: PASS, WEAK, or FAIL, by the marks in 4.9. The search uses preview only on PASS or WEAK |
| L3 | How much the estimate moves with team order | `calibrate --shuffle-spread`: 200 pairs, 8 shuffles each | Median SD at most 0.02: use 1 shuffle in the search. Up to 0.05: use 2. Above: use 4 |
| L4 | A short real search behaves | `search` with 5 generations | Finishes. "New top against old top" above 0.55 at generation 5. No crash, no invalid team |
| L5 | The search did not just fool the judge | After the full run: preview Elo against real-game Elo over the final 100 | Spearman at least 0.50. Mean optimism of the top 10 (preview estimate minus real score against the field) at most 0.05. A miss means: trust the real-game ranking, and say so at the top of the report |
| L6 | The teams load in a real client | The owner pastes one exported team into the local Showdown teambuilder | It validates for `[Gen 9 Champions] VGC 2026 Reg M-D` |
| L7 | Seats are fair | p1's score rate over all real games of the run | Between 0.47 and 0.53 |

Merge gate: every C check passes in the cloud, and L1, L2 (PASS or WEAK), L4, and L6 pass locally.

---

## 3. Architecture

### 3.1 Data flow

```
legality.js ──> universe.json ──> generate.py / mutate.py ──> teams (canonical JSON)
                                                              │
                              service.js (N Node processes) <─┤ validate, pack, export
                                   │ preview wire blocks      │
                                   v                          │
     judge.py (model forward at preview) ──> matchups.py ──> elo.py ──> evolve.py (select, mutate, repeat)
                                                                              │
                                              finalists.py (round robin, final Elo, top 100)
                                                                              │
                         games.py (real games on the engine) ──> real matrix ─┤
                                                                              v
                                                     tournament.py ──> report.py ──> report + teams
```

### 3.2 Files (all new)

No existing file is edited. `docs/decisions.md` is not edited either, because two other branches are open on it; this plan's decisions go in the new `docs/team-builder-decisions.md` and the owner can fold them in at merge.

```
vespasian/teambuilder/
  __init__.py
  __main__.py        the CLI (3.6)
  thresholds.py      every pass mark
  universe.py        load the legal list; SyntheticUniverse for tests
  team.py            canonical team, ids, merge keys
  generate.py        random legal teams
  mutate.py          the mutation operators
  nodeproc.py        a pool of long-lived service.js processes
  judge.py           load_judge(spec); ModelJudge; SyntheticJudge
  matchups.py        PreviewMatchups, GameMatchups, the pair cache
  games.py           real games between packed teams
  elo.py             Bradley-Terry fit on the Elo scale; Spearman
  evolve.py          the evolution loop and the run folder
  finalists.py       final round robin, final Elo, final cut
  calibrate.py       preview against real games
  tournament.py      the Worlds-shaped simulator
  report.py          report, variety numbers, team exports
  verify.py          the C checks
engine/src/teambuilder/
  legality.js        writes universe.json
  service.js         validate / preview / export over stdin and stdout
tests/teambuilder/
  test_team.py test_generate.py test_mutate.py test_elo.py test_search_synthetic.py
  test_tournament.py test_calibrate.py test_report.py test_judge.py        (pure Python, always run, under 60 s in total)
  test_node_service.py test_preview.py test_games.py test_end_to_end.py    (need Node and the add-ons; skipped unless VESPASIAN_TB_ENGINE=1)
  node/legality.test.js node/service.test.js                               (run with: node --test tests/teambuilder/node)
docs/team-builder.md             how to run it, in plain English
docs/team-builder-decisions.md   the defaults this plan fixed, one row each
```

Why these places are safe (checked by reading and by running):

- The calculator and encoder build hashes cover only `calc/` and `encoder/` (`engine/src/calc/buildhash.js`, `engine/src/encoder4/buildhash.js`). New files under `engine/src/teambuilder/` do not change them.
- `pyproject.toml` collects `tests/`, so the pure-Python tests join the M1's fast suite. That is why they must stay under 60 seconds and why engine tests are behind `VESPASIAN_TB_ENGINE=1`. `verify` sets that variable itself.
- No new Python or Node dependency. Only `numpy` and `torch`. No scipy. Code must run on Python 3.13 (cloud) and 3.15 (M1): start every module with `from __future__ import annotations` and use no syntax newer than 3.12.
- Cloud setup, already done once in this workspace: `python -m vespasian.calc.build` and `python -m vespasian.rsenc.build` (run cargo without `--offline` if the encoder build has no crate cache). Both write only under ignored `target/` folders. Use `/home/user/scratch/venv/bin/python` (3.13, CPU torch).

Existing code that is imported and never changed:

| Need | Existing code |
|---|---|
| Load a judge from a file | `vespasian.league.versions.load_version(path) -> (model, meta)`; refuses another schema, dictionary, or Showdown commit |
| Random weights | `vespasian.league.model_api.build(config, seed)`, `standard_config()`, `golden_config()` |
| Forward pass | `model_api.forward(model, batch) -> (logits, value)`; `value` is the win chance |
| Decode and batch a block | `vespasian.rsenc.wire.decode(block)` then set `.n`; `vespasian.model5.batch.collate5(positions)` |
| Play real games | `vespasian.league.play.LeaguePlayer`, `ForwardCounter`, `vespasian.bridge.server.BridgeServer`, `vespasian.config.run_config`, `model_api.bridge_options()`, `model_api.play_encoder()`, `model_api.play_device()` |
| Engine pieces for preview | `engine/src/game.js` `Game`, `engine/src/obs4` `Observer4` and `options4`, `engine/src/calc/binding.js`, `engine/src/calc/session.js` `FactSession`, `engine/src/encoder4` `load()`, `engine/src/shuffle.js` `shuffleTeam` and `gameShuffle`, `engine/src/teams.js` `validateTeam` |
| Calibration and intervals | `vespasian.eval.calibration.calibration`, `vespasian.eval.stats.wilson` |

Do not import from `vespasian/bot/` (another branch is changing it) and do not call `vespasian.league.rating` (it is tied to version numbers and Phase 6 thresholds).

### 3.3 The legal list (`legality.js` -> `universe.json`)

A battle form is listed when all of these hold, read from the pinned Showdown itself:

1. `Dex.forFormat('gen9championsvgc2026regmd')` has the species and Showdown's validator accepts a bare set of it (level 50, one legal ability, one learnable move).
2. It is not a Mega, not battle-only, and not a cosmetic form.
3. Its id is a live species entry in `data/dictionary.json`. This is what removes the 19 Gigantamax forms and guarantees the encoder knows every listed form.
4. Forms that are identical in battle (same base species, types, base stats, abilities, learnable moves, and stones) are merged to the first in dex order. The merged names are recorded under `aliases`.

Measured with a probe: rules 1 to 3 give 295 forms. The brief's figure is 287; rule 4 is expected to account for the difference, but that is a guess. C1 therefore accepts 280 to 295 and the build records the exact number.

The 24 newcomers with no set in Showdown's random-doubles generator (confirmed by probe): Grumpig, Flygon, Zangoose, Seviper, Kecleon, Regirock, Regice, Registeel, Latias, Latios, Porygon-Z, Heatran, Regigigas, Cryogonal, Cobalion, Terrakion, Virizion, Greninja-Bond, Regieleki, Regidrago, Grafaiai, Flamigo, Dondozo, Tatsugiri. Showdown's generator is not used at all, so they are treated like every other form.

Per species: `name`, `base` (base species id), `abilities` (each one the validator accepts), `moves` (every move for which `validator.checkCanLearn` returns no problem; measured: median 60, maximum 106, Ditto has 1), `stones` (legal Mega Stones for it), `in_default_judge_pool` (`poolEntry(name)` from `engine/src/teamgen/spreads.js` is not null), `has_generator_sets`.

Top level: `format`, `showdown_commit`, `items` (the 93 legal non-stone items), `stones`, `natures` (25), `sp_total: 66`, `sp_max: 32`, `counts`, `aliases`, and `sha256` over the rest. All lists sorted, so the file is byte-stable.

### 3.4 Team format and identity (`team.py`)

A team in Python is plain data, all names as Showdown ids:

```json
{"mons": [{"species": "heatran", "item": "leftovers", "ability": "flashfire",
           "moves": ["earthpower", "flashcannon", "heatwave", "protect"],
           "nature": "modest", "sp": [32, 0, 0, 32, 0, 2]}]}
```

`sp` is HP, Atk, Def, SpA, SpD, Spe. Canonical form: mons sorted by species id, moves sorted. IVs are always 31 and the level is always 50, as in the existing generator.

```python
canonical(team) -> dict
team_id(team) -> str                      # first 16 hex of sha256 of the canonical JSON
merge_key(team, level) -> str             # level in ("stats", "items", "moves", "six")
```

| Level | Two teams are "the same" when they match on | Default |
|---|---|---|
| `stats` | species, items, abilities, and moves (only nature and stat points may differ) | **yes** |
| `items` | species, abilities, and moves | later setting |
| `moves` | species and abilities | later setting |
| `six` | the six species | later setting |

### 3.5 Node service (`service.js`, driven by `nodeproc.py`)

One long-lived process per core. Request: one JSON line on stdin. Reply: one JSON line on stdout; for `preview` the line is followed at once by the raw bytes of all blocks, whose lengths are in the header.

| Op | Request | Reply |
|---|---|---|
| `validate` | `{"op","id","teams":[team]}` | per team `{"ok", "packed", "problems", "outside_judge_pool"}`; `packed` is `Teams.pack` of the validator's output |
| `preview` | `{"op","id","pairs":[{"a": packed, "b": packed, "shuffle": seed or null}]}` | `{"id","n":[...],"blocks":[len,...],"not_computed":[...]}` then bytes. Two blocks per pair: A's view, then B's view |
| `export` | `{"op","id","teams":[packed]}` | per team the `Teams.export` text |

`preview` for one pair, exactly as the worker does it at a real team-preview decision (`engine/src/worker.js` `advanceMatch`):

```
teams = shuffle == null ? {p1: a, p2: b} : gameShuffle({p1: a, p2: b}, shuffle)
g = new Game({gameId, seed: shuffle || 0, teams}); session.startGame(g)
for side in p1, p2:
    {request, legal} = g.requestAndLegal(side)          // legal.kind === 'preview', 90 options
    facts = session.decide(g, side).text
    ob = new Observer4(side, {rules: 'open'}); ob.update(g.viewLines(side, 0))
    block = encoder.encodeText(JSON.stringify(ob.observe(request, {facts: null})),
                               JSON.stringify(options4(legal)), facts, false)   // names never hidden
session.endGame(g)
```

The calculator is loaded with `mode: 'production'` when `calc/manifest.json` exists, else `'verify'`, as `model_api.facts_option()` does. A load failure exits with code 4 and a clear message, as the worker does.

```python
class NodePool:                                   # nodeproc.py
    def __init__(self, processes: int | None = None): ...
    def validate(self, teams: list[dict]) -> list[dict]: ...
    def preview(self, pairs: list[tuple[str, str, int | None]]) -> list[tuple[bytes, bytes]]: ...
    def export(self, packed: list[str]) -> list[str]: ...
    def close(self) -> None: ...                  # context manager; stops only its own processes
```

### 3.6 CLI

```
python -m vespasian.teambuilder universe  [--out FILE]
python -m vespasian.teambuilder search    --judge SPEC --run DIR [--seed N] [--resume] [search settings, 4.7]
python -m vespasian.teambuilder finalists --run DIR [--finalists 300] [--top 100] [--shuffles 4] [--dedup LEVEL]
python -m vespasian.teambuilder games     --run DIR [--games-per-pair 8] [--top-up 24] [--prior auto|preview|flat]
python -m vespasian.teambuilder tournament --run DIR [--source games|preview|both] [--n 10000] [--field-size 512]
python -m vespasian.teambuilder report    --run DIR
python -m vespasian.teambuilder all       --judge SPEC --run DIR [...]      # the five steps above, in order
python -m vespasian.teambuilder calibrate --judge SPEC --out DIR [--teams 40] [--games 10] [--strata random,pool] [--finalists-of RUN] [--shuffle-spread]
python -m vespasian.teambuilder verify    [--list | --only ids | --fast] [--judge SPEC]
```

`--judge SPEC` is the only place the judge is named:

| Spec | Judge |
|---|---|
| a file path | `versions.load_version(path)`. This is how V1, and later V2, are given |
| `golden` | the Phase 6 fixture |
| `fresh:<seed>` | full-size random weights |
| `synthetic:<seed>` | the synthetic judge (4.8); needs no Node and no model |

`--judge-pool default|all|FILE` says which Pokémon the judge trained on, for the flags only. `default` is the stats table's 100. For a V2 trained on everything, pass `all`.

`--pool all|judge` limits which Pokémon the search may use. Default `all`.

### 3.7 Run folder (resumable, seeded, reproducible)

Default `runs/teambuilder/<name>/` (`runs/` is already ignored by git).

```
config.json            every setting, the seed, the judge spec, weights sha256 and meta, git commit,
                       Showdown commit, universe sha256, Python and torch versions
universe.json
gen-0000/ ... gen-NNNN/
    population.jsonl   one team per line: {id, team, keys, origin: {op, parent, donor}, outside_judge_pool, elo, rank, survivor}
    matchups.jsonl.gz  one line per new pair: {a, b, score, weight, v_a, v_b}
    progress.json      generation number, new-top-against-old-top, counts, seconds
    DONE               written last
final/
    candidates.jsonl   matrix_preview.npy   elo_preview.json   top.jsonl
games/
    results.jsonl      one line per game: {a, b, a_seat, battle_seed, score, turns, reason}   (append-only)
    matrix_games.npy   counts.npy   elo_games.json
tournament/
    summary_games.json   summary_preview.json
calibration.json  calibration.md
report.md  report.json
teams/rank-001-<id>.txt ...  teams/all-teams.txt
```

Rules:

- **Seeding.** No random state is saved. Every draw comes from `random.Random(sha256(f"{seed}:{purpose}:{generation}:{index}"))`. Battle seeds and shuffle seeds are 32-bit values from the same hash. numpy and torch global state are never used for decisions.
- **Reproducible.** Same seed, same judge file, same settings: identical files (C10). Model values are rounded to 6 decimal places before they are stored or used, so batch size and thread count cannot change a result.
- **Resume.** `--resume` continues from the last generation holding `DONE`; a partly written generation is deleted and redone. `games` skips games already in `results.jsonl`. A resume with a different `config.json` (other judge sha256, seed, or setting) is refused with a message naming the field.
- **Atomic writes.** Write to a temporary file beside the target, then rename.

---

## 4. The search

### 4.1 What the judge sees at team preview (verified by reading and by running)

- **Its own team:** everything, with exact stats.
- **The opponent:** species, item, ability, and moves (open sheets). The opponent's nature and stat points are hidden. They reach the model only through the fact tokens: a guaranteed damage and speed range over every legal spread, plus odds over the spreads people really run (`docs/architecture.md`, sections 4 and 5).
- **Outside V1's 100:** the bucket table has rows only for the 100. For any other Pokémon the odds are simply absent and the guaranteed ranges remain (`engine/src/calc/odds.js`, "no row"). Probe result: 420 pairs of teams, 64 of 120 Pokémon without a row, including a team of six newcomers: 0 errors. The share of facts marked 'not computed' was between 0% and 4.8% depending on the teams. Full games with such teams also ran: 39 of 39 finished, 0 tainted.
- **No game is needed.** Building a battle object and reading both sides' preview positions took 22 to 25 ms per pair on one cloud core: facts 18 ms, encoder 2.6 ms, observation 1.0 ms, battle 1.2 ms. Four processes scaled linearly, about 160 pairs per second.
- **Invariances (probe, byte-level):** A's block does not change with the battle seed, with A's seat (p1 or p2), or with B's spread. It does change with team order and move order.

### 4.2 The matchup estimate

For teams A and B, one preview gives `v_A` (A's win chance, seeing B) and `v_B` (B's win chance, seeing A).

```
p(A beats B) = ( v_A + (1 - v_B) ) / 2
```

This is symmetric by construction, and each team's own spread enters through its own view. With `--shuffles S` above 1, the pair is evaluated under S seeded shuffles of team and move order and the S results are averaged. Defaults: S = 1 in the search, S = 4 in the final round robin; L3 may raise the search value.

`v_A + v_B - 1` is stored per pair. Its mean absolute value is reported as the judge's self-consistency (a random model gave 0.025).

```python
class Judge(Protocol):                                   # judge.py
    spec: str
    def describe(self) -> dict: ...                      # goes into config.json
class ModelJudge:                                        # owns the torch model
    def values(self, blocks: list[bytes]) -> list[float] # decode, set .n = 90, collate5, forward, round to 6 places
class SyntheticJudge:
    def p(self, a: dict, b: dict) -> float
    def play(self, a: dict, b: dict, seed: int) -> float # 1, 0

class MatchupProvider(Protocol):                         # matchups.py
    def estimate(self, pairs: list[tuple[str, str]]) -> list[Matchup]   # Matchup(score, weight, v_a, v_b)
```

- `PreviewMatchups(judge, pool, teams, shuffles)`: `score` is p above, `weight` is 1.
- `GameMatchups(judge, teams, games_per_pair)`: `score` is the mean game score (win 1, draw 0.5, loss 0), `weight` is the number of games. This is the fallback when calibration fails.
- `SyntheticMatchups(judge)`: `judge.p`, weight 1.

All three sit behind a cache keyed by the ordered pair of team ids. A preview estimate is deterministic, so it is never computed twice.

### 4.3 Random teams (`generate.py`)

```python
random_team(universe, rng, *, pool: str = "all") -> dict
```

1. Draw 6 battle forms uniformly, without repeating a base species (Species Clause).
2. For each: up to 4 distinct moves uniformly from its learnable moves; one ability uniformly; one nature uniformly from 25; all 66 stat points placed one at a time on a random stat, at most 32 per stat.
3. Item: if the form has a legal Mega Stone and the team has none yet, take the stone with probability 0.5. Otherwise draw uniformly from non-stone items no teammate holds (Item Clause).
4. Send the batch to `validate`. An invalid team is redrawn with the next index and counted. Probe: 2,000 of 2,000 were valid on the first draw, at 0.6 ms each.

Nothing here reads usage data. The only steer is the Mega Stone coin flip, a structural rule: without it a Mega holder would appear about once in 94 item draws.

### 4.4 Mutations (`mutate.py`)

```python
mutate(team, universe, rng, donors: list[dict]) -> tuple[dict, dict]    # (child, {"op", "slot", "donor"})
```

One operator per child, on one Pokémon:

| Operator | Share | Change |
|---|---|---|
| `stats` | 30% | Move 1 to 8 stat points from one stat to another; or, 1 time in 5, a new nature |
| `move` | 20% | Replace one move with another the Pokémon can learn |
| `item` | 15% | Replace the item with a legal one no teammate holds (its own stone included) |
| `ability` | 5% | Another legal ability |
| `species` | 10% | Replace the Pokémon with a new random one (4.3 rules) |
| `import` | 20% | Copy one whole Pokémon from another surviving team; if its item clashes, draw a free one |

A child equal to its parent or to a team already seen this run is redrawn. Children go through `validate`; an invalid child is redrawn and counted.

### 4.5 One generation (`evolve.py`)

Defaults: 500 survivors (μ), 1,500 children (λ), 100 fresh random teams (immigrants), 16 opponents per new team, 4 new opponents per survivor, panel of 64.

1. **Generation 0:** 2,100 random teams.
2. **Matchmaking without all pairs.** Each new team meets 16 opponents: 8 drawn from the panel (the top 64 survivors of the last generation; in generation 0, 64 random teams) and 8 drawn from the whole current population. Each survivor meets 4 more, drawn the same way, so old ratings stay connected to the new teams. About 27,600 pairs per generation instead of 2.2 million.
3. **Elo.** One Bradley-Terry fit over every cached matchup whose two teams are both in the current population (`elo.py`):
   ```python
   bt_fit(n, i, j, score, weight, *, prior=0.1, tol=1e-9, max_sweeps=100_000) -> np.ndarray   # Elo, mean 1500
   ```
   Minorise-maximise (Hunter 2004), the method `vespasian/league/rating.py` uses, with fractional scores. Each team also gets a draw of weight 0.1 against a fixed virtual player, so a team that won everything stays finite. Elo = 1500 + 400 log10(strength), centred to a mean of 1500. Deterministic.
4. **Merge and select.** Sort by Elo. Walk down; skip a team whose `merge_key(level)` was already taken. Keep the first 500.
5. **Children.** For each child, draw two survivors and take the higher-rated as parent; mutate. Donors for `import` are the survivors.
6. **Immigrants.** 100 new random teams, so every Pokémon keeps getting chances for the whole run.
7. Write the generation folder and `DONE`.

### 4.6 Elo depends on the pool: what is done about it

An Elo number only means "against the teams it was fitted with". Beating random teams proves little. Four measures:

1. **The panel.** Half of every new team's opponents are the current best teams, so a team rises by beating good teams.
2. **Ratings never cross generations.** Each generation is fitted alone. Selection uses rank inside the generation only.
3. **A pool-free progress number.** After each generation: the mean estimate of this generation's top 100 against the top 100 of five generations earlier, on 2,000 sampled pairs. 0.50 means no progress. It is logged in `progress.json` and is the stopping measure.
4. **The final Elo is a full round robin** among the finalists only (4.7), so the published numbers all refer to one fixed field. The report says so beside the table.

Rock-paper-scissors: Elo cannot rank a cycle, by design. The search copes because ratings are against the current population, so a counter to a common team gains rating while that team is common. What Elo hides, the pairwise matrix keeps: the tournament simulator and the worst-matchup column (section 5) read the matrix, not the Elo.

### 4.7 Stopping, the final cut, and defaults

- **Stop** after `--generations` (default 40), or earlier when the progress number is at most 0.52 at three checks in a row.
- **Finalists.** Top 300 of the last generation after merging. Full round robin, 44,850 pairs, 4 shuffles each. One Bradley-Terry fit. Merge again at the chosen level, keep the top 100. Write `matrix_preview.npy` for those 100.

| Setting | Default | Fallback mode (`--matchups games`) |
|---|---|---|
| `--survivors` | 500 | 150 |
| `--children` | 1500 | 300 |
| `--immigrants` | 100 | 30 |
| `--opponents` / `--refresh` | 16 / 4 | 10 / 4, 2 games per pairing (one per seat) |
| `--panel` | 64 | 32 |
| `--generations` | 40 | 40 |
| `--dedup` | `stats` | `stats` |
| `--pool` | `all` | `all` |
| `--shuffles` (search / final) | 1 / 4 | not used |
| `--finalists` / `--top` | 300 / 100 | 150 / 100 |

Runtime, from measured numbers:

| Step | Work | Cloud (4 cores) | M1 |
|---|---|---|---|
| Preview pair | measured: Node 160 pairs/s on 4 processes alone; model 1,760 positions/s on 4 threads alone | about 100 pairs/s together (estimate; C17 measures it) | not measured; L1 measures it |
| One generation | 27,600 pairs | about 5 minutes | L1 |
| Search, 40 generations | 1.1 million pairs | about 3 hours | L1 |
| Final round robin | 179,400 pair evaluations | about 30 minutes | L1 |
| Real games, top 100 | 46,800 games (5.2) | about 2.6 hours at 5 games/s (measured, random 5.0M model, games of about 10 turns) | about 31 minutes at 25 games/s (the soak's "about 40 s per 1,000 games", `docs/decisions.md` line 999) |
| Tournaments | 10,000 | under 10 minutes (C15 mark) | same |
| Fallback, one generation | 7,800 games | about 26 minutes | about 5 minutes |

Trained models may play longer games than random weights do; the game figures are estimates until L1.

### 4.8 The synthetic judge (known answers for C6 to C10, C14)

`SyntheticUniverse(seed, n_species, n_moves, learn, n_items)` has the same interface as the real universe. `SyntheticJudge(universe, seed, temperature=1.0, gamma=0.0, noise=0.0)` draws, from the seed:

- a value per species, N(0, 1); per (species, move), N(0, 0.3); per (species, item), N(0, 0.3); per (species, ability), N(0, 0.2);
- an ideal spread per species; a Pokémon loses 0.5 × (L1 distance of its stat points from the ideal) / 132, and 0.1 for the wrong nature (this is what makes stat tuning matter);
- a synergy value N(0, 0.3) for 5% of species pairs;
- a class 0, 1, or 2 per species; a team with at least 4 of one class has that style.

`theta(team)` is the sum. `p(A, B) = sigmoid((theta_A - theta_B) / temperature + gamma × cycle(A, B) + noise)`, where `cycle` is +1 when A's style beats B's (0 beats 1 beats 2 beats 0), -1 the other way, else 0, and `noise` is a fixed N(0, noise) draw per pair. p(A,B) + p(B,A) = 1.

Known answers: `theta` of any team; in the small universe an upper bound on the optimum by brute force over all 134,596 species sixes with each Pokémon's best set; exact pairwise probabilities for Elo and tournament tests.

What the prototype showed (throwaway script, not in the repo), so the marks are realistic:

- Small universe, 3 seeds, 30 generations: 89% to 91% of the gap. C7 asks for 80%.
- 295 species, 60 moves each: top 100 beyond the best of 20,000 random teams by generation 5, with and without noise of SD 1.0; about 70% of an additive upper bound by generation 20 to 25 and still climbing.
- With `stats` merging the top 100 held between 1 and 10 distinct sixes by generation 30 to 40. With `six` merging it held 100. This is the variety warning in section 1.
- Cycle styles did not survive in the search: it found teams with no style, which the cycle cannot hurt. That is a correct answer, so there is no "all three styles survive" check. The rock-paper-scissors checks are on the rating and tournament side (5.6).

### 4.9 Calibration: is the preview estimate any good? (`calibrate.py`)

```
calibrate --judge SPEC --out DIR [--teams 40] [--games 10] [--strata random,pool] [--finalists-of RUN]
```

For each stratum, 40 teams play a full round robin both ways: 780 pairs, the preview estimate for each, and 10 real games per pair (5 per seat) with the judge playing both sides, trimmed sampling. 7,800 games per stratum: about 5 minutes on the M1, about 26 in the cloud.

| Stratum | Teams |
|---|---|
| `random` | random legal teams, all Pokémon |
| `pool` | random legal teams from the judge's trained Pokémon only |
| `finalists` | 40 teams spread evenly through a finished run's top 100 (the teams the search chose) |

Measures per stratum:

1. **Team rank agreement:** Spearman between preview Elo and real-game Elo over the 40 teams. This is the one that matters for ranking.
2. **Skill:** Brier skill against always saying 0.5, per game: `1 - mean((p - y)^2) / mean((0.5 - y)^2)`.
3. **Calibration gap:** `vespasian.eval.calibration.calibration` over all games, 10 bins, count-weighted.
4. **Favourite's score:** among pairs with |p - 0.5| at least 0.10, the share of games the predicted favourite won.

| Verdict | Rule | What happens |
|---|---|---|
| PASS | rank agreement at least 0.60, and skill above 0.02, and gap at most 0.08 | Search by preview as planned |
| WEAK | rank agreement at least 0.30, and skill above 0 | Search by preview with `--finalists 600 --top 200`; the real games decide the order |
| FAIL | anything else | Use `--matchups games` |

The verdict, the four numbers, and the table of bins go into `calibration.json` and `calibration.md`. The report repeats the verdict at the top. If `random` fails and `pool` passes, the report says the judge is only trustworthy on its trained Pokémon and recommends `--pool judge`; the owner decides.

---

## 5. Real games and tournaments

### 5.1 Real games (`games.py`)

```python
play_packed(model_a, model_b, schedule, teams: dict[int, str], *, max_in_flight=64, device=None) -> dict
```

`vespasian.league.play.play_games` fetches teams by generator seed, so it cannot be used as it is. `play_packed` repeats its server loop (about 40 lines) with a `LeaguePlayer` built directly on our own `{index: packed team}` table; schedule entries carry `team_seed: {"A": index, "B": index}`, `seat_of`, and `battle_seed`. A probe did exactly this with out-of-pool teams: 39 of 39 games finished, `teams_ok` true. Sampling is `trimmed` on both sides, as in every league evaluation. `record=True`, so each game's teams are checked against the schedule. The same model object is given for both sides and is placed on the device once.

### 5.2 The real-game matrix

1. All 4,950 pairs of the top 100, 8 games each: 4 with A as p1 and 4 with A as p2. 39,600 games.
2. **Top-up.** For each team, its 3 lowest matchups get 24 more games (at most 7,200). The worst matchup is the smallest of 99 noisy numbers, so it needs the extra games.
3. Game score: win 1, loss 0, tie or 150-turn cap 0.5, as everywhere else.
4. Matrix entry: `M[a][b] = (score_sum + k × prior) / (games + k)`, with `M[b][a] = 1 - M[a][b]`.
   - `--prior auto` (default): the preview estimate with k = 4 if `calibration.json` in the run folder reads PASS, else 0.5 with k = 2.
5. Real-game Elo: `bt_fit` on the raw scores and game counts.

### 5.3 Where tournament probabilities come from

`--source both` (default) runs the tournaments twice: once on `matrix_games.npy`, once on `matrix_preview.npy`. The report's main table uses the real-game numbers and shows the preview numbers beside them. Before real games exist, `--source preview` works alone.

A best-of-three set is up to three independent games drawn from the matrix: first to two wins. So a set is won with probability `p² (3 - 2p)`. Because draws are already counted as half inside `p`, a simulated game always has a winner and a set cannot tie. No games are played live inside tournaments: independent draws from a matrix measured on real games give the same distribution, at a millionth of the cost.

### 5.4 Tournament shape (`tournament.py`)

```python
simulate(matrix: np.ndarray, *, n: int = 10_000, field_size: int = 512, seed: int) -> dict
```

Worlds 2026, as given by the owner:

1. **Field.** 512 entries: every one of the 100 teams entered 5 times, and 12 teams, drawn afresh each tournament, a 6th time. Two copies of one team play at 0.5. (512 and equal copies are this plan's defaults; see question 2.)
2. **Day 1:** 8 Swiss rounds, best of three. Everyone plays all 8. Entries with at most 2 losses advance.
3. **Day 2:** 3 more Swiss rounds among those who advanced. Records carry over.
4. **Top cut:** every entry with at most 2 losses after 11 rounds. Single elimination, best of three.

Swiss pairing, each round: order entries by wins, highest first, shuffled inside each score group. With an odd count, the lowest entry that has not had a bye gets one; a bye is a set win. Then pair from the top: each unpaired entry takes the next unpaired entry it has not played. If there is none, it takes the next unpaired entry anyway and a rematch is counted.

Top cut: seed by fewest losses, then by opponents' mean set-win rate, then by a seeded draw. The bracket is the next power of two; the top seeds get the byes, which is the asymmetrical bracket. Seed 1 meets the lowest seed, in standard bracket order. If nobody qualifies, the best seed is champion and the case is counted; with 512 entries this should be near zero.

### 5.5 What is reported per team

Rate of reaching day 2, rate of reaching the top cut, rate of winning, each per entry and as a multiple of fair share; mean set wins on day 1; and from the matrix: the worst matchup (opponent, probability, games played, 95% Wilson interval) and the number of matchups under 35%.

A separate list names every team whose rank by tournament win rate differs from its rank by Elo by 20 places or more, with its worst matchup beside it. This is the "high Elo, one very bad matchup" case.

### 5.6 Known-answer cases for C15

| Case | Setup | Mark |
|---|---|---|
| Best of three | Two teams at p = 0.6, 200,000 sets | Set-win rate within 0.004 of 0.648 |
| Fair field | 128 equal entries, 2,000 tournaments | Day-2 share within 1.5 points of 14.45% (37 of 256). Each entry's win count passes a chi-square test of equal chances at p above 0.001 |
| Cycle | R beats S, S beats P, P beats R, each at 0.8. Field 40 R, 40 P, 20 S, 2,000 tournaments | Elo of the three within 1 point of each other in a one-copy round robin. Per-entry top-cut rate ordered S above P above R, each within 1 point of the large-field calculation (corrected during the build: the first version had P above S, see team-builder-decisions.md) |
| One bad matchup | X scores 0.62 against everyone except Z, 0.05 against Z. Y scores 0.58 against everyone. Z is average. Fields with 0, 10, and 30 copies of Z in 128 | In a one-copy round robin of X, Y, Z, and 17 average teams, Elo of X above Elo of Y. X's top-cut rate falls strictly as Z's copies rise. With 30 copies, Y's top-cut rate is above X's |
| Byes and odd fields | Field of 33 equal entries | Exactly one bye per round; no entry gets two byes in 8 rounds; every tournament finishes with a champion |
| Bracket | 5, 8, 11, and 16 qualifiers | Byes go to seeds 1 to (bracket size minus qualifiers); pairings equal the hand-written tables in the test |
| Same seed | Any field, twice | Identical summary |
| Speed | 512 entries | At least 20 tournaments per second |

---

## 6. Final outputs

`report.md` (plain English, short sentences) and `report.json` (the same numbers):

1. **Verdicts first.** The judge (path, version, weights sha256). The calibration verdict per stratum. Whether the ranking is by preview or by real games. Any L5 miss.
2. **The top 100.** Rank, the six Pokémon, real-game Elo, preview Elo, top-cut rate, win rate, worst matchup, and the number of Pokémon the judge never trained on.
3. **Elo against tournaments.** The list from 5.5.
4. **Variety**, so the owner can decide on tightening:
   - how many distinct teams the top 100 holds at each level: `stats`, `items`, `moves`, `six`;
   - how many different Pokémon appear, and a table of each Pokémon's count in the top 100;
   - mean number of shared Pokémon between two teams of the top 100;
   - how many of the top 100 hold at least one Pokémon outside the judge's pool, and the calibration verdict that applies to them.
5. **How the search went.** The progress number per generation, counts of redraws, time per step.
6. **Settings and caveats.** Every setting; "Elo is relative to this final field"; the field assumption of the tournaments.

Teams: `teams/rank-001-<id>.txt` to `rank-100-<id>.txt`, each the `Teams.export` text, and `teams/all-teams.txt` with every team under a `=== [gen9championsvgc2026regmd] Rank 001 ===` header (Showdown's backup format). `report` runs the C4 round trip on every exported team and refuses to finish if one fails.

---

## 7. Build phases

Each phase: write its tests first, then the code, then run them. A phase is done when its tests and the listed C checks pass in the cloud.

| Phase | Build | Tests first | Done when |
|---|---|---|---|
| 0 | Cloud setup; `thresholds.py`; `verify.py` skeleton with `--list`; record the baseline: which existing tests pass now | none | Both add-ons load; baseline saved in `runs/teambuilder/baseline.json` |
| 1 | `legality.js`, `universe.py`, `team.py` | `node/legality.test.js`, `test_team.py` | C1, C5 |
| 2 | `generate.py`, `mutate.py`, `service.js` (`validate`, `export`), `nodeproc.py` | `test_generate.py`, `test_mutate.py`, `node/service.test.js`, `test_node_service.py` | C2, C3, C4, C19 |
| 3 | `elo.py`, `SyntheticUniverse`, `SyntheticJudge`, `matchups.py` (synthetic), `evolve.py`, `finalists.py` | `test_elo.py`, `test_search_synthetic.py` | C6, C7, C8, C9, C10 |
| 4 | `service.js` `preview`, `ModelJudge`, `PreviewMatchups`, `load_judge` | `test_preview.py`, `test_judge.py` | C11, C20, the preview half of C17 |
| 5 | `games.py`, `GameMatchups`, the real-game matrix | `test_games.py` | C12, C13, the games half of C17 |
| 6 | `calibrate.py` | `test_calibrate.py` | C14 |
| 7 | `tournament.py` | `test_tournament.py` | C15 |
| 8 | `report.py`, `all`, `docs/team-builder.md`, `docs/team-builder-decisions.md` | `test_report.py`, `test_end_to_end.py` | C16 |
| 9 | Full `verify`; C18; open the PR with `verify.json`, measured speeds, and the list of local checks still owed | none | Every C check passes; PR open, not merged |
| 10 | Local, after V1, with the owner: L1 to L7 | none | Merge gate in 2.2 |

Order matters: phases 1 to 3 need no engine add-on and prove the search. Phase 4 onward needs the add-ons.

---

## 8. Risks

| Risk | What is done |
|---|---|
| The preview value is weak or wrong | L2 decides. WEAK widens the finalists so real games decide. FAIL switches to real games only. Both paths are built and tested (C14, `GameMatchups`) |
| The search finds teams that fool the judge instead of good teams | The final order comes from real games. L5 measures the gap on the chosen teams. The `finalists` stratum calibrates on them |
| V1 never saw about 195 of the 295 forms, nor random movesets | Per-team count in every output. Calibration split by `random` and `pool`. The `--pool judge` filter exists, off by default |
| Facts are thinner outside the 100 (no spread odds) | Runs without error (probed). Its effect on judgement is part of the same calibration split |
| Loose merging gives a top 100 that is one six with many items | Reported in the variety section. Tighter levels are one flag. See question 1 |
| Uniform random movesets are weak starting points, so 40 generations may not be enough | The progress number shows whether it is still improving. `--generations` and `--resume` extend a run without restarting |
| The judge only ever plays itself in real games | By design: "the team that gives this player the best chance". A team that is strong only in V1's hands is a real limit of the method, stated in the report |
| New Python tests slow the M1's 5-minute fast suite | Pure-Python tests capped at 60 s in total; engine tests off unless asked for |
| A source-scanning test in an older phase objects to the new folders | C18 runs the existing suites; none was found by reading, but this was not run in full |
| The M1 training run is disturbed | No existing file changes (C18). Nothing in this plan runs on the M1 until the owner says training is done |
| V2 changes the input schema or model kind | `load_version` refuses a mismatch with a clear message. The team builder calls only `model_api` and `versions`, so when those move to V2 it follows with no change of its own |
| Cloud timings do not carry to the M1 | L1 measures both speeds before any long run and the estimates are rewritten |

---

## 9. Questions for the owner

Neither blocks the build. Each has a recorded default.

1. **Variety.** You chose loose merging: only stat-only copies are merged. In the rehearsal on a made-up judge, that left between 1 and 10 different sixes in the top 100; merging by six gave 100. Real results may differ, because real matchups are less one-sided. **Default: loose, as you decided**, with the variety section in the report. If you would rather not spend a second run finding out, say so and the first real run can use `--dedup six` or `--dedup items` instead.
2. **Tournament field.** The simulated field is 512 entries, each of the top 100 teams entered equally. A real field has more of the popular teams and plenty of weaker ones. **Default: 512, equal copies.** Tell me if you want a different size or mix.

Defaults decided without asking, recorded in `docs/team-builder-decisions.md`: the matchup formula in 4.2; all search settings in 4.7; the Mega Stone coin flip in 4.3; 8 games per pair with a top-up of 24 on each team's 3 worst matchups; a bye is a set win; everyone plays all 8 day-1 rounds; records carry into day 2; top-cut seeding by losses, then opponents' win rate, then a seeded draw; calibration marks in 4.9; `docs/decisions.md` left untouched in this PR.
