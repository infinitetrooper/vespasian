'use strict';
// Check 4.20 [C11] at a small count (written before the formal run): Phase 3's never-rule-out test with teams from
// the Phase 4 generator (engine/src/harness/gen_narrow.js). Formal: >= 2,000 games in `verify phase-4`.
// 4.20 runs with the reference cross-check off (refCheck: false; user decision 2026-12-20, decisions.md): its pass
// mark never reads the reference tallies, and Phase 3's 3.11 proved them formally.

const test = require('node:test');
const assert = require('node:assert/strict');

// The fields 4.20 judges (gen_narrow.js verdict) and the tallies reported beside them that do not come from the
// reference cross-check.
const VERDICT_FIELDS = ['games', 'observations', 'hits', 'orders', 'truthChecked', 'truthRuledOut',
	'unusualObservations', 'unusual', 'ranges', 'rangeChanged', 'errors', 'teams', 'passed'];

test('4.20 small run: generator teams (both parts), the true spread is never ruled out; refCheck off', async () => {
	const g = require('../src/harness/gen_narrow');
	const r = await g.run({games: 2, seed: 4201});
	assert.equal(r.source, 'teamgen');
	assert.equal(r.refCheck, false, '4.20 runs without the reference cross-check');
	assert.equal(r.refCompared, 0);
	assert.equal(r.teams.teams, 2 * 2);
	assert.ok(r.observations > 0);
	assert.equal(r.truthRuledOut, 0, '3.11a on generator teams');
	assert.equal(r.unusual.notContained, 0, '3.11b on generator teams');
	assert.equal(r.errors, 0);
	assert.equal(r.passed, true);
});

test('4.20: refCheck on and off give the same verdict fields on a fixed seed (2 games)', async () => {
	const g = require('../src/harness/gen_narrow');
	const on = await g.run({games: 2, seed: 4201, refCheck: true});
	const off = await g.run({games: 2, seed: 4201, refCheck: false});
	assert.equal(on.refCheck, true);
	assert.ok(on.refCompared > 0, 'the cross-check ran when on');
	assert.equal(off.refCompared, 0);
	for (const k of VERDICT_FIELDS) assert.deepEqual(off[k], on[k], k);
});

test('4.20: the swap reaches only calc_narrow.js; Phase 3\'s Teams3 stays for everyone else', () => {
	require('../src/harness/gen_narrow');
	const {Teams3} = require('../src/calc/teams3');
	assert.equal(Teams3.name, 'Teams3');
});
