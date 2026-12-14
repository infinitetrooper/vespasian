'use strict';
// Team-swapped pairs for checks 1.6d, 1.6e, 1.6f.
//
// Contract (engine/src/pairs.js):
//   pairSchedule(nPairs) -> 2*nPairs games, in order:
//     {pair, half: 0|1, teamOf: {A: 0|1, B: 0|1}, seatOf: {A: 'p1'|'p2', B: 'p1'|'p2'}}
//     Each pair draws two teams (0 and 1). In half 0, A has team 0 and B team 1; in half 1 they swap.
//     Within a pair A keeps its seat; seats alternate between pairs (A is p1 in even pairs, p2 in odd).
//   summarize(results) where results = [{pair, half, scoreA}] (scoreA: 1, 0 or 0.5)
//     -> {games, rateA, firstHalf, secondHalf, halfDiff, draws}
//     rates in [0, 1]; firstHalf = A's rate over half-0 games; halfDiff = |firstHalf - secondHalf|.
//     Check 1.6f (reading logged in decisions.md) passes when halfDiff <= 0.04.

const test = require('node:test');
const assert = require('node:assert/strict');

test('pair schedule: teams swap within a pair, seat fixed within a pair, alternating between pairs', () => {
	const {pairSchedule} = require('../src/pairs');
	const s = pairSchedule(4);
	assert.equal(s.length, 8);
	for (let p = 0; p < 4; p++) {
		const [g0, g1] = s.filter(g => g.pair === p);
		assert.deepEqual([g0.half, g1.half], [0, 1]);
		assert.deepEqual(g0.teamOf, {A: 0, B: 1});
		assert.deepEqual(g1.teamOf, {A: 1, B: 0});
		assert.deepEqual(g0.seatOf, g1.seatOf);
		assert.equal(g0.seatOf.A, p % 2 === 0 ? 'p1' : 'p2');
		assert.notEqual(g0.seatOf.A, g0.seatOf.B);
	}
});

test('summarize: overall and half rates, draws counted as 0.5', () => {
	const {summarize} = require('../src/pairs');
	const r = summarize([
		{pair: 0, half: 0, scoreA: 1}, {pair: 0, half: 1, scoreA: 0},
		{pair: 1, half: 0, scoreA: 1}, {pair: 1, half: 1, scoreA: 0.5},
	]);
	assert.equal(r.games, 4);
	assert.equal(r.rateA, 2.5 / 4);
	assert.equal(r.firstHalf, 1);
	assert.equal(r.secondHalf, 0.25);
	assert.equal(r.halfDiff, 0.75);
	assert.equal(r.draws, 1);
});

test('games harness (small): 10 pairs random vs random and max-damage vs random play to a finish', () => {
	const {run} = require('../src/harness/games');
	for (const matchup of ['random-random', 'maxdamage-random']) {
		const r = run({matchup, pairs: 10, seed: 31, workers: 2});
		assert.equal(r.games, 20);
		assert.equal(r.finished, 20);
		assert.equal(r.crashes, 0);
		assert.equal(r.hangs, 0);
		assert.equal(r.invalid, 0);
		assert.equal(r.formatChecked, 20, 'format id read back in every game (1.1c)');
		assert.ok(r.summary && typeof r.summary.rateA === 'number');
		assert.ok(typeof r.drawRate === 'number' && typeof r.capRate === 'number', '1.8b reports both');
	}
});
