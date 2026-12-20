'use strict';
// Checks 3.2a-c, 3.3, 3.4a-b, 3.5a-d and 3.9b at small counts (written before the code). The formal run
// is ≥ 20,000 attacks, ≥ 20,000 turns and ≥ 5,000 what-if facts per group.
//
// engine/src/harness/calc_games.js:
//   run({games, seed, sources = ['random', 'maxdamage'], calculator = 'verify', progressPath?}) ->
//     {games, attacks: {compared, mismatches, actualAmong, notComputed, uncounted, errors},
//      dealt: {compared, mismatches}, ranges: {samples, notContained, medianWidth},
//      speed: {compared, mismatches}, order: {compared, mismatches, excluded},
//      ko: {certain, certainButSurvived, impossible, impossibleButFainted, excluded},
//      accuracy: {compared, mismatches},
//      whatif: {bench, theirNonActive, ownMega, theirMega, preview: {compared, mismatches}},
//      pool: {asAttacker: {entry: n}, asTarget: {entry: n}}, notComputedShare, passed}
//     Games use the phase's provisional teams (engine/src/calc/teams3.js: random-doubles sets for pool species,
//     spreads from the stats table, 10% unusual [C17]); each attack is compared at the start of its move
//     action with the true spreads known; "actual" damage comes from Showdown's exact-HP log of the same game.
//   typechartCheck() -> {pairs, mismatches}: every attacking type against every pool Pokémon and pool Mega form

const test = require('node:test');
const assert = require('node:assert/strict');

const games = () => require('../src/harness/calc_games');

test('3.2-3.5, 3.9b small real-game run: everything computed is exact', async () => {
	const r = await games().run({games: 4, seed: 5});
	assert.equal(r.games, 4);
	assert.ok(r.attacks.compared > 0, 'attacks were compared');
	assert.equal(r.attacks.mismatches, 0, '3.2a');
	assert.equal(r.attacks.uncounted, 0, '3.13d');
	assert.equal(r.attacks.errors, 0);
	assert.equal(r.attacks.actualAmong, r.attacks.compared, '3.2b the dealt damage is one of the values');
	assert.equal(r.dealt.mismatches, 0, '3.2c');
	assert.ok(r.ranges.samples > 0);
	assert.equal(r.ranges.notContained, 0, '3.3');
	assert.ok(r.speed.compared > 0);
	assert.equal(r.speed.mismatches, 0, '3.4a');
	assert.equal(r.order.mismatches, 0, '3.4b');
	assert.equal(r.ko.certainButSurvived, 0, '3.5a');
	assert.equal(r.ko.impossibleButFainted, 0, '3.5b');
	assert.equal(r.accuracy.mismatches, 0, '3.5d');
	for (const g of ['bench', 'theirNonActive', 'ownMega', 'theirMega', 'preview']) {
		assert.ok(g in r.whatif, g);
		assert.equal(r.whatif[g].mismatches, 0, `3.9b ${g}`);
	}
	assert.ok(r.whatif.preview.compared > 0, 'the preview table was compared');
	assert.ok(r.notComputedShare >= 0 && r.notComputedShare <= 1);
	assert.equal(r.passed, true);
});

test('3.5c type effectiveness: every attacking type against every pool Pokémon and Mega form', () => {
	const r = games().typechartCheck();
	assert.ok(r.pairs >= 18 * 100, `${r.pairs} pairs`);
	assert.equal(r.mismatches, 0);
});
