'use strict';
// TEST ONLY. The Node side of `python -m vespasian.verify phase-3` (vespasian/verify/phase3.py, U13): one job per
// process, each a thin call into a harness that already exists, printing one JSON line (engine/src/harness/cli.js).
// The Python side chooses the counts and seeds, runs several processes of a job at once, merges their results and
// applies the pass marks (vespasian/verify/thresholds3.py). Nothing here decides a pass mark.
//
// Every job's result carries `frozen` {format_id, showdown_commit} (check 3.0a: the format and the installed
// Showdown commit the job ran with) and, for a job that compares the calculator, `calc` {binding, mode, buildHash,
// addonPath, path} (3.0d production path, 3.17e binding, 3.21 build hash): the calculator is always the napi-rs
// addon loaded by engine/src/calc/binding.js in 'verify' mode, and every input reaches it through the state reader
// and pack.js.
//
// usage: node engine/src/harness/calc_verify.js --job <name> [--key value ...]
//   frozen                                     the frozen settings as the engine sees them
//   binding                                    3.17e: the handle every check runs through
//   scenarios                                  3.1a, 3.1d, 3.17b (Node side) and the scenario part of 3.15a
//   coverage                                   3.1b, 3.1c, 3.15c and the port list of 3.19d
//   games --games N --seed S [--progressPath p --check c --progressEveryS 60]
//                                              3.2a-d, 3.5d, 3.12d (engine/src/harness/calc_games.js run) and the
//                                              pool list for 3.2d
//   typechart                                  3.5c (calc_games.typechartCheck, exhaustive)
//   reference --checks N --seed S [...]        3.13c (engine/src/harness/calc_reference.js run)
//   planted --n N --seed S                     3.13b (engine/src/harness/calc_planted.js run, differential seed S)
//   diff --n N --seed S --start K [...]        3.14a-c, 3.14e and the 3.12 information (differential.js run, full
//                                              draw), with the per-value counts of 3.14e from each situation
//   state --points N --seed S --shard k --shards n [...]   3.15a, 3.15b (calc_state.js run)
//   narrow / state ... --illusion 1             the focused Illusion re-check (2026-12-21): every game holds an
//                                              Illusion user (harness/illusion_teams.js); summary gains `illusion`
//   pairs --pairs N --plantPairs M --seed S    3.15d (calc_state.js viewPairs, and the planted peek)
// Joined at the merge of U9, U11 and U13 (the checks those units built, run for real):
//   diff ... --guesses G                       3.14d: the first G situations of the chunk also compare every batched
//                                              spread guess (differential.js allGuesses, harness/calc_guesses.js)
//   speeddiff --n N --seed S --start K --guesses G [...]
//                                              3.4c (differential.js speed mode) and 3.16a on generated situations:
//                                              the first G situations also compare every bucket's Speed
//   speedscenarios                             3.4d (calc/scenarios/speed: fresh reference and calculator)
//   narrow --games N --seed S [--dumpPath p ...]   3.10b, 3.11a-c, 3.11f, 3.11g, 3.16a (real games), 3.16c; the dump
//                                              feeds vespasian/calc/probcheck.py (3.16b) (harness/calc_narrow.js run)
//   narrownamed                                3.11d (calc/scenarios/narrowing: calc_narrow.js runNamed)
//   viewpairs --pairs N --plantPairs M --seed S    3.11e (calc_narrow.js viewPairs, and its planted leak)
// Added in U10 (the fact groups, what-ifs, KO flags, the marker and the production fact path):
//   facts --positions N --seed S [--every K ...]   3.9a, 3.12a-c on real positions (harness/calc_facts.js positions)
//   purity --games N --seed S [...]            3.6b, 3.6c (harness/calc_purity.js replayOnOff, facts on and off)
//   processes --games N --seed S [...]         3.17a (calc_purity.js replayOnOff with facts on only: processes and
//                                              messages counted while facts are computed, children listed after)
//   statecheck --checks N --seed S [...]       3.6a (calc_purity.js stateChecks)
//   determinism --decisions N --share k --seed S --common C [...]   3.17c (calc_purity.js determinism: digests)
//   factpath                                   3.0e: a fresh Node process that loads engine/src/calc/index.js only
//                                              lists its module cache (this job spawns it; nothing else is loaded)

const fs = require('node:fs');
const path = require('node:path');
const {main} = require('./cli');
const {FORMAT_ID} = require('../config');
const {installedShowdownCommit} = require('../format');

const ROOT = path.resolve(__dirname, '..', '..', '..');

function frozen() {
	return {format_id: FORMAT_ID, showdown_commit: installedShowdownCommit(ROOT)};
}

let CALC = null;
function calculator() {
	if (!CALC) CALC = require('../calc/binding').load({mode: 'verify'});
	return CALC;
}

function calcInfo(calc = calculator()) {
	return {binding: calc.binding, mode: calc.mode, buildHash: calc.buildHash(), addonPath: calc.addonPath,
		planted: !!calc.planted, path: 'production'};
}

function int(args, key, {min = 0, required = true} = {}) {
	const v = args[key];
	if (v === undefined && !required) return undefined;
	if (!Number.isInteger(v) || v < min) throw new Error(`--${key} must be an integer >= ${min} (got ${JSON.stringify(v)})`);
	return v;
}

// ---------------------------------------------------------------------------------------------------------
// 3.1a, 3.1d, 3.17b (Node side), 3.15a (scenario states)

function scenarios() {
	const util = require('node:util');
	const scen = require('../calc/scenarios');
	const {Reference} = require('../reference/damage');
	const {compareDamage, Tally} = require('../calc/compare');
	const {compareInputToBattle} = require('./calc_state');
	const calc = calculator();
	const all = scen.loadAll();
	const tally = new Tally();
	const dealtTally = new Tally();
	const byCategory = {};
	const names = new Set();
	const out = {count: all.length, duplicates: [], badLength: [], failed: [], failedDealt: [], notComputed: [],
		drift: [], stateMismatches: [], inputDrift: [], errors: []};
	for (const s of all) {
		byCategory[s.category] = (byCategory[s.category] || 0) + 1;
		if (names.has(s.name)) out.duplicates.push(s.name);
		names.add(s.name);
		if (s.expected.kind === 'damage' && !(s.expected.rolls.length === 16 && s.expected.critRolls.length === 16)) {
			out.badLength.push(s.name);
		}
		const q = {attacker: s.attacker, target: s.target, move: s.move, hit: s.hit || 1};
		try {
			// 3.1a: the committed expected values against the calculator, through the binding (and the values after
			// Showdown's damage step, as U8 added)
			const got = calc.damage(s.input, q);
			const c = compareDamage(s.expected, got);
			tally.add(c, c.counted && c.equal ? null : {name: s.name});
			if (c.notComputed) out.notComputed.push(s.name);
			else if (!c.counted || !c.equal) out.failed.push(s.name);
			const d = compareDamage(s.expected, got, {dealt: true});
			dealtTally.add(d, d.counted && d.equal ? null : {name: s.name});
			if (!d.notComputed && (!d.counted || !d.equal)) out.failedDealt.push(s.name);
			// 3.1d: a fresh run of the reference on the rebuilt scenario equals the committed values
			const {battle, game, attacker, target, move, hit} = scen.rebuild(s);
			const r = new Reference(battle).damage({attacker, target, move, hit});
			const diff = ['kind', 'rolls', 'critRolls', 'dealt', 'critDealt', 'typeMod', 'accuracy']
				.filter(k => !util.isDeepStrictEqual(r[k], s.expected[k]));
			if (diff.length) out.drift.push({name: s.name, fields: diff});
			// 3.15a at every scenario state: a fresh read equals the battle field by field, and the committed input
			const side = s.attacker.slice(0, 2);
			const fresh = game.factInput(side, {trueSpreads: true});
			const m = compareInputToBattle(fresh, battle, side, {trueSpreads: true}).mismatches;
			if (m.length) out.stateMismatches.push({name: s.name, fields: m.slice(0, 5)});
			if (!util.isDeepStrictEqual(JSON.parse(JSON.stringify(fresh)), s.input)) out.inputDrift.push(s.name);
		} catch (e) {
			out.errors.push({name: s.name, message: String(e && e.message || e)});
			tally.error(e, {name: s.name});
		}
	}
	const megaStab = all.some(x => x.category === 'stab' && /mega/i.test(x.name));
	for (const k of ['failed', 'failedDealt', 'notComputed', 'drift', 'stateMismatches', 'inputDrift', 'errors']) {
		out[`${k}Count`] = out[k].length;
		out[k] = out[k].slice(0, 50);
	}
	return {...out, categories: scen.CATEGORIES.slice(), byCategory, megaStab, tally: tally.summary,
		dealt: dealtTally.summary, calc: calcInfo(calc), frozen: frozen()};
}

// ---------------------------------------------------------------------------------------------------------
// 3.1b, 3.1c, 3.15c, 3.19d

function coverage() {
	const cov = require('./calc_coverage');
	const table = JSON.parse(fs.readFileSync(path.join(ROOT, 'calc/data/handler-table.json'), 'utf8'));
	const sources = JSON.parse(fs.readFileSync(path.join(ROOT, 'calc/data/sources.json'), 'utf8'));
	const c = cov.coverage();
	const byStatus = {};
	for (const r of table.rows) byStatus[r.status || '(none)'] = (byStatus[r.status || '(none)'] || 0) + 1;
	const notAffectingNoReason = table.rows.filter(r => r.status === 'not_affecting' && !(r.reason && String(r.reason).trim()))
		.map(r => `${r.kind}:${r.id}`);
	const notComputedList = table.rows.filter(r => r.status === 'not_computed')
		.map(r => ({row: `${r.kind}:${r.id}`, cause: r.cause || r.reason || null}));
	const {showdownState} = require('../calc/manifest');
	const installed = showdownState(Object.keys(sources.files || {}));
	const sourceDiffs = Object.keys(sources.files || {}).filter(f => installed.files[f] !== sources.files[f]);
	return {
		required: c.required.length, missing: c.missing, coveredRows: Object.keys(c.covered).length,
		rows: table.rows.length, byStatus, notAffectingNoReason, notComputedList,
		reviewProblems: cov.reviewProblems(), fieldsMissing: cov.fieldsMissing(),
		tableRows: table.rows.map(r => ({kind: r.kind, id: r.id, status: r.status || null, source: r.source || null})),
		sources: {showdown_commit: sources.showdown_commit, files: Object.keys(sources.files || {}).sort()},
		installedCommit: installed.showdown_commit, sourceDiffs, frozen: frozen(),
	};
}

// ---------------------------------------------------------------------------------------------------------
// 3.2a-d, 3.5d, 3.12d; 3.5c

async function games(args) {
	const {run} = require('./calc_games');
	const {loadTable} = require('../spreads');
	const calc = calculator();
	const r = await run({games: int(args, 'games', {min: 1}), seed: int(args, 'seed'), calculator: calc,
		progressPath: args.progressPath || null, progressEveryS: args.progressEveryS || 60, check: args.check || '3.2'});
	return {...r, poolList: [...loadTable().pool].sort(), calc: calcInfo(calc), frozen: frozen()};
}

function typechart() {
	const {typechartCheck} = require('./calc_games');
	const calc = calculator();
	return {...typechartCheck({calculator: calc}), calc: calcInfo(calc), frozen: frozen()};
}

// ---------------------------------------------------------------------------------------------------------
// 3.13c, 3.13b

function reference(args) {
	const {run} = require('./calc_reference');
	const r = run({checks: int(args, 'checks', {min: 1}), seed: int(args, 'seed'), progressPath: args.progressPath || undefined,
		progressEveryS: args.progressEveryS || 60, check: args.check || '3.13c', runSeed: int(args, 'seed'),
		buildHash: args.buildHash || undefined});
	return {...r, frozen: frozen()};
}

function planted(args) {
	const {run} = require('./calc_planted');
	const r = run({differentialN: int(args, 'n', {min: 1}), differentialSeed: int(args, 'seed')});
	const calc = require('../calc/binding').load({mode: 'verify', planted: true});
	return {...r, planted: {binding: calc.binding, buildHash: calc.buildHash(), planted: !!calc.planted}, frozen: frozen()};
}

// ---------------------------------------------------------------------------------------------------------
// 3.14a-c, 3.14e (per-value counts), 3.12 information

/** The values 3.14e asks for, from the generator's own lists (differential.js pools()): names only. */
function valueList() {
	const {pools} = require('../calc/gen/differential');
	const P = pools();
	const v = [];
	for (const stat of ['atk', 'def', 'spa', 'spd', 'spe', 'accuracy', 'evasion']) {
		for (let s = -6; s <= 6; s++) v.push(`boost:${stat}:${s}`);
	}
	for (const w of P.weathers) v.push(`weather:${w}`);
	for (const t of P.terrains) v.push(`terrain:${t}`);
	for (const sc of ['reflect', 'lightscreen', 'auroraveil']) v.push(`screen:${sc}`);
	v.push('tailwind', 'trickroom');
	v.push('mega:attacker', 'mega:target', 'mega:heldNotEvolved', 'mega:none');
	v.push('targetsStanding:1', 'targetsStanding:2');
	v.push('item:held', 'item:usedUp', 'item:removed');
	v.push('ability:active', 'ability:suppressed', 'ability:changed');
	for (const st of P.statuses) v.push(`status:${st}`);
	for (const role of ['attacker', 'target']) for (const b of ['full', 'high', 'mid', 'low']) v.push(`hp:${role}:${b}`);
	v.push('spread:usage', 'spread:unusual', 'spread:extreme', 'species:otherRegMD');
	return v;
}

function hpBand(m) {
	if (!m || !m.maxhp) return null;
	if (m.hp >= m.maxhp) return 'full';
	if (m.hp * 2 > m.maxhp) return 'high';
	if (m.hp * 4 > m.maxhp) return 'mid';
	return 'low';
}

/** The 3.14e values present in one situation (each counted once per situation). */
function valuesOf(sit) {
	const d = sit.describe();
	const f = sit.features;
	const out = new Set();
	const bySlot = Object.fromEntries(d.mons.filter(Boolean).map(m => [m.slot, m]));
	const roles = {attacker: bySlot[d.attacker], target: bySlot[d.target]};
	for (const stat of ['atk', 'def', 'spa', 'spd', 'spe', 'accuracy', 'evasion']) {
		for (const m of [roles.attacker, roles.target]) if (m) out.add(`boost:${stat}:${m.boosts[stat] || 0}`);
	}
	if (d.weather) out.add(`weather:${d.weather}`);
	if (d.terrain) out.add(`terrain:${d.terrain}`);
	for (const conds of Object.values(d.sides)) {
		for (const c of conds) {
			if (['reflect', 'lightscreen', 'auroraveil'].includes(c)) out.add(`screen:${c}`);
			if (c === 'tailwind') out.add('tailwind');
		}
	}
	if (d.pseudoWeather.includes('trickroom')) out.add('trickroom');
	if (f.megaAttacker) out.add('mega:attacker');
	if (f.megaTarget) out.add('mega:target');
	if (f.megaHeldNotEvolved) out.add('mega:heldNotEvolved');
	if (!f.megaAttacker && !f.megaTarget && !f.megaHeldNotEvolved) out.add('mega:none');
	const foes = d.targetsStanding[d.attacker.startsWith('p1') ? 1 : 0];
	if (foes === 1 || foes === 2) out.add(`targetsStanding:${foes}`);
	if ((roles.attacker && roles.attacker.item) || (roles.target && roles.target.item)) out.add('item:held');
	if (f.itemUsedUp) out.add('item:usedUp');
	if (f.itemRemoved) out.add('item:removed');
	if ((roles.attacker && !roles.attacker.suppressed) || (roles.target && !roles.target.suppressed)) out.add('ability:active');
	if (f.abilitySuppressed) out.add('ability:suppressed');
	if (f.abilityChanged) out.add('ability:changed');
	for (const m of [roles.attacker, roles.target]) if (m && m.status) out.add(`status:${m.status}`);
	for (const [role, m] of Object.entries(roles)) {
		const b = hpBand(m);
		if (b) out.add(`hp:${role}:${b}`);
	}
	if (f.spreadUsage) out.add('spread:usage');
	if (f.spreadUnusual) out.add('spread:unusual');
	if (f.spreadExtreme) out.add('spread:extreme');
	if (f.otherSpecies) out.add('species:otherRegMD');
	return out;
}

function diff(args) {
	const {run} = require('../calc/gen/differential');
	const calc = calculator();
	const values = Object.fromEntries(valueList().map(k => [k, 0]));
	let valueErrors = 0;
	const r = run({n: int(args, 'n', {min: 1}), seed: int(args, 'seed'), start: int(args, 'start'), calculator: calc,
		allGuesses: int(args, 'guesses', {required: false}) || 0,
		progressPath: args.progressPath || null, progressEveryS: args.progressEveryS || 60, check: args.check || '3.14a',
		onResult: (index, cmp, sit) => {
			try {
				for (const k of valuesOf(sit)) if (k in values) values[k]++;
			} catch (e) {
				valueErrors++;
			}
		}});
	const handlerRows = JSON.parse(fs.readFileSync(path.join(ROOT, 'calc/data/handler-table.json'), 'utf8')).rows
		.filter(x => x.status === 'ported').map(x => `${x.kind}:${x.id}`);
	// 3.14b (U13): the ported rows about speed or order only are active in the generator's speed situations
	const speedOnlyRows = require('../calc/gen/differential').pools().speedOnlyRows;
	return {...r, values, valueErrors, portedRows: handlerRows, speedOnlyRows, calc: calcInfo(calc), frozen: frozen()};
}

// ---------------------------------------------------------------------------------------------------------
// 3.15a, 3.15b, 3.15d

function state(args) {
	const {run} = require('./calc_state');
	const r = run({points: int(args, 'points', {min: 1}), seed: int(args, 'seed'), shard: int(args, 'shard'),
		shards: int(args, 'shards', {min: 1}), progressPath: args.progressPath || null, progressEveryS: args.progressEveryS || 60,
		check: args.check || '3.15', runSeed: int(args, 'seed'), buildHash: calculator().buildHash(),
		examplesPath: args.examplesPath || null, illusion: args.illusion === true || args.illusion === 1});
	return {...r, calc: calcInfo(), frozen: frozen()};
}

function pairs(args) {
	const {viewPairs} = require('./calc_state');
	const seed = int(args, 'seed');
	const r = viewPairs({pairs: int(args, 'pairs', {min: 1}), seed});
	const plant = viewPairs({pairs: int(args, 'plantPairs', {min: 1}), seed, plant: 'peek'});
	return {pairs: r, plant, frozen: frozen()};
}

// ---------------------------------------------------------------------------------------------------------
// 3.4c, 3.4d, 3.16a (generated: bucket Speeds) (U9; joined at the merge)

function speeddiff(args) {
	const {run} = require('../calc/gen/differential');
	const calc = calculator();
	const r = run({n: int(args, 'n', {min: 1}), seed: int(args, 'seed'), start: int(args, 'start'), mode: 'speed', calculator: calc,
		allGuesses: int(args, 'guesses', {required: false}) || 0,
		progressPath: args.progressPath || null, progressEveryS: args.progressEveryS || 60, check: args.check || '3.4c'});
	return {...r, calc: calcInfo(calc), frozen: frozen()};
}

function speedscenarios() {
	const util = require('node:util');
	const scen = require('../calc/scenarios');
	const {referenceSpeeds} = require('../reference/speed');
	const calc = calculator();
	const all = scen.loadAll(path.join(ROOT, 'calc/scenarios/speed'));
	const out = {count: all.length, byTopic: {}, failed: [], drift: [], errors: []};
	for (const x of all) {
		out.byTopic[x.topic] = (out.byTopic[x.topic] || 0) + 1;
		try {
			const {battle} = scen.rebuild(x);
			if (!util.isDeepStrictEqual(referenceSpeeds(battle), x.expected)) out.drift.push(x.name);
			if (!util.isDeepStrictEqual(calc.speeds(x.input), x.expected)) out.failed.push(x.name);
		} catch (e) {
			out.errors.push({name: x.name, message: String(e && e.message || e)});
		}
	}
	return {...out, calc: calcInfo(calc), frozen: frozen()};
}

// ---------------------------------------------------------------------------------------------------------
// 3.10b, 3.11a-g, 3.16a-c (U11; joined at the merge: narrowing reads U9's speed port)

async function narrow(args) {
	const {run} = require('./calc_narrow');
	const calc = calculator();
	const r = await run({games: int(args, 'games', {min: 1}), seed: int(args, 'seed'), calculator: calc,
		dumpPath: args.dumpPath || null, progressPath: args.progressPath || null, progressEveryS: args.progressEveryS || 60,
		check: args.check || '3.11', illusion: args.illusion === true || args.illusion === 1});
	return {...r, calc: calcInfo(calc), frozen: frozen()};
}

function narrownamed() {
	const {runNamed, TOPICS} = require('./calc_narrow');
	const calc = calculator();
	const dir = path.join(ROOT, 'calc/scenarios/narrowing');
	const files = fs.readdirSync(dir).filter(f => f.endsWith('.json')).sort();
	const out = {count: files.length, topics: TOPICS.slice(), byTopic: {}, failed: [], passedCount: 0};
	for (const f of files) {
		const sc = JSON.parse(fs.readFileSync(path.join(dir, f), 'utf8'));
		out.byTopic[sc.topic] = (out.byTopic[sc.topic] || 0) + 1;
		const r = runNamed(sc, {calculator: calc});
		if (r.passed) out.passedCount++;
		else if (out.failed.length < 50) out.failed.push({name: sc.name, details: JSON.stringify(r.details).slice(0, 1500)});
		else out.failed.push({name: sc.name});
	}
	return {...out, calc: calcInfo(calc), frozen: frozen()};
}

function viewpairs(args) {
	const {viewPairs} = require('./calc_narrow');
	const calc = calculator();
	const seed = int(args, 'seed');
	const r = viewPairs({pairs: int(args, 'pairs', {min: 1}), seed, calculator: calc});
	const plant = viewPairs({pairs: int(args, 'plantPairs', {min: 1}), seed, calculator: calc, plant: 'peek'});
	return {pairs: r, plant, calc: calcInfo(calc), frozen: frozen()};
}

// ---------------------------------------------------------------------------------------------------------
// U10: 3.9a, 3.12a-c (positions), 3.6a-c, 3.17a, 3.17c, 3.0e

function progressOf(args, check, target) {
	if (!args.progressPath) return null;
	const {ProgressWriter} = require('../calc/progress');
	return new ProgressWriter(args.progressPath, {check: args.check || check, runSeed: args.seed, target,
		buildHash: calculator().buildHash(), everyS: args.progressEveryS || 60});
}

/** A progress update; true when the writer was stopped at a checkpoint (its stop file exists: progress.js), which ends
 *  the harness's loop. */
function halt(prog, done, counts) {
	if (!prog) return false;
	prog.update(done, counts);
	return !!prog.stopped;
}

function facts(args) {
	const {positions} = require('./calc_facts');
	const n = int(args, 'positions', {min: 1});
	const prog = progressOf(args, '3.9a', n);
	const count = r => Object.values(r.problems).reduce((a, b) => a + b, 0);
	const r = positions({positions: n, seed: int(args, 'seed'), every: args.every || 5, calculator: calculator(),
		onProgress: (done, o) => halt(prog, done, {mismatches: count(o)})});
	if (prog) prog.close(r.positions, {mismatches: count(r)});
	return {...r, calc: calcInfo(), frozen: frozen()};
}

// (U12) 3.7's equivalence condition: the Rust fact assembly against the U10/U11 JavaScript form (calc_rustfacts.js)
function rustfacts(args) {
	const {run} = require('./calc_rustfacts');
	const games = int(args, 'games', {min: 1});
	const prog = progressOf(args, '3.7', games);
	const r = run({games, seed: int(args, 'seed'), calculator: calculator(),
		progress: p => halt(prog, p.games, {mismatches: p.mismatches})});
	if (prog) prog.close(r.games, {mismatches: r.mismatches});
	return {...r, calc: calcInfo(), frozen: frozen()};
}

function purityRun(args, off, check) {
	const {replayOnOff} = require('./calc_purity');
	const n = int(args, 'games', {min: 1});
	const prog = progressOf(args, check, n);
	const r = replayOnOff({games: n, seed: int(args, 'seed'), off, calculator: calculator(),
		onProgress: (done, o) => halt(prog, done, {mismatches: off ? done - o.identical : 0})});
	if (prog) prog.close(r.games, {mismatches: off ? r.games - r.identical : 0});
	return {...r, calc: calcInfo(), frozen: frozen()};
}

function statecheck(args) {
	const {stateChecks} = require('./calc_purity');
	const n = int(args, 'checks', {min: 1});
	const prog = progressOf(args, '3.6a', n);
	const r = stateChecks({checks: n, seed: int(args, 'seed'), calculator: calculator(),
		onProgress: (done, o) => halt(prog, done, {mismatches: done - o.unchanged})});
	if (prog) prog.close(r.checks, {mismatches: r.checks - r.unchanged});
	return {...r, calc: calcInfo(), frozen: frozen()};
}

function determinism(args) {
	const {determinism: run} = require('./calc_purity');
	const n = int(args, 'decisions', {min: 1});
	const common = int(args, 'common', {required: false}) || 0;
	const prog = progressOf(args, '3.17c', n + common);
	const r = run({decisions: n, share: int(args, 'share'), seed: int(args, 'seed'), common, calculator: calculator(),
		onProgress: done => prog && prog.update(done)});
	if (prog) prog.close(r.decisions + (r.common ? r.common.decisions : 0));
	return {...r, pid: process.pid, calc: calcInfo(), frozen: frozen()};
}

function factpath() {
	const {spawnSync} = require('node:child_process');
	const code = `require(${JSON.stringify(path.join(ROOT, 'engine/src/calc/index'))});
		process.stdout.write(JSON.stringify(Object.keys(require.cache)));`;
	const r = spawnSync(process.execPath, ['-e', code], {encoding: 'utf8', cwd: ROOT});
	if (r.status !== 0) throw new Error(`the fresh process failed: ${r.stderr}`);
	const loaded = JSON.parse(r.stdout).map(p => path.relative(ROOT, p).split(path.sep).join('/'));
	return {loaded, frozen: frozen()};
}

const JOBS = {
	frozen: () => ({frozen: frozen()}),
	binding: () => ({calc: calcInfo(), addonExists: fs.existsSync(calculator().addonPath), frozen: frozen()}),
	scenarios, coverage, games, typechart, reference, planted, diff, state, pairs,
	speeddiff, speedscenarios, narrow, narrownamed, viewpairs,
	facts, purity: args => purityRun(args, true, '3.6b'), processes: args => purityRun(args, false, '3.17a'), statecheck,
	determinism, factpath, rustfacts,
};

/** Checkpoint stop: the job's own summary of the part it ran, marked with where and why it stopped. */
function markStopped(r) {
	const stop = require('../calc/progress').stopInfo();
	return stop && r && typeof r === 'object' ? {...r, stoppedEarly: stop} : r;
}

function runJob(args) {
	const job = JOBS[args.job];
	if (!job) throw new Error(`unknown job ${JSON.stringify(args.job)} (jobs: ${Object.keys(JOBS).join(', ')})`);
	const r = job(args);
	return r && typeof r.then === 'function' ? r.then(markStopped) : markStopped(r);
}

module.exports = {runJob, valueList, valuesOf, JOBS};
if (require.main === module) main(runJob);
