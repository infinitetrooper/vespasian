'use strict';
// Refspeed side job (REFSPEED.md): the reference's fresh copies (engine/src/reference/copies.js) are the same objects as
// Battle.fromJSON's, and the answer key gives the same answers on the old path (every copy Battle.fromJSON) and the
// new (copies cloned from a template proven equal to a fresh copy). A fixed set of generated situations (dev seed 1706,
// registered in runs/phase-3/seeds-dev.jsonl).

const test = require('node:test');
const assert = require('node:assert/strict');
const {Battle} = require('pokemon-showdown/dist/sim/battle');
const copies = require('../src/reference/copies');
const {Reference, snapshotString} = require('../src/reference/damage');
const {SpreadReference, ReferenceSpeedSource} = require('../src/reference/spread');
const {referenceSpeedsTraced} = require('../src/reference/speed');
const {makeSituation} = require('../src/calc/gen/differential');

const SEED = 1706;
const N = 10;
const situations = [];
for (let k = 0; k < N; k++) situations.push(makeSituation({seed: 1706, index: k})); // = SEED, literal for 3.0b's seed scan

test('refspeed: every factory copy is, by the full walk, the same objects as a fresh Battle.fromJSON copy', () => {
	copies.setModeForTest('factory');
	const before = copies.getStats();
	for (const sit of situations) {
		const snap = snapshotString(sit.battle);
		for (let i = 0; i < 7; i++) { // 2 by fromJSON, the 2 spares and the proven clone, then plain clones
			const problems = copies.walkPair(copies.freshCopy(snap), Battle.fromJSON(snap));
			assert.deepEqual(problems, [], `situation ${sit.index}, copy ${i}`);
		}
	}
	const after = copies.getStats();
	assert.equal(after.templates - before.templates, N, 'one template per snapshot');
	assert.deepEqual(after.fallbacks, before.fallbacks, 'no snapshot fell back');
	assert.ok(after.clones - before.clones >= N * 2, 'clones were made');
});

test('refspeed: the walk finds a difference of every kind it checks', () => {
	const snap = snapshotString(situations[0].battle);
	const fresh = () => Battle.fromJSON(snap);
	const plants = {
		'a primitive': c => { c.sides[0].pokemon[0].hp--; },
		'a new key': c => { c.sides[0].extra = 1; },
		'key order': c => { const v = c.turn; delete c.turn; c.turn = v; },
		'a descriptor': c => { Object.defineProperty(c, 'turn', {enumerable: false}); },
		'a Set entry': c => { c.hints.add('x'); },
		'aliasing': c => { c.sides[1].pokemon[0].set = c.sides[0].pokemon[0].set; },
		'a prototype': c => { Object.setPrototypeOf(c.field, Object.prototype); },
		'a shared object': c => { c.sides[0].pokemon[0].species = c.sides[0].pokemon[1].species; },
		'extensibility': c => { Object.preventExtensions(c.sides[0]); },
		'a function': c => { c.sides[0].pokemon[0].getHealth = () => ({}); },
	};
	assert.deepEqual(copies.walkPair(fresh(), fresh()), [], 'two fresh copies agree');
	for (const [name, plant] of Object.entries(plants)) {
		const c = fresh();
		plant(c);
		assert.ok(copies.walkPair(c, fresh()).length > 0, `the walk misses ${name}`);
	}
	const t = fresh();
	assert.ok(copies.walkPair(fresh(), fresh(), {forbid: new Set([t.sides[0]])}).length === 0);
	const c = fresh();
	c.sides[0].pokemon[0].item = t.sides[0];
	assert.ok(copies.walkPair(c, fresh(), {forbid: new Set([t.sides[0]])}).some(p => p.startsWith('template object')));
});

/** Every answer the reference gives on the fixed set (damage with walks, a guess, speeds), as one JSON string. */
function answers() {
	const out = [];
	for (const sit of situations) {
		const q = {attacker: sit.attacker, target: sit.target, move: sit.move, hit: sit.hit};
		out.push(new Reference(sit.battle).damage(q));
		const guess = {nature: 'Adamant', evs: {hp: 2, atk: 32, def: 0, spa: 0, spd: 0, spe: 32}};
		const sr = new SpreadReference(sit.battle, {slot: sit.target}, guess, {track: true});
		out.push(sr.damage(q), [...sr.reads].sort());
		out.push(new SpreadReference(sit.battle, {slot: sit.attacker}, guess).values(q, {crit: true}));
		out.push(referenceSpeedsTraced(sit.battle));
		const rs = new ReferenceSpeedSource(sit.battle);
		out.push(rs.speeds(null), rs.speeds(null, {slot: sit.target, ...guess}));
	}
	return JSON.stringify(out, (k, v) => (v === undefined ? '__undefined__' : v));
}

test('refspeed: the answer key gives identical answers on the old path (fromJSON) and the new (factory)', () => {
	copies.setModeForTest('fromjson');
	const old = answers();
	copies.setModeForTest('factory');
	const before = copies.getStats();
	const now = answers();
	copies.setModeForTest('factory');
	assert.ok(copies.getStats().clones > before.clones, 'the new path cloned');
	assert.equal(now, old);
});
