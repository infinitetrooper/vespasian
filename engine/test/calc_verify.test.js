'use strict';
// The Node side of `verify phase-3` (U13): the job runner engine/src/harness/calc_verify.js, and the provisional
// teams fix found by its 3.2d development run (Floette-Eternal never appeared).

const test = require('node:test');
const assert = require('node:assert/strict');

test('U13 3.2d named case: Floette-Eternal appears in provisional teams, at the format\'s level', () => {
	// Found by the 3.2d development run (seed 1301): the generator writes Floette-Eternal at level 51 (45 for its
	// Mega set), which fails its event's level rule (72), so every team holding it was redrawn and the pool entry
	// was never attacker or target. The validator writes every set at the format's level (50) anyway.
	const {Teams3, PLAY_LEVEL, poolEntry} = require('../src/calc/teams3');
	assert.equal(PLAY_LEVEL, 50);
	const src = new Teams3({seed: 7});
	let floette = 0;
	const levels = new Set();
	for (let i = 0; i < 120; i++) {
		const team = src.next();
		for (const set of team) {
			levels.add(set.level);
			if (poolEntry(set.species) === 'Floette-Eternal') floette++;
		}
	}
	assert.ok(floette > 0, 'Floette-Eternal is drawn');
	assert.deepEqual([...levels], [50], 'every validated set is at the format\'s level, as before');
	assert.ok(!Object.keys(src.stats.rejectReasons).some(r => /Floette/.test(r)), 'no team is redrawn for Floette');
});

test('U13 runner: unknown job refused; 3.14e value list from the generator\'s own lists', () => {
	const {runJob, valueList, JOBS} = require('../src/harness/calc_verify');
	assert.throws(() => runJob({job: 'nope'}), /unknown job/);
	for (const j of ['frozen', 'binding', 'scenarios', 'coverage', 'games', 'typechart', 'reference', 'planted', 'diff',
		'state', 'pairs']) {
		assert.equal(typeof JOBS[j], 'function', j);
	}
	const v = valueList();
	assert.equal(new Set(v).size, v.length, 'no value twice');
	for (const k of ['boost:atk:-6', 'boost:evasion:6', 'tailwind', 'trickroom', 'mega:attacker', 'targetsStanding:2',
		'screen:auroraveil', 'item:usedUp', 'ability:suppressed', 'hp:target:low', 'spread:extreme']) {
		assert.ok(v.includes(k), k);
	}
});

test('U13 runner: frozen values reported by every job', () => {
	const {runJob} = require('../src/harness/calc_verify');
	const r = runJob({job: 'frozen'});
	assert.deepEqual(r.frozen, {format_id: 'gen9championsvgc2026regmd',
		showdown_commit: '24c80eefdadc02bbcac1d3a3e69c9f89dad244f7'});
});
