'use strict';
// Added at the merge of U9 (speed), U11 (buckets, ranges, probabilities, narrowing) and U13 (verify command)
// (decisions.md, "Made during build", rows "Phase 3 merge 2: ..."). Adds checks; no earlier test is changed.
//   - the speed interface (engine/src/calc/speedsource.js) now answers from U9's port: with a guessed spread set
//     on the hidden Pokémon it gives Showdown's own Speed and action speed (ReferenceSpeedSource, TEST ONLY);
//   - a move that reads Speed (Gyro Ball, Electro Ball) against a hidden spread: the read is tracked (track.rs),
//     so every bucket guess equals Showdown run with that spread, and the guaranteed range is 'not computed'
//     (two stats read, one outside the damage formula) rather than taken from one Speed;
//   - narrowing by turn order goes through the calculator, and is compared with the reference's keys (3.16a, 3.16c);
//   - the fact path's speed interface, odds and narrowing load no reference module (3.0e for these files).

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const {spawnSync} = require('node:child_process');
const {buildSituation} = require('../src/calc/gen/situation');
const {set, teams} = require('../tools/calc_scenarios');

const ROOT = path.resolve(__dirname, '..', '..');
let CALC = null;
const calc = () => (CALC ||= require('../src/calc/binding').load({mode: 'verify'}));

const fast = {hp: 2, atk: 32, def: 0, spa: 0, spd: 0, spe: 32};
const SETUPS = [
	['plain', []],
	['tailwind on the hidden side', [{op: 'side', side: 'p2', id: 'tailwind'}]],
	['Trick Room', [{op: 'pseudo', id: 'trickroom'}]],
	['paralysis and +2 Speed', [{op: 'status', slot: 'p2a', status: 'par'}, {op: 'boosts', slot: 'p2a', boosts: {spe: 2}}]],
	['rain with Swift Swim', [{op: 'weather', id: 'raindance'}]],
	['-3 Speed and Tailwind on the viewer\'s side', [{op: 'boosts', slot: 'p2a', boosts: {spe: -3}},
		{op: 'side', side: 'p1', id: 'tailwind'}]],
];

test('merge 2: the speed interface answers from U9\'s port and equals Showdown\'s own speed for every guessed Speed', () => {
	const {CalcSpeedSource} = require('../src/calc/speedsource');
	const {ReferenceSpeedSource} = require('../src/reference/spread');
	const src = new CalcSpeedSource(calc());
	let compared = 0;
	for (const [label, steps] of SETUPS) {
		const p1 = [set('Garchomp', ['Dragon Claw', 'Protect'], {evs: fast, nature: 'Jolly', item: 'Choice Scarf'}),
			set('Gengar', ['Shadow Ball', 'Sucker Punch'], {evs: fast, nature: 'Timid'})];
		const p2 = [set('Kingdra', ['Muddy Water', 'Protect'], {evs: fast, nature: 'Modest', ability: 'Swift Swim'}),
			set('Snorlax', ['Body Slam', 'Trick Room'], {evs: {hp: 32, def: 18, spd: 16}, nature: 'Brave'})];
		const {battle, game} = buildSituation(teams(p1[0], p1[1], p2[0], p2[1], steps));
		const input = game.factInput('p1'); // the viewer's own view: p2's stats are hidden
		const ref = new ReferenceSpeedSource(battle);
		const index = input.sides.p2.active[0];
		const truth = ['hp', 'atk', 'def', 'spa', 'spd', 'spe'].map(s => (s === 'hp' ? battle.sides[1].active[0].maxhp :
			battle.sides[1].active[0].storedStats[s]));
		// without a guess the hidden slot is 'not computed' (its stats are not in the player's view)
		assert.ok(src.speeds(input).speeds.p2a.notComputed, `${label}: hidden slot not computed without a guess`);
		for (const spe of [31, 58, 77, 100, 101, 133, 168, 200, 250]) {
			const stats = truth.slice();
			stats[5] = spe;
			const guess = {side: 'p2', index, slot: 'p2a', stats};
			const c = src.speeds(input, guess);
			const r = ref.speeds(null, guess);
			assert.equal(c.trickRoom, r.trickRoom, label);
			for (const slot of ['p1a', 'p1b', 'p2a']) {
				assert.deepEqual(c.speeds[slot], r.speeds[slot], `${label}: ${slot} with Speed ${spe}`);
				compared++;
			}
			const k = src.orderKeys(input, guess, ['p2a', 'p1a'], null, {p2a: 'muddywater', p1a: 'dragonclaw'});
			assert.equal(k.p2a.speed, r.speeds.p2a.actionSpeed, label);
			assert.equal(k.p1a.speed, r.speeds.p1a.actionSpeed, label);
			assert.equal(k.p2a.order, 200);
			assert.equal(k.p2a.priority, 0);
		}
	}
	assert.ok(compared >= 150, `${compared} slot speeds compared`);
});

test('merge 2: Gyro Ball and Electro Ball against a hidden spread: every bucket guess equals Showdown; the range is not computed', () => {
	const {compareGuesses} = require('../src/harness/calc_guesses');
	const odds = require('../src/calc/odds');
	const table = odds.loadTable();
	const cases = [
		// the viewer's Gyro Ball into a hidden target (the target's Speed is read), and the hidden attacker's
		['gyroball', 'p1a', 'p2a', []],
		['gyroball', 'p2a', 'p1a', [{op: 'side', side: 'p1', id: 'tailwind'}]],
		['electroball', 'p1b', 'p2b', [{op: 'status', slot: 'p2b', status: 'par'}]],
		['electroball', 'p2b', 'p1b', [{op: 'pseudo', id: 'trickroom'}]],
	];
	let compared = 0;
	for (const [move, attacker, target, steps] of cases) {
		const p1 = [set('Metagross', ['Gyro Ball'], {evs: {hp: 32, atk: 32, def: 2}, nature: 'Brave'}),
			set('Raichu', ['Electro Ball'], {evs: fast, nature: 'Timid'})];
		const p2 = [set('Metagross', ['Gyro Ball'], {evs: {hp: 32, atk: 20, def: 14}, nature: 'Relaxed'}),
			set('Raichu', ['Electro Ball'], {evs: {hp: 20, spa: 32, spe: 14}, nature: 'Modest'})];
		const {battle, game} = buildSituation(teams(p1[0], p1[1], p2[0], p2[1], steps));
		const input = game.factInput('p1');
		const request = {attacker, target, move, hit: 1};
		const pair = calc().hiddenPair(input, request, {row: null, range: true});
		assert.ok(pair.hidden, `${move} ${attacker}>${target}: the pair has a hidden Pokémon`);
		const r = pair.range;
		assert.ok(r && r.notComputed, `${move} ${attacker}>${target}: range not computed (${JSON.stringify(r)})`);
		assert.match(r.notComputed.cause, /2 stats/);
		const g = compareGuesses({calc: calc(), table, battle, input, request, anyRow: true});
		assert.equal(g.mismatches, 0, `${move} ${attacker}>${target}: ${JSON.stringify(g.examples)}`);
		assert.equal(g.notComputed, 0, `${move} ${attacker}>${target}: every guess computed`);
		compared += g.compared;
	}
	assert.ok(compared >= 40, `${compared} guesses compared`);
});

test('merge 2: narrowing by turn order goes through the calculator and equals the reference (3.16a speeds, 3.16c orders)', async () => {
	const r = await require('../src/harness/calc_narrow').run({games: 1, seed: 77});
	assert.equal(r.passed, true, JSON.stringify(r.examples));
	assert.ok(r.orders > 0, 'order observations were made');
	assert.equal(r.orderRef.compared, r.orders, 'every order observation was compared with the reference');
	assert.equal(r.orderRef.mismatches, 0);
	assert.ok(r.orderPriority.compared > 0);
	assert.equal(r.orderPriority.mismatches, 0);
	assert.ok(r.speedValues.compared > 0);
	assert.equal(r.speedValues.mismatches, 0);
	assert.equal(r.errors, 0);
});

test('merge 2: the speed interface, odds and narrowing load no reference module (fact path)', () => {
	const code = `
		require('./engine/src/calc/speedsource');
		require('./engine/src/calc/odds');
		require('./engine/src/calc/narrow');
		const bad = Object.keys(require.cache).filter(f => /[\\\\/]engine[\\\\/]src[\\\\/]reference[\\\\/]|@smogon/.test(f));
		process.stdout.write(JSON.stringify(bad));`;
	const out = spawnSync(process.execPath, ['-e', code], {cwd: ROOT, encoding: 'utf8'});
	assert.equal(out.status, 0, out.stderr);
	assert.deepEqual(JSON.parse(out.stdout), []);
});
