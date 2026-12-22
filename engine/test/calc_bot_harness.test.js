'use strict';
// U14: the 3.8 harness (engine/src/harness/calc_bot.js), small counts. Its formal run is `verify phase-3-bot`; the
// tests of check 3.8 itself are engine/test/calc_bot.test.js. Contract: see the harness header.

const test = require('node:test');
const assert = require('node:assert/strict');
const {run, gameSetup} = require('../src/harness/calc_bot');
// the calculator under test in verify mode: the bot's own production load refuses a build the manifest does not name yet
// (decisions.md 2026-12-22, "Test harnesses give the max-damage bot the calculator they test")
const calculator = require('../src/calc/binding').load({mode: 'verify'});

test('U14 harness: a game is the same whichever process plays it', () => {
	const a = gameSetup(4243, 5), b = gameSetup(4243, 5);
	assert.deepEqual(a, b);
	assert.notEqual(gameSetup(4243, 6).gameSeed, a.gameSeed);
});

test('U14 harness: a planted bot without the 100% cap is caught by the rule', () => {
	const r = run({games: 12, seed: 4243, plant: 'nocap', phase1: false, calculator});
	const marks = r.games.map(g => g.marks).join('');
	assert.ok(marks.length > 50);
	assert.ok(marks.includes('D'), 'the planted bot disagrees with the rule somewhere');
});

test('U14 harness: v1 vs v1 games agree with the rule at every turn decision', () => {
	// the Phase 1 build (and its comparison) was removed with Smogon's calculator at Phase 3's cleanup
	const r = run({games: 8, seed: 4243, workers: 2, worker: 1, phase1: false, calculator});
	assert.equal(r.version, 'v1');
	assert.deepEqual(r.games.map(g => g.i), [1, 3, 5, 7]);
	const marks = r.games.map(g => g.marks).join('');
	assert.ok(marks.length > 20);
	assert.equal(marks.replace(/A/g, ''), '', JSON.stringify(r.games.map(g => g.disagreements)).slice(0, 400));
});

test('U14 bot: takes an opponent\'s shown Pokémon as real under a possible Illusion (user decision 2026-12-20)', () => {
	const {shownAsReal} = require('../src/bots/maxdamage');
	const input = {side: 'p1', sides: {p1: {illusion: false, mons: []}, p2: {illusion: true, mons: [{a: 1}]}}};
	const out = shownAsReal(input);
	assert.equal(out.sides.p2.illusion, false);
	assert.equal(input.sides.p2.illusion, true, 'the input itself is not changed');
	assert.equal(out.sides.p2.mons, input.sides.p2.mons);
	assert.equal(shownAsReal(out), out, 'no Illusion flag: the same input back');
});
