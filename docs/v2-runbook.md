# Making MD V2 on the Mac

**For MD V3,** go to [Launching V3](#launching-v3) and what follows it. The steps before that are MD V2's.

Every command from the end of V1's training to the published V2, in order. Run everything from the project folder, in one Terminal window. Each step says what it decides and what to do when it fails. A time is given only where something was
measured. The plan behind this is [v2-plan.md](v2-plan.md); what was and was not tested is in [verification/v2/report.md](verification/v2/report.md).

Do not set `VESPASIAN_CALC_VERIFY` on the Mac. It is a development switch: a real run, a real benchmark and the bot refuse to work with it.

## Before you start

- V1's run has ended. `./status.sh runs/final` says so, and names the best version.
- There is a copy of `runs/final` on another disk. V1 is the judge and the opponent below, so losing it stops everything.
- This branch is merged and pulled, and set up again: `uv sync`, then:

```sh
.venv/bin/python -m vespasian.ops.bootstrap
.venv/bin/python -m vespasian.ops.bootstrap --check
```

The second command prints JSON. `missing` may name the calculator and the encoder until step 1 is done. Anything else there: see [setup.md](setup.md).

## 1. Build the calculator and the encoder, and run the tests

**Decides:** whether this code works on this Mac. The calculator build is already approved: it is the one V1 runs. V2 changes the encoder, so that is
built new.

```sh
.venv/bin/python -m vespasian.calc.build
.venv/bin/python -m vespasian.calc.build --planted
.venv/bin/python -m vespasian.rsenc.build
VESPASIAN_CALC_VERIFY= PY=.venv/bin/python tools/v2/regress.sh
```

The last line runs every test the way a real run works, without the development switch. It compares the failures with a list made on a Linux
machine, so read any name it calls new.

- **`not loaded (BUILD)`:** the build is not the approved one. Build it again from a clean checkout. Do not edit `calc/manifest.json` by hand.

## 2. Choose V1's best version, and export it

**Decides:** which file is "the final V1". It is the judge of the teams and the opponent in the benchmark. Never change it later.

```sh
.venv/bin/python -c "import json; print(json.load(open('runs/final/league.json'))['best'])"
```

Put that number in place of `N`, once. If you open another Terminal window, type the line again.

```sh
JUDGE=runs/final/versions/VN.pt
.venv/bin/python -m vespasian.league.export --version-file $JUDGE --out .cache/models/md-v1.safetensors
```

MD V2's teams come from a file, so it has no judge: skip the next command. Only settings that ask for a search have one. There
it writes the judge's fingerprint, and from then on a search, a pack or a run with another judge is refused:

```sh
.venv/bin/python -m vespasian.models stamp models/md-v2.json --judge $JUDGE
```

Name it as the benchmark's opponent too, and commit both:

```sh
.venv/bin/python -m vespasian.league.benchmark --pin-opponent --settings models/md-v2.json --opponent $JUDGE --opponent-settings models/md-v1.json
git add models/md-v2.json
git commit -m "MD V2: its judge and its benchmark opponent, by their weights"
```

The benchmark can only pass against exactly this version, and the command refuses to replace it later. It takes the file only when V1's run has ended, the
file is that run's best version, and it is the judge of the line above. If the version file was moved out of its run's folder, name that folder with `--opponent-run`.

- **"schema_version", "dictionary" or "description" in an error:** the file was not made with V1's inputs. Check the path. Do not go on with another file.
- The model file does not belong in the repository. Git ignores `.cache/`.

## 3. Check V1 as a judge

**MD V2 skips steps 3 and 4.** Its teams are realistic ones made from public data, in a file, and V1 doesn't judge them (the owner's decision of 2026-12-27).
`"origin": "import"` in the `builder` part of `models/md-v2.json` says so. Go on with step 5. These two steps are for a model whose teams come from a search:
its `builder` part names a judge, as under "Making V3".

**Decides:** how the team builder rates teams: by V1's guess at team preview (fast), or by real games (slow).

```sh
.venv/bin/python -m vespasian.teambuilder verify --only C11,C12,C13,C17 --judge $JUDGE
.venv/bin/python -m vespasian.teambuilder calibrate --settings models/md-v2.json --judge $JUDGE --out runs/teambuilder/v2-pack --shuffle-spread
```

The first command prints PASS or FAIL for each check, and how many pairs and games the Mac does in a second. All four must pass. The second plays
about 15,600 real games and prints a verdict for two groups. Only `random` counts for V2, because V2 uses every Pokémon.

| `random` | Then |
| --- | --- |
| PASS or WEAK | go on as written |
| FAIL | rate the teams by real games: change the settings as below |

**The settings file decides, not the command line.** `search` and `pack` read the `builder` part of the model's settings file, and a pack made with other values is
refused in step 6. So a change goes into that file, before step 4:

- Leave `"uncounted": true` as it is. The team builder normally leaves out what V1's calculator can't work out, which is 187 of the 289 Pokémon. V2 trains on all 289, so
  that filter is off for it (the user's decision of 2026-12-26). V1 then rates teams with those Pokémon partly blind.
- The report advises `--shuffles` with a number: add `"shuffles": NUMBER` to `builder`.
- FAIL: add `"matchups": "games"`, and set `niche_keep` 4, `niche_children` 4, `niche_screen` 0, `niche_pass` 0, `pack.top` 150 and `pack.coverage` 4. Real games are far
  slower than guesses, so this search is smaller: about 30,000 games in each generation. Divide that by the games a second of the first command before you start.

## 4. Search for teams

Not for MD V2: see step 3.

**Decides:** the teams V2 learns with. First a short trial, then the real search.

```sh
.venv/bin/python -m vespasian.teambuilder search --settings models/md-v2.json --judge $JUDGE --run runs/teambuilder/v2-trial --generations 5
.venv/bin/python -m vespasian.teambuilder search --settings models/md-v2.json --judge $JUDGE --run runs/teambuilder/v2-pack
```

In the trial's last line `new_against_old` should be above 0.55. `niches` should have a `full` of nearly 289: that many forms have all of their 8 teams. `fewest` is the
smallest number of teams that a form has. It may be 6 or 7 at times, because the 8 must differ from each other. `asked` is how many pairs of teams the
judge rated in that generation, about 100,000. The real search asks for about 4.0 million. Divide that by the pairs a second that step 3 printed: that is its time
in seconds, plus about 50 minutes for everything else.

A flag such as `--generations 5` goes before the settings file. Use flags for trials only.

- **It stopped:** the same command with `--resume` at the end. A finished generation is never lost.
- **"judge_weights_sha256" in an error:** `$JUDGE` is not the file of step 2.
- **`new_against_old` stays near 0.5 in the trial:** the judge sees no difference between teams. Do not start the real search. Look at step 3's report first.

## 5. Make the pack and the odds

**Decides:** nothing new. It freezes the teams into one checked file, and counts how often each spread, item, ability and move appears in them.

The file of teams has one team a line: `{"packed": "<Showdown packed team>", "weight": 3.5, "source": "<short text>"}`. `weight` is above 0: a team with twice the
weight is drawn twice as often, until a cap holds it (no six Pokémon above 2% of the best teams' section, no single Pokémon above `form_cap`). Keep the file in `runs/`, and keep a copy.

```sh
.venv/bin/python -m vespasian.teambuilder pack --settings models/md-v2.json --teams runs/teambuilder/v2-pack/teams-0001.jsonl --out data/packs/md-v2
.venv/bin/python -m vespasian.odds build --pack data/packs/md-v2/pack.json.gz --out data/packs/md-v2 --settings models/md-v2.json
.venv/bin/python -m vespasian.odds check --pack data/packs/md-v2/pack.json.gz --dir data/packs/md-v2
.venv/bin/python -m vespasian.odds report --dir data/packs/md-v2 --stats data/stats-table.json.gz --out runs/teambuilder/v2-pack/odds-report.md
```

On the cloud machine a pack from 5,000 made-up teams took 1 minute 12 seconds and 5.3 MB. `check` must say `no problems`.

The file's teams are the section `top`. About one in ten of them is held out for the self-tests, whole sixes at a time, so that every Pokémon is on both sides. The mutants and
the random legal teams are made as before. A pack from a search is made with `--run` and the search's folder in place of `--teams`.

`pack` prints one line for each group of teams. **Effective teams** is the number to read: how many teams there would be if all were drawn equally often. With the synthetic
judge of the cloud tests, which is not V1, the lines were as below. A pack from a file has no Elo, so its Elo is `null` and that floor does not apply:

| Group | Teams | Effective teams | Effective sixes | Forms | Mean Elo | Floors: teams, sixes, forms |
| --- | --- | --- | --- | --- | --- | --- |
| top, train | 1,793 | 939 | 344 | 289 | 1,653 | 300, 100, all |
| top, held out | 252 | 173 | 66 | 289 | 1,655 | 100, 40, all; at most 100 Elo from train |
| mutant, train | 16,000 | 16,000 | 546 | 289 | | 5,000, 100, all |
| legal, train | 7,206 | 7,206 | 7,206 | 289 | | 3,000, 3,000, all |
| legal, held out | 794 | 794 | 794 | 289 | | 300, 300, 90% |

Two more lines tell whether the teams are really different from each other:

| Line | Read | Here | Refused |
| --- | --- | --- | --- |
| `training_games` | `top_form`: the share of all drawn teams that hold the most common Pokémon | 0.45 | `top_form` of a train section above 0.6 |
| | `same_4`: the share of games in which the two teams have four or more Pokémon in common | 0.13 | above 0.2 |
| | `over_30`: how many Pokémon are in more than 30% of the teams | 5 | |
| | `under_1`: how many are in less than 1% | 184 | |
| `heldout_top_nearest_train_team` | `sets`: how many of a held-out team's six sets its nearest train team has too, as shares. `forms`: the same for the Pokémon alone | 5 sets: 0.03 | 5 or 6 sets above 0.1 |

`pack.form_cap` in the settings (0.5) is the largest share that one Pokémon may have in the best teams' section. It changes how often a team is drawn, never its Elo.
If V1 thinks that one Pokémon belongs in every team, the cap holds it at half of them, and `pack` stops when it can't.

It refuses a pack whose groups are too narrow, and names the group, the number and the floor. The floors are in `vespasian/teambuilder/thresholds.py`, with the reason for each.

**Look at the teams before you go on.** This writes 20 of them, spread evenly over the best section, as text you can paste into Showdown:

```sh
node -e "const {Teams} = require('pokemon-showdown'), fs = require('fs'); const p = JSON.parse(require('zlib').gunzipSync(fs.readFileSync('data/packs/md-v2/pack.json.gz'))); const t = p.teams.filter(x => x.section === 'top'); for (let i = 0; i < 20; i++) { const x = t[Math.floor(i * t.length / 20)]; console.log('===', x.id, x.split, 'weight ' + x.weight); console.log(Teams.export(Teams.unpack(x.packed))); }" > runs/teambuilder/v2-pack/sample-teams.txt
```

Read `sample-teams.txt` and `odds-report.md`. The report shows how far V2's idea of a likely set is from what people use on Showdown. It is
information, not a test.

- **"are not legal or are there twice":** the error names the first five lines and why. Correct the file, or add `--skip-invalid`: it leaves them out and prints how many.
- **"forms are in fewer than 2 teams", "forms have no team to hold out", or `pack` names a floor:** the file has too few different teams for some Pokémon, or too many that are nearly the same. Add teams to the
  file and run `pack` again. Do not use `--test`: every real run refuses a pack made with it.
- **From a search, `pack` stops and names forms or a floor:** the search kept too few different teams. Write 50 for `builder.generations` in the settings file, and go on with the search:
  the same command as in step 4 with `--resume`. Do not use `--test`: a pack made with it is refused by step 6 and by every real run.
- **`pack` warns that a value differs from the settings:** the search was made with other values. Search again with `--settings`, or correct the settings file.
- **The teams look wrong** (one idea everywhere, or sets that make no sense): stop. Training for weeks on bad teams cannot be repaired later.

## 6. Stamp the settings and commit

**Decides:** which exact files V2 is made from. From here on, a changed file is refused everywhere. `stamp` writes the fingerprint of the file of teams into `builder.teams_sha256` when that is `null`;
to change to another file later, set it to `null` first. `stamp` also compares the pack with the `builder` part (the file of teams, seed and pack values; for a search: judge, seed, every search
and pack value) and both odds files with the pack and `teams.mix`. It names the first value that differs and writes nothing.

```sh
.venv/bin/python -m vespasian.models stamp models/md-v2.json
.venv/bin/python -m vespasian.models check models/md-v2.json
git add data/packs/md-v2 models/md-v2.json
git commit -m "MD V2: the team pack, its odds and the stamped settings"
```

`check` must end with `every file matches, ready to launch`. The pack has to be committed: a run works from a copy of the committed code.

## 7. Play the real pack before training on it

**Decides:** whether the engine can play every kind of team in the pack.

```sh
.venv/bin/python -m vespasian.v2.soak --games 2000 --seed 1 --rules closed --team-source pack:data/packs/md-v2/pack.json.gz --out runs/v2-soak-closed.json
.venv/bin/python -m vespasian.v2.soak --games 1000 --seed 2 --rules open --team-source pack:data/packs/md-v2/pack.json.gz --out runs/v2-soak-open.json
```

Both must exit without an error and report every game finished, with 0 unplayable, discarded or tainted. If not, the report file holds a replay of each
failed game. Do not start training. The fix needs a test first.

## 8. A trial run, to measure K

**Decides:** K, the number of learner updates between two gate checks. It should be about two hours of training, and V2's speed is not V1's.

The trial is a real run with V1's K (196) in its own folder. It also shows that everything works together on this Mac.
V2 picks its training moves on the processor while the learner uses the GPU. That is the `speed` block of `models/md-v2.json`; there is nothing to add to a command.

```sh
.venv/bin/python -m vespasian.ops.launch --model models/md-v2.json --finalize --k 196
git add config/md-v2-run-config.json config/md-v2-run-config.hash.json
git commit -m "MD V2: the trial run's configuration"
.venv/bin/python -m vespasian.ops.launch --model models/md-v2.json --run-dir runs/md-v2-trial --dry-run
.venv/bin/python -m vespasian.ops.launch --model models/md-v2.json --run-dir runs/md-v2-trial
```

Loading takes about 3 minutes. After a little more than one hour of training, count the updates of its last hour and stop it:

```sh
./status.sh runs/md-v2-trial
.venv/bin/python -c "from vespasian.selfplay.kfix import k_from_log; print(k_from_log('runs/md-v2-trial/trainer/metrics.jsonl', time_key='training_s', clock_start=0.0)['arithmetic'])"
./stop.sh runs/md-v2-trial
```

The line ends with K. Before you go on, the status screen must show training games with both kinds of sheets, a finite learning rate and no alerts.

- **"less than the 3600 s K is measured over":** wait and ask again.
- **"update numbers go backwards":** the trial was restarted. K cannot be counted from it. Start a new trial in another folder.
- **An alert, or no closed games:** do not launch the real run. See "When a run stops" below.

## 9. Launch V2

**Decides:** the real run. It starts from random weights, with a new random seed.

Use the number from step 8 in place of `196`:

```sh
.venv/bin/python -m vespasian.ops.launch --model models/md-v2.json --finalize --k 196
git add config/md-v2-run-config.json config/md-v2-run-config.hash.json
git commit -m "MD V2: the final run configuration"
git push origin main
git tag MD-V2
git push origin MD-V2
.venv/bin/python -m vespasian.ops.launch --model models/md-v2.json --dry-run
.venv/bin/python -m vespasian.ops.launch --model models/md-v2.json
```

A run only trains on code that is on `main`, so push and tag it first: the run is pinned to the tagged commit. The dry run must say `valid`. It starts nothing. The last command makes `runs/md-v2` and copies the committed code into it, so you can change the project
folder afterwards.

| It says | Do |
| --- | --- |
| `cannot be pinned` | commit or undo the changes it names, and build what it says is missing |
| `no longer gives the configuration that was made final` | the settings changed after `--finalize`. Undo that, or finalize and commit again |
| `sha256 ... is not the file` | the pack or the odds changed after the stamp. Take the committed ones back |
| `exists; a stopped final run resumes with` | the run is already there. Restart it as below |

At every self-test V2 also plays 500 games against the final V1 (`benchmark.gate_pairs`, 250 pairs): open sheets, V1's own teams. It is for the record only and
decides nothing. The run finds V1's file by the weights pinned in step 2, among the versions in `runs/final/versions`, so leave that folder where it is. The dry run names the file,
or says `WARNING` when it is not there or not the pinned one. Without it the run trains the same, and each self-test records why the match was skipped.
`./status.sh` shows the last three, for example `Check 7 against V1: 61.2% of 500 games (56.8 to 65.4)`. All of them are in `league.json`, under `checks`, as `benchmark`.

**To see how it is doing:** `./status.sh runs/md-v2`. **To stop it:** `./stop.sh runs/md-v2`. **To go on after a stop, a crash or a restart of the Mac:**

```sh
./start.sh runs/md-v2
```

It goes on from the last save, at most about 10 minutes back, with the same teams and sheets for every game that is played again.

### Adding teams while it trains

```sh
.venv/bin/python -m vespasian.league.teampool add runs/md-v2 FILE
```

No stop, no new settings. The file has one team a line: `{"packed": "<Showdown's packed team>", "weight": 1.0}`. The weight says how often a team is drawn compared with the others of its
file, so it is also what gives a rare Pokémon its minimum. The command checks every team with Showdown's validator, and refuses the whole file when a team is illegal or already there, or when
one of the 289 Pokémon is missing. Training draws from the new teams from its next batch of 512 games, and `./status.sh runs/md-v2` then says `Added teams: ... in use`.

- The new teams share the `top` part of `teams.mix` with the starting pack, each file as often as it has teams. The other parts of the mix stay as they are.
- Self-tests stay on the starting pack's held-out teams, so their results can be compared from the first to the last.
- The odds of spreads and sets that V2 reads stay those of the starting pack. Another run can be started with odds from all teams.
- `runs/md-v2/teams` holds the added teams, and `used.json` there says from which game each file was used. Don't change or delete anything in it: after a crash the run
  plays the same games with the same teams.

### When a run stops

- `./status.sh runs/md-v2` lists the alerts. They are files in `runs/md-v2/alerts`.
- **After a crash** the supervisor starts the run again by itself. After 5 crashes in 10 minutes it stops and writes an alert.
- **A stop on purpose** (plateau, full disk, a safety check) is never restarted by itself. Read the alert first.
- **A "plateau" stop is the normal end:** 20 self-tests (gate checks) in a row without a new best iteration (`gate.plateau`).
- **`slice:open` or `slice:closed` in a failed check:** the iteration beat the best one overall, but had less than 45% with that kind of sheets. It does
  not count towards the 20 misses of a plateau.
- **A `slice_floor` stop:** 12 checks in a row failed on a kind of sheets only. The run stops and writes an alert. V2 learns one kind at the cost of the other.
  Read the checks in `league.json`, and decide whether to change the share of closed games (`sheets`) or the floor (`gate.slice_floor`), or to take the best iteration as it is.
  Starting the same run again only gives it one more check.
- **A `crash_loop` alert that says "an evaluation game could not be played":** one game failed 4 times. Do not start the run again, it would stop at the
  same game. The alert names the game's record. Keep that file: the fix needs it.

## 10. The benchmark

**Decides:** whether V2 is published. It needs at least 550 of 1,000 points against the final V1: open sheets, V1's own teams, none used in V2's training.

**First: does V1 still play as it did?** V2's code reads some positions more correctly than the code V1 learned with. This compares V1's choices in 5,000
positions.

```sh
.venv/bin/python -m vespasian.league.choices --version-file $JUDGE --old runs/final/code --out runs/benchmark/md-v1-choices.json
```

- **`WITHIN THE LIMIT`** (exit code 0): go on.
- **`ABOVE THE LIMIT`** (exit code 1): V1 would choose something else in more than 1 of 100 decisions. Decide before the match whether it is still a fair
  opponent, and write the number and the decision down.
- **`refused`** (exit code 2): it names the reason. Play nothing before it works.

**Nobody chooses the games.** The match's seed is worked out from the two models. Play it once, when the run has ended, with the run's best iteration. Another
iteration is another try, and the report lists the earlier ones. Give each its own folder in `runs/benchmark`, and keep them all.

This prints the number of V2's best iteration:

```sh
.venv/bin/python -c "import json; print(json.load(open('runs/md-v2/league.json'))['best'])"
```

Put it in place of `M`, make sure `git status` shows no changes, and play the match:

```sh
MODEL=runs/md-v2/iterations/IM.pt
.venv/bin/python -m vespasian.league.benchmark --model $MODEL --settings models/md-v2.json --opponent $JUDGE --opponent-settings models/md-v1.json --out runs/benchmark/md-v2-IM --also pack
.venv/bin/python -m vespasian.league.benchmark --check runs/benchmark/md-v2-IM
```

If it stops, the same command goes on where it was. `--also pack` plays a second match on V2's own held-out teams. It helps to understand a result and decides nothing.

| Verdict | `--check` exits with | Do |
| --- | --- | --- |
| PASS | 0 | publish (step 11) |
| FAIL | 1 | do not publish. Write the score down. The second match shows whether V2 is weak, or only weak on V1's teams |
| refused | 2 | nothing was played or changed. Read the reason: another file, other code |
| NOT VALID | 3 | do not publish, whatever the score. Every reason is listed. Find the cause before you plan another match, and record both |

## 11. Publish, only after a PASS

**MD V2 is published without one:** the owner's exception of 2026-12-30 ([decisions.md](decisions.md)). It skips step 10 and the command below, and goes
straight to [release/mac-checklist.md](release/mac-checklist.md).

```sh
.venv/bin/python -m vespasian.league.benchmark --check runs/benchmark/md-v2-IM && .venv/bin/python -m vespasian.league.export --version-file $MODEL --out .cache/models/md-v2.safetensors --settings models/md-v2.json
```

The export runs only when the check says PASS. Then follow [release/mac-checklist.md](release/mac-checklist.md) from its step 7 with this file: play it, fill in a model card like
[V1's](release/model-card.md), and upload the model. Whoever plays it needs this repository at this commit or later, because the odds in `data/packs/md-v2` belong
to the model. The bot refuses the file when they are missing or changed.

To let the Showdown bot play it by name, add a line to `showdown-live/models.json`: `"MD-V2": "runs/md-v2"`. The first model in that file is the default.

## Making V3

This was written before MD V3 and shows how to make any next model. MD V3 itself took a shorter way: it has no pack of its own, but MD V2's teams and odds
(`data/packs/md-v2/`), and no judge. Its settings are in `models/md-v3.json`, with reasons in [decisions.md](decisions.md#v3s-settings-file-2027-01-01).

A new model is a settings file and data. No code changes. `tests/v2/test_next_model.py` takes a stand-in `md-v3` through the odds, the stamp, a real configuration, a
small training run and a benchmark against a stand-in V2.

**These files change, and no others:**

| File | What |
| --- | --- |
| `models/md-v3.json` | a copy of `models/md-v2.json` with the changes below |
| `data/packs/md-v3/` | the new pack and its odds, made by steps 2 to 5 with V2's best iteration as `$JUDGE` |
| `config/md-v3-run-config.json` and its hash file | written by `launch --finalize` |
| `showdown-live/models.json` | one line, so that the bot can play it |

**In the settings file:**

| Key | For V3 |
| --- | --- |
| `name`, `release` | `md-v3`, `Vespasian MD V3` |
| `pool.universe`, `teams.pack`, `odds.buckets`, `odds.sets` | the same file names under `data/packs/md-v3`. Set every `..._sha256` to `null`; `stamp` fills them |
| `builder` | MD V2's says `"origin": "import"`: a file of teams. Keep that for another file, with `teams_sha256` `null`, and skip the `builder.judge` rows below. For a search that V2 judges, put the block of `SEARCH` in `tests/v2/packs.py` in its place |
| `builder.judge` | `md-v2`. The search then shows the judge V2's own inputs, with V2's spread odds, which it reads from `models/md-v2.json` |
| `builder.judge_weights_sha256` | `null`; step 2's `stamp --judge` fills it |
| `builder.judge_pool` | `all`, because V2 knows every Pokémon |
| `builder.judge_sheets` | `open` as for V2, or `closed` to rate teams as they are played with hidden sheets |
| `benchmark.opponent`, `benchmark.teams` | `md-v2`, `pack:data/packs/md-v2/pack.json.gz` (the opponent's own teams) |
| `benchmark.opponent_weights_sha256` | `null`; step 2's `--pin-opponent` fills it |
| `benchmark.sheets` | `open`, `closed` or `mixed` |
| `benchmark.gate_pairs` | pairs that every self-test also plays against the opponent, for the record only. Its file is looked for in `runs/<opponent>`. `0` or left out: none |
| `benchmark.gate_also` | more published models for the same self-tests: a list of `{"opponent", "opponent_weights_sha256", "teams", "sheets"}`, `gate_pairs` pairs each |
| `gate.plateau` | misses in a row that stop the run. Left out: 12 |
| `gate.min_gain` | a second stop rule, `{"points": 20, "doublings": 2, "first_games": 1000000, "checks": 5}`: stop when 2 doublings in a row of the training games each raised the rating by less than 20 points. Measured from `first_games` on, each time over the last 5 self-tests. Whichever stop rule fires first ends the run, so raise `gate.plateau` too. Left out: no such rule |
| `gate.first_updates` | the updates before each of the first self-tests, `[170, 170, 330, 670, 670]` say; the run's K before every later one. Early self-tests give a run its first past iterations soon. Left out: K before each |
| `gate.record_every` | 3 has only one self-test in 3 play the two bots and the published models, counted from the last of the first ones. Those games decide nothing. A promoted iteration always meets the bots. Left out: every self-test |
| `ppo.passes`, `ppo.accumulate` | how often each batch is learned from (2, or 1), and how many groups of 512 decisions make one learning step. Left out: 2 and 1. With `accumulate` 2 a step has 1,024 decisions and needs no more graphics memory; `batch_size` must be whole steps |
| `ppo.keep` | the share of each batch's decisions that is learned from, 0.25 to 1, taken to the nearest whole learning step (0.6 of 8,192 in steps of 1,024 is 5 steps, 62.5%). The ones that teach most are picked, and each counts by how likely it was to be picked, so the average step is the whole batch's. `batch_size` still counts all of them; `samples` in the metrics counts the ones learned from. Left out: 1, all of them |
| `ppo.minibatch` | how many decisions the GPU takes at once, 512 or 1,024. A step is `accumulate` times this many. `minibatch` 1024 with `accumulate` 1 learns like 512 with 2, about 4 to 5% faster on the M1 with `fast_gpu`, and needs more graphics memory. Left out: 512 |
| `ppo.lr_schedule` | `fixed` with only `lr` (`target_kl`, `lr_min`, and `lr_max` `null`) for a steady learning rate; `adaptive` as MD V2 has it |
| `opponent_mix` | `past_share`: the share of games against past versions. `max_loaded`: how many of them at a time. Optional: `half_life`, games against a version after which an old result counts half (left out: all count alike); `floor`, the least weight of a version the model beats (left out: 0.05; lower sends more games to the ones that still win); `redraw_every`, past games between two choices of the loaded versions (left out: 50; raise it with `games_in_flight`) |
| `speed` | `actor_device` `cpu`: training moves are picked on the processor. `actor.rust`, with that: the model's pass for them runs in Rust (`chooser/`); the same scores up to rounding. `actor.half` beside it: most of it in half precision, for choosing moves only ([chooser.md](chooser.md)). `learner.flat_adam`: a faster way to do the same learning step. `learner.fast_gpu`: our own GPU kernels in the model, for learning and for picking moves when that is on the GPU too; the same numbers up to rounding. `learn_half`: learning in half precision; it needs `learner.scale_loss`, which keeps small gradients from being rounded away. It can be switched off, and on again, while a run trains (`ops.switch`). `games_in_flight`: training games at once (left out: 256). Without `actor_device` the GPU picks the moves, in larger batches the more games there are. `rust_game_threads`: training games are played in Rust by that many threads ([battles.md](battles.md#in-a-training-run)). `end_decided`, with that: [decided games end early](#ending-decided-games-early). Left out: the code's defaults |
| `start_from` | `null` for random weights, or V2's best iteration's file to go on from it |
| `teams.mix`, `teams.spreads`, `sheets`, `gate.slice_floor`, `ppo`, `builder` | whatever V3 should try |

Then use this page with `md-v3` for `md-v2`, and `md-v2` for `md-v1`. In step 3 the `verify` command also needs
`--judge-settings models/md-v2.json`, because it does not read V3's settings. A V2 file that is used as the judge without its settings is refused.

```sh
.venv/bin/python -m vespasian.models check models/md-v2.json
```

`check` on the new file names the first key that is wrong. Some values are fixed by the code (the prediction weight, the share of hidden names). Another value
there is refused by name, not ignored. These do need code: another regulation or Showdown version, new inputs for the model, another network, and another bar or number of
games for the benchmark (`benchmark.RULE`).

Looking ahead before a move is an optional `look_ahead` block in the same file. What it does, an example and what to try first: [look-ahead.md](look-ahead.md).

### Launching V3

`main` holds the settings, the tag is on that commit, and the Mac's folder is at it. Setup builds what is missing.
MD V3 was launched on 1 January 2027 from the tag `MD-V3`. Since then `models/md-v3.json` holds the [second stage's](#v3s-second-stage)
settings, so a new run from zero needs `ppo.keep` 0.75 and `ppo.lr` 0.0003 put back first.
After the second line, commit `config/md-v3-run-config.json` and its hash file.

```sh
.venv/bin/python -m vespasian.ops.bootstrap
.venv/bin/python -m vespasian.ops.launch --model models/md-v3.json --finalize --k 2000
.venv/bin/python -m vespasian.ops.launch --model models/md-v3.json --dry-run
./start.sh --new runs/md-v3 --model models/md-v3.json
```

A run that crashes, or stands still for 20 minutes, starts again by itself from its last save.

### Other settings while it trains

Commit the new `models/md-v3.json` to `main`, pull, and run these. `plan` shows what would change and changes nothing.

```sh
./stop.sh runs/md-v3
.venv/bin/python -m vespasian.ops.switch plan runs/md-v3 --commit HEAD --model models/md-v3.json
.venv/bin/python -m vespasian.ops.switch to runs/md-v3 --commit HEAD --model models/md-v3.json --reason "why"
./start.sh runs/md-v3
```

The run moves to the present code and settings and goes on from its save, under a new segment of its history. `--k N` changes the
updates between two self-tests. `switch undo runs/md-v3` goes back and keeps the training. The learning settings, the opponent mix, the stop
rules, and the speed settings may change. The model's shape, its inputs, teams, sheets, and the number of games in a self-test never do. The
run keeps its saved learning rate under the adaptive rule, so a new range must include it; with `fixed`, the new rate counts at once.
Faster code with the same settings needs only `python -m vespasian.ops.pin update runs/md-v3`, unless a Rust library was rebuilt from other
sources: then use the command above.

### V3's second stage

V3 starts with a steady learning rate of 0.0003 and learns from three in four decisions. That is right for a young model. Later it should
learn in smaller steps, from half of the decisions. This is one planned settings change, made once:

- **When:** `./status.sh runs/md-v3` says `Second stage: DUE`, from 1,000,000 training games on. An earlier sign in the
  log (`approx_kl` above 0.04 in most updates) held in the trials with `ppo.entropy_coef` 0.01, but not once in those with 0.02, V3's value.
- **What:** in `models/md-v3.json`, `ppo.keep` 0.5 and `ppo.lr` 0.0001. Nothing else. The file on `main` has held these since 1 January 2027.
- **How:** the commands above, with `--reason "second stage"`. The training is kept, and `switch undo` takes the change back.

### Ending decided games early

One more planned change, later: most training games stop once both players' estimates agree that one side wins with at least 95%
([battles.md](battles.md#in-a-training-run)). 1,000 games then take about 17% less time.

- **When:** `./status.sh runs/md-v3` says `Ending decided games early: DUE`, from 10,000,000 training games on. Before that a real run refuses it.
- **On:** in `models/md-v3.json`, add `"end_decided": 0.95` under `speed`. Nothing else. Then the commands above, with `--reason "end decided games early"`.
- **Off:** take that line out again, and the same commands. The training is kept. The status then says `DUE` again; leave it.

## Rehearse it on any machine

`tools/v2/smoke.sh` runs the whole chain with random weights: teams, pack, odds, a training run that is killed and goes on, the model file, the benchmark and a soak. It proves
that the parts fit together, nothing about strength. On a Linux machine without a GPU, run `tools/v2/cloud_env.sh` once before it.
