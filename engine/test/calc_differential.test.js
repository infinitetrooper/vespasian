'use strict';
// Checks 3.14a-d, 3.4c and 3.0d at small counts (written before the code). The formal run is 5,000,000
// situations (3.14a), 1,000,000 speed situations (3.4c) and 500,000 with every guess compared (3.14d).
//
// engine/src/calc/gen/differential.js:
//   makeSituation({seed, index, mode = 'damage' | 'speed', plain = false, table?}) -> situation:
//     {battle (a real Showdown Battle, set up through the engine's own functions), attacker, target, move,
//      describe(): a JSON summary (species, spreads, item and its state, ability and its state, HP, status,
//      boosts, weather, terrain, screens, Tailwind, Trick Room, Mega state, targets standing, ally effects)}
//     Deterministic: the same (seed, index, mode, plain) gives the same situation. plain = no item, ability,
//     move or condition with a row in the handler table (the core formula only).
//   run({n, seed, mode, plain, calculator = 'verify', allGuesses = 0, progressPath?, progressEveryS = 60})
//     -> {compared, mismatches, uncounted, errors, notComputed, passed, perHandler: {"kind:id": count},
//         threePlusShare, guessesCompared, path, dimensions: {...counts}}
//     "active" handler = its handler actually ran in the reference's computation; path === 'production'
//     (state reader -> pack -> napi-rs binding -> batch). calculator may also be a stub object (3.13a).
//     allGuesses = how many situations also compare every one of the 10-20 batched spread guesses (3.14d).

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
require('./helpers/tmp'); // os.tmpdir() is in the repo's tmp/
const {Battle} = require('./helpers/calc_fixtures');
const stubs = require('./helpers/calc_stub');

const diff = () => require('../src/calc/gen/differential');

test('3.14 situations are real Showdown battles and are reproducible from their seed', () => {
	const d = diff();
	const a = d.makeSituation({seed: 7, index: 0});
	const b = d.makeSituation({seed: 7, index: 0});
	const c = d.makeSituation({seed: 7, index: 1});
	assert.ok(a.battle instanceof Battle);
	assert.deepEqual(a.describe(), b.describe());
	assert.notDeepEqual(a.describe(), c.describe());
});

test('3.14 plain mode activates no handler-table row (core formula only)', () => {
	const r = diff().run({n: 40, seed: 21, plain: true});
	assert.deepEqual(r.perHandler, {});
	assert.equal(r.passed, true);
});

test('3.14a / 3.0d small run: 0 mismatches through the production path; counts per handler reported', () => {
	const r = diff().run({n: 200, seed: 11});
	assert.equal(r.path, 'production');
	assert.equal(r.errors, 0);
	assert.equal(r.uncounted, 0);
	assert.equal(r.mismatches, 0);
	assert.ok(r.compared > 0);
	assert.equal(r.passed, true);
	assert.equal(typeof r.perHandler, 'object');
	assert.ok(Object.keys(r.perHandler).length > 0, 'rare handlers are active even in a small run');
	assert.ok(r.threePlusShare >= 0 && r.threePlusShare <= 1);
	assert.equal(typeof r.dimensions, 'object');
});

test('3.14c the generator is weighted: at least 30% of situations have three or more modifiers', () => {
	const r = diff().run({n: 300, seed: 12});
	assert.ok(r.threePlusShare >= 0.30, `three-plus share ${r.threePlusShare}`);
});

test('3.14d every batched spread guess compared with the reference run with that spread', () => {
	const r = diff().run({n: 20, seed: 13, allGuesses: 20});
	assert.ok(r.guessesCompared >= 20 * 10, `${r.guessesCompared} guesses compared`);
	assert.equal(r.mismatches, 0);
});

test('3.4c speed mode: effective speed and order equal Showdown\'s', () => {
	const r = diff().run({n: 200, seed: 14, mode: 'speed'});
	assert.ok(r.compared > 0);
	assert.equal(r.mismatches, 0);
	assert.equal(r.passed, true);
});

test('3.13a the differential run fails against a stub calculator', () => {
	const r = diff().run({n: 20, seed: 15, calculator: stubs.zeros});
	assert.equal(r.passed, false);
	assert.ok(r.mismatches > 0);
});

test('3.0c a long run appends progress lines (time, check, done, target, mismatches, errors)', () => {
	const p = path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'vesp-prog-')), 'progress.jsonl');
	diff().run({n: 30, seed: 16, progressPath: p, progressEveryS: 0, check: '3.14a'});
	const lines = fs.readFileSync(p, 'utf8').trim().split('\n').map(l => JSON.parse(l));
	assert.ok(lines.length >= 2);
	for (const l of lines) {
		for (const k of ['time', 'check', 'done', 'target', 'mismatches', 'errors']) assert.ok(k in l, k);
		assert.equal(l.check, '3.14a');
		assert.equal(l.target, 30);
	}
	assert.equal(lines[lines.length - 1].done, 30);
});
