'use strict';
// Checks 1.2a, 1.2b, 1.2d at small counts, and 1.2e (each harness catches a planted fault).
// The formal counts (50,000 decisions; 5,000 points; 200 pairs) are run by `verify phase-1`.
//
// Harness contract (engine/src/harness/<name>.js), each also a CLI printing one JSON summary:
//   soundness.run({decisions, seed, plant?: 'invalid'})
//     -> {decisions, invalid, unavailable, handled, refusalsInRecords, games}
//        `handled`: unavailable refusals after which the player chose again from the updated list and
//        the game continued; `refusalsInRecords`: refusals found in the games' replay records.
//   completeness.run({points, seed, plant?: 'drop' | 'extra'})
//     -> {points, candidatesTried, mismatches, examples}
//        At each sampled decision point every syntactically possible choice is tried on a copy of the
//        battle; the expected set is: accepted, or refused as [Unavailable choice] where the request did
//        not already mark that option disabled/trapped (decisions.md, Phase 1 completeness reading).
//   leak.run({pairs, seed, plant?: 'peek'})
//     -> {pairs, identicalLists, differingLists, byKind: {spread, seed, pending}}
//        A pair is two decision points whose player data (request + view) is byte-identical while the
//        hidden state differs (opponent's Stat Points/nature, battle seed, opponent's pending choice).

const test = require('node:test');
const assert = require('node:assert/strict');

test('1.2a (small): 2,000 uniformly chosen decisions: 0 invalid, every unavailable refusal handled and recorded', () => {
	const {run} = require('../src/harness/soundness');
	const r = run({decisions: 2000, seed: 101});
	assert.ok(r.decisions >= 2000);
	assert.equal(r.invalid, 0);
	assert.equal(r.handled, r.unavailable);
	assert.equal(r.refusalsInRecords, r.unavailable);
});

test('1.2e: the soundness harness catches a planted invalid option', () => {
	const {run} = require('../src/harness/soundness');
	const r = run({decisions: 2000, seed: 102, plant: 'invalid'});
	assert.ok(r.invalid > 0);
});

test('1.2b (small): 60 decision points: our list equals what Showdown does not call invalid', () => {
	const {run} = require('../src/harness/completeness');
	const r = run({points: 60, seed: 103});
	assert.equal(r.points, 60);
	assert.ok(r.candidatesTried > r.points);
	assert.equal(r.mismatches, 0, JSON.stringify(r.examples && r.examples.slice(0, 3)));
});

test('1.2e: the completeness harness catches a planted missing option and a planted extra option', () => {
	const {run} = require('../src/harness/completeness');
	assert.ok(run({points: 20, seed: 104, plant: 'drop'}).mismatches > 0);
	assert.ok(run({points: 20, seed: 105, plant: 'extra'}).mismatches > 0);
});

test('1.2d (small): 20 pairs differing only in hidden state give identical lists, all three kinds used', () => {
	const {run} = require('../src/harness/leak');
	const r = run({pairs: 20, seed: 106});
	assert.equal(r.pairs, 20);
	assert.equal(r.identicalLists, 20);
	assert.equal(r.differingLists, 0);
	for (const k of ['spread', 'seed', 'pending']) assert.ok(r.byKind[k] > 0, `pairs of kind ${k}`);
});

test('1.2e: the leak harness catches a planted list builder that reads hidden state', () => {
	const {run} = require('../src/harness/leak');
	assert.ok(run({pairs: 20, seed: 107, plant: 'peek'}).differingLists > 0);
});
