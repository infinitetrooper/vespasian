'use strict';
// Formal run (docs/verification/phase-3.md): the narrowing harness's reference cache keyed by the wrong forme.
//
// Found by the clean formal call's narrowing job 3.11 shard s28 (run seed 3726142613, game 8, turn 5): p1's
// Aerodactyl used Dual Wingbeat on p2's Aegislash-Blade (37/162 HP, shown 22%); hit 1 left it at 5% and hit 2
// knocked it out. refMismatch 1: the calculator kept Aegislash's bucket 13, the reference ruled it out.
//
// The calculator was right. The reference harness (engine/src/harness/calc_narrow.js referenceKept) computes each
// distinct case once: a case's key is the value of every field the reference read (RefCases), with the values
// taken from `spreadStats(ctx.species, spread)`. ctx.species was the hidden Pokémon's species read from the live
// battle AFTER the move action, but the reference evaluates the copy taken at the action's START. Here the
// Aegislash fainted on hit 2, and Showdown reverts a fainted Pokémon to its base forme (pinned Showdown,
// sim/battle.ts faintMessages: pokemon.clearVolatile(false); sim/pokemon.ts clearVolatile:
// this.setSpecies(this.baseSpecies)), so the key's storedStats.def came from Aegislash (Shield, base Defense 140)
// while the copy read Aegislash-Blade's (base Defense 50; Stance Change, data/abilities.ts stancechange
// formeChange to 'Aegislash-Blade'; Pokemon.setSpecies computes the stored stats from the current forme's base
// stats). Two members of bucket 13 with the same Shield Defense and different Blade Defense (Hardy
// 30/0/18/0/18/0 and Relaxed 32/0/2/0/0/32, both 178 as Shield, 88 and 79 as Blade) shared one cached answer, and
// the Relaxed spread (the one that explains the 5%) was ruled out with Hardy's values.
//
// Fix: the harness takes the species from the action's start (the forme the copy evaluates), and the cache key
// checks itself: a case whose first read of a field differs from the key's value for it (a forme changed during
// the computation, or any other case where the key's values are not what the copy read) is keyed by the whole
// spread (nature and every Stat Point), which decides every value the copy can read. A key guard (checkKeyStats,
// verify round 1) also compares the key's stats with the copy's own for the guessed Pokémon as it starts, and throws
// a harness error when they differ, so a key made for the wrong forme is loud, never a quiet wrong verdict.

const test = require('node:test');
const assert = require('node:assert/strict');
const odds = require('../src/calc/odds');
const {buildSituation} = require('../src/calc/gen/situation');
const {referenceKept, playScenario, scenarioPath} = require('../src/harness/calc_narrow');

const IVS = {hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31};
const set = (species, moves, {item = '', ability = 'Run Away', nature = 'Serious', evs = {hp: 2, atk: 32, def: 0, spa: 0, spd: 0, spe: 32}} = {}) =>
	({name: '', species, item, ability, moves, nature, gender: '', evs: {...evs}, ivs: {...IVS}, level: 50});
const FILL = [set('Pikachu', ['Protect', 'Swords Dance']), set('Raichu', ['Protect', 'Swords Dance'])];
// the formal game's two sets (the Aegislash's spread is the truth there: Adamant 27/32/0/0/0/7, in bucket 12)
const aero = set('Aerodactyl', ['Dual Wingbeat', 'Protect'], {item: 'Focus Sash', ability: 'Unnerve', nature: 'Jolly',
	evs: {hp: 2, atk: 32, def: 0, spa: 0, spd: 0, spe: 32}});
const aeg = set('Aegislash', ['Shadow Sneak', 'Swords Dance'], {item: 'Life Orb', ability: 'Stance Change', nature: 'Adamant',
	evs: {hp: 27, atk: 32, def: 0, spa: 0, spd: 0, spe: 7}});
// turn 1: my side protects, their Aegislash's Shadow Sneak is blocked (Stance Change: Blade forme, no Life Orb
// recoil); turn 2: my Aerodactyl's Dual Wingbeat into the Aegislash-Blade at 37 HP: hit 1 to 5%, hit 2 knocks it out
const setup = seed => ({seed, p1: [aero, FILL[0], ...FILL], p2: [aeg, FILL[1], ...FILL], steps: [{op: 'hp', slot: 'p2a', hp: 37}]});
const choices = [{p1: 'move 2, move 1', p2: 'move 1 1, move 1'}, {p1: 'move 1 1, move 1', p2: 'move 2, move 1'}];

const calc = () => require('../src/calc/binding').load({mode: 'verify'});

test('hunt 3: Dual Wingbeat into an Aegislash-Blade that faints on hit 2: the reference keeps what the calculator keeps', () => {
	const sc = {name: 'found_hunt3', setup: setup(6), choices};
	const {events, tally, game} = playScenario(sc, {mode: 'calc', calculator: calc()});
	const log = game.battle.log.join('\n');
	assert.match(log, /-formechange\|p2a: Aegislash\|Aegislash-Blade/);
	assert.match(log, /-damage\|p2a: Aegislash\|5\/100/);
	assert.match(log, /faint\|p2a: Aegislash/);
	const hit = events.find(e => e.viewer === 'p1' && e.type === 'hit' && e.k === 0);
	assert.ok(hit, 'p1 observed its hit on the Aegislash');
	assert.ok(hit.after.includes(13), `bucket 13 kept (Relaxed 32/0/2/0/0/32 explains 5%): ${JSON.stringify(hit.after)}`);
	assert.equal(tally.refMismatch, 0, JSON.stringify(tally.examples.refMismatch || []));
	assert.equal(tally.errors, 0, JSON.stringify(tally.errorExamples));
});

/** The battle copied at the start of p1a's turn-2 move action (as Watcher.before takes it), and the observation. */
function foundCase() {
	const {game} = buildSituation(setup(6));
	const battle = game.battle;
	let snap = null, shownBefore = null;
	const orig = battle.runAction;
	battle.runAction = function (action) {
		if (!snap && battle.turn === 2 && action.choice === 'move' && action.pokemon && action.pokemon.side.id === 'p1' &&
			action.pokemon.position === 0) {
			snap = JSON.stringify({...battle.toJSON(), log: []});
			shownBefore = odds.shown(battle.sides[1].active[0].hp, battle.sides[1].active[0].maxhp);
		}
		return orig.call(this, action);
	};
	for (const turn of choices) for (const side of ['p1', 'p2']) assert.ok(game.choose(side, turn[side]).ok);
	assert.ok(snap);
	const table = odds.loadTable();
	return {snap, battle, table, shownBefore};
}

function ctxOf({snap, battle, table, shownBefore}, species) {
	return {snap, battle, who: {slot: 'p2a'}, species, role: 'target', q: {attacker: 'p1a', target: 'p2a', move: 'dualwingbeat', hit: 1},
		obs: {kind: 'shown', before: shownBefore, after: [5, ''], crit: false}, table, row: 'Aegislash', pct: shownBefore[0], mark: shownBefore[1] || ''};
}

/** The same verdicts with no cache: every member at every HP computed on its own copy. */
function uncachedKept(fc, species, buckets) {
	const ctx = ctxOf(fc, species);
	ctx.cases = {lookup: () => undefined, store() {}, evaluations: 0, otherRandomExplored: 0};
	return referenceKept(ctx, buckets).kept;
}

test('hunt 3: the cached reference verdicts equal the uncached ones with the snapshot\'s forme; the wrong forme is refused by the key guard', () => {
	const fc = foundCase();
	const all = [...Array(fc.table.rows.Aegislash.length).keys()];
	const truth = uncachedKept(fc, 'Aegislash-Blade', all);
	assert.equal(truth[13], true, 'bucket 13 is consistent with 5% (Showdown\'s own values, no cache)');
	const got = referenceKept(ctxOf(fc, 'Aegislash-Blade'), all).kept;
	assert.deepEqual(got, truth, 'cached verdicts keyed with the snapshot\'s forme');
	// keyed with the live forme after the move (the formal run's fault): the key guard now stops it loudly as a
	// harness error instead of a quiet wrong verdict
	assert.throws(() => referenceKept(ctxOf(fc, 'Aegislash'), all), /reference narrowing: harness: key stats Aegislash .* differ from the copy's Aegislash-Blade/);
});

test('hunt 3: a forme change inside the computation (their Aegislash attacks: Shield to Blade) keeps cached = uncached', () => {
	// my Aerodactyl is the target of their Aegislash's Shadow Sneak; the copy at the action's start is Shield forme,
	// and Stance Change switches it to Blade before the damage step (the copy's stored stats are written again)
	const {game} = buildSituation({seed: 3, p1: [aero, FILL[0], ...FILL], p2: [aeg, FILL[1], ...FILL], steps: []});
	const battle = game.battle;
	let snap = null;
	const orig = battle.runAction;
	battle.runAction = function (action) {
		if (!snap && action.choice === 'move' && action.pokemon && action.pokemon.side.id === 'p2' && action.pokemon.position === 0) {
			snap = JSON.stringify({...battle.toJSON(), log: []});
		}
		return orig.call(this, action);
	};
	assert.ok(game.choose('p1', 'move 2, move 2').ok);
	assert.ok(game.choose('p2', 'move 1 2, move 1').ok);
	assert.ok(snap);
	assert.equal(JSON.parse(snap).sides[1].pokemon[0].species, '[Species:aegislash]');
	const table = odds.loadTable();
	const {SpreadReference} = require('../src/reference/spread');
	const q = {attacker: 'p2a', target: 'p1b', move: 'shadowsneak', hit: 1};
	// the loss is one of the true spread's own values
	const loss = new SpreadReference(snap, {slot: 'p2a'}, {nature: aeg.nature, evs: aeg.evs}).values(q).dealt[7];
	const base = {snap, battle, who: {slot: 'p2a'}, species: 'Aegislash', role: 'attacker', q, obs: {kind: 'exact', loss, crit: false},
		table, row: 'Aegislash', pct: 100, mark: ''};
	const all = [1, 11, 12, 13, 14]; // the smaller buckets (the truth is in 12): every member is computed without the cache
	const nc = {...base, cases: {lookup: () => undefined, store() {}, evaluations: 0, otherRandomExplored: 0}};
	const truth = referenceKept(nc, all).kept;
	assert.ok(Object.values(truth).some(x => x) && Object.values(truth).some(x => !x), JSON.stringify(truth));
	const cached = {...base};
	assert.deepEqual(referenceKept(cached, all).kept, truth, 'cached verdicts keyed with the snapshot\'s forme (Shield)');
	assert.ok(cached.cases.widened > 0, 'the key was widened to the whole spread (the copy read Blade stats)');
	// a key made for another forme than the copy's start is a harness error (the key guard)
	assert.throws(() => referenceKept({...base, species: 'Aegislash-Blade'}, all), /reference narrowing: harness: key stats/);
});

test('hunt 3: the found scenario file (calc/scenarios/narrowing/found_hunt3_*) runs clean', () => {
	const fs = require('node:fs');
	const {runNamed} = require('../src/harness/calc_narrow');
	const name = 'found_hunt3_dual_wingbeat_blade_faints';
	const sc = JSON.parse(fs.readFileSync(scenarioPath({name}), 'utf8'));
	const hit = sc.expected.events.find(e => e.viewer === 'p1' && e.type === 'hit' && e.k === 0);
	assert.ok(hit.after.includes(13), 'the scenario\'s Showdown answer keeps bucket 13');
	const r = runNamed(sc, {calculator: calc()});
	assert.ok(r.passed, JSON.stringify(r.details).slice(0, 2000));
});
