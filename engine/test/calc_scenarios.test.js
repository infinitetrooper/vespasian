'use strict';
// Checks 3.1a, 3.1d and the Node side of 3.17b (written before the code).
//
// The scenario suite lives in calc/scenarios/<category>/<name>.json, one file per scenario:
//   {name, category, setup: {p1, p2, seed, steps: [...]}, attacker, target, move, hit?,
//    input (the state reader's output, true spreads included), packed (pack.js's ints, for the Rust tests),
//    expected: {kind, rolls, critRolls, dealt, critDealt, typeMod, accuracy}}
// Expected values are produced by the reference (engine/tools/calc_scenarios.js), never typed by hand.
// engine/src/calc/scenarios.js:
//   CATEGORIES (the plan's list for 3.1); loadAll(dir = 'calc/scenarios') -> scenario[] (speed/ and
//   narrowing/ subfolders are separate suites, loaded with loadAll('calc/scenarios/speed') etc.)
//   rebuild(scenario) -> {battle, attacker, target, move, hit}: the scenario set up again in Showdown

const test = require('node:test');
const assert = require('node:assert/strict');

const scenarios = () => require('../src/calc/scenarios');
const reference = () => require('../src/reference/damage');
const binding = () => require('../src/calc/binding');
const compare = () => require('../src/calc/compare');

const PLAN_CATEGORIES = [
	'damage_items', 'damage_abilities', 'weather', 'terrain', 'screens', 'spread_reduction', 'critical_hits',
	'stab', 'burn', 'boosts', 'ally_support', 'multi_hit', 'fixed_damage', 'stat_dependent', 'type_immunities',
];

test('3.1a at least 150 scenarios, covering every category the plan names', () => {
	const s = scenarios();
	assert.deepEqual([...s.CATEGORIES].sort(), [...PLAN_CATEGORIES].sort());
	const all = s.loadAll();
	assert.ok(all.length >= 150, `${all.length} scenarios`);
	const seen = new Set(all.map(x => x.category));
	for (const c of PLAN_CATEGORIES) assert.ok(seen.has(c), `category ${c} has a scenario`);
	assert.ok(all.some(x => x.category === 'stab' && /mega/i.test(x.name)), 'same-type bonus after Mega Evolution');
	const names = new Set();
	for (const x of all) {
		assert.ok(!names.has(x.name), `duplicate scenario name ${x.name}`);
		names.add(x.name);
		if (x.expected.kind === 'damage') {
			assert.equal(x.expected.rolls.length, 16, x.name);
			assert.equal(x.expected.critRolls.length, 16, x.name);
		}
	}
});

test('3.1a / 3.2c every scenario also passes with the values after Showdown\'s damage step (dealt) compared (U8)', () => {
	const s = scenarios();
	const calc = binding().load({mode: 'verify'});
	const {compareDamage} = compare();
	const failed = [];
	for (const x of s.loadAll()) {
		const out = calc.damage(x.input, {attacker: x.attacker, target: x.target, move: x.move, hit: x.hit || 1});
		const c = compareDamage(x.expected, out, {dealt: true});
		if (!c.counted || !c.equal) failed.push(`${x.name}: ${c.reason || JSON.stringify(c.diffs.slice(0, 2))}`);
	}
	assert.deepEqual(failed, []);
});

test('3.1d every committed expected value equals a fresh run of the reference', () => {
	const s = scenarios();
	const {Reference} = reference();
	for (const x of s.loadAll()) {
		const {battle, attacker, target, move, hit} = s.rebuild(x);
		const r = new Reference(battle).damage({attacker, target, move, hit});
		for (const k of ['kind', 'rolls', 'critRolls', 'dealt', 'critDealt', 'typeMod', 'accuracy']) {
			assert.deepEqual(r[k], x.expected[k], `${x.name}: ${k}`);
		}
	}
});

test('3.1a every scenario passes by the exact comparison through the binding', () => {
	const s = scenarios();
	const calc = binding().load({mode: 'verify'});
	const {compareDamage, Tally} = compare();
	const tally = new Tally();
	const failed = [];
	for (const x of s.loadAll()) {
		const out = calc.damage(x.input, {attacker: x.attacker, target: x.target, move: x.move, hit: x.hit || 1});
		const c = compareDamage(x.expected, out);
		tally.add(c);
		if (!c.counted || !c.equal) failed.push(x.name);
	}
	assert.deepEqual(failed, []);
	assert.equal(tally.summary.passed, true);
});
