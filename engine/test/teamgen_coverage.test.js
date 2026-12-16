'use strict';
// Check 4.18 (written with the code in the merge step's archetype-coverage step): every move, item and ability the
// archetype teams carry that has a damage- or speed-affecting handler is in a Phase 3 scenario or on the 'not
// computed' list (engine/src/harness/teamgen_coverage.js). Whole file, so the fast test is the formal check.

const test = require('node:test');
const assert = require('node:assert/strict');

test('4.18: every handler-carrying move, item and ability of the archetype teams is covered or not computed', () => {
	const r = require('../src/harness/teamgen_coverage').run();
	assert.ok(r.entries > 100, `${r.entries} entries`);
	assert.ok(r.withRow > 0);
	assert.deepEqual(r.missing, []);
	assert.equal(r.covered + r.notComputed + r.notAffecting, r.withRow);
	assert.equal(r.passed, true);
});

test('4.18: Mega Stone holders also carry their Mega form\'s ability', () => {
	const {carried} = require('../src/harness/teamgen_coverage');
	const file = {teams: [{index: 0, sets: [{species: 'Charizard', ability: 'Blaze', item: 'Charizardite Y', moves: ['Protect']}]}]};
	const c = carried(file);
	assert.ok(c.has('ability:drought'));
	assert.ok(c.has('item:charizarditey'));
	assert.ok(!c.has('ability:toughclaws'), 'Charizardite Y gives Mega Charizard Y only');
});
