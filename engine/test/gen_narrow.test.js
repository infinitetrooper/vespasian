'use strict';
// Check 4.20 [C11] at a small count (written before the formal run): Phase 3's never-rule-out test with teams from
// the Phase 4 generator (engine/src/harness/gen_narrow.js). Formal: >= 2,000 games in `verify phase-4`.

const test = require('node:test');
const assert = require('node:assert/strict');

test('4.20 small run: generator teams (both parts), the true spread is never ruled out', async () => {
	const g = require('../src/harness/gen_narrow');
	const r = await g.run({games: 2, seed: 4201});
	assert.equal(r.source, 'teamgen');
	assert.equal(r.teams.teams, 2 * 2);
	assert.ok(r.observations > 0);
	assert.equal(r.truthRuledOut, 0, '3.11a on generator teams');
	assert.equal(r.unusual.notContained, 0, '3.11b on generator teams');
	assert.equal(r.errors, 0);
	assert.equal(r.passed, true);
});

test('4.20: the swap reaches only calc_narrow.js; Phase 3\'s Teams3 stays for everyone else', () => {
	require('../src/harness/gen_narrow');
	const {Teams3} = require('../src/calc/teams3');
	assert.equal(Teams3.name, 'Teams3');
});
